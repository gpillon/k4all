# SPDX-License-Identifier: GPL-3.0-or-later
"""What the bump pull request of the cluster track moves, and what it says.
Used by `cluster-bump`; nothing here reads a file or the network."""

import re

from release_planner import bumps, one_line

SHORT_TITLE = 3     # updates that the title names


def choose(bump):
    """(groups, reasons) from the output of `bump`: the groups the cluster
    track may move, and why it leaves the others to a human. The node track's
    groups are not its business."""
    groups, reasons = [], []
    for group in bump["inLine"]:
        if group["track"] != "cluster":
            continue
        by_hand = [update["byHand"] for update in group["updates"] if update["byHand"]]
        if by_hand:
            reasons.append("%s is left to a human: %s" % (_moves(group), "; ".join(by_hand)))
        else:
            groups.append(group)
    return groups, reasons


def moves(groups):
    """Every place to edit."""
    return [pin for group in groups for update in group["updates"] for pin in update["pins"]]


def without_red_charts(groups, checks):
    """(groups, reasons) without the groups whose chart is red.

    ``checks``: [(component, version, red reasons)] of `chart-pins`.
    """
    kept, reasons = [], []
    for group in groups:
        red = [reason for component, version, why in checks for reason in why
               if any(pin["to"] == version and re.fullmatch(
                          re.escape(component) + r"(\.upgradePath\[\d+\])?\.version", pin["pin"])
                      for pin in moves([group]))]
        if red:
            reasons.append("%s is left to a human, its chart does not pass the chart pin check: "
                           "%s" % (_moves(group), "; ".join(red)))
        else:
            kept.append(group)
    return kept, reasons


def _name(update):
    step = any(".upgradePath[" in pin["pin"] for pin in update["pins"])
    return update["name"] + (" (upgrade path step)" if step else "")


def _moves(group):
    return ", ".join("%s %s → %s" % (_name(update), update["from"], update["to"])
                     for update in group["updates"])


def title(groups):
    updates = [update for group in groups for update in group["updates"]]
    named = ["%s %s" % (update["name"], update["to"]) for update in updates[:SHORT_TITLE]]
    if len(updates) > SHORT_TITLE:
        named.append("%d more" % (len(updates) - SHORT_TITLE))
    return "chore(pins): " + (" and ".join([", ".join(named[:-1]), named[-1]])
                              if named[1:] else named[0])


def _cell(text):
    """Upstream's own text in a table: a code span notifies no @name."""
    return "`%s`" % re.sub(r"[`|\s]+", " ", str(text)).strip()


def body(groups, left, unchecked, run_url):
    """The pull request's text. left: reasons of what stays with a human;
    unchecked: the names that could not be checked."""
    rows = []
    for update in (update for group in groups for update in group["updates"]):
        app = update.get("app") or {"from": None, "to": None}
        old, new = ["%s%s" % (_cell(update[side]),
                              " (application %s)" % _cell(app[side]) if app[side] else "")
                    for side in ("from", "to")]
        rows.append("| %s%s | %s | %s | %s | %s |" % (
            _name(update), ", needs the lab" if update["lab"] else "", old, new,
            update["released"][:10],
            "[notes](%s)" % update["notes"] if update["notes"] else "none"))
    parts = ["The cluster track moves these pins inside their lines. Each version is at least "
             "%d days old, and pins that belong together move together."
             % bumps.MINIMUM_AGE_DAYS,
             "| Component | From | To | Released | Upstream |\n|---|---|---|---|---|\n"
             + "\n".join(rows)]
    if left:
        parts.append("Not in this pull request, because a human is needed:\n\n"
                     + "\n".join("- " + one_line(reason) for reason in left))
    if unchecked:
        parts.append("Could not be checked, so not here either: %s. The run says why."
                     % ", ".join(unchecked))
    parts.append("Made by [this run](%s). The track does not merge it, and its next run "
                 "updates it: do not add commits here." % run_url)
    return "\n\n".join(parts) + "\n"
