# SPDX-License-Identifier: GPL-3.0-or-later
"""The text of a final release, before and after its promotion (k4all#254).

  candidate  reads the text that the release is made with, and prints it with a
             notice after the title, that clusters do not take it yet, and with
             the marked place for "What was tested" at its end
  promoted   reads the text that the release has now, as `gh release view --json
             body --jq .body` prints it, and prints it without the notice. With
             --decision, the file of `promote --output`, the place gets what was
             tested; without the marks of the place, that comes at the end.
             Everything else stays byte for byte, also what a person changed
  failed     reads the same text, and prints it with a warning in the place of the
             notice, that the release failed its tests. Without that place, the
             warning comes after the title. A second time changes nothing
  given-up   the same for a release that was given up, --version. The warning has the
             reason of its entry in `givenUp` of releases.yaml, what a cluster on it
             does, and which release takes its place

The text comes on stdin and goes to stdout. A warning when one of the two comments
around the notice is gone, because then it stays: the notice, or the warning that
the release failed. Exit 1, and nothing printed, when the text is empty, when the
decision has no results, or when nobody gave the release up: a release never loses its
text.
"""

import os
import sys

from release_planner import REPO, cluster_patches, error, given_up, release_text, warning
from release_planner.facts import read_file

HELP = "print the text of a release: a candidate, promoted, failed its tests, or given up"


def add_arguments(parser):
    parser.add_argument("stage", choices=("candidate", "promoted", "failed", "given-up"))
    parser.add_argument("--version", help="given-up: the release")
    parser.add_argument("--repo", default=REPO, metavar="DIR",
                        help="given-up: the checkout with releases.yaml (default: this one)")
    parser.add_argument("--decision", metavar="FILE",
                        help="promoted: the decision that `promote --output` wrote")


def the_entry(args):
    """The GivenUp of --version. ValueError."""
    listed = given_up.read(cluster_patches.load(os.path.join(args.repo, cluster_patches.RELEASES)))
    if args.version not in listed:
        raise ValueError("`%s` of releases.yaml has no %s" % (given_up.LIST, args.version))
    return listed[args.version]


def run(args):
    # GitHub's form sends CRLF, and it stays: Python changes no line end here.
    body = sys.stdin.read()
    try:
        if args.stage == "candidate":
            text = release_text.candidate(body)
        elif args.stage in ("failed", "given-up"):
            body = body.removesuffix("\n")
            text = release_text.failed(body) if args.stage == "failed" else \
                release_text.given_up(body, the_entry(args))
            if release_text.SAID in text:
                warning("Text of the release", "it still says that it is in test, because one of "
                        "the two comments around that was gone. Take it out by hand")
        else:
            found = read_file(args.decision, dict)["results"] if args.decision else None
            # The last line end is the one of gh, not of the text.
            text = release_text.promoted(body.removesuffix("\n"), found)
            if release_text.still_in_test(text):
                warning("Text of the release", "a comment around the notice \"In test\", or around "
                        "the warning that the release failed, is gone, so that text may still be "
                        "there. Look, and take it out by hand")
    except (KeyError, TypeError) as exc:
        error("%s has no results of checks: %r" % (args.decision, exc))
        return 1
    except ValueError as exc:
        error(str(exc))
        return 1
    sys.stdout.write(text)
    return 0
