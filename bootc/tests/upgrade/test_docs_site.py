# SPDX-License-Identifier: GPL-3.0-or-later
"""The documentation site of the releases (k4all#542): the text of a release from its tag, the
errata, the list of the releases, and what is looked at before anything is published.
test_docs_site_branch.py has the scripts and the workflow."""

import json
import os
import subprocess

import pytest
import yaml

from conftest import REPO
from planner import UPGRADE  # noqa: F401 - the folder of docs_site is in the path with it

from docs_site import BASE, HOST, STATUS, Problem, branch, built, errata, html_pages, markdown
from docs_site import releases, text
from docs_site.tag_files import MainFiles, TagFiles

with open(os.path.join(REPO, "docs-site", "pages.yaml"), encoding="utf-8") as fh:
    LISTS = yaml.safe_load(fh)
ERRATA = errata.read(os.path.join(REPO, "docs", "errata"))
GITHUB = "https://github.com/gpillon/k4all"


# --- Markdown -----------------------------------------------------------------------------------
PAGE = """# Networking

Before all.

## One `k4all-cni-switch` (from v2.8.0)

Text.

```bash
# not a heading
kubectl get x   # nor this
```

### A part

More.

  ~~~
  ## in a list, and in code
  ~~~

## [A link](x.md) and **bold**

End.

## A part
"""


def test_the_sections_of_a_page():
    found = [(one.name, one.anchor, one.level) for one in markdown.sections(PAGE)]
    assert found == [("Networking", "networking", 1),
                     ("One k4all-cni-switch (from v2.8.0)", "one-k4all-cni-switch-from-v280", 2),
                     ("A part", "a-part", 3), ("A link and bold", "a-link-and-bold", 2),
                     ("A part", "a-part-1", 2)]
    lines = PAGE.split("\n")
    one = markdown.sections(PAGE)[1]
    assert lines[one.start].startswith("## One") and lines[one.end].startswith("## [A link]")


@pytest.mark.parametrize("line, opens", [
    ("```", True), ("```yaml", True), ("   ```", True), ("> ```bash", True), ("~~~~", True),
    ("``` a ` b", False), ("``not``", False), ("text ```", False)])
def test_what_opens_a_block_of_code(line, opens):
    if opens:
        with pytest.raises(Problem, match="begins in line 2 and has no end"):
            markdown.code_lines(["text", line, "# x"])
    else:
        assert not any(markdown.code_lines(["text", line, "# x"]))


def test_a_block_of_code_ends_only_at_its_own_mark():
    lines = ["````", "```", "# x", "~~~", "````` ", "# y"]
    assert markdown.code_lines(lines) == [True] * 5 + [False]


@pytest.mark.parametrize("given, seen", [
    ("[a](x.md)", ["x.md"]), ("[`a`](x.md#b \"t\")", ["x.md#b"]), ("[a\nb](x.md)", ["x.md"]),
    ("`[a](x.md)`", []), ("```\n[a](x.md)\n```", []), ("<https://a.b/c>", ["https://a.b/c"]),
    ("<node>", []), ("a ` alone\n\n[a](x.md) ` b", ["x.md"]), ("[a](b_(c).md)", ["b_(c).md"])])
def test_links_are_found_and_code_stays(given, seen):
    found = []
    assert markdown.with_links(given, lambda link: found.append(link) or link) == given
    assert found == seen


# --- errata ----------------------------------------------------------------------------------------------
def erratum(name="x.md", versions=">=2.8.0 <=2.8.2", page="networking", action="notice",
            title="A title", body="The text.", **more):
    fields = {"versions": versions, "page": page, "action": action, "title": title, **more}
    return errata.parse(name, "---\n%s\n---\n%s\n" % (
        "\n".join("%s: %s" % (key, json.dumps(value)) for key, value in fields.items()), body))


def applied(*files, version=(2, 8, 1), pages=None):
    return errata.apply(files, pages or {"networking": PAGE}, version)


def test_a_notice_is_a_box_under_the_heading():
    pages, done = applied(erratum(section="A part", title="a <b> & c", body="See [x](nfs.md).")
                          ._replace(section="#a-part"))
    assert '### A part\n\n<aside class="notice" aria-label="Notice">\n<p class="notice-title">' \
        'a &lt;b&gt; &amp; c</p>\n\nSee [x](nfs.md).\n\n</aside>\n\n\nMore.' in pages["networking"]
    assert done == [errata.Done("networking", "a-part", "notice", "a <b> & c", "See [x](nfs.md).")]


def test_a_notice_for_the_page_is_under_its_title():
    pages, [done] = applied(erratum())
    assert pages["networking"].startswith("# Networking\n\n<aside") and done.anchor is None


