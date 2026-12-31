# SPDX-License-Identifier: GPL-3.0-or-later
"""Change fragments, and which files need one.

The fragment of pull request N is bootc/upgrade/changes/N.yaml; its format is
in CONTRIBUTING.md. The path rules are in bootc/upgrade/change-areas.yaml.
"""

import collections
import os
import re

CHANGES = "bootc/upgrade/changes"
AREAS_FILE = "bootc/upgrade/change-areas.yaml"
AREAS = {"manifest": "the release manifest", "host": "the host"}
CLASSES = ("cluster", "node", "minor")
# The two that every fragment has, and the two for the status page. No verdict reads those.
KEYS, FOR_THE_PAGE = ("class", "preReboot"), ("summary", "hideUntilRelease")
SUMMARY_LIMIT = 160

# release_class: one of CLASSES. pre_reboot: a bool. summary: one line for people who run a
# cluster, or None. hidden: whether the page does not name the change before its release.
Fragment = collections.namedtuple("Fragment", "release_class pre_reboot summary hidden",
                                  defaults=(None, False))


class FragmentError(Exception):
    """A fragment is there, and is not one."""


def path_of(number):
    return "%s/%d.yaml" % (CHANGES, number)


def number_of(path):
    """The pull request whose fragment ``path`` is, or None."""
    found = re.fullmatch(re.escape(CHANGES) + r"/([1-9][0-9]*)\.yaml", path)
    return int(found.group(1)) if found else None


def load(repo, number):
    """The Fragment of pull request ``number`` in the tree ``repo``, or None
    when it has none."""
    path = path_of(number)
    try:
        with open(os.path.join(repo, path), encoding="utf-8") as fh:
            text = fh.read()
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError):
        raise FragmentError("`%s` is not a readable YAML file" % path) from None
    return parse(text, path)


def parse(text, path):
    """The Fragment that ``text``, the file ``path``, is."""
    import yaml
    try:
        doc = yaml.safe_load(text)
    except yaml.YAMLError:
        raise FragmentError("`%s` is not a readable YAML file" % path) from None
    unknown = [key for key in doc if key not in KEYS + FOR_THE_PAGE] if isinstance(doc, dict) else []
    if unknown:
        raise FragmentError("`%s` has the key `%s`, and only `class`, `preReboot`, `summary` and "
                            "`hideUntilRelease` can be there" % (path, _shown(unknown[0])))
    if not isinstance(doc, dict) or not set(doc).issuperset(KEYS):
        raise FragmentError("`%s` must have the keys `class` and `preReboot`" % path)
    if doc["class"] not in CLASSES:
        raise FragmentError("`class` in `%s` must be one of %s" % (path, ", ".join(CLASSES)))
    if not isinstance(doc["preReboot"], bool):
        raise FragmentError("`preReboot` in `%s` must be true or false" % path)
    if "summary" in doc and not _is_a_line(doc["summary"]):
        raise FragmentError("`summary` in `%s` must be one line of plain text, with %d characters "
                            "at most" % (path, SUMMARY_LIMIT))
    if "hideUntilRelease" in doc and doc["hideUntilRelease"] is not True:
        raise FragmentError("`hideUntilRelease` in `%s` must be true, or not there" % path)
    return Fragment(doc["class"], doc["preReboot"], doc.get("summary"), "hideUntilRelease" in doc)


def _is_a_line(text):
    # not printable: a new line, and the letters that nobody sees
    return isinstance(text, str) and bool(text.strip()) and text.isprintable() \
        and len(text) <= SUMMARY_LIMIT


def _shown(key):
    """A key that somebody wrote, short, and with nothing that ends its quotes or its line."""
    return "".join(letter for letter in str(key) if letter.isprintable() and letter != "`")[:40]


def _rules(repo):
    import yaml
    with open(os.path.join(repo, AREAS_FILE), encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def _matches(path, rules):
    return any(path.startswith(rule) if rule.endswith("/") else path == rule for rule in rules)


def touches_kind(repo, paths):
    """Whether ``paths`` have something that the kind e2e tests."""
    rules = _rules(repo)
    return any(_matches(path, rules["manifest"] + rules["kindE2e"]) for path in paths)


def touched(repo, paths):
    """{area: [paths]} for the areas of AREAS that ``paths`` touch, by the
    path rules of the tree ``repo``."""
    rules, found = _rules(repo), {}
    for path in paths:
        for area in AREAS:
            if _matches(path, rules[area]):
                found.setdefault(area, []).append(path)
                break
    return found


def fitting(areas, fragment=None):
    """The text of a fragment that ``areas``, from touched(), do not contradict:
    ``fragment`` with only what has to change, or the usual one."""
    release_class, pre_reboot = (fragment or Fragment("cluster", False))[:2]
    if release_class == "cluster" and "host" in areas:
        release_class = "node"
    return "class: %s\npreReboot: %s\n" % (
        release_class, str(pre_reboot and "host" in areas).lower())


def contradictions(fragment, areas):
    """What ``fragment`` says that ``areas``, from touched(), excludes."""
    problems = []
    if fragment.release_class == "cluster" and "host" in areas:
        problems.append("`class: cluster`, but the diff touches the host, which a cluster "
                        "patch cannot ship: use `node` or `minor`, or split the pull request")
    if fragment.pre_reboot and "host" not in areas:
        problems.append("`preReboot: true`, but the diff does not touch the host, so it "
                        "cannot change the work before the reboot")
    return problems
