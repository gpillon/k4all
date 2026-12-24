# SPDX-License-Identifier: GPL-3.0-or-later
"""Whether a change moves coupled pins together (k4all#240).

Compares two trees: --old, before the change (only the release manifest, the
Containerfile and the package repositories are read), and --repo, after it.
What is coupled is in the bump policy of --repo
(bootc/upgrade/bump-policy.yaml). No network.

    mkdir old
    git archive BASE bootc/Containerfile \\
        bootc/overlay/usr/local/share/k4all-release.yaml \\
        bootc/overlay/etc/yum.repos.d | tar -x -C old
    release-planner.py coupled-pins --old old

Prints the verdict in Markdown. Red, exit 1, when the change leaves:
  - the `pins` of one entry, or the uses of one image, with different
    versions. A copy in the Containerfile counts when an ARG has the whole
    image, REPOSITORY:TAG;
  - a place of `minorPins` without the minor of the entry's version (CRI-O and
    the package repository, for Kubernetes). A patch may move alone;
  - an image of `appPins` moved while its chart did not;
  - a tag moved while the digest next to it did not;
  - or when a file cannot be read: "could not check".
A warning, exit 0, where the diff cannot tell a mistake from a right change:
  - the chart moved and its `appPins` image did not: right when the new chart
    has the same application version (`bump` checks it, with the network);
  - only some entries of a `group` moved: right when the others have nothing
    newer;
  - pins that disagree, in an entry that the change does not touch.
"""

import os

from release_planner import REPO, coupled, error, policy, verdict, warning

HELP = "check that coupled pins move together"
TITLE = "Coupled pins"


def add_arguments(parser):
    parser.add_argument("--old", required=True, metavar="DIR", help="the tree before the change")
    parser.add_argument("--repo", default=REPO, metavar="DIR",
                        help="the tree after the change (default: this one)")
    parser.add_argument("--verdict", metavar="FILE",
                        help="also write the verdict for the cluster track's issue")


def check(old, new):
    """(red reasons, warnings, other lines) for two trees."""
    try:
        return coupled.check(policy.load_policy(os.path.join(new, policy.POLICY)),
                             *(policy.load_pinned(lambda path, tree=tree: os.path.join(tree, path))
                               for tree in (old, new)))
    except policy.PolicyError as exc:
        return ["could not check: %s" % exc], [], []


def run(args):
    red, warnings, lines = check(args.old, args.repo)
    sections = [(TITLE, red, ["**Warning** " + text for text in warnings] + lines)]
    print(verdict.markdown(sections))
    if args.verdict:
        verdict.write(args.verdict, "cluster", sections)
    for reason in red:
        error(reason)
    for text in warnings:
        warning(TITLE, text)
    return 1 if red else 0
