"""The cluster track cuts a cluster patch (#257): release-planner.py in-flight, entry
and cut, on a main after v2.8.1. The run of the whole workflow, on a fake GitHub, is
in test_cluster_track_cut.py."""

import datetime
import hashlib
import json
import os
import re
import shutil

import pytest
import yaml

from conftest import REPO, ku
from planner import run
from release_planner import bot_owned, cluster_patches, cut, entry, in_flight, status
from release_planner.manifest_edit import EditError
from release_planner.policy import (MANIFEST, POLICY, PolicyError, load_auto_cut,
                                    load_auto_merge)
from release_planner.releases_edit import put_cluster_patch
from test_graph import missing_tag, rp
from test_release_planner_candidates import RECORD, RELEASES
from test_release_planner_classify import (AREAS, BOT, carried, change, fragment, tagged,
                                           takes_away)
from test_release_planner_cluster_track import on_github
from test_release_planner_promote import says_where_to_look

LADDER, NOTES = "docs/upgrades.md", "docs/release-notes/v2.8.2.md"
NOW, LATER = "2027-01-04T07:00:00Z", "2027-01-04T07:10:00Z"
SHA, HEAD = "a" * 40, "b" * 40
AGAIN = "gh workflow run cluster-track.yaml --ref main -f dry_run=false"
RUN_URL = "https://github.com/gpillon/k4all/actions/runs/7"


def at_v281(path):
    text = rp.git_show("refs/tags/v2.8.1", path)
    if text is None:
        missing_tag("v2.8.1")
    return text


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def with_switch(text, value):
    return re.sub("(?m)^autoCut: .*$", "autoCut: " + value, text)


def bumped(text, component="metallb", patch=1):
    """The release manifest with a newer patch of a component."""
    old = yaml.safe_load(text)["spec"]["components"][component]["version"]
    new = re.sub(r"\d+$", lambda last: str(int(last[0]) + patch), old)
    assert text.count('version: "%s"\n' % old) == 1
    return text.replace('version: "%s"\n' % old, 'version: "%s"\n' % new), old, new


class World:
    """main after v2.8.1, which is Latest, with a bump of MetalLB; and what GitHub
    says. The switch is on."""

    def __init__(self, path):
        self.path, self.repo, self.facts = path, path / "repo", path / "facts"
        self.manifest, self.old, self.new = bumped(at_v281(MANIFEST))
        with open(os.path.join(REPO, POLICY), encoding="utf-8") as fh:
            policy = with_switch(fh.read(), "cluster-patch")
        with open(os.path.join(REPO, AREAS), encoding="utf-8") as fh:
            areas = fh.read()
        self.files = {RELEASES: at_v281(RELEASES), LADDER: at_v281(LADDER), MANIFEST: self.manifest,
                      POLICY: policy, AREAS: areas}
        self.tags = {row["version"]: "2026-12-01T00:00:00Z" for name in cut_lists(self.files)
                     for row in name}
        self.releases = {tag: (False, False) for tag in self.tags}      # {tag: (draft, prerelease)}
        self.latest, self.records = "v2.8.1", []
        self.since = None       # when it was another one while the changes were asked for
        self.pulls, self.branches = [], ["main", "bot/cluster-track", "test/v2.8.1"]
        self.changes = [change(431, MANIFEST, author=BOT)]
        self.before = []        # since the last image, and in the Latest release
        self.written_by, self.missing = {}, set()
        self.dates = {}         # {branch, draft, or version without a tag: since when}
        self.upstream = {"github:metallb/metallb": {"versions": [
            {"version": version, "date": "2026-12-01T00:00:00Z",
             "url": "https://github.com/metallb/metallb/releases/tag/" + version}
            for version in (self.old, self.new)]}}
        self.images = {self.old: "quay.io/metallb/controller:" + self.old,
                       self.new: "quay.io/metallb/controller:" + self.new}
        self.platforms = {self.images[self.new]: ["amd64", "arm64"]}

    # --- what somebody does ---
    def cluster(self, version, image="v2.8.0", **fields):
        """An entry of a cluster patch on main, written by hand."""
        lines = "".join("    %s: %s\n" % (name, str(value).lower() if value is True else value)
                        for name, value in fields.items())
        self.files[RELEASES] = self.files[RELEASES].replace(
            "\nreleases:\n", "\n  - version: %s\n    imageRelease: %s\n%s    notes: by hand, "
            "operator v0.8.1\n\nreleases:\n" % (version, image, lines), 1)
        return self

    def node(self, version, **fields):
        """An entry of a node patch, or of a minor, on main."""
        text = self.files[RELEASES]
        last = text[text.index("  - version: v2.8.0\n"):].partition("\n\n")[0].rstrip("\n")
        lines = "".join("    %s: %s\n" % (name, str(value).lower() if value is True else value)
                        for name, value in fields.items())
        last = last.replace("v2.8.0\n", version + "\n", 1).replace("    kind: minor\n", "    kind: %s\n%s" % (
            "minor" if version.endswith(".0") else "patch", lines)).replace(
                "minFrom: v2.7.8", "minFrom: v2.8.0")
        self.files[RELEASES] = text.rstrip("\n") + "\n\n" + last + "\n"
        return self

    def tag(self, version, when="2027-01-02T00:00:00Z", published=False, draft=False):
        self.tags[version] = when
        if published:
            self.releases[version] = (draft, True)
        return self

    def pull(self, number=500, head="fix/x", author="gpillon", same=True, releases=None,
             created="2027-01-02T00:00:00Z", permission="admin"):
        """An open pull request. releases: its releases.yaml, when it changes that. permission:
        what GitHub says that the author may do; nobody asks for an App or for a fork."""
        if author == BOT or not same:
            permission = None
        self.pulls.append(({"number": number, "author": author, "headRef": head, "sameRepo": same,
                            "created": created, "permission": permission,
                            "releases": releases is not None}, releases))
        return self

    # --- the facts ---
    charts = True       # the jobs with the key have none, and not what is made of them

    def json(self, name, doc):
        if not self.charts and name.startswith(("charts/", "upstream.json", "platforms.json")):
            (self.facts / name).unlink(missing_ok=True)
        elif name not in self.missing:
            path = self.facts / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(doc if isinstance(doc, str) else json.dumps(doc))

    def write(self):
        for name, text in self.files.items():
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        self.json("releases.json", [
            {"tagName": tag, "isDraft": draft, "isPrerelease": prerelease,
             "isLatest": tag == self.latest, "publishedAt": "2027-01-02T10:00:00Z"}
            for tag, (draft, prerelease) in self.releases.items()])
        for tag, (draft, prerelease) in self.releases.items():
            if prerelease:
                self.json(tag + "/release.json", {"assets": [
                    {"name": RECORD, "state": "uploaded", "digest": "sha256:" + "f" * 64,
                     "created_at": "2026-12-31T07:37:09Z"}] if tag in self.records else []})
        self.json("tags.json", list(self.tags))
        self.json("tag-dates.json", self.tags)
        self.json("branches.json", self.branches)
        self.json("pulls.json", [pull for pull, _ in self.pulls])
        for pull, releases in self.pulls:
            if releases is not None:
                self.json("pulls/%d.yaml" % pull["number"], releases)
        self.json("classify-cluster.json", {"since": self.since or self.latest, "tags": sorted(self.tags),
                                            "changes": self.changes})
        self.json("classify-node.json", {"since": "v2.8.0", "tags": sorted(self.tags),
                                         "changes": self.before + self.changes})
        self.json("classify-pre-reboot.json", {"since": "v2.8.0", "changed": False, "changes": []})
        self.json("written-by.json", self.written_by)
        doc = yaml.safe_load(self.files[RELEASES])
        listed = [str(row["version"]) for name in ("releases", "clusterPatches") for row in doc[name]]
        for name, known in (("branch-dates.json", self.branches), ("listed-since.json", listed)):
            self.json(name, {each: self.dates.get(each, "2027-01-02T00:00:00Z") for each in known
                             if each not in self.tags})
        self.json("draft-dates.json", {
            tag: self.dates.get(tag, "2027-01-02T00:00:00Z")
            for tag, (draft, _) in self.releases.items() if draft})
        self.json("head.json", {"commit": SHA})
        self.json("latest.yaml", at_v281(MANIFEST))
        self.json("upstream.json", {"sources": self.upstream})
        self.json("platforms.json", self.platforms)
        for side, version in (("old", self.old), ("new", self.new)):
            self.json("charts/metallb-%s-%s/source-0.yaml" % (side, version), yaml.safe_dump({
                "apiVersion": "apps/v1", "kind": "Deployment", "metadata": {"name": "controller"},
                "spec": {"template": {"spec": {"containers": [
                    {"name": "x", "image": self.images[version]}]}}}}))

    # --- the commands ---
    def run(self, command, *args, now=NOW, **kwargs):
        self.write()
        proc = run(*command.split(), "--facts", self.facts, "--repo", self.repo, "--now", now,
                   *args, **kwargs)
        assert "Traceback" not in proc.stderr, proc.stderr
        assert proc.returncode == 3 or ("error: " in proc.stderr) is (proc.returncode == 1)
        return proc

    def in_flight(self):
        """(exit code, what it says)"""
        proc = self.run("in-flight")
        return proc.returncode, proc.stdout + proc.stderr

    def plan(self, dry=False, **kwargs):
        """(the decision, the text of the run, the red reasons)"""
        out, verdict = self.path / "out", self.path / "verdict.json"
        proc = self.run("cut plan", "--dry-run", str(dry).lower(), "--output", out,
                        "--verdict", verdict, **kwargs)
        red = json.loads(verdict.read_text())["red"]
        assert proc.returncode == (1 if red else 0), proc.stderr
        return json.loads((out / "decision.json").read_text()), proc.stdout, red

    def made(self):
        """The three files that `cut plan` wrote."""
        root = self.path / "out" / "files"
        return {os.path.relpath(os.path.join(folder, name), root):
                open(os.path.join(folder, name), encoding="utf-8").read()
                for folder, _, names in os.walk(root) for name in names}

    def merged(self):
        """The bot's release pull request was merged, and the tag is missing."""
        decision, _, red = self.plan()
        assert (decision["action"], red) == ("write", [])
        self.files.update(self.made())
        self.written_by[decision["version"]] = [bot_owned.EMAIL]
        return decision["version"]


def cut_lists(files):
    doc = yaml.safe_load(files[RELEASES])
    return doc["releases"], doc["clusterPatches"]


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


