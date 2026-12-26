"""The reviewed way of a CRD change that is not additive into a minor:
bootc/upgrade/acceptances.yaml in release-planner.py chart-pins check, and
release-planner.py acceptances."""

import os
import re
import shutil
import textwrap

import pytest
import yaml

from conftest import REPO
from planner import run
from test_release_planner_chart_pins import (  # noqa: F401 (case is a fixture)
    CRD, NEW, NOT_ADDITIVE, case, edit_crd, edit_manifest, plan, red, spec_of)

FILE = "bootc/upgrade/acceptances.yaml"
RELEASES = "bootc/upgrade/releases.yaml"
MANIFEST = "bootc/overlay/usr/local/share/k4all-release.yaml"
COLOR = CRD + " v1 .spec.color: the field is removed"
NOTE = CRD + " v1 .spec.note: the field is required now"
ENTRY = {"component": "widgets", "version": "1.4.1", "release": "v2.8.0",
         "crdChanges": [COLOR], "reason": "nothing reads the color", "decidedBy": "#300"}


class PullRequest:
    """Pull request 300: the fixtures of chart-pins, where widgets moves from
    1.4.0 to 1.4.1, with the tree of the pull request in repo/ and the files
    of its base in base/. The Latest release is v2.7.8."""

    def __init__(self, path):
        self.case, self.repo, self.base = path, path / "repo", path / "base"
        for tree in (self.repo, self.base):
            (tree / "bootc" / "upgrade" / "changes").mkdir(parents=True)
            self.releases(tree, "v2.7.7", "v2.7.8")
            self.entries(tree)
        (self.repo / MANIFEST).parent.mkdir(parents=True)
        self.fragment("minor")

    def releases(self, tree, *versions, cluster_patches=()):
        doc = {"releases": [
            {"version": version, "kind": "minor" if version.endswith(".0") else "patch"}
            for version in versions]}
        if cluster_patches:
            doc["clusterPatches"] = [{"version": version} for version in cluster_patches]
        (tree / RELEASES).write_text(yaml.safe_dump(doc))

    def entries(self, tree, *entries):
        (tree / FILE).write_text(yaml.safe_dump({"acceptances": list(entries)}))

    def fragment(self, release_class):
        path = self.repo / "bootc/upgrade/changes/300.yaml"
        path.unlink(missing_ok=True)
        if release_class:
            path.write_text("class: %s\npreReboot: false\n" % release_class)

    def drop_color(self):
        edit_crd(self.case, lambda crd: spec_of(crd)["properties"].pop("color"))

    def merged(self, *entries):
        """widgets moved in an earlier pull request, with ``entries``; this
        one moves no pin."""
        shutil.copy(self.case / "new.yaml", self.case / "old.yaml")
        for tree in (self.repo, self.base):
            self.entries(tree, *entries)
        self.fragment(None)

    def check(self):
        if os.environ.get("CI") != "true":
            pytest.importorskip("referencing")
        shutil.copy(self.case / "new.yaml", self.repo / MANIFEST)
        proc = plan(self.case)
        assert proc.returncode == 0, proc.stderr
        return run("chart-pins", "check", "--plan", self.case / "plan.json",
                   "--facts", self.case / "facts", "--repo", self.repo,
                   "--base", self.base, "--pull-request", 300)


@pytest.fixture
def pr(case):  # noqa: F811
    return PullRequest(case)


# --- the pull request that moves the pin ----------------------------------


def test_an_accepted_change_is_green_in_a_minor_and_still_listed(pr):
    pr.drop_color()
    pr.entries(pr.repo, ENTRY)
    proc = pr.check()
    assert red(proc) == []
    [line] = [line for line in proc.stdout.splitlines() if COLOR in line]
    for text in ("v2.8.0", "#300", "nothing reads the color"):
        assert text in line


def test_without_an_entry_it_is_red(pr):
    pr.drop_color()
    [reason] = red(pr.check())
    assert COLOR in reason


