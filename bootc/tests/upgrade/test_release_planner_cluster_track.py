"""The cluster track: release-planner.py cluster-due, cluster-bump and
bot-pull-request, and bot-pull-request.sh, which applies the last one."""

import json
import os
import re
import shutil
import subprocess

import pytest
import yaml

from conftest import REPO
from planner import UPGRADE, run
from release_planner import rehearsal_pins
from test_release_planner_bump import MANIFEST, OLD, POLICY, TODAY, YOUNG, Upstream
from test_release_planner_holds import HOLDS

RUN_URL = "https://github.com/gpillon/k4all/actions/runs/1"
BOT_EMAIL = "369203270+k4all-release-bot[bot]@users.noreply.github.com"


# --- which Mondays -------------------------------------------------------------
@pytest.mark.parametrize("event, day, due", [
    ("schedule", "2026-12-21", "true"),     # week 52
    ("schedule", "2026-12-28", "false"),    # week 53
    ("schedule", "2027-01-04", "false"),    # week 1
    ("schedule", "2027-01-11", "true"),     # week 2
    ("workflow_dispatch", "2026-12-28", "true"),
    ("workflow_dispatch", "2026-12-30", "true"),
])
def test_it_works_in_even_iso_weeks_and_on_dispatch(event, day, due):
    proc = run("cluster-due", "--event", event, "--today", day)
    assert (proc.returncode, proc.stdout) == (0, due + "\n")


# --- the bump ------------------------------------------------------------------
class Track(Upstream):
    """The fixture repository and its facts, as the workflow lays them out."""

    def __init__(self, path):
        super().__init__(path)
        self.edit(MANIFEST, 'version: "0.46.0"\n', 'version: "0.46.0"\n'
                  "      repo: https://example.org\n      chart: headlamp\n")
        (path / "charts").mkdir()
        self.last_run("2026-12-20T05:50:00Z")

    def last_run(self, *times):
        (self.path / "last-runs-watch.json").write_text(json.dumps({
            "since": "2026-10-01T10:00:00+02:00",
            "runs": [{"created_at": time, "event": "schedule", "conclusion": "success"}
                     for time in times]}))

    def command(self, mode, *args):
        (self.path / "upstream.json").write_text(json.dumps({"sources": self.sources}))
        return run("cluster-bump", mode, "--today", TODAY, "--facts", self.path,
                   "--repo", self.repo, *args)

    def candidate(self):
        file = self.path / "candidate.yaml"
        proc = self.command("candidate", "--manifest", file)
        assert proc.returncode == 0, proc.stderr
        return file

    def decide(self):
        """(bump.json, the new manifest or None, red reasons, the report)."""
        plan = run("chart-pins", "plan", "--old", self.repo / MANIFEST, "--new", self.candidate(),
                   "--repo", self.repo)
        assert plan.returncode == 0, plan.stderr
        (self.path / "charts" / "plan.json").write_text(plan.stdout)
        for render in json.loads(plan.stdout)["renders"]:
            pytest.importorskip("jsonschema")       # lint-and-test has it
            chart = self.path / "charts" / render["id"]
            if not chart.exists():
                (chart / "chart").mkdir(parents=True)
                (chart / "chart" / "Chart.yaml").write_text("name: x\nversion: 1.0.0\n")
                (chart / "manifests.yaml").write_text("kind: ConfigMap\n")
                for i, _ in enumerate(render.get("urls", [])):
                    (chart / ("source-%d.yaml" % i)).write_text("kind: ConfigMap\n")
        return self.decide_only()

    def decide_only(self):
        output = self.path / "output"
        shutil.rmtree(output, ignore_errors=True)
        output.mkdir()
        proc = self.command("decide", "--output", output, "--run-url", RUN_URL,
                            "--verdict", output / "verdict.json")
        verdict = json.loads((output / "verdict.json").read_text())
        assert verdict["track"] == "cluster"
        assert proc.returncode == (1 if verdict["red"] else 0), proc.stderr
        bump, manifest = output / "bump.json", output / "k4all-release.yaml"
        return (json.loads(bump.read_text()) if bump.exists() else None,
                manifest.read_text() if manifest.exists() else None, verdict["red"], proc.stdout)

    def policy(self, name, **fields):
        path = self.repo / POLICY
        doc = yaml.safe_load(path.read_text())
        doc["components"][name].update(fields)
        path.write_text(yaml.safe_dump(doc))


@pytest.fixture
def track(tmp_path):
    return Track(tmp_path)


def changed(old, new):
    """[(old line, new line)] of two texts with the same number of lines."""
    old, new = old.splitlines(), new.splitlines()
    assert len(old) == len(new)
    return [(a.strip(), b.strip()) for a, b in zip(old, new) if a != b]


def test_every_place_of_an_update_moves_and_the_rest_of_the_file_stays(track):
    track.release("kalik1/hangar", "v0.3.1", OLD)
    bump, manifest, red, _ = track.decide()
    assert red == []
    assert changed((track.repo / MANIFEST).read_text(), manifest) == [
        ('version: "v0.3.0"', 'version: "v0.3.1"'),
        ('version: "v0.3.0"   # same tag as hangar', 'version: "v0.3.1"   # same tag as hangar'),
        ("image: ghcr.io/kalik1/hangar-headlamp-plugin:0.3.0",
         "image: ghcr.io/kalik1/hangar-headlamp-plugin:0.3.1")]
    assert bump["title"] == "chore(pins): hangar v0.3.1"


def test_a_group_moves_whole_or_not_at_all(track):
    track.cilium("1.20.6", OLD)
    track.release("cilium/cilium-cli", "v0.20.4", YOUNG)
    assert track.decide()[:3] == ({"title": None, "body": None, "moves": [], "red": False}, None, [])
    track.sources["github:cilium/cilium-cli"]["versions"][-1]["date"] = OLD + "T12:00:00Z"
    bump, manifest, _, _ = track.decide()
    assert [move["pin"] for move in bump["moves"]] == ["cilium.version", "cilium-cli.version"]
    assert len(changed((track.repo / MANIFEST).read_text(), manifest)) == 2


def test_an_upgrade_path_step_moves_and_not_the_version_next_to_it(track):
    track.edit(MANIFEST, 'version: "1.19.10"', 'version: "1.19.10"  # the last 1.19.10')
    track.cilium("1.19.11", OLD)
    bump, manifest, _, _ = track.decide()
    assert changed((track.repo / MANIFEST).read_text(), manifest) == [
        ('- version: "1.19.10"  # the last 1.19.10', '- version: "1.19.11"  # the last 1.19.10')]
    assert "| cilium (upgrade path step), needs the lab | `1.19.10` | `1.19.11` |" in bump["body"]


def test_out_of_line_young_and_node_image_updates_do_not_move(track):
    track.release("kube-vip/kube-vip", "v1.3.2", OLD)
    track.cilium("1.21.0", OLD)
    track.release("kalik1/hangar", "v0.3.1", YOUNG)
    doc = yaml.safe_load((track.repo / POLICY).read_text())
    doc["components"]["kubernetes"] = {"source": "github:kubernetes/kubernetes",
                                       "pins": ["ARG KUBERNETES_VERSION"]}
    (track.repo / POLICY).write_text(yaml.safe_dump(doc))
    track.release("kubernetes/kubernetes", "v1.36.7", "2026-11-01")
    track.release("kubernetes/kubernetes", "v1.36.8", OLD)
    bump, manifest, red, text = track.decide()
    assert (bump["title"], manifest, red) == (None, None, [])
    assert "No pin moves" in text
    # the run says why; the node track's updates are not its business
    assert "cilium 1.20.5 → 1.21.0, out of line: component minor" in text
    assert "kube-vip v1.3.1 → v1.3.2, out of line: the policy leaves" in text
    assert "kubernetes" not in text


def not_moved(track):
    """The lines of the pull request about what does not move; the run's
    summary must have the same ones."""
    bump, _, red, text = track.decide()
    assert red == []
    lines = [line[2:] for line in bump["body"].splitlines() if line.startswith("- ")]
    assert ["- Does not move: " + line for line in lines] == [
        line for line in text.splitlines() if line.startswith("- Does not move: ")]
    return lines


def test_the_pull_request_says_what_is_out_of_line_as_the_run_does(track):
    track.release("kalik1/hangar", "v0.3.1", OLD)
    assert not_moved(track) == []
    assert "Does not move" not in track.decide()[0]["body"]
    track.release("kube-vip/kube-vip", "v1.3.2", OLD)
    track.cilium("1.21.0", OLD)
    assert not_moved(track) == [
        "cilium 1.20.5 → 1.21.0, out of line: component minor, "
        "new component upgrade path step",
        "kube-vip v1.3.1 → v1.3.2, out of line: the policy leaves every update to a human"]


def test_the_pull_request_says_what_is_too_young_and_what_waits_for_it(track):
    track.release("kalik1/hangar", "v0.3.1", OLD)
    track.cilium("1.19.11", YOUNG)
    track.cilium("1.20.6", OLD)
    track.release("cilium/cilium-cli", "v0.20.4", YOUNG)
    assert sorted(not_moved(track)) == [
        "cilium (upgrade path step) 1.19.10 → 1.19.11, not yet: younger than 7 days",
        "cilium 1.20.5 → 1.20.6, not yet: moves with cilium-cli",
        "cilium-cli v0.20.3 → v0.20.4, not yet: younger than 7 days"]


def test_a_young_version_that_is_out_of_line_does_not_read_as_not_yet(track):
    # age alone would not make it move
    track.release("kalik1/hangar", "v0.3.1", OLD)
    track.release("cilium/cilium-cli", "v0.20.4", YOUNG)
    track.cilium("1.21.0", YOUNG)
    assert not_moved(track) == [
        "cilium 1.20.5 → 1.21.0, out of line, and younger than 7 days",
        "cilium-cli v0.20.3 → v0.20.4, not yet: younger than 7 days"]


