"""The cluster track cuts a cluster patch (#257): release-planner.py in-flight, entry
and cut, on a main after v2.8.1. The run of the whole workflow, on a fake GitHub, is
in test_cluster_track_cut.py."""

import json
import os
import re

import pytest
import yaml

from conftest import REPO, ku
from planner import run
from release_planner import bot_owned, cluster_patches, cut, entry, in_flight
from release_planner.manifest_edit import EditError
from release_planner.policy import MANIFEST, POLICY, PolicyError, load_auto_cut
from release_planner.releases_edit import put_cluster_patch
from test_graph import missing_tag, rp
from test_release_planner_candidates import RECORD, RELEASES
from test_release_planner_classify import AREAS, BOT, change, fragment

LADDER = "docs/upgrades.md"
NOW, LATER = "2027-01-04T07:00:00Z", "2027-01-04T07:10:00Z"
SHA, HEAD, TREE = "a" * 40, "b" * 40, "c" * 40
RUN_URL = "https://github.com/gpillon/k4all/actions/runs/7"


def at_v281(path):
    text = rp.git_show("refs/tags/v2.8.1", path)
    if text is None:
        missing_tag("v2.8.1")
    return text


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
        self.pulls, self.branches = [], ["main", "bot/cluster-track", "test/v2.8.1"]
        self.changes = [change(431, MANIFEST, author=BOT)]
        self.before = []        # since the last image, and in the Latest release
        self.written_by, self.missing = {}, set()
        self.dates = {"branch-dates.json": {}, "listed-since.json": {}}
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

    def tag(self, version, when="2027-01-02T00:00:00Z", published=False, draft=False):
        self.tags[version] = when
        if published:
            self.releases[version] = (draft, True)
        return self

    def pull(self, number=500, head="fix/x", author="gpillon", same=True, releases=None,
             created="2027-01-02T00:00:00Z"):
        """An open pull request. releases: its releases.yaml, when it changes that."""
        self.pulls.append(({"number": number, "author": author, "headRef": head, "sameRepo": same,
                            "created": created, "releases": releases is not None}, releases))
        return self

    # --- the facts ---
    def json(self, name, doc):
        if name not in self.missing:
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
        self.json("classify-cluster.json", {"since": self.latest, "changes": self.changes})
        self.json("classify-node.json", {"since": "v2.8.0",
                                         "changes": self.before + self.changes})
        self.json("classify-pre-reboot.json", {"since": "v2.8.0", "changed": False, "changes": []})
        self.json("written-by.json", self.written_by)
        for name, dates in self.dates.items():
            self.json(name, dates)
        self.json("head.json", {"commit": SHA, "tree": TREE})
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
        proc = self.run("cut plan", "--dry-run", str(dry).lower(), "--run-url", RUN_URL,
                        "--output", out, "--verdict", verdict, **kwargs)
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
    assert (decision["commit"], decision["tree"], decision["judged"]) == (SHA, TREE, NOW)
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
    "an entry marked as the bot's": (lambda w: w.cluster("v2.8.2", automatic=True),
                                     "lists v2.8.2, which has no tag"),
    "a pull request": (lambda w: w.pull(releases=with_version(w.files[RELEASES])),
                       "#500 is an open release pull request (it lists v2.8.2)"),
    "one of a fork": (lambda w: w.pull(releases=with_version(w.files[RELEASES]), same=False),
                      "#500 is an open release pull request"),
    "one of a release branch": (lambda w: w.pull(head="release/v2.8.2"), "its branch is `release/v2.8.2`"),
    "one with a broken file": (lambda w: w.pull(releases="{"), "cannot be read"),
    "somebody else's on the bot's branch": (
        lambda w: w.pull(head="bot/release", releases=with_version(w.files[RELEASES])), "#500 is"),
    "a fork's branch with that name": (
        lambda w: w.pull(head="bot/release", author=BOT, same=False,
                         releases=with_version(w.files[RELEASES])), "#500 is"),
    "a branch": (lambda w: w.branches.append("release/v2.8.2"), "the branch `release/v2.8.2` is there"),
    "another branch": (lambda w: w.branches.append("release-next"), "the branch `release-next`"),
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
    "a branch": "2026-11-05T00:00:00Z", "an entry": "2026-11-06T00:00:00Z",
    "a draft": None,        # GitHub gives no date that is surely the one of the draft
}


@pytest.mark.parametrize("name", SINCE)
def test_the_run_leaves_the_reason_and_since_when(world, name):
    IN_FLIGHT[name][0](world)
    world.dates = {"branch-dates.json": {"release/v2.8.2": SINCE["a branch"]},
                   "listed-since.json": {"v2.8.2": SINCE["an entry"]}}
    decision, said, _ = world.plan()
    [found] = decision["waits"]
    assert IN_FLIGHT[name][1] in found["why"] and found["since"] == SINCE[name]
    day = SINCE[name] and "(since %s)" % SINCE[name][:10]
    for text in (said, world.in_flight()[1]):
        assert (day in text) if day else "(since" not in text