@pytest.mark.parametrize("release_class", ["node", "cluster", None])
def test_in_a_patch_the_entry_is_refused(pr, release_class):
    pr.drop_color()
    pr.entries(pr.repo, ENTRY)
    pr.fragment(release_class)
    reasons = red(pr.check())
    assert any(COLOR in reason for reason in reasons)
    [why] = [reason for reason in reasons if "only in a minor" in reason]
    assert "bootc/upgrade/changes/300.yaml" in why and (release_class or "no change fragment") in why


def test_the_fragment_of_another_pull_request_does_not_make_it_a_minor(pr):
    pr.drop_color()
    pr.entries(pr.repo, ENTRY)
    pr.fragment("node")
    (pr.repo / "bootc/upgrade/changes/299.yaml").write_text("class: minor\npreReboot: false\n")
    assert any("only in a minor" in reason for reason in red(pr.check()))


def test_a_fragment_that_cannot_be_read_accepts_nothing(pr):
    pr.drop_color()
    pr.entries(pr.repo, ENTRY)
    pr.fragment("[")
    assert any("only in a minor" in reason for reason in red(pr.check()))


def test_a_change_that_is_not_listed_stays_red(pr):
    pr.drop_color()
    edit_crd(pr.case, lambda crd: spec_of(crd)["required"].append("note"))
    pr.entries(pr.repo, ENTRY)
    [reason] = red(pr.check())
    assert NOTE in reason


def test_a_listed_change_that_the_move_does_not_make_is_red(pr):
    pr.drop_color()
    pr.entries(pr.repo, dict(ENTRY, crdChanges=[COLOR, NOTE]))
    [reason] = red(pr.check())
    assert NOTE in reason and "does not make" in reason


def test_an_entry_for_a_move_without_such_changes_is_red(pr):
    pr.entries(pr.repo, ENTRY)
    [reason] = red(pr.check())
    assert COLOR in reason and "does not make" in reason


@pytest.mark.parametrize("fields", [{"version": "1.4.2"}, {"component": "plain"}])
def test_an_entry_for_another_move_accepts_nothing(pr, fields):
    pr.drop_color()
    pr.entries(pr.repo, dict(ENTRY, **fields))
    reasons = red(pr.check())
    assert any(COLOR in reason for reason in reasons)
    assert any("does not move" in reason for reason in reasons)


def test_an_entry_covers_the_crds_only(pr):
    pr.drop_color()
    pr.entries(pr.repo, ENTRY)
    edit_manifest(pr.case, "new.yaml",
                  lambda c: c["widgets"]["values"]["deployment"].update(kind="StatefulSet"))
    [reason] = red(pr.check())
    assert "refuses k4all's value" in reason


def test_what_could_not_be_checked_cannot_be_accepted(pr):
    pr.entries(pr.repo, ENTRY)
    (pr.case / "facts" / NEW / "manifests.yaml").unlink()
    assert any("could not check the CRDs" in reason for reason in red(pr.check()))


# --- what red says to add ---------------------------------------------------


def paste(pr, proc):
    """The entry red printed, with the two texts a human writes."""
    [block] = re.findall(r"```yaml\n(.*?)```", proc.stdout, re.DOTALL)
    assert yaml.safe_load("acceptances:\n" + block)["acceptances"][0]["reason"] == "WHY"
    (pr.repo / FILE).write_text("acceptances:\n" + block)


@NOT_ADDITIVE
def test_the_printed_entry_makes_it_green(pr, change, said):
    edit_crd(pr.case, change)
    proc = pr.check()
    assert red(proc)
    paste(pr, proc)
    assert red(pr.check()) != [], "WHY and WHO are for a human to replace"
    path = pr.repo / FILE
    path.write_text(path.read_text().replace("WHY", "nobody uses it").replace("WHO", "'#300'"))
    assert red(pr.check()) == []