def test_replace_takes_the_place_of_a_section_with_its_parts():
    named = "One `k4all-cni-switch` (from v2.8.0)"
    for section in (named, named.replace("`", ""), "#one-k4all-cni-switch-from-v280"):
        page = applied(erratum(section=section, action="replace", body="New."))[0]["networking"]
        # the heading stays, so every link to it still works
        assert "## One `k4all-cni-switch` (from v2.8.0)\n\n" in page and "\n\nNew.\n" in page
        assert "corrected after the release" in page
        assert "### A part" not in page and "not a heading" not in page
        assert "## [A link](x.md) and **bold**\n\nEnd." in page


def test_replace_takes_the_place_of_a_page():
    page = applied(erratum(action="replace", body="## Only\n\nthis"))[0]["networking"]
    assert page.startswith("# Networking\n\n<p class=") and page.rstrip().endswith("## Only\n\nthis")
    assert "Before all" not in page


def test_add_puts_a_section_after_the_named_one():
    pages, [done] = applied(erratum(section="One k4all-cni-switch (from v2.8.0)", action="add",
                                    title="A new `one`", body="Text."))
    names = [one.name for one in markdown.sections(pages["networking"])]
    assert names == ["Networking", "One k4all-cni-switch (from v2.8.0)", "A part", "A new one",
                     "A link and bold", "A part"]
    assert done.anchor == "a-new-one"


def test_add_makes_a_page_that_the_release_did_not_have():
    pages, _ = applied(erratum(page="nfs", action="add", title="NFS", body="Text."))
    assert pages["nfs"].startswith("# NFS\n\n") and pages["networking"] == PAGE
    with pytest.raises(Problem, match="v2.8.1 has the page networking already"):
        applied(erratum(action="add"))


def test_one_version_goes_before_a_range_and_a_range_before_the_page():
    a_range = erratum("range.md", section="A link and bold", body="range", action="replace")
    one = erratum("one.md", "2.8.1", section="A link and bold", body="one", action="replace")
    pages, done = applied(a_range, one)
    assert "\none\n" in pages["networking"] and "range" not in pages["networking"]
    assert len(done) == 1
    pages, _ = applied(a_range, one, version=(2, 8, 2))
    assert "\nrange\n" in pages["networking"]
    assert applied(a_range, one, version=(2, 8, 3)) == ({"networking": PAGE}, [])


@pytest.mark.parametrize("versions", [">=2.8.0", "2.8.1"])
def test_two_of_one_rank_for_one_place_stop_it(versions):
    files = [erratum(name, versions, section=section) for name, section in (
        ("a.md", "A link and bold"), ("b.md", "#a-link-and-bold"))]
    with pytest.raises(Problem, match="a.md and b.md are both for the section .* in v2.8.1"):
        applied(*files)
    # another section, or the page itself, is another place
    applied(files[0], erratum("c.md", versions), erratum("d.md", versions, section="#a-part"))


def test_a_section_and_a_page_that_are_not_there_stop_it():
    with pytest.raises(Problem, match='x.md: v2.8.1 has no section "not a heading" in the page networking'):
        applied(erratum(section="not a heading"))       # it is in a block of code
    with pytest.raises(Problem, match="x.md: v2.8.1 has no page nfs"):
        applied(erratum(page="nfs"))
    with pytest.raises(Problem, match='2 times. Name it by its anchor: "#a-part" or "#a-part-1"'):
        applied(erratum(section="A part"))
    # and for a release that the file is not for, nothing has to be there
    assert applied(erratum(page="nfs"), version=(2, 9, 0))[1] == []


def test_a_section_has_to_be_in_the_release_and_not_in_another_file():
    with pytest.raises(Problem, match='no section "Only"'):
        applied(erratum("a.md", section="Only"),
                erratum("b.md", action="replace", body="## Only\n\nthis"))


@pytest.mark.parametrize("broken, why", [
    ("versions: 1", "does not begin with ---"),
    ("---\nversions: \"2.8.1\"\npage: x\n", "the fields have no end"),
    ("---\na: [\n---\nx", "cannot be read"), ("---\n- a\n---\nx", "has no fields"),
    ("---\nversion: \"2.8.1\"\n---\nx", "nothing knows the field version"),
    ("---\nversions: \"2.8.1\"\npage: x\naction: notice\n---\nx", "the field title is missing"),
    ("---\nversions: \"2.8.1\"\npage: x\naction: note\ntitle: t\n---\nx", "action is note"),
    ("---\nversions: \"2.8.1\"\npage: x\naction: notice\ntitle: t\n---\n\n", "has no text"),
    ("---\nversions: \"2.8.1\"\npage: x\naction: add\ntitle: t\n---\n```\nx", "in line 1 and has no end"),
    ("---\nversions: \"2.8\"\npage: x\naction: add\ntitle: t\n---\nx", 'versions is "2.8"'),
    ("---\nversions: \"2.8.0 - 2.8.2\"\npage: x\naction: add\ntitle: t\n---\nx", "or a range"),
    ("---\nversions: \"~2.8.0\"\npage: x\naction: add\ntitle: t\n---\nx", "or a range")])
