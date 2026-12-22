"""release-planner.py bump and bump-sources: which upstream versions are
in-line updates, which are out of line, and what could not be checked."""

import json
import os
import shutil

import pytest

from conftest import REPO
from planner import DATA, run

TODAY = "2026-12-22"
OLD = "2026-12-14"          # 8 days before
YOUNG = "2026-12-19"        # 3 days before
MANIFEST = "bootc/overlay/usr/local/share/k4all-release.yaml"
POLICY = "bootc/upgrade/bump-policy.yaml"


class Upstream:
    """The facts, with upstream at the pinned versions, and a copy of the
    fixture repository a test may change."""

    def __init__(self, path):
        self.path = path
        self.repo = path / "repo"
        shutil.copytree(os.path.join(DATA, "bump", "repo"), self.repo)
        self.sources = {}
        for tag in ("v1.20.5", "v1.19.10"):
            self.cilium(tag[1:], "2026-11-17")
        self.release("cilium/cilium-cli", "v0.20.3", "2026-11-12")
        self.release("kube-vip/kube-vip", "v1.3.1", "2026-10-19")
        self.argocd("10.19.1", "v3.6.3", "2026-11-24")
        self.release("kalik1/hangar", "v0.3.0", "2026-12-07")

    def add(self, source, version, day, **extra):
        date = day and (day if "T" in day else day + "T12:00:00Z")
        self.sources.setdefault(source, {"versions": []})["versions"].append(
            dict(extra, version=version, date=date))

    def release(self, repo, tag, day, prerelease=False):
        self.add("github:" + repo, tag, day, prerelease=prerelease,
                 url="https://github.com/%s/releases/tag/%s" % (repo, tag))

    def cilium(self, version, day):
        self.add("oci:quay.io/cilium/charts/cilium", version, day)
        self.release("cilium/cilium", "v" + version, day)

    def argocd(self, version, app, day):
        self.add("helm:https://argoproj.github.io/argo-helm#argo-cd", version, day, appVersion=app)
        self.release("argoproj/argo-helm", "argo-cd-" + version, day)

    def edit(self, file, old, new):
        path = self.repo / file
        text = path.read_text()
        assert old in text
        path.write_text(text.replace(old, new))

    def bump(self, today=TODAY):
        facts = self.path / "upstream.json"
        facts.write_text(json.dumps({"fetchedAt": today + "T05:00:00Z", "sources": self.sources}))
        proc = run("bump", "--today", today, "--upstream", facts, "--repo", self.repo)
        assert proc.stdout, proc.stderr
        doc = json.loads(proc.stdout)
        assert proc.returncode == (1 if doc["errors"] else 0)
        return doc


@pytest.fixture
def upstream(tmp_path):
    return Upstream(tmp_path)


def moves(items):
    return [(item["name"], item["from"], item["to"]) for item in items]


def in_line(doc):
    return {group["group"]: moves(group["updates"]) for group in doc["inLine"]}


def test_nothing_new_upstream(upstream):
    doc = upstream.bump()
    assert doc["inLine"] == doc["outOfLine"] == doc["waiting"] == doc["errors"] == []
    assert {"name": "argocd", "version": "10.19.1"} in doc["checked"]


def test_a_patch_eight_days_old_is_in_line(upstream):
    upstream.cilium("1.20.7", OLD)
    [group] = upstream.bump()["inLine"]
    assert group["group"] == "cilium" and group["lab"] is True
    [update] = group["updates"]
    assert (update["name"], update["from"], update["to"]) == ("cilium", "1.20.5", "1.20.7")
    assert update["released"] == "2026-12-14T12:00:00Z"
    assert update["notes"] == "https://github.com/cilium/cilium/releases/tag/v1.20.7"
    assert update["pins"] == [{"pin": "cilium.version", "from": "1.20.5", "to": "1.20.7"}]


