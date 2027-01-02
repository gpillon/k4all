# SPDX-License-Identifier: GPL-3.0-or-later
"""When the cluster track cuts a cluster patch, and what it tags (k4all#257, ADR-0020).

`main` takes changes only through pull requests, so a cut has two steps: the release
bot's **release pull request**, with the entry in releases.yaml, the notes and the
shared row of docs/upgrades.md; and the tag, on the merge of it.

One question decides between them: does main have the three files that the planner
writes from main as it is now?

  no, and no entry      the release pull request is opened, or made again
  no, and the bot's     something that ships came to main after the files were made:
  entry is there        they are made again, with the same version
  yes                   the tag

So a run that stopped half-way needs no memory: the next one asks the same question.

The facts, of bootc/upgrade/cut-facts.sh, in one directory:

  releases.json, tags.json, <version>/release.json   as for `promote-facts.sh DIR next`
  tag-dates.json   {tag: when it was made}
  pulls.json       the open pull requests into main: [{number, author, headRef,
                   sameRepo, created, permission, releases}]. permission: what GitHub
                   says that its author may do here ("admin", "write", "read", "none"),
                   or null when it does not say it, and for one of a fork. releases:
                   whether it changes releases.yaml; then pulls/NUMBER.yaml is that
                   file at its head
  branches.json    the names of the branches of this repository
  branch-dates.json, listed-since.json
                   {release branch: when its first commit was made that main does not
                   have, or, when it has none, the one that it points to} and {version
                   without a tag: when its entry came to main}. What is there for too
                   long is red, so a date that is missing is red too
  draft-dates.json {tag that a draft release names: when somebody changed it last}. Only a
                   token with contents: write sees a draft
  classify-*.json  what came to main since the last release (watch-facts/classify.sh)
  written-by.json  {version without a tag: the addresses of who last changed its entry
                   in releases.yaml and its notes}
  head.json        {commit} of the checkout: the main that all this is about
  latest.yaml      the release manifest of the Latest release

and with `notes` also charts/ (chart-facts.sh, with its plan.json), upstream.json and
platforms.json. A fact that is missing is a red reason, never "nothing is in the way".
"""

import collections
import os

from release_planner import bot_branches, bot_owned, candidates, classifier, cluster_patches, entry
from release_planner import given_up, in_flight, ladder, promotion, release_notes, take_now, versions
from release_planner.facts import FactError, read_file
from release_planner.manifest_edit import EditError
from release_planner.policy import MANIFEST, PolicyError, load_components

NOTHING, WAIT, STOP, WRITE, TAG = "nothing", "wait", "stop", "write", "tag"
# What the job with the bot's key has in the place of the notes on the versions and the
# images: it never renders upstream's charts. In the notes of a node patch it is in the place of
# what our images have too. No text has this character.
NOT_KNOWN = "\0"
TAKING_BACK = "docs/releasing.md, \"Taking a release back\""
OTHER = 3       # exit code: nothing is red, and nothing may be cut

# GitHub and main, read once. holds: [in_flight.Hold]. mine: the version whose entry
# the release bot wrote on main and that has no tag, or None. pull: the number of the
# bot's own open release pull request, or None. left_out: the lines about what looks
# like a release and holds nothing.
World = collections.namedtuple(
    "World", "latest tags releases published was_latest doc holds mine pull left_out")

# red: reasons for a person. waits: what a cut waits for, nobody has to act yet. since:
# {one of these texts: since when}. mine, pull: as in the World.
Plan = collections.namedtuple(
    "Plan", "action version image files red waits lines since mine pull")


# --- the facts ----------------------------------------------------------------------
def _listed(doc):
    """Every version in releases.yaml, a rehearsal and a given-up release too."""
    return [versions.tool().normalize_version(row["version"])
            for name in ("releases", "clusterPatches", given_up.LIST) for row in doc.get(name) or []]


def _list(facts, name):
    """The list in the fact ``name``: an empty mapping is not "there is none". FactError."""
    found = facts.json(name)
    if not isinstance(found, list):
        raise FactError("%s has no list" % name)
    return found