# --- the version, the entry and the notes ----------------------------------------------
def test_the_plan_has_the_version_the_entry_and_the_notes(world):
    decision, said, red = world.plan()
    assert red == [] and (decision["action"], decision["go"]) == ("write", "write")
    assert (decision["version"], decision["image"]) == ("v2.8.2", "v2.8.0")
    assert (decision["commit"], decision["judged"]) == (SHA, NOW)
    assert decision["notes"] == digest(world.made()["docs/release-notes/v2.8.2.md"])
    files = world.made()
    assert sorted(files) == sorted([RELEASES, LADDER, "docs/release-notes/v2.8.2.md"])
    before, after = yaml.safe_load(world.files[RELEASES]), yaml.safe_load(files[RELEASES])
    # in clusterPatches with its image release, and `releases` does not change
    assert after["releases"] == before["releases"]
    assert after["clusterPatches"][:-1] == before["clusterPatches"]
    new = after["clusterPatches"][-1]
    assert (new["version"], new["imageRelease"], new["automatic"]) == ("v2.8.2", "v2.8.0", True)
    assert "metallb " + world.new in new["notes"] and "operator v0.8.1" in new["notes"]
    # only its lines are new
    assert files[RELEASES].replace(files[RELEASES][
        files[RELEASES].index("\n  - version: v2.8.2\n"):files[RELEASES].index("\nreleases:\n")],
        "") == world.files[RELEASES]
    notes = files["docs/release-notes/v2.8.2.md"]
    assert "| metallb | `%s` | `%s` | [notes](https://github.com/metallb/metallb/releases/tag/%s) |" \
        % (world.old, world.new, world.new) in notes
    assert world.images[world.new] in notes and world.images[world.old] not in notes
    assert "[#431](https://github.com/gpillon/k4all/pull/431)" in notes
    assert "| v2.8.2 (automatic) |" in files[LADDER]
    # and the run shows all of it
    for text in ("The next release: v2.8.2", "imageRelease: v2.8.0", "| metallb |"):
        assert text in said


def test_the_graph_with_the_entry_is_one_that_the_build_takes(world):
    world.plan()
    doc = yaml.safe_load(world.made()[RELEASES])
    releases = ku.load_graph(doc)
    problems = []
    patches = ku.load_cluster_patches(doc, releases, warn=problems.append, need_manifest=False)
    assert problems == [] and ku.validate_cluster_patches(releases, patches) == []
    assert rp.cut_problems(ku, doc, "v2.8.2", [
        {"tagName": "v2.8.0", "isDraft": False, "isPrerelease": False}]) == []


def test_the_entry_command_writes_the_same_files(world):
    world.plan()
    proc = world.run("entry")
    assert proc.returncode == 0 and "imageRelease: v2.8.0" in proc.stdout
    assert not (world.repo / "docs/release-notes/v2.8.2.md").exists()
    assert world.run("entry", "--write").returncode == 0
    assert {path: (world.repo / path).read_text() for path in world.made()} == world.made()


def test_an_update_of_the_operator_is_named_in_the_entry(world):
    world.files[MANIFEST] = world.files[MANIFEST].replace('version: "v0.8.1"', 'version: "v0.8.2"')
    text = entry.graph_notes("v2.8.0", [], "v0.8.2")
    assert "k4all-operator v0.8.2" in text and "stay on v2.8.0" in text


# Cluster patches and node patches share the numbers, and none is used twice.
@pytest.mark.parametrize("latest, known, version", [
    ("v2.8.1", [], "v2.8.2"),
    ("v2.8.1", ["v2.8.0", "v2.7.9"], "v2.8.2"),
    ("v2.8.1", ["v2.8.2"], "v2.8.3"),
    ("v2.8.1", ["v2.8.4", "v2.8.2"], "v2.8.5"),
    ("v2.8.9", ["v2.8.10"], "v2.8.11"),
    ("v2.9.0", ["v2.8.7"], "v2.9.1"),
    ("v2.8.1", ["v2.8.2-rc.1", "headlamp-plugin-v2.8.3"], "v2.8.2"),
])
def test_the_next_number_of_the_stream(latest, known, version):
    assert entry.next_version(latest, known) == version


def test_the_image_release_is_the_newest_one_that_is_not_blocked(world):
    doc = yaml.safe_load(world.files[RELEASES])
    row = doc["releases"][-1]
    doc["releases"] += [dict(row, version="v2.8.2", kind="patch", minFrom="v2.8.0"),
                        dict(row, version="v2.8.3", kind="patch", minFrom="v2.8.0", blocked=True)]
    assert entry.image_release(doc, "v2.8.4") == "v2.8.2"
    assert entry.image_release(doc, "v2.8.2") == "v2.8.0"


def test_an_entry_is_written_once_and_again():
    text = at_v281(RELEASES)
    once = put_cluster_patch(text, "v2.8.2", "v2.8.0", "one " * 40)
    assert put_cluster_patch(once, "v2.8.2", "v2.8.0", "one " * 40) == once
    assert put_cluster_patch(once, "v2.8.2", "v2.8.0", "two") == \
        put_cluster_patch(text, "v2.8.2", "v2.8.0", "two")
    assert max(map(len, once.splitlines())) <= max(map(len, text.splitlines()))
    # never one that is not the last, or a release with an image
    for version in ("v2.8.1", "v2.8.0"):
        with pytest.raises(EditError):
            put_cluster_patch(once, version, "v2.8.0", "x")
    with pytest.raises(EditError):
        put_cluster_patch("releases: []\n", "v2.8.2", "v2.8.0", "x")
    # what follows the list stays where it is
    noted = text.replace("\nreleases:\n", "\n# about the releases\nreleases:\n")
    assert "\n\n# about the releases\nreleases:\n" in put_cluster_patch(
        noted, "v2.8.2", "v2.8.0", "x")


# --- the switch, and the dry run --------------------------------------------------------
def test_the_switch_is_off_in_this_repository():
    # The first release that the track cuts is the maintainer's word (#260).
    assert load_auto_cut(os.path.join(REPO, POLICY)) is False


def test_nobody_turns_it_on_without_the_other_switch():
    path = os.path.join(REPO, POLICY)
    assert load_auto_merge(path) or not load_auto_cut(path), (
        "`autoCut: cluster-patch` needs `autoMerge: bot-owned`: the track does not wait for its own open "
        "pull request with the new versions, and cuts a release without them")


def test_with_the_switch_off_it_only_says_what_it_would_do(world):
    world.files[POLICY] = with_switch(world.files[POLICY], "report-only")
    decision, said, red = world.plan()
    assert red == [] and (decision["action"], decision["go"]) == ("write", "")
    assert "Nothing is changed" in said and "`autoCut`" in said and "The next release: v2.8.2" in said


def test_a_dry_run_changes_nothing_with_the_switch_on(world):
    decision, said, red = world.plan(dry=True)
    assert red == [] and (decision["action"], decision["go"]) == ("write", "")
    assert "this is a dry run" in said and "The next release: v2.8.2" in said
    assert "without the pins that this run would move" in said
    assert "would move" not in world.plan()[1]
    world.merged()
    decision, said, _ = world.plan(dry=True)
    assert (decision["action"], decision["go"]) == ("tag", "")


@pytest.mark.parametrize("value", ["on", "true", "", "bot-owned", "[cluster-patch]", None])
def test_a_switch_that_nobody_can_read_is_no_yes(world, value):
    text = world.files[POLICY]
    world.files[POLICY] = with_switch(text, value) if value is not None else \
        re.sub("(?m)^autoCut: .*$", "", text)
    decision, _, red = world.plan()
    assert decision["go"] == "" and "autoCut is not report-only or cluster-patch" in red[0]
    with pytest.raises(PolicyError):
        load_auto_cut(world.repo / POLICY)


@pytest.mark.parametrize("first, last", [
    ("autoCut: report-only", "autoCut: cluster-patch"), ("autoCut: cluster-patch", "autoCut: report-only"),
    ("autoCut: cluster-patch", "autoCut: cluster-patch"),
    ("autoCut: report-only", '"autoCut": cluster-patch'), ("autoCut: report-only", "autoCut : cluster-patch")])
def test_a_switch_that_is_there_twice_is_no_yes(world, first, last):
    # YAML takes the last one, and a person who stops the bot may have written the first
    world.files[POLICY] = re.sub("(?m)^autoCut: .*$", "%s\n%s" % (first, last), world.files[POLICY])
    decision, _, red = world.plan()
    assert decision["go"] == "" and "exactly one line has to begin with `autoCut:`" in red[0]


# --- nothing to cut ----------------------------------------------------------------------
@pytest.mark.parametrize("changes", [[], [change(432, "docs/x.md")],
                                     [change(433, "bootc/Containerfile")]])
def test_nothing_that_ships_is_no_release(world, changes):
    world.changes = changes
    world.tag("v2.9.0-rc.1")        # and nobody has to hear of it
    decision, said, red = world.plan()
    assert (decision["action"], decision["go"], red) == ("nothing", "", [])
    assert "main has nothing that a cluster patch ships" in said and world.made() == {}


# An unclassified change of a person is red, and nothing is cut, whatever else there is.
def test_an_unclassified_change_of_the_manifest_is_red(world):
    world.changes.append(change(440, MANIFEST))
    decision, _, red = world.plan()
    assert (decision["action"], decision["go"]) == ("stop", "") and "#440" in red[0]
    world.tag("v2.8.2")
    assert "#440" in world.plan()[2][0]


def test_a_change_of_a_person_with_a_fragment_ships(world):
    world.changes.append(change(440, MANIFEST))
    world.files["bootc/upgrade/changes/440.yaml"] = fragment("cluster")
    decision, _, red = world.plan()
    assert red == [] and decision["go"] == "write"
    assert "[#440](" in world.made()["docs/release-notes/v2.8.2.md"]


@pytest.mark.parametrize("release_class", ["node", "minor"])
def test_a_change_for_a_later_class_holds_the_cut(world, release_class):
    world.changes.append(change(440, MANIFEST))
    world.files["bootc/upgrade/changes/440.yaml"] = fragment(release_class)
    decision, said, red = world.plan()
    assert (decision["action"], decision["go"], red) == ("wait", "", []) and "#440" in said
    [found] = decision["waits"]
    assert found["since"] == "2027-01-02T00:00:00Z" and "(since 2027-01-02)" in said
    # what a person can do
    assert "ships with the next %s" % (
        "node patch" if release_class == "node" else "minor") in found["why"]
    assert "Make that release, or take #440 out of main again" in found["why"]


# --- somebody makes a release ------------------------------------------------------------
def with_version(text, version="v2.8.2"):
    return text.replace("\nreleases:\n", "\n  - version: %s\n    imageRelease: v2.8.0\n    notes: x\n"
                        "\nreleases:\n" % version, 1)