def test_the_printed_entry_goes_below_the_ones_of_the_file(pr):
    # indented as the format in the file's header, or YAML refuses the two
    pr.merged(ENTRY)
    text = "acceptances:\n" + textwrap.indent(yaml.safe_dump([ENTRY], sort_keys=False), "  ")
    edit_manifest(pr.case, "new.yaml", lambda c: c["widgets"].update(version="1.4.2"))
    for new in ("widgets-old-1.4.1", "widgets-new-1.4.2"):
        shutil.copytree(pr.case / "facts" / NEW, pr.case / "facts" / new)
    crds = pr.case / "facts/widgets-new-1.4.2/manifests.yaml"
    crds.write_text(crds.read_text().replace("color:", "colour:"))
    pr.fragment("minor")
    [block] = re.findall(r"```yaml\n(.*?)```", pr.check().stdout, re.DOTALL)
    (pr.repo / FILE).write_text(
        text + block.replace("WHY", "nobody uses it").replace("WHO", "'#300'"))
    assert red(pr.check()) == []


def test_the_printed_entry_keeps_what_was_decided(pr):
    pr.drop_color()
    edit_crd(pr.case, lambda crd: spec_of(crd)["required"].append("note"))
    pr.entries(pr.repo, dict(ENTRY, crdChanges=[COLOR, "x v1 .gone: the field is removed"]))
    [block] = re.findall(r"```yaml\n(.*?)```", pr.check().stdout, re.DOTALL)
    assert yaml.safe_load(block) == [dict(ENTRY, crdChanges=[NOTE, COLOR])]


def test_the_printed_entry_keeps_the_public_sentence(pr):
    pr.drop_color()
    edit_crd(pr.case, lambda crd: spec_of(crd)["required"].append("note"))
    entry = dict(ENTRY, public="No release of widgets reads the removed setting.")
    pr.entries(pr.repo, entry)
    [block] = re.findall(r"```yaml\n(.*?)```", pr.check().stdout, re.DOTALL)
    assert yaml.safe_load(block) == [dict(entry, crdChanges=[NOTE, COLOR])]


def test_a_green_check_prints_no_entry(pr):
    assert "```" not in pr.check().stdout


# --- between the merge and the release ----------------------------------------


def test_an_entry_waits_for_its_release_without_being_red(pr):
    pr.merged(ENTRY)
    proc = pr.check()
    assert red(proc) == []
    assert "widgets 1.4.1" in proc.stdout and "waits for v2.8.0" in proc.stdout


def test_a_later_patch_of_the_component_leaves_the_entry_waiting(pr):
    # as the cluster track's bot moves it, with no fragment
    pr.merged(ENTRY)
    edit_manifest(pr.case, "new.yaml", lambda c: c["widgets"].update(version="1.4.2"))
    for new, old in (("widgets-old-1.4.1", NEW), ("widgets-new-1.4.2", NEW)):
        shutil.copytree(pr.case / "facts" / old, pr.case / "facts" / new)
    assert red(pr.check()) == []


def test_the_reason_can_still_be_reworded(pr):
    pr.merged(ENTRY)
    pr.entries(pr.repo, dict(ENTRY, reason="better words"))
    assert red(pr.check()) == []


@pytest.mark.parametrize("fields", [{"crdChanges": [COLOR, NOTE]}, {"version": "1.4.0"}])
def test_what_was_accepted_cannot_change_without_its_move(pr, fields):
    pr.merged(ENTRY)
    pr.entries(pr.repo, dict(ENTRY, **fields))
    assert any("does not move" in reason for reason in red(pr.check()))


def test_an_entry_removed_before_its_release_is_red(pr):
    pr.merged(ENTRY)
    pr.entries(pr.repo)
    [reason] = red(pr.check())
    assert "widgets 1.4.1" in reason and "v2.8.0" in reason


def test_a_move_that_is_taken_back_takes_its_entry_along(pr):
    pr.merged(ENTRY)
    edit_manifest(pr.case, "new.yaml", lambda c: c["widgets"].update(
        version="1.4.0", upgradePath=[]))
    for new in ("widgets-old-1.4.1", "widgets-new-1.4.0"):
        shutil.copytree(pr.case / "facts" / NEW, pr.case / "facts" / new)
    [reason] = red(pr.check())
    assert "widgets 1.4.1" in reason and "no longer" in reason
    pr.entries(pr.repo)
    assert red(pr.check()) == []


# --- the release ----------------------------------------------------------------