def test_a_file_that_is_not_clear_stops_it(broken, why):
    with pytest.raises(Problem, match="bad.md") as told:
        errata.parse("bad.md", broken)
    assert why in str(told.value)


@pytest.mark.parametrize("versions, inside, outside", [
    ("2.8.1", [(2, 8, 1)], [(2, 8, 0), (2, 8, 10)]), ("v2.8.1", [(2, 8, 1)], [(2, 8, 2)]),
    (">=2.8.0 <2.9.0", [(2, 8, 0), (2, 8, 10)], [(2, 7, 9), (2, 9, 0)]),
    (">2.8.0", [(2, 8, 1), (3, 0, 0)], [(2, 8, 0)]), ("<= 2.8.2", [(2, 8, 2)], [(2, 8, 3)])])
def test_which_releases_a_file_is_for(versions, inside, outside):
    one = erratum(versions=versions)
    assert all(errata.holds(one, version) for version in inside)
    assert not any(errata.holds(one, version) for version in outside)
    assert errata.without_end(one) is (versions == ">2.8.0")


# --- the text of a release -------------------------------------------------------------------------------------
LIST = {"users": [{"group": "Network", "pages": [
            {"page": "install", "label": "Install", "question": "How?"},
            {"page": "networking", "label": "Networking", "question": "Which address?"},
            {"page": "nfs", "label": "NFS", "question": "Where?"}]}],
        "developers": ["README", "releasing"], "install": ["Install it"],
        "developerSections": {"networking": ["How it is made"]}, "deadLinks": []}
README = "# k4all\n\n## What\n\nx\n\n## Install it\n\n### Which\n\n[n](docs/networking.md)\n\n## Build\n\ny\n"
NOTES = "v2.8.1 is new, with [a guide](../networking.md).\n\n### Before\n\nx\n\n### Known issue: it is slow\n\ny\n"


class Tag:
    """The files of a tag that does not exist."""

    def __init__(self, files, tag="v2.8.1"):
        self.tag, self.files, self.paths = tag, files, frozenset(files)

    def read(self, path):
        return self.files[path]


def old_form(**pages):
    return Tag({"README.md": README, "CONTRIBUTING.md": "# How\n\n## Tests\n", "LICENSE": "",
                "docs/README.md": "# Index\n", "docs/releasing.md": "# Releasing\n\n## Stop\n",
                "docs/adr/0001-x.md": "# X\n", "docs/release-notes/v2.8.1.md": NOTES,
                "docs/release-notes/v2.8.0.md": "old\n", "docs/release-notes/v2.9.0.md": "later\n",
                "docs/release-notes/README.md": "# How notes are made\n", "docs/nfs.md": "# NFS\n",
                **{"docs/%s.md" % name: page for name, page in pages.items()}})


def new_form(networking):
    return Tag({"README.md": README, "docs/user/networking.md": networking, "docs/user/nfs.md": "# NFS\n",
                "docs/user/brand-new.md": "# Brand new\n", "docs/user/README.md": "# Index\n",
                "docs/development/releasing.md": "# Releasing\n\n## Stop\n", "docs/README.md": "# I\n",
                "docs/release-notes/v2.8.4.md": "[g](../user/networking.md)\n"}, "v2.8.4")


def link(target, tag=None, page="networking", source=None):
    """(where a link of a page leads, the dead ones)."""
    networking = "# Networking\n\n## Here\n\n## How it is made\n\n### Deep\n"
    tag = tag or old_form(networking=networking)
    made = text.make(tag, LIST, [])
    pages = {**text.pages_of(tag, LIST), **text.notes_of(tag), "install": text.install_of(tag, LIST)}
    links = text.Links(tag, pages, LIST["deadLinks"])
    assert made.dead == []
    return links.change(target, page, source or pages[page].source), links.dead


@pytest.mark.parametrize("target, leads", [
    ("nfs.md", "../nfs/"), ("#here", "../networking/#here"), ("../README.md#which", "../install/#which"),
    (GITHUB + "/blob/main/docs/nfs.md", "../nfs/"), (GITHUB + "/blob/v2.8.1/docs/nfs.md", "../nfs/"),
    ("release-notes/v2.8.0.md", "../release-notes/v2.8.0/"),
    # what the site does not have is on GitHub, as it was
    ("releasing.md#stop", GITHUB + "/blob/v2.8.1/docs/releasing.md#stop"),
    ("adr/0001-x.md", GITHUB + "/blob/v2.8.1/docs/adr/0001-x.md"), ("adr", GITHUB + "/tree/v2.8.1/docs/adr"),
    ("../CONTRIBUTING.md#tests", GITHUB + "/blob/v2.8.1/CONTRIBUTING.md#tests"),
    ("../README.md#build", GITHUB + "/blob/v2.8.1/README.md#build"),
    ("release-notes/README.md", GITHUB + "/blob/v2.8.1/docs/release-notes/README.md"),
    (GITHUB + "/blob/main/LICENSE", GITHUB + "/blob/v2.8.1/LICENSE"),
    # a part for developers of a page for users, and what is in it
    ("#how-it-is-made", GITHUB + "/blob/v2.8.1/docs/networking.md#how-it-is-made"),
    ("networking.md#deep", GITHUB + "/blob/v2.8.1/docs/networking.md#deep"),
    # and the others stay
    (GITHUB + "/blob/v2.7.8/docs/nfs.md", GITHUB + "/blob/v2.7.8/docs/nfs.md"),
    (GITHUB + "/issues/99", GITHUB + "/issues/99"), ("mailto:a@b.c", "mailto:a@b.c")])