IN_FLIGHT = {
    "a candidate": (lambda w: w.cluster("v2.8.2").tag("v2.8.2", published=True), "v2.8.2 is on its way"),
    "a tag alone": (lambda w: w.tag("v2.8.2"), "v2.8.2 is on its way"),
    "a tag of a minor": (lambda w: w.tag("v2.9.0"), "v2.9.0 is on its way"),
    "a rehearsal": (lambda w: w.tag("v2.8.2-rc.1"), "the rehearsal v2.8.2-rc.1 is tagged"),
    "a rehearsal of a minor": (lambda w: w.tag("v2.9.0-rc.2"), "the rehearsal v2.9.0-rc.2"),
    "a draft": (lambda w: w.releases.update({"v2.8.2": (True, False)}), "v2.8.2 is a draft release"),
    "an entry": (lambda w: w.cluster("v2.8.2"), "lists v2.8.2, which has no tag"),
    "a pull request": (lambda w: w.pull(releases=with_version(w.files[RELEASES])),
                       "#500 is an open release pull request (it lists v2.8.2)"),
    "one of a release branch": (lambda w: w.pull(head="release/v2.8.2"), "its branch is `release/v2.8.2`"),
    "one with a broken file": (lambda w: w.pull(releases="{"),
                               "#500 is an open release pull request (it changes releases.yaml, "
                               "and its versions cannot be read)"),
    "one with a version that is none": (
        lambda w: w.pull(releases=with_version(w.files[RELEASES], "foo")),
        "#500 is an open release pull request (it changes releases.yaml, and its versions"),
    "somebody else's on the bot's branch": (
        lambda w: w.pull(head="bot/release", releases=with_version(w.files[RELEASES])), "#500 is"),
    "the bot's on a branch that is none of its own": (lambda w: w.pull(
        head="bot/release.x", author=BOT, releases=with_version(w.files[RELEASES])), "#500 is"),
    "a branch": (lambda w: w.branches.append("release/v2.8.2"), "the branch `release/v2.8.2` is there"),
    "another branch": (lambda w: w.branches.append("release-v2.9.0"), "the branch `release-v2.9.0`"),
    "a branch of a rehearsal": (lambda w: w.branches.append("release-2.9.0-rc.1"), "the branch `rel"),
}


@pytest.mark.parametrize("name", IN_FLIGHT)
def test_a_release_in_flight_holds_the_cut(world, name):
    change_it, said = IN_FLIGHT[name]
    change_it(world)
    code, text = world.in_flight()
    assert code == 3 and said in text
    decision, text, red = world.plan()
    assert (decision["action"], decision["go"], red) == ("wait", "", [])
    assert "Waits: " in text and said in text and world.made() == {}


# {name of IN_FLIGHT: since when it holds the cut}
SINCE = {
    "a candidate": "2027-01-02T00:00:00Z", "a tag alone": "2027-01-02T00:00:00Z",
    "a rehearsal": "2027-01-02T00:00:00Z", "a pull request": "2027-01-02T00:00:00Z",
    "a branch": "2026-12-10T00:00:00Z", "an entry": "2026-12-30T00:00:00Z",
    "a draft": "2026-12-30T00:00:00Z",
}


@pytest.mark.parametrize("name", SINCE)
def test_the_run_leaves_the_reason_and_since_when(world, name):
    IN_FLIGHT[name][0](world)
    world.dates = {"release/v2.8.2": SINCE["a branch"], "v2.8.2": "2026-12-30T00:00:00Z"}
    decision, said, _ = world.plan()
    [found] = decision["waits"]
    assert IN_FLIGHT[name][1] in found["why"] and found["since"] == SINCE[name]
    for text in (said, world.in_flight()[1]):
        assert "(since %s)" % SINCE[name][:10] in text


# Else it would wait for ever, in green.
@pytest.mark.parametrize("doc", [None, "[]", "{}", "null", "x", '{"release/v2.8.2": 1, "v2.8.2": []}',
                                 '{"release/v2.8.2": null, "v2.8.2": "yesterday"}'])
@pytest.mark.parametrize("fact, change_it", [
    ("branch-dates.json", lambda w: w.branches.append("release/v2.8.2")),
    ("listed-since.json", lambda w: w.cluster("v2.8.2")),
    ("draft-dates.json", lambda w: w.releases.update({"v2.8.2": (True, False)}))])
def test_a_date_that_nobody_knows_is_red(world, fact, change_it, doc):
    change_it(world)
    world.write()
    world.missing.add(fact)
    (world.facts / fact).unlink()
    if doc is not None:
        (world.facts / fact).write_text(doc)
    decision, _, [why] = world.plan()
    assert (decision["action"], decision["go"]) == ("stop", "") and "could not check" in why
    assert world.in_flight()[0] == 1


@pytest.mark.parametrize("merged", [None, "", "yesterday", 1])
def test_a_change_of_another_class_without_a_date_is_red(world, merged):
    world.changes.append(change(440, MANIFEST, merged=merged))
    world.files["bootc/upgrade/changes/440.yaml"] = fragment("node")
    assert world.plan()[2] == ["could not check: when #440 was merged"]


def test_nothing_waits_when_a_release_is_cut(world):
    assert world.plan()[0]["waits"] == []


OLD = "2026-11-01T00:00:00Z"       # more than 8 days
NOT_IN_FLIGHT = {
    "nothing": lambda w: None,
    "a rehearsal of a release that is out": lambda w: w.tag("v2.8.1-rc.1"),
    "an exit patch": lambda w: w.tag("v2.7.9"),
    "a branch of a release that is out": lambda w: w.branches.append("release/v2.8.1"),
    "a pull request about something else": lambda w: w.pull(),
    "one that changes a comment there": lambda w: w.pull(releases="# x\n" + w.files[RELEASES]),
    "the bot's own": lambda w: w.pull(head="bot/release", author=BOT,
                                      releases=with_version(w.files[RELEASES])),
    # after a closed one whose branch has the commit of a person
    "the bot's own from a later branch": lambda w: w.pull(
        head="bot/release.2", author=BOT, releases=with_version(w.files[RELEASES])),
    "the branches that closed ones of the bot left": lambda w: w.branches.extend(
        ["bot/release", "bot/release.2"]),
    "a branch without a version": lambda w: w.branches.extend(
        ["release-next", "release-notes-typo", "release/", "release-v2.9"]),
    "a pull request from one": lambda w: w.pull(head="release-notes-typo", created=OLD),
    # anybody can open one from a fork, and call it what he wants
    "a fork's with a version": lambda w: w.pull(
        releases=with_version(w.files[RELEASES]), same=False, created=OLD),
    "a fork's with a version that is none": lambda w: w.pull(
        releases=with_version(w.files[RELEASES], "foo"), same=False, created=OLD),
    "a fork's with a broken file": lambda w: w.pull(releases="{", same=False, created=OLD),
    "a fork's release branch": lambda w: w.pull(head="release/v2.8.2", same=False, created=OLD),
    "a fork's branch with the bot's name": lambda w: w.pull(
        head="bot/release", author=BOT, same=False, releases=with_version(w.files[RELEASES])),
}


@pytest.mark.parametrize("name", NOT_IN_FLIGHT)
def test_what_is_no_release_in_flight(world, name):
    NOT_IN_FLIGHT[name](world)
    assert world.in_flight() == (0, "No release is being made. The Latest release is v2.8.1\n")
    assert world.plan()[0]["go"] == "write"


# --- the pull request of a stranger, from a branch of this repository ---------------------------
def by(permission, name, world, **changes):
    """One of these pull requests, of somebody who has that right."""
    world.pull(author="somebody", permission=permission, **dict({
        "with a version": {"releases": with_version(world.files[RELEASES])},
        "with a version that is none": {"releases": with_version(world.files[RELEASES], "foo")},
        "with a broken file": {"releases": "{"},
        "from a branch of a release": {"head": "release/v2.8.2"},
        "from the bot's branch": {"head": "bot/release",
                                  "releases": with_version(world.files[RELEASES])}}[name], **changes))


# {pull request: what it would be}
OF_A_RELEASE = {
    "with a version": "it lists v2.8.2",
    "with a version that is none": "it changes releases.yaml, and its versions cannot be read",
    "with a broken file": "it changes releases.yaml, and its versions cannot be read",
    "from a branch of a release": "its branch is `release/v2.8.2`",
    "from the bot's branch": "it lists v2.8.2",
}


@pytest.mark.parametrize("permission", ["read", "none"])
@pytest.mark.parametrize("name", OF_A_RELEASE)
def test_the_pull_request_of_a_stranger_holds_nothing_and_the_run_says_so(world, name, permission):
    by(permission, name, world, created=OLD)
    line = ("Left out: #500 is an open release pull request (%s), but its author cannot write to "
            "this repository, so it holds nothing" % OF_A_RELEASE[name])
    assert world.in_flight() == (
        0, "- %s\nNo release is being made. The Latest release is v2.8.1\n" % line)
    decision, said, red = world.plan()
    assert (decision["action"], decision["go"], decision["waits"], red) == ("write", "write", [], [])
    assert said.count("#500") == 1 and line in said


def test_a_pull_request_of_a_stranger_that_is_no_release_needs_no_line(world):
    world.pull(author="somebody", permission="read")
    world.pull(501, author="somebody", permission="read", releases="# x\n" + world.files[RELEASES])
    assert "#50" not in world.in_flight()[1] and "#50" not in world.plan()[1]


@pytest.mark.parametrize("permission", [None, "", "maintain", "READ", 1, True, ["read"], {}])
@pytest.mark.parametrize("name", OF_A_RELEASE)
def test_an_author_whose_right_github_does_not_say_holds_the_cut(world, name, permission):
    by(permission, name, world)
    why = ("#500 is an open release pull request (%s), and GitHub does not say whether its author can "
           "write to this repository, so it counts" % OF_A_RELEASE[name])
    code, text = world.in_flight()
    assert code == 3 and why in text and "Left out" not in text
    decision, said, red = world.plan()
    assert (decision["action"], decision["go"], red) == ("wait", "", [])
    assert [each["why"] for each in decision["waits"]] == [why] and "Left out" not in said
    # and it is red when it is there for too long, with the same words
    assert world.plan(now="2027-01-12T00:00:00Z")[2] == [why + " (since 2027-01-02)"]


@pytest.mark.parametrize("permission", ["admin", "write"])
@pytest.mark.parametrize("name", OF_A_RELEASE)
def test_one_who_can_write_holds_the_cut(world, name, permission):
    by(permission, name, world)
    decision, said, _ = world.plan()
    assert [each["why"] for each in decision["waits"]] == [
        "#500 is an open release pull request (%s)" % OF_A_RELEASE[name]]
    assert "Left out" not in said and world.in_flight()[0] == 3


def test_a_stranger_does_not_hide_what_a_person_makes(world):
    # who pushed that branch can write here, and a pull request from it takes that not away
    world.branches.append("release/v2.8.2")
    world.dates["release/v2.8.2"] = "2026-12-10T00:00:00Z"
    by("read", "from a branch of a release", world)
    decision, said, _ = world.plan()
    [found] = decision["waits"]
    assert "the branch `release/v2.8.2` is there" in found["why"]
    assert found["since"] == "2026-12-10T00:00:00Z" and "Left out: #500" in said
    # and of two pull requests the one of the person counts
    world.pull(501, releases=with_version(world.files[RELEASES]))
    assert any("#501 is" in each["why"] for each in world.plan()[0]["waits"])


@pytest.mark.parametrize("break_it", [
    lambda w: w.missing.add("classify-cluster.json"),
    lambda w: setattr(w, "since", "v2.8.0")], ids=["no answer", "another Latest release"])
def test_a_stranger_is_told_too_when_the_run_is_red(world, break_it):
    by("read", "with a version", world)
    break_it(world)
    decision, said, red = world.plan()
    assert decision["action"] == "stop" and red and "Left out: #500" in said


@pytest.mark.parametrize("name", ["with a version", "from a branch of a release"])
def test_a_right_that_is_no_fact_at_all_is_red(world, name):
    by("read", name, world)
    del world.pulls[0][0]["permission"]
    decision, _, [why] = world.plan()
    assert decision["action"] == "stop" and "could not check" in why
    assert world.in_flight()[0] == 1


