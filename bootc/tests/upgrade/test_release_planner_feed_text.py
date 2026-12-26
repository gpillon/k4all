"""release-planner.py watch: an entry of the Kubernetes CVE feed that has no CVE
record that names versions, compared with the release manifest by its own text.

data/release-planner/feed-text/entries.json has real entries of the feed of
2026-12-26, whole. The manifest is a part of the one of v2.7.6: Headlamp 0.46.0.
"""

import json
import os
import re
import shutil
import sys

import pytest

from planner import DATA, UPGRADE
from test_release_planner_advisories import FIXTURES, ISSUE, World, about, as_yaml

if UPGRADE not in sys.path:
    sys.path.insert(0, UPGRADE)

HEADLAMP = "CVE-2025-14269"
SMB = "CVE-2026-3865"
UPSTREAM_HEADLAMP = "helm:https://kubernetes-sigs.github.io/headlamp#headlamp"
UPSTREAM_ARGOCD = "helm:https://argoproj.github.io/argo-helm#argo-cd"
AFFECTED = "- Headlamp <= v0.38.0"
FIXED = "- Headlamp v0.39.0 https://github.com/kubernetes-sigs/headlamp/releases/tag/v0.39.0"

with open(os.path.join(DATA, "feed-text", "entries.json"), encoding="utf-8") as fh:
    REAL = {item["id"]: item for item in json.load(fh)["items"]}


class Feed(World):
    """A world whose feed has the entries that a test puts there, without a CVE
    record."""

    def feed(self, *items, record=None):
        records = json.loads((self.path / "advisories-records.json").read_text())
        for item in items:
            records[item["id"]] = record or {
                "cveMetadata": {"cveId": item["id"], "state": "NO RECORD"}}
        (self.path / "advisories-records.json").write_text(json.dumps(records))
        (self.path / "advisories-kubernetes.json").write_text(json.dumps({"items": items}))

    def pin(self, component, version):
        self.edit("manifest", lambda doc: doc["components"][component].update(version=version))

    def app(self, source, version, app):
        path = self.path / "upstream.json"
        doc = json.loads(path.read_text())
        doc["sources"].setdefault(source, {"versions": []})["versions"].insert(
            0, {"version": version, "date": None, "appVersion": app})
        path.write_text(json.dumps(doc))

    def headlamp(self, version):
        self.pin("headlamp", version)
        self.app(UPSTREAM_HEADLAMP, version, version)

    def says(self, cve=HEADLAMP):
        """All that the check says of an entry, red or not."""
        red, lines = self.check()
        return about(red + lines, cve)


@pytest.fixture
def world(tmp_path):
    shutil.copytree(FIXTURES, tmp_path / "facts")
    return Feed(tmp_path / "facts", tmp_path / "repo")


def entry(cve=HEADLAMP, title=None, **changes):
    """A real entry, with texts of it replaced: {old: new}."""
    item = dict(REAL[cve])
    if title is not None:
        item["summary"] = title
    for old, new in changes.pop("replace", {}).items():
        assert old in item["content_text"], old
        item["content_text"] = item["content_text"].replace(old, new)
    return item


def about_another(name, cve=HEADLAMP, affected=None, fixed=None):
    """The real entry of a project, about the project ``name``, which is the only
    one that it names."""
    old = {HEADLAMP: "headlamp", SMB: "CSI Driver for SMB"}[cve]
    item = entry(cve, replace={line: new for line, new in ((AFFECTED, affected), (FIXED, fixed))
                               if new})
    for key in ("summary", "content_text"):
        item[key] = re.sub(re.escape(old), name, item[key], flags=re.I)
        assert old.lower() not in item[key].lower() or old.lower() in name.lower()
    return item


def a_person_has_to_look(world, cve=HEADLAMP):
    [line] = world.says(cve)
    return "Kubernetes 1.36.7 (v2.7.6) may be affected by " + cve in line \
        and "no CVE record says which versions" in line


