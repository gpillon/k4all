"""When a red test is red only for refused downloads, offline (k4all#398):
bootc/tests/refused.py, `kind-e2e.py refused`, and the steps of the kind and VM tests
that ask them. The messages are those of real runs."""

import importlib.util
import json
import os
import re
import subprocess
import sys

import pytest
import yaml

from conftest import REPO
from test_downloads import DOWNLOAD, WORKFLOWS, fakes

TESTS = os.path.join(REPO, "bootc", "tests")
REFUSED = os.path.join(TESTS, "refused.py")
KIND = os.path.join(TESTS, "kind", "kind-e2e.py")
REDIS = "ecr-public.aws.com/docker/library/redis:8.6.4-alpine"
DIGEST = "sha256:2cc044fc5a07c9b701f8f1255a309ae9ad7856e694ac03513bf3648c01e40763"


def module(path):
    spec = importlib.util.spec_from_file_location("refused_under_test", path)
    found = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(found)
    return found


refused = module(REFUSED)


def run(tmp_path, *args):
    """(the output `reason`, the summary, the process)"""
    for name in ("output", "summary"):
        (tmp_path / name).write_text("")
    env = dict(os.environ, GITHUB_OUTPUT=str(tmp_path / "output"),
               GITHUB_STEP_SUMMARY=str(tmp_path / "summary"))
    proc = subprocess.run([sys.executable, *map(str, args)], env=env, capture_output=True,
                          text=True, check=False)
    output = (tmp_path / "output").read_text()
    assert output == "" or re.fullmatch(r"reason=refused download: [^\n]+\n", output)
    return output[len("reason="):].strip(), (tmp_path / "summary").read_text(), proc


# --- what is a refusal ------------------------------------------------------------
GET = "unexpected status from GET request to https://quay.io/v2/a/manifests/%s: " % DIGEST
SAID = [
    (GET + "429 Too Many Requests\ntoomanyrequests: Data limit exceeded", "HTTP 429"),
    (GET.replace("GET", "HEAD") + "503 Service Unavailable", "HTTP 503"),
    ("Error response from daemon: toomanyrequests: Data limit exceeded", "HTTP 429"),
    ("Error response from daemon: received unexpected HTTP status: 502 Bad Gateway", "HTTP 502"),
    ("read tcp 10.0.140.40:48274->185.199.111.133:443: read: connection reset by peer",
     "broken connection"),
    ('Get "https://quay.io/v2/": net/http: TLS handshake timeout', "timeout"),
    ("curl: (22) The requested URL returned error: 504", "HTTP 504"),
    ("curl: (28) Operation timed out after 300000 milliseconds with 0 bytes received", "timeout"),
    ("curl: (56) Recv failure: Connection reset by peer", "broken connection"),
    ("HTTP 502: Bad Gateway (https://api.github.com/repos/gpillon/k4all/releases)", "HTTP 502"),
    ("HTTP 403: API rate limit exceeded for installation ID 1. (https://api.github.com/x)",
     "API rate limit"),
    ("failed to fetch https://traefik.github.io/charts/index.yaml : 503 Service Unavailable",
     "HTTP 503"),
]
REAL = [
    "",
    'rpc error: code = NotFound desc = failed to resolve reference "quay.io/a/b:v1": not found',
    GET + "404 Not Found", GET + "401 Unauthorized", GET + "403 Forbidden\ndenied",
    "Error response from daemon: manifest unknown",
    "pull access denied, repository does not exist or may require authorization",
    'Head "https://quay.example/v2/": dial tcp: lookup quay.example: no such host',
    "curl: (22) The requested URL returned error: 404",
    "curl: (6) Could not resolve host: github.example",
    "curl: (23) Failure writing output to destination",
    "HTTP 403: Resource not accessible by integration (https://api.github.com/x)",
    "no space left on device",
    "context deadline exceeded",
    "503 pods", "took 429 seconds",
    "Error: chart archive: unexpected EOF",     # published broken, perhaps
    # both: the other image does not exist, or nobody may have it
    GET + "429 Too Many Requests; quay.io/a/c:v9: not found",
    GET + "429 Too Many Requests; quay.io/a/c:v9: 403 Forbidden",
    GET + "429 Too Many Requests; quay.io/a/c:v9: 401",
]


@pytest.mark.parametrize("said, answer", SAID)
def test_a_refused_download(said, answer):
    assert refused.refusal("quay.io/a/b:v1", said) == "quay.io/a/b:v1 (%s)" % answer


