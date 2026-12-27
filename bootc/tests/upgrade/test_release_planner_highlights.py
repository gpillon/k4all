"""What the status page says of each release (k4all#394): what it is and what it
brings, out of its notes (release_planner/highlights.py), and the releases since
v2.7.0 in status.json."""

import glob
import os
import re
import subprocess
import time

import pytest

from conftest import REPO
from planner import UPGRADE
from status_facts import MANIFEST, PINS, Status, write
from test_release_planner_status_page import ANSWERS, a_row, facts_script, fetch

from release_planner import highlights, site, status

NOTES = {os.path.basename(path)[:-len(".md")]: path
         for path in glob.glob(os.path.join(REPO, "docs/release-notes/v*.md"))}
NOTHING = {"summary": None, "highlights": []}


def of_file(version):
    with open(NOTES[version], encoding="utf-8") as fh:
        return highlights.read(fh.read(), version)


def new(*lines):
    """The points of a section "New" with these lines."""
    found = highlights.read("### New in v2.9.0\n\n" + "\n".join(lines), "v2.9.0")["highlights"]
    assert all(each["group"] == "new" for each in found)
    return [each["text"] for each in found]


# --- the real notes ---------------------------------------------------------------------------
@pytest.mark.parametrize("version", sorted(NOTES))
def test_what_a_release_says_is_plain_text(version):
    # it may be nothing: the notes of an automatic release can be a table alone
    found = of_file(version)
    assert len(found["highlights"]) <= 8
    groups = [each["group"] for each in found["highlights"]]
    assert groups == sorted(groups, key=("new", "fixed", "changed").index)
    texts = [each["text"] for each in found["highlights"]]
    assert len(set(texts)) == len(texts)
    for text in texts:
        assert 8 <= len(text) <= 160 and not text.endswith((".", ":"))
    if found["summary"]:
        assert found["summary"].startswith(version + " ") and found["summary"].endswith(".")
        assert len(found["summary"]) <= 240
        texts.append(found["summary"])
    for text in texts:
        assert not re.search(r"[*`<>|\n]|\]\(|://|docs/|#\d|\bsee\b|\byour?\b", text), text
        assert site.without_secrets(text) == text


def test_what_the_public_reads_of_some_releases():
    assert of_file("v2.7.8")["summary"] == (
        "v2.7.8 is v2.7.7 with one more check in the upgrade tool.")
    assert of_file("v2.8.0")["summary"].startswith(
        "v2.8.0 is a minor release: no node can skip it. Kubernetes stays on 1.36.8. keepalived is ")
    assert of_file("v2.7.5")["summary"] is None     # a table, and no word about the release
    assert {"group": "new", "text": "Backups with Velero"} in of_file("v2.7.5")["highlights"]
    assert {"group": "fixed", "text": "Kubernetes 1.36.8 fixes two high advisories"} in \
        of_file("v2.7.7")["highlights"]
    assert {each["group"] for each in of_file("v2.8.0")["highlights"]} == {
        "new", "fixed", "changed"}


# --- odd ones ---------------------------------------------------------------------------------
@pytest.mark.parametrize("text", [
    "", "\n\n", "# v2.9.0", "### New in v2.9.0", "### New in v2.9.0\n\n- \n- ****\n-", "- **x y**",
    "### Known behaviour\n\n- **It is slow.**", "```\n### New\n- **In a block of code.**\n",
    "~~~\n### New\n- **In a block of code.**\n~~~\n", "| a | b |\n|---|---|\n",
    "### New\n\n<!--\n- **In a comment.**\n-->\n", "### Upgrading\n\nv2.9.0 is not about this"])
def test_notes_that_say_nothing(text):
    assert highlights.read(text, "v2.9.0") == NOTHING


def test_a_table_before_the_text_and_a_comment_in_a_block_of_code():
    found = highlights.read("""### Versions

| | v2.8.0 | v2.9.0 |
|---|---|---|
| **x** | 1 | 2 |

v2.9.0 is not the first paragraph.

### New in v2.9.0

- **The first thing.** It has an example:

  ```bash
  # not a heading
  - **not a point**
  ```

```bash
### Fixed
```

- **The second thing.**
""", "v2.9.0")
    assert found == {"summary": None, "highlights": [
        {"group": "new", "text": "The first thing"}, {"group": "new", "text": "The second thing"}]}


