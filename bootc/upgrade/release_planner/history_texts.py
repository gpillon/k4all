# SPDX-License-Identifier: GPL-3.0-or-later
"""The sentences of the history on the status site (k4all#399), under "history" in the
texts of status_texts.py, whose rules they follow: facts, spoken to nobody, and the
same word for the same thing.

An event has a title, and the facts under it. {name} is a fact; a sentence whose fact
is not known is left out.
"""

EN = {
    "page": "History",
    "about": "Releases, component updates and decisions since v2.7.0, the newest first. All times "
             "are in UTC.",
    # --- the record as a whole ---
    # by the value of "record" in history.json
    "record": {"absent": "The record of events is not available yet.",
               "not-read": "The record of events is not available."},
    "empty": "No events recorded.",
    "truth": "The tags and releases on GitHub are authoritative. The record of events is kept next to "
             "them.",
    "differs": "Differences from GitHub",
    "differsAbout": "The record of events and GitHub do not match here. The data on GitHub applies.",
    # {release}, {history}: what the record has, {github}: what GitHub has
    "differences": {
        "missing": "{release}: published on GitHub, not in the record",
        "gone": "{release}: in the record, no published release on GitHub",
        "published": "{release}: published {history} in the record, {github} on GitHub",
        "tag": "{release}: tag on another commit than recorded",
        "tag-gone": "{release}: tag in the record, not on GitHub",
        "blocked": "{release}: withdrawn, not in the record",
        "not-blocked": "{release}: withdrawn in the record only",
        "current": "{github}: current release on GitHub, {history} in the record"},
    "newer": "Newer events", "older": "Older events",
    "pageOf": "Page {number} of {count}",
    "undated": "Without a date",

    # --- an event ---
    "recorded": "Recorded later, on {recorded}",
    # the ones that the record began with: once, where they begin on the page
    "began": "Earlier events were recorded on {recorded}.",
    # the days that open: "2 to 23 December", and what is in them
    "days": "{first} to {last}",
    "within": ("{releases}, 1 event", "{releases}, {count} events"),
    "withinNoRelease": ("1 event", "{count} events"),
    "releases": "{first} to {last}",
    # the tests that a release passed, in its entry
    "built": ("Build and tests passed", "Build and tests passed at {time}",
              "Build and tests passed on {moment}"),
    "result": {"passed": "passed", "failed": "failed", "no-result": "ended without a result"},
    # {kind: (its title, the facts under it)}
    "events": {
        "release-published": ("{release} published", ("{type}", "{as}")),
        "release-current": ("{release} became the current release", ("{seen}",)),
        "release-taken-back": ("{release} is no longer the current release",
                               ("Current release again: {current}", "{seen}")),
        "release-blocked": ("{release} withdrawn", ("Replaced by {replacedBy}",)),
        "release-unblocked": ("{release} no longer withdrawn", ()),
        "release-given-up": ("{release} withdrawn for good", ("Reason: {reason}", "Replaced by {replacedBy}")),
        "release-tested": ("{release}: {at} {result}", ("{tests}",)),
        "lab-tested": ("{release}: lab test {result}", ("{scenario}", "{network}")),
        "updates-merged": ("Component updates ready for the next release", ("{prepared}", "{changes}")),
        "updates-declined": ("Component updates declined", ("{what}",)),
        "update-held": ("{update} on hold until {until}", ("Also on hold: {also}", "Reason: {reason}")),
        "hold-ended": ("{update} no longer on hold", ()),
        "change-accepted": ("{update}: incompatible interface change approved for {release}",
                            ("Reason: {reason}",)),
        "advisory-accepted": ("Exception for security advisory {advisory} documented",
                              ("Reason: {reason}",)),
        "problem-opened": ("{job}: {what}", ("{about}",)),
        "problem-closed": ("{job}: {ended}", ("Open since {since}",))},
    # one that this page does not know, and a file that cannot be read
    "unknown": ("Unknown event", ("Type: {kind}", "Record: {id}")),
    "as": {"current": "Published as the current release",
           "candidate": "Published as an upcoming release"},
    # nothing on GitHub says when it happened
    "seen": "Time of the change not known, detected at this time",
    # what a build passed, or where it ended
    "at": {None: "build and tests", "build": "build", "tests": "tests", "publication": "publication"},
    "scenario": {"smoke": "Installation of one node", "install": "Installation of a cluster",
                 "hop": "Upgrade of a cluster", "sync": "Cluster update",
                 "install-three-control": "Installation with three control planes",
                 "hop-three-control": "Upgrade with three control planes",
                 "sync-three-control": "Cluster update with three control planes"},
    "network": {"calico": "Network: Calico", "cilium": "Network: Cilium"},
    "prepared": {"automation": "Prepared automatically", "maintainer": "Prepared by hand"},
    # how a red began, and how it ended: a person can close a ticket without a repair
    "problem": {"ticket": ("ticket opened", "ticket closed"), "run": ("failed", "passed again")},
    # what the reasons of a ticket are about: (for one, for {count})
    "aboutTicket": {
        "decision": ("1 decision on an update", "{count} decisions on updates"),
        "by-hand": ("1 update to prepare by hand", "{count} updates to prepare by hand"),
        "refused": ("1 incompatible update", "{count} incompatible updates"),
        "security": ("1 security advisory", "{count} security advisories"),
        "end-of-life": ("1 end of support", "{count} ends of support"),
        "unchecked": ("1 check without a result", "{count} checks without a result"),
        "late": ("1 overdue job", "{count} overdue jobs"),
        "other": ("1 further reason", "{count} further reasons")},
    "changes": ("1 component", "{count} components"),
    "change": "{name} {to}", "changeFrom": "{name} {from} → {to}", "changeGone": "{name} removed",
    # a version that an upgrade goes through, and that no node keeps
    "step": "{name}, intermediate upgrade version", "stepGone": "{name} {from} removed",

    # --- the page of a release ---
    "release": {"title": "Release {release}", "details": "Release details", "all": "All releases",
                "events": "Events", "brings": "Content", "facts": "Release",
                "about": {"current": "Current release", "upcoming": "Upcoming release",
                          "previous": "Previous release", "unknown": "No release of this version on GitHub"},
                "date": "Published", "noEvents": "No events recorded for this release.",
                "began": ("This event was recorded later, on {recorded}.",
                          "These events were recorded later, on {recorded}."),
                "beganUntil": "The events up to {until} were recorded later, on {recorded}."},
}
