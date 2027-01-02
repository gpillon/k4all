# SPDX-License-Identifier: GPL-3.0-or-later
"""What the bump pull request of the cluster track moves, and what it says.
Used by `cluster-bump`; nothing here reads a file or the network."""

import re

from release_planner import TRACKS, bumps, one_line
from release_planner.holds import decision
from release_planner.policy import read_steps

SHORT_TITLE = 3     # updates that the title names
SHORT_LIST = 10     # lines about what does not move; the rest is folded
DOCS = ("https://github.com/gpillon/k4all/blob/main/CONTRIBUTING.md"
        "#when-the-release-bot-merges-by-itself")

# What the bot's yes does not say, for the pull request (and CONTRIBUTING.md).
NO_PROOF = ("That says who wrote the lines, not that the new versions are good. Nobody has read "
            "upstream's change: what stands between a bad upstream release and `main` is its age "
            "of %d days and the required checks." % bumps.MINIMUM_AGE_DAYS)


def choose(bump, track="cluster"):
    """(groups, reasons) from the output of `bump`: the groups the cluster
    track may move, and why it leaves the others to a human. The node track's
    groups are not its business. With ``track`` "node" it is the other way round."""
    groups, reasons = [], []
    for group in bump["inLine"]:
        if group["track"] != track:
            continue
        by_hand = [update["byHand"] for update in group["updates"] if update["byHand"]]
        if by_hand:
            reasons.append("%s is left to a human: %s" % (_moves(group), "; ".join(by_hand)))
        else:
            groups.append(group)
    return groups, reasons


def held_back(bump, holds, today):
    """Why the other newer versions of the cluster track's pins do not move,
    for the run's summary and the pull request: what is out of line first. Not
    red here: the watch asks a human about that, and ``holds`` only keep it
    quiet."""
    out, not_yet = [], []
    for update in bump["outOfLine"]:
        state = decision(update, holds, today)
        out.append((update, "out of line: " + ", ".join(update["why"]) + (
            ", held until %s (%s)" % (state.hold.expires, cell(state.hold.reason))
            if state.held else "")))
    for update in bump["notYet"]:
        if update["group"] is None:     # its age is not all that keeps it here
            out.append((update, "out of line, and " + update["why"]))
        else:
            not_yet.append((update, "not yet: " + update["why"]))
    return ["%s, %s" % (move_of(update), why)
            for update, why in out + not_yet if update["track"] == "cluster"]


def moves(groups):
    """Every place to edit."""
    return [pin for group in groups for update in group["updates"] for pin in update["pins"]]


DIGEST = re.compile(r"sha256:[0-9a-f]{64}")


def _is_in_line(move, same):
    """Whether ``move`` is to a newer version with the same first ``same``
    numbers, and written as `bump` writes it: nothing else can get into the
    manifest with it."""
    old, new = bumps.parse(move["from"]), bumps.parse(move["to"])
    digest = move.get("digest")
    return bool(old and new and new > old and new[:same] == old[:same]
                and move["to"] == bumps.restyle(move["from"], new)
                and (digest is None or DIGEST.fullmatch(digest["to"])))


def wrong_moves(moves, policy, components, track="cluster"):
    """Why ``moves`` are not the ones of a bump, as texts. Only what the policy
    and the numbers tell: which application a chart has, and how old a version
    is, is upstream's to say."""
    known = {}      # {pin: how many of its numbers stay the same}
    for entry in policy:
        if entry.track != track or entry.by_hand or entry.line == "none":
            continue
        steps = [pin for pin, _ in read_steps(components, entry)]
        known.update(dict.fromkeys(list(entry.pins) + steps, 1 if entry.line == "chart" else 2))
        known.update(dict.fromkeys(entry.app_pins, 2))
    wrong = []
    for move in moves:
        if move["pin"] not in known:
            wrong.append("%s is no pin that the %s moves" % (move["pin"], TRACKS[track]))
        elif not _is_in_line(move, known[move["pin"]]):
            wrong.append("%s from %s to %s is not in line"
                         % (move["pin"], move["from"], move["to"]))
    return wrong


