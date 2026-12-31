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

With --releases it says that of each patch of the newest stream, for the `minFrom` of the next
node patch (release_planner/node_track.py).
"""

import json
import os
import subprocess

from release_planner import REPO, cluster_patches, error, pre_reboot, versions

HELP = "tell whether the work before the reboot changed since a release"


def add_arguments(parser):
    what = parser.add_mutually_exclusive_group(required=True)
    what.add_argument("--since", metavar="TAG", help="the release's tag")
    what.add_argument("--releases", action="store_true",
                      help="what each patch of the newest stream changed, by its tag and by the "
                           "change fragments that it shipped: {version: [text]}")
    parser.add_argument("--repo", default=REPO, metavar="DIR",
                        help="the k4all checkout, with its tags (default: this one)")


def _by_release(repo):
    """The exit code of --releases. A release without a tag is being made: it is left out."""
    try:
        releases = versions.tool().load_graph(cluster_patches.load(
            os.path.join(repo, cluster_patches.RELEASES)))
        tags = subprocess.run(("git", "-C", repo, "tag", "--list", "v*"), capture_output=True,
                              encoding="utf-8", check=True).stdout.split()
        found = pre_reboot.changed_by_release(repo, [rel for rel in releases if rel.version in tags])
    except (LookupError, ValueError, SyntaxError, OSError, subprocess.CalledProcessError) as exc:
        error("cannot tell which releases changed the work before the reboot: %s" % exc)
        return 1
    print(json.dumps(found, indent=2))
    return 0


def run(args):
    if args.releases:
        return _by_release(args.repo)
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
