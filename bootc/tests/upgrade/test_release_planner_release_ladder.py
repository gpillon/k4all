"""release-planner.py release-ladder: the table of the releases in
docs/upgrades.md, where the automatic patches of a stream share one row."""

import os
import re

import pytest
import yaml

from conftest import REPO
from planner import run

DOCS = "docs/upgrades.md"
RELEASES = "bootc/upgrade/releases.yaml"
TEXT = """# Upgrading

| Not this | table |
|---|---|
| v2.8.9 (automatic) | stays |

The 2.x upgrade path:

| Release | What changes |
|---|---|
| v2.7.8 | node patch |
| v2.8.0 | minor |
| v2.8.1 | the first cluster patch |
| v2.8.4 | a patch by hand |
| v2.9.0 (planned) | Kubernetes 1.37 |

Declarative `kubeadm init` comes later.
"""
NOTES = "[release notes](https://github.com/gpillon/k4all/releases)"


def node(version, **fields):
    return dict(fields, version=version, kind="minor" if version.endswith(".0") else "patch")


def patch(version, image="v2.8.0", **fields):
    return dict(fields, version=version, imageRelease=image)


def auto(version, image="v2.8.0", **fields):
    return patch(version, image, automatic=True, **fields)


BY_HAND = [node("v2.7.8"), node("v2.8.0")]


class Docs:
    def __init__(self, path):
        self.path = path
        for file in (DOCS, RELEASES):
            (path / file).parent.mkdir(parents=True)
        (path / DOCS).write_text(TEXT)

    def write(self, releases, patches):
        (self.path / RELEASES).write_text(yaml.safe_dump(
            {"releases": releases, "clusterPatches": patches}))
        return run("release-ladder", "--repo", self.path)

    def rows(self, releases, patches):
        """The rows of the table after a write: {first cell: second cell}."""
        proc = self.write(releases, patches)
        assert (proc.returncode, proc.stderr) == (0, ""), proc.stderr
        text = (self.path / DOCS).read_text()
        table = text.split("| Release | What changes |\n|---|---|\n")[1].split("\n\n")[0]
        # nothing else in the file changes
        assert text.replace(table, "") == TEXT.replace(
            TEXT.split("| Release | What changes |\n|---|---|\n")[1].split("\n\n")[0], "")
        return dict(line[2:-2].split(" | ") for line in table.splitlines())


@pytest.fixture
def docs(tmp_path):
    return Docs(tmp_path)


def test_without_an_automatic_patch_the_table_stays_as_it_is(docs):
    proc = docs.write(BY_HAND, [patch("v2.8.1")])
    assert (proc.returncode, (docs.path / DOCS).read_text()) == (0, TEXT)


SKIP = ("You do not have to install each one: an update goes to the newest, through the releases "
        "it needs. What changes in each one is in its " + NOTES)


def test_the_automatic_patches_of_a_stream_share_one_row(docs):
    rows = docs.rows(BY_HAND, [patch("v2.8.1"), auto("v2.8.2"), auto("v2.8.3"), patch("v2.8.4"),
                               auto("v2.8.5"), auto("v2.8.6"), auto("v2.8.7")])
    name = "v2.8.2, v2.8.3, v2.8.5 to v2.8.7 (automatic)"
    assert list(rows) == ["v2.7.8", "v2.8.0", "v2.8.1", "v2.8.4", name, "v2.9.0 (planned)"]
    assert rows[name] == (
        "automatic updates of v2.8: component updates with no reboot (v2.8.2, v2.8.3, v2.8.5 to "
        "v2.8.7). " + SKIP)


def test_each_patch_says_for_itself_if_the_nodes_reboot(docs):
    rows = docs.rows(BY_HAND + [node("v2.8.3", automatic=True)],
                     [patch("v2.8.1"), auto("v2.8.2"), auto("v2.8.5", image="v2.8.3")])
    assert rows["v2.8.2, v2.8.3, v2.8.5 (automatic)"] == (
        "automatic updates of v2.8: component updates with no reboot (v2.8.2, v2.8.5); a new OS "
        "image, and each node reboots (v2.8.3). " + SKIP)


