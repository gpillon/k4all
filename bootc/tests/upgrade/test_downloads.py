"""What the kind test and the VM test do when a download is refused, offline
(k4all#398): bootc/tests/download.sh tries again, and an image that ECR refuses
comes from its second address, by the same sha256."""

import json
import os
import re
import subprocess

import pytest
import yaml

from conftest import REPO

TESTS = os.path.join(REPO, "bootc", "tests")
DOWNLOAD = os.path.join(TESTS, "download.sh")
WORKFLOWS = os.path.join(REPO, ".github", "workflows")


def fakes(tmp_path, **commands):
    """The environment with a stand-in for each of ``commands`` {name: shell}. Each
    writes how it was called to the file `log`; `n` is how often it was, with this."""
    tools = tmp_path / "bin"
    tools.mkdir(exist_ok=True)
    for name, text in commands.items():
        (tools / name).write_text(
            '#!/bin/bash\necho "%s $*" >> "$LOG"\nn=$(grep -c "^%s " "$LOG")\n%s\n'
            % (name, name, text))
        (tools / name).chmod(0o755)
    (tmp_path / "log").touch()
    return dict(os.environ, LOG=str(tmp_path / "log"), TMPDIR=str(tmp_path),
                PATH="%s:%s" % (tools, os.environ["PATH"]))


def calls(tmp_path, name):
    return [line[len(name) + 1:] for line in (tmp_path / "log").read_text().splitlines()
            if line.startswith(name + " ")]


# --- download.sh ----------------------------------------------------------------
def download(tmp_path, answer, *args):
    env = fakes(tmp_path, tool=answer, sleep="")
    return subprocess.run(["bash", DOWNLOAD, "tool", *args], env=env, capture_output=True,
                          text=True, check=False)


# What the commands really say. The first is from run 51371435829, a VM test.
REFUSED = [
    "read tcp 10.0.140.40:48274->185.199.111.133:443: read: connection reset by peer",
    "curl: (22) The requested URL returned error: 429",
    "curl: (22) The requested URL returned error: 503",
    "curl: (28) Operation timed out after 300000 milliseconds with 0 bytes received",
    "curl: (6) Could not resolve host: github.com",
    "HTTP 502: Bad Gateway (https://api.github.com/repos/gpillon/k4all/releases)",
    "ERROR: failed to do request: Head \"https://ghcr.io/v2/x/manifests/v1\": dial tcp: "
    "lookup ghcr.io on 127.0.0.53:53: no such host",
]
GONE = [
    "curl: (22) The requested URL returned error: 404",
    "HTTP 404: Not Found (https://api.github.com/repos/gpillon/k4all/releases/tags/v9)",
    "release not found",
    "no assets match the file pattern",
    "ERROR: ghcr.io/gpillon/k4all-bootc:v9: not found",
    "Error response from daemon: manifest unknown",
]


@pytest.mark.parametrize("said", REFUSED)
def test_a_download_that_is_refused_is_tried_again(tmp_path, said):
    proc = download(tmp_path, "[ $n -lt 3 ] || { echo done; exit 0; }\necho '%s' >&2; exit 7" % said,
                    "a b", "c")
    assert (proc.returncode, proc.stdout) == (0, "done\n")
    assert calls(tmp_path, "tool") == ["a b c"] * 3
    assert calls(tmp_path, "sleep") == ["10", "20"]
    assert proc.stderr.count(said) == 2     # nobody has to guess why it took longer


def test_the_pause_grows_and_the_tries_end(tmp_path):
    proc = download(tmp_path, "echo '%s' >&2; exit 7" % REFUSED[0])
    assert proc.returncode == 7
    assert len(calls(tmp_path, "tool")) == 5
    pauses = [int(pause) for pause in calls(tmp_path, "sleep")]
    assert pauses == sorted(set(pauses)) and 60 < sum(pauses) <= 180


@pytest.mark.parametrize("said", GONE)
def test_what_does_not_exist_is_not_tried_again(tmp_path, said):
    proc = download(tmp_path, "echo \"%s\" >&2; exit 22" % said)
    assert proc.returncode == 22 and said in proc.stderr
    assert len(calls(tmp_path, "tool")) == 1 and calls(tmp_path, "sleep") == []


def test_a_sha256_with_404_in_it_is_no_404(tmp_path):
    download(tmp_path, "echo 'GET https://x/sha256:ab404cd: 503' >&2; exit 1")
    assert len(calls(tmp_path, "tool")) == 5


def test_a_download_that_works_says_nothing(tmp_path):
    proc = download(tmp_path, "echo data")
    assert (proc.returncode, proc.stdout, proc.stderr) == (0, "data\n", "")