def test_the_pull_request_says_what_is_held(track):
    track.release("kalik1/hangar", "v0.3.1", OLD)
    track.release("kube-vip/kube-vip", "v1.3.2", OLD)
    holds = track.repo / "bootc/upgrade/holds.yaml"
    text = ("holds:\n  - component: kube-vip\n    version: v1.3.2\n"
            "    reason: ask @octocat first\n    expires: %s\n")
    out = ("kube-vip v1.3.1 → v1.3.2, out of line: the policy leaves every update to a human")
    holds.write_text(text % "2027-02-01")
    assert not_moved(track) == [out + ", held until 2027-02-01 (`ask @octocat first`)"]
    holds.write_text(text % TODAY)          # expired
    assert not_moved(track) == [out]
    # a file that cannot be used is the watch's red, and here the run says it
    holds.write_text("holds: 1\n")
    assert not_moved(track) == [out]
    assert "- could not check the holds: holds.yaml: holds is not a list\n" in track.decide()[3]


def test_the_end_of_a_long_list_of_what_does_not_move_is_folded(track):
    track.release("kalik1/hangar", "v0.3.1", OLD)
    track.release("cilium/cilium-cli", "v0.20.4", YOUNG)
    for minor in range(21, 30):
        track.cilium("1.%d.0" % minor, OLD)
    assert len(not_moved(track)) == 10
    assert "<details>" not in track.decide()[0]["body"]
    track.cilium("1.30.0", OLD)
    assert len(not_moved(track)) == 11
    # what is out of line needs a decision: it comes first, in plain sight
    shown, folded = track.decide()[0]["body"].split("\n\n<details><summary>1 more</summary>\n\n")
    assert shown.count(", out of line: ") == 10
    # GitHub reads a folded list as Markdown only between empty lines
    assert folded.startswith("- cilium-cli v0.20.3 → v0.20.4, not yet: younger than 7 days\n\n"
                             "</details>\n\n")


def test_the_body_has_each_component_from_to_and_a_link(track):
    track.argocd("10.20.12", "v3.6.6", OLD)
    track.release("kalik1/hangar", "v0.3.1", OLD)
    body = track.decide()[0]["body"]
    assert ("| argocd | `10.19.1` (application `v3.6.3`) | `10.20.12` (application `v3.6.6`) | "
            "2026-12-14 | [notes](https://github.com/argoproj/argo-helm/releases/tag/"
            "argo-cd-10.20.12) |") in body
    assert ("| hangar, needs the lab | `v0.3.0` | `v0.3.1` | 2026-12-14 | "
            "[notes](https://github.com/kalik1/hangar/releases/tag/v0.3.1) |") in body
    assert RUN_URL in body


def test_upstreams_text_notifies_nobody_and_does_not_break_the_table(track):
    track.argocd("10.20.12", "v3.6.6 @octocat | `x`", OLD)
    assert "(application `v3.6.6 @octocat x`) |" in track.decide()[0]["body"]


def test_the_body_says_the_age_that_the_rule_has(track, monkeypatch):
    monkeypatch.syspath_prepend(UPGRADE)
    from release_planner import bumps, cluster_track
    track.release("kalik1/hangar", "v0.3.1", OLD)
    assert "at least 7 days old" in track.decide()[0]["body"]
    monkeypatch.setattr(bumps, "MINIMUM_AGE_DAYS", 9)
    update = {"name": "x", "from": "1.0.0", "to": "1.0.1", "pins": [], "lab": False,
              "released": OLD, "notes": None}
    assert "at least 9 days old" in cluster_track.body([{"updates": [update]}], [], [], [], RUN_URL)


def test_the_title_names_three_updates_at_most(track):
    track.argocd("10.20.12", "v3.6.6", OLD)
    track.release("kalik1/hangar", "v0.3.1", OLD)
    track.cilium("1.19.11", OLD)
    assert track.decide()[0]["title"] == \
        "chore(pins): cilium 1.19.11, argocd 10.20.12 and hangar v0.3.1"
    track.cilium("1.20.6", OLD)
    assert track.decide()[0]["title"].endswith(" and 1 more")


def test_an_update_that_needs_more_than_its_pins_is_left_to_a_human(track):
    track.policy("hangar", byHand="a line in a test")
    track.release("kalik1/hangar", "v0.3.1", OLD)
    bump, manifest, red, _ = track.decide()
    # alone it makes no pull request, so only red can tell
    assert (bump["title"], manifest) == (None, None)
    assert red == ["hangar v0.3.0 → v0.3.1 is left to a human: a line in a test"]
    track.argocd("10.20.12", "v3.6.6", OLD)
    bump, manifest, red, _ = track.decide()
    assert "hangar-headlamp-plugin:0.3.0" in manifest and "10.20.12" in manifest
    assert "hangar v0.3.0 → v0.3.1 is left to a human: a line in a test" in bump["body"]
    assert len(red) == 1


CRD = yaml.safe_dump({
    "apiVersion": "apiextensions.k8s.io/v1", "kind": "CustomResourceDefinition",
    "metadata": {"name": "apps.example.org"},
    "spec": {"group": "example.org", "scope": "Namespaced", "names": {"kind": "App"},
             "versions": [{"name": "v1", "served": True, "storage": True,
                           "schema": {"openAPIV3Schema": {"type": "object"}}}]}})


def test_a_chart_with_a_crd_that_is_not_additive_is_left_to_a_human(track):
    track.argocd("10.20.12", "v3.6.6", OLD)
    track.release("kalik1/hangar", "v0.3.1", OLD)
    track.decide()
    (track.path / "charts" / "argocd-old-10.19.1" / "manifests.yaml").write_text(CRD)
    bump, manifest, red, _ = track.decide()
    [reason] = red
    assert "argocd 10.19.1 → 10.20.12" in reason and "apps.example.org" in reason
    assert '"10.19.1"' in manifest and "v0.3.1" in manifest
    assert [move["to"] for move in bump["moves"]] == ["v0.3.1", "v0.3.1", "0.3.1"]


def test_an_acceptance_moves_nothing_by_itself(track):
    # it is for the pull request of a human, in a minor
    track.argocd("10.20.12", "v3.6.6", OLD)
    track.decide()
    (track.path / "charts" / "argocd-old-10.19.1" / "manifests.yaml").write_text(CRD)
    (track.repo / "bootc/upgrade/acceptances.yaml").write_text(yaml.safe_dump({"acceptances": [{
        "component": "argocd", "version": "10.20.12", "release": "v2.8.0",
        "crdChanges": ["apps.example.org: the CRD is removed"],
        "reason": "x", "decidedBy": "x"}]}))
    _, manifest, red, _ = track.decide()
    assert manifest is None
    assert "apps.example.org: the CRD is removed" in red[0]


def test_a_manifest_with_a_crd_that_is_not_additive_is_left_to_a_human(track):
    track.edit(MANIFEST, 'version: "v0.3.0"   # same tag as hangar\n',
               'version: "v0.3.0"   # same tag as hangar\n'
               '      source: "https://example.org/{{ version }}/agent.yaml"\n')
    track.argocd("10.20.12", "v3.6.6", OLD)
    track.release("kalik1/hangar", "v0.3.1", OLD)
    assert track.decide()[2] == []
    (track.path / "charts" / "hangar-node-agent-old-v0.3.0" / "source-0.yaml").write_text(CRD)
    bump, manifest, red, _ = track.decide()
    [reason] = red
    assert "hangar v0.3.0 → v0.3.1 is left to a human" in reason
    assert "hangar-node-agent" in reason and "apps.example.org: the CRD is removed" in reason
    assert reason in bump["body"]
    # its whole group stays, the others move
    assert "0.3.1" not in manifest
    assert [move["to"] for move in bump["moves"]] == ["10.20.12"]
    (track.path / "charts" / "hangar-node-agent-new-v0.3.1" / "source-0.yaml").unlink()
    assert "could not check" in track.decide()[2][0]


SIDECAR = "ghcr.io/topolvm/topolvm-with-sidecar"
TOPOLVM = "helm:https://topolvm.github.io/topolvm#topolvm"


def digest(letter):
    return "sha256:" + letter * 64


@pytest.fixture
def topolvm(track):
    """TopoLVM as the real policy and manifest have it, with a new chart whose
    application, tag and digest are new too."""
    with open(os.path.join(REPO, POLICY), encoding="utf-8") as fh:
        real = yaml.safe_load(fh)["components"]["topolvm"]
    doc = yaml.safe_load((track.repo / POLICY).read_text())
    doc["components"]["topolvm"] = real
    (track.repo / POLICY).write_text(yaml.safe_dump(doc))
    track.edit(MANIFEST, "    hangar:\n", """\
    topolvm:
      type: helm
      version: "17.3.0"
      repo: "https://topolvm.github.io/topolvm"
      chart: topolvm
      values:
        node:
          initContainers:
            - image: %s:0.42.0@%s
    hangar:
""" % (SIDECAR, digest("a")))
    for chart, app, letter in (("17.3.0", "0.42.0", "a"), ("17.3.1", "0.42.1", "b")):
        track.add(TOPOLVM, chart, OLD, appVersion=app)
        track.release("topolvm/topolvm", "topolvm-chart-v" + chart, OLD)
        track.add("oci:" + SIDECAR, app, OLD, digest=digest(letter))
    track.decide()
    return track


def render_topolvm(track, charts):
    """What the new chart renders: its own image, and k4all's."""
    images = [charts, "%s:0.42.1@%s" % (SIDECAR, digest("b"))]
    (track.path / "charts" / "topolvm-new-17.3.1" / "manifests.yaml").write_text(yaml.safe_dump(
        {"kind": "DaemonSet", "spec": {"containers": [{"image": each} for each in images]}}))


def test_topolvm_moves_with_the_tag_and_the_digest_of_its_image(topolvm):
    render_topolvm(topolvm, "%s:0.42.1@%s" % (SIDECAR, digest("b")))
    bump, manifest, red, _ = topolvm.decide()
    assert red == []
    assert changed((topolvm.repo / MANIFEST).read_text(), manifest) == [
        ('version: "17.3.0"', 'version: "17.3.1"'),
        ("- image: %s:0.42.0@%s" % (SIDECAR, digest("a")),
         "- image: %s:0.42.1@%s" % (SIDECAR, digest("b")))]
    assert bump["title"] == "chore(pins): topolvm 17.3.1"


