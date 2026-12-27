# SPDX-License-Identifier: GPL-3.0-or-later
"""The test builds that a rehearsal pins: bootc/upgrade/test-pins.yaml, a file that only the
branch of a rehearsal has (docs/releasing.md, "A rehearsal with a test build").

A release pins final versions, and some checks of the repository refuse every other one. They
ask here. A test build that the file names counts as the final version that it tests, so
v0.8.3-alpha.1 as v0.8.3, and the check then looks at that one as it does for a release. What
the file does not name counts as nothing, and is refused."""

import collections
import os
import re

from release_planner import manifest_edit
from release_planner.bumps import parse
from release_planner.entries import PUBLIC, EntryError, load_entries
from release_planner.policy import (MANIFEST, POLICY, PinError, PolicyError, load_components,
                                    load_policy, read_pin)

TEST_PINS = "bootc/upgrade/test-pins.yaml"
FIELDS = ("component", "version", "reason")
# With a number: a tag without one can move. The operator's have the one of the ticket in
# front, as in v0.8.2-alpha.217.2.
TEST_BUILD = re.compile(r"(v?\d+\.\d+\.\d+)-(?:alpha|beta|rc)\.?\d+(?:\.\d+)*")
# Where a rehearsal is: the branch test/vX.Y.Z, and the two events that build it.
BRANCHES = "refs/heads/test/"
EVENTS = ("push", "workflow_dispatch")

# moves: its pins with the final version, as manifest_edit.apply() takes them
Build = collections.namedtuple("Build", FIELDS + ("moves",))


def is_there(repo):
    """Whether the file is there, also when nobody can read it."""
    return os.path.lexists(os.path.join(repo, TEST_PINS))


def load(repo):
    """The Builds that the file names. No file is no test build. EntryError."""
    if not is_there(repo):
        return []
    try:
        policy = {entry.name: entry for entry in load_policy(os.path.join(repo, POLICY))}
        components = load_components(os.path.join(repo, MANIFEST))
    except PolicyError as exc:
        raise EntryError(str(exc)) from None

    known = set()

    def build(fields, need):
        name, version = fields["component"], fields["version"]
        need(PUBLIC not in fields, "unknown field %s" % PUBLIC)
        need(name in policy, "component %s is not in bump-policy.yaml" % name)
        need(policy[name].track == "cluster",
             "component %s is not in the release manifest" % name)
        need(not parse(version), "version %s is final, and a final version needs no entry here"
             % version)
        need(TEST_BUILD.fullmatch(version),
             "version %s is no test build (vX.Y.Z-alpha.N, -beta.N or -rc.N; "
             "N can have more parts, as 217.2)" % version)
        need(name not in known, "component %s is there twice" % name)
        known.add(name)
        return Build(name, version, " ".join(fields["reason"].split()),
                     [_move(components, pin, version, need) for pin in policy[name].pins])

    path = os.path.join(repo, TEST_PINS)
    found = load_entries(path, FIELDS, build)
    if not found:
        raise EntryError("test-pins.yaml names no test build: delete it")
    import yaml
    with open(path, encoding="utf-8") as fh:
        unknown = sorted(set(yaml.load(fh, Loader=yaml.BaseLoader)) - {"test-pins"})
    if unknown:
        raise EntryError("test-pins.yaml: unknown field %s" % ", ".join(unknown))
    return found


def _move(components, pin, version, need):
    """From the test build ``version`` to the final one, at one pin of its component."""
    try:
        pinned, digest = read_pin(components, pin)
    except PinError as exc:
        need(False, str(exc))
    need(_bare(pinned) == _bare(version), "version %s is not the pinned one: %s is %s" % (
        version, pin, pinned))
    move = {"pin": pin, "from": pinned, "to": _final(pinned)}
    if digest:
        move["digest"] = {"from": digest, "to": digest}
    return move


def _bare(version):
    """A component and its image can have the same version with and without the v."""
    return version.removeprefix("v")


def _final(version):
    return TEST_BUILD.fullmatch(version)[1]


def final_version(repo, component, version):
    """The final version that ``version`` of a component counts as. ValueError for one that
    is not final and that the file does not name. EntryError."""
    named = {(build.component, _bare(build.version)) for build in load(repo)}
    if (component, _bare(version)) in named:
        return _final(version)
    if not parse(version):
        raise ValueError("%s %s is not a final version, and %s does not name it"
                         % (component, version, TEST_PINS))
    return version


def released_manifest(repo):
    """The text of the release manifest, with the final version of each test build that the
    file names. EntryError."""
    moves = [move for build in load(repo) for move in build.moves]
    with open(os.path.join(repo, MANIFEST), encoding="utf-8") as fh:
        return manifest_edit.apply(fh.read(), moves)


def why_no_rehearsal(event, ref):
    """Why a run is not the one of a rehearsal, or None when it is. event, ref: what GitHub
    says in GITHUB_EVENT_NAME and GITHUB_REF, which nobody who opens a pull request chooses.

    A pull request is none, whatever its branches are called: a fork can call its branch
    test/v2.8.3, and the branch that a pull request goes to can be changed after its checks
    are green, which starts none of them again."""
    if event in EVENTS and ref.startswith(BRANCHES):
        return None
    if event == "pull_request":
        return "this is a pull request"
    if ref.startswith("refs/tags/"):
        return "this is the build of the tag %s" % ref[len("refs/tags/"):]
    return "this is a run of %s (%s)" % (ref, event)
