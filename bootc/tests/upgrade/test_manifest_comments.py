"""The comments of the release manifest stay true when the cluster track moves
a version: its bot edits the versions, never the comments (CONTRIBUTING.md,
Coupled pins).

The rule: a comment of a component quotes a version that this component pins
now only in its history. The history is the rest of a comment block from its
first entry on; an entry starts a sentence with `X.Y.Z:`,
`X.Y.Z (k4all vA.B.C):` or `k4all vA.B.C:`.

A number right after the name of another component is that one's, not this
one's: `k4all-operator v0.7.2` in a comment of headlamp.
"""

import os
import re

import pytest
import yaml

from conftest import REPO
from planner import UPGRADE  # noqa: F401  (puts release_planner on the path)
from release_planner.policy import MANIFEST, POLICY, image_uses, load_policy

ENTRY = re.compile(r"(?:^|(?<=\. ))(?:v?\d+\.\d+\.\d+(?: \(k4all v\d+\.\d+\.\d+[^)]*\))?"
                   r"|k4all v\d+\.\d+\.\d+):(?= |$)")
IMAGES = [pin for entry in load_policy(os.path.join(REPO, POLICY))
          for pin in entry.pins + entry.app_pins if "/" in pin]


def comment_blocks(text):
    """[(line, column, text)] of the comments, consecutive lines as one. What
    is between two YAML tokens is a comment or blank: a # in a value is not."""
    comments, end = [], 0
    for token in yaml.scan(text, Loader=yaml.SafeLoader):
        for found in re.finditer(r"#[^\n]*", text[end:token.start_mark.index]):
            start = end + found.start()
            comments.append((text.count("\n", 0, start), start - text.rfind("\n", 0, start) - 1,
                             found.group().lstrip("#").strip()))
        end = max(end, token.end_mark.index)
    blocks, last = [], None
    for line, column, comment in comments:
        if last == (line - 1, column):
            blocks[-1][2].append(comment)
        else:
            blocks.append((line, column, [comment]))
        last = line, column
    return [(line, column, " ".join(lines)) for line, column, lines in blocks]


def pinned_versions(component):
    """The versions of a component, its upgrade path and its images, without v."""
    versions = [component.get("version")]
    versions += [step["version"] for step in component.get("upgradePath") or []]
    versions += [tag for image in IMAGES for tag, _ in image_uses(component, image)]
    return {str(version).removeprefix("v") for version in versions
            if re.match(r"v?\d+\.\d+\.\d+", str(version))}


def is_of_another(components, owner, before, version):
    """Whether the text ``before`` a version ends with the name of another component,
    which does not pin that version now."""
    name = re.search(r"([\w-]*)[ `]*$", before).group(1)
    return name != owner and name in components and version not in pinned_versions(components[name] or {})


def stale_on_a_bump(text):
    """[(component, version, line)] of the quotes that break the rule."""
    root = yaml.compose(text, Loader=yaml.SafeLoader)
    for key in ("spec", "components"):
        root = next(value for name, value in root.value if name.value == key)
    keys = [(name.start_mark.line, name.start_mark.column, name.value) for name, _ in root.value]
    components = yaml.safe_load(text)["spec"]["components"]
    found = []
    for line, column, comment in comment_blocks(text):
        # a comment above a component's key is about it, a deeper one about
        # the component it is in
        above = [name for at, indent, name in keys if at > line and column <= indent]
        inside = [name for at, indent, name in keys if at <= line and column > indent]
        owner = above[0] if above else inside[-1] if inside else None
        if owner is None:
            continue
        entry = ENTRY.search(comment)
        standing = comment[:entry.start()] if entry else comment
        found += [(owner, version, line + 1)
                  for version in sorted(pinned_versions(components[owner] or {}))
                  if any(not is_of_another(components, owner, standing[:quote.start()], version)
                         for quote in re.finditer(r"(?<![\w.])v?%s(?!\w|[.-]\w)" % re.escape(version),
                                                  standing))]
    return found


def manifest():
    with open(os.path.join(REPO, MANIFEST), encoding="utf-8") as fh:
        return fh.read()


# --- the release manifest --------------------------------------------------------

