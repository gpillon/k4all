# SPDX-License-Identifier: GPL-3.0-or-later
"""history.json, what the status page knows of the history (k4all#399): its events,
as history.shown leaves them, and where it and GitHub do not say the same. The pages
of history_html.py are made from it and from the state.

    format       grows when a program that reads it would break
    record       available, absent (there is no such branch), or not-read
    events       the newest first
    differences  of history.differences. Always [] when nothing could be compared
"""

import datetime
import os

from release_planner import cluster_patches, history, history_events, history_files, status

FORMAT = 1
AVAILABLE, ABSENT, NOT_READ = "available", "absent", "not-read"
# The run that adds a release to the history starts when its build ends, and again
# twice a day: a new release is not missing before that.
GRACE = datetime.timedelta(hours=24)


def _or_none(read):
    try:
        return read()
    except status.BROKEN:
        return None


def _published(facts):
    """{version: the time of its publication} of the final releases on GitHub."""
    return {row["tagName"]: history.write_time(status.read_time(row["publishedAt"]))
            for row in facts.json("releases.json")
            if not row["isDraft"] and history.release(row["tagName"])}


def _latest(facts):
    [latest] = [row["tagName"] for row in facts.json("releases.json") if row["isLatest"]]
    return latest


def _blocked(facts):
    cluster_patches.load(facts.repo_path(cluster_patches.RELEASES))     # it can be read
    return sorted(history_events.blocked_in(facts.repo))


def document(facts, now):
    """The document. facts: of status-facts.sh, with those of history-read.sh in
    history/."""
    there = _or_none(lambda: facts.json("history/known.json")["branch"])
    events = _or_none(lambda: history_files.events(
        os.path.join(facts.directory, "history", "known"))) if there is True else None
    differences = []
    if events:
        truth = {"published": _or_none(lambda: _published(facts)),
                 "latest": _or_none(lambda: _latest(facts)),
                 "tags": _or_none(lambda: dict(facts.json("history/tags.json"))),
                 "blocked": _or_none(lambda: _blocked(facts))}
        differences = [each for each in history.differences(events, truth, history_events.FIRST)
                       if each["about"] != "missing"
                       or now - history.read_time(each["github"]) >= GRACE]
    return {"format": FORMAT, "made": history.write_time(now),
            "record": AVAILABLE if events is not None else ABSENT if there is False else NOT_READ,
            "events": history.newest_first(events or []), "differences": differences}
