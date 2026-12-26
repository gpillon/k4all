# SPDX-License-Identifier: GPL-3.0-or-later
"""The holds (bootc/upgrade/holds.yaml, which documents its format), and the
rule for out-of-line updates: 14 days without a decision, then red."""

import collections
import datetime

from release_planner.bumps import parse, read_date
from release_planner.entries import PUBLIC, load_entries, public_of

HOLDS = "bootc/upgrade/holds.yaml"
DECISION_DAYS = 14
FIELDS = ("component", "version", "reason", "expires")

# expires is a date. public: the sentence for the status page, or None
Hold = collections.namedtuple("Hold", FIELDS + (PUBLIC,), defaults=(None,))
# held: hold still counts. red: it needs a human now. red_from: the day it is
# red without a hold. hold: the one that covers it (the last to expire),
# expired or not, or None.
Decision = collections.namedtuple("Decision", "held red red_from hold")


def load_holds(path, names):
    """The holds, for the policy entries ``names``. No file is no hold.
    EntryError."""
    def hold(fields, need):
        component, version = fields["component"], fields["version"]
        need(component in names, "component %s is not in bump-policy.yaml" % component)
        need(parse(version), "version %s is not a full final version (X.Y.Z)" % version)
        try:
            expires = datetime.date.fromisoformat(fields["expires"])
        except ValueError:
            need(False, "expires %s is not a date (YYYY-MM-DD)" % fields["expires"])
        return Hold(component, version, " ".join(fields["reason"].split()), expires,
                    public_of(fields))
    return load_entries(path, FIELDS, hold)


def decision(update, holds, today):
    """The Decision on an out-of-line update of `bump`."""
    since = read_date(update["since"])
    # 14 full days at the start of the day, as the 7 days of bumps.py
    red_from = since.date() + datetime.timedelta(days=DECISION_DAYS)
    if since.time() != datetime.time():
        red_from += datetime.timedelta(days=1)
    line = {parse(version) for version in update["versions"]}
    hold = max((hold for hold in holds
                if hold.component == update["name"] and parse(hold.version) in line),
               key=lambda hold: hold.expires, default=None)
    held = hold is not None and today < hold.expires
    return Decision(held, today >= red_from and not held, red_from, hold)