def test_topolvm_stays_when_the_registry_has_another_digest_than_the_chart(topolvm):
    render_topolvm(topolvm, "%s:0.42.1@%s" % (SIDECAR, digest("c")))
    topolvm.argocd("10.20.12", "v3.6.6", OLD)
    bump, manifest, [reason], _ = topolvm.decide()
    assert "topolvm 17.3.0 → 17.3.1 is left to a human" in reason
    assert digest("b") in reason and digest("c") in reason and reason in bump["body"]
    assert '"17.3.0"' in manifest and "10.20.12" in manifest


def test_a_chart_that_was_not_fetched_does_not_move(track):
    track.argocd("10.20.12", "v3.6.6", OLD)
    track.decide()
    (track.path / "charts" / "argocd-new-10.20.12" / "manifests.yaml").unlink()
    bump, _, red, _ = track.decide()
    assert bump["title"] is None and "could not check" in red[0]


def test_what_cannot_be_checked_is_red_and_does_not_stop_the_others(track):
    track.release("kalik1/hangar", "v0.3.1", OLD)
    track.sources["github:kube-vip/kube-vip"] = {"error": "HTTP 403"}
    bump, manifest, red, _ = track.decide()
    assert "v0.3.1" in manifest and bump["red"] is True
    assert len(red) == 1 and "kube-vip" in red[0] and "HTTP 403" in red[0]
    assert "Could not be checked, so not here either: kube-vip" in bump["body"]


def test_without_the_facts_there_is_no_decision(track):
    track.release("kalik1/hangar", "v0.3.1", OLD)
    bump, manifest, red, _ = track.decide_only()        # no charts/plan.json
    assert (bump, manifest) == (None, None) and "plan.json" in red[0]


def test_a_pin_written_in_another_way_stops_the_bump(track):
    # the planner reads this one; the editor would have to guess
    track.edit(MANIFEST, 'version: "10.19.1"', 'version: "10.19\\x2e1"')
    track.argocd("10.20.12", "v3.6.6", OLD)
    (track.path / "charts" / "plan.json").write_text('{"changes": [], "renders": []}')
    bump, manifest, red, _ = track.decide_only()
    assert (bump, manifest) == (None, None) and "argocd.version" in red[0]


def test_a_bump_that_fails_the_coupled_pins_check_is_no_decision(track):
    # the image has a digest that upstream gives to the new tag too
    digest = "@sha256:" + "a" * 64
    track.edit(MANIFEST, "hangar-headlamp-plugin:0.3.0", "hangar-headlamp-plugin:0.3.0" + digest)
    for version in ("0.3.0", "0.3.1"):
        track.add("oci:ghcr.io/kalik1/hangar-headlamp-plugin", version, OLD, digest=digest[1:])
    track.release("kalik1/hangar", "v0.3.1", OLD)
    bump, manifest, red, _ = track.decide()
    assert (bump, manifest) == (None, None) and "hangar moved in part" in red[0]


# --- every pin of the real manifest ---------------------------------------------
def next_patch(version):
    return re.sub(r"(\d+)$", lambda last: str(int(last[0]) + 1), version)


def everything_moves(tmp_path):
    """The real manifest and policy, and an upstream with one more patch of
    everything: (the repository, the new manifest, its moves). The track moves final
    versions only: the test build of a rehearsal counts as the one that it tests."""
    repo, facts = tmp_path / "repo", tmp_path / "facts"
    for path in (MANIFEST, POLICY, "bootc/Containerfile"):
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(os.path.join(REPO, path), repo / path)
    (repo / MANIFEST).write_text(rehearsal_pins.released_manifest(REPO), encoding="utf-8")
    policy = yaml.safe_load((repo / POLICY).read_text())
    for entry in policy["components"].values():
        entry.pop("byHand", None)
    (repo / POLICY).write_text(yaml.safe_dump(policy))
    proc = run("bump-sources", "--repo", repo)
    assert proc.returncode == 0, proc.stderr
    manifest = (repo / MANIFEST).read_text()
    [topolvm] = set(re.findall(r"topolvm-with-sidecar:([\d.]+)@", manifest))
    sources = {}
    for source, pinned in json.loads(proc.stdout)["sources"].items():
        rows = sources[source] = []
        for version in pinned:
            for tag, app in ((version, topolvm), (next_patch(version), next_patch(topolvm))):
                old = re.search(r"%s@(sha256:\w+)" % re.escape(version), manifest)
                name = "v" + tag if tag[0].isdigit() else tag       # Ceph's needs one
                rows += [{"version": name + variant, "appVersion": app, "url": "https://x/" + tag,
                          "date": "2026-10-01T00:00:00Z",
                          "digest": old[1] if old and tag == version else "sha256:" + "e" * 64}
                         for variant in ("", "-rocky9")]
    facts.mkdir()
    (facts / "upstream.json").write_text(json.dumps(
        {"sources": {source: {"versions": rows} for source, rows in sources.items()}}))
    doc = json.loads(run("bump", "--today", TODAY, "--upstream", facts / "upstream.json",
                         "--repo", repo).stdout)
    assert doc["errors"] == []
    proc = run("cluster-bump", "candidate", "--today", TODAY, "--facts", facts,
               "--repo", repo, "--manifest", facts / "new.yaml")
    assert proc.returncode == 0, proc.stderr
    return manifest, (facts / "new.yaml").read_text(), [
        pin for group in doc["inLine"] if group["track"] == "cluster"
        for update in group["updates"] for pin in update["pins"]], policy


def test_every_pin_of_the_real_manifest_can_move(tmp_path):
    old, new, moves, policy = everything_moves(tmp_path)
    pins = {move["pin"] for move in moves}
    for name, entry in policy["components"].items():
        wanted = set() if entry.get("line") == "none" or entry["pins"][0].startswith("ARG ") \
            else set(entry["pins"] + entry.get("appPins", []))
        assert wanted <= pins, name
    # only versions and digests changed, no comment and no line
    version = re.compile(r"sha256:[0-9a-f]{64}|\d+\.\d+\.\d+")
    for before, after in changed(old, new):
        assert version.sub("X", before) == version.sub("X", after)
        assert before.partition(" #")[2] == after.partition(" #")[2]
    for move in moves:
        if "/" in move["pin"]:
            assert "%s:%s" % (move["pin"], move["from"]) not in new
    assert "e" * 64 in new                                          # TopoLVM's digest


def test_a_new_calico_waits_and_keeps_nothing_else_back(tmp_path):
    """The real policy and holds, with one more patch of everything: as long as
    Calico has `line: none`, a person reads why, and nothing is red for it.
    Delete this test with that line."""
    moves, policy = everything_moves(tmp_path)[2:]
    if policy["components"]["calico"].get("line") != "none":
        return
    pins = {move["pin"] for move in moves}
    assert "metallb.version" in pins and not [pin for pin in pins if pin.startswith("calico")]
    repo, facts = tmp_path / "repo", tmp_path / "facts"
    shutil.copy(os.path.join(REPO, HOLDS), repo / HOLDS)
    (facts / "charts").mkdir()
    (facts / "charts" / "plan.json").write_text('{"renders": [], "changes": []}')
    args = ["--today", TODAY, "--facts", facts, "--repo", repo, "--verdict", facts / "red.json"]
    pull = run("cluster-bump", "decide", *args, "--output", tmp_path, "--run-url", RUN_URL).stdout
    red = json.loads((facts / "red.json").read_text())["red"]
    run("watch", *args)
    [updates] = [section for section in json.loads((facts / "red.json").read_text())["sections"]
                 if section["title"] == "Component updates"]
    assert not [reason for reason in red + updates["red"] if "calico" in reason]
    for lines in (pull.splitlines(), updates["lines"],
                  json.loads((tmp_path / "bump.json").read_text())["body"].splitlines()):
        [line] = [line for line in lines if re.search(r"\bcalico v", line)]
        assert "held until" in line.lower()
        assert "gpillon/k4all-operator#213" in line and "gpillon/k4all-operator#214" in line


# --- the pull request ------------------------------------------------------------
WEB_FLOW = "noreply@github.com"       # the committer of what GitHub itself commits


def commit(email, committer=None, parents=1, verified=False):
    return {"email": email, "committer": committer or email, "parents": parents,
            "verified": verified}


def signed(email=BOT_EMAIL, **changes):
    """A commit that GitHub made and signed."""
    return commit(email, committer=WEB_FLOW, verified=True, **changes)


def numbered(commits):
    """An address alone is an ordinary commit of the bot, or of a person."""
    return [dict(each if isinstance(each, dict) else signed() if each == BOT_EMAIL else commit(each),
                 sha="%07d" % i + "0" * 33) for i, each in enumerate(commits)]


def pull(*commits, number=300, auto_merge=False, labels=(), branch="bot/cluster-track",
         author="k4all-release-bot[bot]"):
    commits = numbered(commits)
    return {"number": number, "branch": branch, "author": author, "head": commits[-1]["sha"],
            "autoMerge": auto_merge, "draft": False, "labels": list(labels), "reviews": [],
            "commits": commits}


def left(name, *commits):
    """A branch of the bot without an open pull request."""
    commits = numbered(commits)
    return {"branch": name, "head": commits[-1]["sha"] if commits else "b" * 40, "commits": commits}


def on_github(folder, pulls, branches=()):
    """What bot_branches of bot-lib.sh leaves in ``folder``."""
    folder.mkdir(exist_ok=True)
    (folder / "all-pulls.json").write_text(pulls if isinstance(pulls, str) else json.dumps(pulls))
    (folder / "branches.json").write_text(json.dumps(list(branches)))
    return folder


def pull_request(tmp_path, pulls, title="chore(pins): x", red=False, branches=()):
    bump, verdict = tmp_path / "bump.json", tmp_path / "verdict.json"
    bump.write_text(json.dumps({"title": title, "body": "text", "moves": [], "red": red}))
    proc = run("bot-pull-request", "--bump", bump, "--verdict", verdict, "--github",
               on_github(tmp_path / "github", pulls, branches))
    reasons = json.loads(verdict.read_text())["red"]
    assert proc.returncode == (1 if reasons else 0)
    return json.loads(proc.stdout), reasons


