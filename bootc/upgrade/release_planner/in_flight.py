# SPDX-License-Identifier: GPL-3.0-or-later
"""Whether a release is being made, so that `main` must not move by itself, and the
cluster track cuts none of its own. Nothing here reads a file or the network."""

import collections
import datetime

from release_planner import bot_branches, candidates, code, versions

# The promotion runs every Thursday and wants a release that is 24 hours old
# (k4all#254): when nothing is wrong, a release waits for 8 days at most.
NORMAL = datetime.timedelta(days=8)
# For what a person may need some weeks: a release branch, a draft release, or the node patch
# or the minor that a change on main waits for. The cluster track runs every two weeks.
LONG = datetime.timedelta(days=28)

# A final version that is tagged and not the Latest release yet. hangs: it
# waits for longer than it should. since: when it was tagged.
Release = collections.namedtuple("Release", "tag hangs since")

# Why the cluster track cuts nothing now. why: what waits and what a person can do, the
# same text in each run. hangs: a person has to look, for most because it is there for
# longer than it should be. since: since when it is there, a time in UTC.
Hold = collections.namedtuple("Hold", "why hangs since")

# The branch of the release bot's own release pull request.
BRANCH = "bot/release"          # or bot/release.2 and so on: bot_branches.py
# {track: the branch of its own release pull request}
# "minor" is no track: a person merges that one, and tags the merge (k4all#265)
BRANCHES = {"cluster": BRANCH, "node": "bot/node-track", "minor": "bot/minor-release"}
# A branch with one of these names and a version is somebody's release: release/v2.8.3,
# release-v2.8.3. One without a version (release-notes-typo) is not.
OF_A_RELEASE = ("release/", "release-")

# What GitHub says that a person may do here: maintain is write there, and triage is read.
# Everybody may read a public repository. Any other answer is none.
WRITERS, STRANGERS = ("admin", "write"), ("read", "none")


def too_old(when, now, limit=NORMAL):
    """Whether ``when``, a time of git or of GitHub in UTC, is longer ago than ``limit``.
    ValueError; TypeError when there is no time."""
    return now - datetime.datetime.strptime(when, "%Y-%m-%dT%H:%M:%SZ") > limit


def releases(latest, tags, graph, now):
    """The Releases on their way, as candidates.on_its_way says. Each is a candidate
    that waits for its promotion, or its release job did not publish it yet, or
    somebody took it back from Latest. tags: {tag: when it was made}. graph:
    releases.yaml, of cluster_patches.load. now: a datetime, in UTC. ValueError
    when ``latest`` is not one of ``tags``, or a date cannot be read."""
    if versions.release_key(latest) is None or latest not in tags:
        raise ValueError("the Latest release %r is not one of the tags" % latest)
    listed, _ = candidates.entries(graph)
    return [Release(tag, too_old(tags[tag], now), tags[tag])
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
                 too_old(tags[last], now), tags[last])]


def drafts(latest, names, changed, now):
    """[Hold] for the draft releases ``names``, which have no tag, that are newer than
    ``latest``. Only a token that may write sees a draft. changed: {name: when somebody
    changed it last}. KeyError, ValueError."""
    tool = versions.tool()
    return [Hold("%s is a draft release on GitHub and has no tag: somebody prepares it, or a build "
                 "that was cancelled left it. If nobody does, delete that draft" % name,
                 too_old(changed[name], now, LONG), changed[name])
            for name in sorted(names) if tool.is_version(name)
            and tool.parse_version(name) > versions.release_key(latest)]


def prepared(latest, tags, listed):
    """The versions that releases.yaml of main lists and that have no tag, the oldest
    first."""
    return [version for version in candidates.on_its_way(latest, listed, listed)
            if version not in tags]


