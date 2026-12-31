"""The addresses in docs/ that somebody else has: a page, or a heading of it.

A release that is out keeps its texts for ever: the messages of its tools, its
add-on, its notes. Many name a page of docs/ on main, or a heading there. GitHub
has no redirect for a heading. So a heading that a release names stays, also when
its text moves to another page: then it has one sentence and a link.

The releases are read from their tags. What other repositories name is in
ELSEWHERE, because no test asks the network.
"""

import collections
import functools
import os
import re
import subprocess

import pytest
import yaml

from conftest import REPO, ku
from test_graph import missing_tag

# What a release brings to a node, to its ISO or to its page on GitHub.
SHIPPED = ["bootc/overlay", "bootc/systemd", "bootc/iso", "bootc/scripts",
           "bootc/upgrade/releases.yaml", "bootc/upgrade/release-body*.md", "k4all-anaconda-addon",
           "headlamp-plugin/plugin/src", "docs/release-notes/v*.md",
           ":!k4all-anaconda-addon/tests", ":!*.test.ts", ":!*.test.tsx"]
# For who makes releases and lends a lab. These texts change together with the pages.
OURS = ["bootc/upgrade", "bootc/tests/lab", ".github", "CONTRIBUTING.md"]

# (page, heading or #anchor, who names it). Take a line out only when no cluster can run that any more.
ELSEWHERE = [
    ("docs/upgrades.md", "Drains that never end",
     "k4all-operator from v0.5.7: the message of a drain that a budget stops"),
    ("docs/upgrades.md", "Pods that declare no controller",
     "k4all-operator from v0.5.8: the message of a drain that such a pod stops"),
    ("docs/networking.md", "#a-cni-change-that-stopped-half-way-on-v27x",
     "k4all-operator from v0.8.2: docs/cni-and-main-bridge.md"),
    ("docs/upgrades.md", "#kubelets-cri-endpoint-the-hop-into-v272", "the wiki: Upgrading k4all (v2.x)"),
    ("docs/upgrades.md", "#cilium-with-one-control-plane-before-the-hop-into-v272",
     "the wiki: Upgrading k4all (v2.x)"),
]

PAGE = r"docs/(?:[\w-]+/)*[\w.-]+\.md"
# how our own files name a heading after the page: *Title*, "Title", or Title at the end of a string or of brackets
TITLE = re.compile(r'''[,:]? \(?(?:and )?(?:\\?"([^"\\%{]+)\\?"|\*\*?([^*%{]+)\*)|, ([A-Z][^"()*%{\\/]+)(?=[")])''')
ADDRESS = re.compile(r"(?:([\w.-]+)/blob/([^/\s]+)/)?\b(%s)(?:#([\w-]+))?" % PAGE)
CONSTANT = re.compile(r"\b([A-Z][A-Z0-9_]+) = '([^'\n]*%s)'" % PAGE)
STRING_GOES_ON = re.compile(r"""(["'`])[ \t]*[\\+]?[ \t]*\n\s*\1""")
LINE_END = re.compile(r"""[ \t]*\\?\n\s*(?:(?:\#+|//+|\*)(?=\s))?""")
QUOTES = r"""[\s,:(*"'`\\]*"""


def git(*args, stdin=None):
    return subprocess.run(["git", "-C", REPO, *args], input=stdin, capture_output=True, check=False)


# --- headings ------------------------------------------------------------------------------------
def prose(text):
    """A page without its blocks of code."""
    return re.sub(r"(?ms)^ *(```+|~~~+).*?^ *\1 *$", "", text)


def headings(text):
    """The headings of a page as a reader sees them."""
    out = []
    for title in re.findall(r"(?m)^#{1,6} (.*)$", prose(text)):
        title = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", title)
        out.append(title.replace("`", "").replace("*", "").strip())
    return out


