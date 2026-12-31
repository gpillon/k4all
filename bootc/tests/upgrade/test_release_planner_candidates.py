"""One candidate at a time (#255): release-planner.py next-release, which says
whether a new release may be built while another one is on its way, and take-over,
which blocks the one that waits. What the promotion wants of a release that took
one over is in test_release_planner_promote.py.

The graph is the one of v2.8.1, the first cluster patch, with the releases that
come after it: v2.8.2 (a cluster patch), v2.8.3 (a node patch) and v2.9.0."""

import json
import os
import re
import subprocess

import pytest
import yaml

import test_shipped_tools as shipped
from conftest import REPO, ku
from planner import UPGRADE, run
from release_planner import candidates, cluster_patches
from test_graph import missing_tag, rp
from test_release_path import needs, step, workflow
from test_vm_test import vm_graph

RELEASES = "bootc/upgrade/releases.yaml"
MANIFEST = "bootc/overlay/usr/local/share/k4all-release.yaml"
NOTES = "    notes: >-\n      What it changes, with k4all-operator\n      v0.8.1.\n"
RECORD = "promotion-2026-12-31T073700Z.json"


def real_graph():
    """releases.yaml as v2.8.1 has it, as a text."""
    text = rp.git_show("refs/tags/v2.8.1", RELEASES)
    if text is None:
        missing_tag("v2.8.1")
    return text


class Main:
    """A tree with releases.yaml, and GitHub's side of it. v2.8.1 is Latest."""

    def __init__(self, path):
        self.path, self.text = path, real_graph()
        self.tags = re.findall(r"^  - version: (\S+)$", self.text, re.M)
        self.releases = {tag: (False, False) for tag in self.tags}     # {tag: (draft, prerelease)}
        self.latest, self.records = "v2.8.1", []
        self.older_stream = True        # Latest has the rules for a patch of an older stream
        self.operator = "v0.8.1"        # what the release manifest pins
        self.shipped = {}       # {pull request: the class in its fragment} since the last image
        self.for_people = ""    # more lines of each fragment

    def cluster(self, version, image="v2.8.0", **fields):
        """A cluster patch in releases.yaml, with no tag yet."""
        self.text = self.text.replace("\nreleases:\n", "  - version: %s\n    imageRelease: %s\n%s%s"
                                      "\nreleases:\n" % (version, image, lines(fields), NOTES))
        return self

    def node(self, version, kind="patch", min_from="v2.8.0", sync="true", **fields):
        self.text += (
            "\n  - version: %s\n    kind: %s\n    # why this minFrom\n    minFrom: %s\n"
            '    kubernetes: "1.36.8"\n    crio: "1.36"\n    fedora: 45\n    syncManifest: %s\n%s%s'
            % (version, kind, min_from, sync, lines(fields), NOTES))
        return self

    def minor(self, version, **fields):
        return self.node(version, "minor", **fields)

    def tag(self, version, published=True, draft=False):
        """Its tag, and with ``published`` its release, a candidate."""
        self.tags.append(version)
        if published:
            self.releases[version] = (draft, True)
        return self

    def edit(self, version, field, by):
        """A person blocks it, with both lines."""
        self.text = self.text.replace("  - version: %s\n" % version, "  - version: %s\n"
                                      "    blocked: true\n    %s: %s\n" % (version, field, by))
        return self

    def give_up(self, version, **fields):
        """A person moves its entry to `givenUp` (k4all#413)."""
        self.text = re.sub(r"\n?  - version: %s\n(    .*\n)+" % re.escape(version), "", self.text)
        if "\ngivenUp:\n" not in self.text:
            self.text = "\ngivenUp:\n" + self.text
        self.text = self.text.replace("\ngivenUp:\n", "\ngivenUp:\n  - version: %s\n    date: 2027-01-08\n"
                                      "    reason: It loses routes.\n%s" % (
                                          version, lines(dict({"wasLatest": "false"}, **fields))), 1)
        return self

    def write(self):
        facts, repo = self.path / "facts", self.path / "repo"
        os.makedirs(repo / "bootc" / "upgrade", exist_ok=True)
        (repo / RELEASES).write_text(self.text)
        (repo / MANIFEST).parent.mkdir(parents=True, exist_ok=True)
        (repo / MANIFEST).write_text(yaml.safe_dump({"spec": {"components": {
            "k4all-operator": {"version": self.operator}}}}))
        os.makedirs(facts, exist_ok=True)
        (facts / "tags.json").write_text(json.dumps(self.tags))
        (facts / "older-stream.json").write_text(json.dumps(
            {"latest": self.latest, "olderStream": self.older_stream}))
        (facts / "fragments.json").write_text(json.dumps({"latest": self.latest, "fragments": [
            {"path": "bootc/upgrade/changes/%d.yaml" % number, "text": "class: %s\npreReboot: false\n%s" % (its_class, self.for_people)}
            for number, its_class in self.shipped.items()]}))
        (facts / "releases.json").write_text(json.dumps([
            {"tagName": tag, "isDraft": draft, "isPrerelease": prerelease,
             "isLatest": tag == self.latest, "publishedAt": "2026-12-29T10:00:00Z"}
            for tag, (draft, prerelease) in self.releases.items()]))
        for tag, (_, prerelease) in self.releases.items():
            if prerelease:
                os.makedirs(facts / tag, exist_ok=True)
                (facts / tag / "release.json").write_text(json.dumps({"assets": [
                    {"name": RECORD, "state": "uploaded", "digest": "sha256:" + "f" * 64,
                     "created_at": "2026-12-31T07:37:09Z"}] if tag in self.records else []}))
        return facts, repo

    def build(self, version, write=True):
        """(whether its build goes on, the reasons)"""
        if write:
            self.write()
        proc = run("next-release", "--facts", self.path / "facts", "--repo", self.path / "repo",
                   "--tag", version)
        assert "Traceback" not in proc.stderr and proc.returncode in (0, 1), proc.stderr
        assert ("error: " in proc.stderr) is (proc.returncode == 1)
        return proc.returncode == 0, proc.stderr

    def pull(self):
        """(whether the check of the pull request is green, what it says)"""
        self.write()
        proc = run("next-release", "--facts", self.path / "facts", "--repo", self.path / "repo")
        assert "Traceback" not in proc.stderr and proc.returncode in (0, 1), proc.stderr
        assert ("error: " in proc.stderr) is (proc.returncode == 1)
        return proc.returncode == 0, proc.stdout if proc.returncode == 0 else proc.stderr

    def take_over(self, version, *failed):
        """(the exit code, what it says). The new releases.yaml is self.text."""
        _, repo = self.write()
        proc = run("take-over", version, "--facts", self.path / "facts", "--repo", repo,
                   *(arg for tag in failed for arg in ("--failed", tag)))
        assert "Traceback" not in proc.stderr, proc.stderr
        before, self.text = self.text, (repo / RELEASES).read_text()
        if proc.returncode:
            assert self.text == before
        return proc.returncode, proc.stdout + proc.stderr


def lines(fields):
    return "".join("    %s: %s\n" % (name, str(value).lower() if value is True else value)
                   for name, value in fields.items())


@pytest.fixture
def main(tmp_path):
    return Main(tmp_path)


def tagged(main, version):
    """The push of a tag, whose build has to say something."""
    return main.tag(version, published=False).build(version)


# --- a release while nothing waits ------------------------------------------------
def test_a_release_with_nothing_before_it_is_built(main):
    main.cluster("v2.8.2")
    assert main.pull() == (True, "v2.8.2 may be built\n")
    assert tagged(main, "v2.8.2") == (True, "")
    # and tested again after it is published
    main.tag("v2.8.2")
    assert main.build("v2.8.2")[0]


def test_one_that_was_promoted_is_not_in_the_way(main):
    main.cluster("v2.8.2").tag("v2.8.2").node("v2.8.3")
    main.latest = "v2.8.2"
    assert main.pull()[0] and tagged(main, "v2.8.3")[0]


@pytest.mark.parametrize("version", ["v2.8.2-rc.1", "v2.9.0-alpha", "v2.8"])
def test_a_rehearsal_waits_for_none(main, version):
    main.cluster("v2.8.2").tag("v2.8.2")
    assert tagged(main, version) == (True, "")


def test_an_exit_patch_waits_for_none(main):
    main.cluster("v2.8.2").tag("v2.8.2").node("v2.7.9", min_from="v2.7.8")
    assert tagged(main, "v2.7.9")[0]


# --- a second release that takes nothing over ------------------------------------------
@pytest.mark.parametrize("waits, new, version", [
    (lambda main: main.cluster("v2.8.2"), lambda main: main.cluster("v2.8.3"), "v2.8.3"),
    (lambda main: main.cluster("v2.8.2"), lambda main: main.node("v2.8.3"), "v2.8.3"),
    (lambda main: main.node("v2.8.2"), lambda main: main.node("v2.8.3"), "v2.8.3"),
    (lambda main: main.cluster("v2.8.2"), lambda main: main.minor("v2.9.0"), "v2.9.0"),
])
@pytest.mark.parametrize("published, state", [
    (True, "waits for its promotion"), (False, "is tagged and not published yet")])