def _pulls(facts):
    """[(pull request, the versions of its releases.yaml)], for in_flight.pulls(). None in
    their place: nobody can say which version is new there."""
    found = []
    for pull in _list(facts, "pulls.json"):
        listed = ()
        if pull["releases"]:
            path = os.path.join(facts.directory, "pulls", "%d.yaml" % pull["number"])
            try:
                listed = _listed(read_file(path, dict, yaml=True))
                for version in listed:
                    versions.tool().parse_version(version)
            except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
                listed = None
        found.append((pull, listed))
    return found


def since(when):
    """The end of a line about something that is there since ``when``."""
    return " (since %s)" % when[:10] if when else ""


def _begun(doc):
    """{version: track} of the entries that the release bot made: only it writes
    `automatic: true`."""
    return {versions.tool().normalize_version(row["version"]): track
            for name, track in (("clusterPatches", "cluster"), ("releases", "node"))
            for row in doc.get(name) or [] if row.get("automatic") is True}


def _is_the_bots(facts, doc, version, track):
    """Whether the release bot wrote the entry of ``version`` and its notes for ``track``, and
    nobody changed them since."""
    return _begun(doc).get(version) == track and \
        facts.json("written-by.json").get(version) == [bot_owned.EMAIL]


def held(release, latest, was_latest, track="cluster"):
    """Why nothing is cut while ``release`` (in_flight.Release) is on its way. One that was
    promoted before waits for a person, and for no promotion."""
    if release.tag not in was_latest:
        return bot_owned.held(release, latest, track)
    return ("the release %s was %spromoted before, and Latest is %s: somebody took it back, or its "
            "promotion stopped halfway, and a person decides. If it was taken back: %s (%s)" % (
                release.tag, "tagged more than %d days ago and was " % in_flight.NORMAL.days
                if release.hangs else "", latest, candidates.after_taking_back(release.tag), TAKING_BACK))


def _entry(version, begun, track, tags, when, now):
    """The Hold of an entry on main without a tag that ``track`` does not tag."""
    if begun and (begun != track or not tags):
        return in_flight.of_a_track(version, begun, when, now)
    return in_flight.entry(version, begun is not None, when, now)


def read_world(facts, now, track="cluster", tags_it=True):
    """The World, as ``track`` sees it: the release of the other one is somebody's. tags_it:
    whether the track tags what it began; else a person does, and there is no ``mine``. now: a
    datetime, in UTC. FactError."""
    branch = in_flight.BRANCHES[track]
    releases = promotion.read_releases(facts)
    latest = promotion.the_latest(releases)
    tags = promotion.read_tags(facts, latest)
    listed, _, broken = promotion.read_entries(facts)
    if broken:
        raise FactError("releases.yaml: %s" % "; ".join(broken))
    try:
        doc = cluster_patches.load(facts.repo_path(cluster_patches.RELEASES))
        dates = facts.json("tag-dates.json")
        if set(tags) - set(dates):
            raise FactError("tag-dates.json does not have the tag %s" % min(set(tags) - set(dates)))
        was_latest = promotion.was_latest(facts, releases, latest)
        holds = [in_flight.Hold(held(release, latest.tag, was_latest, track), release.hangs, release.since)
                 for release in in_flight.releases(latest.tag, dates, doc, now)]
        holds += in_flight.rehearsals(dates, now)
        holds += in_flight.drafts(latest.tag, [release.tag for release in releases
                                               if release.draft and release.tag not in tags],
                                  facts.json("draft-dates.json"), now)
        ready = in_flight.prepared(latest.tag, tags, listed)
        mine = [version for version in ready if _is_the_bots(facts, doc, version, track)]
        if len(ready) != 1 or not tags_it:
            mine = []       # one of them is not the bot's, or a person has to choose
        listed_since = facts.json("listed-since.json")
        holds += [_entry(version, _begun(doc).get(version), track, tags_it, listed_since[version], now)
                  for version in ready if version not in mine]
        pulls = _pulls(facts)
        theirs, left_out = in_flight.pulls(latest.tag, _listed(doc), pulls, now, branch)
        holds += theirs
        if track == "cluster" and not mine:     # what main has to be tagged for waits for nothing new
            holds += take_now.holding(pulls, now)
        holds += in_flight.branches(latest.tag, _list(facts, "branches.json"), pulls,
                                    facts.json("branch-dates.json"), now)
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise FactError("the facts are not in the format of cut-facts.sh: %r" % exc) from None
    return World(latest.tag, tags, releases,
                 {release.tag for release in releases if not release.draft},
                 was_latest, doc, holds, (mine or [None])[0],
                 next((pull["number"] for pull, _ in pulls if in_flight.is_the_bots(pull, branch)),
                      None),
                 left_out)


