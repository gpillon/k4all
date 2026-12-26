#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""The release planner: the decisions of the release automation (k4all#230).

    release-planner.py COMMAND --help

Each subcommand reads facts from files or stdin and prints a verdict. None
of them reads the network: the workflows fetch the facts and pass them in,
so that every rule is unit-tested with fixtures and none hides in YAML.

A subcommand is one module of release_planner/commands/, found by its file
name (in_flight.py is `in-flight`): nothing else has to name it. Its
docstring documents it, and it has

    HELP                    one line for --help
    add_arguments(parser)   its arguments
    run(args)               the work; returns the exit code

Exit codes: 0 green or done, 1 red or failed. A command with another one says so
in its help, as `promote` does.
"""

import argparse
import sys

from release_planner import commands, modules_of


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name, module in modules_of(commands):
        command = sub.add_parser(name.replace("_", "-"), help=module.HELP,
                                 description=module.__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
        module.add_arguments(command)
        command.set_defaults(run=module.run)
    args = parser.parse_args(argv)
    return args.run(args)


if __name__ == "__main__":
    sys.exit(main())