def test_a_second_candidate_is_not_built(main, waits, new, version, published, state):
    waits(main).tag("v2.8.2", published)
    new(main)
    assert main.pull() == (False, (
        "error: v2.8.2 %s, and %s does not take it over: in this pull request set `blocked: true` "
        "and `takenOverBy: %s` on v2.8.2 (`fixedBy` in its place, if that one failed its tests), "
        "or merge this after v2.8.2 is Latest\n" % (state, version, version)))
    goes_on, said = tagged(main, version)
    assert not goes_on
    assert said == (
        "error: v2.8.2 %(state)s, and %(new)s does not take it over. Nothing is built. When v2.8.2 "
        "is Latest, re-run the failed jobs of this run. If %(new)s cannot wait: on main, set "
        "`blocked: true` and `takenOverBy: %(new)s` on v2.8.2 (`fixedBy` in its place, if that one "
        "failed its tests). Then delete the tag %(new)s, which published nothing, and tag again. "
        "See docs/releasing.md, \"One candidate at a time\"\n" % {"state": state, "new": version})
    with open(os.path.join(REPO, "docs", "releasing.md"), encoding="utf-8") as fh:
        assert "\n## One candidate at a time\n" in fh.read()


def test_a_draft_is_not_published_yet(main):
    main.cluster("v2.8.2").tag("v2.8.2", draft=True).cluster("v2.8.3")
    assert "v2.8.2 is tagged and not published yet" in main.pull()[1]


def test_a_published_release_can_be_tested_again_whatever_was_tagged_since(main):
    # "Re-run all jobs" of the candidate, while the build of v2.8.3 waits for it
    main.cluster("v2.8.2").tag("v2.8.2").tag("v2.8.3", published=False)
    assert main.build("v2.8.2")[0]
    del main.releases["v2.8.2"]
    assert not main.build("v2.8.2")[0]


def test_when_the_first_one_is_latest_the_same_run_goes_on(main):
    # the tag did not move: its releases.yaml is the one it was
    main.cluster("v2.8.2").tag("v2.8.2").node("v2.8.3")
    assert not tagged(main, "v2.8.3")[0]
    main.latest = "v2.8.2"
    assert main.build("v2.8.3")[0]


@pytest.mark.parametrize("waits", [
    lambda main: main.cluster("v2.8.2"), lambda main: main.node("v2.8.2"),
    lambda main: main.minor("v2.9.0")])
@pytest.mark.parametrize("field, by", [
    (None, None), ("takenOverBy", "v2.10.0"), ("fixedBy", "v2.10.0"), ("takenOverBy", "v2.11.0")])
def test_an_entry_that_never_had_a_tag_goes_out(main, waits, field, by):
    # nobody ever had it, so there is nothing to take over
    without = Main(main.path).minor("v2.10.0").text
    old = "v2.9.0" if "v2.9.0" in waits(main).text else "v2.8.2"
    main.minor("v2.10.0")
    if field:
        main.edit(old, field, by)
    out = "take the entry of %s out of releases.yaml, with its file in docs/release-notes" % old
    green, said = main.pull()
    assert not green and said == (
        "error: %s is listed before v2.10.0 and has no tag, so nobody ever had it: in this pull "
        "request %s, or merge this after %s is Latest\n" % (old, out, old) if field else
        # nobody blocked it: which of the two does the pull request bring?
        "error: releases.yaml prepares %s and v2.10.0, which have no tag, and only one release can "
        "be the next one: in this pull request take out each of these entries that it does not "
        "bring, with its file in docs/release-notes, or merge this after the older one is Latest\n"
        % old)
    before = main.text
    code, said = main.take_over("v2.10.0")
    assert code == 1 and out in said and main.text == before
    goes_on, said = tagged(main, "v2.10.0")
    assert not goes_on and "On main, " + out in said
    # its own tag would be the lower one now
    assert "re-run" not in said
    main.text = without
    assert main.build("v2.10.0")[0]


def test_a_tag_that_main_does_not_list_is_in_the_way(main):
    main.tag("v2.8.2").node("v2.8.3")
    assert "releases.yaml does not list it" in main.pull()[1]


def test_a_cluster_patch_cannot_take_over_a_release_with_an_image(main):
    main.node("v2.8.2").tag("v2.8.2").cluster("v2.8.3")
    green, said = main.pull()
    assert not green and "a cluster patch has no image" in said and "takenOverBy" not in said
    # when that one failed, nobody wants its content: classify looks at what is on main
    assert "`fixedBy: v2.8.3` on v2.8.2, if that one failed its tests" in said
    main.edit("v2.8.2", "fixedBy", "v2.8.3")
    assert main.pull()[0]


@pytest.mark.parametrize("taker, field, green", [
    ("v2.8.3", "takenOverBy", False), ("v2.8.3", "fixedBy", True)])
def test_and_the_two_lines_do_not_let_it(main, taker, field, green):
    main.node("v2.8.2").tag("v2.8.2").cluster(taker).edit("v2.8.2", field, taker)
    goes_on, said = tagged(main, taker)
    assert goes_on is green
    assert green or ("v2.8.3 cannot take over v2.8.2: a cluster patch has no image" in said
                     and "syncManifest" not in said)


@pytest.mark.parametrize("waits", [lambda main: main.cluster("v2.8.2"),
                                   lambda main: main.node("v2.8.2")])
def test_a_release_that_syncs_nothing_cannot_take_over_one_that_does(main, waits):
    # as v2.5.0 and v2.6.0: a cluster that hops to it would not get what it took over
    waits(main).tag("v2.8.2").minor("v2.9.0", sync="false")
    green, said = main.pull()
    assert not green and "It cannot: it does not sync its manifest: in this pull request" in said
    assert "`takenOverBy" not in said and "or merge this after v2.8.2 is Latest" in said
    main.edit("v2.8.2", "takenOverBy", "v2.9.0")
    green, said = main.pull()
    assert not green and "v2.9.0 cannot take over v2.8.2: it does not sync its manifest" in said
    assert "let a node patch take v2.8.2 over" in said
    main.text = main.text.replace("takenOverBy", "fixedBy")     # nobody has to get it
    assert main.pull()[0]


def test_what_synced_nothing_can_go_out_in_a_release_that_does_not_either(main):
    main.node("v2.8.2", sync="false").tag("v2.8.2").node("v2.8.3", sync="false")
    main.edit("v2.8.2", "takenOverBy", "v2.8.3")
    assert main.pull()[0]


# --- a lower number ----------------------------------------------------------------------
@pytest.mark.parametrize("given_up", [False, True])
def test_a_release_below_one_that_is_published_is_not_built(main, given_up):
    # v2.9.0 waits, or failed: after its number no lower one becomes Latest
    main.minor("v2.9.0").tag("v2.9.0").node("v2.8.3")
    if given_up:
        main.edit("v2.9.0", "fixedBy", "v2.10.0")
    assert main.pull() == (False, (
        "error: v2.9.0 is published already and is higher than v2.8.3, so v2.8.3 would never become "
        "Latest (ADR-0010): in this pull request give this release a number above v2.9.0\n"))
    goes_on, said = tagged(main, "v2.8.3")
    assert not goes_on and "Nothing is built. On main, give this release a number" in said
    assert "re-run" not in said
    assert "delete the tag v2.8.3" in said


def test_below_one_that_published_nothing_the_other_tag_goes(main):
    # the build of v2.9.0 failed, and the fix of the hop into it belongs in v2.8.4
    main.minor("v2.9.0").tag("v2.9.0", published=False).node("v2.8.4")
    assert main.pull() == (False, (
        "error: v2.9.0 is tagged already, is higher than v2.8.4, and has no release, and only one of "
        "the two can be built: if the build of v2.9.0 does not run any more, delete that tag, which "
        "published nothing, then re-run this check\n"))
    main.tags.remove("v2.9.0")
    # and its entry is one without a tag then
    green, said = main.pull()
    assert not green and said.startswith("error: releases.yaml prepares v2.8.4 and v2.9.0, which")
    main.text = Main(main.path).node("v2.8.4").text
    assert main.pull()[0]


@pytest.mark.parametrize("later", [
    lambda main: main.minor("v2.9.0"), lambda main: main.cluster("v2.8.5"),
    lambda main: main.node("v2.8.5"), lambda main: main.minor("v2.9.0").edit(
        "v2.9.0", "fixedBy", "v2.10.0")])
def test_a_newer_entry_that_is_not_published_goes_out(main, later):
    # the build of v2.9.0 failed, its tag is gone, and v2.8.4 is urgent: the graph of
    # v2.8.4 would offer v2.9.0 to the nodes
    without = Main(main.path).node("v2.8.4").text
    new = "v2.9.0" if "v2.9.0" in later(main).text else "v2.8.5"
    main.node("v2.8.4")
    out = ("releases.yaml lists %s, which is newer than v2.8.4 and is not published%%s take the entry "
           "of %s out of releases.yaml, with its file in docs/release-notes" % (new, new))
    before = main.text
    code, said = main.take_over("v2.8.4")
    assert code == 1 and out % ": in this pull request" in said and main.text == before
    assert "entry of v2.8.4" not in said
    goes_on, said = tagged(main, "v2.8.4")
    assert not goes_on and out % ". Nothing is built. On main," in said and "is Latest" not in said
    main.text = without
    assert main.build("v2.8.4")[0]


def test_what_stands_in_the_way_of_both_is_named_too(main):
    main.cluster("v2.8.2").tag("v2.8.2").node("v2.8.3").minor("v2.9.0")
    said = main.pull()[1].splitlines()
    assert [line.split(" ")[1] for line in said] == ["releases.yaml", "v2.8.2", "v2.8.2"]
    assert "takenOverBy: v2.8.3" in said[1] and "takenOverBy: v2.9.0" in said[2]