@pytest.mark.parametrize("said", REAL)
def test_what_is_not_a_refused_download(said):
    assert refused.refusal("quay.io/a/b:v1", said) is None


def test_an_address_with_404_in_it_is_no_404():
    assert refused.refusal("quay.io/a/404:v1", 'pulling "quay.io/a/404:v1": ' + SAID[0][0])


def test_text_from_outside_stays_an_address():
    evil = "quay.io/a`b`[x](y)\n::error::<b>|$(id)/%0A" + "z" * 500 + "@sha256:1"
    why = refused.reason([refused.refusal(evil, SAID[0][0])])
    assert re.fullmatch(r"refused download: [A-Za-z0-9._:/-]{1,100} \(HTTP 429\)", why)


def test_many_refusals_are_one_short_line():
    why = refused.reason(["%s%d (HTTP 429)" % ("a" * 99, n % 5) for n in range(9)])
    assert why.count("(HTTP 429)") == 2 and why.endswith(", and 3 more") and len(why) <= 300
    assert refused.reason(["a (HTTP 429)", None]) == refused.reason([]) == ""


# --- the downloads of the tests themselves ---------------------------------------
ISO = ["gh", "release", "download", "v2.7.2", "--pattern", "*.iso.zst"]


@pytest.mark.parametrize("command, said, why", [
    (ISO, SAID[4][0], "github.com (broken connection)"),
    (["curl", "-fsSL", "-o", "x", "https://github.com/a/k4all-release.yaml?x=1"], SAID[6][0],
     "github.com/a/k4all-release.yaml (HTTP 504)"),
    (["docker", "pull", "-q", "kindest/node:v1.36.4@" + DIGEST], SAID[2][0],
     "kindest/node:v1.36.4 (HTTP 429)"),
    (ISO, "release not found", ""),
    (["curl", "https://github.com/a"], "curl: (22) The requested URL returned error: 404", ""),
    (["docker", "buildx", "imagetools", "inspect", "ghcr.io/a/b:v2.8.2", "--format", "{{json .}}"],
     "ERROR: " + SAID[1][0], "ghcr.io/a/b:v2.8.2 (HTTP 503)"),
    (["docker", "run", "ghcr.io/a/b:v2.8.2"], SAID[2][0], ""),
    (["tar", "x"], SAID[2][0], ""),
])
def test_the_download_that_ended_the_step_is_the_reason(tmp_path, command, said, why):
    env = fakes(tmp_path, sleep="", **{command[0]: "cat >&2 <<'X'\n%s\nX\nexit 1" % said})
    env["RUNNER_TEMP"] = str(tmp_path)
    assert subprocess.run(["bash", DOWNLOAD, *command], env=env, check=False).returncode == 1
    got, summary, proc = run(tmp_path, REFUSED, "download", tmp_path / "download-failed")
    assert proc.returncode == 0 and got == ("refused download: " + why if why else "")
    assert ("`%s`" % got in summary and "::error " in proc.stdout) if why else summary == ""


@pytest.mark.parametrize("answer, env", [
    ("exit 0", {}), ("[ $n = 2 ]", {}), ("exit 1", {"DOWNLOAD_FAILED": ""}),
])
def test_a_download_that_ends_nothing_is_no_reason(tmp_path, answer, env):
    env = dict(fakes(tmp_path, sleep="", curl=answer), RUNNER_TEMP=str(tmp_path), **env)
    subprocess.run(["bash", DOWNLOAD, "curl", "https://github.com/a"], env=env, check=False)
    assert not (tmp_path / "download-failed").exists()
    assert run(tmp_path, REFUSED, "download", tmp_path / "download-failed")[0] == ""


# --- the cluster of the kind test --------------------------------------------------
# From run 51809508530: the operator, and the kubelet about the same pod.
LATE = ("rollout not complete after 10 minutes: deployment argocd/argocd-redis: 0 of 1 updated "
        "replicas are available (it exceeded its progress deadline); pod argocd-redis-1: "
        "container redis: ImagePullBackOff (image %s)" % REDIS)
LIMIT = ('Back-off pulling image "%s": ErrImagePull: failed to pull and unpack image "%s": failed '
         "to copy: httpReadSeeker: failed open: unexpected status from GET request to "
         "https://ecr-public.aws.com/v2/docker/library/redis/manifests/%s: 429 Too Many "
         "Requests\ntoomanyrequests: Data limit exceeded" % (REDIS, REDIS, DIGEST))