def test_where_a_link_leads(target, leads):
    assert link(target) == (leads, [])


@pytest.mark.parametrize("target, why", [
    ("gone.md", "v2.8.1 has no docs/gone.md"), ("nfs.md#gone", "the page nfs has no #gone"),
    ("releasing.md#gone", "docs/releasing.md has no #gone"), ("../../x", "v2.8.1 has no ../x")])
def test_a_dead_link_is_told(target, why):
    assert link(target)[1] == [("networking", target, why)]


def test_a_dead_link_with_a_reason_is_let_through(monkeypatch):
    monkeypatch.setitem(LIST, "deadLinks", [{"release": "v2.8.1", "page": "networking", "target": "nfs.md#gone",
                                             "reason": "x"}])
    assert link("nfs.md#gone") == ("../nfs/", [])
    assert link("nfs.md#lost")[1] and link("nfs.md#gone", page="nfs")[1]


def test_a_link_deep_in_the_site_goes_up():
    assert link("../nfs.md", page="release-notes/v2.8.1")[0] == "../../nfs/"


def test_only_pages_for_users_are_on_the_site():
    made = text.make(old_form(networking="# Networking\n\n## How it is made\n\n## Here\n"), LIST, [])
    assert set(made.pages) == {"", "install", "known-problems", "networking", "nfs",
                               "release-notes/v2.8.0", "release-notes/v2.8.1"}
    assert "How it is made" not in made.pages["networking"][1] and "## Here" in made.pages["networking"][1]
    assert "## Build" not in made.pages["install"][1] and "### Which" in made.pages["install"][1]
    menu = json.dumps(made.sidebar)
    assert "releasing" not in menu and menu.count(GITHUB) == 1


def test_a_page_that_nobody_put_on_a_side_stops_it():
    with pytest.raises(Problem, match="v2.8.1 has the page docs/new-one.md, and .* users or for developers"):
        text.make(old_form(networking="# N\n", **{"new-one": "# New\n"}), LIST, [])
    with pytest.raises(Problem, match="v2.8.1 has the page docs/secret/x.md"):
        text.make(old_form(networking="# N\n", **{"secret/x": "# New\n"}), LIST, [])


def test_a_release_with_docs_user_has_the_same_addresses():
    page = ("# Networking\n\n[a](nfs.md) [b](../development/releasing.md#stop) [c](README.md) "
            "[d](https://github.com/gpillon/k4all/blob/main/docs/nfs.md) [e](../release-notes/v2.8.4.md)\n")
    made = text.make(new_form(page), LIST, [erratum(versions="2.8.4", body="See [x](nfs.md).")])
    assert made.dead == []
    # the folder decides: a page that no list has is there, and one of development is not
    assert set(made.pages) == {"", "install", "known-problems", "networking", "nfs", "brand-new",
                               "release-notes/v2.8.4"}
    assert ("[a](../nfs/) [b](%s/blob/v2.8.4/docs/development/releasing.md#stop) [c](../) [d](../nfs/) "
            "[e](../release-notes/v2.8.4/)" % GITHUB) in made.pages["networking"][1]
    assert "See [x](../nfs/)." in made.pages["networking"][1]
    assert "[g](../../networking/)" in made.pages["release-notes/v2.8.4"][1]
    assert [row["label"] for row in made.sidebar] == ["Start", "Known problems", "Network", "More",
                                                      "Release notes", "Develop k4all"]


# --- pages of another release, or of main --------------------------------------------------------------------------------
def take(name="t.md", versions=">=2.8.0 <=2.8.2", origin="main", pages=("addons/hangar",)):
    return errata.parse(name, "---\nversions: %s\naction: take\nfrom: %s\npages: [%s]\n---\nCompared.\n" % (
        json.dumps(versions), origin, ", ".join(pages)))


WITH_ADDONS = {**LIST, "users": LIST["users"] + [{"group": "Addons", "parts": [
    {"part": "Made for k4all", "pages": [{"page": "addons/hangar", "label": "Hangar"}]},
    {"part": "From other projects", "pages": [{"page": "addons/calico", "label": "Calico"}]}]}]}