def test_two_builds_that_wait_for_each_other_name_one_way_out(main):
    # v2.8.3 stopped, because v2.8.2 was there first. Then the build of v2.8.2
    # has to start again, before it published anything
    of_the_first = main.cluster("v2.8.2").tag("v2.8.2", published=False).text
    main.cluster("v2.8.3")
    goes_on, first = tagged(main, "v2.8.3")
    main.text = of_the_first
    assert not goes_on and "When v2.8.2 is Latest, re-run the failed jobs of this run" in first
    goes_on, said = main.build("v2.8.2")
    assert not goes_on and "a number above" not in said and "delete the tag v2.8.2" not in said
    assert ("If the build of v2.8.3 does not run any more, delete that tag, which published nothing, "
            "then re-run the failed jobs of this run") in said
    main.tags.remove("v2.8.3")
    assert main.build("v2.8.2")[0]


def test_when_one_of_two_higher_ones_is_published_the_number_goes_up(main):
    main.minor("v2.9.0").tag("v2.9.0").tag("v2.9.1", published=False).node("v2.8.3")
    assert "give this release a number above v2.9.1" in main.pull()[1]


def test_a_commit_that_is_older_than_the_latest_release_is_not_built(main):
    # its graph would not list the release that the nodes run
    main.node("v2.8.3").latest = "v2.8.2"
    main.tag("v2.8.2")
    goes_on, said = tagged(main, "v2.8.3")
    assert not goes_on and ("releases.yaml does not list v2.8.2, the Latest release: this commit is "
                            "older than that one, or the entry is gone") in said
    assert "add the entry of v2.8.2" in said
    main.cluster("v2.8.2")
    assert main.build("v2.8.3")[0]


# --- a takeover ----------------------------------------------------------------------------
@pytest.mark.parametrize("make, new", [
    # v2.8.3, a node patch, takes the cluster patch v2.8.2 over
    (lambda main: main.cluster("v2.8.2").tag("v2.8.2").node("v2.8.3")
     .edit("v2.8.2", "takenOverBy", "v2.8.3"), "v2.8.3"),
    (lambda main: main.cluster("v2.8.2").tag("v2.8.2").minor("v2.9.0")
     .edit("v2.8.2", "takenOverBy", "v2.9.0"), "v2.9.0"),
    # one of its own class
    (lambda main: main.cluster("v2.8.2").tag("v2.8.2").cluster("v2.8.3")
     .edit("v2.8.2", "takenOverBy", "v2.8.3"), "v2.8.3"),
    (lambda main: main.node("v2.8.2").tag("v2.8.2").node("v2.8.3")
     .edit("v2.8.2", "takenOverBy", "v2.8.3"), "v2.8.3"),
    # one that is not published, and one that failed
    (lambda main: main.cluster("v2.8.2").tag("v2.8.2", published=False).node("v2.8.3")
     .edit("v2.8.2", "takenOverBy", "v2.8.3"), "v2.8.3"),
    (lambda main: main.cluster("v2.8.2").tag("v2.8.2").node("v2.8.3")
     .edit("v2.8.2", "fixedBy", "v2.8.3"), "v2.8.3"),
    # a line of them
    (lambda main: main.cluster("v2.8.2").tag("v2.8.2").node("v2.8.3").tag("v2.8.3")
     .node("v2.8.4").edit("v2.8.2", "takenOverBy", "v2.8.3").edit("v2.8.3", "takenOverBy", "v2.8.4"),
     "v2.8.4"),
    # both name the newest one
    (lambda main: main.cluster("v2.8.2").tag("v2.8.2").cluster("v2.8.3").tag("v2.8.3")
     .node("v2.8.4").edit("v2.8.2", "takenOverBy", "v2.8.4").edit("v2.8.3", "takenOverBy", "v2.8.4"),
     "v2.8.4"),
])
def test_a_release_that_takes_the_other_one_over_is_built(main, make, new):
    make(main)
    green, said = main.pull()
    assert green and "%s may be built. It " % new in said
    assert tagged(main, new) == (True, "")
    # "Re-run all jobs" of the published release
    main.tag(new)
    assert main.build(new) == (True, "")


def test_the_repair_of_one_that_had_taken_another_over_can_lose_a_fix(main):
    # the pins of v2.8.2 are free too, and it can have a security fix that did not fail
    main.cluster("v2.8.2").tag("v2.8.2").cluster("v2.8.3").tag("v2.8.3").node("v2.8.4")
    main.edit("v2.8.2", "takenOverBy", "v2.8.3").edit("v2.8.3", "fixedBy", "v2.8.4")
    by_hand = ("v2.8.2 went out in v2.8.3, which failed, and no test compares it with v2.8.4: check "
               "by hand that v2.8.4 loses no fix of v2.8.2")
    assert main.pull() == (True, "v2.8.4 may be built. It repairs v2.8.3\n\n%s\n" % by_hand)
    assert tagged(main, "v2.8.4") == (True, "warning: %s\n" % by_hand)
    # the one after that, too, when v2.8.4 does not become Latest
    main.tag("v2.8.4").node("v2.8.5").edit("v2.8.4", "takenOverBy", "v2.8.5")
    assert by_hand.replace("v2.8.4", "v2.8.5") in main.pull()[1]
    # and not when v2.8.4 is Latest: then somebody looked
    main.text = main.text.replace("    blocked: true\n    takenOverBy: v2.8.5\n", "")
    main.latest = "v2.8.4"
    green, said = main.pull()
    assert green and "by hand" not in said


def test_the_release_that_failed_first_is_the_one_that_is_named(main):
    # v2.8.3 had v2.8.2 in it, and v2.8.4 has only its repair
    for version, field, by in (("v2.8.2", "takenOverBy", "v2.8.3"), ("v2.8.3", "fixedBy", "v2.8.4"),
                               ("v2.8.4", "fixedBy", "v2.8.5")):
        main.cluster(version).tag(version).edit(version, field, by)
    (said,) = tagged(main.node("v2.8.5"), "v2.8.5")[1].splitlines()
    assert said.startswith("warning: v2.8.2 went out in v2.8.3, which failed, and no test")


def test_every_one_that_went_out_in_a_release_that_failed_is_named(main):
    for version, field, by in (("v2.8.2", "takenOverBy", "v2.8.3"), ("v2.8.3", "takenOverBy", "v2.8.4"),
                               ("v2.8.4", "fixedBy", "v2.8.5")):
        main.cluster(version).tag(version).edit(version, field, by)
    said = tagged(main.node("v2.8.5"), "v2.8.5")[1].splitlines()
    assert [line.partition(",")[0] for line in said] == [
        "warning: v2.8.2 went out in v2.8.4", "warning: v2.8.3 went out in v2.8.4"]


def given_up(main, waits, field="takenOverBy", sync="true"):
    """v2.9.0 took v2.8.2 over, and was given up. v2.10.0 follows."""
    waits(main).tag("v2.8.2").edit("v2.8.2", field, "v2.9.0")
    return main.tag("v2.9.0").give_up("v2.9.0").minor("v2.10.0", sync=sync)


@pytest.mark.parametrize("waits", [
    lambda main: main.cluster("v2.8.2"), lambda main: main.node("v2.8.2")])
def test_what_a_minor_took_over_before_it_was_given_up_is_taken_over_again(main, waits):
    given_up(main, waits)
    green, said = main.pull()
    # else nobody asks whether clusters get what is in it: see the next test
    assert not green and "v2.8.2 names v2.9.0 as the release that follows it, and not v2.10.0" in said
    assert "set `takenOverBy: v2.10.0` on v2.8.2" in said and "syncManifest" not in said
    # the bot does not correct what a person wrote
    before = main.text
    code, said = main.take_over("v2.10.0")
    assert code == 1 and "set `takenOverBy: v2.10.0` on v2.8.2" in said and main.text == before
    assert not tagged(main, "v2.10.0")[0]
    main.text = before.replace("takenOverBy: v2.9.0", "takenOverBy: v2.10.0")
    assert main.build("v2.10.0") == (True, "")


def test_and_not_by_a_minor_that_syncs_nothing(main):
    given_up(main, lambda main: main.cluster("v2.8.2"), sync="false")
    # no node patch can follow v2.9.0, and v2.8.2 does not become Latest any more
    way = "`syncManifest: true` on v2.10.0"
    said = main.pull()[1]
    assert "set `fixedBy: v2.10.0` on v2.8.2, if that one failed its tests, " in said
    assert "or `takenOverBy: v2.10.0` and " + way in said
    main.text = main.text.replace("takenOverBy: v2.9.0", "takenOverBy: v2.10.0")
    said = main.pull()[1]
    assert "it does not sync its manifest" in said and "when neither is possible, set " + way in said
    main.text = main.text.replace("syncManifest: false\n    notes: >-\n      What it changes,",
                                  "syncManifest: true\n    notes: >-\n      What it changes,")
    assert main.pull()[0]


@pytest.mark.parametrize("last", ["false", "true"])
def test_nor_through_a_release_in_the_middle(main, last):
    # v2.8.3 syncs nothing, so a cluster gets v2.8.2 from neither of the two
    main.cluster("v2.8.2").tag("v2.8.2").node("v2.8.3", sync="false").tag("v2.8.3")
    main.node("v2.8.4", sync=last)
    main.edit("v2.8.2", "takenOverBy", "v2.8.3").edit("v2.8.3", "takenOverBy", "v2.8.4")
    why = "v2.8.3 cannot take over v2.8.2: it does not sync its manifest"
    green, said = main.pull()
    assert not green and why in said
    goes_on, said = tagged(main, "v2.8.4")
    assert not goes_on and why in said