def read_text(path):
    """The file at ``path`` with its line ends, or None when there is none."""
    try:
        with open(path, encoding="utf-8", newline="") as fh:
            return fh.read()
    except FileNotFoundError:
        return None


# --- what stands in the way -------------------------------------------------------------
def _ships(facts, world):
    """What main ships in a cluster patch now, as classifier.classify(). FactError."""
    found = classifier.classify("cluster", facts)
    if not found["red"] and found["since"] != world.latest:
        raise FactError("the Latest release was %s and then %s while the run looked"
                        % (found["since"], world.latest))
    return found


def _for_another_class(held, now):
    """The Hold of a change on main, of classifier.classify(), that a cluster patch cannot
    ship. FactError."""
    try:
        hangs = in_flight.too_old(held["since"], now, in_flight.LONG)
    except (TypeError, ValueError):
        raise FactError("when #%d was merged" % held["pullRequest"]) from None
    return in_flight.Hold(
        "no cluster patch may be cut: %s. Make that release, or take #%d out of main again"
        % (held["reason"], held["pullRequest"]), hangs, held["since"])


def _after_a_given_up_minor(doc, version, why, now):
    """The Hold of the minor ``version`` that was given up: main has its content, and only the
    next minor ships that (k4all#413). why: of classifier.waits_for_a_minor()."""
    when = "%sT00:00:00Z" % given_up.read(doc)[version].date
    return in_flight.Hold("no cluster patch may be cut: %s" % why,
                          in_flight.too_old(when, now, in_flight.LONG), when)


def stands_in_the_way(facts, world, now):
    """(red reasons, the Holds, what ships): the questions that are asked before the
    release pull request, before its merge, and before the tag. FactError."""
    ships = _ships(facts, world)
    red = list(ships["red"])
    if red or not (ships["class"] or ships["waitsFor"] or ships["onItsWay"] or world.mine):
        return red, [], ships
    holds = [_for_another_class(held, now) for held in ships["waitsFor"]] + world.holds
    if ships["gaveUp"]:
        holds.append(_after_a_given_up_minor(world.doc, ships["gaveUp"],
                                             classifier.waits_for_a_minor(ships), now))
    # A person has to look at the one that is there for too long.
    red += [hold.why + since(hold.since) for hold in holds if hold.hangs]
    if world.mine and not ships["class"]:
        red.append("releases.yaml on main lists %s, and main has nothing that it would bring: take "
                   "its entry out, with its notes" % world.mine)
    return red, holds, ships


def bad_on_main(world):
    """Why the bot makes no release of what main has now: a text for each patch that is newer
    than the Latest release and was taken back from Latest, and one for the Latest release when
    main blocks it. Until main blocks one that was taken back, it is a release on its way, and
    nobody asks here.

    main can still have what was wrong with it, and the same content under the next number is
    as green as before. That main has the repair, a person says by making the next release:
    when that is Latest, this is over. No line in a file says it. `fixedBy` would also say
    that no cluster has the release, and then a pin may go back (candidates.failed()). And
    the notes of the bot compare with the Latest release: a cluster that runs the one that
    was taken back would read nothing about itself. A minor that was taken back has its own
    reason, of entry.follows() or of _after_a_given_up_minor()."""
    back = [version for version in sorted(world.was_latest, key=versions.release_key)
            if not given_up.is_minor(version)]
    red = ["%s was Latest and was taken back, and main can still have what was wrong with it. The "
           "bot cuts nothing until a newer release is Latest: a person makes the next release, with "
           "the repair (%s)" % (version, TAKING_BACK) for version in back]
    if back and world.mine:
        red.append("main has the entry and the notes of %s, which the bot does not tag now: take both out "
                   "of main" % world.mine)
    latest = candidates.entries(world.doc)[0].get(world.latest)
    if latest and latest.why:
        does, undo = ("gives it up", "takes it out of `%s`" % given_up.LIST) if latest.given_up else (
            "blocks it", "takes `blocked` off it")
        red.append("%s is the Latest release, and main %s: clusters still take it, and main can still have "
                   "what is wrong with it. The bot cuts nothing until a newer release is Latest, or a person "
                   "takes its promotion back or %s (%s)" % (world.latest, does, undo, TAKING_BACK))
    return red