def anchors(titles):
    """GitHub's addresses of these headings. The second one with the same text gets -1."""
    out, seen = [], collections.Counter()
    for title in titles:
        name = re.sub(r"[^\w -]", "", title.lower()).replace(" ", "-")
        out.append(name + ("-%d" % seen[name] if seen[name] else ""))
        seen[name] += 1
    return out


def short(title):
    """People leave out what is in brackets at the end: "Node settings (from v2.7.0)"."""
    return re.sub(r" \([^()]*\)$", "", title)


@functools.cache
def page_at(page, tag=None):
    """A page in the working tree, or in a release. None: there is no such page."""
    if tag:
        return files(["%s:%s" % (tag, page)])["%s:%s" % (tag, page)]
    try:
        with open(os.path.join(REPO, page), encoding="utf-8") as fh:
            return fh.read()
    except FileNotFoundError:
        return None


@functools.cache
def titles_at(page, tag=None):
    return headings(page_at(page, tag))


def wrong(page, part="", tag=None):
    """What is wrong with an address: a page, with a heading, an "#anchor" or neither."""
    where = "%s in %s" % (page, tag) if tag else page
    if page_at(page, tag) is None:
        return "there is no %s" % where
    titles = titles_at(page, tag)
    if part.startswith("#"):
        found = part[1:] in anchors(titles)
    else:
        found = not part or any(part in (title, short(title)) for title in titles)
    return None if found else "%s has no heading for %s" % (where, part)


# --- what a text names ---------------------------------------------------------------------------
def in_one_line(text):
    """Without the line ends in a comment, or in a string that goes on in the next line."""
    return re.sub(r"\s+", " ", LINE_END.sub(" ", STRING_GOES_ON.sub(" ", text)))


def quoted(text):
    """The headings that a text names after a page, also those that no page has: {(page, heading)}."""
    text, out = in_one_line(text), set()
    for match in ADDRESS.finditer(text):
        title = TITLE.match(text, match.end())
        while title:
            out.add((match[3], next(filter(None, title.groups()))))
            title = TITLE.match(text, title.end())
    return out


def named(text, titles_of, constants=()):
    """Every address of docs/ in a text: {(page, "" or "#anchor" or heading)}.

    titles_of(page) is the page as it was with this text, or None. So a heading that is only
    named, as in `see docs/upgrades.md, *Node settings*`, is known without a rule for quotes."""
    for name, value in dict(constants).items():
        text = text.replace("${%s}" % name, value)
    text = in_one_line(text)
    out = set()
    for match in ADDRESS.finditer(text):
        repo, ref, page, anchor = match.groups()
        if repo and (repo, ref) != ("k4all", "main"):
            continue            # another repository, or the page as a release has it: that stays
        titles = titles_of(page)
        if titles is None:
            continue            # it was never there: another project's page
        out.add((page, "#" + anchor if anchor else ""))
        names = sorted({n for title in titles for n in (title, short(title))}, key=len, reverse=True)
        out |= {(page, name) for name in names if text.endswith(name + " (", 0, match.start())}
        follows = re.compile(r"%s(?:and )?%s(%s)(?!\w)" % (QUOTES, QUOTES, "|".join(map(re.escape, names))))
        name = follows.match(text, match.end()) if names else None
        while name:
            out.add((page, name[1]))
            name = follows.match(text, name.end())
    return out


