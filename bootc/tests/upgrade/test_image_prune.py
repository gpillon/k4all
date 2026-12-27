"""k4all-image-prune: a hop's old images leave the node, needed ones never
do (#220).

The script runs for real against a fake root, with a fake crictl and a fake
kubectl that answer from one JSON file.
"""

import datetime
import importlib.machinery
import importlib.util
import json
import os
import re
import subprocess
import sys
import textwrap
import types

import pytest

from conftest import REPO

BOOTC = os.path.join(REPO, "bootc")
SCRIPT = os.path.join(BOOTC, "overlay", "usr", "local", "bin", "k4all-image-prune")

# The script counts its looks by the day. One day for all runs of a test, also over midnight.
DAY = datetime.date(2027, 1, 1)
ON_THE_DAY = textwrap.dedent("""\
    import datetime, runpy, sys
    class Date(datetime.date):
        today = classmethod(lambda cls: cls.fromisoformat("%s"))
    datetime.date = Date
    del sys.argv[0]
    runpy.run_path(sys.argv[0], run_name="__main__")
    """) % DAY

FAKE = textwrap.dedent("""\
    #!%s
    import json, os, sys
    path = os.environ["FAKE_NODE"]
    node = json.load(open(path))
    tool, args = os.path.basename(sys.argv[0]), sys.argv[1:]
    def out(data):
        print(json.dumps(data)); sys.exit(0)
    def fail(text):
        print(text, file=sys.stderr); sys.exit(1)
    if tool in node["broken"]:
        fail("connection refused")
    if tool == "kubectl":
        assert args[0] == "--kubeconfig" and args[1].endswith("/etc/kubernetes/kubelet.conf")
        if "whoami" in args:
            out({"status": {"userInfo": {"username": node["user"]}}})
        if "node" in args:
            assert args[args.index("node") + 1] == "n1"
            out({"spec": {"unschedulable": node["cordoned"]}, "status": {"conditions": [
                {"type": "Ready", "status": node["ready"]}]}})
        assert "spec.nodeName=n1" in args
        if node["later"]:       # what happens after the first list of pods
            later = node.pop("later")
            node["later"] = None
            pods = node["pods"]
            state = later.pop("state", None)
            if state:
                open(os.environ["K4ALL_ROOT"] + "/var/lib/k4all/upgrade/state.json",
                     "w").write(json.dumps(state))
            node.update(later)
            json.dump(node, open(path, "w"))
            out({"items": [{"spec": s} for s in pods]})
        out({"items": [{"spec": s} for s in node["pods"]]})
    if "images" in args:
        out({"images": node["images"]})
    if "ps" in args:
        assert "-a" in args
        out({"containers": node["containers"]})
    if "inspecti" in args:
        ref = args[-1]
        if ref in node["errors"]:
            fail(node["errors"][ref])
        for i in node["images"]:
            if "docker.io/library/" + ref in i["repoTags"]:
                out({"status": {"id": i["id"]}})
        fail('no such image "%%s" present' %% ref)
    if "version" in args:
        sys.exit(1 if node["dead"] else 0)
    if "rmi" in args:
        if args[-1] == node["refuses"]:
            fail("image is in use by a container")
        node["images"] = [i for i in node["images"] if i["id"] != args[-1]]
        json.dump(node, open(path, "w")); sys.exit(0)
    fail("unexpected: %%s" %% args)
    """)


def image(name, **extra):
    return dict({"id": "id-" + re.split(r"[/:]", name)[-2], "size": "1048576",
                 "repoTags": [name], "repoDigests": [], "pinned": False}, **extra)


OLD, NEW = image("quay.io/x/old:v1"), image("quay.io/x/new:v2")
NEW_POD = {"containers": [{"image": "quay.io/x/new:v2"}]}
LEDGER = "var/lib/k4all/image-prune.json"
STATE = "var/lib/k4all/upgrade/state.json"


def hops(*names, **state):
    """k4all-upgrade's state after these hops, as its commit() writes it."""
    return dict({"phase": "DONE", "history": [
        {"from": "v0", "to": n, "result": "ok", "at": "2027-01-02T03:04:05+00:00"}
        for n in names]}, **state)