@pytest.mark.parametrize("gone, new, tag, named", [
    ("v2.9.0", "v2.10.0", True, ["v2.8.2", "v2.9.0"]),
    ("v2.8.3", "v2.8.4", False, ["releases.yaml", "v2.8.2"])])
def test_an_entry_that_has_to_go_and_the_line_that_names_it_are_named_together(
        main, gone, new, tag, named):
    main.cluster("v2.8.2").tag("v2.8.2").edit("v2.8.2", "takenOverBy", gone)
    main.node(gone, "minor" if tag else "patch")
    if tag:
        main.tag(gone)
    main.node(new, "minor" if tag else "patch")
    assert [line.split(" ")[1] for line in main.pull()[1].splitlines()] == named


def test_a_block_that_does_not_say_what_follows_is_not_enough(main):
    # did a cluster have v2.8.2, and is its content in v2.8.3 as it was?
    main.cluster("v2.8.2", blocked=True).tag("v2.8.2").node("v2.8.3")
    assert main.pull() == (False, (
        "error: v2.8.2 is blocked, and its entry does not say which release follows it: in this pull "
        "request set `takenOverBy: v2.8.3` on v2.8.2 (`fixedBy` in its place, if that one failed its "
        "tests)\n"))
    assert not tagged(main, "v2.8.3")[0]


def test_the_lines_that_a_stopped_build_asked_for_are_no_question_for_the_pull_request(main):
    main.cluster("v2.8.2").tag("v2.8.2").node("v2.8.3").tag("v2.8.3", published=False)
    said = "v2.8.3 is tagged already: the build of its tag answers\n"
    assert main.pull() == (True, said)
    main.edit("v2.8.2", "takenOverBy", "v2.8.3")
    assert main.pull() == (True, said)


def test_the_block_alone_is_a_pull_request_too(main):
    # "a pull request that does only this does not have to wait for the fix"
    main.cluster("v2.8.2", blocked=True).tag("v2.8.2")
    assert main.pull() == (True, "releases.yaml prepares no release\n")
    main.text = main.text.replace("    blocked: true\n", "    blocked: true\n    fixedBy: v2.8.3\n")
    assert main.pull()[0]


@pytest.mark.parametrize("fields, why", [
    ("    blocked: true\n    takenOverBy: v2.8.4\n", "v2.8.2 names v2.8.4 as the release that follows"),
    ("    blocked: true\n    takenOverBy: v2.8.3\n    fixedBy: v2.8.3\n", "has both"),
    ("    takenOverBy: v2.8.3\n", "v2.8.2 has `takenOverBy: v2.8.3`, and is not blocked"),
    ("    blocked: false\n    takenOverBy: v2.8.3\n", "does not take it over"),
    ("    blocked: true\n    takenOverBy: v2.8.1\n", "which is no newer release"),
    ("    blocked: true\n    takenOverBy: v2.8.2\n", "which is no newer release"),
    ("    blocked: true\n    fixedBy: the next one\n", "which is no newer release"),
    ("    blocked: true\n    fixedBy: 2.8\n", "which is no newer release"),
    ("    blocked: true\n    fixedBy: v2.8.3-rc.1\n", "which is no newer release"),
])
def test_two_lines_that_are_wrong_let_nothing_pass(main, fields, why):
    main.cluster("v2.8.2").tag("v2.8.2").node("v2.8.3")
    main.text = main.text.replace("  - version: v2.8.2\n", "  - version: v2.8.2\n" + fields)
    green, said = main.pull()
    assert not green and not tagged(main, "v2.8.3")[0]
    if "blocked: true" in fields:
        assert why in said
    else:
        assert "v2.8.3 does not take it over" in said


def test_every_reason_is_named_once(main):
    main.cluster("v2.8.2", blocked=True).tag("v2.8.2").cluster("v2.8.3").tag("v2.8.3").node("v2.8.4")
    goes_on, said = tagged(main, "v2.8.4")
    assert not goes_on
    assert [line.split(" ")[1] for line in said.splitlines()] == ["v2.8.2", "v2.8.3"]
    # v2.8.2 ends at v2.8.3, and only that one is in the way
    main = Main(main.path)
    main.cluster("v2.8.2").tag("v2.8.2").cluster("v2.8.3", blocked=True).tag("v2.8.3").node("v2.8.4")
    main.edit("v2.8.2", "takenOverBy", "v2.8.3")
    assert [line.split(" ")[1] for line in main.pull()[1].splitlines()] == ["v2.8.3"]


# --- a release that is blocked itself, or not listed ------------------------------------------
def test_a_blocked_release_is_not_built(main):
    main.node("v2.8.2", blocked=True)
    goes_on, said = tagged(main, "v2.8.2")
    assert not goes_on and "v2.8.2 is blocked. Nothing is built" in said


def test_a_release_that_its_own_tag_does_not_list_is_not_built(main):
    goes_on, said = tagged(main, "v2.8.2")
    assert not goes_on and "releases.yaml does not list v2.8.2" in said


# --- a release that was Latest before ------------------------------------------------------
@pytest.mark.parametrize("known_by", ["its record", "GitHub"])
def test_what_was_latest_before_is_blocked_without_a_name(main, known_by):
    # clusters can have it: nothing takes it over, and no version may go down from it
    main.cluster("v2.8.2").tag("v2.8.2").node("v2.8.3")
    if known_by == "GitHub":        # taken back a moment ago
        main.releases["v2.8.2"] = (False, False)
    else:
        main.records.append("v2.8.2")
    assert "v2.8.2 was Latest before, and is not blocked: in this pull request set `blocked: true` " \
        "on v2.8.2" in main.pull()[1]
    entry = "  - version: v2.8.2\n"
    main.text = main.text.replace(entry, entry + "    blocked: true\n")
    # its entry is still there, so the check of the pins (ADR-0010) compares them. Whether the
    # reason to take it back is gone, no check knows
    green, said = main.pull()
    look = "v2.8.2 was promoted before and is blocked: check by hand that v2.8.3 has the repair"
    assert green and look in said and "older than in" not in said
    for field in ("takenOverBy", "fixedBy"):
        plain, main.text = main.text, main.text.replace(entry, entry + "    %s: v2.8.3\n" % field)
        green, said = main.pull()
        assert not green and "leave only `blocked: true` on v2.8.2" in said
        main.text = plain


def test_the_build_says_what_only_a_person_knows_after_a_release_that_was_taken_back(main):
    # v2.8.4 can be older than the repair: it was prepared before, and main blocked the two since
    main.cluster("v2.8.2", blocked=True).tag("v2.8.2").cluster("v2.8.3", blocked=True).tag("v2.8.3")
    main.records += ["v2.8.2", "v2.8.3"]
    main.cluster("v2.8.4").tag("v2.8.4", published=False).write()
    assert main.build("v2.8.4") == (True, "".join(
        "warning: %s was promoted before and is blocked: check by hand that v2.8.4 has the repair\n" % old
        for old in ("v2.8.2", "v2.8.3")))
    # nothing is said any more after it
    main.tag("v2.8.4").latest = "v2.8.4"
    main.cluster("v2.8.5").tag("v2.8.5", published=False).write()
    assert main.build("v2.8.5") == (True, "")


def test_which_releases_were_taken_back_before_a_release():
    listed = {version: candidates.Entry("cluster", False, True, "%s is blocked" % version, None, None, None, None)
              for version in ("v2.8.2", "v2.8.3", "v2.8.10")}
    assert candidates.taken_back("v2.8.11", listed, {"v2.8.10", "v2.8.2", "v2.8.3"}) == [
        "v2.8.2", "v2.8.3", "v2.8.10"]
    assert candidates.taken_back("v2.8.3", listed, {"v2.8.10", "v2.8.2", "v2.8.3"}) == ["v2.8.2"]
    assert candidates.needs_a_person("v2.8.3", []) is None
    # its promotion stopped halfway, or nobody blocked it yet: main does not say that it is bad
    listed["v2.8.10"] = listed["v2.8.10"]._replace(why=None)
    assert candidates.compare_by_hand("v2.8.11", listed, {"v2.8.10"}) == [
        "v2.8.10 was promoted before: check by hand that v2.8.11 has the repair"]


# --- main blocks the release that is Latest ----------------------------------------------------
STILL_LATEST = "v2.8.1 is the Latest release, and main blocks it: check by hand that %s has the repair"


@pytest.fixture
def bad(main):
    """Nobody took v2.8.1 back, so the schedule promotes the next patch: only words can help."""
    main.text = main.text.replace("  - version: v2.8.1\n", "  - version: v2.8.1\n    blocked: true\n")
    return main


@pytest.mark.parametrize("make, version", [("cluster", "v2.8.2"), ("node", "v2.8.2"), ("minor", "v2.9.0")])
def test_the_release_after_a_blocked_latest_one_has_a_reminder(bad, make, version):
    getattr(bad, make)(version)
    green, said = bad.pull()
    assert green and "%s may be built" % version in said and said.count(STILL_LATEST % version) == 1
    # the build of its tag says it too, also when somebody runs it again
    for published in (False, True):
        bad.tag(version, published)
        assert bad.build(version) == (True, "warning: %s\n" % (STILL_LATEST % version))