# --- the released files --------------------------------------------------------------------------
def versions():
    with open(os.path.join(REPO, "bootc", "upgrade", "releases.yaml"), encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    return [entry["version"] for entry in data["releases"] + (data.get("clusterPatches") or [])]


def has_tag(version):
    return bool(git("rev-parse", "-q", "--verify", "refs/tags/" + version).stdout)


def tagged(listed, has_tag):
    """The releases that have a tag. Those after the last tag are being made, and need none."""
    listed = sorted(listed, key=ku.parse_version)
    out = [version for version in listed if has_tag(version)]
    for version in listed[:listed.index(out[-1]) if out else 1]:
        if version not in out:
            missing_tag(version)
    return out


def files(names):
    """{name: text} of names such as v2.8.0:docs/upgrades.md, None for what is not there."""
    out, data = {}, git("cat-file", "--batch", stdin="\n".join(names).encode() + b"\n").stdout
    for name in names:
        head, data = data.split(b"\n", 1)
        if head.endswith(b" missing"):
            out[name] = None
            continue
        size = int(head.split()[-1])
        out[name], data = data[:size].decode("utf-8"), data[size + 1:]
    return out


def published(name, text):
    # the graph has the notes of releases.yaml, and not its comments
    return re.sub(r"(?m)^\s*#.*\n", "", text) if name.endswith("/releases.yaml") else text


@functools.cache
def released():
    """{(page, part): [who names it, ...]}, from the tags of all releases."""
    tags = tagged(versions(), has_tag)
    pattern = r"docs/[A-Za-z0-9/._-]+\.md|\$\{[A-Z_]+\}#"
    texts = files(git("grep", "-lIE", pattern, *tags, "--", *SHIPPED).stdout.decode().split())
    pages = {"%s:%s" % (name.split(":")[0], page) for name, text in texts.items()
             for page in re.findall(PAGE, text)}
    pages = {name: text and headings(text) for name, text in files(sorted(pages)).items()}
    constants = collections.defaultdict(dict)
    for name, text in texts.items():
        constants[name.split(":")[0]].update(CONSTANT.findall(text))
    out = collections.defaultdict(list)
    for name, text in texts.items():
        tag = name.split(":")[0]
        for address in named(published(name, text), lambda page: pages.get("%s:%s" % (tag, page)), constants[tag]):
            out[address].append(name)
    return out


def tree(paths):
    """{path: text} of the tracked files of the working tree."""
    out = {}
    for path in git("ls-files", "--", *paths).stdout.decode().split("\n"):
        try:
            with open(os.path.join(REPO, path), encoding="utf-8") as fh:
                out[path] = fh.read()
        except (FileNotFoundError, IsADirectoryError, UnicodeDecodeError):
            pass                # deleted and not committed yet, or a picture
    return out


# --- what is wrong -------------------------------------------------------------------------------
def broken_for_ever(found):
    """What to do about each address that is gone. found: {(page, part): [who names it, ...]}."""
    out = []
    for (page, part), by in sorted(found.items()):
        if page_at(page) is None:
            parts = sorted(name for other, name in found if other == page and name)
            todo = "%s is gone. Leave a page with this name, and a link in it to where its text is%s" % (
                page, ". It needs a heading for each of: " + ", ".join(parts) if parts else "")
        elif wrong(page, part):
            todo = "%s. Leave the heading there, with one sentence and a link to where its text is" % wrong(page, part)
        else:
            continue
        out.append("%s\n    named by %s%s" % (
            todo, by[0], " and %d more, the last is %s" % (len(by) - 1, by[-1]) if by[1:] else ""))
    return out


def our_files():
    return tree(SHIPPED + OURS)


def broken_names(texts):
    """Pages and headings that these files name, and that are not there. texts: {path: text}."""
    constants, out = {}, []
    for text in texts.values():
        constants.update(CONSTANT.findall(text))
    for path, text in texts.items():
        names = {(page, part) for page, part in named(text, lambda page: [], constants)
                 if not re.search(r"VERSION|X\.Y", page)}      # any release
        # a title that is no heading, but the start of a paragraph: a reader finds it too
        names |= {(page, title) for page, title in quoted(text)
                  if "**%s**" % title not in (page_at(page) or "")}
        out += ["%s: %s" % (path, wrong(*name)) for name in sorted(names) if wrong(*name)]
    return out


def broken_in_a_release(texts):
    """Links to a page as a release has it (blob/v2.8.0/docs/...). One without a tag is being made."""
    out = []
    for path, text in texts.items():
        for repo, ref, page, anchor in sorted(set(ADDRESS.findall(in_one_line(text)))):
            if repo == "k4all" and re.fullmatch(r"v\d+\.\d+\.\d+", ref):
                problem = wrong(page, "#" + anchor if anchor else "", ref if has_tag(ref) else None)
                out += ["%s: %s" % (path, problem)] if problem else []
    return out


def links(text):
    """The targets of all links of a page: [a](b.md), [a]: b.md, <a href="b.md">."""
    text = re.sub(r"`[^`\n]*`", "", prose(text))       # without the examples in a line
    return (re.findall(r"\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)", text)
            + re.findall(r"(?m)^ {0,3}\[(?!\^)[^\]\n]+\]:\s*<?([^\s>]+)", text)
            + re.findall(r"<\w[^>]*?\s(?:href|src)=[\"']([^\"']+)", text))


def broken_links(texts):
    """Links from our own pages to a file or a heading that is not there. texts: {path: text}."""
    out = []
    for path, text in texts.items():
        for link in links(text):
            link = re.sub(r"^https://github\.com/[\w-]+/k4all/(?:blob|tree)/main/", "/", link)
            if re.match(r"[a-z]+:", link):
                continue
            target, _, anchor = link.partition("#")
            folder = "" if target.startswith("/") else os.path.dirname(path)
            target = os.path.normpath(os.path.join(folder, target.lstrip("/"))) if target else path
            if not os.path.exists(os.path.join(REPO, target)):
                out.append("%s: there is no %s" % (path, target))
            elif anchor and target.endswith(".md") and wrong(target, "#" + anchor):
                out.append("%s: %s" % (path, wrong(target, "#" + anchor)))
    return out


# --- the tests -----------------------------------------------------------------------------------
OURS_TO_CHANGE = "These files are ours: write the address that is right now.\n"


def test_what_a_release_names_is_there():
    problems = broken_for_ever(released())
    assert not problems, "A release that is out names this for ever.\n" + "\n".join(problems)


@pytest.mark.parametrize("page, part, who", ELSEWHERE)
def test_what_another_repository_names_is_there(page, part, who):
    problems = broken_for_ever({(page, part): [who]})
    assert not problems, "\n".join(problems)


def test_what_our_own_files_name_is_there():
    """What the next release will name, and what the automation says to who makes releases."""
    problems = broken_names(our_files())
    assert not problems, OURS_TO_CHANGE + "\n".join(problems)


def test_a_link_to_a_release_is_right_in_that_release():
    tagged(versions(), has_tag)
    problems = broken_in_a_release(our_files())
    assert not problems, OURS_TO_CHANGE + "\n".join(problems)


def test_the_links_between_our_own_pages():
    problems = broken_links(tree(["*.md"]))
    assert not problems, OURS_TO_CHANGE + "\n".join(problems)


def test_the_index_has_every_page():
    index = tree(["docs/README.md"])["docs/README.md"]
    there = {target.partition("#")[0] for target in links(index)}
    pages = {page[len("docs/"):] for page in tree(["docs/*.md"]) if page.count("/") == 1}
    assert pages - there == {"README.md"}, "docs/README.md has a line for each page of docs/"


# --- and the tests see it when something is wrong ------------------------------------------------
def test_the_tags_are_read():
    """Each way in which a release names a heading, one time, from a release that has it."""
    found = released()
    for page, part, name in [
            ("docs/upgrades.md", "#kube-vip-on-ha-clusters", "v2.2.4:bootc/scripts/k4all-bridge.sh"),
            ("docs/upgrades.md", "Disk space and old images", "v2.8.1:bootc/overlay/usr/local/bin/k4all-upgrade"),
            ("docs/upgrades.md", "#drains-that-never-end", "v2.8.0:headlamp-plugin/plugin/src/model/drainBlock.ts"),
            ("docs/upgrades.md", "Node settings", "v2.7.0:docs/release-notes/v2.7.0.md"),
            ("docs/velero.md", "", "v2.8.0:bootc/upgrade/releases.yaml")]:
        assert name in found[page, part], (page, part)


def test_a_release_without_its_tag_is_not_left_out_without_a_word(monkeypatch):
    monkeypatch.setenv("CI", "true")
    listed = ["v2.10.0", "v2.8.0", "v2.9.0", "v2.9.1-rc.1"]
    assert tagged(listed, {"v2.8.0", "v2.9.0"}.__contains__) == ["v2.8.0", "v2.9.0"]
    for there, missing in ({"v2.8.0", "v2.10.0"}, "v2.9.0"), (set(), "v2.8.0"):
        with pytest.raises(pytest.fail.Exception, match="tag %s is not in" % missing):
            tagged(listed, there.__contains__)


@pytest.mark.parametrize("text, parts", [
    ("see docs/a.md.", [""]),
    ("https://github.com/x/k4all/blob/main/docs/a.md#the-first-one", ["#the-first-one"]),
    ('"see docs/a.md, The first one)"', ["", "The first one"]),
    ("see docs/a.md (The first one)", ["", "The first one"]),
    ("'The first one (docs/a.md)'", ["", "The first one"]),
    ("(docs/a.md, *Node settings* and *The first one*)", ["", "Node settings", "The first one"]),
    ('raise Error("see docs/a.md, "\n            "\\"The first "\n  "one\\"")', ["", "The first one"]),
    ("# see docs/a.md, The first\n# one", ["", "The first one"]),
    ("docs/a.md, The first ones", [""]),
    ("`${DOCS_URL}#the-first-one`", ["#the-first-one"]),
    ("https://github.com/x/k4all/blob/v2.8.0/docs/a.md#gone", []),
    ("https://github.com/x/other/blob/main/docs/a.md#gone", []),
    ("their docs/b.md", []),
])
def test_how_a_text_names_a_heading(text, parts):
    pages = {"docs/a.md": headings("# A\n## The first one\n## Node settings (from v2.7.0)\n")}
    constants = {"DOCS_URL": "https://github.com/x/k4all/blob/main/docs/a.md"}
    assert named(text, pages.get, constants) == {("docs/a.md", part) for part in parts}


def test_the_anchors_are_those_of_github():
    page = ("# `k4all`: a [link](b.md) (v2.8.0)\n```bash\n# no heading\n```\n## kubelet's CRI, *again*\n"
            "~~~\n## no\n~~~\n#no\n## Same\n### Same\n")
    assert anchors(headings(page)) == ["k4all-a-link-v280", "kubelets-cri-again", "same", "same-1"]


def test_the_message_says_what_to_do():
    heading, page = broken_for_ever({
        ("docs/upgrades.md", "No such part"): ["v2.7.0:tool", "v2.8.0:tool"],
        ("docs/upgrades.md", ""): ["v2.7.0:tool"],
        ("docs/upgrades.md", "#drains-that-never-end"): ["v2.7.0:tool"]}) + broken_for_ever({
            ("docs/gone.md", "Its part"): ["v2.7.0:tool"]})
    assert heading == (
        "docs/upgrades.md has no heading for No such part. Leave the heading there, with one sentence and "
        "a link to where its text is\n    named by v2.7.0:tool and 1 more, the last is v2.8.0:tool")
    assert page == (
        "docs/gone.md is gone. Leave a page with this name, and a link in it to where its text is. It needs "
        "a heading for each of: Its part\n    named by v2.7.0:tool")


def test_the_graph_has_no_comments_of_releases_yaml():
    text = "# see docs/upgrades.md, \"One candidate at a time\"\n  notes: see docs/velero.md\n"
    assert published("v2.8.0:bootc/upgrade/releases.yaml", text) == "  notes: see docs/velero.md\n"
    assert published("v2.8.0:bootc/scripts/k4all-bridge.sh", text) == text
    # v2.6.6 names this page in such a comment only
    names = released().get(("docs/adr/0010-releases-come-from-main-in-version-order.md", ""), [])
    assert "v2.6.6:bootc/upgrade/releases.yaml" not in names


def test_the_files_of_the_automation_and_the_lab_are_ours():
    assert {"CONTRIBUTING.md", ".github/workflows/approval.yaml", "bootc/tests/lab/runner/install.sh",
            "bootc/upgrade/release_planner/promotion.py", "bootc/overlay/usr/local/bin/k4all-upgrade",
            "docs/release-notes/v2.8.1.md"} <= set(our_files())


@pytest.mark.parametrize("text", [
    "see docs/upgrades.md, *No such part*.",
    "see docs/upgrades.md, *Node settings* and *No such part*.",
    'see docs/upgrades.md, "No such part".',
    '# see docs/upgrades.md, "No such part"\n# and more',
    '    "see docs/upgrades.md, "\n    "\\"No such "\n    "part\\""',
    "'see docs/upgrades.md, ' +\n  '*No such part*'",
    'DOCS = "docs/upgrades.md, No such part"',
    "https://github.com/x/k4all/blob/main/docs/upgrades.md#no-such-part",
])
def test_a_wrong_name_in_our_own_files_is_seen(text):
    part = "#no-such-part" if "#no" in text else "No such part"
    assert broken_names({"a": text}) == ["a: docs/upgrades.md has no heading for " + part]
    right = text.replace("No such ", "Drains that never ").replace("no-such-", "drains-that-never-")
    assert broken_names({"a": right.replace("part", "end")}) == []


def test_a_wrong_link_to_a_release_is_seen():
    def seen(link):
        return broken_in_a_release({"a": "https://github.com/x/k4all/blob/%s)" % link})
    if has_tag("v2.7.0"):
        assert seen("v2.7.0/docs/upgrades.md#node-settings-from-v270") == []
        assert seen("v2.7.0/docs/upgrades.md#hold") == ["a: docs/upgrades.md in v2.7.0 has no heading for #hold"]
        assert seen("v2.7.0/docs/velero.md") == ["a: there is no docs/velero.md in v2.7.0"]
    # the release that is being made: as the working tree has it
    assert seen("v99.0.0/docs/velero.md") == []
    assert seen("v99.0.0/docs/gone.md") == ["a: there is no docs/gone.md"]


@pytest.mark.parametrize("link", ["[a](%s)", "[a](\n%s)", '[a](%s "title")', "[a][1]\n\n[1]: %s\n",
                                  '<a href="%s">a</a>', '<img alt="a"\n src="%s">'])
@pytest.mark.parametrize("target, problem", [
    ("velero.md", None),
    ("../README.md", None),
    ("https://example.invalid/gone.md", None),
    ("gone.md", "there is no docs/gone.md"),
    ("upgrades.md#gone", "docs/upgrades.md has no heading for #gone"),
    ("#gone", "docs/upgrades.md has no heading for #gone"),
    ("https://github.com/x/k4all/blob/main/docs/gone.md", "there is no docs/gone.md"),
    ("https://github.com/x/k4all/blob/main/docs/upgrades.md#gone", "docs/upgrades.md has no heading for #gone"),
])
def test_a_wrong_link_between_our_own_pages_is_seen(link, target, problem):
    assert broken_links({"docs/upgrades.md": link % target}) == (["docs/upgrades.md: " + problem] if problem else [])


def test_an_example_of_a_link_is_no_link():
    assert broken_links({"docs/a.md": "`[text](page.md)`\n```\n[text](page.md)\n```\n"}) == []


def test_no_page_waits_for_the_name_of_a_release():
    """A page written before its release is cut has vNEXT for it. On main the release has its name."""
    found = git("grep", "-nw", "vNEXT", "--", "*.md").stdout.decode()
    assert not found, "write the release's name in place of vNEXT:\n" + found