def test_the_release_commit_removes_the_entry(pr):
    pr.merged(ENTRY)
    pr.releases(pr.repo, "v2.7.7", "v2.7.8", "v2.8.0")
    [reason] = red(pr.check())
    assert "remove" in reason and "--notes v2.8.0" in reason
    pr.entries(pr.repo)
    assert red(pr.check()) == []


def test_an_entry_left_after_its_release_is_red(pr):
    pr.merged(ENTRY)
    for tree in (pr.repo, pr.base):
        pr.releases(tree, "v2.7.8", "v2.8.0")
    [reason] = red(pr.check())
    assert "widgets 1.4.1" in reason and "remove" in reason


@pytest.mark.parametrize("release", ["v2.7.9", "v2.9.0"])
def test_another_release_cannot_ship_it(pr, release):
    pr.merged(ENTRY)
    pr.releases(pr.repo, "v2.7.7", "v2.7.8", release)
    [reason] = red(pr.check())
    assert release in reason and "v2.8.0" in reason


def test_a_cluster_patch_cannot_ship_it_either(pr):
    # releases.yaml has them in a list of their own (ADR-0012)
    pr.merged(ENTRY)
    pr.releases(pr.repo, "v2.7.7", "v2.7.8", cluster_patches=["v2.7.9"])
    [reason] = red(pr.check())
    assert "v2.7.9" in reason and "v2.8.0" in reason


def test_a_patch_from_another_branch_is_listed_with_the_minor(pr):
    # an exit patch (ADR-0010)
    pr.merged(ENTRY)
    pr.releases(pr.repo, "v2.7.7", "v2.7.8", "v2.7.9", "v2.8.0")
    pr.entries(pr.repo)
    assert red(pr.check()) == []


# --- a minor that is given up (k4all#413) ------------------------------------------

BACK = dict(ENTRY, release="v2.9.0")


def give_up(tree, *versions):
    path = tree / RELEASES
    doc = yaml.safe_load(path.read_text())
    doc["releases"] = [entry for entry in doc["releases"] if entry["version"] not in versions]
    doc["givenUp"] = [{"version": version, "date": "2027-01-08", "reason": "It loses routes.",
                       "wasLatest": False} for version in versions]
    path.write_text(yaml.safe_dump(doc))


@pytest.fixture
def gives_up(pr):
    """Pull request 300 gives v2.8.0 up, whose notes have the entry of widgets."""
    pr.merged()
    for tree in (pr.repo, pr.base):
        pr.releases(tree, "v2.7.7", "v2.7.8", "v2.8.0")
    give_up(pr.repo, "v2.8.0")
    notes = pr.repo / "docs/release-notes/v2.8.0.md"
    notes.parent.mkdir(parents=True)
    notes.write_text("Text.\n\n### Changed CRDs\n\nThese updates.\n\n- **widgets 1.4.1**: nothing reads "
                     "the color\n  - `%s`\n\n### More\n\n- **gadgets 1.0.0**: a sentence\n" % COLOR)
    return pr


def test_a_minor_that_is_given_up_gives_its_entries_back(gives_up):
    [reason] = red(gives_up.check())
    assert "had the acceptance of widgets 1.4.1" in reason
    assert "put the entry back, with `release: v2.9.0`" in reason
    gives_up.entries(gives_up.repo, BACK)
    proc = gives_up.check()
    assert red(proc) == []
    assert "the acceptance of widgets 1.4.1 is back, and waits for v2.9.0" in proc.stdout


@pytest.mark.parametrize("fields", [{"release": "v2.8.0"}, {"release": "v2.10.0"}, {"version": "1.4.3"},
                                    {"component": "gadgets"}])
def test_nothing_else_comes_without_its_move(gives_up, fields):
    gives_up.entries(gives_up.repo, BACK, *([dict(BACK, **fields)] if "release" not in fields else []))
    if "release" in fields:
        gives_up.entries(gives_up.repo, dict(BACK, **fields))
    assert any("an entry comes with its move" in reason for reason in red(gives_up.check()))