# --- the real entry -------------------------------------------------------------
def test_a_component_that_has_the_fix_is_no_advisory_and_only_a_line(world):
    world.feed(entry())
    red, lines = world.check()
    assert about(red, HEADLAMP) == []
    [line] = about(lines, HEADLAMP)
    for word in ("headlamp 0.46.0 (v2.7.6) is not affected by", "(high)", "0.39.0", ISSUE):
        assert word in line
    # and Kubernetes is not what it is about
    assert about(lines, "Kubernetes 1.36.7 (v2.7.6): nothing in the Kubernetes CVE feed")


def test_a_component_that_is_affected_is_an_advisory_with_its_own_name(world):
    world.headlamp("0.38.0")
    world.feed(entry())
    red, lines = world.check()
    assert about(red, HEADLAMP) == []       # high is not red for Kubernetes' feed either
    [line] = about(lines, HEADLAMP)
    assert line == ("headlamp 0.38.0 (v2.7.6) is affected by CVE-2025-14269 (high), "
                    "fixed in 0.39.0: " + ISSUE)
    assert about(lines, "Kubernetes 1.36.7 (v2.7.6): nothing in the Kubernetes CVE feed")


@pytest.mark.parametrize("rating, kev, red", [
    ("High (8.8)", False, False), ("Critical (9.8)", False, True), ("(none)", False, True),
    ("High (8.8)", True, True)])
def test_what_is_red_is_as_for_kubernetes_itself(world, rating, kev, red):
    world.headlamp("0.38.0")
    world.feed(entry(replace={"High (8.8)": rating}))
    if kev:
        world.edit("kev", lambda doc: doc["vulnerabilities"].append(
            {"cveID": HEADLAMP, "vendorProject": "Kubernetes", "product": "Headlamp"}))
    reasons, lines = world.check()
    assert len(about(reasons, HEADLAMP)) == red and len(about(lines, HEADLAMP)) == (not red)
    if red:
        [reason] = about(reasons, HEADLAMP)
        assert reason.startswith("headlamp 0.38.0 (v2.7.6) is affected by")
        assert "Ship the fix, or, if it does not matter" in reason
        # with the fix, nothing of it is red
        world.headlamp("0.39.0")
        assert about(world.check()[0], HEADLAMP) == []


def test_an_affected_component_can_be_acknowledged(world):
    world.headlamp("0.38.0")
    world.feed(entry(replace={"High (8.8)": "Critical (9.8)"}))
    world.acknowledge(as_yaml(advisory=HEADLAMP, reason="enableHelm is off"))
    red, lines = world.check()
    assert about(red, HEADLAMP) == []
    assert about(lines, "headlamp 0.38.0", "Acknowledged by gpillon: enableHelm is off")
    # one that does not affect it needs none
    world.headlamp("0.39.0")
    assert about(world.check()[1], "stale", HEADLAMP)


def test_the_manifest_is_the_one_of_latest_itself(world):
    # Latest is a cluster patch: its nodes run the image of the release before it
    world.edit("manifest", lambda doc: doc.update(release="v2.7.9"))
    world.feed(entry())
    [line] = world.says()
    assert line.startswith("headlamp 0.46.0 (v2.7.9) is not affected by")
    assert about(world.check()[1], "Kubernetes 1.36.7 (v2.7.6): nothing")


# --- the versions ---------------------------------------------------------------
@pytest.mark.parametrize("shipped, says", [
    ("0.37.9", "is affected"), ("0.38.0", "is affected"),
    ("0.38.1", "may be"),       # after the last affected one, and before the fix
    ("0.39.0", "is not affected"), ("0.39.1", "is not affected"), ("1.0.0", "is not affected")])
def test_the_edges_of_a_range(world, shipped, says):
    world.headlamp(shipped)
    world.feed(entry())
    [line] = world.says()
    assert says in line