HANGAR = "# Hangar\n\nSee [the network](../networking.md#here) and [Calico](calico.md)" \
    " and [why](../adr/0009-y.md).\n\n## Here\n"


def main_files(**pages):
    tag = old_form(networking="# New\n\n## Here\n\n[Hangar](addons/hangar.md)\n", **{
        "addons/hangar": HANGAR, "addons/calico": "# Calico\n", "adr/0009-y": "# Y\n", **pages})
    tag.tag = "main"
    return tag


def made_with(*files, main=None):
    tag = old_form(networking="# Networking\n\n## Here\n")
    return text.make(tag, WITH_ADDONS, list(files), lambda origin: main or main_files())


def test_a_page_of_main_comes_to_a_release_before_the_other_files():
    made = made_with(take(pages=("addons/hangar", "addons/calico")),
                     erratum(page="addons/hangar", section="Here"))
    assert made.dead == []
    page = made.pages["addons/hangar"][1]
    assert "](../../networking/#here)" in page and "](../../addons/calico/)" in page and "A title" in page
    # what the tag does not have is where the page is from
    assert "https://github.com/gpillon/k4all/blob/main/docs/adr/0009-y.md" in page
    assert made.pages["networking"][0] == "Networking"
    [addons] = [row for row in made.sidebar if row["label"] == "Addons"]
    assert [(part["label"], [one["slug"] for one in part["items"]]) for part in addons["items"]] == [
        ("Made for k4all", ["addons/hangar"]), ("From other projects", ["addons/calico"])]


def test_a_page_of_main_can_lead_to_a_folder_that_the_release_does_not_have():
    main = Tag({**main_files(**{"addons/hangar": "# Hangar\n\n[all](../../examples)\n"}).files, "examples/one.json": ""},
               "main")
    made = made_with(take(), main=main)
    assert made.dead == []
    assert "[all](https://github.com/gpillon/k4all/tree/main/examples)" in made.pages["addons/hangar"][1]


def test_a_page_takes_the_place_of_the_one_of_the_tag():
    made = made_with(take(pages=("networking", "addons/hangar", "addons/calico")))
    assert made.pages["networking"][0] == "New" and "](../addons/hangar/)" in made.pages["networking"][1]


def test_a_page_that_leads_to_one_that_was_not_taken_is_told():
    assert [(page, target) for page, target, _ in made_with(take()).dead] == [("addons/hangar", "calico.md")]


def test_one_release_goes_before_a_range_and_two_of_one_rank_stop_it():
    files = [take("a.md"), take("b.md", versions="2.8.1", origin="v2.8.3")]
    assert errata.takes(files, (2, 8, 1))["addons/hangar"].origin == "v2.8.3"
    assert errata.takes(files, (2, 8, 0))["addons/hangar"].origin == "main"
    assert errata.takes(files, (2, 8, 3)) == {}
    with pytest.raises(Problem, match="a.md and b.md both take the page addons/hangar"):
        errata.takes([take("a.md"), take("b.md")], (2, 8, 1))


@pytest.mark.parametrize("change, why", [
    ({"origin": "2.8.3"}, "from is 2.8.3"), ({"pages": ()}, "field pages is missing"),
    ({"versions": "x"}, "versions is")])
def test_a_take_that_is_not_clear_stops_it(change, why):
    with pytest.raises(Problem, match=why):
        take(**change)
    with pytest.raises(Problem, match="main has no page nfs-x for users"):
        made_with(take(pages=("nfs-x",)))


def test_a_change_of_a_taken_page_builds_its_releases_again():
    def sources(**pages):
        main = main_files(**pages)
        return [releases.source("v%d.%d.%d" % version, "commit", [take()], "made", text.taken(
            [take()], version, WITH_ADDONS, lambda origin: main)) for version in ((2, 8, 1), (2, 8, 3))]
    before = sources()
    assert sources(**{"addons/calico": "# Other\n"}) == before
    after = sources(**{"addons/hangar": "# Other\n"})
    assert after[0] != before[0] and after[1] == before[1]


def test_what_is_in_a_release_comes_from_its_manifest():
    tag = old_form(networking="# N\n")
    tag.files["bootc/overlay/usr/local/share/k4all-release.yaml"] = json.dumps({"spec": {"components": {
        "calico": {"version": "v3.1"}, "traefik": {"version": "43.1", "type": "helm"},
        "hangar": {"version": "v0.3.1", "featureGate": "virt"}, "velero": {"version": "1", "management": "Removed"}}}})
    tag.paths = frozenset(tag.files)
    with open(os.path.join(REPO, "docs-site", "components.yaml"), encoding="utf-8") as opened:
        words = yaml.safe_load(opened)
    page = text.make(tag, LIST, [], words=words).pages["in-this-release"][1]
    assert "| Calico | 3.1 |" in page and "| Traefik | chart 43.1 |" in page and "Velero" not in page
    assert "| Hangar | 0.3.1 | Console for virtual machines | `features.virt` |" in page


