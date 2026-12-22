# SPDX-License-Identifier: GPL-3.0-or-later
"""The change fragment of a pull request against its diff.

Reads the paths of the diff on stdin, each ended by a NUL, and the fragments
and the path rules from the tree of the pull request:

    git diff --name-only --no-renames -z BASE HEAD |
        release-planner.py fragment --pull-request N

Prints the verdict in Markdown, for the run's summary. Red, exit 1:
  - the diff touches the release manifest or the host, and pull request N has
    no fragment;
  - its fragment contradicts the diff;
  - a fragment that the diff adds or changes, also one of another pull
    request, is not valid, or its file name is not a pull request's number;
  - the diff is empty: it could not be read.
With --report red is a warning and the exit code is 0.
"""

import os
import sys

from release_planner import REPO, error, fragments, verdict

HELP = "check a pull request's change fragment against its diff"
TITLE = "Change fragment"


def add_arguments(parser):
    parser.add_argument("--pull-request", required=True, type=int, metavar="N")
    parser.add_argument("--repo", default=REPO, metavar="DIR",
                        help="the tree of the pull request (default: this one)")
    parser.add_argument("--report", action="store_true",
                        help="only warn: exit 0 when red")


def described(areas):
    """The areas a diff touches, each with one of its files."""
    return " and ".join(
        "%s (%s`%s`)" % (name, "" if len(areas[area]) == 1
                         else "%d files, for example " % len(areas[area]), areas[area][0])
        for area, name in fragments.AREAS.items() if area in areas)


def check(repo, number, paths):
    """(red reasons, other lines) for pull request ``number``."""
    if not paths:
        return ["could not check: the diff is empty"], []
    mine = fragments.path_of(number)
    red, lines = [], []
    for path in paths:
        if not path.startswith(fragments.CHANGES + "/") or path == mine \
                or not os.path.exists(os.path.join(repo, path)):
            continue
        other = fragments.number_of(path)
        if other is None:
            red.append("`%s` is not named after a pull request: the fragment of this one is `%s`"
                       % (path, mine))
            continue
        try:
            fragments.load(repo, other)
        except fragments.FragmentError as exc:
            red.append(str(exc))

    areas = fragments.touched(repo, paths)
    try:
        fragment = fragments.load(repo, number)
    except fragments.FragmentError as exc:
        return red + [str(exc)], lines
    if areas:
        lines.append("The diff touches %s." % described(areas))
    if fragment:
        lines.append("`%s` says `class: %s`, `preReboot: %s`."
                     % (mine, fragment.release_class, str(fragment.pre_reboot).lower()))
        red += fragments.contradictions(fragment, areas)
    elif areas:
        red.append("no change fragment, and the diff touches %s: add `%s` with `class` and "
                   "`preReboot` (see CONTRIBUTING.md)" % (described(areas), mine))
    else:
        lines.append("A fragment is not needed: the diff touches neither the release "
                     "manifest nor the host.")
    return red, lines


def warning(message):
    """A warning line; a GitHub Actions annotation under Actions."""
    prefix = ("::warning title=%s::" % TITLE if os.environ.get("GITHUB_ACTIONS") == "true"
              else "warning: ")
    print(prefix + message, file=sys.stderr)


def run(args):
    paths = [path for path in sys.stdin.read().split("\0") if path]
    red, lines = check(args.repo, args.pull_request, paths)
    # one line each, whatever a file name contains
    red, lines = [[" ".join(text.split()) for text in texts] for texts in (red, lines)]
    print(verdict.markdown([(TITLE, red, lines)]))
    for reason in red:
        (warning if args.report else error)(reason)
    return 1 if red and not args.report else 0