@pytest.mark.parametrize("affected, affects, fixed", [
    ("- Headlamp < v0.39.0", "0.38.0", "0.39.0"),
    ("* Headlamp <= 0.38.0", "0.38.0", "0.39.0"),
    ("Headlamp: <= v0.38.0", "0.38.0", "0.39.0"),
    ("- `Headlamp` **<= v0.38.0**", "0.38.0", "0.39.0"),
    ("- Headlamp versions <= v0.38.0", "0.38.0", "0.39.0"),
    ("- Headlamp v0.38.0", "0.38.0", "0.39.0"),
    ("- Headlamp = v0.38.0", "0.38.0", "0.39.0"),
    ("- Headlamp v0.30.0 - v0.38.0", "0.38.0", "0.39.0"),
    ("- `headlamp` **0.30.0** - **0.38.0**", "0.30.0", "0.39.0"),
    ("- Headlamp v0.30.0 to v0.38.0", "0.38.0", "0.39.0"),
    ("- Headlamp v0.30.0 \\- 0.38.0  ", "0.38.0", "0.39.0"),
    ("- Headlamp <= v0.30.0\n\n- Headlamp v0.37.0 - v0.38.0\r", "0.38.0", "0.39.0"),
    ("All versions of the Headlamp prior to the v0.39.0 release containing the fix for "
     "traversal validation are affected.", "0.38.0", "0.39.0"),
    ("All versions of Headlamp prior to v0.39.0 are affected.", "0.38.0", "0.39.0")])
def test_the_forms_that_the_feed_has(world, affected, affects, fixed):
    world.feed(entry(replace={AFFECTED: affected}))
    [line] = world.says()
    assert "headlamp 0.46.0 (v2.7.6) is not affected" in line
    world.headlamp(affects)
    [line] = world.says()
    assert "headlamp %s (v2.7.6) is affected by" % affects in line and "fixed in " + fixed in line
    world.headlamp(fixed)
    [line] = world.says()
    assert "headlamp %s (v2.7.6) is not affected by" % fixed in line


@pytest.mark.parametrize("fixed", [
    "- Headlamp v0.39.0", "- Headlamp >= v0.39.0", "Headlamp versions >= v0.39.0",
    "- Headlamp main - fixed by #4300\n- Headlamp v0.39.0 - fixed by #4301",
    "- Headlamp: 0.39.0\n\nTo upgrade, refer to the documentation: https://headlamp.dev/",
    "- Headlamp v0.39.0\n\n/area security\n/kind bug\n/label official-cve-feed"])
def test_the_forms_of_a_fix(world, fixed):
    world.feed(entry(replace={FIXED: fixed}))
    assert "is not affected" in world.says()[0]


LINES = {AFFECTED: "- Headlamp <= v0.38.2\n- Headlamp <= v0.40.1",
         FIXED: "- Headlamp v0.38.3\n- Headlamp v0.40.2"}


@pytest.mark.parametrize("shipped, says", [
    ("0.38.2", "fixed in 0.38.3"), ("0.40.1", "fixed in 0.40.2"), ("0.37.0", "fixed in 0.38.3"),
    ("0.40.2", "is not affected"), ("0.41.0", "is not affected"),
    # <= v0.40.1 as it is written, but the fix of its own line says no
    ("0.38.3", "may be"), ("0.39.0", "fixed in 0.40.2")])
def test_a_fix_for_each_minor_line(world, shipped, says):
    world.headlamp(shipped)
    world.feed(entry(replace=LINES))
    assert says in world.says()[0]


