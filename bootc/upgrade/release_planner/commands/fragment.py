# SPDX-License-Identifier: GPL-3.0-or-later
"""The change fragment of a pull request against its diff.

Reads the paths of the diff on stdin, each ended by a NUL, and the fragments
and the path rules from the tree of the pull request:

    git diff --name-only --no-renames -z BASE HEAD |
        release-planner.py fragment --pull-request N

Prints the verdict in Markdown, for the run's summary, and when the fragment of
pull request N is what is wrong, one to copy. Red, exit 1:
  - the diff touches the release manifest or the host, and pull request N has
    no fragment;
  - its fragment contradicts the diff;
  - a fragment that the diff adds or changes, also one of another pull
    request, is not valid, or its file name is not a pull request's number;
  - the diff is empty: it could not be read.
"""

import os
import sys

from release_planner import REPO, error, fragments, verdict

HELP = "check a pull request's change fragment against its diff"
TITLE = "Change fragment"
TO_COPY = """
The file `%s`, to copy:

```yaml
%s```

It fits the files of the diff. Whether it fits the change, only you know: `class` and
`preReboot` are explained in CONTRIBUTING.md, "Change fragments".
"""


def add_arguments(parser):
    parser.add_argument("--pull-request", required=True, type=int, metavar="N")
    parser.add_argument("--repo", default=REPO, metavar="DIR",
                        help="the tree of the pull request (default: this one)")


def described(areas):
    """The areas a diff touches, each with one of its files."""
    return " and ".join(
        "%s (%s`%s`)" % (name, "" if len(areas[area]) == 1
                         else "%d files, for example " % len(areas[area]), areas[area][0])
        for area, name in fragments.AREAS.items() if area in areas)


def check(repo, number, paths):
    """(red reasons, other lines, the text for its fragment or None when that is
    not what is wrong) for pull request ``number``."""
    if not paths:
        return ["could not check: the diff is empty"], [], None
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
        return red + [str(exc)], lines, fragments.fitting(areas)
    wrong = []
    if areas:
        lines.append("The diff touches %s." % described(areas))
    if fragment:
        lines.append("`%s` says `class: %s`, `preReboot: %s`."
                     % (mine, fragment.release_class, str(fragment.pre_reboot).lower()))
        wrong = fragments.contradictions(fragment, areas)
    elif areas:
        wrong = ["no change fragment, and the diff touches %s: add the file `%s` with `class` "
                 "and `preReboot` (see CONTRIBUTING.md)" % (described(areas), mine)]
    else:
        lines.append("A fragment is not needed: the diff touches neither the release "
                     "manifest nor the host.")
    return red + wrong, lines, fragments.fitting(areas, fragment) if wrong else None


def run(args):
    paths = [path for path in sys.stdin.read().split("\0") if path]
    red, lines, to_copy = check(args.repo, args.pull_request, paths)
    print(verdict.markdown([(TITLE, red, lines)]))
    if to_copy:
        print(TO_COPY % (fragments.path_of(args.pull_request), to_copy))
    for reason in red:
        error(reason)
    return 1 if red else 0