class Node:
    def __init__(self, tmp_path):
        self.root = tmp_path / "root"
        (self.root / "var/lib/containers").mkdir(parents=True)
        self.bin = tmp_path / "bin"
        self.bin.mkdir()
        for tool in ("crictl", "kubectl"):
            (self.bin / tool).write_text(FAKE % sys.executable)
            (self.bin / tool).chmod(0o755)
        self.file = tmp_path / "node.json"
        (self.root / "run").mkdir()
        self.set(images=[OLD, NEW], pods=[NEW_POD], containers=[
            {"image": {"image": NEW["id"]}, "imageRef": NEW["id"]}],
            cordoned=False, ready="True", broken=[], refuses="", errors={},
            dead=False, later=None, user="system:node:n1")
        self.state(hops("v1"))

    def set(self, **values):
        data = json.loads(self.file.read_text()) if self.file.exists() else {}
        data.update(values)
        self.file.write_text(json.dumps(data))

    def write(self, path, text):
        full = self.root / path
        full.parent.mkdir(parents=True, exist_ok=True)
        full.write_text(text)

    def ids(self):
        return {i["id"] for i in json.loads(self.file.read_text())["images"]}

    def state(self, data):
        self.write(STATE, json.dumps(data))

    def run(self, *args, rc=0):
        # --used-percent 0: how full the test machine is does not matter
        got = subprocess.run(
            [sys.executable, "-c", ON_THE_DAY, SCRIPT, "--used-percent", "0", *args],
            env={"PATH": str(self.bin), "K4ALL_ROOT": str(self.root),
                 "FAKE_NODE": str(self.file)},
            capture_output=True, text=True, check=False)
        assert got.returncode == rc, got.stdout + got.stderr
        return got.stdout + got.stderr

    def ledger(self):
        path = self.root / LEDGER
        return json.loads(path.read_text()) if path.exists() else None

    def days_pass(self, days=1):
        """The last look was made that many days earlier."""
        for name in (LEDGER, "run/k4all-image-prune.json"):
            path = self.root / name
            if path.is_file():
                data = json.loads(path.read_text())
                if data["last"]:
                    day = datetime.date.fromisoformat(data["last"])
                    data["last"] = (day - datetime.timedelta(days=days)).isoformat()
                    path.write_text(json.dumps(data))

    def look(self, times, *args):
        """That many daily runs; what the last one said."""
        for _ in range(times):
            text = self.run(*args)
            self.days_pass()
        return text


@pytest.fixture
def node(tmp_path):
    return Node(tmp_path)


# --- the default: one pass after a hop ---------------------------------------
def test_one_pass_after_three_looks_then_idle_until_the_next_hop(node):
    assert "look 2, a pass from look 3 on, after the hop v0 -> v1" in node.look(2)
    assert OLD["id"] in node.ids()
    assert "removed quay.io/x/old:v1" in node.look(1)
    assert node.ids() == {NEW["id"]}

    node.set(images=[OLD, NEW])         # unused again, but no hop
    assert node.look(5).startswith("idle: the pass after the hop v0 -> v1")
    assert OLD["id"] in node.ids()

    node.state(hops("v1", "v2"))
    node.look(2)
    assert OLD["id"] in node.ids()
    node.look(1)
    assert OLD["id"] not in node.ids()


@pytest.mark.parametrize("state", [
    None, {"phase": "DONE"}, {"phase": "DONE", "history": []},
    {"phase": "DONE", "history": [
        {"from": "v1", "to": "v2", "result": "abandoned", "at": "x"},
        {"from": "v1", "to": "v2", "result": "replanned", "at": "x"}]},
])
def test_a_node_that_never_finished_a_hop_loses_nothing(node, state):
    if state is None:
        (node.root / STATE).unlink()
    else:
        node.state(state)
    assert node.look(5) == "idle: no hop has finished on this node\n"
    assert OLD["id"] in node.ids()
    assert node.ledger() is None


def test_an_entry_after_the_hop_does_not_hide_it(node):
    state = hops("v1")
    state["history"].append({"from": "v1", "to": "v2", "result": "dropped", "at": "x"})
    node.state(state)
    node.look(3)
    assert OLD["id"] not in node.ids()


def test_the_key_is_what_k4all_upgrade_writes():
    # commit() of the tool: a rename there would leave this script idle.
    with open(os.path.join(os.path.dirname(SCRIPT), "k4all-upgrade"),
              encoding="utf-8") as fh:
        text = fh.read()
    commit = text[text.index("    def commit(self, state):"):]
    commit = commit[:commit.index("    # --- rollback")]
    assert re.search(r'state\["history"\]\.append\(\{"from": hop\["from"\], "to": '
                     r'hop\["to"\],\s+"result": "ok",\s+"at": ', commit)
    assert 'STATE_DIR = "/var/lib/k4all/upgrade"' in text