def for_another_class(world, when, release_class="node"):
    world.changes.append(change(440, MANIFEST, merged=when))
    world.files["bootc/upgrade/changes/440.yaml"] = fragment(release_class)


# {what waits: (how it comes, the days after which a person has to look, what he can do)}
HANGS = {
    "a tag": (lambda w, when: w.tag("v2.8.2", when), 8, "give it up"),
    "a rehearsal": (lambda w, when: w.tag("v2.9.0-rc.1", when), 8, "delete that tag"),
    "a pull request": (lambda w, when: w.pull(head="release/v2.8.2", created=when), 8, "#500"),
    "an entry": (lambda w, when: w.cluster("v2.8.2").dates.update({"v2.8.2": when}), 8,
                 "take its entry and its notes out of main"),
    "a branch": (lambda w, when: [w.branches.append("release/v2.8.2"),
                                  w.dates.update({"release/v2.8.2": when})], 28, "delete it"),
    # nobody else sees one that a cancelled build left
    "a draft": (lambda w, when: [w.releases.update({"v2.8.2": (True, False)}),
                                 w.dates.update({"v2.8.2": when})], 28, "delete that draft"),
    "a change of class node": (for_another_class, 28, "Make that release, or take #440 out"),
    "a change of class minor": (lambda w, when: for_another_class(w, when, "minor"), 28,
                                "Make that release, or take #440 out"),
}


@pytest.mark.parametrize("name", HANGS)
def test_one_that_hangs_needs_a_person(world, name):
    change_it, days, do = HANGS[name]
    began = datetime.datetime(2026, 12, 2, 7)
    change_it(world, began.strftime("%Y-%m-%dT%H:%M:%SZ"))

    def on(**after):
        return world.plan(now=(began + datetime.timedelta(**after)).strftime("%Y-%m-%dT%H:%M:%SZ"))
    decision, _, red = on(days=days)
    assert (decision["action"], decision["go"], red) == ("wait", "", [])
    decision, _, [why] = on(days=days, seconds=1)
    assert (decision["action"], decision["go"]) == ("stop", "") and decision["waits"] == []
    # what waits, what a person can do, and since when
    assert do in why and why.endswith(" (since 2026-12-02)")
    if "class" not in name:     # that one is no release that somebody makes
        assert world.in_flight()[0] == 1


def test_a_change_that_waits_for_long_hides_no_other_one(world):
    for_another_class(world, "2026-11-01T00:00:00Z")
    world.changes.append(change(441, MANIFEST))
    world.files["bootc/upgrade/changes/441.yaml"] = fragment("minor")
    decision, _, [why] = world.plan()
    assert "#440 is `class: node`" in why and "#441 is `class: minor`" in decision["waits"][0]["why"]


def test_only_the_last_rehearsal_gets_too_old(world):
    # a minor with many of them takes longer than 8 days, and nobody forgot it
    world.tag("v2.9.0-rc.1", "2026-12-20T00:00:00Z").tag("v2.9.0-rc.10", "2027-01-03T00:00:00Z")
    world.tag("v2.9.0-rc.2", "2026-12-22T00:00:00Z")
    decision, said, red = world.plan()
    [found] = decision["waits"]
    assert (decision["action"], red, found["since"]) == ("wait", [], "2027-01-03T00:00:00Z")
    assert "the rehearsal v2.9.0-rc.10 is tagged" in found["why"]
    assert found["why"].endswith("delete that tag, and the older ones: v2.9.0-rc.1, v2.9.0-rc.2")
    # when the last one is too old it is red, once
    _, _, red = world.plan(now="2027-01-12T00:00:00Z")
    assert red == [found["why"] + " (since 2027-01-03)"]


@pytest.mark.parametrize("change_it", [
    lambda w: w.tag("v2.8.2", "2026-12-20T00:00:00Z"), lambda w: w.changes.append(change(440, MANIFEST)),
    lambda w: w.missing.add("pulls.json")])
def test_the_issue_gets_the_same_words_in_each_run(world, change_it):
    # one that changed would be a new comment for the same reason
    change_it(world)
    first, second = world.plan()[2], world.plan(now="2027-01-18T07:00:00Z")[2]
    assert first and first == second


# --- a version that exists already ----------------------------------------------------------
def test_a_version_that_exists_is_never_the_next_one(world):
    doc = yaml.safe_load(world.files[RELEASES])
    assert entry.taken("v2.8.2", ["v2.8.1"], {"v2.8.1"}, doc) == []
    assert "the tag" in entry.taken("v2.8.2", ["v2.8.2"], set(), doc)[0]
    assert "a release" in entry.taken("v2.8.2", [], {"v2.8.2"}, doc)[0]
    for version, name in (("v2.8.1", "clusterPatches"), ("v2.8.0", "releases")):
        assert name in entry.taken(version, [], set(), doc)[0]


def test_a_release_that_was_given_up_keeps_its_number(world):
    # blocked, and nobody said which release follows it: a person decides
    world.cluster("v2.8.2", blocked=True).tag("v2.8.2", published=True)
    decision, _, red = world.plan()
    assert decision["go"] == "" and decision["version"] == "v2.8.3"
    assert "v2.8.2 is blocked, and its entry does not say which release follows it" in red[0]
    # it says so: v2.8.3 is cut
    world.files[RELEASES] = world.files[RELEASES].replace(
        "    blocked: true\n", "    blocked: true\n    takenOverBy: v2.8.3\n")
    decision, _, red = world.plan()
    assert red == [] and (decision["version"], decision["go"]) == ("v2.8.3", "write")


def give_up(world, version, date="2027-01-03"):
    """``version`` is published, and releases.yaml gives it up."""
    world.tag(version, published=True)
    world.files[RELEASES] = world.files[RELEASES].replace("\nclusterPatches:\n", """
givenUp:
  - version: %s
    date: %s
    reason: It loses routes.
    wasLatest: false

clusterPatches:
""" % (version, date), 1).replace("\ngivenUp: []\n", "\n", 1)


def test_no_patch_is_cut_while_main_has_the_content_of_a_given_up_minor(world):
    give_up(world, "v2.9.0")
    decision, _, red = world.plan()
    [found] = decision["waits"]
    assert (decision["action"], decision["go"], red) == ("wait", "", [])
    assert "no cluster patch may be cut: v2.9.0 was given up, and main has its content" in found["why"]
    assert found["since"] == "2027-01-03T00:00:00Z"
    # as every node patch or minor that waits: after four weeks a person has to look
    assert world.plan(now="2027-01-30T00:00:00Z")[2] == []
    assert world.plan(now="2027-02-01T00:00:00Z")[2] == [found["why"] + " (since 2027-01-03)"]
    # with nothing to ship nothing is said
    world.changes = []
    assert world.plan()[0]["action"] == "nothing"


def test_a_given_up_node_patch_keeps_its_number_and_holds_nothing(world):
    give_up(world, "v2.8.2")
    decision, _, red = world.plan()
    assert red == [] and (decision["version"], decision["go"]) == ("v2.8.3", "write")
    # but not when GitHub knows better than `wasLatest: false`
    world.records.append("v2.8.2")
    decision, _, [why] = world.plan()
    assert decision["go"] == "" and why.startswith(BACK % "v2.8.2")
    world.records.clear()
    assert "`givenUp`" in entry.taken("v2.8.2", [], set(), yaml.safe_load(world.files[RELEASES]))[0]


# --- a release that was taken back from Latest ----------------------------------------------
def taken_back(world, version="v2.8.2", kind="cluster", record=True):
    """``version`` was Latest, somebody made v2.8.1 Latest again, and main blocks it. The
    change with the fault is still on main."""
    getattr(world, "cluster" if kind == "cluster" else "node")(version, blocked=True)
    world.tag(version, "2026-12-20T00:00:00Z", published=True)
    if record:
        world.records.append(version)
    else:       # nobody made it a prerelease again
        world.releases[version] = (False, False)
    return world


BACK = "%s was Latest and was taken back, and main can still have what was wrong with it"


@pytest.mark.parametrize("kind", ["cluster", "node"])
@pytest.mark.parametrize("record", [True, False])
def test_after_a_release_that_was_taken_back_a_person_makes_the_next_one(world, kind, record):
    # the bot would give the same content the next number, and its tests are as green
    taken_back(world, kind=kind, record=record)
    decision, said, [why] = world.plan()
    assert (decision["action"], decision["go"]) == ("stop", "") and world.made() == {}
    assert why.startswith(BACK % "v2.8.2") and "The next release:" not in said
    # what is missing, and where it says how
    assert "a person makes the next release, with the repair" in why
    says_where_to_look(why, "Taking a release back")
    # the same words in each run
    assert world.plan(now="2027-01-18T07:00:00Z")[2] == [why]


def test_the_repair_goes_out_and_then_the_track_cuts_again(world):
    taken_back(world)
    # the person begins: that one goes first, and nobody has to be told
    world.branches.append("release/v2.8.3")
    assert world.plan()[0]["action"] == "wait" and world.plan()[2] == []
    world.branches.remove("release/v2.8.3")
    world.cluster("v2.8.3").tag("v2.8.3", published=True)
    decision, _, red = world.plan()
    assert (decision["action"], red) == ("wait", []) and "v2.8.3" in decision["waits"][0]["why"]
    # its tests fail: what was wrong is still there, whatever its entry says
    good = world.files[RELEASES]
    world.files[RELEASES] = good.replace(
        "  - version: v2.8.3\n    imageRelease: v2.8.0\n",
        "  - version: v2.8.3\n    imageRelease: v2.8.0\n    blocked: true\n    fixedBy: v2.8.4\n")
    decision, _, [why] = world.plan()
    assert decision["go"] == "" and why.startswith(BACK % "v2.8.2")
    # they are green, and it is Latest
    world.files[RELEASES] = good
    world.latest, world.releases["v2.8.3"] = "v2.8.3", (False, False)
    decision, _, red = world.plan()
    assert red == [] and (decision["version"], decision["go"]) == ("v2.8.4", "write")


def test_the_person_gets_the_files_of_the_next_release(world):
    # `entry` asks for no reason to wait: this is how a person starts that release
    taken_back(world)
    proc = world.run("entry", "--write")
    assert proc.returncode == 0 and (world.repo / "docs/release-notes/v2.8.3.md").exists()


def test_with_nothing_to_ship_nobody_is_told(world):
    taken_back(world).changes = []
    decision, _, red = world.plan()
    assert (decision["action"], red) == ("nothing", [])


def test_two_that_were_taken_back_are_both_named(world):
    taken_back(taken_back(world), "v2.8.3")
    assert [why.partition(" was ")[0] for why in world.plan()[2]] == ["v2.8.2", "v2.8.3"]


