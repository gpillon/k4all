"""The known faults inside the images of the components (k4all#443): what the table says,
and that a gap is never told as fine."""

import datetime
import json
import os
import subprocess

import pytest
import yaml

import planner
from conftest import REPO
from release_planner import component_faults as faults
from release_planner.policy import POLICY, load_policy
from test_lab_workflow import WORKFLOWS

OLD, NEW = "docker.io/a/one:v1", "docker.io/a/one:v2"
SIDE = "docker.io/a/side:v1"


def fault(name="CVE-2026-10001", severity="Critical", package="openssl", aliases=(), exploited=False):
    return {"id": name, "aliases": list(aliases), "package": package, "severity": severity,
            "exploited": exploited}


def scans(**found):
    """{image: scan}, with old=, new= and side= for the three images."""
    names = {"old": OLD, "new": NEW, "side": SIDE}
    return {names[key]: {"image": names[key], "faults": rows} for key, rows in found.items()}


def table(found, images=None, moved=None):
    """(the report, rows, left, unknown) for the component `one`, with one update."""
    images = images or {"current": {"one": [OLD]}, "out-of-line": {"one": [NEW]}}
    moved = moved if moved is not None else {"out-of-line": {"one": ["one v1 → v2"]}}
    rows, left, unknown = faults.compare(images, moved, found)
    return faults.report(rows, left, unknown, len(found)), rows, left, unknown


# --- what is told ------------------------------------------------------------------
def test_an_update_that_takes_faults_away_is_a_row():
    text, *_ = table(scans(old=[fault(), fault("CVE-2026-10002", "High", "zlib"),
                                fault("CVE-2026-10003", "Medium")], new=[]))
    assert ("| one | one v1 → v2 | a person decides | 1 | 1 | "
            "CVE-2026-10001 in `openssl`; CVE-2026-10002 in `zlib` |") in text
    assert "CVE-2026-10003" not in text


def test_a_fault_that_the_new_version_has_too_is_only_a_number():
    text, rows, left, _ = table(scans(old=[fault()], new=[fault(package="libssl")]))
    assert rows == [] and left == {"one": 1}
    assert "one 1" in text and "CVE-" not in text


def test_a_component_without_an_update_is_only_a_number():
    text, rows, left, _ = table(scans(old=[fault(), fault("CVE-2026-10002", "High")]), moved={},
                                images={"current": {"one": [OLD]}})
    assert rows == [] and left == {"one": 1}
    assert "CVE-" not in text


def test_one_fault_under_two_names_counts_once_and_has_its_cve():
    text, [row], *_ = table(scans(old=[
        fault("GHSA-aaaa-bbbb-cccc", "High", "golang.org/x/net", ["CVE-2026-10001"]), fault()], new=[]))
    assert [(each.id, each.level) for each in row.gone] == [("CVE-2026-10001", "Critical")]
    assert "GHSA" not in text


def test_the_new_name_of_a_fault_in_the_new_version_is_the_same_fault():
    _, rows, *_ = table(scans(old=[fault()], new=[fault("GHSA-aaaa-bbbb-cccc", aliases=["CVE-2026-10001"])]))
    assert rows == []


def test_one_that_is_used_in_attacks_counts_with_any_rating_and_comes_first():
    text, [row], *_ = table(scans(old=[
        fault(), fault("CVE-2026-10009", "Medium", exploited=True)], new=[]))
    assert [each.id for each in row.gone] == ["CVE-2026-10009", "CVE-2026-10001"]
    assert "CVE-2026-10009 in `openssl`, **exploited**" in text


def test_a_row_names_three_and_counts_all():
    text, *_ = table(scans(old=[fault("CVE-2026-1000%d" % n) for n in range(7)], new=[]))
    assert "| 7 | 0 |" in text and text.count("CVE-") == faults.NAMED


def test_all_images_of_a_component_count_together():
    """A fault that only one of two images loses is still there."""
    images = {"current": {"one": [OLD, SIDE]}, "in-line": {"one": [NEW, SIDE]}}
    _, rows, left, _ = table(scans(old=[fault()], side=[fault()], new=[]), images,
                             {"in-line": {"one": ["one v1 → v2"]}})
    assert rows == [] and left == {"one": 1}


def test_what_the_scanner_calls_a_package_cannot_break_the_table():
    text, *_ = table(scans(old=[fault(package="a|b`c\nd")], new=[]))
    [line] = [line for line in text.splitlines() if line.startswith("| one |")]
    assert "a\\|b'c d" in line


