# SPDX-License-Identifier: GPL-3.0-or-later
"""Whether a release is being made, so that `main` must not move by itself, and the
cluster track cuts none of its own. Nothing here reads a file or the network."""

import collections
import datetime

from release_planner import candidates, code, versions
from release_planner.classifier import RELEASE_BOT

# The promotion runs every Thursday and wants a release that is 24 hours old
# (k4all#254): when nothing is wrong, a release waits for 8 days at most.
NORMAL = datetime.timedelta(days=8)

# A final version that is tagged and not the Latest release yet. hangs: it
# waits for longer than it should. since: when it was tagged.
Release = collections.namedtuple("Release", "tag hangs since")

# Why the cluster track cuts nothing now. why: the same text in each run. hangs: it
# is there for longer than it should be, so a person has to look. since: since when it
# is there, a time in UTC, or None when nobody knows.
Hold = collections.namedtuple("Hold", "why hangs since")

# The branch of the release bot's own release pull request.
BRANCH = "bot/release"
# A branch with one of these names and a version is somebody's release: release/v2.8.3,
# release-v2.8.3. One without a version (release-notes-typo) is not.
OF_A_RELEASE = ("release/", "release-")


def _too_old(when, now):
    """Whether ``when``, a time of git or of GitHub in UTC, is too long ago. ValueError."""
    return now - datetime.datetime.strptime(when, "%Y-%m-%dT%H:%M:%SZ") > NORMAL


def releases(latest, tags, graph, now):
    """The Releases on their way, as candidates.on_its_way says. Each is a candidate
    that waits for its promotion, or its release job did not publish it yet, or
    somebody took it back from Latest. tags: {tag: when it was made}. graph:
    releases.yaml, of cluster_patches.load. now: a datetime, in UTC. ValueError
    when ``latest`` is not one of ``tags``, or a date cannot be read."""
    if versions.release_key(latest) is None or latest not in tags:
        raise ValueError("the Latest release %r is not one of the tags" % latest)
    listed, _ = candidates.entries(graph)
    return [Release(tag, _too_old(tags[tag], now), tags[tag])
            for tag in candidates.on_its_way(latest, tags, listed)]


# --- a release that a person makes -----------------------------------------------------
def rehearsals(tags, now):
    """[Hold], one at most, for the tags of rehearsals (v2.9.0-rc.1) that are newer than
    every final release: somebody prepares that one. Its time is the one of the tag that
    was made last: a release with many rehearsals takes longer, and nobody forgot it.
    tags: {tag: when it was made}. ValueError."""
    tool = versions.tool()
    newest = max(filter(None, map(versions.release_key, tags)), default=None)
    if newest is None:
        raise ValueError("no tag is one of a final release")
    found = [tag for tag in tags if tool.is_version(tag) and versions.release_key(tag) is None
             and tool.parse_version(tag) > newest]
    if not found:
        return []
    last = max(found, key=lambda tag: (tags[tag], tool.parse_version(tag)))
    older = ", ".join(sorted((tag for tag in found if tag != last), key=tool.parse_version))
    return [Hold("the rehearsal %s is tagged, and no final release is newer: somebody prepares "
                 "one. If nobody does, delete that tag%s"
                 % (last, older and ", and the older ones: " + older),
                 _too_old(tags[last], now), tags[last])]


def drafts(latest, names):
    """[Hold] for the draft releases ``names`` that are newer than ``latest``. Only a token
    that may write sees a draft. The date that GitHub gives can be the one of its commit."""
    tool = versions.tool()
    return [Hold("%s is a draft release on GitHub: somebody prepares it" % name, False, None)
            for name in sorted(names) if tool.is_version(name)
            and tool.parse_version(name) > versions.release_key(latest)]


def prepared(latest, tags, listed):
    """The versions that releases.yaml of main lists and that have no tag, the oldest
    first."""
    return [version for version in candidates.on_its_way(latest, listed, listed)
            if version not in tags]


def is_the_bots(pull):
    """Whether an open pull request is the release bot's own release pull request."""
    return (pull["headRef"], pull["author"], pull["sameRepo"]) == (BRANCH, RELEASE_BOT, True)


def _of_a_release(name, latest):
    """Whether the branch ``name`` is one of a release that is not out yet."""
    tool = versions.tool()
    return any(name.startswith(prefix) and tool.is_version(name[len(prefix):])
               and tool.parse_version(name[len(prefix):]) > versions.release_key(latest)
               for prefix in OF_A_RELEASE)


def pulls(latest, on_main, found, now):
    """[Hold] for the open release pull requests of somebody who can write here. One of a
    fork is none: anybody can open it, and only we decide what stops the track. Once it
    is merged, its entry on main counts. on_main: the versions that releases.yaml of main
    lists. found: [({number, author, headRef, sameRepo, created}, the versions of its
    releases.yaml, None when that cannot be read, or an empty list when it does not change
    the file)]. ValueError."""
    holds = []
    for pull, listed in found:
        if is_the_bots(pull) or not pull["sameRepo"]:
            continue
        new = sorted(set(listed or ()) - set(on_main), key=versions.tool().parse_version)
        if listed is None:
            why = "it changes releases.yaml, and its versions cannot be read"
        elif new:
            why = "it lists %s" % " and ".join(new)
        elif _of_a_release(pull["headRef"], latest):
            why = "its branch is %s" % code(pull["headRef"])
        else:
            continue
        holds.append(Hold("#%d is an open release pull request (%s)" % (pull["number"], why),
                          _too_old(pull["created"], now), pull["created"]))
    return holds


def branches(latest, names, found, since):
    """[Hold] for the release branches of this repository with no open pull request
    (``found``, as for pulls()). since: {branch: when its first own commit was made}."""
    open_ones = {pull["headRef"] for pull, _ in found if pull["sameRepo"]}
    return [Hold("the branch %s is there: somebody prepares a release. If nobody does, delete "
                 "it" % code(name), False, since.get(name))
            for name in sorted(names) if name not in open_ones and _of_a_release(name, latest)]