@pytest.mark.parametrize("line, text", [
    ("- **A new page.** It has more.", "A new page"),
    ("- **A [linked](https://example.org) `page`** (#231, docs/x.md). More.", "A linked page"),
    ("- **The thing** says what it is. More.", "The thing says what it is"),
    ("- **The console 0.4:** a page for backups (see *More*). More.",
     "The console 0.4: a page for backups"),
    # the words in bold say it, and what comes after the colon is a detail
    ("- **A finished upgrade repeated its advice** (#1): `Stop it` after the end.",
     "A finished upgrade repeated its advice"),
    ("- **Rook works** with e.g. three nodes. More.", "Rook works with e.g. three nodes"),
    ("- **A long line** that\n  goes on here. More.", "A long line that goes on here")])
def test_the_words_of_a_point(line, text):
    assert new(*line.split("\n")) == [text]


@pytest.mark.parametrize("line", [
    "- **You can turn it on.**", "- **This is new.**", "- **What you see.**", "- No bold start.",
    "- **k4all-operator v0.6.1** (from v0.6.0):", "- **The k4all addon 0.3.0:**", "- **Hangar 0.3.0** (x):",
    "- **`k4all-upgrade`** (#131):", "- **Rook/Ceph** (see docs/rook.md):",     # only a name
    "- **A <b>bold</b> page.**", "- **A page &lt;script&gt;.**", "- **See <https://example.org>.**",
    "- **The page https://example.org/x is new.**", "- **A [page][1] is new.**",
    "- **A page in docs/x.md is new.**", "- **A * star.**", "- **A _slanted_ word.**",
    "- **The node 192.168.1.7 is new.**", "- **The node 192.`168`.1.7 is new.**",
    "- **The node [192.168](x).1.7** is new.", "- **The node pve1.lan is new.**",
    "- **A hop waits.**", "- **The cluster track is green.**", "- **A prerelease is out.**",     # ours
    "- **An upgrade stops with HOLD.**", "- **A node's `completedAt` was lost.**",
    "- **The node 192.168.\u200b1.7 is new.**", "- **%s.**" % ("long " * 40)])
def test_what_is_not_sure_is_left_out(line):
    assert new(*line.split("\n")) == []


@pytest.mark.parametrize("line", [
    "- **x** " + "[" * 30000, "- **x**" + " " * 60000 + "y", "- **x** (" + "see " * 30000,
    "<!--" * 30000, "**a " + "1.1" * 30000 + "**\n- x.", "- **x**" + "\n  [ ( see" * 30000])
@pytest.mark.parametrize("head", ["### New in v2.9.0\n\n", "", "v2.9.0 is "])
def test_a_very_long_line_does_not_stop_the_page(head, line):
    start = time.process_time()     # the other tests can keep the machine busy
    found = highlights.read(head + line + "\n\n### Fixed\n\n- **A fault.** It was there.", "v2.9.0")
    # 7 to 12 seconds before there was a limit, and less than half a second now
    assert time.process_time() - start < 3
    assert {"group": "fixed", "text": "A fault"} in found["highlights"]


def test_a_comment_ends_at_its_end():
    text = "### New\n\n<!-- a <!-- - **A lost one.** c -->\n- **A first one.** e <!-- open\n- **A second one.** g"
    assert [each["text"] for each in highlights.read(text, "v2.9.0")["highlights"]] == [
        "A first one", "A second one"]


def test_the_points_are_some_of_each_group():
    text = "\n".join("### %s\n%s" % (title, "\n".join(
        "- **%s point %d.**" % (title, number) for number in range(count)))
        for title, count in (("New", 9), ("Security", 1), ("Fixed", 1), ("Changed", 3)))
    assert [each["text"] for each in highlights.read(text, "v2.9.0")["highlights"]] == [
        "New point 0", "New point 1", "New point 2", "Security point 0", "Fixed point 0",
        "Changed point 0", "Changed point 1", "Changed point 2"]