def test_a_version_three_days_old_is_ignored(upstream):
    upstream.cilium("1.20.7", YOUNG)
    doc = upstream.bump()
    assert doc["inLine"] == doc["outOfLine"] == []
    [waiting] = doc["waiting"]
    assert (waiting["name"], waiting["to"]) == ("cilium", "1.20.7")


def test_the_newest_version_old_enough_wins_in_version_order(upstream):
    upstream.cilium("1.20.9", OLD)
    upstream.cilium("1.20.10", OLD)
    upstream.cilium("1.20.8", OLD)
    upstream.cilium("1.20.11", YOUNG)
    assert in_line(upstream.bump()) == {"cilium": [("cilium", "1.20.5", "1.20.10")]}


@pytest.mark.parametrize("published, usable", [
    ("2026-12-15T00:00:00Z", True),
    ("2026-12-15T00:00:01Z", False),
])
def test_seven_days_are_full_days_at_the_start_of_today(upstream, published, usable):
    upstream.cilium("1.20.6", published)
    assert bool(upstream.bump()["inLine"]) is usable


def test_the_date_is_the_github_release_not_the_push(upstream):
    upstream.add("oci:quay.io/cilium/charts/cilium", "1.20.6", OLD)
    upstream.release("cilium/cilium", "v1.20.6", YOUNG)
    assert upstream.bump()["inLine"] == []


def test_prereleases_and_other_tags_are_no_updates(upstream):
    upstream.release("kalik1/hangar", "v0.3.2-rc.1", OLD)
    upstream.release("kalik1/hangar", "v0.3.3", OLD, prerelease=True)
    upstream.release("kalik1/hangar", "nightly", OLD)
    doc = upstream.bump()
    assert doc["inLine"] == doc["outOfLine"] == doc["errors"] == []


def test_an_own_project_moves_all_its_pins_in_their_own_style(upstream):
    upstream.release("kalik1/hangar", "v0.3.1", OLD)
    [group] = upstream.bump()["inLine"]
    assert group["updates"][0]["pins"] == [
        {"pin": "hangar.version", "from": "v0.3.0", "to": "v0.3.1"},
        {"pin": "hangar-node-agent.version", "from": "v0.3.0", "to": "v0.3.1"},
        {"pin": "ghcr.io/kalik1/hangar-headlamp-plugin", "from": "0.3.0", "to": "0.3.1"}]


# --- the line ------------------------------------------------------------------

def test_a_component_minor_is_out_of_line_and_needs_an_upgrade_path_step(upstream):
    upstream.cilium("1.21.0", "2026-12-01")
    upstream.cilium("1.21.1", OLD)
    doc = upstream.bump()
    assert doc["inLine"] == []
    [update] = doc["outOfLine"]
    assert (update["name"], update["from"], update["to"]) == ("cilium", "1.20.5", "1.21.1")
    assert update["why"] == ["component minor", "new component upgrade path step"]
    # a new patch of the line does not restart the clock of a decision
    assert update["line"] == "1.21" and update["since"] == "2026-12-01T12:00:00Z"
    assert update["notes"].endswith("/v1.21.1")


def test_a_component_without_an_upgrade_path_needs_no_step(upstream):
    upstream.release("kalik1/hangar", "v0.4.0", OLD)
    upstream.release("kalik1/hangar", "v1.0.0", OLD)
    assert [(u["to"], u["why"]) for u in upstream.bump()["outOfLine"]] == [
        ("v0.4.0", ["component minor"]), ("v1.0.0", ["component major"])]


def test_an_out_of_line_version_does_not_hide_an_in_line_one(upstream):
    upstream.cilium("1.21.0", OLD)
    upstream.cilium("1.20.6", OLD)
    doc = upstream.bump()
    assert in_line(doc) == {"cilium": [("cilium", "1.20.5", "1.20.6")]}
    assert moves(doc["outOfLine"]) == [("cilium", "1.20.5", "1.21.0")]


