"""k4all-image-prune: old images leave the node, needed ones never do (#220).

The script runs for real against a fake root, with a fake crictl and a fake
kubectl that answer from one JSON file.
"""

import datetime
import json
import os
import re
import subprocess
import sys
import textwrap

import pytest

from conftest import REPO

BOOTC = os.path.join(REPO, "bootc")
SCRIPT = os.path.join(BOOTC, "overlay", "usr", "local", "bin", "k4all-image-prune")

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
        if "whoami" in args:
            out({"status": {"userInfo": {"username": "system:node:n1"}}})
        if "node" in args:
            assert args[args.index("node") + 1] == "n1"
            out({"spec": {"unschedulable": node["cordoned"]}, "status": {"conditions": [
                {"type": "Ready", "status": node["ready"]}]}})
        assert "spec.nodeName=n1" in args
        out({"items": [{"spec": s} for s in node["pods"]]})
    if "images" in args:
        out({"images": node["images"]})
    if "ps" in args:
        assert "-a" in args
        out({"containers": node["containers"]})
    if "inspecti" in args:
        ref = args[-1]
        if ref == node["unresolvable"]:
            fail("deadline exceeded")
        for i in node["images"]:
            if "docker.io/library/" + ref in i["repoTags"]:
                out({"status": {"id": i["id"]}})
        fail('no such image "%%s" present' %% ref)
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
        self.set(images=[OLD, NEW], pods=[], containers=[
            {"image": {"image": NEW["id"]}, "imageRef": NEW["id"]}],
            cordoned=False, ready="True", broken=[], refuses="", unresolvable="")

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

    def run(self, *args):
        # --used-percent 0: how full the test machine is does not matter
        got = subprocess.run(
            [sys.executable, SCRIPT, "--used-percent", "0", *args],
            env={"PATH": str(self.bin), "K4ALL_ROOT": str(self.root),
                 "FAKE_NODE": str(self.file)},
            capture_output=True, text=True, check=False)
        assert got.returncode == 0, got.stderr
        return got.stdout

    def a_day_passes(self):
        """Every count was made a day earlier."""
        path = self.root / "var/lib/k4all/image-prune.json"
        data = json.loads(path.read_text())
        for entry in data.values():
            day = datetime.date.fromisoformat(entry["last"])
            entry["last"] = (day - datetime.timedelta(days=1)).isoformat()
        path.write_text(json.dumps(data))


@pytest.fixture
def node(tmp_path):
    return Node(tmp_path)


def test_an_image_goes_after_three_days_unused(node):
    for _ in range(2):
        node.run()
        assert OLD["id"] in node.ids()
        node.a_day_passes()
    assert "removed quay.io/x/old:v1" in node.run()
    assert node.ids() == {NEW["id"]}


def test_runs_on_one_day_count_once(node):
    for _ in range(5):
        node.run()
    assert OLD["id"] in node.ids()


def test_a_use_in_between_starts_the_count_again(node):
    node.run()
    node.a_day_passes()
    node.run()
    node.set(pods=[{"containers": [{"image": "quay.io/x/old:v1"}]}])
    node.a_day_passes()
    node.run()
    node.set(pods=[])
    node.a_day_passes()
    node.run()
    assert OLD["id"] in node.ids()


def test_nothing_goes_while_there_is_room(node):
    assert "1 unused, 1 of them" in node.run("--days", "1", "--used-percent", "100.1")
    assert OLD["id"] in node.ids()


def test_a_dry_run_changes_nothing(node):
    assert "would remove quay.io/x/old:v1" in node.run("--days", "1", "--dry-run")
    assert OLD["id"] in node.ids()
    assert not (node.root / "var/lib/k4all/image-prune.json").exists()


@pytest.mark.parametrize("spec", [
    {"containers": [{"image": "quay.io/x/old:v1"}]},
    {"initContainers": [{"image": "quay.io/x/old:v1"}]},
    {"ephemeralContainers": [{"image": "quay.io/x/old:v1"}]},
    {"volumes": [{"name": "v", "image": {"reference": "quay.io/x/old:v1"}}]},
])
def test_a_pod_without_containers_yet_keeps_its_image(node, spec):
    # right after a boot, or behind a volume that does not come
    node.set(pods=[spec])
    node.run("--days", "1")
    assert OLD["id"] in node.ids()


