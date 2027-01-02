"""The pre-reboot detector: a release that changes the upgrade tool's work
before the reboot cannot be skipped (k4all#241, ADR-0004, ADR-0012)."""

import functools
import json
import os
import re
import subprocess
import sys

import pytest
import yaml

from conftest import REPO, ku, release
from planner import UPGRADE, run
from test_graph import missing_tag

sys.path.insert(0, UPGRADE)
from release_planner import pre_reboot  # noqa: E402

BACKUP = "bootc/overlay/usr/local/bin/k4all-backup.sh"
POLICY = "bootc/overlay/usr/local/share/k4all-upgrade.yaml.default"


@pytest.fixture(scope="module")
def files():
    return pre_reboot.files_in_tree(REPO)


def edited(files, pattern, replacement, path=pre_reboot.TOOL):
    """``files`` with one place of a file changed."""
    text, count = re.subn(pattern, lambda _: replacement, files[path],
                          count=1, flags=re.M)
    assert count == 1, "the fixture no longer finds %s" % pattern
    return dict(files, **{path: text})


def with_line_in(files, method, line="self.host.log('new')"):
    head = "    def %s(self, state):\n" % method
    return edited(files, "^" + re.escape(head), head + "        %s\n" % line)


@functools.lru_cache(maxsize=None)
def _fingerprint(items):
    return pre_reboot.fingerprint(dict(items))


def fingerprint(files):
    """Each version of the files is parsed once."""
    return _fingerprint(tuple(sorted(files.items())))


def changes(old, new):
    return pre_reboot.changes(fingerprint(old), fingerprint(new))


# --- what counts as the work before the reboot --------------------------------
@pytest.mark.parametrize("phase", ["preflight", "backup", "stage", "pre_reboot",
                                   "drain", "reboot"])
def test_a_change_in_a_phase_before_the_reboot_is_named(files, phase):
    assert changes(files, with_line_in(files, phase)) == ["Upgrader.%s changed" % phase]


@pytest.mark.parametrize("phase", ["post_boot", "sync", "commit"])
def test_a_change_after_the_reboot_does_not_count(files, phase):
    assert changes(files, with_line_in(files, phase)) == []


@pytest.mark.parametrize("function", ["plan_path", "load_best_graph", "cmd_agent",
                                      "check_single_hop", "hook_drop_flexvolume"])
def test_the_planner_the_agent_and_the_hooks_count(files, function):
    new = edited(files, r"^def %s\(" % function,
                 "@functools.cache\ndef %s(" % function)
    assert changes(files, new) == ["%s changed" % function]


def test_a_constant_that_a_phase_uses_counts(files):
    new = edited(files, r"^XARGS_SOME_FAILED = .*$", "XARGS_SOME_FAILED = 1")
    assert changes(files, new) == ["XARGS_SOME_FAILED changed"]


def test_a_new_phase_and_its_later_changes_count(files):
    # drive calls the phases by name, from STEPS
    new = edited(files, r'^        "PREFLIGHT": \("preflight", "BACKUP"\),$',
                 '        "PREFLIGHT": ("preflight", "CHECK"),\n'
                 '        "CHECK": ("check", "BACKUP"),')
    new = edited(new, r"^    def drain\(self, state\):$",
                 "    def check(self, state):\n        pass\n\n"
                 "    def drain(self, state):")
    assert changes(files, new) == ["Upgrader.STEPS changed", "Upgrader.check added"]
    assert changes(new, with_line_in(new, "check")) == ["Upgrader.check changed"]


def test_an_attribute_that_only_the_sync_reads_does_not_count(files):
    init = "        self._name = None\n"
    new = edited(files, "^" + init, init + "        self._for_the_sync = 1\n")
    new = with_line_in(new, "sync", "print(self._for_the_sync)")
    assert changes(files, new) == []
    assert changes(files, with_line_in(new, "drain", "print(self._for_the_sync)")) == [
        "Upgrader._for_the_sync added", "Upgrader.drain changed"]


def test_comments_docstrings_and_formatting_do_not_count(files):
    new = with_line_in(files, "drain", "# a comment\n\n")
    new = edited(new, r"^def plan_path\(releases, current, target=None\):\n    \"\"\"",
                 "def plan_path(releases,\n              current,\n"
                 "              target=None):\n    \"\"\"Reworded. ")
    new = edited(new, r"^set -euo pipefail$", "# why\n\nset -euo pipefail", BACKUP)
    new = edited(new, r"^mode: manual$", "# why\nmode:   manual", POLICY)
    assert new != files and changes(files, new) == []