def test_a_stream_of_node_patches_only(docs):
    rows = docs.rows(BY_HAND + [node("v2.8.2", automatic=True)], [])
    assert rows["v2.8.2 (automatic)"] == (
        "automatic updates of v2.8: a new OS image, and each node reboots (v2.8.2). " + SKIP)


def test_the_row_claims_nothing_that_is_not_known_when_it_is_written(docs):
    """It is written before the release is tested and published."""
    rows = docs.rows(BY_HAND + [node("v2.8.3", automatic=True)], [auto("v2.8.2")])
    row = rows["v2.8.2, v2.8.3 (automatic)"].lower()
    for word in ("tested", "published", "kubernetes", "fedora", "line", "track", "cluster patch",
                 "node patch", "candidate", "no steps"):
        assert word not in row


def test_each_stream_has_its_own_row_after_its_releases(docs):
    path = docs.path / DOCS
    path.write_text(TEXT.replace("| v2.9.0 (planned)", "| v2.9.0"))
    docs.write(BY_HAND + [node("v2.9.0")], [auto("v2.8.2"), auto("v2.9.1", image="v2.9.0")])
    table = path.read_text().split("| Release | What changes |\n")[1].split("\n\n")[0]
    assert re.findall(r"^\| (v.*?) \|", table, re.M) == [
        "v2.7.8", "v2.8.0", "v2.8.1", "v2.8.4", "v2.8.2 (automatic)", "v2.9.0",
        "v2.9.1 (automatic)"]


def test_a_second_write_changes_nothing_and_a_later_patch_only_its_row(docs):
    patches = [auto("v2.8.2")]
    docs.rows(BY_HAND, patches)
    once = (docs.path / DOCS).read_text()
    docs.rows(BY_HAND, patches)
    assert (docs.path / DOCS).read_text() == once
    rows = docs.rows(BY_HAND, patches + [auto("v2.8.3")])
    assert [name for name in rows if "automatic" in name] == ["v2.8.2, v2.8.3 (automatic)"]


def test_a_blocked_patch_and_a_rehearsal_are_not_in_the_row(docs):
    rows = docs.rows(BY_HAND + [node("v2.8.3", automatic=True, blocked=True)],
                     [auto("v2.8.2"), auto("v2.8.5", blocked=True), auto("v2.8.6-rc.1"),
                      auto("v2.8.7", image="v2.8.3")])      # blocked with its image release
    assert [name for name in rows if "automatic" in name] == ["v2.8.2 (automatic)"]
    # the last one goes, and its row with it
    docs.rows(BY_HAND, [auto("v2.8.2", blocked=True)])
    assert (docs.path / DOCS).read_text() == TEXT


@pytest.mark.parametrize("text, why", [
    ("# nothing\n", "no table"),
    (TEXT + "\n| Release | What changes |\n|---|---|\n", "2 tables"),
])
def test_a_file_without_the_one_table_is_not_changed(docs, text, why):
    (docs.path / DOCS).write_text(text)
    proc = docs.write(BY_HAND, [auto("v2.8.2")])
    assert proc.returncode == 1 and why in proc.stderr and "Traceback" not in proc.stderr
    assert (docs.path / DOCS).read_text() == text