def test_the_start_page_and_the_known_problems():
    tag = old_form(networking="# Networking\n\n## Here\n")
    files = [erratum(section="Here", title="It stops", body="See [x](#here)."),
             erratum("b.md", page="nfs", action="replace", title="Better", body="New.")]
    made = text.make(tag, LIST, files)
    start, problems = made.pages[""][1], made.pages["known-problems"][1]
    assert "v2.8.1 is new, with [a guide](networking/)." in start and "### Before" not in start
    assert "- [It stops](networking/#here)\n- [It is slow](release-notes/v2.8.1/#known-issue-it-is-slow)" in start
    assert '<a href="networking/">Which address?</a>' in start
    assert "## It stops\n\nSee [x](../networking/#here).\n" in problems
    assert "## Corrected after the release\n\n- [Better](../nfs/), on the page NFS" in problems
    nothing = text.make(Tag({**tag.files, "docs/release-notes/v2.8.1.md": "x\n"}), LIST, [])
    assert "No problem of this release is known" in nothing.pages["known-problems"][1]


def test_a_picture_of_another_host_becomes_a_link():
    links = text.Links(old_form(), {})
    assert links.of("[![A song](https://x.y/0.jpg)](https://x.y/v) ![B](https://x.y/b.png)", "", "README.md") \
        == "[A song](https://x.y/v) [B](https://x.y/b.png)"


@pytest.mark.parametrize("tag", ["v2.8.0", "v2.8.1", "v2.8.2"])
def test_the_releases_that_are_out(tag):
    try:
        files = TagFiles(tag, REPO)
    except Problem:
        pytest.skip("this checkout has no tags")
    made = text.make(files, LISTS, ERRATA, lambda origin: MainFiles(REPO) if origin == "main"
                     else TagFiles(origin, REPO))
    assert made.dead == []
    everything = "\n".join(page[1] for page in made.pages.values())
    assert "networking" in made.pages and "lab-runner" not in made.pages
    assert "\n### Cutting a cluster patch" not in everything and "\n### Rehearsing a release" not in everything


def test_every_page_of_docs_is_on_one_side():
    """So that whoever adds a page sees it here, and not at the next release."""
    text.own_pages(MainFiles(REPO), LISTS)      # stops at a page that is in no list
    users = {one["page"] for group in LISTS["users"] for one in text.rows_of(group)}
    assert users & set(LISTS["developers"]) == set()


# --- which releases ---------------------------------------------------------------------------------------------
def row(tag, prerelease=False, draft=False):
    return {"tag_name": tag, "prerelease": prerelease, "draft": draft, "published_at": "2026-12-26T18:32:34Z"}


def kinds(rows, latest="v2.8.1", **manifest):
    return [(one["version"], one["kind"]) for one in releases.wanted(rows, latest, manifest)]


def test_what_each_release_is_today():
    rows = [row("release", draft=True), row("v2.8.10", True), row("v2.8.2", True), row("v2.8.1"),
            row("v2.8.0"), row("v2.7.8"), row("v2.8.1-rc.1", True), row("headlamp-plugin-v0.7.2")]
    assert kinds(rows) == [("v2.8.10", "next"), ("v2.8.1", "latest"), ("v2.8.0", "before")]
    # it became Latest: the candidate before it never was, and no cluster has it
    assert kinds([row("v2.8.10")] + rows[2:], "v2.8.10") == [
        ("v2.8.10", "latest"), ("v2.8.1", "before"), ("v2.8.0", "before")]


def test_a_release_that_was_taken_back_stays():
    rows = [row("v2.9.0", True), row("v2.8.3", True), row("v2.8.2", True), row("v2.8.1")]
    assert kinds(rows, releases=[{"version": "v2.8.3", "blocked": True}], clusterPatches=[
        {"version": "v2.8.2", "blocked": True, "takenOverBy": "v2.8.3"}],
        givenUp=[{"version": "v2.9.0", "wasLatest": True}]) == [
        ("v2.9.0", "back"), ("v2.8.3", "back"), ("v2.8.1", "latest")]
    assert kinds(rows[:1] + rows[3:], givenUp=[{"version": "v2.9.0", "wasLatest": False}]) == [
        ("v2.8.1", "latest")]


@pytest.mark.parametrize("latest", ["", "v2.7.8", "v2.8.5", "nonsense"])
def test_without_a_latest_release_nothing_is_made(latest):
    with pytest.raises(Problem):
        kinds([row("v2.8.1"), row("v2.7.8")], latest)