# --- what is not certain stays for a person ------------------------------------------
@pytest.mark.parametrize("affected", [
    "", "- Headlamp", "- all versions", "- Headlamp: all versions", "- Headlamp <= v0.38",
    "- <= v0.38.0", "- Headlamp >= v0.38.0", "- Headlamp > v0.38.0", "- Headlamp ≤ v0.38.0",
    "- Headlamp up to v0.38.0", "- Headlamp before v0.39.0", "- Headlamp since v0.38.0",
    "- Headlamp <= v0.38.0-rc.1", "- Headlamp <= v0.38.0+k8s", "- Headlamp <= v0.38.0.1",
    "- Headlamp <= v0.38.0 (in-cluster)", "- Headlamp <= v0.38.0, metrics-server",
    "- Headlamp <= v0.38.0, <= v0.60.0", "- Headlamp <= v0.38.0 and later nightly builds",
    "- Headlamp <= v0.38.0\n- and forks of it", "- Headlamp <= v0.38.0\n- kubelet <= v1.36.9",
    "- Headlamp <= v0.38.0\n- metrics-server <= v0.8.0",
    "- Headlamp <= v0.38.0\n- Headlamp v0.40.0, and more to come",
    "- Headlamp v0.38.0 - v0.30.0", "- Headlamp v0.30.0 v0.38.0", "- not Headlamp <= v0.38.0",
    "- Headlamp desktop <= v0.38.0", "- Headlamp Helm chart <= v0.38.0", "- The Headlamp chart v0.38.0",
    "- Не" "adlamp <= v0.38.0", "- Headlamp <= v٠.٣٨.٠", "- Headlamp &lt;= v0.38.0",
    "- @headlamp <= v0.38.0", "- [Headlamp](https://headlamp.dev) <= v0.38.0",
    "| Headlamp | <= v0.38.0 |", "```\n- Headlamp <= v0.38.0\n```", "<!-- - Headlamp <= v0.38.0 -->",
    "- Headlamp <= v0.%s.0" % ("9" * 5000), "- Headlamp " + "a " * 5000 + "<= v0.38.0",
    "- Headlamp <= v0.60.0",            # its fix, 0.39.0, would be affected
    "- Headlamp <= v0.38.0\n\n#### Affected Versions\n\n- Headlamp <= v0.30.0",
    "- Headlamp <= v0.38.0\n\n**Affected Components**\n\nIts backend",
    "- Headlamp <= v0.38.0\n- Headscale <= v0.20.0",
    # these are no headings, and end no section
    "- Headlamp <= v0.38.0\n**and v0.39.0**", "- Headlamp <= v0.38.0\n## v0.39.0",
    "- Headlamp <= v0.38.0\n/ v0.39.0", "- Headlamp <= v0.38.0\n##### " + " #" * 50000 + "x",
    "- Headlamp <= v0.38.0\n#4300 has more", "- Headlamp <= v0.38.0\n/ and what comes after it",
    "- Headlamp <= v0.38.0\n/and v0.39.0 too",
    "- Headlamp <= v0.38.0\n\n/area security\n- its plugins",
    "- Headlamp <= v0.38.0\n\n#### Fixed Versions\n\n- Headlamp v0.39.0"])
def test_another_form_of_the_affected_versions(world, affected):
    world.feed(entry(replace={AFFECTED: affected}))
    assert a_person_has_to_look(world)


@pytest.mark.parametrize("fixed", [
    "", "- None", "- Headlamp main - fixed by #4300", "- Headlamp v0.39", "- v0.39.0",
    "- Headlamp: the next release", "- Headlamp <= v0.39.0", "- Headlamp > v0.39.0",
    "- metrics-server v0.39.0", "- Headlamp v0.39.0, only in part", "- Headlamp v0.39.0-rc.1",
    "- Headlamp v0.39.0\n- Headlamp v0.50.0 for the desktop",
    "- Headlamp v0.39.0\n- the desktop: not yet", "- Headlamp v0.39.0\n- Headscale v0.20.0",
    "- Headlamp v0.39.0\n\nTo upgrade, refer to the documentation: the desktop has no release",
    "- Headlamp v0.50.0"])              # users have not got it
def test_another_form_of_the_fixed_versions(world, fixed):
    world.feed(entry(replace={FIXED: fixed}))
    assert a_person_has_to_look(world)


# A small heading in a section is a line of it, and says something that nobody reads
SMALL = ["**This fix is not complete, a new release will follow**",
         "**All later versions are affected too**", "##### Helm chart\n\n- all versions, no fix yet",
         "**Its plugins too**", "**Its plugins too:**", "_Its plugins too_", "__Its plugins too__",
         "*Its plugins too*", "##### Its plugins", "###### Its plugins", "- all versions of the Helm chart"]


@pytest.mark.parametrize("line", [AFFECTED, FIXED])
@pytest.mark.parametrize("small", SMALL)
def test_a_small_heading_does_not_end_a_section(world, line, small):
    world.feed(entry(replace={"High (8.8)": "Critical (9.8)"}))
    red, lines = world.check()
    assert not about(red, HEADLAMP) and about(lines, "headlamp 0.46.0 (v2.7.6) is not affected")
    world.feed(entry(replace={"High (8.8)": "Critical (9.8)", line: line + "\n\n" + small}))
    red, lines = world.check()
    [reason] = about(red, HEADLAMP)
    assert "Kubernetes 1.36.7 (v2.7.6) may be affected by" in reason and not about(lines, HEADLAMP)