def entry(version, begun, when, now):
    """The Hold of an entry on main without a tag that the bot does not tag. begun: the
    release bot began it. Then nobody else knows that it waits, and a person has to look
    at once. when: since when it is there. ValueError, TypeError."""
    why = "releases.yaml on main lists %s, which has no tag" % version
    if begun:
        return Hold("%s. The release bot began that release and does not end it: somebody changed "
                    "the entry or the notes, or another entry has no tag either. Tag %s on main, or "
                    "take its entry and its notes out of main" % (why, version), True, when)
    return Hold("%s, and it is not as the release bot wrote it: a person makes that release. If "
                "nobody does, take its entry and its notes out of main" % why,
                too_old(when, now), when)


def of_a_track(version, track, when, now):
    """The Hold of an entry on main without a tag that the release bot wrote, for the one of
    another track, or of a node track that does not tag. ValueError, TypeError."""
    who = ("the node track prepared that release, and a person tags the merge of its pull request, or its "
           "next run does when `nodeTrack` is `node-patch`"
           if track == "node" else "the cluster track began that release, and its next run tags it")
    return Hold("releases.yaml on main lists %s, which has no tag: %s" % (version, who),
                too_old(when, now), when)


def is_the_bots(pull, branch=BRANCH):
    """Whether an open pull request is the release bot's own release pull request, from
    ``branch`` or a later name of it."""
    return (pull["sameRepo"] is True and bot_branches.is_the_bots(pull)
            and bot_branches.is_one_of(branch, pull["headRef"]))


def _of_a_release(name, latest):
    """Whether the branch ``name`` is one of a release that is not out yet."""
    tool = versions.tool()
    return any(name.startswith(prefix) and tool.is_version(name[len(prefix):])
               and tool.parse_version(name[len(prefix):]) > versions.release_key(latest)
               for prefix in OF_A_RELEASE)


def pulls(latest, on_main, found, now, branch=BRANCH):
    """([Hold], [line]) for the open release pull requests: a Hold for one of somebody who
    can write here, or of whom GitHub does not say it, and a line for one of a stranger,
    which is left out. One of a fork is none. Anybody can open both, and only we decide what
    stops the track. Once it is merged, its entry on main counts. on_main: the versions that
    releases.yaml of main lists. found: [({number, author, headRef, sameRepo, created,
    permission}, the versions of its releases.yaml, None when that cannot be read, or an
    empty list when it does not change the file)]. branch: of the track that asks: its own
    pull request holds nothing, and the one of the other track does. KeyError, ValueError."""
    holds, left_out = [], []
    for pull, listed in found:
        permission = pull["permission"]
        if is_the_bots(pull, branch) or not pull["sameRepo"]:
            continue
        if any(is_the_bots(pull, each) for each in BRANCHES.values()):
            permission = "write"        # GitHub says it of no App
        new = sorted(set(listed or ()) - set(on_main), key=versions.tool().parse_version)
        if listed is None:
            why = "it changes releases.yaml, and its versions cannot be read"
        elif new:
            why = "it lists %s" % " and ".join(new)
        elif _of_a_release(pull["headRef"], latest):
            why = "its branch is %s" % code(pull["headRef"])
        else:
            continue
        why = "#%d is an open release pull request (%s)" % (pull["number"], why)
        if permission in STRANGERS:
            left_out.append("Left out: %s, but its author cannot write to this repository, so it "
                            "holds nothing" % why)
            continue
        if permission not in WRITERS:
            why += (", and GitHub does not say whether its author can write to this repository, so "
                    "it counts")
        holds.append(Hold(why, too_old(pull["created"], now), pull["created"]))
    return holds, left_out


def branches(latest, names, found, since, now):
    """[Hold] for the release branches of this repository with no open pull request
    (``found``, as for pulls()) that counts: who pushed the branch can write here, whoever
    opened one from it. since: {branch: when its first own commit was made}. KeyError,
    ValueError."""
    open_ones = {pull["headRef"] for pull, _ in found
                 if pull["sameRepo"] and pull["permission"] not in STRANGERS}
    return [Hold("the branch %s is there: somebody prepares a release. If nobody does, delete "
                 "it" % code(name), too_old(since[name], now, LONG), since[name])
            for name in sorted(names) if name not in open_ones and _of_a_release(name, latest)]
