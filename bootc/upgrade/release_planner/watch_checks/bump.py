# SPDX-License-Identifier: GPL-3.0-or-later
"""The updates of the pinned components (`release-planner.py bump`).

Lists them all. Red when something could not be checked, and when an
out-of-line update is out for 14 days with no decision: no pull request moved
the pin, and no hold covers it (release_planner/holds.py). Facts:
upstream.json, written by watch-facts/upstream.sh.
"""

from release_planner.commands import bump
from release_planner.entries import EntryError
from release_planner.holds import HOLDS, decision, load_holds
from release_planner.policy import POLICY, load_policy

TITLE = "Component updates"


def _text(update):
    app = update.get("app")
    return "%s %s → %s%s, released %s%s" % (
        update["name"], update["from"], update["to"],
        " (application %s → %s)" % (app["from"], app["to"]) if app else "",
        update["released"][:10],
        ", [notes](%s)" % update["notes"] if update["notes"] else "")


def _undecided(update, hold):
    """The red reason: the issue shows it alone, so it says what to do too."""
    return ("%s %s → %s (%s) needs a decision: the first newer version of its line %s "
            "is from %s%s%s. Merge a pull request that moves the pin, or one that adds a hold "
            "to `%s`: "
            "`{component: %s, version: %s, reason: ..., expires: YYYY-MM-DD}`" % (
                update["name"], update["from"], update["to"], ", ".join(update["why"]),
                update["line"], update["since"][:10],
                ", and its hold expired on %s" % hold.expires if hold else "",
                " ([notes](%s))" % update["notes"] if update["notes"] else "",
                HOLDS, update["name"], update["to"]))


def _holds(facts):
    """The holds, and the red reasons about them."""
    names = {entry.name for entry in load_policy(facts.repo_path(POLICY))}
    try:
        return load_holds(facts.repo_path(HOLDS), names), []
    except EntryError as exc:
        return [], ["could not check the holds: %s" % exc]


def check(facts):
    doc = bump.decide(facts, "upstream.json")
    holds, holds_red = _holds(facts)
    red = ["could not check the updates of %s: %s" % (error["name"], error["error"])
           for error in doc["errors"]] + holds_red
    lines = []
    for group in doc["inLine"]:
        lines.append("In line, %s%s: %s" % (
            group["group"], " (needs the lab)" if group["lab"] else "",
            "; ".join(_text(update) for update in group["updates"])))
    for update in doc["outOfLine"]:
        state = decision(update, holds, facts.today)
        if state.red:
            red.append(_undecided(update, state.hold))
        elif state.held:
            lines.append("Held until %s (%s): %s" % (
                state.hold.expires, state.hold.reason, _text(update)))
        else:
            lines.append("Out of line, %s: %s. The first newer version of its line %s is from %s. "
                         "With no decision it is red from %s" % (
                             ", ".join(update["why"]), _text(update), update["line"],
                             update["since"][:10], state.red_from))
    for update in doc["notYet"]:
        lines.append("Not yet, %s: %s" % (update["why"], _text(update)))
    seen = {update["name"] for group in doc["inLine"] for update in group["updates"]}
    seen |= {update["name"] for update in doc["outOfLine"] + doc["notYet"]}
    current = ["%s %s" % (entry["name"], entry["version"])
               for entry in doc["checked"] if entry["name"] not in seen]
    if current:
        lines.append("No update: " + ", ".join(current))
    lines += ["Not bumped: %(pin)s %(version)s (%(why)s)" % pin for pin in doc["notBumped"]]
    return red, lines