def test_nothing_else_has_that_reminder(bad):
    # the release that is Latest itself, when its build runs again
    assert bad.build("v2.8.1") == (True, "")
    # an exit patch, for clusters of the stream before
    assert candidates.while_latest_is_blocked("v2.7.9", "v2.8.1", candidates.entries(
        yaml.safe_load(bad.text))[0]) == []
    # an older one is Latest again: that has the reminder of a release that was taken back
    bad.latest = "v2.8.0"
    bad.releases["v2.8.1"] = (False, True)
    bad.records.append("v2.8.1")
    green, said = bad.cluster("v2.8.2").pull()
    assert green and "v2.8.1 was promoted before and is blocked: check by hand" in said
    assert "is the Latest release" not in said
    # a newer one is Latest
    bad.tag("v2.8.2").latest = "v2.8.2"
    bad.cluster("v2.8.3").tag("v2.8.3", published=False).write()
    assert bad.build("v2.8.3") == (True, "")


def test_a_good_latest_release_asks_for_no_look(main):
    green, said = main.cluster("v2.8.2").pull()
    assert green and "by hand" not in said
    main.tag("v2.8.2", published=False).write()
    assert main.build("v2.8.2") == (True, "")


def test_a_latest_release_that_was_given_up_refuses_the_next_one(main):
    # that says more than a reminder
    main.node("v2.8.2").tag("v2.8.2").give_up("v2.8.2").latest = "v2.8.2"
    main.releases["v2.8.2"] = (False, False)
    green, said = main.cluster("v2.8.3").pull()
    assert not green and "v2.8.2 was given up, and it is the Latest release" in said
    assert candidates.while_latest_is_blocked("v2.8.3", "v2.8.2", candidates.entries(
        yaml.safe_load(main.text))[0]) == []


def test_a_takeover_of_what_is_latest_by_now_is_not_built(main):
    # the promotion of v2.8.2 was faster than the build of v2.8.3
    main.cluster("v2.8.2").tag("v2.8.2").node("v2.8.3").edit("v2.8.2", "takenOverBy", "v2.8.3")
    main.latest = "v2.8.2"
    assert main.pull() == (False, (
        "error: v2.8.2 is the Latest release, so clusters have it, and its entry says that none has: "
        "in this pull request take `blocked`, `takenOverBy` and `fixedBy` off v2.8.2\n"))
    assert not tagged(main, "v2.8.3")[0]
    # when v2.8.3 is Latest, the line on v2.8.2 is as it has to be
    main.tag("v2.8.3").latest = "v2.8.3"
    main.node("v2.8.4")
    assert main.pull()[0]


# --- a minor ---------------------------------------------------------------------------------
def test_a_blocked_minor_stops_every_node(main):
    # the reason of the rule, asked of the tool of the nodes that read the graph
    main.minor("v2.9.0", blocked=True).minor("v2.10.0")
    with pytest.raises(ku.NoPathError):
        ku.plan_path(ku.load_graph(yaml.safe_load(main.text)), "v2.8.0", "v2.10.0")


@pytest.mark.parametrize("new, minor", [("v2.10.0", True), ("v2.9.1", False)])
def test_a_minor_is_followed_by_the_next_minor_and_is_given_up(main, new, minor):
    main.minor("v2.9.0").tag("v2.9.0")
    main.node(new, *(["minor"] if minor else []))
    next_minor = "" if minor else ", and make this release the next minor, v2.10.0"
    for blocked in (False, True):
        if blocked:
            main.edit("v2.9.0", "takenOverBy", new)
        green, said = main.pull()
        assert not green
        assert "move the entry of v2.9.0 from `releases` to `givenUp`" + next_minor in said
        assert ("v2.9.0 is a blocked minor, and no node can pass one" if blocked else
                "v2.9.0 is a minor that waits for its promotion") in said
        assert blocked is ("is Latest" not in said)
    main.give_up("v2.9.0")
    assert main.pull()[0] is minor
    goes_on, said = tagged(main, new)
    assert goes_on is minor
    assert minor or ("v2.9.0 was given up, and its changes are in v2.9.1 too" in said
                     and "On main, make this release the next minor, v2.10.0" in said)
    if minor:
        path = ku.plan_path(ku.load_graph(yaml.safe_load(main.text)), "v2.8.0")
        assert [release.version for release in path] == ["v2.10.0"]


@pytest.mark.parametrize("kind", ["patch", "minor"])
@pytest.mark.parametrize("version, first", [("v2.9.1", "v2.9.0"), ("v2.10.3", "v2.10.0"), ("v3.0.1", "v3.0.0")])
def test_a_stream_begins_with_the_number_0(main, version, first, kind):
    """The build of v2.9.0 failed, and its tag and its entry are gone, as docs/releasing.md says."""
    main.node(version, kind)
    main.operator = "v0.8.9"        # its notes do not name it: a question for the right number
    why = ("%s would be the first release of its stream, and a stream begins with a minor: %%s"
           "give this release the number %s, with `kind: minor`" % (version, first))
    green, said = main.pull()
    assert not green and why % "in this pull request " in said
    goes_on, said = tagged(main, version)
    assert not goes_on and said.count("error: ") == 1
    assert why.replace(": %s", ". Nothing is built. On main, ") in said
    main.tags.remove(version)
    main.operator = "v0.8.1"
    main.text = main.text.replace("version: %s\n    kind: %s" % (version, kind),
                                  "version: %s\n    kind: minor" % first)
    assert main.pull() == (True, "%s may be built\n" % first) and tagged(main, first)[0]


@pytest.mark.parametrize("given_up, answer", [
    (False, "v2.9.0 is listed before v2.9.1 and has no tag"), (True, "v2.9.0 is in `givenUp` and has no tag")])
def test_where_the_first_release_has_an_entry_the_answer_is_about_that_one(main, given_up, answer):
    main.minor("v2.9.0").node("v2.9.1")
    if given_up:
        main.give_up("v2.9.0")
    goes_on, said = tagged(main, "v2.9.1")
    assert not goes_on and answer in said and "a stream begins with a minor" not in said


@pytest.mark.parametrize("kind", ["patch", "minor"])
def test_a_patch_that_ships_a_change_of_class_minor_is_not_built(main, kind):
    """v2.9.0 failed, and somebody cuts the next patch from main, which has its content."""
    main.node("v2.8.2", kind)
    main.shipped = {450: "minor", 451: "node", 460: "minor"}
    why = "v2.8.2 is no patch: it ships changes of `class: minor` (#450, #460), which no node may skip"
    ways = ("make it the next minor, v2.9.0, with `kind: minor`. An urgent patch without them comes from a branch "
            "that starts at the tag v2.8.1: revert there what that tag has of them. After a revert put the fragment "
            "back with `class: node`, and when a class is wrong with the right one")
    green, said = main.pull()
    assert not green and "%s: in this pull request %s" % (why, ways) in said
    goes_on, said = tagged(main, "v2.8.2")
    assert not goes_on and "%s. Nothing is built. On main, %s" % (why, ways) in said
    # a patch from a branch has its tag before main lists it
    assert main.pull()[0]
    main.shipped.update({450: "node", 460: "cluster"})
    assert main.build("v2.8.2")[0]


@pytest.mark.parametrize("make, answer", [
    (lambda main: main.tag("v2.9.0", published=False), "v2.9.0 is tagged already, is higher than v2.8.2"),
    (lambda main: main.minor("v2.9.0"), "releases.yaml lists v2.9.0, which is newer than v2.8.2")])
def test_while_the_minor_itself_is_there_the_answer_is_about_that_one(main, make, answer):
    main.shipped = {450: "minor"}
    make(main.node("v2.8.2"))
    goes_on, said = tagged(main, "v2.8.2")
    assert not goes_on and answer in said and "is no patch" not in said


@pytest.mark.parametrize("make, version", [
    (lambda main: main.minor("v2.9.0"), "v2.9.0"),
    (lambda main: main.cluster("v2.8.2"), "v2.8.2")])       # classify --track cluster answers for it
def test_a_minor_ships_them_and_a_cluster_patch_has_its_own_question(main, make, version):
    main.shipped = {450: "minor"}
    make(main)
    assert main.pull()[0] and tagged(main, version)[0]


@pytest.mark.parametrize("text", [
    None, "[]", "{}", '{"latest": "v2.8.0", "fragments": []}', '{"latest": "v2.8.1"}',
    '{"latest": "v2.8.1", "fragments": [{"path": "bootc/upgrade/changes/450.yaml", "text": "class: big"}]}',
    '{"latest": "v2.8.1", "fragments": [{"path": "bootc/upgrade/changes/450.yaml", "text": null}]}',
    '{"latest": "v2.8.1", "fragments": [{"path": "bootc/upgrade/changes/450.yaml"}]}'])
def test_a_class_that_nobody_can_read_is_not_the_one_of_a_patch(main, text):
    main.node("v2.8.2").tag("v2.8.2", published=False).write()
    path = main.path / "facts" / "fragments.json"
    path.unlink() if text is None else path.write_text(text)
    goes_on, said = main.build("v2.8.2", write=False)
    assert not goes_on and "could not check" in said
    # the release itself can have deleted it
    assert ("450.yaml` must have the keys `class` and `preReboot`. Put that file back with a class"
            in said) is ("class: big" in str(text))


@pytest.mark.parametrize("release_class", ["node", "minor"])
def test_a_line_for_people_changes_no_answer(main, release_class):
    main.shipped = {450: release_class}
    main.node("v2.8.2")
    pull, build = main.pull(), tagged(main, "v2.8.2")
    main.for_people = "summary: A line for people.\nhideUntilRelease: true\n"
    assert main.build("v2.8.2") == build and build[0] is (release_class == "node")
    main.tags.remove("v2.8.2")
    assert main.pull() == pull