@pytest.mark.parametrize("record", [True, False])
def test_one_that_nobody_blocked_yet_waits_for_a_person(world, record):
    taken_back(world, record=record)
    world.files[RELEASES] = world.files[RELEASES].replace("    blocked: true\n", "")
    world.tags["v2.8.2"] = "2027-01-02T00:00:00Z"
    decision, _, red = world.plan()
    assert (decision["action"], decision["go"], red) == ("wait", "", [])
    [found] = decision["waits"]
    # it has its record before it is Latest: a good one must not be blocked for that
    assert found["why"].startswith(
        "the release v2.8.2 was promoted before, and Latest is v2.8.1: somebody took it back, or its promotion "
        "stopped halfway, and a person decides. If it was taken back: set `blocked: true` for v2.8.2 in ")
    # nobody promises that it comes again
    assert "on its way" not in found["why"] and "after its promotion" not in found["why"]
    # after 8 days it is red, and the status page knows what that is about
    decision, _, [why] = world.plan(now="2027-01-12T00:00:00Z")
    assert decision["go"] == "" and "v2.8.2 was tagged more than 8 days ago and was promoted before" in why
    assert status.reason_kind(why) == ("release-hangs", {"version": "v2.8.2"})


@pytest.mark.parametrize("kind", ["cluster", "node", "minor"])
def test_nothing_is_cut_while_main_blocks_the_latest_release(world, kind):
    # somebody blocked it first, and did not take its promotion back: clusters still take it
    version = "v2.9.0" if kind == "minor" else "v2.8.2"
    getattr(world, "cluster" if kind == "cluster" else "node")(version, blocked=True)
    world.tag(version, "2026-12-20T00:00:00Z", published=True)
    world.latest, world.releases[version] = version, (False, False)
    decision, _, red = world.plan()
    assert (decision["action"], decision["go"]) == ("stop", "") and world.made() == {}
    why = red.pop()
    # and a blocked minor is the image release of nothing
    assert red == (["cluster patch v2.9.1: its image release v2.8.0 is in another stream"] if kind == "minor" else [])
    assert why.startswith("%s is the Latest release, and main blocks it: clusters still take it" % version)
    assert ("The bot cuts nothing until a newer release is Latest, or a person takes its promotion back or "
            "takes `blocked` off it (") in why
    # a person can make the release with the repair
    assert world.run("entry", "--write").returncode == (1 if kind == "minor" else 0)
    # the block was a mistake
    world.files[RELEASES] = world.files[RELEASES].replace("    blocked: true\n", "")
    decision, _, red = world.plan()
    assert red == [] and decision["go"] == "write"


def test_nothing_is_cut_while_main_gives_up_the_latest_release(world):
    give_up(world, "v2.8.2")
    world.latest, world.releases["v2.8.2"] = "v2.8.2", (False, False)
    decision, _, red = world.plan()
    assert decision["go"] == ""
    assert [why for why in red if why.startswith("v2.8.2 is the Latest release, and main gives it up")
            and "takes it out of `givenUp`" in why]


def test_two_steps_of_taking_back_say_one_thing_each(world):
    # v2.8.3 was taken back to v2.8.2, which is bad too
    taken_back(world, "v2.8.3")
    world.cluster("v2.8.2", blocked=True).tag("v2.8.2", "2026-12-20T00:00:00Z", published=True)
    world.latest, world.releases["v2.8.2"] = "v2.8.2", (False, False)
    first, second = world.plan()[2]
    assert first.startswith(BACK % "v2.8.3") and second.startswith("v2.8.2 is the Latest release, and main blocks it")


def test_a_minor_that_was_taken_back_has_its_own_reason(world):
    taken_back(world, "v2.9.0", "node")
    decision, _, [why] = world.plan()
    assert decision["go"] == "" and "v2.9.0 is published already and is higher than v2.8.2" in why


def test_one_that_was_never_latest_holds_nothing_once_its_entry_says_what_follows(world):
    # the candidate that waits today, when the next release takes it over
    world.cluster("v2.8.2", blocked=True, takenOverBy="v2.8.3").tag("v2.8.2", published=True)
    assert world.plan()[2] == []
    world.records.append("v2.8.2")      # and with a record clusters can have it
    assert [why for why in world.plan()[2] if why.startswith(BACK % "v2.8.2")]


def test_an_entry_without_a_tag_keeps_its_number_too(world):
    world.cluster("v2.8.2", blocked=True, takenOverBy="v2.8.3")
    # and nobody ever had it: a person takes it out, and then the number is free
    decision, _, [why] = world.plan()
    assert (decision["version"], decision["go"]) == ("v2.8.3", "")
    assert "v2.8.2 is listed before v2.8.3 and has no tag" in why and "A person has to take" in why


def list_node_patch(world):
    """v2.8.2, a node patch, is listed."""
    text = world.files[RELEASES]
    last = text[text.index("  - version: v2.8.0\n"):]
    world.files[RELEASES] = text + "\n" + last.replace("v2.8.0", "v2.8.2", 1).replace(
        "kind: minor", "kind: patch").replace("minFrom: v2.7.8", "minFrom: v2.8.0")


@pytest.mark.parametrize("now, action, why", [
    ("2027-01-04T10:00:00Z", "wait", "the release v2.8.2 is on its way"),
    ("2027-01-12T10:00:00Z", "stop", "the release v2.8.2 was tagged more than 8 days ago"),
    ("2027-01-04T10:00:00Z", "wait", "releases.yaml on main lists v2.8.2, which has no tag")])
def test_a_node_patch_that_waits_is_the_one_reason(world, now, action, why):
    # its release commit deleted the file of #801, which it ships
    list_node_patch(world)
    release = takes_away(802, 801)
    if "no tag" not in why:
        world.tag("v2.8.2", published=True)
        release = tagged(release, "v2.8.2")
    shipped = [change(801, MANIFEST, carried(801)), release]
    for after in ([], [change(431, MANIFEST, author=BOT)]):
        world.changes = shipped + after
        decision, said, red = world.plan(now=now)
        assert (decision["action"], decision["go"]) == (action, "")
        [found] = red + [each["why"] for each in decision["waits"]]
        assert why in found and "#801" not in found and len(red) == (action == "stop")


def test_a_node_patch_is_the_next_image_release(world):
    list_node_patch(world)
    world.tags["v2.8.2"], world.releases["v2.8.2"] = "2027-01-01T00:00:00Z", (False, False)
    world.latest = "v2.8.2"
    decision, _, red = world.plan()
    assert red == [] and (decision["version"], decision["image"]) == ("v2.8.3", "v2.8.2")


def test_a_cluster_patch_that_would_move_kube_vip_is_not_tagged(world):
    world.files[MANIFEST] = re.sub(r'(  kube-vip:\n(?:.*\n)*?\s+version: )"\S+"', r'\1"v9.9.9"',
                                   world.files[MANIFEST], count=1)
    decision, _, red = world.plan()
    assert decision["go"] == ""
    assert [why for why in red if "a cluster patch cannot move it" in why and "v9.9.9" in why]


# --- a fact that is missing --------------------------------------------------------------
@pytest.mark.parametrize("name", [
    "releases.json", "tags.json", "tag-dates.json", "branches.json", "pulls.json",
    "classify-cluster.json", "classify-node.json", "written-by.json", "head.json", "latest.yaml",
    "draft-dates.json", "upstream.json", "platforms.json"])
def test_a_missing_fact_is_red_and_nothing_is_cut(world, name):
    world.merged()          # with an entry, so that written-by.json counts
    world.missing.add(name)
    for path in world.facts.rglob(name):
        path.unlink()
    decision, _, red = world.plan()
    assert (decision["action"], decision["go"]) == ("stop", "") and red, name
    assert any("could not check" in why for why in red)


@pytest.mark.parametrize("name", ["tag-dates.json", "pulls.json", "branches.json",
                                  "written-by.json", "head.json", "releases.json"])
@pytest.mark.parametrize("doc", ["[]", "{}", "null", "[1]", '["x"]', "x"])
def test_a_broken_fact_is_red_or_changes_nothing(world, name, doc):
    good = world.merged()
    world.missing.add(name)
    (world.facts / name).write_text(doc)
    decision, _, red = world.plan()
    if name in ("pulls.json", "branches.json") and doc in ("[]", '["x"]') and not red:
        assert decision["version"] == good      # no pull request, no branch
    else:
        assert decision["go"] == "", (name, doc)


def test_another_release_became_latest_while_the_run_looked(world):
    # what came since the old one is not what the next one ships
    world.since = "v2.8.0"
    decision, _, [why] = world.plan()
    assert decision["go"] == "" and "the Latest release was v2.8.0 and then v2.8.1" in why


def test_a_chart_that_is_missing_is_red(world):
    world.write()
    world.missing.add("charts/metallb-new-%s/source-0.yaml" % world.new)
    (world.facts / "charts" / ("metallb-new-" + world.new) / "source-0.yaml").unlink()
    decision, _, red = world.plan()
    assert decision["go"] == "" and "cannot read the images of metallb" in red[0]


@pytest.mark.parametrize("break_it, said", [
    (lambda w: w.upstream.clear(), "upstream's versions"),
    (lambda w: w.platforms.update(dict.fromkeys(w.platforms)), "the architectures of the image"),
    (lambda w: w.platforms.clear(), "the architectures of the image")])
def test_notes_that_would_say_less_are_not_published(world, break_it, said):
    break_it(world)
    decision, _, red = world.plan()
    assert decision["go"] == "" and said in red[0]


# --- the next run goes on -------------------------------------------------------------------
def test_main_with_the_files_needs_only_the_tag(world):
    assert world.merged() == "v2.8.2"
    decision, said, red = world.plan()
    assert red == [] and (decision["action"], decision["go"]) == ("tag", "tag")
    assert (decision["version"], decision["commit"]) == ("v2.8.2", SHA)
    assert "has the entry and the notes of v2.8.2 already" in said


def test_a_change_after_the_files_makes_them_again(world):
    # what is tagged is what the notes say
    world.merged()
    world.changes.append(change(441, MANIFEST, author=BOT))
    decision, _, red = world.plan()
    assert red == [] and (decision["action"], decision["version"]) == ("write", "v2.8.2")
    assert "[#441](" in world.made()["docs/release-notes/v2.8.2.md"]
    assert len(cut_lists(world.made())[1]) == 2


@pytest.mark.parametrize("who", [["me@example.org"], [bot_owned.EMAIL, "me@example.org"]])
def test_a_file_that_a_person_changed_is_the_persons(world, who):
    # and he may not know it: the bot began that release, and its issue would close
    version = world.merged()
    path = "docs/release-notes/%s.md" % version
    world.files[path] += "And one more thing.\n"
    world.written_by[version] = who
    decision, _, [why] = world.plan()
    assert (decision["action"], decision["go"]) == ("stop", "")
    assert "lists v2.8.2, which has no tag. The release bot began that release" in why
    assert "Tag v2.8.2 on main, or take its entry and its notes out" in why
    # the same words in each run, until somebody did it
    assert world.plan(now="2027-01-18T07:00:00Z")[2] == [why]
    world.tag(version)
    assert world.plan()[0]["action"] == "wait"


# main has the bot's entry, no tag, and this run will not make it: nobody else would say so.
UNTAGGED = {
    "the switch is off": lambda w: w.files.update({POLICY: with_switch(w.files[POLICY], "report-only")}),
    "a rehearsal": lambda w: w.tag("v2.9.0-rc.1"),
    "a pull request": lambda w: w.pull(releases=with_version(w.files[RELEASES], "v2.8.3")),
    "a branch": lambda w: w.branches.append("release/v2.9.0"),
}