@pytest.mark.parametrize("marks", ["##", "###", "####"])
def test_a_heading_of_the_same_level_or_a_higher_one_ends_a_section(world, marks):
    world.feed(entry(replace={"#### Affected Versions": "#### Affected versions: ####", AFFECTED: AFFECTED + "\n\n%s Who found it ##\n\nA person." % marks,
                              FIXED: FIXED + "\n\n%s Who found it\n\nA person." % marks}))
    assert "is not affected" in world.says()[0]


@pytest.mark.parametrize("says", [
    "The fix is incomplete and a new one is on its way.", "The fix is not complete.",
    "It is **not** yet fixed for all users.", "There is no fix for the plugins.",
    "There is no known fix.", "Versions 0.45 and 0.46 are open.", "It is back in version v0.46.",
    "It is back in 0.46.x.", "It is affected again.", "Reintroduced by a change of its cache.",
    "A regression of its cache.", "The fix was reverted.", "All versions of Headlamp are affected.",
    "All\nversions are affected.", "All Headlamp versions are affected.", "So are later releases.",
    "Newer versions too.", "And all unsupported versions.", "It is still vulnerable with a proxy.",
    "_2026/12/10 update: the first text was wrong_", "This is a partial fix.",
    "#### Affected Versions (Helm chart)\n\n- all", "#### Unfixed Versions\n\n- the desktop",
    "##### Affected Versions\n\n- the desktop", "**Affected Versions**\n\n- the desktop",
    "**Unfixed versions:**\n\n- the desktop", "_Versions of the chart_\n\n- the desktop",
    "#### What is not fixed by it\n\n- the desktop", "## Also affected\n\n- the desktop",
    "#### Affected Versions before v0.39.0\n\n- the desktop",
    "**Versions of the desktop**:\n\n- each", "#### Fix for the desktop\n\nA new release.",
    "Unsupported versions have it too.", "It stays unfixed there.", "The desktop is unpatched.",
    "#### This is incomplete\n\nA person.", "/triage all later versions"])
@pytest.mark.parametrize("place", ["### Am I", "### Detection", "/area security"])
def test_words_that_are_a_doubt(world, says, place):
    world.feed(entry(replace={place: says + "\n\n" + place}))
    assert a_person_has_to_look(world)


@pytest.mark.parametrize("change", [
    {"#### Affected Versions": "#### Versions"}, {"#### Fixed Versions": "#### Fix"},
    {"#### Affected Versions": "Affected Versions"},
    {"#### Affected Versions": "**Affected Versions**"},
    {"#### Affected Versions": "#### Affected Versions of the desktop"},
    # somebody added a word later
    {"### Am I": "The fix in v0.39.0 is not complete, v0.50.0 has it.\n\n### Am I"},
    {"### Am I": "Since v0.50 it is back.\n\n### Am I"},
    # it is about more than this project
    {"### Am I": "The kube-apiserver has the same problem.\n\n### Am I"},
    {"### Am I": "metrics-server has the same problem.\n\n### Am I"}])
def test_a_text_that_says_more(world, change):
    world.feed(entry(replace={"### Am I": "Run kubectl to see it. v0.39.0 has the fix.\n\n### Am I"}))
    assert "is not affected" in world.says()[0]
    world.feed(entry(replace=change))
    assert a_person_has_to_look(world)


@pytest.mark.parametrize("title", [
    "", "Credential caching with Helm enabled", "Credential caching in metrics-server",
    "Credential caching in the kubelet and in Headlamp", "Credential caching in Headlamps",
    "Credential caching in Headlamp and metrics-server"])
def test_a_title_that_names_another_project_or_none(world, title):
    world.feed(entry(title=title))
    assert a_person_has_to_look(world)


@pytest.mark.parametrize("item", [{"summary": None}, {"summary": ["Headlamp"]}])
def test_a_title_that_is_no_text(world, item):
    world.feed(dict(entry(), **item))
    assert a_person_has_to_look(world)


