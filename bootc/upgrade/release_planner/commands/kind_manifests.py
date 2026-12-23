# SPDX-License-Identifier: GPL-3.0-or-later
"""The two release manifests of the kind e2e.

Prints from= and to=, the tags whose release manifests are installed first and
upgraded to. from is the highest published release, below the candidate when
there is one. to is empty for the checked-out manifest: without a candidate,
and for a candidate that is not a tag yet but has its entry in releases.yaml.

--releases is what `gh release list --json tagName,isDraft,isPrerelease`
prints. The tags come on stdin, one per line, as `git tag -l` prints them.
Exit 1, and nothing printed, for a candidate that cannot be tested.
"""

import json
import sys

from release_planner import error, versions

HELP = "print from which release manifest to which the kind e2e goes"


def add_arguments(parser):
    parser.add_argument("--releases", required=True, metavar="FILE")
    parser.add_argument("--graph", required=True, metavar="FILE", help="releases.yaml")
    parser.add_argument("--candidate", metavar="VERSION", help="empty: no candidate")


def select(releases, listed, tags, candidate=None):
    """(from, to). listed: the versions of releases.yaml. ValueError when
    there is no answer."""
    published = [release["tagName"] for release in releases
                 if not release["isDraft"] and not release["isPrerelease"]
                 and versions.release_key(release["tagName"])]
    to = ""
    if candidate:
        tool = versions.tool()
        candidate = tool.normalize_version(candidate)
        key = tool.parse_version(candidate)
        published = [tag for tag in published if versions.release_key(tag) < key]
        if candidate in tags:
            to = candidate
        elif candidate not in listed:
            raise ValueError("%s is neither a tag nor an entry of releases.yaml" % candidate)
    if not published:
        raise ValueError("no published release%s"
                         % (" before %s" % candidate if candidate else ""))
    return max(published, key=versions.release_key), to


def run(args):
    import yaml
    try:
        with open(args.releases, encoding="utf-8") as fh:
            releases = json.load(fh)
        with open(args.graph, encoding="utf-8") as fh:
            listed = {release["version"] for release in yaml.safe_load(fh)["releases"]}
        chosen = select(releases, listed, set(sys.stdin.read().split()), args.candidate)
    except ValueError as exc:
        error(str(exc))
        return 1
    print("from=%s\nto=%s" % chosen)
    return 0