def planned(state, folders, only=None):
    now = [{"version": "v2.8.2", "kind": "next", "date": "d", "source": "b"},
           {"version": "v2.8.1", "kind": "latest", "date": "d", "source": "a"}]
    plan = releases.plan(now, {"releases": state}, folders, only)
    assert plan["releases"] == now
    return plan["build"], plan["work"]


def test_only_what_is_missing_or_other_is_built():
    there = [{"version": "v2.8.2", "kind": "next", "date": "d", "source": "b"},
             {"version": "v2.8.1", "kind": "latest", "date": "d", "source": "a"}]
    both = {"v2.8.1", "v2.8.2"}
    assert planned([], set()) == (["v2.8.2", "v2.8.1"], True)
    assert planned(there, both) == ([], False)
    assert planned(there, {"v2.8.1"}) == (["v2.8.2"], True)
    assert planned([there[0], {**there[1], "source": "old"}], both) == (["v2.8.1"], True)
    # a release became Latest: the list changes, and nothing is built
    assert planned([there[0], {**there[1], "kind": "next"}], both) == ([], True)
    assert planned(there, both, "v2.8.1") == (["v2.8.1"], True)
    assert planned(there, both, "all") == (["v2.8.2", "v2.8.1"], True)
    with pytest.raises(Problem, match="v2.7.8 is not a release of the site"):
        planned(there, both, "v2.7.8")


def test_an_errata_file_changes_the_source_of_its_releases_alone():
    def sources(*files):
        return [releases.source(tag, "commit", files, "made") for tag in ("v2.8.1", "v2.8.3")]
    before = sources()
    after = sources(erratum())
    assert after[0] != before[0] and after[1] == before[1]
    assert sources(erratum(body="Other."))[0] != after[0]
    assert releases.source("v2.8.3", "commit", [], "other") != before[1]
    assert releases.source("v2.8.3", "moved", [], "made") != before[1]


def test_a_range_without_an_end_is_asked_about_at_a_new_release():
    files = [erratum("open.md", ">=2.8.0"), erratum("closed.md", ">=2.8.0 <=2.8.9")]
    now = [{"version": "v2.8.2"}, {"version": "v2.8.1"}]
    assert releases.to_ask(files, now, {"releases": [{"version": "v2.8.1"}]}) == [("open.md", "v2.8.2")]
    assert releases.to_ask(files, now, {"releases": now}) == releases.to_ask(files, now, {}) == []


# --- what was built ----------------------------------------------------------------------------------------------
def site(folder, **files):
    """A built site. The names are written with __ for / and _ for a dot."""
    pages = {"index.html": '<a href="networking/#here">n</a>',
             "networking/index.html": '<h2 id="here">x</h2><a href="../">s</a><a href="%s">l</a>'
             '<a href="%s/">all</a><a href="https://x.y/">o</a>' % (STATUS, BASE), **files}
    for name, content in pages.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    return folder


def test_a_good_site_has_nothing_wrong(tmp_path):
    assert built.look(site(tmp_path), "v2.8.1") == []


@pytest.mark.parametrize("name, content, why", [
    ("a.html", '<a href="gone/">x</a>', "a.html has a dead link: gone/"),
    ("a.html", '<a href="networking/#gone">x</a>', "an anchor that is not there: networking/#gone"),
    ("a.html", '<a href="%s/v2.8.0/x/">x</a>' % BASE, "has a dead link"),
    ("a.html", '<a href="%s%s/v2.8.1/y/">x</a>' % (HOST, BASE), "has a dead link"),
    ("a.html", '<script src="https://x.y/z.js"></script>', "a.html loads https://x.y/z.js"),
    ("a.html", '<script src="//x.y/z.js"></script>', "a.html loads //x.y/z.js"),
    ("a.html", '<img srcset="https://x.y/a.png 2x">', "a.html loads"),
    ("a.html", '<link rel="stylesheet" href="https://x.y/a.css">', "a.html loads"),
    ("a.css", "@import 'https://x.y/a.css';", "a.css loads something"),
    ("a.css", "a{background:url(//x.y/a.png)}", "a.css loads something"),
    ("a.php", "x", "a.php is no kind of file"), ("a", "x", "a is no kind of file"),
    (".htaccess", "x", ".htaccess does not belong"), ("a b.html", "x", "does not belong"),
    ("big.js", "x" * (built.SIZE + 1), "big.js has 5000001 bytes")])
def test_what_does_not_belong_into_a_site_is_told(tmp_path, name, content, why):
    [told] = built.look(site(tmp_path, **{name: content}), "v2.8.1")
    assert why in told


def test_a_link_in_the_file_system_and_an_empty_folder_are_told(tmp_path):
    site(tmp_path / "a")
    os.symlink("/etc/passwd", tmp_path / "a" / "x.txt")
    assert built.look(tmp_path / "a", "v2.8.1") == ["x.txt does not belong into a site"]
    (tmp_path / "b").mkdir()
    assert built.look(tmp_path / "b", "v2.8.1") == ["it has no start page"]