# --- the manifest -----------------------------------------------------------------------
def test_a_chart_with_other_numbers_than_its_application(world):
    # Headlamp's chart 0.24.0 had Headlamp 0.25.0. Which one a text means, nobody says
    world.pin("headlamp", "0.24.0")
    for last, fix in (("0.24.0", "0.24.1"), ("0.23.0", "0.25.0")):
        world.feed(entry(replace={"Headlamp <= v0.38.0": "Headlamp <= v" + last,
                                  FIXED: "- Headlamp v" + fix}))
        assert a_person_has_to_look(world)
    # the same answer for both is certain, and it names the version of Headlamp
    world.feed(entry())
    assert "headlamp 0.25.0 (v2.7.6) is affected by" in world.says()[0]
    world.feed(entry(replace={"Headlamp <= v0.38.0": "Headlamp <= v0.22.0", FIXED: "- Headlamp v0.22.1"}))
    assert "headlamp 0.25.0 (v2.7.6) is not affected by" in world.says()[0]


def test_an_affected_application_in_a_chart_with_higher_numbers(world):
    world.app(UPSTREAM_ARGOCD, "10.19.1", "v3.4.1")
    text = {"affected": "- argocd <= v3.4.0", "fixed": "- argocd v3.4.1"}
    world.feed(about_another("argocd", **text))
    assert "argocd 3.4.1 (v2.7.6) is not affected by" in world.says()[0]
    text = {"affected": "- argocd <= v3.4.1", "fixed": "- argocd v3.4.2"}
    world.feed(about_another("argocd", **text))
    assert a_person_has_to_look(world)      # 10.19.1 is above it, and 3.4.1 is not


@pytest.mark.parametrize("rows", [None, [], [{"version": "0.46.0", "appVersion": None}],
                                  [{"version": "0.46.0"}], [{"version": "0.45.0", "appVersion": "0.45.0"}],
                                  [{"version": "0.46.0", "appVersion": "0.46"}], "x"])
def test_nobody_knows_which_application_a_chart_has(world, rows):
    path = world.path / "upstream.json"
    if rows is None:
        path.unlink()
    else:
        path.write_text(json.dumps({"sources": {UPSTREAM_HEADLAMP: {"versions": rows}}}))
    world.feed(entry())
    assert a_person_has_to_look(world)


def test_a_source_that_did_not_answer(world):
    (world.path / "upstream.json").write_text(json.dumps(
        {"sources": {UPSTREAM_HEADLAMP: {"error": "HTTP 502"}}}))
    world.feed(entry())
    assert a_person_has_to_look(world)


@pytest.mark.parametrize("version", ["0.46.0-beta.1", "0.46", "latest", None, 0.46])
def test_a_pin_that_is_no_final_version(world, version):
    world.pin("headlamp", version)
    world.feed(entry())
    assert a_person_has_to_look(world)


def test_a_component_with_more_than_one_pin(world):
    def pins(version, image):
        world.edit("manifest", lambda doc: doc["components"].update(cellar={
            "version": version, "image": "ghcr.io/kalik1/cellar-headlamp-plugin:" + image}))
    item = about_another("cellar")
    item["content_text"] = item["content_text"].replace("0.38.0", "0.3.0").replace("0.39.0", "0.3.1")
    world.feed(item)
    pins("v0.4.0", "0.4.0")
    assert "cellar 0.4.0 (v2.7.6) is not affected by" in world.says()[0]
    pins("v0.4.0", "0.3.0")
    assert a_person_has_to_look(world)


def test_a_name_that_two_entries_of_the_policy_have(world):
    path = world.repo / "bootc/upgrade/bump-policy.yaml"
    path.write_text(path.read_text().replace(
        "\nnotBumped:", "\n  another:\n    source: github:a/b\n    pins: [Headlamp.version]\n\nnotBumped:"))
    world.feed(entry())
    assert a_person_has_to_look(world)


def test_a_component_that_latest_does_not_have(world):
    world.edit("manifest", lambda doc: doc["components"].pop("headlamp"))
    world.feed(entry())
    # the policy still has it, so nobody can say that k4all does not know it
    assert a_person_has_to_look(world)


@pytest.mark.parametrize("content", [None, "", "null", "[]", "{}", '{"release": "v2.7.6"}',
                                     '{"release": "v2.7.6", "components": []}',
                                     '{"release": "v2.7.6", "components": {}}',
                                     '{"release": "@all", "components": {"headlamp": {"version": "1.0.0"}}}'])