def test_a_hop_during_the_count_starts_it_again(node):
    node.look(2)
    node.state(hops("v1", "v2"))
    node.look(2)
    assert OLD["id"] in node.ids()
    node.look(1)
    assert OLD["id"] not in node.ids()


def test_a_pass_with_room_enough_is_a_pass(node, monkeypatch, capsys):
    script = load(node, monkeypatch, [50])
    for _ in range(3):
        assert script.main([]) == 0
        node.days_pass()
    assert OLD["id"] in node.ids()
    assert script.main([]) == 0
    assert "idle: " in capsys.readouterr().out.splitlines()[-1]


# --- the count ----------------------------------------------------------------
def test_runs_on_one_day_count_once(node):
    for _ in range(5):
        node.run()
    assert OLD["id"] in node.ids()
    assert node.ledger()["looks"] == 1


def test_a_use_in_between_keeps_the_image(node):
    node.look(1)
    node.set(pods=[NEW_POD, {"containers": [{"image": "quay.io/x/old:v1"}]}])
    node.look(1)
    node.set(pods=[NEW_POD])
    node.look(1)
    assert OLD["id"] in node.ids()


@pytest.mark.parametrize("gap", [2, 30, -1])
def test_a_gap_starts_the_count_again(node, gap):
    # off, or a clock that went back
    node.look(1)
    node.run()
    node.days_pass(gap)
    node.look(2)
    assert OLD["id"] in node.ids()
    node.look(1)
    assert OLD["id"] not in node.ids()


def test_a_skip_starts_the_count_again(node):
    node.look(2)
    node.set(cordoned=True)
    assert node.run().startswith("skipped, nothing removed: ")
    node.set(cordoned=False)
    node.look(2)
    assert OLD["id"] in node.ids()
    node.look(1)
    assert OLD["id"] not in node.ids()


def test_a_ledger_that_cannot_be_written_does_not_stop_the_count(node):
    # /var is full: the .tmp cannot be written
    (node.root / (LEDGER + ".tmp")).mkdir(parents=True)
    assert "WARNING: cannot write " in node.look(2)
    node.look(1)
    assert OLD["id"] not in node.ids()
    assert node.run().splitlines()[-1].startswith("idle: ")
    (node.root / (LEDGER + ".tmp")).rmdir()
    node.state(hops("v1", "v2"))
    node.run()
    assert node.ledger()["looks"] == 1
    assert not (node.root / "run/k4all-image-prune.json").exists()


def test_no_ledger_anywhere_is_no_traceback(node):
    (node.root / (LEDGER + ".tmp")).mkdir(parents=True)
    (node.root / "run/k4all-image-prune.json.tmp").mkdir()
    assert node.run("--always", "--days", "1").count("WARNING: cannot write ") == 2
    assert OLD["id"] not in node.ids()


# --- --always and --now ---------------------------------------------------------
def test_always_needs_no_hop_and_goes_on(node):
    (node.root / STATE).unlink()
    node.look(3, "--always")
    assert OLD["id"] not in node.ids()
    node.set(images=[OLD, NEW])
    node.look(3, "--always")
    assert OLD["id"] not in node.ids()


def test_always_removes_the_longest_unused_first(node):
    first = image("quay.io/x/zzz:v0")
    node.set(images=[first, NEW])
    node.look(1, "--always")
    node.set(images=[OLD, first, NEW])
    text = node.look(3, "--always")
    assert "removed quay.io/x/old:v1" in text and first["id"] not in node.ids()
    node.set(images=[first, NEW])
    (node.root / LEDGER).unlink()
    node.look(1, "--always")
    node.set(images=[OLD, first, NEW])
    node.look(1, "--always")
    lines = node.look(1, "--always", "--days", "2").splitlines()
    assert [x.split()[1] for x in lines if x.startswith("removed quay")] \
        == ["quay.io/x/zzz:v0", "quay.io/x/old:v1"]


def test_now_removes_at_once_and_leaves_the_count_alone(node):
    node.look(1)
    before = node.ledger()
    assert "removed quay.io/x/old:v1" in node.run("--now")
    assert node.ids() == {NEW["id"]}
    assert node.ledger() == before