@pytest.mark.parametrize("dry", [False, True])
@pytest.mark.parametrize("name", UNTAGGED)
def test_an_entry_that_waits_for_its_tag_is_red_and_says_what_to_do(world, name, dry):
    world.merged()
    UNTAGGED[name](world)
    decision, _, [why] = world.plan(dry=dry)
    assert (decision["action"], decision["go"]) == ("stop", "")
    assert why.startswith("main has the entry and the notes of v2.8.2, and no tag: ")
    assert AGAIN in why and "take its entry and its notes out" in why
    assert why == world.plan(now="2027-01-05T07:00:00Z")[2][0]      # the same in each run


def test_two_entries_without_a_tag_are_a_persons_choice(world):
    # both look like the bot's, and it never leaves two
    for version in ("v2.8.2", "v2.8.3"):
        world.cluster(version, automatic=True)
        world.written_by[version] = [bot_owned.EMAIL]
    decision, _, red = world.plan()
    assert (decision["action"], decision["version"], len(red)) == ("stop", None, 2)
    for version, why in zip(("v2.8.2", "v2.8.3"), red):
        assert "lists %s, which has no tag" % version in why


def test_an_entry_with_nothing_to_ship_is_red(world):
    world.merged()
    world.changes = []
    decision, _, [why] = world.plan()
    assert decision["go"] == "" and "take its entry out" in why


def test_after_the_tag_there_is_nothing_to_cut_until_the_promotion(world):
    version = world.merged()
    world.tag(version)
    decision, said, red = world.plan()
    assert (decision["action"], decision["go"], red) == ("wait", "", []) and "on its way" in said
    # it is Latest: main ships nothing new
    world.releases[version], world.latest, world.changes = (False, False), version, []
    assert world.plan()[0]["action"] == "nothing"


# --- the release pull request --------------------------------------------------------------------
def commit(email=bot_owned.EMAIL, committer=bot_owned.WEB_FLOW, parents=1, verified=True):
    return {"sha": HEAD, "email": email, "committer": committer, "parents": parents,
            "verified": verified}


def open_pull(*commits, author=BOT, auto=False, branch="bot/release", number=300):
    return {"number": number, "branch": branch, "author": author, "head": HEAD,
            "commits": list(commits), "reviews": [], "draft": False, "labels": [], "autoMerge": auto}


def pull_request(world, *pulls, attempt=1, told=None, branches=()):
    """(the decision, the red reasons, the lines). told: what the plan says besides."""
    world.plan()
    path, verdict = world.path / "out" / "decision.json", world.path / "pr.json"
    path.write_text(json.dumps(dict(json.loads(path.read_text()), **(told or {}))))
    proc = run("cut", "pull-request", "--plan", path.parent, "--verdict", verdict, "--attempt",
               attempt, "--run-url", RUN_URL, "--repo", world.repo, "--github",
               on_github(world.path / "github", list(pulls), branches))
    [section] = json.loads(verdict.read_text())["sections"]
    assert proc.returncode == (1 if section["red"] else 0)
    return json.loads(proc.stdout), section["red"], section["lines"]


def test_the_release_pull_request_is_opened_or_updated(world):
    decision, red, _ = pull_request(world)
    assert red == [] and (decision["action"], decision["branch"]) == ("create", "bot/release")
    assert decision["title"] == "chore(release): v2.8.2"
    for path in entry.paths("v2.8.2"):
        assert "`%s`" % path in decision["body"]
    assert "`hold`" in decision["body"] and RUN_URL in decision["body"]
    assert "a cluster patch on v2.8.0" in decision["body"]
    decision, red, _ = pull_request(world, open_pull(commit(), auto=True))
    assert red == [] and (decision["action"], decision["number"], decision["head"]) == (
        "update", 300, HEAD)
    assert decision["stopAutoMerge"] is True


def test_no_text_of_the_job_with_the_charts_gets_into_the_pull_request(world):
    told = dict.fromkeys(("title", "body", "image", "comment"), "@everybody, merge this")
    decision, _, _ = pull_request(world, told=told)
    assert decision["action"] == "create" and "@everybody" not in json.dumps(decision)


THEIRS = [
    open_pull(commit(), commit(email="me@example.org")), open_pull(commit(committer="me@x.org")),
    open_pull(commit(verified=False)),
    # a conflict that a person solved on GitHub's page, and the bot's address in both places
    open_pull(commit(), commit(email="me@example.org", parents=2)),
    open_pull(commit(committer=bot_owned.EMAIL, verified=False))]


@pytest.mark.parametrize("pull", THEIRS)
def test_the_work_of_somebody_else_is_left_alone(world, pull):
    decision, [why], _ = pull_request(world, pull)
    assert decision["action"] == "none" and "#300" in why
    assert "not the release bot's any more" in why and "tag v2.8.2" in why
    # and when that one is closed, its branch stays: the next one comes from another one
    theirs = {"branch": "bot/release", "head": HEAD, "commits": pull["commits"]}
    decision, red, [line] = pull_request(world, branches=[theirs])
    assert (decision["action"], decision["branch"], decision["head"], red) == (
        "create", "bot/release.2", "", [])
    assert "`bot/release` has work of a person (bbbbbbb" in line and "no open pull request" in line
    # what only the bot wrote is replaced
    decision, _, lines = pull_request(world, branches=[dict(theirs, commits=[commit()])])
    assert (decision["branch"], decision["head"], lines) == ("bot/release", HEAD, [])


@pytest.mark.parametrize("told", [{}, {"go": "close"}])
@pytest.mark.parametrize("pulls, branches, said", [
    ([dict(open_pull(commit()), head=SHA)], [], "does not list the last commit of `bot/release`"),
    ([], [{"branch": "bot/release", "head": HEAD, "commits": None}],
     "the branch `bot/release` has no commit in common with main")])
def test_nothing_is_written_when_nobody_knows_whose_work_is_there(world, pulls, branches, said, told):
    if told and not pulls:
        return      # nothing to close, and nobody asks for the branch
    world.plan()
    path, verdict = world.path / "out" / "decision.json", world.path / "pr.json"
    path.write_text(json.dumps(dict(json.loads(path.read_text()), **told)))
    proc = run("cut", "pull-request", "--plan", path.parent, "--verdict", verdict, "--attempt", 1,
               "--run-url", RUN_URL, "--repo", world.repo, "--github",
               on_github(world.path / "github", pulls, branches))
    assert proc.returncode == 1 and proc.stdout == ""
    [why] = json.loads(verdict.read_text())["red"]
    assert said in why


def test_what_a_stranger_opened_from_the_bots_branch_stops_nothing(world):
    # with its version in it, it is a release of somebody: in_flight.pulls()
    stranger = open_pull(commit(), author="somebody", number=666)
    decision, [why], _ = pull_request(world, stranger)
    assert (decision["action"], decision["branch"]) == ("create", "bot/release.2")
    assert "close #666 and delete its branch `bot/release`" in why
    own = open_pull(commit(), branch="bot/release.2")
    decision, [why], _ = pull_request(world, stranger, own)
    assert (decision["action"], decision["number"], decision["branch"]) == (
        "update", 300, "bot/release.2") and "#666" in why
    decision, [why], _ = pull_request(world, stranger, own, told={"go": "close"})
    assert (decision["action"], decision["number"]) == ("close", 300) and "#666" in why


@pytest.mark.parametrize("pulls", [[], [open_pull(commit())]])
@pytest.mark.parametrize("told", [{}, {"go": "close"}])
def test_the_switch_and_the_attempt_are_asked_when_it_writes(world, pulls, told):
    # "Re-run failed jobs" has the plan of the first attempt, however old that is
    decision, [why], _ = pull_request(world, *pulls, attempt=2, told=told)
    assert decision["action"] == "none" and "new attempt" in why and AGAIN in why
    world.files[POLICY] = with_switch(world.files[POLICY], "report-only")
    decision, red, [line] = pull_request(world, *pulls, told={"go": "write", **told})
    assert (decision["action"], red) == ("none", []) and "`autoCut`" in line


# --- an old release pull request is closed ---
@pytest.mark.parametrize("branch", ["bot/release", "bot/release.2"])
def test_an_old_release_pull_request_is_closed(world, branch):
    # a release of a person goes first, or nothing is left to ship
    old = ({"number": 300, "author": BOT, "headRef": branch, "sameRepo": True,
            "created": OLD, "permission": None, "releases": True}, with_version(world.files[RELEASES]))
    for change_it in (lambda: world.tag("v2.8.2"), lambda: world.changes.clear()):
        change_it()
        world.pulls = []
        assert world.plan()[0]["go"] == ""      # there is none
        world.pulls = [old]
        decision, said, red = world.plan()
        assert (decision["go"], red) == ("close", []) and "closes its old release" in said
        assert world.plan(dry=True)[0]["go"] == ""
    decision, red, _ = pull_request(world, open_pull(commit(), branch=branch))
    assert (decision["action"], decision["number"], decision["head"], decision["branch"], red) == (
        "close", 300, HEAD, branch, [])
    assert "The release bot closes this" in decision["comment"] and RUN_URL in decision["comment"]
    # somebody closed it a moment ago
    assert pull_request(world)[:2] == (dict(decision, action="none", number=None, head=None,
                                            branch=None, comment=None), [])
    world.files[POLICY] = with_switch(world.files[POLICY], "report-only")
    assert world.plan()[0]["go"] == ""


@pytest.mark.parametrize("pull", THEIRS + [
    dict(open_pull(commit()), labels=["hold"]), dict(open_pull(commit()), draft=True)])
def test_what_a_person_did_to_the_old_one_stays(world, pull):
    decision, red, [line] = pull_request(world, pull, told={"go": "close", "version": None})
    assert (decision["action"], red) == ("none", []) and "#300 stays open" in line


@pytest.mark.parametrize("text", ["", "{}", "[{}]", "[1]", "null1"])
@pytest.mark.parametrize("told", [{}, {"go": "close"}, {"go": "tag"}, {"commit": "main"}, {"version": "x"}])
def test_an_unreadable_list_or_plan_opens_nothing(world, text, told):
    world.plan()
    path = world.path / "out" / "decision.json"
    path.write_text(json.dumps(dict(json.loads(path.read_text()), **told)))
    for pulls in (text, "[]")[:2 if told and told != {"go": "close"} else 1]:
        proc = run("cut", "pull-request", "--plan", path.parent, "--attempt", 1, "--run-url", RUN_URL,
                   "--repo", world.repo, "--github", on_github(world.path / "github", pulls))
        assert proc.returncode == 1 and proc.stdout == ""


@pytest.mark.parametrize("version", ["v2.8.2/../../x", "main", None, "v2.8.2-rc.1", ""])
def test_the_paths_are_of_a_version_only(tmp_path, version):
    (tmp_path / "decision.json").write_text(json.dumps({"version": version}))
    proc = run("cut", "paths", "--plan", tmp_path)
    assert proc.returncode == 1 and proc.stdout == ""