def test_an_entry_of_a_move_that_goes_back_too_does_not_come_back(gives_up):
    edit_manifest(gives_up.case, "new.yaml", lambda c: c["widgets"].update(version="1.4.0", upgradePath=[]))
    for new in ("widgets-old-1.4.1", "widgets-new-1.4.0"):
        shutil.copytree(gives_up.case / "facts" / NEW, gives_up.case / "facts" / new)
    assert red(gives_up.check()) == []


def test_after_it_the_entry_waits_for_the_next_number(gives_up):
    shutil.copytree(gives_up.repo / "docs", gives_up.base / "docs")
    for tree in (gives_up.repo, gives_up.base):
        give_up(tree, "v2.8.0")
        gives_up.entries(tree, BACK)
    assert red(gives_up.check()) == []
    # a patch of the stream before comes from a branch, and does not ship it
    gives_up.releases(gives_up.repo, "v2.7.7", "v2.7.8", "v2.7.9")
    give_up(gives_up.repo, "v2.8.0")
    assert red(gives_up.check()) == []
    gives_up.releases(gives_up.repo, "v2.7.7", "v2.7.8", "v2.9.0")
    give_up(gives_up.repo, "v2.8.0")
    [reason] = red(gives_up.check())
    assert "this pull request releases v2.9.0" in reason and "remove the acceptance" in reason


def test_a_minor_that_is_given_up_with_its_replacement_puts_them_into_the_new_notes(gives_up):
    gives_up.releases(gives_up.repo, "v2.7.7", "v2.7.8", "v2.9.0")
    give_up(gives_up.repo, "v2.8.0")
    [reason] = red(gives_up.check())
    assert "copy it into docs/release-notes/v2.9.0.md" in reason
    notes = gives_up.repo / "docs/release-notes"
    shutil.copy(notes / "v2.8.0.md", notes / "v2.9.0.md")
    assert red(gives_up.check()) == []


def test_on_the_branch_of_an_older_patch_nothing_can_be_accepted(pr):
    pr.drop_color()
    pr.releases(pr.repo, "v2.7.7", "v2.7.8", "v2.7.9")
    give_up(pr.repo, "v2.8.0")
    pr.entries(pr.repo, ENTRY)
    assert any("this pull request releases v2.7.9, a patch" in reason for reason in red(pr.check()))


# Its release commit deletes the fragments of what it ships, so the release
# pull request of v2.8.0 (#358) had none of its own. The release it adds to
# releases.yaml says what it is.


@pytest.fixture
def minor(pr):
    """Pull request 300 releases v2.8.0 and moves the pin itself, without a
    fragment."""
    pr.drop_color()
    pr.entries(pr.repo, ENTRY)
    pr.releases(pr.repo, "v2.7.7", "v2.7.8", "v2.8.0")
    pr.fragment(None)
    return pr


@pytest.mark.parametrize("release_class", [None, "minor", "node", "["])
def test_a_release_that_moves_the_pin_itself_carries_its_entry(minor, release_class):
    minor.fragment(release_class)
    proc = minor.check()
    assert red(proc) == []
    [line] = [line for line in proc.stdout.splitlines() if COLOR in line]
    assert "accepted for v2.8.0" in line


def test_an_unlisted_change_in_the_release_is_red_and_the_entry_to_paste_works(minor):
    minor.entries(minor.repo)
    proc = minor.check()
    [reason] = red(proc)
    assert COLOR in reason
    assert "class: minor" not in proc.stdout, "a release needs no fragment"
    paste(minor, proc)
    path = minor.repo / FILE
    path.write_text(path.read_text().replace("WHY", "nobody uses it").replace("WHO", "'#300'"))
    assert red(minor.check()) == []


def test_one_more_change_than_accepted_is_red_in_the_release(minor):
    edit_crd(minor.case, lambda crd: spec_of(crd)["required"].append("note"))
    proc = minor.check()
    [reason] = red(proc)
    assert NOTE in reason
    [block] = re.findall(r"```yaml\n(.*?)```", proc.stdout, re.DOTALL)
    assert yaml.safe_load(block) == [dict(ENTRY, crdChanges=[NOTE, COLOR])]