@pytest.mark.parametrize("pulls, title, red, action", [
    ([], "chore(pins): x", False, "create"),
    ([], None, False, "none"),
    ([pull(BOT_EMAIL)], "chore(pins): x", False, "update"),
    ([pull(BOT_EMAIL)], "chore(pins): x", True, "update"),
    ([pull(BOT_EMAIL)], None, False, "close"),
    # an update may be missing because upstream did not answer
    ([pull(BOT_EMAIL)], None, True, "none"),
])
def test_there_is_one_pull_request(tmp_path, pulls, title, red, action):
    decision, reasons = pull_request(tmp_path, pulls, title, red)
    assert decision["action"] == action and reasons == []


@pytest.mark.parametrize("theirs", [
    commit("me@example.org"),
    # `git commit --amend` keeps the author
    commit(BOT_EMAIL, committer="me@example.org"),
    # a merge made by hand can have any edit in it
    commit("me@example.org", parents=2),
    commit("me@example.org", committer="me@example.org", parents=2, verified=True),
    # anybody can write GitHub's address, only GitHub can sign with it
    commit("me@example.org", committer=WEB_FLOW, parents=2),
    commit(BOT_EMAIL, committer=WEB_FLOW),
    # what a person writes on GitHub's pages
    signed("me@example.org"),
    # a conflict that he solved there looks like the merge of the button "Update branch"
    signed("me@example.org", parents=2), signed(parents=2),
    # anybody can write the bot's address in both places
    commit(BOT_EMAIL), commit(BOT_EMAIL, verified=True),
])
def test_the_work_of_somebody_else_is_never_dropped(tmp_path, theirs):
    decision, [reason] = pull_request(tmp_path, [pull(BOT_EMAIL, theirs)])
    assert decision["action"] == "leave" and "#300" in reason and "0000001" in reason
    assert ('the button "Update branch"' in reason) is (theirs["parents"] == 2)
    # nor when its pull request is closed: the next one comes from another branch
    decision, reasons = pull_request(tmp_path, [], branches=[
        left("bot/cluster-track", BOT_EMAIL, theirs)])
    assert (decision["action"], decision["branch"], decision["head"], reasons) == (
        "create", "bot/cluster-track.2", "", [])
    [line] = json.loads((tmp_path / "verdict.json").read_text())["sections"][0]["lines"]
    assert "`bot/cluster-track` has work of a person (0000001" in line
    assert "and no open pull request" in line


FIRST, SECOND, THIRD = "bot/cluster-track", "bot/cluster-track.2", "bot/cluster-track.3"
A_PERSON = "me@example.org"


@pytest.mark.parametrize("pulls, branches, branch, head, said", [
    ([], [], FIRST, "", []),
    # what only the bot wrote is replaced, from the commit that it has now
    ([], [left(FIRST, BOT_EMAIL)], FIRST, "0" * 40, []),
    ([], [left(FIRST)], FIRST, "b" * 40, []),           # main has it all
    ([], [left(FIRST, A_PERSON), left(SECOND, BOT_EMAIL)], SECOND, "0" * 40, [FIRST]),
    ([], [left(SECOND, A_PERSON), left(FIRST, A_PERSON)], THIRD, "", [FIRST, SECOND]),
    ([], [left(SECOND, A_PERSON)], FIRST, "", []),
    # GitHub takes one pull request from a branch
    ([pull(BOT_EMAIL, author="me", number=666)], [], SECOND, "", []),
    ([pull(BOT_EMAIL, author="me", number=666)], [left(SECOND, A_PERSON)], THIRD, "", [SECOND]),
])
def test_the_branch_of_a_new_pull_request(tmp_path, pulls, branches, branch, head, said):
    decision, reasons = pull_request(tmp_path, pulls, branches=branches)
    assert (decision["action"], decision["branch"], decision["head"]) == ("create", branch, head)
    lines = json.loads((tmp_path / "verdict.json").read_text())["sections"][0]["lines"]
    assert [re.search("`(.*?)`", line)[1] for line in lines] == said
    # red, and the work goes on
    assert reasons == (["close #666 and delete its branch `bot/cluster-track`: that is a branch of the "
                        "release bot, and `me` opened the pull request"] if pulls else [])


def test_an_open_one_is_updated_on_the_branch_that_it_has(tmp_path):
    theirs = left(FIRST, A_PERSON)
    decision, reasons = pull_request(tmp_path, [pull(BOT_EMAIL, branch=SECOND)], branches=[theirs])
    assert (decision["action"], decision["branch"], decision["head"], reasons) == (
        "update", SECOND, "0" * 40, [])
    # what a stranger opened does not stop it, and is told
    decision, [reason] = pull_request(tmp_path, [
        pull(A_PERSON, author="me", number=666), pull(BOT_EMAIL, branch=SECOND)])
    assert (decision["action"], decision["number"]) == ("update", 300) and "close #666" in reason
    # a person opened a closed one again: that one is his, and the bot waits
    decision, [reason] = pull_request(tmp_path, [
        pull(BOT_EMAIL, branch=SECOND, number=301), pull(BOT_EMAIL, A_PERSON)])
    assert decision["action"] == "leave" and "#300 has work that is not the bot's" in reason


def test_a_commit_that_github_signed_for_the_bot_is_the_bots(tmp_path):
    assert pull_request(tmp_path, [pull(signed(), signed())])[0]["action"] == "update"


def no_decision(tmp_path, pulls, branches=(), title="chore(pins): x"):
    """The one red reason, when the bot decides nothing at all."""
    bump, verdict = tmp_path / "bump.json", tmp_path / "verdict.json"
    bump.write_text(json.dumps({"title": title, "body": "text", "moves": [], "red": False}))
    proc = run("bot-pull-request", "--bump", bump, "--verdict", verdict, "--github",
               on_github(tmp_path / "github", pulls, branches))
    assert proc.returncode == 1 and proc.stdout == "" and "error: " in proc.stderr
    [reason] = json.loads(verdict.read_text())["red"]
    return reason


# GitHub answers late, or it has more commits than it lists
@pytest.mark.parametrize("title", ["chore(pins): x", None])
@pytest.mark.parametrize("commits", [[], [BOT_EMAIL], [BOT_EMAIL, A_PERSON]])
def test_nothing_is_written_when_the_last_commit_is_not_in_the_list(tmp_path, title, commits):
    late = dict(pull(BOT_EMAIL), head="c" * 40, commits=numbered(commits))
    reason = no_decision(tmp_path, [late], title=title)
    assert "GitHub does not list the last commit of `bot/cluster-track`" in reason
    assert "delete" not in reason       # it can be the work of a person
    if commits and title:
        late = dict(left(FIRST, *commits), head="c" * 40)
        assert "the last commit of `bot/cluster-track`" in no_decision(tmp_path, [], [late])


def test_a_branch_that_does_not_begin_on_main_is_red_with_the_reason(tmp_path):
    reason = no_decision(tmp_path, [], [dict(left(FIRST), commits=None)])
    assert "the branch `bot/cluster-track` has no commit in common with main" in reason
    assert "delete it, or give it another name" in reason
    # not when nobody needs the name
    assert pull_request(tmp_path, [pull(BOT_EMAIL)], branches=[
        dict(left(SECOND), commits=None)])[0]["action"] == "update"


@pytest.mark.parametrize("theirs, reason", [
    ([BOT_EMAIL], "close #666 and delete its branch `bot/cluster-track`: that is a branch of the "
                  "release bot, and `me` opened the pull request"),
    ([BOT_EMAIL, A_PERSON], "close #666: `bot/cluster-track` is a branch of the release bot, and `me` "
                            "opened the pull request. Keep the branch as long as somebody needs it: "
                            "it has work of a person (0000001)")])
def test_nobody_is_told_to_delete_the_work_of_a_person(tmp_path, theirs, reason):
    stranger = pull(*theirs, author="me", number=666)
    assert pull_request(tmp_path, [stranger])[1] == [reason]
    # a list that is not complete stops nothing: he must not be able to do that
    decision, [reason] = pull_request(tmp_path, [dict(stranger, head="c" * 40)])
    assert decision["action"] == "create" and "delete" not in reason and "close #666" in reason


@pytest.mark.parametrize("auto_merge", [True, False])
def test_an_update_takes_auto_merge_off_first(tmp_path, auto_merge):
    # the yes, the bot's or a person's, was for the lines before the update
    open_one = pull(BOT_EMAIL, auto_merge=auto_merge)
    assert pull_request(tmp_path, [open_one])[0]["stopAutoMerge"] is auto_merge
    # not touched
    assert pull_request(tmp_path, [open_one], None, True)[0]["stopAutoMerge"] is False


def test_a_pull_request_that_a_person_stopped_is_never_closed(tmp_path):
    # the next one would have no label, and would merge by itself
    held = pull(BOT_EMAIL, labels=["hold"])
    assert pull_request(tmp_path, [held])[0]["action"] == "update"
    decision, reasons = pull_request(tmp_path, [held], None)
    assert decision["action"] == "none" and reasons == []
    lines = json.loads((tmp_path / "verdict.json").read_text())["sections"][0]["lines"]
    assert "somebody stopped #300 (it has the label `hold`)" in lines[0]