def wrong_version(world, version, image, doc):
    """Why ``version`` cannot be tagged, as texts. doc: releases.yaml with its entry."""
    red = entry.taken(version, world.tags, {release.tag for release in world.releases})
    red += ["%s cannot be the next release: %s" % (version, why) for why in
            entry.follows(version, world.latest, world.tags, doc, world.was_latest,
                          world.published)]
    red += entry.broken_rules(doc, version)
    [found] = [release for release in world.releases if release.tag == image and not release.draft
               ] or [None]
    if found is None or found.prerelease:
        red.append("the image release %s of %s is not published as a release" % (image, version))
    return red


# --- the files -----------------------------------------------------------------------------
def moves_of(facts):
    """(the Moves since the Latest release, the pinned operator, red reasons)."""
    from release_planner.policy import POLICY, load_policy
    old, new = [load_components(path) for path in (
        os.path.join(facts.directory, "latest.yaml"), facts.repo_path(MANIFEST))]
    pins = [(components.get(entry.KUBE_VIP) or {}).get("version") for components in (old, new)]
    red = ["kube-vip is %s on main and %s in the Latest release, and a cluster patch cannot move "
           "it: the nodes have it in their image" % (pins[1], pins[0])] if pins[0] != pins[1] else []
    return (release_notes.moved(load_policy(facts.repo_path(POLICY)), old, new),
            new[entry.OPERATOR]["version"], red)