def what_to_do(found):
    """For the log of a red check: a bump can meet an old comment by chance."""
    return "".join(
        "\n%s, the comment at line %d: it names %s, and %s pins that version now. The bump can be right: "
        "reword the comment. If the number is another component's, write its name right before it, as in "
        "`k4all-operator v%s`. If not, name only the line (%s), or make it an entry of the history "
        "(CONTRIBUTING.md, Coupled pins)."
        % (MANIFEST, line, version, owner, version, version.rpartition(".")[0])
        for owner, version, line in found)


def test_no_comment_goes_stale_when_a_version_moves():
    found = stale_on_a_bump(manifest())
    assert not found, what_to_do(found)


# --- the rule --------------------------------------------------------------------

def one_component(comment, inside="", version="v1.2.3"):
    return ("spec:\n  components:\n    other:\n      version: \"9.9.9\"\n\n"
            + "".join("    # %s\n" % line for line in comment.splitlines())
            + "    velero:\n"
            + "".join("      # %s\n" % line for line in inside.splitlines())
            + "      version: \"%s\"\n      upgradePath:\n        - version: \"1.1.8\"\n"
              "      values:\n        image:\n          repository: docker.io/velero/velero\n"
              "          tag: v1.19.0\n        script: |\n          # 1.2.3 is no comment\n"
              % version)


@pytest.mark.parametrize("comment", [
    "1.2 is tested on Kubernetes 1.36.",
    "1.2.3 (k4all v2.7.2): fixes a bug.",
    "v1.2.3: fixes a bug.",
    "k4all v2.7.2: the chart 1.2.3 with 1.19.0.",
    "Chart 1.2 needs a host port. v1.2.3 (k4all\nv2.7.2; includes 1.2.2): fixes a bug.",
    "1.2.2: a bug fix. Then more of it, and 1.2.3.",
    "1.2.30, 11.2.3, 1.2.3.4 and 1.2.3-rc.1 are other versions.",
    "The version 9.9.9 is another component's.",
    "Only other v1.2.3 and later knows it, and `other` v1.2.3 too.",
])
def test_a_line_or_a_history_entry_may_be_named(comment):
    assert stale_on_a_bump(one_component(comment)) == []
    assert stale_on_a_bump(one_component("", inside=comment)) == []


@pytest.mark.parametrize("comment, version", [
    ("Chart 1.2.3 is tested on Kubernetes 1.36.", "1.2.3"),
    ("Runs App 4 (chart v1.2.3, k4all v2.7.2: a bug fix).", "1.2.3"),
    ("The git tag is v1.2.3's.", "1.2.3"),
    ("This runs\n1.19.0 on purpose.", "1.19.0"),
    ("One step, 1.1.8, comes first.", "1.1.8"),
    ("Not older than 1.2.3. 1.2.3: fixes a bug.", "1.2.3"),
    # another component's number is one only with its name right before it
    ("Only other v1.2.4 and later knows it: v1.2.3 and older do not.", "1.2.3"),
    ("Only other v1.2.3 knows it, from velero v1.2.3 on.", "1.2.3"),
    ("Only another v1.2.3 knows it.", "1.2.3"),
])
def test_a_pinned_version_outside_the_history_is_found(comment, version):
    assert [row[:2] for row in stale_on_a_bump(one_component(comment))] == [("velero", version)]
    assert [row[:2] for row in stale_on_a_bump(one_component("", inside=comment))] == [
        ("velero", version)]


def test_a_comment_next_to_a_value_counts():
    text = one_component("").replace("tag: v1.19.0", "tag: v1.19.0   # 1.19.0, not the chart's")
    assert [row[:2] for row in stale_on_a_bump(text)] == [("velero", "1.19.0")]


def test_a_number_that_both_components_pin_now_counts():
    """k4all-metadata has the version of k4all-operator, and both move together."""
    text = one_component("Only other v1.2.3 knows it.").replace("9.9.9", "1.2.3")
    assert [row[:2] for row in stale_on_a_bump(text)] == [("velero", "1.2.3")]


def test_a_red_check_says_which_comment_and_what_to_do():
    text = one_component("Only other v1.2.4 and later knows it: v1.2.3 and older do not.")
    said = what_to_do(stale_on_a_bump(text))
    for words in ("k4all-release.yaml, the comment at line 6: it names 1.2.3, and velero pins that",
                  "The bump can be right: reword the comment", "name only the line (1.2)"):
        assert words in said
