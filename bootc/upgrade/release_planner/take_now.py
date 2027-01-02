# SPDX-License-Identifier: GPL-3.0-or-later
"""The versions that a person asks the cluster track for before they are old enough: the input
`take_now` of cluster-track.yaml, a list of components. For these alone the age does not count
(bumps.py). All the other rules do, and holds.yaml too, which stops nothing else that is in line.

They come in a pull request of their own, from a branch of its own, which the bot never merges.
A run without the input leaves the components of an open one out of its own pull request, and
cuts no release before a person merged it or closed it. Nothing here reads the network."""

import os
import re

from release_planner import bot_branches, bot_owned, bumps, cluster_track, in_flight, one_line
from release_planner.cluster_track import cell, move_of
from release_planner.facts import FactError
from release_planner.holds import HOLDS, decision
from release_planner.policy import (POLICY, PolicyError, load_components, read_places,
                                    read_steps)

BRANCH = "bot/take-now"     # or bot/take-now.2 and so on: bot_branches.py
INPUT = re.compile(r"[a-z0-9-]+(?: *, *[a-z0-9-]+)*")
TOGETHER = "moves with "    # bumps.py: what waits for another part of its group


class AskedError(Exception):
    """Nobody can take what the input names, so nothing is written."""


def names(text, policy):
    """The components that ``text``, the input, names; () when it is empty. policy: the entries
    of the policy. AskedError. Its message does not repeat a text that is no list."""
    if not text:
        return ()
    if not INPUT.fullmatch(text):
        raise AskedError("the input `take_now` is no list of components, as `hangar, cellar`")
    found = tuple(dict.fromkeys(re.split(" *, *", text)))
    tracks = {entry.name: entry.track for entry in policy}
    unknown = [name for name in found if name not in tracks]
    if unknown:
        raise AskedError("`take_now` names %s, and `%s` has no component with that name"
                         % (", ".join(unknown), POLICY))
    others = [name for name in found if tracks[name] != "cluster"]
    if others:
        raise AskedError("`take_now` names %s: that comes with a new system image, and the cluster "
                         "track does not move it" % ", ".join(others))
    return found


def again(asked):
    """The command with which a person starts the track for these components."""
    return ("`gh workflow run cluster-track.yaml --ref main -f dry_run=false -f take_now=\"%s\"`"
            % ", ".join(asked))


# --- what moves -----------------------------------------------------------------------------
def of(bump, asked):
    """``bump``, the output of bumps.decide(), with the groups and the updates of ``asked`` only."""
    return dict(
        bump, inLine=[group for group in bump["inLine"]
                      if any(update["name"] in asked for update in group["updates"])],
        **{key: [update for update in bump[key] if update["name"] in asked]
           for key in ("outOfLine", "notYet")})


def choose(bump, asked, holds, today):
    """(groups, red reasons, lines): what moves for ``asked``, whole groups that have no other
    component, and why the rest of it does not. bump: of bumps.decide() for these names."""
    mine = of(bump, asked)
    groups, red = cluster_track.choose(mine)
    taken, lines = [], []
    for group in groups:
        others = [update["name"] for update in group["updates"] if update["name"] not in asked]
        holding = [] if others else [(update, state.hold) for update in group["updates"]
                                     for state in [decision(update, holds, today)] if state.held]
        if not others and not holding:
            taken.append(group)
        if others:
            lines += [_name_it_too(update, others) for update in group["updates"]
                      if update["name"] in asked]
        elif holding:
            lines += ["%s, on hold until %s: `%s` has the hold of %s %s (%s)" % (
                move_of(update), hold.expires, HOLDS, hold.component, hold.version,
                cell(hold.reason)) for update, hold in holding]
            lines += ["%s, not yet: moves with %s, which is on hold" % (
                move_of(update), holding[0][0]["name"]) for update in group["updates"]
                      if all(update is not held for held, _ in holding)]
    waiting = []
    young = {update["name"] for update in bump["notYet"] if bumps.TOO_YOUNG in update["why"]}
    for update in mine["notYet"]:
        others = [name for name in update["why"].removeprefix(TOGETHER).split(", ")
                  if update["why"].startswith(TOGETHER) and name not in asked]
        if others and young.issuperset(others):     # else a person who names it gets no further
            lines.append(_name_it_too(update, others))
        else:
            waiting.append(update)
    lines += cluster_track.held_back(dict(mine, notYet=waiting), holds, today)
    newer = {update["name"] for key in ("outOfLine", "notYet") for update in mine[key]} | {
        update["name"] for group in mine["inLine"] for update in group["updates"]}
    lines += ["%(name)s: nothing is newer than %(version)s, which main has" % each
              for each in bump["checked"] if each["name"] in asked and each["name"] not in newer]
    return taken, red, lines


def _name_it_too(update, others):
    return "%s: it moves only together with %s, so `take_now` has to name that too" % (
        move_of(update), " and ".join(others))


def errors(bump, asked, policy):
    """What could not be checked of ``asked``, and of what moves only together with it."""
    groups = {entry.group for entry in policy if entry.name in asked}
    there = {entry.name for entry in policy if entry.group in groups}
    return [each for each in bump["errors"] if each["name"] in there]


def _old(update):
    return ("%d day%s old" % (update["age"], "s" if update["age"] > 1 else "") if update["age"]
            else "less than a day old")