def test_a_dry_run_changes_nothing(node):
    assert "would remove quay.io/x/old:v1 [id-old]" in node.run("--now", "--dry-run")
    node.run("--dry-run")
    node.run("--always", "--days", "1", "--dry-run")
    assert OLD["id"] in node.ids()
    assert node.ledger() is None


@pytest.mark.parametrize("args", [
    ["--days", "0"], ["--days", "-1"], ["--days", "x"], ["--used-percent", "101"],
    ["--used-percent", "-1"], ["--now", "--always"],
])
def test_bad_arguments_are_refused(node, args):
    assert "error: " in node.run(*args, rc=2)


# --- what is used ---------------------------------------------------------------
@pytest.mark.parametrize("spec", [
    {"containers": [{"image": "quay.io/x/old:v1"}]},
    {"initContainers": [{"image": "quay.io/x/old:v1"}]},
    {"ephemeralContainers": [{"image": "quay.io/x/old:v1"}]},
    {"volumes": [{"name": "v", "image": {"reference": "quay.io/x/old:v1"}}]},
])
def test_a_pod_without_containers_yet_keeps_its_image(node, spec):
    # right after a boot, or behind a volume that does not come
    node.set(pods=[spec])
    node.run("--now")
    assert OLD["id"] in node.ids()


def test_cri_o_resolves_a_short_name(node):
    node.set(images=[image("docker.io/library/nginx:1")],
             pods=[{"containers": [{"image": "nginx:1"}, {"image": "gone:1"}]}])
    node.run("--now")
    assert node.ids() == {"id-nginx"}


@pytest.mark.parametrize("container", [
    {"image": {"image": "quay.io/x/old:v1"}, "state": "CONTAINER_EXITED"},
    # its tag has moved to another image since
    {"image": {"image": "quay.io/x/moved:v1"}, "imageRef": "quay.io/x/old@sha256:aa"},
    {"image": {"image": "quay.io/x/moved:v1"}, "imageRef": "", "imageId": "id-old"},
])
def test_a_container_keeps_its_image(node, container):
    node.set(images=[dict(OLD, repoDigests=["quay.io/x/old@sha256:aa"]), NEW],
             containers=[container])
    node.run("--now")
    assert OLD["id"] in node.ids()


@pytest.mark.parametrize("path", [
    "etc/kubernetes/manifests/kube-vip.yaml", "etc/kubernetes/manifests/mine.yml",
    # the /etc of the deployment a rollback boots
    "sysroot/ostree/deploy/default/deploy/abc.0/etc/kubernetes/manifests/etcd.yaml",
])
@pytest.mark.parametrize("text", [
    "spec:\n  containers:\n  - image: quay.io/x/old:v1\n    name: a\n",
    "spec:\n  volumes:\n  - image:\n      reference: 'quay.io/x/old:v1'\n",
])
def test_static_pods_of_every_deployment_keep_their_images(node, path, text):
    node.write(path, text)
    node.run("--now")
    assert OLD["id"] in node.ids()


def test_pinned_and_local_images_stay(node):
    keep = [image("registry.k8s.io/pause:3.10", pinned=True), image("localhost/mine:1")]
    node.set(images=keep + [OLD])
    node.run("--now")
    assert node.ids() == {i["id"] for i in keep}


@pytest.mark.parametrize("names", [
    # as CRI-O lists what the operator pins with a tag and a digest
    {"repoTags": [], "repoDigests": ["docker.io/library/busybox@sha256:47e8",
                                     "docker.io/library/busybox@sha256:ab3c"]},
    {"repoTags": ["docker.io/library/busybox:1.37-musl"]},
])
@pytest.mark.parametrize("args", [["--now"], ["--always", "--days", "1"]])
def test_the_operators_runner_image_stays_between_its_pods(node, names, args):
    runner = dict(image("docker.io/library/busybox:1"), **names)
    others = [image("docker.io/library/busybox-extra:1"), image("quay.io/library/busybox:1")]
    others[1]["id"] = "id-other-registry"
    node.set(images=[runner, OLD, NEW] + others)
    node.run(*args)
    assert node.ids() == {runner["id"], NEW["id"]}


