# SPDX-License-Identifier: GPL-3.0-or-later
"""The code that the workflows run (release_planner/workflow_tools.py): which tools have a
newer version, and whether each action is at the commit of its version.

Only an action at another commit is red: that is other code than the version beside it says.
An old tool holds nothing up. What could not be looked at is named, and never counts as
fine. Facts: workflow-tools.json and action-tags.json, written by watch-facts/workflow-tools.sh.
"""

from release_planner import code, one_line, workflow_tools
from release_planner.facts import FactError

TITLE = "Code that the workflows run"


def _sources(facts):
    """({source: what was found}, why there is nothing, or None)."""
    try:
        doc = facts.json("workflow-tools.json")
    except FactError as exc:
        return {}, str(exc)
    sources = doc.get("sources") if isinstance(doc, dict) else None
    return (sources, None) if isinstance(sources, dict) else ({}, "no sources in the facts")


def _update(name, pin, row):
    return "%s → %s, released %s%s. A person moves it, in %s" % (
        name, code(row["version"]), one_line(str(row.get("date") or "on an unknown day"))[:10],
        ", [notes](%s)" % row["url"] if row.get("url") else "", ", ".join(map(code, pin.places)))


def _actions(facts):
    """(red reasons, lines) about the commits of the actions."""
    actions = workflow_tools.read_actions(facts.repo)
    try:
        tags = facts.json("action-tags.json")
    except FactError:
        tags = {}
    red, unread, good = [], [], 0
    for action, commits in actions.items():
        if not isinstance(tags, dict) or action not in tags:
            unread.append(action)
            continue
        for commit, places in commits.items():
            if commit == tags[action]:
                good += 1
            else:
                red.append("%s runs at the commit %s, and %s. Look which code that is, and pin the "
                           "commit of the version, in %s" % (
                               action, commit[:12],
                               "that tag is the commit %s" % code(str(tags[action])[:12])
                               if tags[action] else "its repository has no such tag",
                               ", ".join(map(code, places))))
    lines = ["%d actions are at the commit of the version beside them" % good] if good else []
    if unread:
        lines.append("Not looked at: the commits of %s (their repositories did not answer)"
                     % ", ".join(unread))
    return red, lines


def check(facts):
    pins, missing = workflow_tools.read_pins(facts.repo)
    sources, why = _sources(facts)
    lines, current = [], []
    unread = [(tool.name, "no pin found in the repository") for tool in missing]
    for pin in pins:
        name = "%s %s" % (pin.tool.name, pin.version)
        try:
            row = workflow_tools.newest(
                pin, sources.get(pin.tool.source, {"error": why or "its source was not asked"}))
            if row is None:
                current.append(name)
            else:
                lines.append(_update(name, pin, row))
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            unread.append((name, one_line(str(exc))))
    if current:
        lines.append("No update: " + ", ".join(current))
    lines += ["Not looked at: %s (%s)" % each
              for each in unread + list(workflow_tools.NOT_LOOKED_AT)]
    red, about_actions = _actions(facts)
    return red, lines + about_actions