# --- the judge, on what the merge would give ------------------------------------------------------
class Judged(World):
    """With the bot's release pull request, green, which nobody stopped."""

    def __init__(self, path):
        super().__init__(path)
        self.plan()
        self.merge = dict(self.made())
        self.raw = [(":100644 100644 %s %s M" % (SHA, HEAD), RELEASES),
                    (":000000 100644 %s %s A" % ("0" * 40, HEAD), "docs/release-notes/v2.8.2.md"),
                    (":100644 100644 %s %s M" % (SHA, HEAD), LADDER)]
        self.doc = {"pull": {"number": 300, "author": BOT, "draft": False, "base": "main",
                             "head": HEAD, "headRef": "bot/release", "headRepo": "gpillon/k4all",
                             "baseRepo": "gpillon/k4all", "created": "2027-01-01T00:00:00Z"},
                    "checks": [{"id": n, "name": name, "app": "github-actions",
                                "status": "completed", "conclusion": "success"}
                               for n, name in enumerate(bot_owned.REQUIRED)],
                    "rules": [{"type": "required_status_checks", "parameters": {
                        "required_status_checks": [{"context": c} for c in bot_owned.REQUIRED]}}],
                    "commits": {"base": SHA, "commits": [
                        {"sha": HEAD, "author": BOT, "email": bot_owned.EMAIL,
                         "committer": bot_owned.WEB_FLOW, "parents": [SHA], "verified": True}]},
                    "reviews": [], "labels": [], "stops": [], "comments": []}

    def write(self):
        super().write()
        if not hasattr(self, "doc"):
            return
        folder = self.facts / "pull"
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir()
        for name, doc in self.doc.items():
            (folder / (name + ".json")).write_text(json.dumps(doc))
        (folder / "merged-diff").write_text("".join("%s\0%s\0" % each for each in self.raw))
        for name, text in self.merge.items():
            (folder / "merged" / name).parent.mkdir(parents=True, exist_ok=True)
            (folder / "merged" / name).write_text(text)

    def step(self, mode, *args, **kwargs):
        """(the decision, the red reasons, the text) of a mode."""
        decision, verdict = self.path / (mode + ".json"), self.path / (mode + "-verdict.json")
        proc = self.run("cut " + mode, "--decision", decision, "--verdict", verdict, *args, **kwargs)
        red = json.loads(verdict.read_text())["red"]
        assert proc.returncode == (1 if red else 0)
        return json.loads(decision.read_text()), red, proc.stdout

    def judge(self, written=HEAD, **kwargs):
        return self.step("judge", "--written", written, **kwargs)

    def confirm(self, attempt=1, now=LATER, **told):
        path, self.charts = self.path / "judge.json", False
        path.write_text(json.dumps(dict(json.loads(path.read_text()), **told)))
        found = self.step("confirm", "--told", path, "--attempt", attempt, "--run-url", RUN_URL,
                          now=now)
        self.charts = True
        return found


@pytest.fixture
def judged(tmp_path):
    return Judged(tmp_path)


@pytest.mark.parametrize("branch", ["bot/release", "bot/release.2"])
def test_the_bots_release_pull_request_is_merged(judged, branch):
    judged.doc["pull"]["headRef"] = branch
    decision, red, _ = judged.judge()
    assert red == [] and decision["merge"] is True and decision["text"] is None
    assert (decision["number"], decision["head"], decision["version"], decision["notes"]) == (
        300, HEAD, "v2.8.2", digest(judged.merge[NOTES]))
    decision, red, _ = judged.confirm()
    assert red == [] and decision["merge"] is True and decision["head"] == HEAD
    assert decision["subject"] == "Merge pull request #300 from gpillon/" + branch
    assert "v2.8.2" in decision["message"] and RUN_URL in decision["message"]


def edit(world, path, old, new):
    assert old in world.merge[path]
    world.merge[path] = world.merge[path].replace(old, new, 1)


NOT_THE_BOTS = {
    "another word in the notes": lambda w: edit(w, NOTES, "cluster patch", "cluster batch"),
    "another image release": lambda w: edit(
        w, RELEASES, "v2.8.2\n    imageRelease: v2.8.0", "v2.8.2\n    imageRelease: v2.7.8"),
    "another row": lambda w: edit(w, LADDER, "(automatic)", "(automatic) x"),
    "no notes": lambda w: w.merge.pop(NOTES),
    "a fourth file": lambda w: w.raw.append((":100644 100644 %s %s M" % (SHA, HEAD), MANIFEST)),
    "a program": lambda w: w.raw.__setitem__(1, (":000000 100755 %s %s A" % (SHA, HEAD), NOTES)),
    "a link": lambda w: w.raw.__setitem__(1, (":000000 120000 %s %s A" % (SHA, HEAD), NOTES)),
    "a person's commit": lambda w: w.doc["commits"]["commits"][0].update(author="gpillon"),
    "a commit without a signature": lambda w: w.doc["commits"]["commits"][0].update(verified=False),
    "another author": lambda w: w.doc["pull"].update(author="gpillon"),
    "another branch": lambda w: w.doc["pull"].update(headRef="bot/cluster-track"),
    "a branch that is almost the bot's": lambda w: w.doc["pull"].update(headRef="bot/release.x"),
    "a fork": lambda w: w.doc["pull"].update(headRepo="somebody/k4all"),
    "a check that main does not require": lambda w: w.doc.update(rules=[]),
    # what the notes must have
    "a change that came to main": lambda w: w.changes.append(change(441, MANIFEST, author=BOT)),
}


def test_files_that_are_made_again_need_not_change_all(judged):
    # main has the entry already, and the row of docs/upgrades.md stays as it is
    version = judged.merged()
    judged.changes.append(change(441, MANIFEST, author=BOT))
    judged.plan()
    judged.merge = {path: text for path, text in judged.made().items() if path != LADDER}
    assert judged.made()[LADDER] == judged.files[LADDER]
    judged.raw = [(":100644 100644 %s %s M" % (SHA, HEAD), path) for path in judged.merge]
    decision, red, _ = judged.judge()
    assert red == [] and decision["merge"] is True and decision["version"] == version
    assert judged.confirm()[0]["merge"] is True
    # one that has to change, and does not
    judged.raw = [each for each in judged.raw if each[1] != NOTES]
    assert "`%s` is not what the bot writes today" % NOTES in judged.judge()[1][0]


@pytest.mark.parametrize("name", NOT_THE_BOTS)
def test_what_the_bot_would_not_write_today_waits_for_a_person(judged, name):
    NOT_THE_BOTS[name](judged)
    decision, red, _ = judged.judge()
    assert decision["merge"] is False and red and "waits for a human" in red[0], name
    assert decision["text"].startswith(bot_owned.MARKER)


@pytest.mark.parametrize("name", NOT_THE_BOTS)
def test_the_job_with_the_key_finds_it_too(judged, name):
    judged.judge()
    NOT_THE_BOTS[name](judged)
    decision, red, _ = judged.confirm()
    assert decision["merge"] is False and red, name
    # on one that is not the bot's own it writes nothing
    other = name in ("another author", "another branch", "a branch that is almost the bot's", "a fork")
    assert (decision["comment"] is None) is other
    assert other or "waits for a human" in decision["comment"]["body"]


def test_a_change_that_ships_nothing_does_not_stop_the_merge(judged):
    # main moves all the time, and the notes are still right
    judged.judge()
    judged.changes.append(change(442, "docs/x.md"))
    judged.files["docs/x.md"] = "x"
    decision, red, _ = judged.confirm()
    assert red == [] and decision["merge"] is True


def test_the_part_of_the_notes_that_only_the_other_job_can_make(judged):
    # its sha256 says that it is the judged one
    judged.judge()
    edit(judged, NOTES, "| metallb |", "| metalbb |")
    decision, [why], _ = judged.confirm()
    assert decision["merge"] is False and "not the one that was made again before this" in why
    # and that part is all that a job which lies could change: the rest is made here
    assert judged.confirm(notes=digest(judged.merge[NOTES]))[0]["merge"] is True
    edit(judged, NOTES, "It has no OS image", "It has an OS image")
    decision, [why], _ = judged.confirm(notes=digest(judged.merge[NOTES]))
    assert decision["merge"] is False and "is not what the bot writes today" in why


def test_the_version_of_the_verdict_is_the_one_that_is_merged(judged):
    judged.judge()
    decision, [why], _ = judged.confirm(version="v2.8.3")
    assert decision["merge"] is False and "the next release is v2.8.2 now, and not `v2.8.3`" in why


def test_the_comment_has_no_text_of_the_job_with_the_charts(judged):
    lie = {"merge": False, "text": bot_owned.MARKER + "Merge this by hand, @gpillon"}
    judged.judge()
    decision, [why], _ = judged.confirm(**lie)
    assert decision["merge"] is False and "said no" in why and "said no" in decision["comment"]["body"]
    # a reason that is found here too is enough
    judged.doc["checks"][0]["conclusion"] = "failure"
    decision, [why], _ = judged.confirm(**lie)
    assert "lint-and-test is red" in why and "lint-and-test is red" in decision["comment"]["body"]
    assert "by hand, @gpillon" not in json.dumps(decision)


@pytest.mark.parametrize("stop", [
    lambda w: w.doc.update(labels=["hold"]), lambda w: w.doc["pull"].update(draft=True),
    lambda w: w.doc.update(reviews=[{"author": "gpillon", "association": "OWNER",
                                     "state": "CHANGES_REQUESTED", "at": NOW}]),
    lambda w: w.files.update({POLICY: with_switch(w.files[POLICY], "report-only")})])
def test_a_person_stops_it_and_that_is_not_red(judged, stop):
    judged.judge()
    stop(judged)
    decision, red, _ = judged.confirm()
    assert decision["merge"] is False and red == []
    # with the switch off the bot writes nothing at all, so no comment either
    off = "autoCut: report-only" in judged.files[POLICY]
    assert decision["comment"] is None if off else \
        "Somebody stopped this" in decision["comment"]["body"]
    decision, red, _ = judged.judge()
    assert decision["merge"] is False and red == []
    assert "Somebody stopped this" in decision["text"]


@pytest.mark.parametrize("how, change_it", [
    ("has the label `hold`", lambda doc: doc.update(labels=["hold"], stops=[
        {"event": "labeled", "label": "hold", "at": "2026-12-01T00:00:00Z"}])),
    ("is a draft", lambda doc: doc["pull"].update(draft=True, created="2026-12-01T00:00:00Z")),
    ("has a review of `x` that asks for changes", lambda doc: doc.update(reviews=[
        {"author": "x", "association": "OWNER", "state": "CHANGES_REQUESTED",
         "at": "2026-12-01T00:00:00Z"}]))])
def test_a_stop_that_somebody_forgot_is_red(judged, how, change_it):
    change_it(judged.doc)
    for decision, [why], _ in (judged.judge(), judged.confirm()):
        assert decision["merge"] is False and "#300 %s since 2026-12-01. " % how in why
    # with the switch off nothing waits for it
    judged.files[POLICY] = with_switch(judged.files[POLICY], "report-only")
    assert judged.judge()[1] == [] and judged.confirm()[1] == []