def test_the_entry_printed_in_a_release_names_that_release(minor):
    minor.entries(minor.repo)
    minor.releases(minor.repo, "v2.7.7", "v2.7.8", "v3.0.0")
    [block] = re.findall(r"```yaml\n(.*?)```", minor.check().stdout, re.DOTALL)
    assert yaml.safe_load(block)[0]["release"] == "v3.0.0"


def test_a_patch_release_accepts_nothing(minor):
    minor.releases(minor.repo, "v2.7.7", "v2.7.8", "v2.7.9")
    reasons = red(minor.check())
    assert any(COLOR in reason for reason in reasons)
    assert any("only in a minor" in reason for reason in reasons)


def test_a_cluster_patch_release_accepts_nothing(minor):
    minor.releases(minor.repo, "v2.7.7", "v2.7.8", cluster_patches=["v2.7.9"])
    assert any("only in a minor" in reason for reason in red(minor.check()))


def list_as(pr, version, kind, key="releases"):
    """The release that the pull request adds is ``version``, with ``kind``."""
    path = pr.repo / RELEASES
    doc = yaml.safe_load(path.read_text())
    doc["releases"].pop()
    entry = {"version": version, "kind": kind}
    doc.setdefault(key, []).append({k: v for k, v in entry.items() if v is not None})
    path.write_text(yaml.safe_dump(doc))


def refusal(proc):
    """The one reason why the acceptance does not count, with the text above
    the printed entry. The accepted change is red too."""
    reasons = red(proc)
    assert any(COLOR in reason for reason in reasons)
    [why] = [reason for reason in reasons if "only in a minor" in reason]
    [how] = [line for line in proc.stdout.splitlines() if "under `acceptances:`" in line]
    return why, how


# With a fragment too: the listed release decides.
@pytest.mark.parametrize("release_class", [None, "minor"])
@pytest.mark.parametrize("version, kind, key", [
    ("v2.8.0", "patch", "releases"), ("v2.8.0", None, "releases"), ("v3.0.0", None, "releases"),
    ("v2.8.0", None, "clusterPatches")])
def test_a_minor_without_its_kind_is_told_to_say_it(minor, version, kind, key, release_class):
    minor.fragment(release_class)
    minor.entries(minor.repo, dict(ENTRY, release=version))
    list_as(minor, version, kind, key)
    for text in refusal(minor.check()):
        assert version in text and "`kind: minor`" in text and "fragment" not in text


def test_the_entry_printed_for_a_minor_without_its_kind_names_it(minor):
    minor.entries(minor.repo)
    list_as(minor, "v3.0.0", None)
    [block] = re.findall(r"```yaml\n(.*?)```", minor.check().stdout, re.DOTALL)
    assert yaml.safe_load(block)[0]["release"] == "v3.0.0"


@pytest.mark.parametrize("version, kind", [("v2.7.9", "patch"), ("v2.8.1", "minor")])
def test_a_patch_is_told_to_leave_the_move_out(minor, version, kind):
    list_as(minor, version, kind)
    for text in refusal(minor.check()):
        assert version + ", a patch" in text and "take the move out" in text
        assert "fragment" not in text


@pytest.mark.parametrize("release_class", [None, "minor"])
@pytest.mark.parametrize("version", ["v2.9.0", "v3.1.0", "v4.0.0", "v9.0.0"])
def test_a_minor_that_is_not_the_next_one_accepts_nothing(minor, version, release_class):
    minor.fragment(release_class)
    minor.entries(minor.repo, dict(ENTRY, release=version))
    list_as(minor, version, "minor")
    for text in refusal(minor.check()):
        assert version in text and "v2.8.0 or v3.0.0" in text and "fragment" not in text


@pytest.mark.parametrize("version", ["v2.8.0", "v3.0.0"])
def test_the_next_minor_and_the_next_major_accept(minor, version):
    minor.entries(minor.repo, dict(ENTRY, release=version))
    list_as(minor, version, "minor")
    assert red(minor.check()) == []


