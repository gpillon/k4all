# SPDX-License-Identifier: GPL-3.0-or-later
"""Whether this run may have test builds (k4all#514).

A rehearsal can pin a test build of a component, as k4all-operator v0.8.3-alpha.1. Then its
branch has the file bootc/upgrade/test-pins.yaml, which names it:

    test-pins:
      - component: k4all-operator
        version: v0.8.3-alpha.1
        reason: the lab tries the wait for Rook

  component  the name of its entry in bump-policy.yaml
  version    the test build, as every pin of that entry has it in the release manifest:
             vX.Y.Z-alpha.N, -beta.N or -rc.N. N can have more parts, as 217.2
  reason     why the rehearsal needs it

All three are required. The checks of the pins then take this version, and no other one that
is not final.

  --event EVENT --ref REF   GITHUB_EVENT_NAME and GITHUB_REF of the run

Exit 0 without the file. With it, exit 1 for
  - every run that is not the one of a rehearsal: a push or a start by hand of a branch
    test/... So for a pull request, for the build of a tag and for main;
  - a file that cannot be read, with an unknown field, or with an entry that is not
    what the release manifest pins.
"""

from release_planner import REPO, error
from release_planner.entries import EntryError
from release_planner.rehearsal_pins import TEST_PINS, is_there, load, why_no_rehearsal

HELP = "check that only a rehearsal pins a test build"


def add_arguments(parser):
    parser.add_argument("--event", required=True, help="GITHUB_EVENT_NAME of the run")
    parser.add_argument("--ref", required=True, help="GITHUB_REF of the run")
    parser.add_argument("--repo", default=REPO, metavar="DIR",
                        help="the repository with the release manifest (default: this one)")


def run(args):
    if not is_there(args.repo):
        print("No %s: no test build is pinned on purpose." % TEST_PINS)
        return 0
    builds, wrong = [], None
    try:
        builds = load(args.repo)
    except EntryError as exc:
        wrong = str(exc)
    why = why_no_rehearsal(args.event, args.ref)
    if why:
        named = ", ".join("%s %s" % (build.component, build.version) for build in builds)
        error("%s is here, and %s. Only a rehearsal has this file, on a branch test/vX.Y.Z: it lets the "
              "checks take a test build%s. Pin the published version, and delete the file: "
              "docs/releasing.md, \"A rehearsal with a test build\""
              % (TEST_PINS, why, " (%s)" % named if named else ""))
    if wrong:
        error(wrong)
    if why or wrong:
        return 1
    for build in builds:
        print("This rehearsal pins the test build %s %s: %s"
              % (build.component, build.version, build.reason))
    return 0