def test_what_the_parts_of_a_release_say_of_themselves():
    text = """### Component versions

| Component | a | b |
|---|---|---|

**Rook 1.21.5 and Ceph v20.2.6**

- [GHSA-9955-2rcm-hw79](https://github.com/rook/x) (high): a log held keys. More.
- Another one.

**cert-manager 1.22**

- The webhook refuses `x`. More.

**Others**

- A thing without a name.

**Cilium 1.20.6**

- You have to look.
"""
    assert highlights.read(text, "v2.9.0")["highlights"] == [
        {"group": "fixed", "text": "Rook 1.21.5 and Ceph v20.2.6: a log held keys"},
        {"group": "changed", "text": "cert-manager 1.22: The webhook refuses x"}]


@pytest.mark.parametrize("text, summary", [
    ("v2.9.0 is small. More.", "v2.9.0 is small. More."),
    ("### Versions\n\nv2.9.0 is **small**,\nand [new](https://example.org).\n\nMore.",
     "v2.9.0 is small, and new."),
    ("v2.9.0 is small. You can wait. More.", "v2.9.0 is small."),
    ("v2.9.0 is small. The node is 10.0.0.7. More.", "v2.9.0 is small."),
    ("v2.9.0 is small. See <https://example.org>.", "v2.9.0 is small."),
    ("v2.9.0 is small. The hop is short. More.", "v2.9.0 is small."),
    ("v2.9.0 has news, e.g. a page", None),
    ("v2.9.0 is small. " + "It is long %s." % ("and long " * 40), "v2.9.0 is small."),
    ("v2.9.0 is %s." % ("long " * 60), None),
    ("v2.8.0 is another one.", None), ("v2.9.01 is another one.", None),
    ("The other parts are unchanged.", None), ("- v2.9.0 is a point.", None)])
def test_what_a_release_is(text, summary):
    assert highlights.read(text, "v2.9.0")["summary"] == summary


# --- the state --------------------------------------------------------------------------------
@pytest.fixture
def page(tmp_path):
    return Status(tmp_path)


def make(page, **notes):
    """The page, with these files of notes: v2_8_0="..."."""
    page.make()
    for version, text in notes.items():
        write(page.repo / "docs/release-notes" / (version.replace("_", ".") + ".md"), text)
    page.write = lambda: None       # it would remove them
    return page.make()


def test_a_release_has_what_its_notes_say(page):
    page.a_published_patch()
    page.tag_pins["v2.8.1"] = dict(PINS, cilium="1.20.6")
    make(page, v2_8_0="v2.8.0 is big.\n\n### New\n\n- **A new page.**\n",
         v2_8_1="v2.8.1 is small.\n\n### Fixed\n\n- **An old fault.**\n", v2_7_8="### Versions\n")
    newest, second, third = page.state["history"]
    assert (newest["summary"], newest["highlights"]) == (
        "v2.8.0 is big.", [{"group": "new", "text": "A new page"}])
    for release in (second, third):         # nothing to read, and no file
        assert {key: release[key] for key in NOTHING} == NOTHING
    candidate = page.state["candidate"]
    assert (candidate["version"], candidate["summary"], candidate["highlights"]) == (
        "v2.8.1", "v2.8.1 is small.", [{"group": "fixed", "text": "An old fault"}])
    # against the one that users have
    assert candidate["changes"] == [{"name": "cilium", "from": "1.20.5", "to": "1.20.6",
                                     "package": False}]
    assert page.state["format"] == 1


def test_a_candidate_of_which_nothing_can_be_read(page):
    page.a_published_patch()
    page.missing += ["builds/v2.8.1", "tags/v2.8.1"]
    make(page)
    candidate = page.state["candidate"]
    assert candidate["step"] is None and candidate["changes"] is None
    assert {key: candidate[key] for key in NOTHING} == NOTHING