@pytest.mark.parametrize("doc", [None, "[]", "{}", "null", "x", '{"release/v2.8.2": 1, "v2.8.2": []}'])
def test_a_date_that_nobody_knows_changes_no_decision(world, doc):
    world.cluster("v2.8.2").branches.append("release/v2.8.2")
    world.dates = {} if doc is None else dict.fromkeys(world.dates, doc)
    decision, _, red = world.plan()
    assert (decision["action"], red) == ("wait", [])
    assert [each["since"] for each in decision["waits"]] == [None, None]


def test_nothing_waits_when_a_release_is_cut(world):
    assert world.plan()[0]["waits"] == []


NOT_IN_FLIGHT = {
    "nothing": lambda w: None,
    "a rehearsal of a release that is out": lambda w: w.tag("v2.8.1-rc.1"),
    "an exit patch": lambda w: w.tag("v2.7.9"),
    "a branch of a release that is out": lambda w: w.branches.append("release/v2.8.1"),
    "a pull request about something else": lambda w: w.pull(),
    "one that changes a comment there": lambda w: w.pull(releases="# x\n" + w.files[RELEASES]),
    "the bot's own": lambda w: w.pull(head="bot/release", author=BOT,
                                      releases=with_version(w.files[RELEASES])),
}


@pytest.mark.parametrize("name", NOT_IN_FLIGHT)
def test_what_is_no_release_in_flight(world, name):
    NOT_IN_FLIGHT[name](world)
    assert world.in_flight() == (0, "No release is being made. The Latest release is v2.8.1\n")
    assert world.plan()[0]["go"] == "write"


@pytest.mark.parametrize("change_it", [
    lambda w, when: w.tag("v2.8.2", when), lambda w, when: w.tag("v2.9.0-rc.1", when),
    lambda w, when: w.pull(head="release/v2.8.2", created=when)])
def test_one_that_hangs_needs_a_person(world, change_it):
    change_it(world, "2026-12-20T00:00:00Z")
    assert world.in_flight()[0] == 1
    decision, _, red = world.plan()
    assert decision["go"] == "" and len(red) == 1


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


def test_an_entry_without_a_tag_keeps_its_number_too(world):
    world.cluster("v2.8.2", blocked=True, takenOverBy="v2.8.3")
    # and nobody ever had it: a person takes it out, and then the number is free
    decision, _, [why] = world.plan()
    assert (decision["version"], decision["go"]) == ("v2.8.3", "")
    assert "v2.8.2 is listed before v2.8.3 and has no tag" in why and "A person has to take" in why


def test_a_node_patch_is_the_next_image_release(world):
    text = world.files[RELEASES]
    last = text[text.index("  - version: v2.8.0\n"):]
    world.files[RELEASES] = text + "\n" + last.replace("v2.8.0", "v2.8.2", 1).replace(
        "kind: minor", "kind: patch").replace("minFrom: v2.7.8", "minFrom: v2.8.0")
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
    "upstream.json", "platforms.json"])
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


def test_a_file_that_a_person_changed_is_the_persons(world):
    version = world.merged()
    path = "docs/release-notes/%s.md" % version
    world.files[path] += "And one more thing.\n"
    world.written_by[version] = ["me@example.org"]
    decision, said, red = world.plan()
    assert (decision["action"], decision["go"], red) == ("wait", "", [])
    assert "lists v2.8.2, which has no tag" in said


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
    return {"sha": "d" * 40, "email": email, "committer": committer, "parents": parents,
            "verified": verified}


def open_pull(*commits, author=BOT, auto=False):
    return {"number": 300, "author": author, "head": HEAD, "commits": list(commits), "reviews": [],
            "draft": False, "labels": [], "autoMerge": auto}


def pull_request(world, *pulls):
    world.plan()
    verdict = world.path / "pr.json"
    proc = run("cut", "pull-request", "--plan", world.path / "out", "--verdict", verdict,
               stdin=json.dumps(pulls))
    red = json.loads(verdict.read_text())["red"]
    assert proc.returncode == (1 if red else 0)
    return json.loads(proc.stdout), red


def test_the_release_pull_request_is_opened_or_updated(world):
    decision, red = pull_request(world)
    assert red == [] and (decision["action"], decision["branch"]) == ("create", "bot/release")
    assert decision["title"] == "chore(release): v2.8.2"
    for path in entry.paths("v2.8.2"):
        assert "`%s`" % path in decision["body"]
    assert "`hold`" in decision["body"] and RUN_URL in decision["body"]
    decision, red = pull_request(world, open_pull(commit(), auto=True))
    assert red == [] and (decision["action"], decision["number"], decision["head"]) == (
        "update", 300, HEAD)
    assert decision["stopAutoMerge"] is True