def make(facts, world, version, ships, sections):
    """(the image release, {path: text}, red reasons): the files that main has to have
    before ``version`` is tagged. sections: of the notes. FactError."""
    try:
        moves, operator, red = moves_of(facts)
        image = entry.image_release(world.doc, version)
        texts = [read_text(facts.repo_path(path))
                 for path in (cluster_patches.RELEASES, ladder.DOCS)]
        files = entry.files(*texts, version, image, moves, operator, sections, ships["included"])
        doc = cluster_patches.load_text(files[cluster_patches.RELEASES])
        return image, files, red + wrong_version(world, version, image, doc)
    except (EditError, PolicyError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise FactError("the files of %s cannot be made: %s" % (version, exc)) from None


def version_of(world):
    """The version that the track cuts next: the one that it began, or a new one."""
    return world.mine or entry.next_version(
        world.latest, set(world.tags) | set(_listed(world.doc)) | {
            release.tag for release in world.releases})


def not_known(text, made):
    """[what ``text`` has in each place where ``made``, of the planner, has NOT_KNOWN], or None
    when the rest is not the same. Both can be None: a file that is not there."""
    if text is None or made is None:
        return [] if text is made else None
    first, *middle = made.split(NOT_KNOWN)
    if not middle:
        return [] if text == made else None
    if not text.startswith(first):
        return None
    found, rest = [], text[len(first):]
    for each in middle[:-1]:
        there, known, rest = rest.partition(each)
        if not known:
            return None
        found.append(there)
    last = middle[-1]
    return found + [rest[:len(rest) - len(last)]] if rest.endswith(last) else None


def as_written(text, made):
    """Whether ``text`` is what the planner writes, ``made``; anything may be where that
    has NOT_KNOWN."""
    return not_known(text, made) is not None


def decide(facts, now, sections=None):
    """The Plan. sections(world): the text of the notes on the versions and the images,
    and why it is not complete. Without it the notes have NOT_KNOWN there."""
    plan = Plan(STOP, None, None, {}, [], [], [], {}, None, None)
    try:
        world = read_world(facts, now)
        plan = plan._replace(mine=world.mine, pull=world.pull, lines=world.left_out)
        red, holds, ships = stands_in_the_way(facts, world, now)
        waits = [hold.why for hold in holds if not hold.hangs]
        plan = plan._replace(red=red, waits=waits, lines=world.left_out + classifier.lines(ships),
                             since={hold.why: hold.since for hold in holds})
        if red or waits:
            return plan._replace(action=STOP if red else WAIT)
        if ships["class"] is None:
            return plan._replace(action=NOTHING)
        version = version_of(world)
        text, problems = sections(world) if sections else (NOT_KNOWN, [])
        image, files, wrong = make(facts, world, version, ships, text)
        # A person who makes the release asks for the files too (`entry`): not in make().
        plan = plan._replace(version=version, image=image, files=files,
                             red=problems + wrong + bad_on_main(world))
        if plan.red:
            return plan
        right = all(as_written(read_text(facts.repo_path(path)), text)
                    for path, text in files.items())
        return plan._replace(action=TAG if right else WRITE)
    except FactError as exc:
        return plan._replace(action=STOP, red=plan.red + ["could not check: %s" % exc])


# --- the release pull request on top of main ---------------------------------------------------
def wrong_merge(entries, merged, files):
    """Why the merge of the pull request would not give main the ``files`` and nothing else.
    One without a text goes. entries: the diff from main to that merge, of
    bot_owned.read_diff(). merged: {path: text} of the merge."""
    wrong = ["%s changes too" % bot_owned.cell(path) for *_, path in entries if path not in files]
    for old, new, status, path in entries:
        if path in files and files[path] is None:
            if status != "D":
                wrong.append("%s does not go" % bot_owned.cell(path))
        elif path in files and (new != bot_owned.FILE or status not in "AM"
                                or old not in (bot_owned.FILE, bot_owned.NONE)):
            wrong.append("%s is not changed as a file of text" % bot_owned.cell(path))
    return wrong + ["%s is not what the bot writes today" % bot_owned.cell(path)
                    for path in files if not as_written(merged.get(path), files[path])]


# --- the texts -----------------------------------------------------------------------------------
DOCS = "https://github.com/gpillon/k4all/blob/main/docs/releasing.md" \
    "#the-cluster-track-cuts-a-cluster-patch"


def title(version):
    return "chore(release): %s" % version


def closing(run_url):
    """The comment on the release pull request that the bot closes."""
    return ("The release bot closes this: its files are not the ones of the next release any more. "
            "A release that somebody makes, or an update that a person asked for, goes first, or "
            "`main` has nothing left that a cluster patch ships: [the run](%s) says which. When a "
            "cluster patch can be cut again, the cluster track opens a new pull request.\n\n"
            "[How the cluster track cuts a cluster patch](%s)\n" % (run_url, DOCS))


def body(version, image, run_url):
    """The text of the release pull request."""
    return (
        "The release automation cuts %s, a cluster patch on %s, from `main` as it is now.\n\n"
        "The release bot wrote these three files, and no other file changes:\n\n%s\n\n"
        "When the required checks are green, the bot makes the files again and compares them, "
        "merges this, and tags the merge. The tag builds the release and publishes it as a "
        "prerelease: no cluster takes it by itself before its promotion.\n\n"
        "To stop it, add the label `hold`, make this a draft, or ask for changes in a review. With "
        "a commit of somebody else in it, this is not the bot's any more: then a person merges it "
        "and tags `%s` on `main`.\n\n"
        "[How the cluster track cuts a cluster patch](%s) · [The run](%s)\n"
        % (version, image, "\n".join("- `%s`" % path for path in entry.paths(version)),
           version, DOCS, run_url))


def merge_message(pull, version, run_url):
    """(subject, text) of the merge commit; nothing in it is from the pull request."""
    return ("Merge pull request #%d from %s/%s" % (
                pull["number"], pull["baseRepo"].partition("/")[0],
                bot_branches.named(in_flight.BRANCH, pull["headRef"])),
            "The release files of %s. Merged by the release bot itself: it wrote every changed\n"
            "line, and the required checks were green (k4all#257).\n\nVerdict: %s\n"
            % (version, run_url))


def tag_message(version):
    return "K4All %s\n\nCut by the cluster track of the release automation (k4all#257).\n" % version
