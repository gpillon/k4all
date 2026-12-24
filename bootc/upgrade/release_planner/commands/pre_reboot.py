# SPDX-License-Identifier: GPL-3.0-or-later
"""Whether the upgrade tool's work before the reboot changed since a release.

Compares the working tree with the release's tag, read from the local git
repository. Prints one JSON object:

  since     the tag
  changed   true | false
  changes   what changed, one text per function, constant or file

"changed": true is a fact and no failure: the release that carries the change
cannot be skipped, so every release after it has a minFrom that names it or a
newer one (ADR-0012). Exit 0 with either answer. Exit 1, and no answer, when
one of the two sides cannot be read (no such tag, no upgrade tool, or one
that does not parse), when releases.yaml cannot be read, or when the release is a cluster patch: its tag is on
main and has the host changes that no image has shipped yet, so they would look
like nothing new.
"""

import json
import subprocess

from release_planner import REPO, cluster_patches, error, pre_reboot

HELP = "tell whether the work before the reboot changed since a release"


def add_arguments(parser):
    parser.add_argument("--since", required=True, metavar="TAG", help="the release's tag")
    parser.add_argument("--repo", default=REPO, metavar="DIR",
                        help="the k4all checkout, with its tags (default: this one)")


def run(args):
    try:
        patches = cluster_patches.of_repo(args.repo)
    except ValueError as exc:
        error(str(exc))
        return 1
    for patch in patches:
        if patch.version == args.since:
            error("%s is a cluster patch, with no image and no upgrade tool of its own: "
                  "compare with a node patch or a minor (its image release is %s)"
                  % (patch.version, patch.image_release))
            return 1
    try:
        changed = pre_reboot.changed_since(args.repo, args.since)
    except (LookupError, ValueError, SyntaxError, OSError,
            subprocess.CalledProcessError) as exc:
        error("cannot compare the work before the reboot: %s" % exc)
        return 1
    print(json.dumps({"since": args.since, "changed": bool(changed),
                      "changes": changed}, indent=2))
    return 0