def test_the_files_the_work_before_the_reboot_uses_count(files):
    new = edited(files, r"^set -euo pipefail$", "set -eu", BACKUP)
    new = edited(new, r"^mode: manual$", "mode: auto", POLICY)
    assert changes(files, new) == ["k4all-backup.sh changed",
                                   "k4all-upgrade.yaml.default changed"]


def test_a_policy_that_is_not_yaml_is_an_error_that_names_it(files):
    # the command prints a ValueError; a YAMLError was a traceback
    with pytest.raises(ValueError, match="k4all-upgrade.yaml.default"):
        pre_reboot.fingerprint(dict(files, **{POLICY: "mode: [auto\n"}))


def test_a_here_document_keeps_its_comment_lines():
    old = {pre_reboot.TOOL: "", BACKUP: "cat <<EOF\n# one\nEOF\n# note\n"}
    assert changes(old, dict(old, **{BACKUP: "cat <<EOF\n# two\nEOF\n"})) == [
        "k4all-backup.sh changed"]
    assert changes(old, dict(old, **{BACKUP: "cat <<EOF\n# one\nEOF\n"})) == []


def test_the_detector_knows_every_command_of_the_tool(files):
    """A command in neither list, or a listed name the tool no longer has,
    would shrink the fingerprint without a word."""
    assert pre_reboot.unlisted(files[pre_reboot.TOOL]) == ([], []), \
        "update ENTRY_POINTS and STOPS in bootc/upgrade/release_planner/pre_reboot.py"


# --- the rule over the graph ---------------------------------------------------
def graph(*entries):
    return ku.load_graph({"releases": [
        release(version, kind, min_from, "1.36.7", "1.36", 45, **extra)
        for version, kind, min_from, extra in entries]})


def skippable(releases, files, changed_in, method="drain", known=()):
    """The rule, when the release ``changed_in`` changed ``method``."""
    old = fingerprint(files)
    new = fingerprint(with_line_in(files, method))
    key = ku.parse_version(changed_in)
    return pre_reboot.skippable_changes(
        releases, lambda version: new if ku.parse_version(version) >= key else old,
        known)


def test_a_change_in_the_drain_with_an_unchanged_min_from_is_red(files):
    releases = graph(("v2.7.0", "minor", "v2.6.0", {}),
                     ("v2.7.1", "patch", "v2.7.0", {}),
                     ("v2.7.2", "patch", "v2.7.0", {}),
                     ("v2.7.3", "patch", "v2.7.1", {}))
    assert skippable(releases, files, "v2.7.1") == [
        ("v2.7.1", ["Upgrader.drain changed"], ["v2.7.2"])]
    assert skippable(releases, files, "v2.7.1", known={"v2.7.1": "why"}) == []


def test_a_change_after_the_reboot_only_is_green(files):
    releases = graph(("v2.7.0", "minor", "v2.6.0", {}),
                     ("v2.7.1", "patch", "v2.7.0", {}),
                     ("v2.7.2", "patch", "v2.7.0", {}))
    assert skippable(releases, files, "v2.7.1", "post_boot") == []


def test_a_change_with_a_raised_min_from_is_green(files):
    releases = graph(("v2.7.0", "minor", "v2.6.0", {}),
                     ("v2.7.1", "patch", "v2.7.0", {}),
                     ("v2.7.2", "patch", "v2.7.1", {}),
                     ("v2.8.0", "minor", "v2.7.2", {}))
    assert skippable(releases, files, "v2.7.1") == []


def test_a_change_in_a_minor_is_green(files):
    releases = graph(("v2.6.9", "patch", "v2.6.0", {}),
                     ("v2.7.0", "minor", "v2.6.0", {}),
                     ("v2.7.1", "patch", "v2.7.0", {}))
    assert skippable(releases, files, "v2.7.0") == []


def test_the_change_of_a_blocked_release_counts_for_the_next_one(files):
    releases = graph(("v2.7.0", "minor", "v2.6.0", {}),
                     ("v2.7.1", "patch", "v2.7.0", {"blocked": True}),
                     ("v2.7.2", "patch", "v2.7.0", {}),
                     ("v2.7.3", "patch", "v2.7.0", {}))
    assert skippable(releases, files, "v2.7.1") == [
        ("v2.7.2", ["Upgrader.drain changed"], ["v2.7.3"])]