@pytest.mark.parametrize("pulls, title, says", [
    ([], "chore(pins): x", "opens a pull request with this bump, waits for its checks, and "),
    ([pull(BOT_EMAIL)], "chore(pins): x", "updates #300 with this bump, waits for its checks, and "),
    ([], None, "changes no pull request. "),
    ([pull(BOT_EMAIL)], None, "closes #300, because nothing is left to move. "),
    ([pull(BOT_EMAIL, labels=["hold"])], None, "changes no pull request. "),
    ([pull(A_PERSON)], "chore(pins): x", "leaves #300 as it is. "),
])
@pytest.mark.parametrize("switch", ["bot-owned", "report-only", "maybe"])
def test_a_dry_run_says_what_the_bot_would_do(tmp_path, pulls, title, says, switch):
    (tmp_path / "bump.json").write_text(json.dumps(
        {"title": title, "body": "x", "moves": [], "red": False}))
    policy = tmp_path / POLICY
    policy.parent.mkdir(parents=True)
    with open(os.path.join(REPO, POLICY), encoding="utf-8") as fh:
        policy.write_text(re.sub("(?m)^autoMerge: .*$", "autoMerge: " + switch, fh.read()))
    proc = run("bot-pull-request", "--bump", tmp_path / "bump.json", "--dry-run", "--repo", tmp_path,
               "--github", on_github(tmp_path / "github", pulls))
    if switch == "maybe":
        assert proc.returncode == 1 and proc.stdout == "" and "autoMerge" in proc.stderr
        return
    # red when the real run would be
    theirs = "leaves" in says
    assert proc.returncode == theirs and ("not the bot's" in proc.stdout) is theirs
    assert "This is a dry run, and nothing is changed. Without it the release bot " + says in proc.stdout
    if says.endswith("and "):
        assert ("merges it when" in proc.stdout) is (switch == "bot-owned")
        assert ("leaves the merge to a person" in proc.stdout) is (switch == "report-only")
    assert "cluster-track.yaml --ref main -f dry_run=false" in proc.stdout


@pytest.mark.parametrize("text", ["", "null", "[{}]", "[1]", "{}", "<html>"])
def test_an_unreadable_list_is_no_decision(tmp_path, text):
    (tmp_path / "bump.json").write_text('{"title": "x", "body": "x", "moves": [], "red": false}')
    folder = on_github(tmp_path / "github", text)
    for name, other in (("all-pulls.json", "branches.json"), ("branches.json", "all-pulls.json")):
        (folder / name).write_text(text)
        (folder / other).write_text("[]")
        proc = run("bot-pull-request", "--bump", tmp_path / "bump.json", "--github", folder)
        assert proc.returncode == 1 and proc.stdout == "", (name, text)
        (folder / name).unlink()
        proc = run("bot-pull-request", "--bump", tmp_path / "bump.json", "--github", folder)
        assert proc.returncode == 1 and proc.stdout == ""


# --- bot-pull-request.sh -----------------------------------------------------------
GH = r"""#!/usr/bin/env python3
# A GitHub with the pull requests of $STATE: enough of `gh` for the scripts.
import json, os, subprocess, sys, tempfile, time, urllib.parse
path = os.environ["STATE"]
state = json.load(open(path))
args = sys.argv[1:]
BOT, WEB = "k4all-release-bot[bot]", "noreply@github.com"
EMAIL = "369203270+" + BOT + "@users.noreply.github.com"
TOKEN = os.environ.get("GH_TOKEN")
def git(*a, stdin=None, **env):
    return subprocess.run(("git", "-C", os.environ["ORIGIN"]) + a, capture_output=True, text=True,
                          check=True, input=stdin, env=dict(os.environ, **env)).stdout
def number_of(text):
    [found] = [p for p in state["pulls"] if str(p["number"]) == text]
    return found
def save():
    json.dump(state, open(path, "w"))
def runs(sha):
    # state["checks"]: {check: conclusion, or "" while it runs}, for every commit
    return [{"id": i, "name": name, "app": {"slug": "github-actions"},
             "status": "completed" if word else "in_progress", "conclusion": word or None}
            for i, (name, word) in enumerate(state["checks"].items())]
def only_the_bot():
    assert TOKEN == "app-token", "this is for the bot's token"
if args[:2] == ["pr", "merge"]:
    only_the_bot()
    state["calls"].append(args)
    p = number_of(args[2])
    if "--disable-auto" in args:
        assert p.get("auto_merge"), "auto-merge is not on"
        p["auto_merge"] = None
        save()
        sys.exit()
    assert [args[3], args[4], args[6], args[8]] == \
        ["--merge", "--match-head-commit", "--subject", "--body-file"] and len(args) == 10
    head = git("rev-parse", "refs/heads/" + p["ref"]).strip()
    green = {each["name"] for each in runs(head) if each["conclusion"] == "success"}
    save()
    if state.get("refuses"):
        p.update(state.get("meanwhile", {}))
        save()
        sys.exit(state["refuses"])
    if p["state"] != "open" or args[5] != head:
        sys.exit("Head branch was modified. Review and try the merge again.")
    if not set(state["required"]) <= green:
        sys.exit("X Pull request #%s is not mergeable: the base branch policy prohibits the merge."
                 % args[2])
    tree = git("merge-tree", "--write-tree", "main", head).strip()
    who = {"GIT_%s_%s" % (role, what): "x" for role in ("AUTHOR", "COMMITTER")
           for what in ("NAME", "EMAIL")}
    who["GIT_COMMITTER_EMAIL"] = WEB
    merged = git("commit-tree", tree, "-p", "main", "-p", head, "-m", args[7], "-m",
                 open(args[9]).read(), **who).strip()
    git("update-ref", "refs/heads/main", merged)
    git("update-ref", "-d", "refs/heads/" + p["ref"])
    p.update(state="closed", merged=True, sha=head, merge_commit_sha=merged)
    save()
    sys.exit(state.get("lost"))      # merged, and the answer got lost
if args[0] == "issue":
    state["calls"].append(args[:3])
    [mine] = state["issues"] or [None]
    body = open(args[args.index("--body-file") + 1]).read() if "--body-file" in args else None
    if args[1] == "list":
        print(json.dumps(state["issues"]))
    elif args[1] == "create":
        state["issues"].append({"number": 900, "title": args[args.index("--title") + 1],
                                "body": body})
    elif args[1] == "edit":
        mine["body"] = body
    elif args[1] == "close":
        state["issues"].remove(mine)
    save()
    sys.exit()
if args[:2] == ["release", "list"]:
    # one of gh's releases for each of state["releases"]; a draft only for who may write
    print(json.dumps([dict(each, isLatest=each["tagName"] == state["latest"])
                      for each in state["releases"] if not each["isDraft"] or TOKEN == "app-token"]))
    sys.exit()
assert args.pop(0) == "api"
method, fields, jq, url, every_page, accept = "GET", {}, None, None, False, None
head_too = "--include" in args
while args:
    arg = args.pop(0)
    if arg == "-X": method = args.pop(0)
    elif arg == "-H": accept = args.pop(0)
    elif arg == "-f":
        key, _, value = args.pop(0).partition("="); fields[key] = value
    elif arg == "--jq": jq = args.pop(0)
    elif arg == "--paginate": every_page = True
    elif arg == "--input":
        args.pop(0); fields = json.load(sys.stdin)
    elif not arg.startswith("--"): url = arg
state["calls"].append([method, url, sorted(fields)])
if "{owner}" in url:
    # gh takes it from the checkout: there is none before the checkout
    here = os.getcwd()
    assert any(os.path.exists(os.path.join(here[:i], ".git")) for i in range(1, len(here) + 1)
               if here[i:i + 1] in ("", "/")), "not a git repository"
if method != "GET":
    save()      # who tried it is known, also without the right to do it
    only_the_bot()
def commit(sha):
    author, committer = git("log", "-1", "--format=%ae %ce", sha).split()
    # no key here: what this file committed for the App is what GitHub signs
    return {"sha": sha, "author": {"login": BOT} if author == EMAIL else None,
            "parents": [{"sha": each} for each in git("log", "-1", "--format=%P", sha).split()],
            "commit": {"author": {"email": author}, "committer": {"email": committer},
                       "verification": {"verified": sha in state["signed"]}}}
def shown(p):
    repo, now = {"full_name": "gpillon/k4all"}, time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    return dict({"user": {"login": BOT}, "draft": False, "auto_merge": None, "labels": [],
                 "created_at": now, "merged_at": now if p.get("merged") else None}, **dict(
        p, base={"ref": p.get("base", "main"), "repo": repo},
        head={"sha": p.get("sha") or git("rev-parse", "refs/heads/" + p["ref"]).strip(), "ref": p["ref"],
              "repo": {"full_name": p["fork"]} if p.get("fork") else repo}))
parts, asked = url.partition("?")[0].split("/")[3:], urllib.parse.parse_qs(url.partition("?")[2])
out = {}
if method == "GET" and parts == ["pulls"]:
    out = [shown(p) for p in state["pulls"] if p["state"] == "open"
           and asked.get("head", [None])[0] in (
               None, p.get("fork", "gpillon/").split("/")[0] + ":" + p["ref"])
           and p.get("base", "main") in asked.get("base", [p.get("base", "main")])]
elif method == "GET" and parts[0] == "pulls" and not parts[2:]:
    out = shown(number_of(parts[1]))
elif method == "GET" and parts[0] == "pulls" and parts[2:] == ["commits"]:
    ref = number_of(parts[1])["ref"]
    out = [commit(sha) for sha in git("log", "--format=%H", "main.." + ref).split()
           if sha != state.get("late")]     # GitHub does not know it yet
elif method == "GET" and parts[0] == "pulls" and parts[2:] == ["files"]:
    ref = "refs/heads/" + number_of(parts[1])["ref"]
    git("update-ref", "refs/pull/%s/head" % parts[1], ref)
    out = [{"filename": name} for name in git("diff", "--name-only", "main..." + ref).split()]
elif method == "GET" and parts[0] == "collaborators" and parts[2:] == ["permission"]:
    # {login: what he may do}. Everybody may read a public repository, and of an App GitHub
    # says "none", whatever it may do. None: GitHub does not answer
    may = dict({"gpillon": "admin"}, **state.get("may", {}))
    out = {"permission": may.get(parts[1], "none" if parts[1].endswith("[bot]") else "read")}
    if out["permission"] is None:
        save()
        print(json.dumps({"message": "Server Error", "permission": "read"}))
        sys.exit("gh: Server Error (HTTP 502)")
elif method == "GET" and parts[0] == "commits" and parts[2:] == ["pulls"]:
    out = [shown(p) for p in state["pulls"] if p.get("merge_commit_sha") == parts[1]]
    if out and state.get("unknown", {}).get(parts[1]):
        state["unknown"][parts[1]] -= 1     # merged a moment ago
        out = []
elif method == "GET" and parts[0] == "contents":
    assert accept == "Accept: application/vnd.github.raw+json"
    save()
    print(git("show", "%s:%s" % (asked["ref"][0], "/".join(parts[1:]))), end="")
    sys.exit()
elif method == "GET" and parts == ["releases"]:
    out = [{"tag_name": each["tagName"], "draft": each["isDraft"], "created_at": "2020-01-01T00:00:00Z",
            "updated_at": each.get("changed", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))}
           for each in state["releases"] if not each["isDraft"] or TOKEN == "app-token"]
elif method == "GET" and parts[:2] == ["releases", "tags"]:
    out = {"assets": [{"name": "promotion.json", "state": "uploaded", "digest": None,
                       "created_at": "2026-12-01T00:00:00Z"}] if parts[2] in state.get("records", []) else []}
elif method == "GET" and parts[:3] == ["git", "matching-refs", "heads"]:
    out = [{"ref": line.split()[1], "object": {"sha": line.split()[0]}} for line in git(
        "for-each-ref", "--format=%(objectname) %(refname)",
        "refs/heads/" + "/".join(parts[3:])).splitlines()]
elif method == "GET" and parts[:3] == ["git", "ref", "tags"]:
    out = {"object": {"sha": git("rev-parse", "refs/tags/" + parts[3]).strip()}}
elif method == "GET" and parts[0] == "pulls" and parts[2:] == ["reviews"]:
    out = number_of(parts[1]).get("reviews", [])
elif method == "GET" and parts[0] == "commits" and parts[2:] == ["check-runs"]:
    git("rev-parse", "--verify", parts[1] + "^{commit}")
    out = {"check_runs": runs(parts[1])}
elif method == "GET" and parts == ["releases"]:
    out = [{"tag_name": each["tagName"], "draft": each["isDraft"], "prerelease": each["isPrerelease"],
            "assets": []} for each in state["releases"] if not each["isDraft"] or TOKEN == "app-token"]
elif method == "GET" and parts == ["releases", "latest"]:
    out = {"tag_name": state["latest"]}
elif method == "GET" and parts[0] == "compare":
    base, head = parts[1].split("...")
    if subprocess.run(["git", "-C", os.environ["ORIGIN"], "merge-base", base, head],
                      capture_output=True).returncode:
        save()
        said = "No common ancestor between %s and %s." % (base, head)
        print(json.dumps({"message": said, "status": "404"}))
        sys.exit("gh: %s (HTTP 404)" % said)
    out = {"commits": [commit(sha) for sha in
                       git("log", "--reverse", "--format=%H", base + ".." + head).split()],
           "behind_by": int(git("rev-list", "--count", head + ".." + base))}
elif method == "GET" and parts[:2] == ["rules", "branches"]:
    out = [{"type": "required_status_checks", "parameters": {"required_status_checks": [
        {"context": each} for each in state["required"]]}}]
elif method == "GET" and parts[0] == "issues" and parts[2:] == ["labels"]:
    out = number_of(parts[1]).get("labels", [])
elif method == "GET" and parts[0] == "issues" and parts[2:] == ["events"]:
    # GitHub has many other ones, of which some have a label too
    out = [{"event": "closed", "created_at": "2020-01-01T00:00:00Z"}] + number_of(parts[1]).get("events", [])
elif method == "GET" and parts[2:] == ["comments"]:
    out = [{"id": i, "user": {"login": BOT}, "body": body} for i, body in enumerate(state["comments"])]
elif method == "POST" and parts == ["git", "trees"]:
    if state.get("racer"):      # a person pushes while the bot makes its commit
        git("update-ref", *state.pop("racer"))
    with tempfile.TemporaryDirectory() as work:
        index = {"GIT_INDEX_FILE": work + "/index"}
        git("read-tree", fields["base_tree"], **index)
        for each in fields["tree"]:
            assert each["type"] == "blob"
            if each.get("sha", "") is None:     # so GitHub takes a file out
                git("update-index", "--index-info", stdin="0 %040d\t%s\n" % (0, each["path"]), **index)
                continue
            blob = git("hash-object", "-w", "--stdin", stdin=each["content"]).strip()
            git("update-index", "--add", "--cacheinfo",
                "%s,%s,%s" % (each["mode"], blob, each["path"]), **index)
        out = {"sha": state.get("tree") or git("write-tree", **index).strip()}
elif method == "POST" and parts == ["git", "commits"]:
    # GitHub signs only what names nobody itself
    assert sorted(fields) == ["message", "parents", "tree"]
    parents = [arg for sha in fields["parents"] for arg in ("-p", sha)]
    out = {"sha": git("commit-tree", fields["tree"], *parents, "-m", fields["message"],
                      GIT_AUTHOR_NAME=BOT, GIT_AUTHOR_EMAIL=EMAIL, GIT_COMMITTER_NAME="GitHub",
                      GIT_COMMITTER_EMAIL=WEB).strip()}
    state["signed"].append(out["sha"])
elif method == "POST" and parts == ["git", "tags"]:
    assert sorted(fields) == ["message", "object", "tag", "type"] and fields["type"] == "commit"
    text = "object %%(object)s\ntype commit\ntag %%(tag)s\ntagger bot <x@y> %d +0000\n\n%%(message)s" % (
        time.time()) % fields
    out = {"sha": git("mktag", stdin=text).strip()}
elif method == "POST" and parts == ["git", "refs"]:
    if state.get("no_tag"):
        save()
        sys.exit(state["no_tag"])
    done = subprocess.run(["git", "-C", os.environ["ORIGIN"], "update-ref", fields["ref"],
                           fields["sha"], "0" * 40], capture_output=True)
    if done.returncode:
        sys.exit("gh: Reference already exists (HTTP 422)")
    if state.get("lost_tag"):
        save()
        sys.exit(state["lost_tag"])     # made, and the answer got lost
elif method == "POST" and parts == ["pulls"]:
    out = {"number": 300 + len(state["pulls"])}
    git("rev-parse", "--verify", "refs/heads/" + fields["head"])
    state["pulls"].append(dict(out, state="open", ref=fields["head"], title=fields["title"],
                               body=fields["body"]))
    if state.get("between"):    # a person pushes before the bot adds the fragment
        git("update-ref", *state.pop("between"))
elif method == "POST" and parts[2:] == ["comments"]:
    state["comments"].append(fields["body"])
elif method == "PATCH" and parts[:2] == ["issues", "comments"]:
    state["comments"][int(parts[2])] = fields["body"]
elif method == "PATCH":
    number_of(parts[1]).update(fields)
else:
    sys.exit("gh: no answer for %s %s" % (method, url))
save()
# state["page"]: how much a page has; the next ones only come with --paginate
key = "check_runs" if "check_runs" in out else None
rows, page = out[key] if key else out, state.get("page", 100)
if method == "GET" and isinstance(rows, list):
    pages = [rows[i:i + page] for i in range(0, len(rows), page)] or [[]]
    pages = [{key: each} if key else each for each in pages[:None if every_page else 1]]
else:
    pages = [out]
if head_too:
    print("HTTP/2.0 200 OK\n")
if "--silent" not in sys.argv:
    if jq is None:
        print("".join(map(json.dumps, pages)))
    else:
        done = subprocess.run(["jq", "-r", jq], input="".join(map(json.dumps, pages)), text=True,
                              check=True, capture_output=True)
        print(done.stdout, end="")
"""


