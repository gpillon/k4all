# SPDX-License-Identifier: GPL-3.0-or-later
"""The updates of the pinned components (`release-planner.py bump`).

Lists them all; red only when something could not be checked. An
out-of-line update is not red yet: holds come first (k4all#237). Facts:
upstream.json, written by watch-facts/upstream.sh.
"""

from release_planner.commands import bump

TITLE = "Component updates"


def _text(update):
    app = update.get("app")
    return "%s %s → %s%s, released %s%s" % (
        update["name"], update["from"], update["to"],
        " (application %s → %s)" % (app["from"], app["to"]) if app else "",
        update["released"][:10],
        ", [notes](%s)" % update["notes"] if update["notes"] else "")


def check(facts):
    doc = bump.decide(facts, "upstream.json")
    red = ["could not check the updates of %s: %s" % (error["name"], error["error"])
           for error in doc["errors"]]
    lines = []
    for group in doc["inLine"]:
        lines.append("In line, %s%s: %s" % (
            group["group"], " (needs the lab)" if group["lab"] else "",
            "; ".join(_text(update) for update in group["updates"])))
    for update in doc["outOfLine"]:
        lines.append("Out of line, %s: %s. Its line %s is out since %s" % (
            ", ".join(update["why"]), _text(update), update["line"], update["since"][:10]))
    for update in doc["waiting"]:
        lines.append("Not yet, %s: %s" % (update["why"], _text(update)))
    seen = {update["name"] for group in doc["inLine"] for update in group["updates"]}
    seen |= {update["name"] for update in doc["outOfLine"] + doc["waiting"]}
    current = ["%s %s" % (entry["name"], entry["version"])
               for entry in doc["checked"] if entry["name"] not in seen]
    if current:
        lines.append("No update: " + ", ".join(current))
    return red, lines