def test_a_chart_minor_with_an_application_patch_is_in_line(upstream):
    upstream.argocd("10.20.12", "v3.6.6", OLD)
    [group] = upstream.bump()["inLine"]
    [update] = group["updates"]
    assert (update["from"], update["to"]) == ("10.19.1", "10.20.12")
    assert update["app"] == {"from": "v3.6.3", "to": "v3.6.6"}
    assert update["notes"].endswith("/argo-cd-10.20.12")


@pytest.mark.parametrize("chart, app, why", [
    ("11.0.0", "v3.6.6", ["chart major"]),
    ("10.21.0", "v3.7.0", ["component minor"]),
    ("11.0.0", "v4.0.0", ["chart major", "component major"]),
])
def test_a_chart_major_or_a_new_application_line_is_out_of_line(upstream, chart, app, why):
    upstream.argocd(chart, app, OLD)
    doc = upstream.bump()
    assert doc["inLine"] == []
    assert [u["why"] for u in doc["outOfLine"]] == [why]


def test_kube_vip_is_always_out_of_line(upstream):
    upstream.release("kube-vip/kube-vip", "v1.3.2", OLD)
    doc = upstream.bump()
    assert doc["inLine"] == []
    [update] = doc["outOfLine"]
    assert update["to"] == "v1.3.2" and update["nodeImage"] is True
    assert update["why"] == ["the policy leaves every update to a human"]


def test_a_patch_of_an_upgrade_path_step_moves_the_step_alone(upstream):
    upstream.cilium("1.19.12", OLD)
    [group] = upstream.bump()["inLine"]
    assert group["group"] == "cilium step 1.19"
    assert group["updates"][0]["pins"] == [
        {"pin": "cilium.upgradePath[0].version", "from": "1.19.10", "to": "1.19.12"}]


# --- groups ----------------------------------------------------------------------

def test_a_group_moves_as_one(upstream):
    upstream.cilium("1.20.6", OLD)
    upstream.release("cilium/cilium-cli", "v0.20.4", OLD)
    assert in_line(upstream.bump()) == {"cilium": [
        ("cilium", "1.20.5", "1.20.6"), ("cilium-cli", "v0.20.3", "v0.20.4")]}


def test_a_group_waits_for_the_part_that_is_too_young(upstream):
    upstream.cilium("1.20.6", OLD)
    upstream.release("cilium/cilium-cli", "v0.20.4", YOUNG)
    doc = upstream.bump()
    assert doc["inLine"] == []
    assert {w["name"]: w["why"] for w in doc["waiting"]} == {
        "cilium": "moves with cilium-cli",
        "cilium-cli": "younger than 7 days"}


@pytest.mark.parametrize("day", [OLD, YOUNG])
def test_a_group_does_not_move_without_a_part_that_is_out_of_line(upstream, day):
    # cilium-cli alone would be half a group: Cilium's newer version is not
    # one that may ship by itself
    upstream.cilium("1.21.0", day)
    upstream.release("cilium/cilium-cli", "v0.20.4", OLD)
    doc = upstream.bump()
    assert doc["inLine"] == []
    assert [w["why"] for w in doc["waiting"] if w["name"] == "cilium-cli"] == ["moves with cilium"]
    assert len(doc["outOfLine"]) == (1 if day == OLD else 0)


def test_a_group_moves_when_each_part_has_an_in_line_update(upstream):
    # the out-of-line 1.21.0 leaves no part behind in the line
    upstream.cilium("1.21.0", OLD)
    upstream.cilium("1.20.6", OLD)
    upstream.release("cilium/cilium-cli", "v0.20.4", OLD)
    assert in_line(upstream.bump()) == {"cilium": [
        ("cilium", "1.20.5", "1.20.6"), ("cilium-cli", "v0.20.3", "v0.20.4")]}


def test_a_part_with_nothing_newer_does_not_stop_its_group(upstream):
    upstream.release("cilium/cilium-cli", "v0.20.4", OLD)
    assert in_line(upstream.bump()) == {"cilium": [("cilium-cli", "v0.20.3", "v0.20.4")]}