def test_without_the_manifest_nothing_is_compared(world, content):
    path = world.path / "advisories-manifest.json"
    if content is None:
        path.unlink()
    else:
        path.write_text(content)
    world.feed(entry(), entry(SMB))
    red, lines = world.check()
    assert len(about(lines, "may be affected by " + HEADLAMP)) == 1
    assert len(about(lines, "may be affected by " + SMB)) == 1
    # and the report says why, once
    assert len(about(lines, "could not compare", "release manifest")) == 1
    assert not about(red + lines, "@")


def test_the_manifest_is_not_asked_for_when_nothing_needs_it(world):
    (world.path / "advisories-manifest.json").unlink()
    world.feed()
    world.edit("kubernetes", lambda doc: doc["items"].append(REAL["CVE-2025-5187"]))
    red, lines = world.check()
    assert not about(red + lines, "release manifest")


# --- a project that k4all does not ship ---------------------------------------------------
def test_a_project_that_k4all_does_not_ship(world):
    world.feed(entry(SMB))
    red, lines = world.check()
    assert about(red, SMB) == []
    [line] = about(lines, SMB)
    assert line == ("without versions in a CVE record in the Kubernetes CVE feed, but about projects "
                    "that are not in the image: CVE-2026-3865 (CSI Driver for SMB, medium)")
    assert about(lines, "Kubernetes 1.36.7 (v2.7.6): nothing in the Kubernetes CVE feed")


def test_a_critical_one_is_not_red_as_with_a_record(world):
    world.feed(entry(SMB, replace={"Medium (6.5)": "Critical (9.8)"}))
    red, lines = world.check()
    assert about(red, SMB) == [] and len(about(lines, SMB, "not in the image")) == 1


@pytest.mark.parametrize("name", [
    "kubelet", "Kubernetes API server", "kube-apiserver", "Kubernetes", "the CSI driver", "etcd",
    "CoreDNS", "pause", "livenessprobe", "external-provisioner", "csi-snapshotter",
    "external-snapshotter", "node-driver-registrar", "k8s.io/client-go", "client-go", "CRI-O",
    "cri-tools", "Headlamp Backend", "Gateway API CRDs", "CSI Driver for NFS sidecar",
    "Hubble Relay", "KubeVirt", "argo helm", "kustomize scheduler", "frobnicator", "Gadget"])
def test_a_name_that_is_near_to_something_of_ours_is_a_doubt(world, name):
    a_name_is_a_doubt(world, name)


@pytest.mark.parametrize("name", [
    # they are in k4all, or built into something of it, under another name
    "crictl", "kustomize", "Konnectivity", "apiserver-network-proxy", "mount-utils", "component-base",
    "endpointslice", "kms", "streaming", "csi-lib-utils", "cloud-provider", "cluster-api",
    "cluster-api-provider-frob", "Image Builder", "ingress-nginx", "frob", "Frob Driver"])
def test_only_a_csi_driver_is_certainly_not_in_a_cluster(world, name):
    a_name_is_a_doubt(world, name)


@pytest.mark.parametrize("name", [
    "CSI Driver", "Kubernetes CSI driver", "CSI Driver for Frobnicator", "Ceph CSI Driver",
    "KubeVirt CSI Driver", "gadget-csi-driver", "csi-driver-registrar", "csi-driver-nfs-sidecar",
    "CSI drivers for FTP", "driver for CSI FTP",
    # words that only one of the lists has: a package, a program of Kubernetes, the policy
    "CSI Driver for Quux", "CSI Driver for the Scheduler", "CSI Driver for Hubble"])
def test_a_csi_driver_with_a_name_of_ours_is_a_doubt(world, name):
    a_name_is_a_doubt(world, name)


@pytest.mark.parametrize("name", ["csi-driver-iscsi", "azuredisk-csi-driver", "vSphere CSI Driver"])
def test_a_csi_driver_that_k4all_does_not_ship(world, name):
    world.feed(about_another(name, SMB))
    assert "not in the image: CVE-2026-3865 (%s, medium)" % name in world.says(SMB)[0]