# --- a gap is never fine -----------------------------------------------------------
@pytest.mark.parametrize("found, images, unknown", [
    (scans(new=[]), None, "one (%s could not be looked at)" % OLD),
    (scans(old=[fault()]), None, "one v1 → v2 (%s could not be looked at)" % NEW),
    (scans(old=[fault()]), {"current": {"one": [OLD]}, "out-of-line": {}},
     "one v1 → v2 (its images are not known)"),
    ({OLD: {"faults": [{}]}, NEW: {"faults": []}}, None, "one (its scan is not readable (KeyError))"),
    ({OLD: {"faults": None}, NEW: {"faults": []}}, None, "one (its scan is not readable (TypeError))"),
])
def test_what_could_not_be_looked_at_is_named(found, images, unknown):
    text, rows, _, gaps = table(found, images)
    assert rows == [] and gaps == [unknown]
    assert "**Not looked at**" in text and "- " + unknown in text


# --- the updates -------------------------------------------------------------------
def update(name="one", to="v2", track="cluster", **more):
    return dict({"name": name, "from": "v1.0.0", "to": to, "track": track, "pins": []}, **more)


def test_of_each_list_what_the_release_manifest_can_take():
    doc = {"inLine": [{"updates": [update(to="v1.0.1"), update("crio", track="node")]}],
           "outOfLine": [update(to="v1.9.0"), update(to="v1.10.0"), update("two", "v3.0.0")],
           "notYet": [update("three", "v1.0.2", why="younger than 7 days")]}
    held = {"two": datetime.date(2027, 3, 31)}
    found = faults.updates_of(doc, lambda each: held.get(each["name"]))
    assert {name: [(each["name"], each["to"], note) for each, note in some]
            for name, some in found.items()} == {
        "in-line": [("one", "v1.0.1", "")],
        "out-of-line": [("one", "v1.10.0", ""), ("two", "v3.0.0", "on hold until 2027-03-31")],
        "not-yet": [("three", "v1.0.2", "younger than 7 days")]}


MANIFEST = """spec:
  components:
    one:
      version: "v1.0.0"
    two:
      version: "v1.0.0"
"""


def pinned(pin, to="v1.0.1"):
    return {"pin": pin, "from": "v1.0.0", "to": to}


def test_an_update_is_told_at_the_component_that_it_changes():
    text, moved, failed = faults.move(MANIFEST, [
        (update("both", "v1.0.1", pins=[pinned("one.version"), pinned("two.version")]), "waits"),
        (update("gone", "v1.0.1", pins=[pinned("three.version")]), "")])
    assert {name: each["version"] for name, each in yaml.safe_load(text)["spec"]["components"].items()} == {
        "one": "v1.0.1", "two": "v1.0.1"}
    assert dict(moved) == {name: ["both v1.0.0 → v1.0.1 (waits)"] for name in ("one", "two")}
    assert len(failed) == 1 and failed[0].startswith("gone v1.0.1 (")


# --- the images that no manifest names ---------------------------------------------
def entries():
    return load_policy(os.path.join(REPO, POLICY))


@pytest.mark.parametrize("name, version, some, more", [
    ("calico", "v3.33.1", {"quay.io/calico/node:v3.33.1"}, False),
    ("kubevirt", "v1.8.2", {"quay.io/kubevirt/virt-launcher:v1.8.2", "quay.io/kubevirt/virt-api:v1.8.2"}, False),
    ("kubevirt", "v1.10.0", {"quay.io/kubevirt/virt-launcher:v1.10.0"}, True),      # and virt-template
    ("kubevirt", "v9.9.0", set(), True),        # nobody looked them up
    ("rook-ceph", "1.21.5", set(), True),
    ("traefik", "43.3.1", set(), False),
    ("k4all-operator", "v0.8.4", set(), False),     # its install.yaml names them
])
def test_the_images_that_an_operator_starts_come_from_the_policy(name, version, some, more):
    images, may_be_more = faults.started_images(entries(), name, version)
    assert some <= images and bool(images) == bool(some) and may_be_more is more


def test_a_component_with_unnamed_images_is_told():
    text = faults.report([], {}, [], 3, ["cilium", "kubevirt"])
    assert "3 images were looked at" in text and "(of cilium, kubevirt)" in text


# --- the whole way, with stand-ins -------------------------------------------------
GRYPE = r"""#!/bin/bash
env > "$TMPDIR/../env-of-grype"
[ "$1" != db ] || exit 0
image="${*: -1}"
case "$image" in
  registry:docker.io/a/broken:*) echo '{"matches": ' ; exit 0 ;;
  registry:docker.io/a/gone:*) exit 1 ;;
  registry:*:v1.0.0)
    echo '{"matches": [{"vulnerability": {"id": "GHSA-x", "severity": "High", "knownExploited": [{}]},
           "relatedVulnerabilities": [{"id": "CVE-2026-10001"}], "artifact": {"name": "openssl"}}]}' ;;
  *) echo '{"matches": []}' ;;
esac
"""