# From run 51827169506, and 50965509949.
CRD = "https://raw.githubusercontent.com/kubernetes-csi/external-snapshotter/v8.7.1/crd.yaml"
FETCH = "fetch %s: HTTP 503 from %s" % (CRD, CRD)
NO_CHART = ('pull chart: pull chart traefik: chart "traefik" version "42.4.999" not found in '
            "https://traefik.github.io/charts repository")
WHY_REDIS = "refused download: %s (HTTP 429)" % REDIS


def pod(name="argocd/argocd-redis-1", image=REDIS, message=LIMIT, owner="argocd-redis",
        reason="ImagePullBackOff", more=(), template="678cfc9cd7"):
    namespace, _, name = name.partition("/")
    return {"metadata": {"namespace": namespace, "name": name,
                         "labels": {"pod-template-hash": template},
                         "ownerReferences": [{"kind": "ReplicaSet",
                                              "name": "%s-%s" % (owner, template)}]},
            "status": {"phase": "Pending", "containerStatuses": [
                {"image": image, "ready": False,
                 "state": {"waiting": {"reason": reason, "message": message}}}, *more]}}


def ready(name="kube-system/coredns-1"):
    found = pod(name, owner="coredns")
    found["status"] = {"phase": "Running", "conditions": [{"type": "Ready", "status": "True"}]}
    return found


# In kind it is never Ready, with or without a refused image.
LVMD = pod("topolvm-system/topolvm-lvmd-0-a", "ghcr.io/topolvm/topolvm:0.40", "back-off 5m0s "
           "restarting failed container", "topolvm-lvmd-0", "CrashLoopBackOff")


def cluster(tmp_path, message=LATE, pods=(pod(),), other=None, timed_out=True, manifest=False,
            report=None):
    """Runs `kind-e2e.py refused` for a cluster where argocd says ``message``, None for an
    argocd that is Installed."""
    def status(text):
        return ({"state": "Installed", "installedVersion": "1"} if text is None
                else {"state": "Failed", "installedVersion": "", "message": text})
    spec = {"components": {"argocd": {"version": "1"}, "traefik": {"version": "1"}}}
    (tmp_path / "to.yaml").write_text(yaml.safe_dump({"spec": spec}))
    (tmp_path / "release.json").write_text(json.dumps({"spec": spec, "status": {
        "components": {"argocd": status(message), "traefik": status(other)}}}))
    (tmp_path / "pods.json").write_text(json.dumps({"items": [ready(), LVMD, *pods]}))
    if report is None:
        report = suite("Timed out after 900.001s.\nReleaseManifest never reached Ready=True\n"
                       "Expected\n    <string>: False" if timed_out else "Expected 200")
    (tmp_path / "suite.json").write_text(json.dumps(report))
    which = ["--manifest", tmp_path / "to.yaml"] if manifest else ["--report",
                                                                  tmp_path / "suite.json"]
    got, _, proc = run(tmp_path, KIND, "refused", *which, "--release", tmp_path / "release.json",
                       "--pods", tmp_path / "pods.json")
    assert proc.returncode == 0, proc.stderr
    return got


def suite(*messages, state="failed", more=None):
    """A report as ginkgo writes it with -ginkgo.json-report."""
    return [{"SuiteSucceeded": False, "SpecReports": [
        {"State": "passed", "LeafNodeText": "fine"},
        *[{"State": state, "Failure": {"Message": text}, "AdditionalFailures": more}
          for text in messages],
        {"State": "skipped", "Failure": {"Message": "Spec skipped because an earlier spec in "
                                                    "an ordered container failed"}}]}]


@pytest.mark.parametrize("manifest", [False, True])
def test_the_429_of_ecr_is_the_reason(tmp_path, manifest):
    assert cluster(tmp_path, manifest=manifest) == WHY_REDIS


def test_the_503_of_a_file_is_the_reason(tmp_path):
    assert cluster(tmp_path, FETCH, pods=()) == \
        "refused download: %s (HTTP 503)" % CRD[len("https://"):]


def test_two_refused_downloads_are_both_told(tmp_path):
    why = cluster(tmp_path, other=FETCH)
    assert REDIS in why and "raw.githubusercontent.com" in why