@pytest.mark.parametrize("pull", [
    open_pull(commit(), commit(email="me@example.org")), open_pull(commit(committer="me@x.org")),
    open_pull(commit(verified=False)), open_pull(commit(), author="gpillon")])
def test_the_work_of_somebody_else_is_left_alone(world, pull):
    decision, [why] = pull_request(world, pull)
    assert decision["action"] == "leave" and "#300" in why
    assert "not the release bot's any more" in why and "tag v2.8.2" in why


@pytest.mark.parametrize("stdin", ["", "{}", "[{}]", "[1]", "null1"])
def test_an_unreadable_list_opens_nothing(world, stdin):
    world.plan()
    proc = run("cut", "pull-request", "--plan", world.path / "out", stdin=stdin)
    if stdin != "{}":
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
                             "baseRepo": "gpillon/k4all"},
                    "checks": [{"id": n, "name": name, "app": "github-actions",
                                "status": "completed", "conclusion": "success"}
                               for n, name in enumerate(bot_owned.REQUIRED)],
                    "rules": [{"type": "required_status_checks", "parameters": {
                        "required_status_checks": [{"context": c} for c in bot_owned.REQUIRED]}}],
                    "commits": {"base": SHA, "commits": [
                        {"sha": HEAD, "author": BOT, "email": bot_owned.EMAIL,
                         "committer": bot_owned.WEB_FLOW, "parents": [SHA], "verified": True}]},
                    "reviews": [], "labels": [], "comments": [],
                    "merged": {"tree": TREE, "main": SHA}}

    def write(self):
        super().write()
        if not hasattr(self, "doc"):
            return
        folder = self.facts / "pull"
        folder.mkdir(exist_ok=True)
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

    def confirm(self, attempt=1, now=LATER):
        return self.step("confirm", "--told", self.path / "judge.json", "--attempt", attempt,
                         "--run-url", RUN_URL, now=now)


@pytest.fixture
def judged(tmp_path):
    return Judged(tmp_path)


def test_the_bots_release_pull_request_is_merged(judged):
    decision, red, _ = judged.judge()
    assert red == [] and decision["merge"] is True and decision["text"] is None
    assert (decision["number"], decision["head"], decision["version"], decision["tree"]) == (
        300, HEAD, "v2.8.2", TREE)
    decision, red, _ = judged.confirm()
    assert red == [] and decision["merge"] is True and decision["head"] == HEAD
    assert decision["subject"] == "Merge pull request #300 from gpillon/bot/release"
    assert "v2.8.2" in decision["message"] and RUN_URL in decision["message"]


def edit(world, path, old, new):
    assert old in world.merge[path]
    world.merge[path] = world.merge[path].replace(old, new, 1)


NOTES = "docs/release-notes/v2.8.2.md"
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
    "a fork": lambda w: w.doc["pull"].update(headRepo="somebody/k4all"),
    "a check that main does not require": lambda w: w.doc.update(rules=[]),
    "main moved while it looked": lambda w: w.doc["merged"].update(main=HEAD),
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


@pytest.mark.parametrize("name", [name for name in NOT_THE_BOTS if "notes" not in name])
def test_the_job_with_the_key_finds_it_too(judged, name):
    judged.judge()
    NOT_THE_BOTS[name](judged)
    if name == "a change that came to main":
        judged.doc["merged"]["tree"] = "d" * 40     # it has other lines
    decision, red, _ = judged.confirm()
    assert decision["merge"] is False and red, name


def test_other_notes_give_another_tree(judged):
    # the job with the key has no charts: the tree says that the notes are the judged ones
    judged.judge()
    judged.doc["merged"]["tree"] = "d" * 40
    decision, [why], _ = judged.confirm()
    assert decision["merge"] is False and "main changed while the run looked" in why


@pytest.mark.parametrize("stop", [
    lambda w: w.doc.update(labels=["hold"]), lambda w: w.doc["pull"].update(draft=True),
    lambda w: w.doc.update(reviews=[{"author": "gpillon", "association": "OWNER",
                                     "state": "CHANGES_REQUESTED"}]),
    lambda w: w.files.update({POLICY: with_switch(w.files[POLICY], "report-only")})])
def test_a_person_stops_it_and_that_is_not_red(judged, stop):
    judged.judge()
    stop(judged)
    for decision, red, _ in (judged.confirm(), judged.judge()):
        assert decision["merge"] is False and red == []
    assert "Somebody stopped this" in decision["text"]