def test_a_table_at_the_end_of_a_file_without_a_line_break(docs):
    text = TEXT[:TEXT.index("\n\nDeclarative")]
    (docs.path / DOCS).write_text(text)
    for _ in range(2):
        assert docs.write(BY_HAND, [auto("v2.8.2"), auto("v2.8.3")]).returncode == 0
        lines = (docs.path / DOCS).read_text().splitlines()
        assert [line.split(" | ")[0] for line in lines[-2:]] == [
            "| v2.8.2, v2.8.3 (automatic)", "| v2.9.0 (planned)"]
    # a last row that is the automatic one
    (docs.path / DOCS).write_text(text[:text.index("\n| v2.9.0")])
    for _ in range(2):
        assert docs.write(BY_HAND, [auto("v2.8.2")]).returncode == 0
        lines = (docs.path / DOCS).read_text().splitlines()
        assert [line.split(" | ")[0] for line in lines[-2:]] == [
            "| v2.8.4", "| v2.8.2 (automatic)"]


def test_a_hand_edit_of_the_row_does_not_leave_it_there_twice(docs):
    docs.rows(BY_HAND, [auto("v2.8.2")])
    path = docs.path / DOCS
    path.write_text(path.read_text().replace("| v2.8.2 (automatic) |",
                                             "| v2.8.2 (automatic), see below |"))
    assert [name for name in docs.rows(BY_HAND, [auto("v2.8.2")]) if "automatic" in name] == [
        "v2.8.2 (automatic)"]


def test_the_line_breaks_of_the_file_stay(docs):
    text = TEXT.replace("\n", "\r\n").encode()
    (docs.path / DOCS).write_bytes(text)
    assert docs.write(BY_HAND, [auto("v2.8.2")]).returncode == 1    # not k4all's file
    assert (docs.path / DOCS).read_bytes() == text
    # a line break of another kind outside the table
    text = TEXT.replace("comes later.\n", "comes later.\r\n").encode()
    (docs.path / DOCS).write_bytes(text)
    assert docs.write(BY_HAND, [auto("v2.8.2")]).returncode == 0
    assert (docs.path / DOCS).read_bytes().endswith(b"comes later.\r\n")


def test_a_stream_without_a_row_is_an_error(docs):
    proc = docs.write([node("v2.6.2", automatic=True)] + BY_HAND, [])
    assert proc.returncode == 1 and "v2.6" in proc.stderr
    assert (docs.path / DOCS).read_text() == TEXT


def test_automatic_is_true_or_absent(docs):
    proc = docs.write(BY_HAND, [patch("v2.8.2", automatic="no")])
    assert proc.returncode == 1 and "automatic" in proc.stderr


@pytest.mark.parametrize("entry", ["v2.8.2", {"imageRelease": "v2.8.0", "automatic": True},
                                   auto("v2.8.2", image="v2.8.9")])
def test_a_cluster_patch_that_cannot_be_read_is_not_left_out_in_silence(docs, entry):
    proc = docs.write(BY_HAND, [auto("v2.8.1"), entry])
    assert proc.returncode == 1 and "Traceback" not in proc.stderr
    assert "releases.yaml" in proc.stderr
    assert (docs.path / DOCS).read_text() == TEXT


# --- the real table ---------------------------------------------------------------------
def real(file):
    with open(os.path.join(REPO, file), encoding="utf-8") as fh:
        return fh.read()


def test_the_real_table_is_what_the_command_writes(tmp_path):
    for file in (DOCS, RELEASES):
        (tmp_path / file).parent.mkdir(parents=True)
        (tmp_path / file).write_text(real(file))
    proc = run("release-ladder", "--repo", tmp_path)
    assert proc.returncode == 0, proc.stderr
    assert (tmp_path / DOCS).read_text() == real(DOCS), "run release-planner.py release-ladder"


def test_every_release_by_hand_has_a_row_of_its_own():
    """But one that is blocked, which may never have been anybody's."""
    graph = yaml.safe_load(real(RELEASES))
    rows = re.findall(r"^\| (v\d+\.\d+\.\d+)(?![-\d])[^|]*\|", real(DOCS), re.M)
    by_hand = [entry["version"] for entry in graph["releases"] + (graph.get("clusterPatches") or [])
               if not (entry.get("automatic") or entry.get("blocked") or "-" in entry["version"])]
    assert by_hand and [version for version in by_hand if version not in rows] == []