def test_the_next_minor_counts_from_the_base_not_from_what_is_added_with_it(minor):
    minor.releases(minor.repo, "v2.7.7", "v2.7.8", "v2.8.0", "v2.9.0")
    minor.entries(minor.repo, dict(ENTRY, release="v2.9.0"))
    assert "v2.8.0 or v3.0.0" in refusal(minor.check())[0]


def test_a_minor_that_main_already_lists_makes_no_later_pull_request_a_minor(minor):
    # or every pull request up to the next patch could accept for v2.9.0
    minor.releases(minor.base, "v2.7.7", "v2.7.8", "v2.8.0")
    minor.entries(minor.repo, dict(ENTRY, release="v2.9.0"))
    reasons = red(minor.check())
    assert any(COLOR in reason for reason in reasons)
    assert any("only in a minor" in reason for reason in reasons)


def test_a_minor_older_than_the_newest_release_makes_no_minor(minor):
    minor.releases(minor.repo, "v2.6.0", "v2.7.7", "v2.7.8")
    reasons = red(minor.check())
    assert any(COLOR in reason for reason in reasons)
    assert any("only in a minor" in reason for reason in reasons)


def test_a_minor_carries_no_acceptance_for_another_release(minor):
    minor.entries(minor.repo, dict(ENTRY, release="v2.9.0"))
    reasons = red(minor.check())
    assert any(COLOR in reason for reason in reasons)
    assert any("releases v2.8.0, not v2.9.0" in reason for reason in reasons)


def test_a_release_ships_an_entry_that_waited_and_one_of_its_own(minor):
    waited = dict(ENTRY, component="plain", version="0.9.1")
    minor.entries(minor.base, waited)
    minor.entries(minor.repo, waited, ENTRY)
    [reason] = red(minor.check())
    assert "plain 0.9.1" in reason and "remove" in reason
    minor.entries(minor.repo, ENTRY)
    assert red(minor.check()) == []


def test_the_pull_request_after_such_a_release_empties_the_file(minor):
    minor.merged(ENTRY)
    minor.releases(minor.base, "v2.7.7", "v2.7.8", "v2.8.0")
    [reason] = red(minor.check())
    assert "which is out: remove the entry" in reason
    minor.entries(minor.repo)
    assert red(minor.check()) == []


@pytest.mark.parametrize("new, base", [
    (["v2.7.8", "v2.7.9"], ["v2.7.8"]), (["v2.8.0"], ["v2.8.0"])])
def test_a_move_cannot_name_a_release_that_does_not_ship_it(pr, new, base):
    pr.drop_color()
    pr.entries(pr.repo, ENTRY)
    pr.releases(pr.repo, *new)
    pr.releases(pr.base, *base)
    assert any(COLOR in reason for reason in red(pr.check()))


def test_a_minor_that_main_already_lists_takes_no_new_entry(pr):
    pr.drop_color()
    pr.entries(pr.repo, ENTRY)
    for tree in (pr.repo, pr.base):
        pr.releases(tree, "v2.7.8", "v2.8.0")
    [why] = [reason for reason in red(pr.check()) if "does not count" in reason]
    assert "releases.yaml" in why and "already lists v2.8.0" in why


# --- facts that are missing -------------------------------------------------------


def test_an_invalid_file_is_red_and_accepts_nothing(pr):
    pr.drop_color()
    pr.entries(pr.repo, dict(ENTRY, reason=""))
    reasons = red(pr.check())
    assert any(COLOR in reason for reason in reasons)
    assert any("could not check the acceptances" in reason for reason in reasons)


@pytest.mark.parametrize("lost", ["repo/" + RELEASES, "base/" + RELEASES])
def test_a_missing_release_list_is_red(pr, lost):
    (pr.case / lost).unlink()
    [reason] = red(pr.check())
    assert "could not check the acceptances" in reason


def test_a_base_without_the_file_has_no_entry(pr):
    (pr.base / FILE).unlink()
    pr.drop_color()
    pr.entries(pr.repo, ENTRY)
    assert red(pr.check()) == []


def test_half_of_the_facts_is_refused(pr):
    plan(pr.case)
    proc = run("chart-pins", "check", "--plan", pr.case / "plan.json", "--facts",
               pr.case / "facts", "--base", pr.base)
    assert proc.returncode == 2 and "--pull-request" in proc.stderr