def test_notes_that_are_no_text_stop_nothing(page):
    page.make()
    path = page.repo / "docs/release-notes/v2.8.0.md"
    write(path, "")
    path.write_bytes(b"\xff\xfe### New")
    page.write = lambda: None
    page.make()
    assert {key: page.state["history"][0][key] for key in NOTHING} == NOTHING


def test_all_releases_since_the_first_of_the_page(page):
    for tag in ("v2.7.4", "v2.7.3", "v2.7.0", "v2.6.7", "v2.6.6", "v2.4.0"):
        page.releases.append(page.a_release(tag, "2026-11-01"))
        page.tag_pins[tag] = dict(PINS, kubernetes="1.36.5" if tag < "v2.7" else "1.36.6")
    # the build did not have the tests in VMs before v2.7.4: they were done by hand
    for tag in ("v2.7.4", "v2.7.3"):
        page.builds[tag] = page.a_build(jobs=("test / lint-and-test", "release"))
    page.make()
    rows = {row["version"]: row for row in page.state["history"]}
    assert list(rows) == ["v2.8.0", "v2.7.8", "v2.7.7", "v2.7.4", "v2.7.3", "v2.7.0"]
    # compared with v2.6.7, which is not on the page
    assert [(each["name"], each["from"]) for each in rows["v2.7.0"]["changes"]] == [
        ("kubernetes", "1.36.5")]
    assert rows["v2.7.0"]["tests"] is None          # GitHub does not have its build any more
    page.graph["releases"] += [{"version": tag, "kind": "patch"} for tag in ("v2.7.3", "v2.7.4")]
    page.make()
    rows = {row["version"]: [(test["name"], test["result"]) for test in row["tests"] or []]
            for row in page.state["history"]}
    assert rows["v2.7.4"] == [("code", "passed"), ("install", "not-run"), ("upgrade", "not-run")]
    assert rows["v2.7.3"] == [("code", "passed"), ("install", "not-known"),
                              ("upgrade", "not-known")]


# --- the facts --------------------------------------------------------------------------------
def test_the_facts_of_all_releases_since_then(tmp_path):
    """The pins come from git, and the builds of many releases ask for little."""
    tags = ["v2.7.%d" % number for number in range(30)] + ["v2.8.0"]
    old = ["v2.6.7", "v2.6.6"]
    answers = dict(ANSWERS, **{
        "/releases?": [{"tag_name": tag, "draft": False, "prerelease": False,
                        "published_at": "2026-11-27T00:42:25Z"} for tag in old + tags],
        "/git/matching-refs/tags/v": [{"ref": "refs/tags/" + tag} for tag in old + tags],
        "build.yaml/runs": {"workflow_runs": [dict(a_row(9, "2026-12-24"),
                                                   run_started_at="2026-12-24T07:00:00Z")]}})
    _, files, calls = fetch(tmp_path, answers)
    built = {os.path.basename(name)[:-len(".json")] for name in files if name.startswith("builds/")}
    assert len(built) == 20 and {"v2.8.0", "v2.7.29", "v2.7.11"} <= built
    # two for each. The list of the builds of main is asked for once, however many releases there are
    asked = [call[-1] for call in calls if "build.yaml" in call[-1] or "/runs/9/" in call[-1]]
    of_main = [path for path in asked if "branch=main&" in path]
    assert (len(asked) - len(of_main), len(of_main)) == (40, 1)
    # one more than the page has, to compare the oldest with
    real = set(subprocess.run(["git", "tag"], cwd=REPO, capture_output=True, text=True,
                              check=True).stdout.split())
    for tag in {"v2.6.7", "v2.7.0", "v2.7.8", "v2.8.0"} & real:
        assert (tmp_path / "facts/tags" / tag / MANIFEST).exists(), tag
    assert not (tmp_path / "facts/tags/v2.6.6").exists()


def test_the_script_and_the_rules_begin_with_the_same_release():
    assert re.search(r"^first=(\S+)", facts_script(), re.M).group(1) == status.HISTORY_FROM
    assert os.path.exists(os.path.join(UPGRADE, "status-facts.sh"))