def test_after_its_first_release_a_stream_has_patches(main):
    main.minor("v2.9.0").tag("v2.9.0").node("v2.9.1", min_from="v2.9.0")
    main.latest = "v2.9.0"
    assert main.pull()[0] and tagged(main, "v2.9.1")[0]


def test_an_entry_that_is_only_taken_out_gives_nothing_up(main):
    # nobody would know why, and the number could be used again
    main.tag("v2.9.0").minor("v2.10.0")
    assert main.pull() == (False, (
        "error: v2.9.0 is a minor that waits for its promotion, and releases.yaml does not list it: "
        "in this pull request put v2.9.0 into `givenUp`, or merge this after v2.9.0 is Latest\n"))
    assert not tagged(main, "v2.10.0")[0]
    assert main.give_up("v2.9.0").build("v2.10.0") == (True, "")


def test_an_entry_in_the_list_is_never_taken_out(tmp_path):
    # somebody deleted the tag: its number must not be free again
    main = Main(tmp_path).minor("v2.9.0").give_up("v2.9.0").minor("v2.10.0")
    green, said = main.pull()
    assert not green and "v2.9.0 is in `givenUp` and has no tag. An entry there stays for good" in said
    assert "merge this after the tag v2.9.0 is back on the commit that it was built from" in said
    assert "take the entry of v2.9.0 out" not in said
    assert main.tag("v2.9.0").pull()[0]


def test_the_build_of_a_given_up_release_does_not_go_on(main):
    # its tag is there: somebody runs its build again, and its commit can have the list
    goes_on, said = main.tag("v2.9.0", published=False).give_up("v2.9.0").build("v2.9.0")
    assert not goes_on and "v2.9.0 was given up. Nothing is built" in said


def test_a_given_up_node_patch_is_not_in_the_way(main):
    # v2.8.2 had raised the Kubernetes version, and v2.8.3 goes back
    main.node("v2.8.2").tag("v2.8.2").node("v2.8.3").give_up("v2.8.2")
    assert main.pull()[0] and main.take_over("v2.8.3") == (0, "nothing is on its way before v2.8.3\n")
    assert tagged(main, "v2.8.3") == (True, "")


def test_what_a_given_up_node_patch_took_over_is_taken_over_again(main):
    main.cluster("v2.8.2").tag("v2.8.2").edit("v2.8.2", "takenOverBy", "v2.8.3")
    main.node("v2.8.3").tag("v2.8.3").give_up("v2.8.3").node("v2.8.4")
    said = "v2.8.2 names v2.8.3 as the release that follows it, and not v2.8.4"
    assert said in main.pull()[1] and said in tagged(main, "v2.8.4")[1]
    main.text = main.text.replace("takenOverBy: v2.8.3", "takenOverBy: v2.8.4")
    assert main.build("v2.8.4")[0]


@pytest.mark.parametrize("text", ["givenUp: 7\n", "givenUp: [v2.9.0]\n", "givenUp: [{version: v2.9.0}]\n"])
def test_a_list_that_cannot_be_read_lets_nothing_pass(main, text):
    main.text = text + main.cluster("v2.8.2").text
    assert "could not check" in main.pull()[1] and not tagged(main, "v2.8.2")[0]


def was_promoted(main, known_by):
    """v2.9.0 was Latest, and was taken back."""
    main.tag("v2.9.0")
    if known_by == "GitHub":
        main.releases["v2.9.0"] = (False, False)
    else:
        main.records.append("v2.9.0")
    return main


@pytest.mark.parametrize("known_by", ["its record", "GitHub"])
@pytest.mark.parametrize("blocked", [False, True])
def test_a_minor_that_was_taken_back_is_followed_by_the_next_minor(main, known_by, blocked):
    main.minor("v2.9.0", **({"blocked": True} if blocked else {})).minor("v2.10.0")
    was_promoted(main, known_by)
    green, said = main.pull()
    assert not green and "in this pull request move the entry of v2.9.0 from `releases` to `givenUp`, " \
        "with `wasLatest: true` and `replacedBy: v2.10.0`" in said
    # it was found bad: nobody is told to make it Latest again
    assert "v2.9.0 is Latest" not in said
    before = main.text
    assert main.take_over("v2.10.0")[0] == 1 and main.text == before
    main.give_up("v2.9.0", wasLatest="true", replacedBy="v2.10.0")
    green, said = main.pull()
    assert green and "v2.10.0 may be built" in said
    # nothing compares the two: the graph does not list v2.9.0 any more
    compare = ("v2.9.0 was Latest before, so clusters can run it, and no test compares it with "
               "v2.10.0: check by hand that no component of v2.10.0 is older than in v2.9.0")
    assert compare in said
    main.tag("v2.10.0", published=False).write()
    goes_on, said = main.build("v2.10.0")
    assert goes_on and said == "warning: %s\n" % compare
    # a node on either of them gets there
    graph = ku.load_graph(yaml.safe_load(main.text))
    for start in ("v2.8.0", "v2.9.0"):
        assert [release.version for release in ku.plan_path(graph, start, "v2.10.0")] == ["v2.10.0"]


@pytest.mark.parametrize("new, listed, words", [
    # a node on v2.8.0 has no way to it, with v2.9.0 blocked or not listed
    ("v2.9.1", False, "make this release the next minor, v2.10.0"),
    ("v2.9.1", True, "move the entry of v2.9.0 from `releases` to `givenUp`, with `wasLatest: true` "
                     "and `replacedBy: v2.10.0`, and make this release the next minor, v2.10.0"),
    # main has what v2.9.0 brought
    ("v2.8.4", False, "give this release a number above v2.9.0"),
    ("v2.8.4", True, "give this release a number above v2.9.0")])
def test_no_patch_follows_a_minor_that_was_taken_back(main, new, listed, words):
    if listed:
        main.minor("v2.9.0")
    was_promoted(main.node(new), "its record")
    green, said = main.pull()
    assert not green and words in said and "v2.9.0 is Latest" not in said
    goes_on, said = tagged(main, new)
    assert not goes_on and words in said and "v2.9.0 is Latest" not in said


def test_only_what_comes_after_it_is_compared_with_a_release_that_was_taken_back():
    assert candidates.compare_by_hand("v2.8.4", {}, ["v2.9.0"]) == []
    assert len(candidates.compare_by_hand("v2.10.0", {}, ["v2.9.0"])) == 1


def test_only_the_list_gives_a_minor_up(main):
    def waits():
        return candidates.on_its_way("v2.8.1", ["v2.9.0"], candidates.entries(yaml.safe_load(main.text))[0])
    assert waits() == ["v2.9.0"]        # a tag that nothing lists
    main.minor("v2.10.0")
    assert waits() == ["v2.9.0"]        # nor does a newer entry
    main.minor("v2.9.0")
    assert waits() == ["v2.9.0"]
    main.give_up("v2.9.0")
    assert waits() == []


# --- facts that are not there ------------------------------------------------------------------
@pytest.mark.parametrize("name", ["releases.json", "tags.json", "v2.8.2/release.json"])
@pytest.mark.parametrize("text", [None, "", "{", "[]", "null", '{"message": "Not Found"}'])
def test_a_fact_that_is_missing_never_lets_a_release_pass(main, name, text):
    main.cluster("v2.8.2").tag("v2.8.2").node("v2.8.3").edit("v2.8.2", "takenOverBy", "v2.8.3")
    main.tag("v2.8.3", published=False).write()
    file = main.path / "facts" / name
    file.unlink() if text is None else file.write_text(text)
    goes_on, said = main.build("v2.8.3", write=False)
    assert not goes_on
    assert "could not check which release is on its way" in said


@pytest.mark.parametrize("text", ["", "[]", "releases: 7\n", "releases: [{}]\n"])
def test_a_releases_yaml_that_cannot_be_read_lets_nothing_pass(main, text):
    main.text = text
    main.tags.append("v2.8.2")
    assert not main.build("v2.8.2")[0]


def test_a_broken_cluster_patch_is_not_passed_over(main):
    main.cluster("v2.8.2", image="v2.8.9").cluster("v2.8.3")
    assert "image release v2.8.9 is not in releases" in main.pull()[1]


# --- take-over: the bot writes the two lines -----------------------------------------------------
def entry_of(text, version):
    doc = yaml.safe_load(text)
    (entry,) = [entry for entry in doc["releases"] + doc["clusterPatches"]
                if entry["version"] == version]
    return entry


@pytest.mark.parametrize("waits, new", [
    (lambda main: main.cluster("v2.8.2"), lambda main: main.cluster("v2.8.3")),
    (lambda main: main.cluster("v2.8.2"), lambda main: main.node("v2.8.3")),
    (lambda main: main.node("v2.8.2"), lambda main: main.node("v2.8.3"))])
@pytest.mark.parametrize("failed", [False, True])
def test_the_bot_blocks_what_waits(main, waits, new, failed):
    waits(main).tag("v2.8.2", published=not failed)
    new(main)
    before, field = main.text, "fixedBy" if failed else "takenOverBy"
    code, said = main.take_over("v2.8.3", *(["v2.8.2"] if failed else []))
    assert (code, said) == (0, "v2.8.2: blocked, `%s: v2.8.3`\n" % field)
    # two lines more, and not one byte else: comments, layout and the other entries
    entry = "  - version: v2.8.2\n"
    assert main.text == before.replace(
        entry, entry + "    blocked: true\n    %s: v2.8.3\n" % field)
    assert main.pull()[0] and tagged(main, "v2.8.3")[0]
    # a second run has nothing to do
    after = main.text
    assert main.take_over("v2.8.3") == (0, "nothing is on its way before v2.8.3\n")
    assert main.text == after