def test_the_upgrade_waits_with_other_words(tmp_path):
    assert cluster(tmp_path, report=suite(
        "Timed out after 1200.009s.\ncomponents not at their target state\nExpected")) == WHY_REDIS


def test_every_late_workload_needs_a_refused_image(tmp_path):
    two = LATE + " (and 1 more not rolled out)"
    assert cluster(tmp_path, two) == ""
    assert cluster(tmp_path, two, pods=[pod(), pod("argocd/argocd-redis-2")]) == ""
    # the old and the new pods of one Deployment
    assert cluster(tmp_path, two, pods=[pod(), pod("argocd/argocd-redis-2", template="5b8")]) == ""
    assert cluster(tmp_path, two, pods=[pod(), pod("other/argocd-server-1", owner="b")]) == ""
    assert cluster(tmp_path, two, pods=[pod(), pod("argocd/argocd-server-1", owner="b")]) \
        == WHY_REDIS


def test_the_first_ten_minutes_of_a_rollout_count_too(tmp_path):
    early = LATE.replace("rollout not complete after 10 minutes: ", "applied, rollout not complete: ")
    assert early != LATE and cluster(tmp_path, early) == WHY_REDIS
    assert cluster(tmp_path, early, pods=[pod(message=NOT_FOUND)]) == ""


NOT_FOUND = "rpc error: code = NotFound desc = ghcr.io/gpillon/plugin:0.5.999: not found"
RUNNING = {"image": "a", "ready": False, "state": {"running": {}}}
NO_NODE = {"metadata": {"namespace": "a", "name": "b"}, "status": {"phase": "Pending"}}


@pytest.mark.parametrize("change", [
    {"message": NO_CHART, "pods": ()},                          # it does not exist
    {"message": NO_CHART},                                      # that and a refused one
    {"message": "helm upgrade failed: i/o timeout"},
    {"message": ""},
    {"message": "Get \"https://a.b/c\": i/o timeout"},            # a call in the cluster
    {"message": LATE.replace("; pod argocd-redis-1: ", "; pod argocd-redis-9: ")},
    {"message": LATE.split("; pod")[0]},
    {"message": LATE + "; hook PostInstall failed"},
    {"message": "PostInstall failed; " + LATE},
    {"message": LATE, "other": NO_CHART},
    {"message": LATE, "other": "admission webhook denied the request"},
    {"pods": ()},
    {"pods": [pod(message=NOT_FOUND)]},
    {"pods": [pod(), pod("headlamp/headlamp-1", message=NOT_FOUND)]},
    {"pods": [pod(), pod("a/b", message="x", reason="CrashLoopBackOff")]},
    {"pods": [pod(more=[RUNNING])]},
    {"pods": [pod(), NO_NODE]},
    {"pods": [pod(), pod("topolvm-system/topolvm-lvmd-0-b", message=NOT_FOUND)]},
    {"message": None},                                          # it did not wait for a component
    {"timed_out": False},
    {"report": suite()},
    {"report": []},
    {"report": suite("Timed out after 1.0s.\nReleaseManifest never reached Ready=True\n", "x")},
    {"report": suite("Timed out after 1.0s.\nReleaseManifest never reached Ready=True\n",
                     state="timedout")},
    {"report": suite("Timed out after 1.0s.\nReleaseManifest never reached Ready=True\n",
                     more=[{"State": "failed"}])},
    {"report": suite("Timed out after 120.0s.\nExpected\n    <string>: 503\nto equal\n")},
], ids=str)
def test_in_doubt_it_is_a_real_failure(tmp_path, change):
    assert cluster(tmp_path, **change) == ""


def test_a_pod_whose_init_container_waits_is_explained(tmp_path):
    waits = pod(more=[{"image": "a", "ready": False,
                       "state": {"waiting": {"reason": "PodInitializing"}}}])
    done = {"image": "a", "ready": False, "state": {"terminated": {"exitCode": 0}}}
    waits["status"]["initContainerStatuses"] = [done]
    assert cluster(tmp_path, pods=[waits]) == WHY_REDIS
    done["state"]["terminated"]["exitCode"] = 1
    assert cluster(tmp_path, pods=[waits]) == ""