# --- the content of the branch --------------------------------------------------------------------------------------
def entry(version, kind, source="new"):
    return {"version": version, "kind": kind, "date": "2026-12-25", "source": source}


def assembled(tmp_path, plan, before=None):
    output = tmp_path / ("out%d" % len(list(tmp_path.iterdir())))
    output.mkdir()
    branch.assemble(plan, before or tmp_path / "nothing", tmp_path / "new", output)
    assert branch.look(output) == []
    return output


def test_the_branch_has_the_releases_the_list_and_the_ways_to_them(tmp_path):
    for version in ("v2.8.1", "v2.8.2"):
        site(tmp_path / "new" / version)
    releases_now = [entry("v2.8.2", "next"), entry("v2.8.1", "latest")]
    first = assembled(tmp_path, {"releases": releases_now, "build": ["v2.8.1", "v2.8.2"]})
    listed = json.loads((first / "versions.json").read_text())
    assert (listed["latest"], listed["next"]) == ("v2.8.1", "v2.8.2")
    assert listed["releases"][1] == {**releases_now[1], "pages": ["networking"]}
    assert json.loads((first / "versions.js").read_text().partition("= ")[2].rstrip(";\n"))["releases"]
    assert '"../../v2.8.1/networking/"+location.search+location.hash' in \
        (first / "latest" / "networking" / "index.html").read_text()
    assert '"../v2.8.2/"' in (first / "next" / "index.html").read_text()
    assert 'href="v2.8.1/"' in (first / "index.html").read_text()

    # v2.8.2 becomes Latest: its pages are the same files, and only the ways change
    (tmp_path / "new").rename(tmp_path / "gone")
    then = assembled(tmp_path, {"releases": [entry("v2.8.2", "latest", "x"), entry("v2.8.1", "before", "x")],
                                "build": []}, first)
    assert "v2.8.2/networking" in (then / "latest" / "networking" / "index.html").read_text()
    assert not (then / "next").exists()
    # and the source is the one of the last build
    assert {one["source"] for one in json.loads((then / "versions.json").read_text())["releases"]} == {"new"}


def test_nothing_is_taken_that_nobody_asked_for(tmp_path):
    site(tmp_path / "new" / "v2.8.1")
    site(tmp_path / "new" / "v9.9.9")
    with pytest.raises(Problem, match="nobody asked for v9.9.9"):
        assembled(tmp_path, {"releases": [entry("v2.8.1", "latest")], "build": ["v2.8.1"]})


def test_a_release_that_was_not_built_or_has_a_fault_stops_it(tmp_path):
    plan = {"releases": [entry("v2.8.1", "latest")], "build": ["v2.8.1"]}
    with pytest.raises(Problem, match="v2.8.1 was not built"):
        assembled(tmp_path, plan)
    with pytest.raises(Problem, match="v2.8.1 is not on the branch"):
        assembled(tmp_path, {**plan, "build": []})
    site(tmp_path / "new" / "v2.8.1", **{"a.html": '<script src="https://x.y/z.js"></script>'})
    with pytest.raises(Problem, match="v2.8.1: a.html loads"):
        assembled(tmp_path, plan)


def test_the_small_pages_load_nothing_and_lead_somewhere():
    for page in (html_pages.releases([entry("v2.8.1", "back")]), html_pages.not_found(),
                 html_pages.not_here(), html_pages.leads_on("a/b", "v2.8.1")):
        seen = built._Page(page)
        assert seen.links and not [one for one in seen.loads if not one.startswith("data:")]


# --- the project ------------------------------------------------------------------------------------------------------
def test_the_address_is_in_one_place():
    names = subprocess.run(["git", "-C", REPO, "ls-files", "docs-site", "bootc/upgrade/docs_site",
                            "bootc/upgrade/docs-site*"], capture_output=True, text=True, check=True).stdout.split()
    assert names
    found = []
    for name in names:
        with open(os.path.join(REPO, name), encoding="utf-8") as opened:
            if "gpillon.github.io" in opened.read() and not name.endswith("package-lock.json"):
                found.append(name)
    assert found == ["bootc/upgrade/docs_site/__init__.py"]


def test_the_packages_are_pinned():
    with open(os.path.join(REPO, "docs-site", "package.json"), encoding="utf-8") as opened:
        package = json.load(opened)
    assert set(package) <= {"name", "private", "type", "scripts", "dependencies"}
    assert all(version[0].isdigit() for version in package["dependencies"].values())
    with open(os.path.join(REPO, "docs-site", "package-lock.json"), encoding="utf-8") as opened:
        lock = json.load(opened)["packages"]
    assert lock[""]["dependencies"] == package["dependencies"]
    assert all(one["resolved"].startswith("https://registry.npmjs.org/") and one["integrity"]
               for name, one in lock.items() if name)