@pytest.mark.parametrize("name", ["a candidate", "a rehearsal", "a draft", "a pull request"])
def test_a_release_that_came_in_between_goes_first(judged, name):
    judged.judge()
    IN_FLIGHT[name][0](judged)
    decision, red, said = judged.confirm()
    assert decision["merge"] is False and red == [] and IN_FLIGHT[name][1] in said


@pytest.mark.parametrize("name", ["pull", "checks", "rules", "commits", "reviews", "labels", "merged"])
def test_a_missing_fact_about_the_pull_request_merges_nothing(judged, name):
    judged.judge()
    del judged.doc[name]
    (judged.facts / "pull" / (name + ".json")).unlink()
    for decision, red, _ in (judged.confirm(), judged.judge()):
        assert decision["merge"] is False and "could not check" in red[0].replace("it could", "could")


def test_a_red_check_and_an_old_verdict_merge_nothing(judged):
    judged.judge()
    assert "older than 30 minutes" in judged.confirm(now="2027-01-04T08:00:00Z")[1][0]
    assert "new attempt" in judged.confirm(attempt=2)[1][0]
    assert "not one that this run" in judged.judge(written="e" * 40)[1][0]
    judged.judge()
    judged.doc["checks"][0]["conclusion"] = "failure"
    for decision, [why], _ in (judged.confirm(), judged.judge()):
        assert decision["merge"] is False and "lint-and-test is red" in why


# --- the tag ---------------------------------------------------------------------------------------
MERGE = "e" * 40


class Tagging(World):
    """main right after the merge of the release pull request."""

    def __init__(self, path):
        super().__init__(path)
        self.version = self.merged()
        self.commit = {"commit": MERGE, "tree": TREE, "onMain": True}
        self.told = {"version": self.version, "tree": TREE, "judged": NOW, "number": 300}

    def write(self):
        super().write()
        if hasattr(self, "told"):
            self.json("commit.json", self.commit)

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


NO_TAG = {
    "main moved before the merge": (lambda w: w.commit.update(tree=SHA), "may miss a change"),
    "a commit that is not on main": (lambda w: w.commit.update(onMain=False), "not a commit of main"),
    "another commit": (lambda w: w.commit.update(commit=SHA), "not a commit of main"),
    "a version with another name": (lambda w: w.told.update(version="v2.8.3"), "v2.8.3"),
    "no entry": (lambda w: w.files.update({RELEASES: at_v281(RELEASES)}), "does not have the entry"),
    "an unclassified change": (lambda w: w.changes.append(change(440, MANIFEST)), "#440"),
    "a release with that name": (lambda w: w.releases.update({"v2.8.2": (False, False)}),
                                 "has a release v2.8.2 already"),
    "a verdict that says nothing": (lambda w: w.told.pop("tree"), "could not check"),
    "no classification": (lambda w: w.missing.add("classify-cluster.json"), "could not check"),
    "no commit": (lambda w: w.missing.add("commit.json"), "could not check"),
    "a broken switch": (lambda w: w.files.update({POLICY: with_switch(w.files[POLICY], "x")}),
                        "could not check"),
}


@pytest.mark.parametrize("name", NO_TAG)
def test_a_reason_against_the_tag_is_red(tagging, name):
    change_it, said = NO_TAG[name]
    change_it(tagging)
    for gone in tagging.missing:
        (tagging.facts / gone).unlink(missing_ok=True)
    decision, red, _ = tagging.tagged()
    assert decision["tag"] is False and decision["message"] == "" and said in " ".join(red)


@pytest.mark.parametrize("name", [
    "a rehearsal", "a pull request", "a branch", "a draft of another", "the tag", "the switch"])
def test_what_came_after_the_merge_holds_the_tag(tagging, name):
    {"a draft of another": lambda w: w.releases.update({"v2.8.3": (True, False)}),
     "a pull request": lambda w: w.pull(releases=with_version(w.files[RELEASES], "v2.8.3")),
     "the tag": lambda w: w.tag("v2.8.2"),
     "the switch": lambda w: w.files.update({POLICY: with_switch(w.files[POLICY], "report-only")}),
     }.get(name, (IN_FLIGHT.get(name) or [None])[0])(tagging)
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
    assert "v2.8.2 is not tagged" in why and "`Reference already exists" in why


# --- the names that a script and the planner share -----------------------------------------------
def test_the_scripts_and_the_planner_name_the_same_branch():
    assert in_flight.BRANCH == "bot/release"
    with open(os.path.join(REPO, "bootc", "upgrade", "cut-facts.sh"), encoding="utf-8") as fh:
        text = fh.read()
    assert "BOT_BRANCH=%s " % in_flight.BRANCH in text
    assert "\nRELEASES=%s\n" % cluster_patches.RELEASES in text and "\nMANIFEST=%s\n" % MANIFEST in text
    assert cut.OTHER == 3