def test_cri_o_resolves_a_short_name(node):
    node.set(images=[image("docker.io/library/nginx:1")],
             pods=[{"containers": [{"image": "nginx:1"}, {"image": "gone:1"}]}])
    node.run("--days", "1")
    assert node.ids() == {"id-nginx"}


def test_a_stopped_container_keeps_its_image(node):
    node.set(containers=[{"image": {"image": "quay.io/x/old:v1"},
                          "state": "CONTAINER_EXITED"}])
    node.run("--days", "1")
    assert node.ids() == {OLD["id"]}


@pytest.mark.parametrize("path", [
    "etc/kubernetes/manifests/kube-vip.yaml",
    # the /etc of the deployment a rollback boots
    "sysroot/ostree/deploy/default/deploy/abc.0/etc/kubernetes/manifests/etcd.yaml",
])
def test_static_pods_of_every_deployment_keep_their_images(node, path):
    node.write(path, "spec:\n  containers:\n  - image: quay.io/x/old:v1\n    name: a\n")
    node.run("--days", "1")
    assert OLD["id"] in node.ids()


def test_pinned_local_and_shipped_images_stay(node):
    keep = [image("registry.k8s.io/pause:3.10", pinned=True),
            image("localhost/mine:1"), image("ghcr.io/kube-vip/kube-vip:v1.0.0")]
    node.set(images=keep + [OLD])
    node.write("usr/local/share/k4all-images/ghcr.io_kube-vip_kube-vip_v1.0.0.tar", "")
    node.run("--days", "1")
    assert node.ids() == {i["id"] for i in keep}


def test_the_archive_names_are_the_containerfiles():
    with open(os.path.join(BOOTC, "Containerfile"), encoding="utf-8") as fh:
        text = fh.read()
    assert "tr '/:@' '_'" in text
    assert "docker-archive:/usr/local/share/k4all-images/${file}.tar:${img}" in text


@pytest.mark.parametrize("change", [
    {"ready": "Unknown"}, {"cordoned": True}, {"broken": ["kubectl"]},
    {"broken": ["crictl"]},
    {"pods": [{"containers": [{"image": "a:1"}]}], "unresolvable": "a:1"},
])
def test_a_run_that_cannot_tell_does_nothing(node, change):
    node.set(**change)
    assert node.run("--days", "1").startswith("skipped, nothing removed: ")
    assert OLD["id"] in node.ids()
    assert not (node.root / "var/lib/k4all/image-prune.json").exists()


@pytest.mark.parametrize("phase, goes", [
    ("IDLE", True), ("DONE", True), ("PREFLIGHT", True), ("BACKUP", False),
    ("STAGE", False), ("PRE_REBOOT", False), ("REBOOT", False), ("SYNC", False),
])
def test_a_hop_past_its_preflight_stops_the_run(node, phase, goes):
    node.write("var/lib/k4all/upgrade/state.json", json.dumps({"phase": phase}))
    node.run("--days", "1")
    assert (OLD["id"] not in node.ids()) == goes


def test_an_image_cri_o_refuses_to_remove_does_not_stop_the_others(node):
    other = image("quay.io/x/older:v0")
    node.set(images=[OLD, other, NEW], refuses=OLD["id"])
    assert "cannot remove quay.io/x/old:v1" in node.run("--days", "1")
    assert node.ids() == {OLD["id"], NEW["id"]}


def test_the_timer_is_installed_and_enabled():
    with open(os.path.join(BOOTC, "Containerfile"), encoding="utf-8") as fh:
        assert "systemctl enable k4all-image-prune.timer" in fh.read()
    for unit, line in (("timer", "WantedBy=timers.target"), ("timer", "Persistent=false"),
                       ("service", "ExecStart=/usr/local/bin/k4all-image-prune")):
        with open(os.path.join(BOOTC, "systemd", "k4all-image-prune." + unit),
                  encoding="utf-8") as fh:
            assert line in fh.read().splitlines()
