# SPDX-License-Identifier: GPL-3.0-or-later
"""The files of a published release, and their sha256 (k4all#254).

Reads the release from GitHub's API (`gh api repos/OWNER/REPO/releases/tags/TAG`)
on stdin and prints one line of JSON, {asset: "sha256:..."}: the `assets` of a
check result (release_planner/promotion.py). The checks of the published files
compare what they download with it. The record of a promotion is left out.

Exit 1, and nothing printed, when it is not the published release VERSION, or
when it has an asset that is not uploaded.
"""

import json
import sys

from release_planner import error, promotion
from release_planner.facts import FactError

HELP = "print the files of a published release and their sha256"


def add_arguments(parser):
    parser.add_argument("version", metavar="VERSION")


def run(args):
    name = "the release %s" % args.version
    try:
        release = json.load(sys.stdin)
        assets, _ = promotion.digests(release, name)
        if release.get("tag_name") != args.version:
            raise FactError("it is the release %s, not %s" % (release.get("tag_name"),
                                                              args.version))
        if release.get("draft") is not False:
            raise FactError("%s is still a draft" % name)
        if not assets:
            raise FactError("%s has no asset" % name)
    except ValueError as exc:
        error("cannot read %s: %s" % (name, exc))
        return 1
    except FactError as exc:
        error(str(exc))
        return 1
    print(json.dumps(assets, sort_keys=True))
    return 0