def test_an_upgrade_path_step_is_no_part_of_the_group(upstream):
    upstream.cilium("1.21.0", OLD)
    upstream.cilium("1.19.12", OLD)
    assert in_line(upstream.bump()) == {"cilium step 1.19": [("cilium", "1.19.10", "1.19.12")]}


def test_a_group_with_a_part_that_could_not_be_checked_does_not_move(upstream):
    upstream.cilium("1.20.6", OLD)
    upstream.sources["github:cilium/cilium-cli"] = {"error": "HTTP 403"}
    upstream.release("kalik1/hangar", "v0.3.1", OLD)
    doc = upstream.bump()
    assert list(in_line(doc)) == ["hangar"]
    assert doc["errors"] == [{"name": "cilium-cli",
                              "error": "github:cilium/cilium-cli: HTTP 403"}]
    assert [w["why"] for w in doc["waiting"]] == ["moves with cilium-cli"]


# --- could not check, never "no update" --------------------------------------------

def test_a_source_that_was_not_fetched_is_an_error(upstream):
    del upstream.sources["github:kalik1/hangar"]
    [error] = upstream.bump()["errors"]
    assert error["name"] == "hangar" and "not fetched" in error["error"]


def test_a_source_that_does_not_list_the_pinned_version_is_an_error(upstream):
    upstream.sources["github:kalik1/hangar"] = {"versions": []}
    [error] = upstream.bump()["errors"]
    assert error["name"] == "hangar" and "0.3.0" in error["error"]


def test_a_new_version_without_a_date_is_an_error(upstream):
    upstream.release("kalik1/hangar", "v0.3.1", None)
    doc = upstream.bump()
    assert doc["inLine"] == [] and "0.3.1" in doc["errors"][0]["error"]


def test_a_chart_pushed_before_its_github_release_waits_then_is_an_error(upstream):
    upstream.add("oci:quay.io/cilium/charts/cilium", "1.20.6", YOUNG)
    doc = upstream.bump()
    assert doc["errors"] == [] and doc["inLine"] == []
    [error] = upstream.bump("2026-12-28")["errors"]
    assert error["name"] == "cilium" and "no GitHub release" in error["error"]


def test_a_chart_without_its_application_version_is_an_error(upstream):
    upstream.argocd("10.20.0", None, OLD)
    [error] = upstream.bump()["errors"]
    assert error["name"] == "argocd" and "10.20.0" in error["error"]


def test_pins_of_one_entry_that_disagree_are_an_error(upstream):
    upstream.edit(MANIFEST, 'hangar-headlamp-plugin:0.3.0', 'hangar-headlamp-plugin:0.2.9')
    [error] = upstream.bump()["errors"]
    assert error["name"] == "hangar" and "0.2.9" in error["error"]


def test_a_pin_that_is_not_in_the_manifest_is_an_error(upstream):
    upstream.edit(POLICY, "pins: [cilium-cli.version]", "pins: [cilium-tool.version]")
    [error] = upstream.bump()["errors"]
    assert error["name"] == "cilium-cli" and "cilium-tool.version" in error["error"]


# --- the policy --------------------------------------------------------------------

@pytest.mark.parametrize("old, new, message", [
    ("lab: true\n    pins: [cilium.version]", "labs: true\n    pins: [cilium.version]", "labs"),
    ("line: none", "line: patch", "line"),
    ("source: github:kalik1/hangar", "source: kalik1/hangar", "source"),
    ("    releases: github:cilium/cilium\n", "", "notes"),
    ("pins: [argocd.version]", "pins: []", "pins"),
])
def test_a_policy_that_cannot_be_read_fails_and_says_where(upstream, old, new, message):
    upstream.edit(POLICY, old, new)
    facts = upstream.path / "upstream.json"
    facts.write_text(json.dumps({"sources": upstream.sources}))
    proc = run("bump", "--today", TODAY, "--upstream", facts, "--repo", upstream.repo)
    assert proc.returncode == 1 and proc.stdout == ""
    assert "bump-policy.yaml" in proc.stderr and message in proc.stderr