def test_the_bot_adds_the_name_to_a_block_of_a_person(main):
    main.cluster("v2.8.2", blocked=True).tag("v2.8.2").cluster("v2.8.3")
    before = main.text
    entry = "  - version: v2.8.2\n"
    # nobody blocks a good candidate without the release that takes it over
    for failed in ((), ("v2.8.2",)):
        main.text = before
        assert main.take_over("v2.8.3", *failed) == (0, "v2.8.2: blocked, `fixedBy: v2.8.3`\n")
        assert main.text == before.replace(entry, entry + "    fixedBy: v2.8.3\n")
    main.text = before.replace("    blocked: true\n", "    blocked: false  # not yet\n")
    assert main.take_over("v2.8.3")[0] == 0
    assert "    blocked: true  # not yet\n" in main.text
    assert entry_of(main.text, "v2.8.2")["takenOverBy"] == "v2.8.3"


@pytest.mark.parametrize("promoted", ["Latest", "older", "its record", "GitHub"])
def test_the_bot_never_blocks_a_release_that_was_promoted(main, promoted):
    main.cluster("v2.8.2").tag("v2.8.2")
    if promoted in ("Latest", "older"):
        if promoted == "older":
            main.cluster("v2.8.3").tag("v2.8.3")
        main.latest = main.tags[-1]
        main.cluster("v2.8.4")
        before = main.text
        assert main.take_over("v2.8.4") == (0, "nothing is on its way before v2.8.4\n")
        assert main.text == before
        assert main.take_over("v2.8.4", "v2.8.2")[0] == 1       # nor when it is told to
        return
    if promoted == "GitHub":
        main.releases["v2.8.2"] = (False, False)
    else:
        main.records.append("v2.8.2")
    main.cluster("v2.8.4")
    for failed in ((), ("v2.8.2",)):
        code, said = main.take_over("v2.8.4", *failed)
        assert code == 1 and "v2.8.2 was Latest before" in said and "only a human blocks it" in said
    # a person did, and the bot adds no name to it
    entry = "  - version: v2.8.2\n"
    main.text = before = main.text.replace(entry, entry + "    blocked: true\n")
    assert main.take_over("v2.8.4")[0] == 0 and main.text == before


@pytest.mark.parametrize("make, new, why", [
    (lambda main: main.node("v2.8.2").tag("v2.8.2").cluster("v2.8.3"), "v2.8.3", "has no image"),
    (lambda main: main.minor("v2.9.0").tag("v2.9.0").minor("v2.10.0"), "v2.10.0",
     "move the entry of v2.9.0 from `releases` to `givenUp`"),
    (lambda main: main.minor("v2.9.0").tag("v2.9.0").node("v2.8.3"), "v2.8.3",
     "v2.9.0 is published already"),
    (lambda main: main.cluster("v2.8.2").tag("v2.8.2"), "v2.8.3", "lists no release v2.8.3"),
    (lambda main: main, "v2.8.1", "lists no release v2.8.1 that is newer"),
    (lambda main: main.tag("v2.8.2").node("v2.8.3"), "v2.8.3", "0 entries of v2.8.2"),
    (lambda main: main, "v2.8.3-rc.1", "lists no release"),
])
def test_what_the_bot_cannot_take_over_it_does_not_change(main, make, new, why):
    make(main)
    before = main.text
    code, said = main.take_over(new)
    assert code == 1 and why in said
    assert main.text == before


def test_an_entry_on_one_line_is_left_to_a_person(main):
    main.cluster("v2.8.3").tag("v2.8.2")
    main.text = main.text.replace(
        "clusterPatches:\n", "clusterPatches:\n  - {version: v2.8.2, imageRelease: v2.8.0, notes: n}\n")
    code, said = main.take_over("v2.8.3")
    assert code == 1 and "by hand" in said


@pytest.mark.parametrize("name", ["releases.json", "tags.json", "v2.8.2/release.json"])
def test_without_a_fact_the_bot_blocks_nothing(main, name):
    main.cluster("v2.8.2").tag("v2.8.2").cluster("v2.8.3")
    facts, repo = main.write()
    (facts / name).unlink()
    proc = run("take-over", "v2.8.3", "--facts", facts, "--repo", repo)
    assert proc.returncode == 1 and "Traceback" not in proc.stderr
    assert (repo / RELEASES).read_text() == main.text