def a_name_is_a_doubt(world, name):
    world.edit("shipped", lambda doc: doc["packages"].update(
        {"cri-tools": "1.36.0-1", "quux-libs": "1.0.0-1"}))
    # an image in the manifest, and a component that the policy does not have
    world.edit("manifest", lambda doc: doc["components"].update(
        gadget={"values": {"image": "quay.io/k4all/frobnicator:v1"}}))
    world.feed(about_another("CSI Driver for FTP", SMB))
    assert "not in the image: CVE-2026-3865 (CSI Driver for FTP" in world.says(SMB)[0]
    world.feed(about_another(name, SMB))
    assert a_person_has_to_look(world, SMB)


def test_the_real_manifest_has_nothing_for_smb(world):
    import yaml
    from conftest import REPO
    from release_planner.policy import MANIFEST
    with open(os.path.join(REPO, MANIFEST), encoding="utf-8") as text:
        components = yaml.safe_load(text)["spec"]["components"]
    world.edit("manifest", lambda doc: doc.update(components=components))
    world.app(UPSTREAM_HEADLAMP, components["headlamp"]["version"], components["headlamp"]["version"])
    world.feed(entry(SMB), entry())
    assert "not in the image" in world.says(SMB)[0] and "is not affected" in world.says()[0]


def test_a_component_with_a_name_in_words(world):
    # its real entry has a record. Without one, its text is enough: k4all has 4.13.6
    world.feed(entry("CVE-2026-3864"))
    assert "csi-driver-nfs 4.13.6 (v2.7.6) is not affected by" in world.says("CVE-2026-3864")[0]
    world.pin("csi-driver-nfs", "4.13.0")
    [line] = world.says("CVE-2026-3864")
    assert "csi-driver-nfs 4.13.0 (v2.7.6) is affected by" in line and "fixed in 4.13.1" in line


# --- the other real entries, as if they had no record --------------------------------------
@pytest.mark.parametrize("cve", ["CVE-2025-5187", "CVE-2024-9042", "CVE-2026-126533",
                                 "CVE-2025-1974", "CVE-2025-9708"])
def test_the_parts_of_kubernetes_and_other_forms_come_out_as_before(world, cve):
    world.feed(REAL[cve])
    assert a_person_has_to_look(world, cve)


# --- a CVE record that names no version ------------------------------------------------------
def a_record(*affected, score=8.8):
    return {"cveMetadata": {"cveId": HEADLAMP, "state": "PUBLISHED"}, "containers": {"cna": {
        "affected": list(affected), "metrics": [{"cvssV3_1": {"baseScore": score}}]}}}


@pytest.mark.parametrize("affected", [
    [], [{"product": "n/a", "versions": [{"version": "n/a", "status": "affected"}]}],
    [{"product": "Headlamp"}], [{"product": "Headlamp", "versions": []}],
    [{"product": "headlamp", "versions": [
        {"version": "1a2b3c", "versionType": "git", "status": "affected"}]}]])
def test_a_record_that_names_no_version_leaves_it_to_the_text(world, affected):
    world.feed(entry(), record=a_record(*affected))
    assert "headlamp 0.46.0 (v2.7.6) is not affected" in world.says()[0]
    world.headlamp("0.38.0")
    assert "headlamp 0.38.0 (v2.7.6) is affected by CVE-2025-14269 (high)" in world.says()[0]


@pytest.mark.parametrize("affected, says", [
    # it names versions: nothing is read in the text
    ([{"product": "kubelet", "versions": [{"version": "0", "lessThan": "2", "status": "affected"}]}],
     "Kubernetes 1.36.7 (v2.7.6) is affected by"),
    # the record and the text are about different things
    ([{"product": "kubelet", "versions": []}], "Kubernetes 1.36.7 (v2.7.6) may be affected by"),
    ([{"product": "n/a"}, {"product": "kubelet"}], "Kubernetes 1.36.7 (v2.7.6) may be affected by")])
def test_a_record_about_kubernetes_comes_out_as_before(world, affected, says):
    world.feed(entry(), record=a_record(*affected))
    [line] = world.says()
    assert line.startswith(says)


def test_a_rejected_record_is_still_nothing(world):
    world.feed(entry(), record={"cveMetadata": {"cveId": HEADLAMP, "state": "REJECTED"}})
    assert world.says() == []
