# SPDX-License-Identifier: GPL-3.0-or-later
"""Which files may be added to the branch with the history (k4all#399), for
history-write.sh.

--events is a folder with files that a run made, --tree the paths that the branch has
now, as `git ls-tree -r -z --name-only` prints them. The files to add go to --output,
and their paths to stdout, one for each line. A path that the branch has is left out,
whatever the new file says: nothing is ever changed. A file that is not in the format
is refused and stops no other one.

Exit 1 when one was refused; the others are in --output all the same.
"""

from release_planner import error, history, history_files

HELP = "tell which files may be added to the history"


def add_arguments(parser):
    parser.add_argument("--events", required=True, metavar="DIR", help="the files of a run")
    parser.add_argument("--tree", required=True, metavar="FILE",
                        help="the paths that the branch has, each ended by a zero byte")
    parser.add_argument("--output", required=True, metavar="DIR", help="where the files to add go")


def run(args):
    with open(args.tree, encoding="utf-8", errors="surrogateescape") as fh:
        tree = [path for path in fh.read().split("\0") if path]
    adding, refused = history.to_add(history_files.read(args.events), tree)
    history_files.write(args.output, adding)
    for path in adding:
        print(path)
    for path, why in refused:
        error("refused: %s: %s" % (ascii(path), why))
    return 1 if refused else 0