# --- release-planner.py acceptances -------------------------------------------------


def command(pr, *args):
    return run("acceptances", "--repo", pr.repo, *args)


def test_the_entries_are_listed(pr):
    pr.entries(pr.repo, ENTRY)
    proc = command(pr)
    assert proc.returncode == 0, proc.stderr
    for text in ("widgets 1.4.1", "v2.8.0", COLOR, "#300"):
        assert text in proc.stdout


def test_an_entry_may_have_a_sentence_for_the_status_page(pr):
    pr.entries(pr.repo, dict(ENTRY, public="No release of widgets reads the removed setting."))
    proc = command(pr)
    assert proc.returncode == 0, proc.stderr
    # the release notes keep the reason
    assert ENTRY["reason"] in command(pr, "--notes", "v2.8.0").stdout


@pytest.mark.parametrize("fields, message", [
    ({"component": ""}, "component"), ({"version": "1.4"}, "1.4"),
    ({"release": "v2.8.1"}, "v2.8.1"), ({"release": "2.8.0"}, "2.8.0"),
    ({"release": "v2.8.0-rc.1"}, "v2.8.0-rc.1"),
    ({"crdChanges": []}, "crdChanges"), ({"crdChanges": COLOR}, "crdChanges"),
    ({"crdChanges": [{"crd": CRD}]}, "crdChanges"), ({"crdChanges": [" "]}, "crdChanges"),
    ({"reason": " "}, "reason"), ({"reason": "WHY"}, "WHY"), ({"decidedBy": "WHO"}, "WHO"),
    ({"decidedBy": None}, "decidedBy"), ({"expires": "2027-01-01"}, "expires"),
    ({"public": ""}, "public"), ({"public": "nobody sets .spec.color"}, "public"),
])
def test_an_entry_that_is_not_complete_fails_and_says_why(pr, fields, message):
    entry = {key: value for key, value in dict(ENTRY, **fields).items() if value is not None}
    pr.entries(pr.repo, entry)
    proc = command(pr)
    assert proc.returncode == 1 and proc.stdout == ""
    assert "acceptances.yaml" in proc.stderr and message in proc.stderr
    assert "Traceback" not in proc.stderr


def test_two_entries_for_one_move_are_refused(pr):
    pr.entries(pr.repo, ENTRY, dict(ENTRY, crdChanges=[NOTE]))
    proc = command(pr)
    assert proc.returncode == 1 and "widgets 1.4.1" in proc.stderr


def test_the_notes_say_what_changes_and_why(pr):
    pr.entries(pr.repo, ENTRY)
    proc = command(pr, "--notes", "v2.8.0")
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.startswith("### ")
    for text in ("widgets 1.4.1", COLOR, "nothing reads the color"):
        assert text in proc.stdout
    assert "#300" not in proc.stdout


def test_the_notes_of_a_release_without_entries_are_empty(pr):
    proc = command(pr, "--notes", "v2.8.0")
    assert proc.returncode == 0 and proc.stdout == ""


def test_the_notes_of_another_release_are_refused(pr):
    pr.entries(pr.repo, ENTRY)
    proc = command(pr, "--notes", "v2.9.0")
    assert proc.returncode == 1 and proc.stdout == "" and "v2.8.0" in proc.stderr


def test_the_acceptances_of_the_repository_are_valid():
    assert os.path.exists(os.path.join(REPO, FILE))
    proc = run("acceptances")
    assert proc.returncode == 0, proc.stderr


# --- the workflow -----------------------------------------------------------------


def test_the_workflow_gives_the_check_its_facts():
    with open(os.path.join(REPO, ".github/workflows/chart-pins.yaml"), encoding="utf-8") as fh:
        steps = yaml.safe_load(fh)["jobs"]["chart-pins"]["steps"]
    [step] = [step for step in steps if "chart-pins check" in step.get("run", "")]
    assert step["env"] == {"NUMBER": "${{ github.event.pull_request.number }}"}
    assert '--pull-request "$NUMBER"' in step["run"] and "--base " in step["run"]
