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
]

PAGE = r"docs/(?:[\w-]+/)*[\w.-]+\.md"
ADDRESS = re.compile(r"(?:([\w.-]+)/blob/([^/\s]+)/)?\b(%s)(?:#([\w-]+))?" % PAGE)
CONSTANT = re.compile(r"\b([A-Z][A-Z0-9_]+) = '([^'\n]*%s)'" % PAGE)
LINE_END = re.compile(r"""["'`]?[ \t]*\\?\n\s*(?:\#|//|\*)*\s*["'`]?""")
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
def page_today(page):
    """A page in the working tree. None: there is no such page."""
    try:
        with open(os.path.join(REPO, page), encoding="utf-8") as fh:
            return fh.read()
    except FileNotFoundError:
        return None


@functools.cache
def titles_today(page):
    return headings(page_today(page))


def wrong(page, part=""):
    """What is wrong with an address: a page, with a heading, an "#anchor" or neither."""
    if page_today(page) is None:
        return "there is no %s" % page
    titles = titles_today(page)
    if part.startswith("#"):
        found = part[1:] in anchors(titles)
    else:
        found = not part or any(part in (title, short(title)) for title in titles)
    return None if found else "%s has no heading for %s" % (page, part)


# --- what a text names ---------------------------------------------------------------------------
def in_one_line(text):
    """Without the line ends in a comment, or in a string that goes on in the next line."""
    return re.sub(r"\s+", " ", LINE_END.sub(" ", text))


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


def tagged(listed, has_tag):
    """The releases that have a tag. Only the newest may have none yet: they are being made."""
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
    tags = tagged(versions(), lambda version: git("rev-parse", "-q", "--verify", "refs/tags/" + version).stdout)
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


# --- the tests -----------------------------------------------------------------------------------
def test_what_a_release_names_is_there():
    problems = ["%s\n    named by %s%s" % (problem, by[0], " and %d more, the last is %s" % (
        len(by) - 1, by[-1]) if by[1:] else "")
                for (page, part), by in sorted(released().items()) for problem in [wrong(page, part)] if problem]
    assert not problems, (
        "a release that is out names this for ever. Leave the heading there, with one sentence and a "
        "link to where its text is:\n" + "\n".join(problems))


@pytest.mark.parametrize("page, part, who", ELSEWHERE)
def test_what_another_repository_names_is_there(page, part, who):
    assert wrong(page, part) is None, who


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


def test_what_our_own_files_name_is_there():
    """What the next release will name, and what the automation says to who makes releases."""
    texts, constants = tree(SHIPPED + OURS), {}
    for text in texts.values():
        constants.update(CONSTANT.findall(text))
    problems = []
    for path, text in texts.items():
        names = {(page, part) for page, part in named(published(path, text), lambda page: [], constants)
                 if not re.search(r"VERSION|X\.Y", page)}      # any release
        # a title in quotes that is no heading, but the start of a paragraph: a reader finds it too
        names |= {(page, title) for page, title in re.findall(
            r'(%s),? \(?\\?"([^"\\%%{]+)\\?"' % PAGE, in_one_line(text))
            if "**%s**" % title not in (page_today(page) or "")}
        problems += ["%s: %s" % (path, problem) for problem in map(lambda name: wrong(*name), sorted(names))
                     if problem]
    assert not problems, "\n".join(problems)


def test_the_links_between_our_own_pages():
    problems = []
    for path, text in tree(["*.md"]).items():
        for link in re.findall(r"\]\(<?([^)\s>]+)>?(?: \"[^\"]*\")?\)", prose(text)):
            link = re.sub(r"^https://github\.com/[\w-]+/k4all/(?:blob|tree)/main/", "/", link)
            if re.match(r"[a-z]+:", link):
                continue
            target, _, anchor = link.partition("#")
            folder = "" if target.startswith("/") else os.path.dirname(path)
            target = os.path.normpath(os.path.join(folder, target.lstrip("/"))) if target else path
            if not os.path.exists(os.path.join(REPO, target)):
                problems.append("%s: there is no %s" % (path, target))
            elif anchor and target.endswith(".md") and wrong(target, "#" + anchor):
                problems.append("%s: %s" % (path, wrong(target, "#" + anchor)))
    assert not problems, "\n".join(problems)
