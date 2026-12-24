# SPDX-License-Identifier: GPL-3.0-or-later
"""What a test installs to run a published release, such as Latest.

Prints install= and sync=, for $GITHUB_OUTPUT: the release whose ISOs and
image to take, and the cluster patch to sync on it. A node patch or a minor is
installed as it is, and sync is empty. A cluster patch has no ISO and no image:
its image release is installed, and then the cluster patch synced.

--graph is the release's own upgrade-graph.json. --releases is what GitHub's
API gives for repos/OWNER/REPO/releases. Exit 1, and nothing printed, when the
graph does not have the release, or has it or its image release blocked, when
what to install is not published or has no ISO, or when a file cannot be read.
"""

from release_planner import cluster_patches, error, versions
from release_planner.facts import read_file, unreadable

HELP = "print the release to install for a published one, and the cluster patch to sync"


def add_arguments(parser):
    parser.add_argument("--release", required=True, metavar="TAG")
    parser.add_argument("--graph", required=True, metavar="FILE")
    parser.add_argument("--releases", required=True, metavar="FILE")


def choose(release, graph):
    """(the release to install, the cluster patch or ""). ValueError."""
    tool = versions.tool()
    release = tool.normalize_version(release)
    # {version: (blocked, install, sync)}
    known = {tool.normalize_version(entry["version"]):
             (entry.get("blocked"), tool.normalize_version(entry["version"]), "")
             for entry in graph["releases"]}
    patches, problems = cluster_patches.read(graph, published=True)
    known.update({patch.version: (patch.blocked, patch.image_release, patch.version)
                  for patch in patches})
    if release not in known:
        raise ValueError("%s is not in the graph%s"
                         % (release, " (%s)" % "; ".join(problems) if problems else ""))
    blocked, install, sync = known[release]
    if blocked:
        raise ValueError("%s is blocked in the graph" % release)
    if known[install][0]:
        raise ValueError("%s, the image release of %s, is blocked in the graph"
                         % (install, release))
    return install, sync


def check_isos(release, published):
    """ValueError when ``release`` cannot be installed from its GitHub release."""
    assets = [entry["assets"] for entry in published
              if entry["tag_name"] == release and not entry["draft"]]
    if not assets:
        raise ValueError("%s is not published" % release)
    if not any(asset["name"].startswith("k4all-") and "-%s-" % release in asset["name"]
               and ".iso" in asset["name"] for asset in assets[0]):
        raise ValueError("the release %s has no ISO" % release)


def run(args):
    try:
        install, sync = choose(args.release, cluster_patches.load(args.graph, published=True))
        published = read_file(args.releases, list)
        try:
            check_isos(install, published)
        except (KeyError, TypeError, AttributeError):
            raise unreadable(args.releases, "not the releases of GitHub's API") from None
    except ValueError as exc:
        error(str(exc))
        return 1
    print("install=%s\nsync=%s" % (install, sync))
    return 0