def without_red_charts(groups, checks):
    """(groups, reasons) without the groups with a red chart or manifest.

    ``checks``: [(component, version, red reasons)] of `chart-pins`.
    """
    kept, reasons = [], []
    for group in groups:
        red = [reason for component, version, why in checks for reason in why
               if any(pin["to"] == version and re.fullmatch(
                          re.escape(component) + r"(\.upgradePath\[\d+\])?\.version", pin["pin"])
                      for pin in moves([group]))]
        if red:
            reasons.append("%s is left to a human, it does not pass the chart pin check: "
                           "%s" % (_moves(group), "; ".join(red)))
        else:
            kept.append(group)
    return kept, reasons


def _name(update):
    step = any(".upgradePath[" in pin["pin"] for pin in update["pins"])
    return update["name"] + (" (upgrade path step)" if step else "")


def move_of(update):
    return "%s %s → %s" % (_name(update), update["from"], update["to"])


def _moves(group):
    return ", ".join(map(move_of, group["updates"]))


def title(groups):
    updates = [update for group in groups for update in group["updates"]]
    named = ["%s %s" % (update["name"], update["to"]) for update in updates[:SHORT_TITLE]]
    if len(updates) > SHORT_TITLE:
        named.append("%d more" % (len(updates) - SHORT_TITLE))
    return "chore(pins): " + (" and ".join([", ".join(named[:-1]), named[-1]])
                              if named[1:] else named[0])


def cell(text):
    """A text of somebody else (upstream's, a file name) in Markdown: a code span
    notifies no @name."""
    printable = "".join(char if char.isprintable() else " " for char in str(text))
    return "`%s`" % re.sub(r"[`|\s]+", " ", printable).strip()


def table(groups):
    """Each update, with its dates and a link to upstream's notes, in Markdown."""
    rows = []
    for update in (update for group in groups for update in group["updates"]):
        app = update.get("app") or {"from": None, "to": None}
        old, new = ["%s%s" % (cell(update[side]),
                              " (application %s)" % cell(app[side]) if app[side] else "")
                    for side in ("from", "to")]
        rows.append("| %s%s | %s | %s | %s | %s |" % (
            _name(update), ", needs the lab" if update["lab"] else "", old, new,
            update["released"][:10],
            "[notes](%s)" % update["notes"] if update["notes"] else "none"))
    return ("| Component | From | To | Released | Upstream |\n|---|---|---|---|---|\n"
            + "\n".join(rows))


def body(groups, left, held, unchecked, run_url):
    """The pull request's text. left: reasons of what stays with a human;
    held: the lines of `held_back`; unchecked: the names that could not be checked."""
    parts = ["The cluster track moves these pins inside their lines. Each version is at least "
             "%d days old, and pins that belong together move together."
             % bumps.MINIMUM_AGE_DAYS,
             table(groups)]
    if left:
        parts.append("Not in this pull request, because a human is needed:\n\n"
                     + "\n".join("- " + one_line(reason) for reason in left))
    if held:
        rows = ["- " + one_line(line) for line in held]
        parts.append("Does not move:\n\n" + "\n".join(rows[:SHORT_LIST]))
        if rows[SHORT_LIST:]:
            parts.append("<details><summary>%d more</summary>\n\n%s\n\n</details>"
                         % (len(rows) - SHORT_LIST, "\n".join(rows[SHORT_LIST:])))
    if unchecked:
        parts.append("Could not be checked, so not here either: %s. The run says why."
                     % ", ".join(unchecked))
    parts.append("**To stop the bot from merging this**, add the label `hold` (only a label with "
                 "exactly this name counts), make it a draft, or ask for changes in a review. That "
                 "lasts until you take it back, also when the "
                 "next run updates this. A comment does not stop it, and closing it does not last: "
                 "the next run opens a new one.")
    parts.append("The bot merges only what it wrote itself ([bot-owned](%s)). %s" % (DOCS, NO_PROOF))
    parts.append("Made by [this run](%s). The next run updates it, so do not add commits here: "
                 "with the work of somebody else in it, it waits for a human." % run_url)
    return "\n\n".join(parts) + "\n"