def containerfile_archives():
    """(the image as the Containerfile names it, its archive), for each image
    of its list: the names are the Containerfile's own."""
    with open(os.path.join(BOOTC, "Containerfile"), encoding="utf-8") as fh:
        text = fh.read()
    refs = re.findall(r'echo "([^"]+)" >> /tmp/k8s-images\.txt', text)
    assert len(refs) == text.count(">> /tmp/k8s-images.txt") == 3
    refs = [re.sub(r"\$\{\w+\}", "v1.2.3", r) for r in refs]
    # what `kubeadm config images list` prints
    refs += ["registry.k8s.io/kube-apiserver:v1.36.8", "registry.k8s.io/coredns/coredns:v1.14.2",
             "registry.k8s.io/pause:3.10.2", "registry.k8s.io/etcd:3.7.0-0"]
    [tr] = re.findall(r"""file="\$\(printf '%s' "\$img" \| (tr '[^']+' '[^']+')\)\"""", text)
    assert "docker-archive:/usr/local/share/k4all-images/${file}.tar:${img}" in text
    files = subprocess.run(["bash", "-c", tr], input="\n".join(refs), text=True,
                           capture_output=True, check=True).stdout.split("\n")
    return list(zip(refs, [f + ".tar" for f in files]))


@pytest.mark.parametrize("where", [
    "", "sysroot/ostree/deploy/default/deploy/abc.0/"], ids=["booted", "rollback"])
def test_the_images_every_deployment_ships_stay(node, where):
    # As the store lists them: a docker.io name of one part is in library/.
    archives = containerfile_archives()
    keep = [image(re.sub(r"^docker\.io/([^/]+)$", r"docker.io/library/\1", ref))
            for ref, _ in archives]
    assert "docker.io/library/traefik:v1.2.3" in [i["repoTags"][0] for i in keep]
    for _, name in archives:
        node.write(where + "usr/local/share/k4all-images/" + name, "")
    node.set(images=keep + [OLD])
    node.run("--now")
    assert node.ids() == {i["id"] for i in keep}


# --- a run that cannot tell -------------------------------------------------------
CANNOT_TELL = [
    {"ready": "Unknown"}, {"cordoned": True}, {"broken": ["kubectl"]},
    {"broken": ["crictl"]}, {"pods": []}, {"user": "kubernetes-admin"},
    {"pods": [{"containers": [{"image": "a:1"}]}], "errors": {"a:1": "DeadlineExceeded"}},
    {"pods": [{"containers": [{"image": "a:1"}]}], "errors": {"a:1": "refused"},
     "dead": True},
]


@pytest.mark.parametrize("change", CANNOT_TELL)
def test_a_run_that_cannot_tell_removes_nothing(node, change):
    node.set(**change)
    assert "skipped, nothing removed: " in node.run("--always", "--days", "1")
    text = node.run("--now", rc=1)
    assert "REFUSED, nothing removed: " in text
    assert OLD["id"] in node.ids()
    assert node.ledger() is None


def test_a_kubeconfig_of_another_user_is_refused_by_name(node):
    node.set(user="kubernetes-admin")
    assert "kubelet.conf is of 'kubernetes-admin', not of a node" in node.run("--now", rc=1)


def test_a_name_cri_o_cannot_read_does_not_silence_the_node(node):
    mine = image("quay.io/x/typo:v1")
    node.set(images=[OLD, NEW, mine], errors={"quay.io/X/Typo:v1": "invalid reference format"},
             pods=[NEW_POD, {"containers": [{"image": "quay.io/X/Typo:v1"}]}])
    text = node.run("--now")
    assert "WARNING: CRI-O cannot read the image name 'quay.io/X/Typo:v1'" in text
    assert node.ids() == {NEW["id"], mine["id"]}


@pytest.mark.parametrize("phase, goes", [
    ("IDLE", True), ("DONE", True), ("PREFLIGHT", True), ("BACKUP", False),
    ("STAGE", False), ("PRE_REBOOT", False), ("DRAIN", False), ("REBOOT", False),
    ("ROLLBACK_REBOOT", False), ("SYNC", False), ("COMMIT", False), ("NEW", False),
])
def test_a_hop_past_its_preflight_stops_the_run(node, phase, goes):
    node.state(hops("v1", phase=phase, hold={"reason": "x"}))
    text = node.run("--now", rc=0 if goes else 1)
    assert (OLD["id"] not in node.ids()) == goes
    assert goes or "a hop is in its phase %s" % phase in text


