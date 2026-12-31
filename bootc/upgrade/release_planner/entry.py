# SPDX-License-Identifier: GPL-3.0-or-later
"""The next cluster patch, as the release bot writes it: its version, its image
release, its entry in releases.yaml and its notes (k4all#257). Nothing here reads a
file or the network. The same input gives the same text, byte for byte: that is how
the cluster track knows that the files on main are the bot's and are of today.
"""

from release_planner import candidates, cluster_patches, ladder, one_line, versions
from release_planner.release_notes import REPOSITORY
from release_planner.releases_edit import put_cluster_patch

NOTES = "docs/release-notes/%s.md"
OPERATOR, KUBE_VIP = "k4all-operator", "kube-vip"


def paths(version):
    """The files of a release pull request, and no other one."""
    return cluster_patches.RELEASES, NOTES % version, ladder.DOCS


def next_version(latest, known):
    """The next patch number of the stream of ``latest``. known: every version that has a
    tag, a release or an entry in releases.yaml. Cluster patches and node patches share
    the numbers, and a number is never used twice, also not one that was given up."""
    key = versions.release_key
    major, minor, _, _ = key(latest)
    used = [key(version)[2] for version in {latest, *known}
            if key(version) and key(version)[:2] == (major, minor)]
    return "v%d.%d.%d" % (major, minor, max(used) + 1)


def taken(version, tags, releases, doc=None):
    """Where ``version`` exists already, as texts. releases: the names of GitHub's
    releases, drafts too. doc: releases.yaml, when it must not have the entry yet."""
    normalize, found = versions.tool().normalize_version, []
    if version in tags:
        found.append("the tag %s exists already" % version)
    if version in releases:
        found.append("GitHub has a release %s already" % version)
    for name in ("releases", "clusterPatches", "givenUp") if doc else ():
        if version in [normalize(str(row.get("version"))) for row in doc.get(name) or []]:
            found.append("releases.yaml lists %s already, in `%s`" % (version, name))
    return found


def image_release(doc, version):
    """The newest release of `releases` before ``version`` that is not blocked. ValueError."""
    key, normalize = versions.release_key, versions.tool().normalize_version
    before = [normalize(row["version"]) for row in doc["releases"] if not row.get("blocked")
              and key(normalize(row["version"])) and key(normalize(row["version"])) < key(version)]
    if not before:
        raise ValueError("releases.yaml has no release with an OS image before %s" % version)
    return max(before, key=key)


def broken_rules(doc, version):
    """What build-graph.py would refuse in releases.yaml with the new entry, so after the
    tag: the rules of a cluster patch (k4all-upgrade)."""
    tool = versions.tool()
    patches, problems = cluster_patches.read(doc)
    if version not in [patch.version for patch in patches]:
        return problems or ["releases.yaml does not list %s" % version]
    return problems + tool.validate_cluster_patches(tool.load_graph(doc), patches)


# --- the texts -------------------------------------------------------------------------
def said_of(moves):
    """MetalLB v0.16.2, Rook 1.21.6: the new versions, without the intermediate ones."""
    return ", ".join("%s %s" % (move.entry.name, one_line(move.new) if move.new else "(removed)")
                     for move in moves if not move.step)


def graph_notes(image, moves, operator):
    """The short notes of the entry, which the Upgrades page shows. They name the
    operator that the release brings, moved or not."""
    said = said_of([move for move in moves if move.entry.name != OPERATOR])
    return ("%s The nodes stay on %s: no node is drained or rebooted. It comes with %s %s. The "
            "release notes have what changes, and the new images for a mirror."
            % ("Updates of the cluster's components: %s." % said if said else
               "An update of the cluster's components.", image, OPERATOR, operator))


def notes(version, image, sections, included):
    """docs/release-notes/VERSION.md. sections: what `release-notes changes` prints.
    included: the numbers of the pull requests that it ships."""
    links = ", ".join("[#%d](%s/pull/%d)" % (number, REPOSITORY, number) for number in included)
    return (
        "%s is a cluster patch: it updates components of the cluster. It has no OS image: no node "
        "is drained or rebooted, and the nodes stay on %s. Kubernetes, CRI-O and Fedora do not "
        "change.\n\nThe release automation of k4all made this release and these notes. Read "
        "upstream's notes of a component that is important for you before you update.\n\n"
        "%s\n### Changes in k4all\n\nThe pull requests with these changes: %s.\n"
        % (version, image, sections, links))


def files(releases, docs, version, image, moves, operator, sections, included):
    """{path: text} of the three files, from the texts of releases.yaml and
    docs/upgrades.md on main. The entry of ``version`` may be there already. EditError,
    ValueError."""
    import yaml
    written = put_cluster_patch(releases, version, image, graph_notes(image, moves, operator))
    doc = yaml.safe_load(written)
    return dict(zip(paths(version), (
        written, notes(version, image, sections, included), ladder.write(docs, doc))))


def follows(version, latest, tags, doc, was_latest, published):
    """Why ``version`` cannot be the release after ``latest``, as texts: one that was given
    up, and whose entry does not say which release follows it. doc: with its entry."""
    listed, _ = candidates.entries(doc)
    return ["%s%s" % (problem.what, ". A person has to %s" % problem.edit if problem.edit else
                      ". A person has to delete the tag %s" % problem.delete if problem.delete
                      else "")
            for problem in candidates.problems(version, latest, tags, listed, was_latest, published)]