def test_a_settled_cluster_or_none_has_no_reason(tmp_path):
    assert cluster(tmp_path, None, pods=(), manifest=True) == ""
    assert cluster(tmp_path, None, manifest=True) == WHY_REDIS      # a pod alone, later
    (tmp_path / "pods.json").write_text("{}")
    assert run(tmp_path, KIND, "refused", "--manifest", tmp_path / "to.yaml", "--release",
               tmp_path / "release.json", "--pods", tmp_path / "pods.json")[0] == ""


# --- the workflows ---------------------------------------------------------------
def workflow(name):
    with open(os.path.join(WORKFLOWS, name), encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def job_step(name, job, step_id):
    return next(s for s in workflow(name)["jobs"][job]["steps"] if s.get("id") == step_id)


@pytest.mark.parametrize("suite_ended, settled, asked", [
    ("failure", "skipped", "suite"), ("success", "failure", "settled"),
    ("skipped", "skipped", "download"), ("success", "success", "download"),
])
def test_the_kind_test_asks_about_the_step_that_failed(tmp_path, suite_ended, settled, asked):
    env = fakes(tmp_path, python3="", kubectl="echo {}")
    env.update(RUNNER_TEMP=str(tmp_path), SUITE=suite_ended, SETTLED=settled)
    step = job_step("kind-e2e.yaml", "kind-e2e", "refused")
    assert subprocess.run(["bash", "-e", "-c", step["run"]], env=env, cwd=REPO,
                          check=False).returncode == 0
    asked_for = (tmp_path / "log").read_text()
    assert ("--report %s/suite.json" % tmp_path in asked_for) == (asked == "suite")
    assert ("--manifest operator/k4all/to.yaml" in asked_for) == (asked == "settled")
    assert ("refused.py download %s/download-failed" % tmp_path in asked_for) == \
        (asked == "download")


def test_the_reason_leaves_the_kind_test():
    doc = workflow("kind-e2e.yaml")
    job = doc["jobs"]["kind-e2e"]
    steps = [s.get("id") for s in job["steps"]]
    assert doc[True]["workflow_call"]["outputs"]["reason"]["value"] == \
        "${{ jobs.kind-e2e.outputs.reason }}"
    assert job["outputs"]["reason"] == "${{ steps.refused.outputs.reason }}"
    step = job_step("kind-e2e.yaml", "kind-e2e", "refused")
    assert step["if"].startswith("failure() && ")   # not of a job that was cancelled or is green
    assert step["env"] == {"SUITE": "${{ steps.suite.outcome }}",
                           "SETTLED": "${{ steps.settled.outcome }}"}
    assert steps.index("suite") < steps.index("settled") < steps.index("refused")
    assert '-ginkgo.json-report="$RUNNER_TEMP/suite.json"' in \
        job_step("kind-e2e.yaml", "kind-e2e", "suite")["run"]


def why(directory, name, result="failure", attempt=2, reason="refused download: a (HTTP 429)"):
    (directory / name).mkdir(parents=True)
    (directory / name / "why.json").write_text(json.dumps(
        {"id": name, "result": result, "attempt": attempt, "reason": reason}))


def of_jobs(tmp_path, *more, matrix=("fresh", "hop-v2.8.0", "hop-v2.7.2")):
    return run(tmp_path, REFUSED, "jobs", tmp_path / "why", "--attempt", 2, "--matrix",
               json.dumps([{"id": name} for name in matrix]), *more)[0]


def test_the_vm_test_has_a_reason_when_each_red_job_has(tmp_path):
    why(tmp_path / "why", "fresh", "success", attempt=1, reason="")
    why(tmp_path / "why", "hop-v2.8.0")
    assert of_jobs(tmp_path) == ""                                  # one job said nothing
    why(tmp_path / "why", "hop-v2.7.2", reason="refused download: b (timeout)")
    assert of_jobs(tmp_path) == "refused download: a (HTTP 429), b (timeout)"


def test_the_file_of_a_matrix_with_one_job_is_in_no_directory(tmp_path):
    # as download-artifact unpacks a single artifact since its v5: the sync has one job
    why(tmp_path, "why")
    assert of_jobs(tmp_path, matrix=["why"]) == "refused download: a (HTTP 429)"
    assert of_jobs(tmp_path, matrix=["why", "fresh"]) == ""


@pytest.mark.parametrize("change", [
    {"reason": ""}, {"result": "cancelled"}, {"attempt": 1}, {"result": "success"},
])
def test_one_red_job_without_a_reason_is_enough(tmp_path, change):
    why(tmp_path / "why", "fresh", **change)
    if change.get("result") != "success":
        why(tmp_path / "why", "hop-v2.8.0")
    assert of_jobs(tmp_path, matrix=[p.name for p in (tmp_path / "why").iterdir()]) == ""


def test_the_jobs_of_another_vm_test_in_the_run_do_not_count(tmp_path):
    # vm-test-weekly.yaml calls it twice, with one name for the evidence
    why(tmp_path / "why", "sync-v2.8.1", reason="")
    why(tmp_path / "why", "fresh")
    assert of_jobs(tmp_path, matrix=["fresh"]) == "refused download: a (HTTP 429)"
    assert of_jobs(tmp_path, matrix=["sync-v2.8.1"]) == ""


def test_the_graph_of_the_vm_test_can_be_refused_too(tmp_path):
    assert of_jobs(tmp_path, "--plan", "refused download: c (timeout)", matrix=()) == \
        "refused download: c (timeout)"
    assert run(tmp_path, REFUSED, "jobs", tmp_path, "--attempt", 1, "--matrix", "")[0] == ""


def test_the_reason_leaves_the_vm_test(tmp_path):
    doc = workflow("vm-test.yaml")
    plan, vm, last = (doc["jobs"][name] for name in ("plan", "vm", "refused"))
    assert doc[True]["workflow_call"]["outputs"]["reason"]["value"] == \
        "${{ jobs.refused.outputs.reason }}"
    assert (last["needs"], last["if"]) == (["plan", "vm"], "failure()")
    for job in (plan, last):
        assert job["outputs"]["reason"] == "${{ steps.refused.outputs.reason }}"
    for name, job in (("plan", plan), ("vm", vm)):
        step = job_step("vm-test.yaml", name, "refused")
        assert step["if"] == "failure()"
        assert 'refused.py download "$RUNNER_TEMP/download-failed"' in step["run"]
        downloads = [n for n, s in enumerate(job["steps"]) if re.search(
            r"download\.sh|fetch-iso\.sh", s.get("run", ""))]
        assert downloads and max(downloads) < job["steps"].index(step)
    # what a job leaves is what the last job reads
    leaves = next(s for s in vm["steps"] if s.get("name") == "Leave what this job knows")
    assert leaves["if"] == "always()"
    assert leaves["env"] == {"ID": "${{ matrix.id }}", "RESULT": "${{ job.status }}",
                             "REASON": "${{ steps.refused.outputs.reason }}"}
    env = dict(os.environ, RUNNER_TEMP=str(tmp_path / "x"), GITHUB_RUN_ATTEMPT="2", ID="fresh",
               RESULT="failure", REASON="refused download: a (HTTP 429)")
    subprocess.run(["bash", "-e", "-c", leaves["run"]], env=env, check=True)
    (tmp_path / "why").mkdir()
    (tmp_path / "x" / "why").rename(tmp_path / "why" / "vm-test-why-fresh")
    assert of_jobs(tmp_path, matrix=["fresh"]) == "refused download: a (HTTP 429)"
    up = vm["steps"][vm["steps"].index(leaves) + 1]
    down = next(s for s in last["steps"] if "download-artifact" in s.get("uses", ""))
    assert up["if"] == "always()" and up["with"]["overwrite"] is True
    assert up["with"]["name"] == down["with"]["pattern"].replace("*", "${{ matrix.id }}")
    ask = job_step("vm-test.yaml", "refused", "refused")
    assert ask["env"] == {"PLAN": "${{ needs.plan.outputs.reason }}",
                          "MATRIX": "${{ needs.plan.outputs.matrix }}"}
    assert '--attempt "$GITHUB_RUN_ATTEMPT"' in ask["run"]


def test_a_download_that_does_not_end_its_step_leaves_nothing():
    # the only one: with the graph of the Latest release the plan goes on without the
    # digest of the tag (test_published_checks.py)
    lines = [line for name in ("kind-e2e.yaml", "vm-test.yaml")
             for job in workflow(name)["jobs"].values() for s in job["steps"]
             for line in s.get("run", "").splitlines()
             if re.search("download\\.sh|DOWNLOAD_FAILED|\\|\\| TAGGED=", line)]
    assert [line.strip() for line in lines if re.search("DOWNLOAD_FAILED=|TAGGED=", line)] == \
        ['TAGGED=$(DOWNLOAD_FAILED= tagged_or_rehearsed) || TAGGED=""']