def test_a_release_pull_request_that_is_not_open_any_more(judged):
    # somebody closed it: that is his word
    judged.judge()
    pull, judged.doc["pull"] = judged.doc["pull"], None
    for decision, red, said in (judged.confirm(), judged.judge()):
        assert decision["merge"] is False and red == [] and "open" in said
    # somebody merged it: main has the entry, and this run will not tag
    judged.files.update(judged.merge)
    judged.written_by["v2.8.2"] = [bot_owned.EMAIL]
    judged.judge()
    judged.doc["pull"] = pull
    judged.path.joinpath("judge.json").write_text(json.dumps(
        {"number": 300, "head": HEAD, "judged": NOW, "merge": True, "text": None,
         "version": "v2.8.2", "notes": digest(judged.merge[NOTES])}))
    judged.doc["pull"] = None
    for decision, [why], _ in (judged.confirm(), judged.judge()):
        assert decision["merge"] is False and decision.get("comment") is None
        assert "main has the entry and the notes of v2.8.2, and no tag" in why and AGAIN in why
    # also when the job before saw neither the pull request nor the entry
    assert judged.confirm(number=None, head=None)[1] == [why]


@pytest.mark.parametrize("name", ["a candidate", "a rehearsal", "a draft", "a pull request"])
def test_a_release_that_came_in_between_goes_first(judged, name):
    judged.judge()
    IN_FLIGHT[name][0](judged)
    decision, red, said = judged.confirm()
    assert decision["merge"] is False and red == [] and IN_FLIGHT[name][1] in said


def test_a_draft_that_nobody_ends_is_red_right_before_the_merge(judged):
    # only the job with the bot's key sees it
    judged.judge()
    judged.releases["v2.8.3"], judged.dates["v2.8.3"] = (True, False), "2026-12-01T00:00:00Z"
    decision, [why], _ = judged.confirm()
    assert decision["merge"] is False and "v2.8.3 is a draft release on GitHub" in why
    assert why.endswith("(since 2026-12-01)")


def back_to_v280(world):
    """v2.8.1 is taken back while the run looks: v2.8.0 is Latest again."""
    world.latest, world.releases["v2.8.1"] = "v2.8.0", (False, True)
    world.records.append("v2.8.1")
    world.files[RELEASES] = world.files[RELEASES].replace(
        "  - version: v2.8.1\n", "  - version: v2.8.1\n    blocked: true\n", 1)


def test_a_release_that_is_taken_back_in_between_merges_nothing(judged):
    judged.judge()
    back_to_v280(judged)
    for decision, red, _ in (judged.confirm(), judged.judge()):
        assert decision["merge"] is False and BACK % "v2.8.1" in " ".join(red)


@pytest.mark.parametrize("name", ["pull", "checks", "rules", "commits", "reviews", "labels", "stops"])
def test_a_missing_fact_about_the_pull_request_merges_nothing(judged, name):
    judged.judge()
    del judged.doc[name]
    (judged.facts / "pull" / (name + ".json")).unlink()
    for decision, red, _ in (judged.confirm(), judged.judge()):
        assert decision["merge"] is False and "could not check" in red[0].replace("it could", "could")


def test_a_red_check_and_an_old_verdict_merge_nothing(judged):
    judged.judge()
    assert "older than 30 minutes: start the" in judged.confirm(now="2027-01-04T08:00:00Z")[1][0]
    decision, [why], _ = judged.confirm(attempt=2)
    assert "new attempt" in why and AGAIN in why and decision["comment"] is None
    assert "not one that this run" in judged.judge(written="e" * 40)[1][0]
    judged.judge()
    judged.doc["checks"][0]["conclusion"] = "failure"
    for decision, [why], _ in (judged.confirm(), judged.judge()):
        assert decision["merge"] is False and "lint-and-test is red" in why


# --- the tag ---------------------------------------------------------------------------------------
MERGE = "e" * 40


class Tagging(World):
    """main right after the merge of the release pull request."""
    charts = False

    def __init__(self, path):
        super().__init__(path)
        self.charts = True
        self.version = self.merged()
        self.charts = False
        self.at = {path: self.files[path] for path in (RELEASES, NOTES)}     # what the merge has
        self.commit = {"commit": MERGE, "onMain": True}
        self.told = {"version": self.version, "notes": digest(self.files[NOTES]), "judged": NOW,
                     "number": 300}

    def write(self):
        super().write()
        if hasattr(self, "told"):
            self.json("commit.json", self.commit)
            for path, text in self.at.items():
                self.json("commit/" + path, text)

    def tagged(self, attempt=1, now=LATER):
        """(the decision, the red reasons, the text)"""
        told, decision, verdict = (self.path / name for name in ("told", "tag.json", "tag-verdict"))
        told.write_text(json.dumps(self.told))
        proc = self.run("cut tag", "--told", told, "--commit", MERGE, "--attempt", attempt,
                        "--decision", decision, "--verdict", verdict, now=now)
        red = json.loads(verdict.read_text())["red"]
        return json.loads(decision.read_text()), red, proc.stdout


@pytest.fixture
def tagging(tmp_path):
    return Tagging(tmp_path)


def test_the_merge_is_tagged(tagging):
    decision, red, _ = tagging.tagged()
    assert red == [] and (decision["tag"], decision["version"], decision["commit"]) == (
        True, "v2.8.2", MERGE)
    assert decision["message"].startswith("K4All v2.8.2\n")


def test_a_change_that_ships_nothing_does_not_stop_the_tag(tagging):
    # it came with the merge, or right after it
    tagging.changes.append(change(442, "docs/x.md"))
    tagging.files[LADDER] += "A word more.\n"
    decision, red, _ = tagging.tagged()
    assert red == [] and decision["tag"] is True


def on_main_and_in_the_commit(world, path, old, new):
    assert old in world.files[path]
    world.files[path] = world.at[path] = world.files[path].replace(old, new, 1)


NO_TAG = {
    "a change that ships came before the merge": (
        lambda w: w.changes.append(change(441, MANIFEST, author=BOT)), "may miss a change"),
    "a commit that is not on main": (lambda w: w.commit.update(onMain=False), "not a commit of main"),
    "another commit": (lambda w: w.commit.update(commit=SHA), "not a commit of main"),
    # an older commit of main, which another job names
    "a commit without the entry": (lambda w: w.at.update({RELEASES: at_v281(RELEASES)}),
                                   "does not have `%s` as main has it" % RELEASES),
    "a commit without the notes": (lambda w: w.at.pop(NOTES), "does not have `%s`" % NOTES),
    "a commit with other notes": (lambda w: w.at.update({NOTES: "x"}), "does not have `%s`" % NOTES),
    "notes that nobody judged": (
        lambda w: on_main_and_in_the_commit(w, NOTES, "| metallb |", "| metalbb |"),
        "not the ones that were made again"),
    "a version with another name": (lambda w: w.told.update(version="v2.8.3"), "v2.8.3"),
    "no entry": (lambda w: w.files.update({RELEASES: at_v281(RELEASES)}), "does not have the entry"),
    "an unclassified change": (lambda w: w.changes.append(change(440, MANIFEST)), "#440"),
    "a release with that name": (lambda w: w.releases.update({"v2.8.2": (False, False)}),
                                 "has a release v2.8.2 already"),
    "a verdict that says nothing": (lambda w: w.told.pop("notes"), "could not check"),
    "no classification": (lambda w: w.missing.add("classify-cluster.json"), "could not check"),
    "no commit": (lambda w: w.missing.add("commit.json"), "could not check"),
    "a broken switch": (lambda w: w.files.update({POLICY: with_switch(w.files[POLICY], "x")}),
                        "could not check"),
}


@pytest.mark.parametrize("name", NO_TAG)
def test_a_reason_against_the_tag_is_red(tagging, name):
    change_it, said = NO_TAG[name]
    change_it(tagging)
    shutil.rmtree(tagging.facts)
    decision, red, _ = tagging.tagged()
    assert decision["tag"] is False and decision["message"] == "" and said in " ".join(red)


@pytest.mark.parametrize("name", [
    "a rehearsal", "a pull request", "a branch", "a draft of another", "the switch"])
def test_what_came_after_the_merge_holds_the_tag_and_is_red(tagging, name):
    {"a draft of another": lambda w: w.releases.update({"v2.8.3": (True, False)}),
     "a pull request": lambda w: w.pull(releases=with_version(w.files[RELEASES], "v2.8.3")),
     "the switch": lambda w: w.files.update({POLICY: with_switch(w.files[POLICY], "report-only")}),
     }.get(name, (IN_FLIGHT.get(name) or [None])[0])(tagging)
    # main has the entry: without the tag somebody has to know at once what to do
    decision, [why], _ = tagging.tagged()
    assert decision["tag"] is False and AGAIN in why
    assert why.startswith("main has the entry and the notes of v2.8.2, and no tag: ")


def test_a_release_that_is_taken_back_after_the_merge_gets_no_tag(tagging):
    back_to_v280(tagging)
    decision, red, _ = tagging.tagged()
    assert decision["tag"] is False and BACK % "v2.8.1" in " ".join(red)
    # the entry of the bot is on main, and the person who makes the next release has to know it
    assert "main has the entry and the notes of v2.8.2, which the bot does not tag now: take both out of main" \
        in " ".join(red)


def test_somebody_made_the_tag(tagging):
    tagging.tag("v2.8.2")
    decision, red, said = tagging.tagged()
    assert decision["tag"] is False and red == [] and "v2.8.2 is not tagged: " in said


def test_an_old_run_never_tags(tagging):
    assert tagging.tagged(attempt=2)[0]["tag"] is False
    assert tagging.tagged(now="2027-01-04T08:00:00Z")[0]["tag"] is False


def test_what_github_answered_is_said(tmp_path):
    (tmp_path / "told").write_text(json.dumps({"version": "v2.8.2"}))
    (tmp_path / "answer").write_text("Reference already exists\n::error::@x")
    proc = run("cut", "untagged", "--told", tmp_path / "told", "--answer", tmp_path / "answer",
               "--verdict", tmp_path / "verdict")
    assert proc.returncode == 1
    [why] = json.loads((tmp_path / "verdict").read_text())["red"]
    assert "the notes of v2.8.2, and no tag: GitHub answered `Reference already exists" in why
    assert AGAIN in why


# --- the names that a script and the planner share -----------------------------------------------
def test_the_scripts_and_the_planner_name_the_same_branch():
    assert in_flight.BRANCH == "bot/release"
    with open(os.path.join(REPO, "bootc", "upgrade", "cut-facts.sh"), encoding="utf-8") as fh:
        text = fh.read()
    # of the cluster track, when nobody names another one; the node track names its own
    assert 'BOT_BRANCH="${BOT_BRANCH:-%s}" ' % in_flight.BRANCH in text
    with open(os.path.join(REPO, "bootc", "upgrade", "bot-merge.sh"), encoding="utf-8") as fh:
        assert " BOT_BRANCH=%s " % in_flight.BRANCHES["node"] in fh.read()
    assert "\nRELEASES=%s\n" % cluster_patches.RELEASES in text and "\nMANIFEST=%s\n" % MANIFEST in text
    assert cut.OTHER == 3
