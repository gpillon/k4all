# SPDX-License-Identifier: GPL-3.0-or-later
"""The files of the next cluster patch, as the release bot writes them: its entry in
`clusterPatches` of releases.yaml, its notes, and the row of the automatic patches in
docs/upgrades.md.

The version is the next patch number of the stream of the Latest release. Cluster
patches and node patches share the numbers, and one that has a tag, a release or an
entry is never used again. The image release is the newest release with an OS image that
is not blocked. The notes have each component from -> to with a link to upstream's
notes, the new images, and the pull requests that it ships.

Prints the version, the entry and the notes. With --write it also puts the three files
into the checkout, for a person who starts a release from them. It does not ask whether
a release may be cut now: `cut plan` does. Exit 1 when the files cannot be made, or when
that version could not be released. The facts are of `bootc/upgrade/cut-facts.sh DIR
notes`.
"""

import os

from release_planner import REPO, classifier, cut, error
from release_planner.commands import cut as command
from release_planner.commands.bot_owned import time_of
from release_planner.facts import FactError, Facts

HELP = "write the entry, the notes and the version of the next cluster patch"


def add_arguments(parser):
    parser.add_argument("--facts", required=True, metavar="DIR")
    parser.add_argument("--now", required=True, type=time_of, metavar="YYYY-MM-DDTHH:MM:SSZ")
    parser.add_argument("--repo", default=REPO, metavar="DIR",
                        help="the checkout of main (default: this one)")
    parser.add_argument("--write", action="store_true", help="put the files into the checkout")


def run(args):
    facts = Facts(args.facts, args.now.date(), args.repo)
    try:
        world = cut.read_world(facts, args.now)
        version = cut.version_of(world)
        text, red = command.sections_of(facts, world)
        image, files, wrong = cut.make(facts, world, version, classifier.classify("cluster", facts),
                                       text)
        red = red + wrong
    except FactError as exc:
        red = ["could not check: %s" % exc]
    for reason in red:
        error(reason)
    if red:
        return 1
    print(command.shown(version, files))
    if args.write:
        for path, text in files.items():
            command.write(os.path.join(args.repo, path), text)
    return 0