def test_every_plain_download_of_the_tests_is_tried_again():
    texts = {"fetch-iso.sh": open(os.path.join(TESTS, "vm", "fetch-iso.sh"), encoding="utf-8").read()}
    for name in ("kind-e2e.yaml", "vm-test.yaml"):
        with open(os.path.join(WORKFLOWS, name), encoding="utf-8") as fh:
            for job in yaml.safe_load(fh)["jobs"].values():
                for step in job["steps"]:
                    texts["%s: %s" % (name, step["name"])] = step.get("run", "")
    found = 0
    for where, text in texts.items():
        for line in re.sub(r"\\\n", " ", text).splitlines():
            if re.search(r"^[^#]*(\bcurl |gh release (download|list)|imagetools inspect|docker pull)", line):
                assert re.search(r"download\.sh |\$DOWNLOAD\" ", line), "%s: %s" % (where, line)
                assert "--retry" not in line, where     # one way, not two
                found += 1
    assert found >= 9


# --- the ISO of a release ----------------------------------------------------------
@pytest.mark.parametrize("token", ["t", ""])
def test_one_broken_connection_does_not_lose_the_iso(tmp_path, token):
    # run 51371435829: the hop from v2.7.2 ended 25 seconds after it began
    env = fakes(tmp_path, sleep="", zstd='while [ "$1" != -o ]; do shift; done; cat > "$2"', gh="""
case "$*" in *--clobber*) ;; *) [ $n = 1 ] || { echo 'already exists' >&2; exit 1; } ;; esac
while [ "$1" != --dir ]; do shift; done
[ $n -gt 1 ] || { echo half > "$2/k4all-bootstrap-v2.8.0-x86_64.iso.zst.part-aa"
                  echo 'read: connection reset by peer' >&2; exit 1; }
echo an iso > "$2/k4all-bootstrap-v2.8.0-x86_64.iso.zst.part-aa\"""", curl="""
url="${@: -1}"
while [ "$1" != -o ]; do shift; done
[ $((n % 2)) = 0 ] || { echo 'curl: (56) Recv failure: Connection reset by peer' >&2; exit 56; }
case "$url" in
  */tags/v2.8.0) echo '{"assets": [{"name": "k4all-bootstrap-v2.8.0-x86_64.iso.zst",
    "browser_download_url": "https://x/k4all-bootstrap-v2.8.0-x86_64.iso.zst"}, {"name": "more"}]}' > "$2" ;;
  *.zst) echo an iso > "$2" ;;
esac""")
    env["GH_TOKEN"] = token
    proc = subprocess.run([os.path.join(TESTS, "vm", "fetch-iso.sh"), "release", "v2.8.0", tmp_path / "out"],
                          env=env, capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr
    iso = proc.stdout.strip()
    assert os.path.basename(iso) == "k4all-bootstrap-v2.8.0-x86_64.iso"
    assert open(iso, encoding="utf-8").read() == "an iso\n"
    assert len(calls(tmp_path, "gh" if token else "curl")) == (2 if token else 4)


# --- an image that ECR refuses ------------------------------------------------------
REDIS = "ecr-public.aws.com/docker/library/redis:8.6.4-alpine"
DIGEST = "sha256:2cc044fc5a07c9b701f8f1255a309ae9ad7856e694ac03513bf3648c01e40763"
# What the kubelet of run 51809508530 said, word for word.
LIMIT = ('Back-off pulling image "%s": ErrImagePull: failed to pull and unpack image "%s": failed to '
         "copy: httpReadSeeker: failed open: unexpected status from GET request to "
         "https://ecr-public.aws.com/v2/docker/library/redis/manifests/%s: 429 Too Many Requests\n"
         "toomanyrequests: Data limit exceeded" % (REDIS, REDIS, DIGEST))


def pod(image=REDIS, message=LIMIT, reason="ImagePullBackOff", init=False):
    status = [{"name": "c", "image": image, "state": {
        "waiting": {"reason": reason, "message": message}} if reason else {"running": {}}}]
    return {"metadata": {"namespace": "argocd", "name": "argocd-redis-1"},
            "status": {"phase": "Pending",
                       "initContainerStatuses" if init else "containerStatuses": status}}


def second_address(tmp_path, *pods, docker="", stdin=None):
    env = fakes(tmp_path, docker=docker)
    return subprocess.run(
        ["bash", os.path.join(TESTS, "kind", "second-address.sh"), "node-1"], env=env,
        input=json.dumps({"items": list(pods)}) if stdin is None else stdin,
        capture_output=True, text=True, check=False)


@pytest.mark.parametrize("init", [False, True])
def test_an_image_that_ecr_refuses_comes_from_docker_hub(tmp_path, init):
    proc = second_address(tmp_path, pod(init=init), pod(init=init), pod(reason=None))
    assert proc.returncode == 0, proc.stderr
    # by the sha256 that ECR named, under the name that the pod asks for, once
    source = "docker.io/library/redis@" + DIGEST
    assert calls(tmp_path, "docker") == [
        "exec node-1 crictl pull " + source,
        "exec node-1 ctr -n k8s.io images tag --force %s %s" % (source, REDIS)]
    [line] = [line for line in proc.stdout.splitlines() if line.startswith("::notice")]
    assert REDIS in line and source in line


@pytest.mark.parametrize("change", [
    # nothing refused it: it does not exist, and the test must be red
    {"message": 'failed to resolve reference "%s": %s: not found' % (REDIS, REDIS)},
    {"message": LIMIT.replace("429 Too Many Requests", "404 Not Found")},
    {"message": LIMIT.replace("429 Too Many Requests", "403 Forbidden")},
    # which image it is, ECR did not say
    {"message": LIMIT.replace("/manifests/", "/blobs/")},
    {"message": LIMIT.replace(DIGEST, "8.6.4-alpine")},
    {"message": None},
    # nobody knows a second address
    {"image": "quay.io/argoproj/argocd:v3.6.7"},
    {"image": "ecr-public.aws.com/other/redis:1"},
    {"image": "example.com/" + REDIS},
    {"image": REDIS + "@" + DIGEST},
    {"image": "ecr-public.aws.com/docker/library/redis:1 -v /:/x"},
    {"image": "ecr-public.aws.com/docker/library/redis:1\ndocker.io/library/evil:1"},
    # it is there, and does not start
    {"reason": "CrashLoopBackOff"},
])
def test_no_other_image_comes_from_another_address(tmp_path, change):
    proc = second_address(tmp_path, pod(**change))
    assert (proc.returncode, proc.stdout, calls(tmp_path, "docker")) == (0, "", [])


def test_each_refused_image_has_its_turn(tmp_path):
    # `docker exec` reads what it is given: not the list of the images
    other = REDIS.replace("8.6.4", "8.6.5")
    second_address(tmp_path, pod(), pod(image=other), docker="cat > /dev/null")
    assert [line.split()[-1] for line in calls(tmp_path, "docker")][1::2] == [REDIS, other]


def test_a_refusal_of_the_server_counts_too(tmp_path):
    second_address(tmp_path, pod(message=LIMIT.replace("429 Too Many Requests", "503 Service Unavailable")))
    assert len(calls(tmp_path, "docker")) == 2


@pytest.mark.parametrize("docker", ["exit 1", '[ "$3" = crictl ]'])
def test_a_second_address_that_refuses_too_ends_nothing(tmp_path, docker):
    # the test goes on, and is red for the image if nothing helps
    proc = second_address(tmp_path, pod(), docker=docker)
    assert proc.returncode == 0 and "::notice" not in proc.stdout
    assert REDIS in proc.stdout and "docker.io/library/redis" in proc.stdout


@pytest.mark.parametrize("stdin", ["", "{", "{}", "[]"])
def test_a_cluster_that_does_not_answer_ends_nothing(tmp_path, stdin):
    proc = second_address(tmp_path, stdin=stdin)
    assert proc.returncode == 0 and calls(tmp_path, "docker") == []
    assert "Traceback" not in proc.stderr


def kind_steps():
    with open(os.path.join(WORKFLOWS, "kind-e2e.yaml"), encoding="utf-8") as fh:
        return {step["name"]: step for step in yaml.safe_load(fh)["jobs"]["kind-e2e"]["steps"]}


@pytest.mark.parametrize("code", [0, 3])
def test_the_second_address_is_there_while_the_operator_installs(tmp_path, code):
    (tmp_path / "operator").mkdir()
    (tmp_path / "bootc").symlink_to(os.path.join(REPO, "bootc"))
    env = fakes(tmp_path, kubectl="cat '%s'" % (tmp_path / "pods.json"), docker="",
                sleep="exec /usr/bin/sleep 0.05", go="/usr/bin/sleep 2; exit %d" % code)
    (tmp_path / "pods.json").write_text(json.dumps({"items": [pod()]}))
    step = kind_steps()["Install the latest release's components, then upgrade"]
    proc = subprocess.run(["bash", "-e", "-c", step["run"]], cwd=tmp_path / "operator",
                          env=dict(env, KIND_CLUSTER="k4all-e2e"), capture_output=True, text=True,
                          check=False, timeout=30)
    # the result is the test's, and nothing is left behind
    assert proc.returncode == code, proc.stderr
    assert "exec k4all-e2e-control-plane crictl pull docker.io/library/redis@" + DIGEST \
        in calls(tmp_path, "docker")
    looks = len(calls(tmp_path, "kubectl"))
    subprocess.run(["/usr/bin/sleep", "0.5"], check=True)
    assert len(calls(tmp_path, "kubectl")) <= looks + 1


def test_the_second_address_is_there_while_the_pods_settle(tmp_path):
    (tmp_path / "bootc").symlink_to(os.path.join(REPO, "bootc"))
    (tmp_path / "answer").write_text(json.dumps({"items": [pod()]}))
    env = fakes(tmp_path, kubectl="cat '%s'" % (tmp_path / "answer"), docker="", sleep="")
    step = kind_steps()["Every component and its pods settle"]
    proc = subprocess.run(["bash", "-e", "-c", step["run"]], cwd=tmp_path, env=dict(
        env, KIND_CLUSTER="k4all-e2e", RUNNER_TEMP=str(tmp_path),
        GITHUB_STEP_SUMMARY=str(tmp_path / "summary")), capture_output=True, text=True, check=False)
    assert proc.returncode == 1         # the stand-in for docker changes no pod
    assert "exec k4all-e2e-control-plane crictl pull docker.io/library/redis@" + DIGEST \
        in calls(tmp_path, "docker")