def ages(groups):
    """One line for each update: how old its version is."""
    return ["%s is %s" % (move_of(update), _old(update))
            for group in groups for update in group["updates"]]


# --- the texts ------------------------------------------------------------------------------
def never(what):
    """Why the bot does not merge ``what``, whatever the switch says."""
    return ("a person asked for %s without the wait of %d days. That wait is what protects `main` "
            "from a version that upstream takes back, or that somebody else put there. So the "
            "release bot never merges this, whatever `autoMerge` says: a person reads upstream's "
            "changes, and merges it" % (what, bumps.MINIMUM_AGE_DAYS))


def title(groups):
    return cluster_track.title(groups) + ", asked for by a person"


def body(groups, lines, unchecked, run_url):
    """The pull request's text. lines: what was asked for and is not here. unchecked: the names
    that could not be checked."""
    parts = ["**A person asked for these versions now.** By itself the cluster track takes a "
             "version only when it is at least %d days old:\n\n%s"
             % (bumps.MINIMUM_AGE_DAYS, "\n".join("- " + one_line(line) for line in ages(groups))),
             "**The release bot never merges this**, whatever `autoMerge` says. Read upstream's "
             "changes, and merge it when the required checks are green: without the wait, nothing "
             "else stands between a bad version and `main`. All the other rules were kept: the line "
             "of each pin, the holds, the digests, and what moves only together.",
             cluster_track.table(groups)]
    if lines:
        parts.append("Asked for, and not in this pull request:\n\n"
                     + "\n".join("- " + one_line(line) for line in lines))
    if unchecked:
        parts.append("Could not be checked, so not here either: %s. The run says why."
                     % ", ".join(unchecked))
    parts.append("While this is open, the cluster track leaves these components out of its own "
                 "pull request, and cuts no release. Close this when nobody wants it any more: the "
                 "track then takes the versions when they are old enough.")
    parts.append("Made by [this run](%s). Only a run that names these components again updates it. "
                 "With a commit of somebody else in it, the bot leaves it as it is." % run_url)
    return "\n\n".join(parts) + "\n"


# --- an open one ------------------------------------------------------------------------------
def _versions(components, entry):
    """{pin: the newest version that a place of it has}. A pin that is not there is left out:
    main can have more of them than an older branch."""
    places = [(pin, text) for pin in entry.pins + entry.app_pins
              for _, text, _ in read_places(components, pin)] + read_steps(components, entry)
    found = {}
    for pin, text in places:
        found[pin] = max(filter(None, (found.get(pin), bumps.parse(text))), default=None)
    return found


def _newer_in(theirs, ours, policy):
    """The components of the cluster track for which the manifest ``theirs`` has a newer version
    than ``ours``. An older one is no move: main went on since that branch was made."""
    found = set()
    for entry in policy:
        if entry.track == "cluster":
            old = _versions(ours, entry)
            if any(new and old.get(pin) and new > old[pin]
                   for pin, new in _versions(theirs, entry).items()):
                found.add(entry.name)
    return found


def open_ones(facts, policy, ours):
    """{component: the number of the open pull request that moves it because a person asked}, of
    the facts of take-now-facts.sh. ours: the components of main's manifest. FactError."""
    found = {}
    try:
        for pull in facts.json("take-now.json"):
            if not bot_branches.is_the_bots(pull):
                continue        # anybody can open one from a branch that is there
            path = os.path.join(facts.directory, "take-now", "%d.yaml" % pull["number"])
            found.update(dict.fromkeys(_newer_in(load_components(path), ours, policy),
                                       pull["number"]))
    except (PolicyError, AttributeError, KeyError, TypeError) as exc:
        raise FactError("could not read the open pull request with the versions that a person asked "
                        "for: %s" % exc) from None
    return found


def forgets(asked, there):
    """AskedError when an open pull request has a component that this run does not name: to write
    it new would take out what somebody asked for before. there: of open_ones()."""
    left = sorted(set(there) - set(asked))
    if left:
        raise AskedError("#%d is open and has %s, which a person asked for before: name that in "
                         "`take_now` too, or close #%d first"
                         % (there[left[0]], " and ".join(left), there[left[0]]))


def without(groups, there):
    """(the groups that no open pull request of a person's request has, lines about the others)."""
    def number(group):
        return next((there[update["name"]] for update in group["updates"]
                     if update["name"] in there), None)
    return [group for group in groups if number(group) is None], [
        "%s, not here: #%d has %s, because a person asked for it" % (
            move_of(update), number(group), "it" if update["name"] in there else "what it moves with")
        for group in groups if number(group) is not None for update in group["updates"]]


CLOSED = ("Nothing is left to move here: #%s, which a person asked for, has the rest. When that one "
          "is closed and not merged, the next run opens a new pull request.")


def holding(pulls, now):
    """[in_flight.Hold]: no release is cut while one is open, because it would come without what
    somebody asked for. pulls: as for in_flight.pulls(). KeyError, ValueError."""
    return [in_flight.Hold(
        "#%d has versions that a person asked for, and a release now would come without them: merge "
        "it, or close it" % pull["number"],
        in_flight.too_old(pull["created"], now, bot_owned.STOP), pull["created"])
        for pull, _ in pulls if in_flight.is_the_bots(pull, BRANCH)]