class GitHub:
    """A bare origin, a checkout of its main, and a fake `gh`."""

    def __init__(self, path):
        self.path = path
        self.origin, self.state = path / "origin.git", path / "state.json"
        self.env = dict(os.environ, STATE=str(self.state), ORIGIN=str(self.origin),
                        GH_TOKEN="app-token",
                        PATH="%s:%s" % (path / "bin", os.environ["PATH"]),
                        GITHUB_REPOSITORY_OWNER="gpillon", GIT_CONFIG_GLOBAL=os.devnull,
                        GIT_CONFIG_SYSTEM=os.devnull)
        for name in ("GITHUB_STEP_SUMMARY", "GITHUB_OUTPUT"):
            self.env.pop(name, None)
        checks = ["lint-and-test", "chart-pins", "coupled-pins", "kind-e2e"]
        self.state.write_text(json.dumps({"calls": [], "comments": [], "pulls": [], "signed": [],
                                          "issues": [], "latest": "v2.8.0", "required": checks,
                                          "checks": dict.fromkeys(checks, "success")}))
        (path / "bin").mkdir()
        (path / "bin" / "gh").write_text(GH)
        (path / "bin" / "gh").chmod(0o755)
        self.git(path, "init", "--quiet", "--bare", "-b", "main", self.origin)
        # as GitHub: a commit of the API is there before a branch has it
        self.git(self.origin, "config", "uploadpack.allowAnySHA1InWant", "true")
        seed = path / "seed"
        for name in (MANIFEST, POLICY, "bootc/Containerfile", "bootc/upgrade/change-areas.yaml"):
            (seed / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(os.path.join(REPO, name), seed / name)
        self.seed(seed)
        self.git(seed, "init", "--quiet", "-b", "main")
        self.commit(seed, "main")

    def seed(self, tree):
        """More files of main, for a test."""

    def git(self, cwd, *args):
        return subprocess.run(("git",) + args, cwd=cwd, env=self.env, capture_output=True,
                              text=True, check=True).stdout

    def commit(self, cwd, branch):
        self.git(cwd, "add", "-A")
        self.git(cwd, "-c", "user.name=x", "-c", "user.email=me@example.org",
                 "commit", "--quiet", "-m", "x")
        self.git(cwd, "push", "--quiet", self.origin, "HEAD:refs/heads/" + branch)

    def saved(self, key):
        return json.loads(self.state.read_text())[key]

    def save(self, **values):
        self.state.write_text(json.dumps(dict(json.loads(self.state.read_text()), **values)))

    def bumped(self, patch):
        """(moves, manifest) of a bump of MetalLB by ``patch`` versions."""
        text = (self.path / "seed" / MANIFEST).read_text()
        old = yaml.safe_load(text)["spec"]["components"]["metallb"]["version"]
        new = re.sub(r"\d+$", lambda last: str(int(last[0]) + patch), old)
        line = 'version: "%s"\n'
        assert text.count(line % old) == 1
        return ([{"pin": "metallb.version", "from": old, "to": new}],
                text.replace(line % old, line % new))

    def bump(self, patch=0, title="chore(pins): x", red=False, moves=None, manifest=None):
        """The directory with a bump by ``patch`` versions or, with 0, with
        nothing to move."""
        bump = self.path / "bump"
        shutil.rmtree(bump, ignore_errors=True)
        bump.mkdir()
        good_moves, good_manifest = self.bumped(patch) if patch else ([], None)
        title = title if patch else None
        (bump / "bump.json").write_text(json.dumps(
            {"title": title, "body": "body of " + str(title), "red": red,
             "moves": good_moves if moves is None else moves}))
        if patch:
            (bump / "k4all-release.yaml").write_text(manifest or good_manifest)
        return bump

    def run(self, *args, **kwargs):
        """bot-pull-request.sh with a ``bump`` of these arguments; (process, its
        verdict's red reasons or None)."""
        bump, checkout = self.bump(*args, **kwargs), self.path / "checkout"
        verdict = self.path / "verdict.json"
        shutil.rmtree(checkout, ignore_errors=True)
        verdict.unlink(missing_ok=True)
        self.git(self.path, "clone", "--quiet", "--branch", "main", self.origin, checkout)
        proc = subprocess.run(["bash", os.path.join(UPGRADE, "bot-pull-request.sh"), bump, verdict],
                              cwd=checkout, env=self.env, capture_output=True, text=True,
                              check=False)
        return proc, json.loads(verdict.read_text())["red"] if verdict.exists() else None

    def pulls(self):
        return self.saved("pulls")

    def persons_commit(self, branch, name="mine"):
        """A person pushes a commit to ``branch``: its SHA."""
        tree = self.path / "person"
        shutil.rmtree(tree, ignore_errors=True)
        self.git(self.path, "clone", "--quiet", "--branch", branch, self.origin, tree)
        (tree / name).write_text("x")
        self.commit(tree, branch)
        return self.at(branch)

    def at(self, branch):
        return self.git(self.origin, "rev-parse", "refs/heads/" + branch).strip()

    def branches(self):
        """The ones of the bot."""
        return self.git(self.origin, "for-each-ref", "--format=%(refname:lstrip=2)",
                        "refs/heads/bot").split()

    def close(self, **last):
        """A person closes the last pull request."""
        *others, mine = self.pulls()
        self.save(pulls=others + [dict(mine, state="closed", **last)])

    def paths(self):
        return self.git(self.origin, "diff", "--name-only", "main", "bot/cluster-track").split()


@pytest.fixture
def github(tmp_path):
    return GitHub(tmp_path)


def test_the_first_run_opens_the_pull_request_with_its_fragment(github):
    proc, red = github.run(1)
    assert proc.returncode == 0 and red == [], proc.stderr
    [opened] = github.pulls()
    assert (opened["title"], opened["body"]) == ("chore(pins): x", "body of chore(pins): x")
    assert github.paths() == [MANIFEST, "bootc/upgrade/changes/300.yaml"]
    authors = github.git(github.origin, "log", "--format=%an %ae", "main..bot/cluster-track")
    assert set(authors.splitlines()) == {"k4all-release-bot[bot] " + BOT_EMAIL}
    # GitHub made and signed each commit: a push of the script's own would be unsigned
    commits = github.git(github.origin, "log", "--format=%H", "main..bot/cluster-track").split()
    assert commits and set(commits) <= set(json.loads(github.state.read_text())["signed"])
    # the check of the pull request takes the fragment
    tree = github.path / "tree"
    github.git(github.path, "clone", "--quiet", "--branch", "bot/cluster-track",
               github.origin, tree)
    proc = run("fragment", "--pull-request", "300", "--repo", tree,
               stdin="\0".join(github.paths()))
    assert proc.returncode == 0, proc.stdout


def test_the_next_run_updates_it_on_top_of_main(github):
    github.run(1)
    (github.path / "seed" / "other").write_text("x")
    github.commit(github.path / "seed", "main")
    proc, red = github.run(2, title="chore(pins): y")
    assert proc.returncode == 0 and red == [], proc.stderr
    [updated] = github.pulls()
    assert (updated["title"], updated["state"]) == ("chore(pins): y", "open")
    assert github.paths() == [MANIFEST, "bootc/upgrade/changes/300.yaml"]
    assert github.git(github.origin, "show", "bot/cluster-track:" + MANIFEST) == \
        github.bumped(2)[1]


def test_a_pull_request_with_a_persons_commit_is_red_and_untouched(github):
    github.run(1)
    seed = github.path / "seed"
    github.git(seed, "fetch", "--quiet", github.origin, "bot/cluster-track")
    github.git(seed, "switch", "--quiet", "--detach", "FETCH_HEAD")
    (seed / "mine").write_text("x")
    github.commit(seed, "bot/cluster-track")
    head = github.git(github.origin, "rev-parse", "bot/cluster-track")
    proc, red = github.run(2)
    assert proc.returncode == 1 and "#300" in red[0]
    assert github.git(github.origin, "rev-parse", "bot/cluster-track") == head


def test_a_commit_that_a_person_amended_is_red_and_untouched(github):
    github.run(1)
    seed = github.path / "seed"
    github.git(seed, "fetch", "--quiet", github.origin, "bot/cluster-track")
    github.git(seed, "switch", "--quiet", "--detach", "FETCH_HEAD")
    (seed / "mine").write_text("x")
    github.git(seed, "add", "mine")
    github.git(seed, "-c", "user.name=x", "-c", "user.email=me@example.org",
               "commit", "--quiet", "--amend", "--all", "--no-edit")
    github.git(seed, "push", "--quiet", "--force", github.origin, "HEAD:refs/heads/bot/cluster-track")
    proc, red = github.run(2)
    assert proc.returncode == 1 and "#300" in red[0]
    assert github.git(github.origin, "show", "bot/cluster-track:mine") == "x"


def test_nothing_left_to_move_closes_it(github):
    github.run(1)
    assert github.run(red=True)[1] == []
    assert github.pulls()[0]["state"] == "open"
    proc, red = github.run()
    assert proc.returncode == 0 and red == [], proc.stderr
    assert github.pulls()[0]["state"] == "closed"
    # the planner writes the comment, as the ones of the issues
    [said] = json.loads(github.state.read_text())["comments"]
    assert said == pull_request(github.path, [pull(BOT_EMAIL)], None)[0]["comment"]
    assert "Nothing is left to move" in said
    assert "bot/cluster-track" not in github.git(github.origin, "branch")
    # and the next bump opens a new one
    github.run(3)
    assert [each["state"] for each in github.pulls()] == ["closed", "open"]


# --- the branch that a closed one left ---
def test_a_branch_with_a_persons_commit_stays_when_its_pull_request_is_closed(github, tmp_path):
    output = tmp_path / "output"
    github.run(1)
    theirs = github.persons_commit(FIRST)
    github.close()
    github.env["GITHUB_OUTPUT"] = str(output)
    proc, red = github.run(2)
    assert proc.returncode == 0 and red == [], proc.stderr
    assert "`bot/cluster-track` has work of a person (%s)" % theirs[:7] in proc.stdout
    assert github.at(FIRST) == theirs
    assert [(each["ref"], each["state"]) for each in github.pulls()] == [
        (FIRST, "closed"), (SECOND, "open")]
    assert output.read_text() == "head=%s\n" % github.at(SECOND)
    # it has the bump and its fragment, and nothing of the person
    assert github.git(github.origin, "diff", "--name-only", "main", SECOND).split() == [
        MANIFEST, "bootc/upgrade/changes/301.yaml"]
    # the next runs stay with that one, and close it when nothing is left
    assert github.run(3)[1] == [] and len(github.pulls()) == 2
    assert github.git(github.origin, "show", SECOND + ":" + MANIFEST) == github.bumped(3)[1]
    assert github.run()[1] == [] and github.pulls()[1]["state"] == "closed"
    assert github.branches() == [FIRST] and github.at(FIRST) == theirs


def test_a_branch_that_only_the_bot_wrote_is_used_again(github):
    github.run(1)
    github.close()
    old = github.at(FIRST)
    proc, red = github.run(2)
    assert proc.returncode == 0 and red == [], proc.stderr
    assert github.branches() == [FIRST] and github.at(FIRST) != old
    assert [each["state"] for each in github.pulls()] == ["closed", "open"]


# When the person pushes: the bot read the branch before both.
MOMENTS = ["while the bot makes its commit", "right before its push"]
BETWEEN = "after the first of its two pushes for a new pull request"


def race(hub, branch, start="main", moment=MOMENTS[1]):
    """A person pushes to ``branch``, from ``start``, in this moment of the bot's next run."""
    tree, git = hub.path / "racer", hub.path / "bin" / "git"
    hub.git(hub.path, "clone", "--quiet", "--branch", start, hub.origin, tree)
    (tree / "theirs").write_text("mine\n")
    hub.commit(tree, "race")
    sha, real = hub.git(hub.origin, "rev-parse", "race").strip(), shutil.which("git")
    if moment != MOMENTS[1]:
        hub.save(**{"between" if moment == BETWEEN else "racer": ["refs/heads/" + branch, sha]})
        return sha
    git.write_text('#!/bin/bash\nif [ "$1" = push ] && [ ! -e "$0.done" ]; then\n  touch "$0.done"\n'
                   '  "%s" -C "$ORIGIN" update-ref "refs/heads/%s" %s\nfi\nexec "%s" "$@"\n'
                   % (real, branch, sha, real))
    git.chmod(0o755)
    return sha


def refused(branch):
    """The red reason of a push that GitHub refused."""
    return ("somebody changed `%s` while the release bot worked, and it left the branch as it is: "
            "start the workflow again" % branch)


@pytest.mark.parametrize("moment", MOMENTS)
@pytest.mark.parametrize("there", ["nothing", "the branch of a closed one", "an open one"])
def test_a_push_of_a_person_a_moment_before_the_bots_is_not_lost(github, there, moment):
    if there != "nothing":
        github.run(1)
    if there == "the branch of a closed one":
        github.close()
    before = len(github.pulls())
    theirs = race(github, FIRST, "main" if there == "nothing" else FIRST, moment)
    proc, red = github.run(2)
    # the issue says it, and the next run sees the commit
    assert proc.returncode == 1 and red == [refused(FIRST)] and "stale info" in proc.stderr
    assert github.at(FIRST) == theirs and len(github.pulls()) == before
    proc, red = github.run(2)
    assert github.at(FIRST) == theirs
    assert (red == []) is (there != "an open one"), proc.stderr
    assert github.branches() == [FIRST] + [SECOND] * (there != "an open one")


def test_a_push_of_a_person_between_the_two_of_the_bot_is_not_lost(github):
    theirs = race(github, FIRST, moment=BETWEEN)
    proc, red = github.run(1)
    assert proc.returncode == 1 and red == [refused(FIRST)], proc.stderr
    assert github.at(FIRST) == theirs and len(github.pulls()) == 1


def test_a_push_of_a_person_while_the_bot_closes_keeps_the_pull_request_open(github):
    github.run(1)
    theirs = race(github, FIRST, FIRST)
    proc, red = github.run()
    assert proc.returncode == 1 and red == [refused(FIRST)], proc.stderr
    assert github.at(FIRST) == theirs and github.saved("comments") == []
    assert [each["state"] for each in github.pulls()] == ["open"]


# {name: (author, committer, whether GitHub signed it, whether it is a merge of main)}
LOOK_ALIKES = {
    "a conflict that a person solved on GitHub's page": ("me@example.org", WEB_FLOW, True, True),
    "an amend with the bot's address": (BOT_EMAIL, BOT_EMAIL, False, False),
    "a commit that GitHub does not list yet": ("me@example.org", "me@example.org", False, False),
}


def look_alike(hub, name, branch):
    """The work of a person on ``branch`` that is hard to tell from the bot's: its SHA."""
    author, committer, by_github, merge = LOOK_ALIKES[name]
    tree = hub.path / "look-alike"
    hub.git(hub.path, "clone", "--quiet", "--branch", branch, hub.origin, tree)
    (tree / "theirs").write_text("mine\n")
    hub.git(tree, "add", "-A")
    sha = hub.git(tree, "-c", "author.name=x", "-c", "author.email=" + author, "-c",
                  "committer.name=x", "-c", "committer.email=" + committer, "commit-tree",
                  hub.git(tree, "write-tree").strip(), "-p", "HEAD",
                  *(["-p", "origin/main"] if merge else []), "-m", "x").strip()
    hub.git(tree, "push", "--quiet", hub.origin, sha + ":refs/heads/" + branch)
    if by_github:
        hub.save(signed=hub.saved("signed") + [sha])
    if "not list" in name:
        hub.save(late=sha)
    return sha


@pytest.mark.parametrize("closed", [False, True])
@pytest.mark.parametrize("name", LOOK_ALIKES)
def test_what_only_looks_like_the_bots_is_never_lost(github, name, closed):
    github.run(1)
    theirs = look_alike(github, name, FIRST)
    if closed:
        github.close()
    proc, red = github.run(2)
    assert github.at(FIRST) == theirs
    if closed:      # then its commits come from another question, with that one in it
        assert (proc.returncode, red) == (0, []) and github.branches() == [FIRST, SECOND], proc.stderr
    else:
        [reason] = red
        assert proc.returncode == 1 and ("does not list" in reason or theirs[:7] in reason)
        # nor when there is nothing left to move
        assert github.run()[1] == red and github.at(FIRST) == theirs
        assert [each["state"] for each in github.pulls()] == ["open"]


def test_the_branch_of_somebody_without_a_commit_of_main_stays(github):
    tree = github.path / "seed"
    sha = github.git(tree, "-c", "user.name=x", "-c", "user.email=me@example.org", "commit-tree",
                     github.git(tree, "write-tree").strip(), "-m", "another beginning").strip()
    github.git(tree, "push", "--quiet", github.origin, sha + ":refs/heads/" + FIRST)
    proc, [reason] = github.run(1)
    assert proc.returncode == 1 and "has no commit in common with main" in reason, proc.stderr
    assert github.at(FIRST) == sha and github.pulls() == []
    # any other failure of the same question is no answer
    (github.path / "bin" / "gh").write_text(GH.replace("No common ancestor", "Server Error"))
    proc, red = github.run(1)
    assert proc.returncode != 0 and red is None


def test_what_a_stranger_opened_from_the_bots_branch_stops_nothing(github, tmp_path):
    github.run(1)
    github.close()
    old, output = github.at(FIRST), tmp_path / "output"
    github.save(pulls=github.pulls() + [{"number": 666, "state": "open", "ref": FIRST, "title": "x",
                                         "body": "y", "user": {"login": "somebody"}}])
    github.env["GITHUB_OUTPUT"] = str(output)
    for _ in range(2):      # it opens one, and updates it
        output.write_text("")
        proc, red = github.run(2)
        # red, with the work done
        assert proc.returncode == 1 and red == [
            "close #666 and delete its branch `bot/cluster-track`: that is a branch of the release "
            "bot, and `somebody` opened the pull request"]
        assert output.read_text() == "head=%s\n" % github.at(SECOND)
        assert github.at(FIRST) == old and len(github.pulls()) == 3


# The job that makes the bump runs upstream's charts and has no secret; the job
# with the App's token must not commit whatever the first one left.
@pytest.mark.parametrize("change", [
    lambda text: text + "# x\n",
    lambda text: text.replace("ghcr.io/kalik1/", "ghcr.io/somebody/"),
    lambda text: "x: 1\n",
])
def test_a_manifest_that_is_not_the_result_of_its_moves_is_never_pushed(github, change):
    text = change(github.bumped(1)[1])
    assert text != github.bumped(1)[1]
    proc, red = github.run(1, manifest=text)
    assert proc.returncode == 1 and "is not main's with the moves" in red[0], proc.stderr
    assert github.pulls() == [] and "bot/" not in github.git(github.origin, "branch")


def test_such_a_manifest_does_not_reach_an_open_pull_request(github):
    github.run(1)
    head = github.git(github.origin, "rev-parse", "bot/cluster-track")
    proc, red = github.run(2, manifest=github.bumped(2)[1] + "# x\n")
    assert proc.returncode == 1 and len(red) == 1
    assert github.git(github.origin, "rev-parse", "bot/cluster-track") == head


def moved(github, pin, change):
    """A move of ``pin`` from its version to ``change`` of it, and the
    manifest it gives, as if it were right."""
    components = yaml.safe_load(github.bumped(1)[1])["spec"]["components"]
    old = components[pin[:-len(".version")]]["version"]
    return [{"pin": pin, "from": old, "to": change(old)}]


@pytest.mark.parametrize("pin, change, why", [
    ("metallb.version", lambda old: "v0.0.1", "not in line"),
    ("metallb.version", lambda old: old, "not in line"),
    ("metallb.version", lambda old: "v99.0.0", "not in line"),
    ("metallb.version", lambda old: next_patch(old) + '"\n      source: "https://x/', "not in line"),
    ("argocd.version", lambda old: "99.0.0", "not in line"),
    ("kube-vip.version", next_patch, "no pin that the cluster track moves"),
    ("k4all-operator.version", next_patch, "no pin that the cluster track moves"),
    ("nothing.version", None, "no pin that the cluster track moves"),
])
def test_a_move_that_no_bump_makes_is_never_pushed(github, pin, change, why):
    moves = moved(github, pin, change) if change else [{"pin": pin, "from": "1", "to": "2"}]
    proc, red = github.run(1, moves=moves)
    assert proc.returncode == 1 and pin in red[0] and why in red[0], proc.stderr
    assert github.pulls() == [] and "bot/" not in github.git(github.origin, "branch")


def test_the_check_takes_every_move_the_track_can_make(tmp_path):
    _, new, moves, _ = everything_moves(tmp_path)
    (tmp_path / "bump.json").write_text(json.dumps({"moves": moves}))
    (tmp_path / "k4all-release.yaml").write_text(new)
    proc = run("cluster-bump", "apply", "--bump", tmp_path, "--repo", tmp_path / "repo")
    assert proc.returncode == 0, proc.stderr
    assert (tmp_path / "repo" / MANIFEST).read_text() == new


def test_a_push_that_fails_is_said(github):
    hook = github.origin / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    proc, red = github.run(1)
    # nobody pushed
    assert proc.returncode == 1 and red == [
        "GitHub did not take the push of the release bot to `bot/cluster-track`: start the workflow "
        "again"] and github.pulls() == []


def test_a_tree_that_is_not_the_one_of_the_checkout_is_never_pushed(github):
    # what GitHub was sent through its API is not what it made of it
    github.save(tree=github.git(github.origin, "rev-parse", "main^{tree}").strip())
    proc, red = github.run(1)
    assert proc.returncode != 0 and "another tree" in proc.stdout
    assert red is None and github.pulls() == []
    assert "bot/" not in github.git(github.origin, "branch")


def test_nothing_left_to_move_does_not_close_what_a_person_stopped(github):
    github.run(1)
    github.save(pulls=[dict(github.pulls()[0], labels=[{"name": "hold"}])])
    proc, red = github.run()
    assert proc.returncode == 0 and red == [], proc.stderr
    assert "stays open until a person closes it" in proc.stdout
    assert github.pulls()[0]["state"] == "open"


def test_the_pushed_commit_is_what_the_next_jobs_wait_for(github, tmp_path):
    output = tmp_path / "output"
    github.env["GITHUB_OUTPUT"] = str(output)
    for patch in (1, 2, 0):
        output.write_text("")
        github.run(patch, red=True)     # red: nothing to move does not close it
        head = github.git(github.origin, "rev-parse", "bot/cluster-track").strip()
        assert output.read_text() == "head=%s\n" % (head if patch else "")