def test_from_the_pins_to_the_report(tmp_path):
    """component-faults.sh with a planner of three images, and a scanner that reads two."""
    upgrade = tmp_path / "upgrade"
    (upgrade / "watch-facts").mkdir(parents=True)
    with open(os.path.join(planner.UPGRADE, "component-faults.sh"), encoding="utf-8") as fh:
        (upgrade / "component-faults.sh").write_text(fh.read())
    (upgrade / "watch-facts" / "upstream.sh").write_text("echo '{}' > \"$1/upstream.json\"\n")
    (upgrade / "chart-facts.sh").write_text("exit 1\n")
    (upgrade / "release-planner.py").write_text(
        "import os, sys\n"
        "mode, where = sys.argv[2], sys.argv[sys.argv.index('--dir') + 1]\n"
        "if mode == 'images':\n"
        "    print('docker.io/a/one:v1.0.0\\ndocker.io/a/one:v2.0.0\\ndocker.io/a/broken:v1\\ndocker.io/a/gone:v1')\n"
        "if mode == 'report':\n"
        "    print(open(os.path.join(where, 'scans.jsonl')).read())\n")
    grype = tmp_path / "grype"
    grype.write_text(GRYPE)
    grype.chmod(0o755)
    facts = tmp_path / "facts"
    done = subprocess.run(
        ["bash", str(upgrade / "component-faults.sh"), str(facts)], capture_output=True, text=True,
        env={"PATH": os.environ["PATH"], "HOME": str(tmp_path), "GRYPE": str(grype), "GH_TOKEN": "secret"})
    assert done.returncode == 0, done.stderr
    found = {row["image"]: row["faults"] for row in map(json.loads, done.stdout.split("\n\n")[0].splitlines())}
    assert found == {
        "docker.io/a/one:v1.0.0": [{"id": "GHSA-x", "aliases": ["CVE-2026-10001"], "package": "openssl",
                                    "severity": "High", "exploited": True}],
        "docker.io/a/one:v2.0.0": []}
    assert "docker.io/a/broken:v1: could not be read" in done.stderr
    assert "docker.io/a/gone:v1: could not be read" in done.stderr
    # a program of somebody else never sees the token
    assert "secret" not in (facts / "env-of-grype").read_text()
    # the row of a real scan is what the planner reads
    assert list(faults.faults_of({"faults": found["docker.io/a/one:v1.0.0"]})) == ["CVE-2026-10001"]


def test_the_planner_reads_the_images_of_this_repository(tmp_path):
    """prepare, images and report, with no update and no chart: each chart is a gap."""
    result = planner.run("bump-sources")
    assert result.returncode == 0
    sources = {source: {"error": "HTTP 500"} for source in json.loads(result.stdout)["sources"]}
    (tmp_path / "upstream.json").write_text(json.dumps({"sources": sources}))
    result = planner.run("component-faults", "prepare", "--today", "2026-12-31", "--dir", tmp_path)
    assert result.returncode == 0, result.stderr
    result = planner.run("component-faults", "images", "--dir", tmp_path)
    assert result.returncode == 0, result.stderr
    found = json.loads((tmp_path / "images.json").read_text())
    assert "virtctl" not in found["partly"] and "virtctl" not in found["images"]["current"]
    # kube-vip is a static pod: the release manifest itself has its image
    [image] = [line for line in result.stdout.splitlines() if "/kube-vip:" in line]
    (tmp_path / "scans.jsonl").write_text(json.dumps({"image": image, "faults": [fault()]}) + "\nnot json\n")
    result = planner.run("component-faults", "report", "--dir", tmp_path)
    assert result.returncode == 0, result.stderr
    assert "kube-vip 1." in result.stdout and "1 images were looked at" in result.stdout
    assert "- traefik: its images (" in result.stdout
    assert "- traefik: whether it has an update (" in result.stdout


def test_without_an_answer_there_is_no_report(tmp_path):
    result = planner.run("component-faults", "report", "--dir", tmp_path)
    assert result.returncode == 1 and result.stdout == ""


# --- the job -----------------------------------------------------------------------
def test_the_scanner_runs_beside_no_token_that_writes_and_makes_nothing_red():
    jobs = yaml.safe_load(WORKFLOWS["release-watch.yaml"])["jobs"]
    job = jobs["images"]
    assert job["permissions"] == {"contents": "read"}
    assert job["continue-on-error"] is True
    assert job["steps"][0]["with"]["persist-credentials"] is False
    assert not any("images" in each.get("needs", ()) for each in jobs.values())
    assert [name for name, text in WORKFLOWS.items() if "component-faults.sh" in text] == ["release-watch.yaml"]
    [install] = [step["run"] for step in job["steps"] if step["name"] == "Install Grype"]
    assert install.index("sha256sum --check") < install.index("tar -x")


def test_the_time_for_the_images_ends_before_the_job():
    job = yaml.safe_load(WORKFLOWS["release-watch.yaml"])["jobs"]["images"]
    with open(os.path.join(REPO, "bootc", "upgrade", "component-faults.sh"), encoding="utf-8") as fh:
        [seconds] = [line.split(":-")[1].split("}")[0] for line in fh if line.startswith("FAULTS_SECONDS=")]
    assert int(seconds) / 60 + 15 <= job["timeout-minutes"]