@pytest.mark.parametrize("text", ["[]", "null", "{"])
def test_a_state_that_cannot_be_read_stops_the_run(node, text):
    node.write(STATE, text)
    assert node.run().startswith("skipped, nothing removed: ")
    node.run("--now", rc=1)
    assert OLD["id"] in node.ids()


# --- during the pass ----------------------------------------------------------------
def test_a_pod_that_comes_during_the_pass_keeps_its_image(node):
    node.set(later={"pods": [NEW_POD, {"containers": [{"image": "quay.io/x/old:v1"}]}]})
    assert "kept quay.io/x/old:v1" in node.run("--now")
    assert OLD["id"] in node.ids()


def test_a_hop_that_starts_during_the_pass_stops_it(node):
    node.set(later={"state": hops("v1", phase="STAGE")})
    assert "REFUSED, nothing removed: a hop is in its phase STAGE" in node.run("--now", rc=1)
    assert OLD["id"] in node.ids()


def test_a_pass_that_stops_says_what_it_removed(node, monkeypatch, capsys):
    other = image("quay.io/x/older:v0")
    node.set(images=[OLD, other, NEW])
    script = load(node, monkeypatch, [90])
    real, states = script.upgrade_state, []

    def state():
        states.append(1)
        if len(states) == 3:        # the run's own, the first image, the second
            node.set(cordoned=True)
        return real()
    monkeypatch.setattr(script, "upgrade_state", state)
    assert script.main(["--always", "--days", "1"]) == 0
    assert "skipped, stopped after 1 images removed: the node is cordoned" \
        in capsys.readouterr().out
    assert len(node.ids()) == 2


def test_an_image_cri_o_refuses_to_remove_does_not_stop_the_others(node):
    other = image("quay.io/x/older:v0")
    node.set(images=[OLD, other, NEW], refuses=OLD["id"])
    assert "cannot remove quay.io/x/old:v1" in node.run("--now", rc=1)
    assert node.ids() == {OLD["id"], NEW["id"]}


def load(node, monkeypatch, used):
    """The script in this process, on a filesystem that is ``used`` percent
    full: one value for each read, the last one for the rest."""
    monkeypatch.setenv("K4ALL_ROOT", str(node.root))
    monkeypatch.setenv("FAKE_NODE", str(node.file))
    monkeypatch.setenv("PATH", str(node.bin))
    loader = importlib.machinery.SourceFileLoader("k4all_image_prune", SCRIPT)
    script = importlib.util.module_from_spec(
        importlib.util.spec_from_loader("k4all_image_prune", loader))
    loader.exec_module(script)
    monkeypatch.setattr(script, "datetime", types.SimpleNamespace(
        date=types.SimpleNamespace(today=lambda: DAY), timedelta=datetime.timedelta))
    left = list(used)
    monkeypatch.setattr(script, "used_percent",
                        lambda: left.pop(0) if len(left) > 1 else left[0])
    # pytest's own stdout cannot be reconfigured
    monkeypatch.setattr(script.sys, "stdout", Out(script.sys.stdout), raising=False)
    return script


class Out:
    def __init__(self, real):
        self.write, self.flush = real.write, real.flush

    def reconfigure(self, **options):
        assert options == {"line_buffering": True}


@pytest.mark.parametrize("used, left", [
    ([59.9], 3), ([60, 60, 59.9], 2), ([80, 80, 70, 59], 1), ([80], 0)])
def test_the_pass_stops_below_60_percent(node, monkeypatch, used, left):
    olds = [image("quay.io/x/old%d:v1" % n) for n in range(3)]
    node.set(images=olds + [NEW])
    script = load(node, monkeypatch, used)
    assert script.main(["--always", "--days", "1"]) == 0
    assert len(node.ids() - {NEW["id"]}) == left


def test_the_timer_is_installed_and_enabled():
    with open(os.path.join(BOOTC, "Containerfile"), encoding="utf-8") as fh:
        assert "systemctl enable k4all-image-prune.timer" in fh.read()
    for unit, line in (("timer", "WantedBy=timers.target"), ("timer", "Persistent=false"),
                       ("service", "ExecStart=/usr/local/bin/k4all-image-prune")):
        with open(os.path.join(BOOTC, "systemd", "k4all-image-prune." + unit),
                  encoding="utf-8") as fh:
            assert line in fh.read().splitlines()