@pytest.fixture(scope="module")
def published(files):
    """(the graph, {release: fingerprint}). The newest release of the graph
    may have no tag yet (the release being prepared): it gets the working
    tree. Any other release must be tagged (missing_tag)."""
    with open(os.path.join(UPGRADE, "releases.yaml"), encoding="utf-8") as fh:
        releases = ku.load_graph(yaml.safe_load(fh))
    prints = {}
    for rel in releases:
        try:
            own = pre_reboot.files_at(REPO, rel.version)
        except LookupError:
            # On this branch only: v2.8.6 is a rehearsal too, and has no tag. Its tool is this one.
            if rel is not releases[-1] and rel.version != "v2.8.6":
                missing_tag(rel.version)
            own = files
        prints[rel.version] = fingerprint(own)
    return releases, prints


def test_the_published_graph(published):
    releases, prints = published
    problems = pre_reboot.skippable_changes(releases, prints.get,
                                            pre_reboot.KNOWN_SKIPPABLE)
    assert not problems, "\n".join(
        "%s changes the upgrade tool's work before the reboot (%s), and the "
        "minFrom of %s lets nodes skip it: raise that minFrom to %s or newer "
        "in releases.yaml (ADR-0012), or add %s to KNOWN_SKIPPABLE after a "
        "review" % (version, ", ".join(changed), ", ".join(later), version, version)
        for version, changed, later in problems)


def test_every_known_exception_is_still_one(published):
    releases, prints = published
    found = pre_reboot.skippable_changes(releases, prints.get)
    assert [version for version, _, _ in found] == list(pre_reboot.KNOWN_SKIPPABLE)


def test_the_published_graph_names_what_each_release_changed(published):
    # read by hand in the diffs of the tags
    _, prints = published

    def between(old, new):
        return pre_reboot.changes(prints[old], prints[new])
    assert between("v2.2.4", "v2.6.0") == []
    assert "_same_image changed" in between("v2.6.0", "v2.6.1")
    assert between("v2.6.1", "v2.6.2") == ["k4all-backup.sh changed"]
    assert {"Upgrader.preflight changed", "Upgrader.drain changed"} <= set(
        between("v2.6.5", "v2.6.6"))
    assert between("v2.7.2", "v2.7.3") == ["decode_drain_readiness changed",
                                           "drain_readiness changed"]
    assert between("v2.7.3", "v2.7.6") == []


# --- release-planner.py pre-reboot ----------------------------------------------
def checkout(directory, files):
    """A git repository with ``files``, tagged v1.0.0."""
    write(directory, files)
    git = ["git", "-C", str(directory), "-c", "user.name=t", "-c", "user.email=t@t",
           "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false"]
    for args in (["init", "-q"], ["add", "."], ["commit", "-qm", "x"], ["tag", "v1.0.0"]):
        subprocess.run(git + args, check=True, capture_output=True)


def write(directory, files):
    for path, text in files.items():
        (directory / path).parent.mkdir(parents=True, exist_ok=True)
        (directory / path).write_text(text, encoding="utf-8")


def test_the_planner_prints_what_changed_since_a_tag(files, tmp_path):
    checkout(tmp_path, files)
    write(tmp_path, with_line_in(files, "drain"))
    proc = run("pre-reboot", "--since", "v1.0.0", "--repo", tmp_path)
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout) == {"since": "v1.0.0", "changed": True,
                                       "changes": ["Upgrader.drain changed"]}


def test_the_planner_prints_that_nothing_changed_since_a_tag(files, tmp_path):
    checkout(tmp_path, files)
    write(tmp_path, with_line_in(files, "sync"))
    proc = run("pre-reboot", "--since", "v1.0.0", "--repo", tmp_path)
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout) == {"since": "v1.0.0", "changed": False,
                                       "changes": []}


@pytest.mark.parametrize("tool,tag,message", [
    (None, "v9.9.9", "tag v9.9.9 is not in this checkout"),
    ("def broken(:\n", "v1.0.0", "cannot compare"),
])
def test_a_side_that_cannot_be_read_is_no_answer(files, tmp_path, tool, tag, message):
    checkout(tmp_path, files)
    if tool is not None:
        write(tmp_path, {pre_reboot.TOOL: tool})
    proc = run("pre-reboot", "--since", tag, "--repo", tmp_path)
    assert proc.returncode == 1 and proc.stdout == ""
    assert message in proc.stderr and "Traceback" not in proc.stderr