def test_the_sources_to_fetch_and_the_versions_they_must_list(upstream):
    proc = run("bump-sources", "--repo", upstream.repo)
    assert proc.returncode == 0, proc.stderr
    sources = json.loads(proc.stdout)["sources"]
    assert sources["oci:quay.io/cilium/charts/cilium"] == ["1.20.5", "1.19.10"]
    assert sources["github:cilium/cilium"] == ["1.20.5", "1.19.10"]
    assert sources["github:argoproj/argo-helm"] == ["argo-cd-10.19.1"]
    assert sources["helm:https://argoproj.github.io/argo-helm#argo-cd"] == ["10.19.1"]
    assert len(sources) == 7


def real(path):
    import yaml
    with open(os.path.join(REPO, path), encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def test_the_policy_of_the_repository_fits_its_release_manifest():
    proc = run("bump-sources")
    assert proc.returncode == 0, proc.stderr
    components = real(MANIFEST)["spec"]["components"]
    kinds = set()
    for name, entry in real(POLICY)["components"].items():
        kind, _, ref = entry["source"].partition(":")
        kinds.add(kind)
        component = components.get(entry["pins"][0].removesuffix(".version"))
        if component is None:       # an image, or a pin of the node image
            continue
        # the source is where the cluster installs the chart from
        if component["type"] == "helm":
            assert ref == "%s#%s" % (component["repo"].rstrip("/"), component["chart"]), name
        elif component["type"] == "helm-oci":
            assert ref == component["repo"], name
    assert kinds == {"helm", "oci", "github"}


# --- the weekly watch ----------------------------------------------------------------

def watch(upstream, sources=True):
    """The exit code, the summary's section on updates, its red reasons."""
    facts = upstream.path / "facts"
    facts.mkdir()
    if sources:
        (facts / "upstream.json").write_text(json.dumps({"sources": upstream.sources}))
    verdict = upstream.path / "verdict.json"
    run("watch", "--today", TODAY, "--facts", facts, "--repo", upstream.repo,
        "--verdict", verdict)
    [section] = [s for s in json.loads(verdict.read_text())["sections"]
                 if s["title"] == "Component updates"]
    return section["red"], section["lines"]


def test_the_watch_lists_each_update_and_is_not_red(upstream):
    upstream.cilium("1.20.6", OLD)
    upstream.argocd("11.0.0", "v3.6.6", OLD)
    red, lines = watch(upstream)
    assert red == []
    [cilium] = [line for line in lines if line.startswith("In line")]
    assert "cilium 1.20.5 → 1.20.6" in cilium and "needs the lab" in cilium
    assert "https://github.com/cilium/cilium/releases/tag/v1.20.6" in cilium
    [argocd] = [line for line in lines if line.startswith("Out of line")]
    assert "argocd 10.19.1 → 11.0.0" in argocd and "chart major" in argocd
    assert "/argo-cd-11.0.0" in argocd
    assert any("hangar v0.3.0" in line for line in lines if line.startswith("No update"))


def test_the_watch_shows_no_link_before_the_github_release_is_out(upstream):
    upstream.add("oci:quay.io/cilium/charts/cilium", "1.20.6", YOUNG)
    red, lines = watch(upstream)
    [line] = [line for line in lines if line.startswith("Not yet")]
    assert red == [] and "cilium 1.20.5 → 1.20.6" in line
    assert "None" not in line and "[notes]" not in line


def test_the_watch_is_red_when_a_source_could_not_be_checked(upstream):
    upstream.sources["github:kalik1/hangar"] = {"error": "HTTP 403"}
    red, lines = watch(upstream)
    assert red == ["could not check the updates of hangar: github:kalik1/hangar: HTTP 403"]
    assert any("argocd 10.19.1" in line for line in lines)


def test_the_watch_is_red_without_the_upstream_versions(upstream):
    red, _ = watch(upstream, sources=False)
    assert len(red) == 1 and "upstream.json" in red[0]