# --- who reads the graph --------------------------------------------------------------------------
def published(main, version, tmp_path):
    """upgrade-graph.json of the release ``version``, whose manifest is main's."""
    main.write()
    manifest = tmp_path / "manifest.yaml"
    manifest.write_text(rp.stamp(rp.git_show("refs/tags/v2.8.1", rp.RELEASE_MANIFEST_PATH), version))
    before = tmp_path / "before.json"
    before.write_text(json.dumps({"clusterPatches": [
        {"version": "v2.8.1", "imageRelease": "v2.8.0", "manifestSha256": "ab" * 32,
         "manifest": "https://github.com/gpillon/k4all/releases/download/v2.8.1/k4all-release.yaml"}]}))
    is_patch = version in {entry["version"] for entry in yaml.safe_load(main.text)["clusterPatches"]}
    proc = subprocess.run(
        ["python3", os.path.join(UPGRADE, "build-graph.py"), str(main.path / "repo" / RELEASES),
         "--previous-graph", str(before), "--require-manifests"]
        + (["--manifest", "%s=%s" % (version, manifest)] if is_patch else []),
        capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


TAKEOVERS = {
    "a node patch for a cluster patch": lambda main: main.cluster("v2.8.2").node("v2.8.3"),
    "a node patch for a node patch": lambda main: main.node("v2.8.2").node("v2.8.3"),
    "a cluster patch for a cluster patch": lambda main: main.cluster("v2.8.2").cluster("v2.8.3"),
}


@pytest.mark.parametrize("name", TAKEOVERS)
def test_the_published_graph_says_blocked_and_nothing_else(main, tmp_path, name):
    TAKEOVERS[name](main).edit("v2.8.2", "takenOverBy", "v2.8.3")
    graph = published(main, "v2.8.3", tmp_path)
    assert "takenOverBy" not in json.dumps(graph)
    (old,) = [entry for entry in graph["releases"] + graph["clusterPatches"]
              if entry["version"] == "v2.8.2"]
    assert old["blocked"] is True and "manifest" not in old
    main.text = main.text.replace("    takenOverBy: v2.8.3\n", "")
    assert published(main, "v2.8.3", tmp_path) == graph


@pytest.mark.parametrize("tag", shipped.published_tags())
def test_a_published_tool_reads_the_graph_as_before(main, tmp_path, tag):
    """Every tool on a node reads the graph of the newest Latest release. One that
    took a candidate over has the same paths as one with nothing before it."""
    tool = shipped.tool_of(tag, tmp_path)

    def plans(graph, need_manifest=True):
        host = shipped.GraphHost(graph)
        releases = tool.load_best_graph(host, shipped.CFG)
        assert not host.asked_for_the_image_graph and tool.validate_graph(releases) == []
        paths = {start.version: shipped.outcome(tool.plan_path, releases, start.version)
                 for start in releases if start.version != "v2.8.2"}
        patches = getattr(tool, "load_cluster_patches", None)
        if not patches:
            return paths, None
        found = patches(graph, releases, warn=pytest.fail, need_manifest=need_manifest)
        return paths, {cluster: getattr(tool.next_cluster_patch(found, "v2.8.0", cluster), "version", None)
                       for cluster in ("v2.8.0", "v2.8.1")}
    for name, make in TAKEOVERS.items():
        main = Main(tmp_path)
        make(main)
        without = Main(tmp_path)
        (without.cluster if "for a cluster patch" in name and name.startswith("a cluster")
         else without.node)("v2.8.3")
        main.edit("v2.8.2", "takenOverBy", "v2.8.3")
        paths, patches = plans(published(main, "v2.8.3", tmp_path))
        assert (paths, patches) == plans(published(without, "v2.8.3", tmp_path)), name
        newest = "v2.8.0" if name.startswith("a cluster") else "v2.8.3"
        assert paths[shipped.FIRST_TOOL][-1] == newest
        if patches:
            # nobody takes v2.8.2
            assert patches == ({"v2.8.0": "v2.8.3", "v2.8.1": "v2.8.3"} if newest == "v2.8.0"
                               else {"v2.8.0": "v2.8.1", "v2.8.1": None})
        # the copy in an image is releases.yaml as it is, with the two fields
        assert plans(yaml.safe_load(main.text), need_manifest=False) == (paths, patches)


# --- the tests of a takeover are the ones of the new release ---------------------------------------
@pytest.mark.parametrize("old", ["cluster", "node"])
def test_the_hops_start_before_the_one_that_was_taken_over(main, tmp_path, old):
    # No test syncs v2.8.2 alone. The hop into v2.8.3 tests its pins, so it has to
    # move them: no start has them already, and the only step is the one that syncs.
    getattr(main, old)("v2.8.2").tag("v2.8.2").node("v2.8.3")
    latest = {"releases": yaml.safe_load(real_graph())["releases"]}
    waits = yaml.safe_load(main.text)
    main.edit("v2.8.2", "takenOverBy", "v2.8.3")
    listed, own = yaml.safe_load(main.text), published(main, "v2.8.3", tmp_path)
    for entry in own["releases"]:
        entry["indexDigest"] = "sha256:" + "ab" * 32

    # in a VM before the publishing and after it (vm-test.yaml)
    for found in (vm_graph.start_releases(ku, latest, listed, "v2.8.3"), vm_graph.start_releases(ku, own, own, "v2.8.3")):
        assert found == ["v2.8.0"]
    # and in the lab, which also has the cluster patch that is Latest
    assert {hop["start"] for hop in vm_graph.lab_hops(ku, own, "v2.8.3", "both")} == {"v2.8.0", "v2.8.1"}
    (hop,) = ku.plan_path(ku.load_graph(own), "v2.8.0", "v2.8.3")
    assert hop.version == "v2.8.3" and hop.sync_manifest
    # it is the takeover that says so: a node release that waits would be a start
    assert ("v2.8.2" in vm_graph.start_releases(ku, waits, waits, "v2.8.3")) is (old == "node")


# --- the pins never go down (ADR-0010) -----------------------------------------------------------
def test_only_the_repair_of_one_that_failed_may_go_back(main):
    # what the check of the pins skips: test_graph.py
    main.cluster("v2.8.2").tag("v2.8.2").cluster("v2.8.3")
    assert candidates.failed(yaml.safe_load(main.text)) == set()
    main.edit("v2.8.2", "takenOverBy", "v2.8.3")
    assert candidates.failed(yaml.safe_load(main.text)) == set()
    # v2.8.3 went out with the content of v2.8.2, and failed: nobody knows whose fault it was
    main.tag("v2.8.3").node("v2.8.4").edit("v2.8.3", "fixedBy", "v2.8.4")
    assert candidates.failed(yaml.safe_load(main.text)) == {"v2.8.2", "v2.8.3"}
    main.text = main.text.replace("takenOverBy: v2.8.3", "takenOverBy: v2.8.4")
    assert candidates.failed(yaml.safe_load(main.text)) == {"v2.8.3"}


def test_a_line_without_the_block_says_nothing(main):
    main.cluster("v2.8.2").tag("v2.8.2").cluster("v2.8.3").edit("v2.8.2", "fixedBy", "v2.8.3")
    assert candidates.failed(yaml.safe_load(main.text)) == {"v2.8.2"}
    # v2.8.2 can still become Latest
    main.text = main.text.replace("    blocked: true\n", "")
    doc = yaml.safe_load(main.text)
    assert candidates.failed(doc) == set()
    assert candidates.entries(doc)[0]["v2.8.2"].wrong == \
        "v2.8.2 has `fixedBy: v2.8.3`, and is not blocked"


def test_the_repo_graph_has_no_wrong_line():
    doc = cluster_patches.load(os.path.join(REPO, RELEASES))
    listed, problems = candidates.entries(doc)
    assert problems == [] and [entry.wrong for entry in listed.values() if entry.wrong] == []


# --- the build ------------------------------------------------------------------------------------
def test_the_first_job_of_a_build_asks(main, tmp_path):
    job = workflow()["jobs"]["version"]
    asks = step(job, "One candidate at a time")
    assert asks["if"] == "steps.version.outputs.is_tag == 'true'"
    assert asks["env"] == {"GH_TOKEN": "${{ github.token }}",
                           "VERSION": "${{ steps.version.outputs.version }}"}
    # nothing is built without this job: only the unit tests run beside it
    jobs = workflow()["jobs"]

    def above(name):
        return set(needs(jobs[name])).union(*(above(other) for other in needs(jobs[name])))
    for name in jobs:
        assert name in ("test", "version") or "version" in above(name), name


@pytest.mark.parametrize("taken, code", [(False, 1), (True, 0)])
def test_the_step_of_the_build_stops_it(main, tmp_path, taken, code):
    main.cluster("v2.8.2").tag("v2.8.2").node("v2.8.3").tag("v2.8.3", published=False)
    if taken:
        main.edit("v2.8.2", "takenOverBy", "v2.8.3")
    facts, repo = main.write()
    asks = step(workflow()["jobs"]["version"], "One candidate at a time")["run"]
    # the script with its facts, and the planner with the tree of the test
    tree = tmp_path / "tree" / "bootc" / "upgrade"
    tree.mkdir(parents=True)
    (tree / "promote-facts.sh").write_text(
        '#!/bin/bash\n[ "$2" = next ] && cp -r "%s/." "$1"\n' % facts)
    (tree / "promote-facts.sh").chmod(0o755)
    (tree / "release-planner.py").write_text(
        "import os, sys\nos.execv(sys.executable, [sys.executable, %r] + sys.argv[1:] + "
        "['--repo', %r])\n" % (os.path.join(UPGRADE, "release-planner.py"), str(repo)))
    runner = tmp_path / "runner"
    (runner / "facts").mkdir(parents=True)
    proc = subprocess.run(["bash", "-e", "-c", asks], cwd=tmp_path / "tree", env=dict(
        os.environ, RUNNER_TEMP=str(runner), VERSION="v2.8.3"),
        capture_output=True, text=True, check=False)
    assert proc.returncode == code, proc.stderr
    assert ("Nothing is built" in proc.stderr) is not taken


# --- the check of a pull request --------------------------------------------------------------------
def test_a_pull_request_is_told_before_the_tag():
    doc = workflow("next-release.yaml")
    on = doc.get("on", doc.get(True))
    # a filter or a condition would leave a required check without a result
    assert set(on) == {"pull_request"} and on["pull_request"] is None
    assert doc["permissions"] == {"contents": "read"}
    ((name, job),) = doc["jobs"].items()
    assert name == job["name"] == "next-release"
    assert "if" not in job and not any("if" in part for part in job["steps"])
    assert "${{" not in job["steps"][-1]["run"]


@pytest.mark.parametrize("changed", [False, True])
def test_it_asks_github_only_when_releases_yaml_changes(tmp_path, changed):
    script = workflow("next-release.yaml")["jobs"]["next-release"]["steps"][-1]["run"]
    tree = tmp_path / "tree"
    (tree / "bootc" / "upgrade").mkdir(parents=True)

    def git(*args):
        subprocess.run(["git", "-C", str(tree), "-c", "user.name=n", "-c", "user.email=e@e", *args],
                       check=True, capture_output=True)
    git("init", "-q")
    for name, text in (("promote-facts.sh", '#!/bin/bash\necho "facts $2" >> calls\n'),
                       ("release-planner.py", "import sys\nprint('asked', sys.argv[1])\nsys.exit(1)\n"),
                       ("releases.yaml", "releases: []\n")):
        (tree / "bootc" / "upgrade" / name).write_text(text)
        (tree / "bootc" / "upgrade" / name).chmod(0o755)
    git("add", "."), git("commit", "-qm", "base")
    (tree / ("bootc/upgrade/releases.yaml" if changed else "other")).write_text("releases: [1]\n")
    git("add", "."), git("commit", "-qm", "pull request")
    summary = tmp_path / "summary"
    proc = subprocess.run(["bash", "-e", "-c", script], cwd=tree, env=dict(
        os.environ, RUNNER_TEMP=str(tmp_path), GITHUB_STEP_SUMMARY=str(summary)),
        capture_output=True, text=True, check=False)
    # the planner's answer is the one of the job, also behind the pipe
    assert proc.returncode == int(changed), proc.stderr
    assert (tree / "calls").exists() is changed
    assert ("asked next-release" in summary.read_text()) is changed


# --- the operator that main pins (k4all#257) ---------------------------------------------------
# A cluster gets a new operator only through a release that syncs the manifest, and its notes
# say so (test_image_contract.py has the same rule for main).
@pytest.mark.parametrize("prepare, right", [
    (lambda main: main.cluster("v2.8.2"), True),
    (lambda main: main.node("v2.8.2"), True),
    (lambda main: main.node("v2.8.2", sync="false"), True),     # v2.8.1 brought it
])
def test_a_release_with_the_operator_that_the_clusters_have(main, prepare, right):
    prepare(main)
    assert main.pull()[0] is right and main.build("v2.8.2")[0] is right


@pytest.mark.parametrize("operator", ["v0.8.2", "v0.8.10", "v0.8.0"])
@pytest.mark.parametrize("prepare, said", [
    (lambda main: main.cluster("v2.8.2"), "name `k4all-operator %s` in its notes"),
    (lambda main: main.node("v2.8.2"), "name `k4all-operator %s` in its notes"),
    (lambda main: main.node("v2.8.2", sync="false"), "set `syncManifest: true`"),
])
def test_a_release_that_does_not_name_a_new_operator(main, operator, prepare, said):
    prepare(main)
    main.operator = operator
    for green, text in (main.pull(), main.build("v2.8.2")):
        assert not green and (said % operator if "%s" in said else said) in text
        assert "k4all-operator %s" % operator in text


def test_a_release_that_names_the_new_operator(main):
    main.cluster("v2.8.2")
    main.text = main.text.replace(NOTES, NOTES.replace("v0.8.1", "v0.8.2"))
    main.operator = "v0.8.2"
    assert main.pull()[0] and main.build("v2.8.2")[0]
    # one that somebody withdrew brought it to nobody
    main.edit("v2.8.2", "fixedBy", "v2.8.3").tag("v2.8.2").node("v2.8.3", sync="false")
    assert not main.build("v2.8.3")[0]


def test_an_operator_that_cannot_be_read(main):
    main.cluster("v2.8.2").write()
    for text in ("", "spec: {}", "x: [", None):
        path = main.path / "repo" / MANIFEST
        path.write_text(text) if text is not None else path.unlink()
        green, said = main.build("v2.8.2", write=False)
        assert not green and "could not check" in said
