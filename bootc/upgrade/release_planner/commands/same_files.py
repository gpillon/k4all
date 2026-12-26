# SPDX-License-Identifier: GPL-3.0-or-later
"""Whether files are the ones that a release publishes (k4all#254).

--assets is what `published-assets` printed. For each PATTERN, as a shell writes
it, the files of DIR and the assets of the release that match it must be the
same, with the same sha256, and there must be one: a part of an ISO that was not
downloaded is found too. Files that match no PATTERN do not count.

Exit 1 when something differs, or when --assets cannot be read.
"""

import fnmatch
import hashlib
import json
import os

from release_planner import error

HELP = "tell whether downloaded files are the ones that a release publishes"


def add_arguments(parser):
    parser.add_argument("--assets", required=True, metavar="JSON")
    parser.add_argument("--dir", required=True, metavar="DIR")
    parser.add_argument("patterns", nargs="+", metavar="PATTERN")


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            digest.update(block)
    return "sha256:" + digest.hexdigest()


def run(args):
    try:
        assets = json.loads(args.assets)
        if not isinstance(assets, dict):
            raise ValueError("not a mapping")
        names = os.listdir(args.dir)
    except (OSError, ValueError) as exc:
        error("cannot compare the files with the release: %s" % exc)
        return 1
    problems = []
    for pattern in args.patterns:
        published = set(fnmatch.filter(assets, pattern))
        found = set(fnmatch.filter(names, pattern))
        if not published | found:
            problems.append("no file and no asset of the release is %s" % pattern)
        problems += ["the asset %s was not downloaded" % name
                     for name in sorted(published - found)]
        problems += ["%s is no asset of the release" % name for name in sorted(found - published)]
        for name in sorted(found & published):
            digest = sha256(os.path.join(args.dir, name))
            if digest != assets[name]:
                problems.append("%s has %s, and the release has %s"
                                % (name, digest, assets[name]))
            else:
                print("%s  %s" % (digest, name))
    for problem in problems:
        error(problem)
    return 1 if problems else 0
