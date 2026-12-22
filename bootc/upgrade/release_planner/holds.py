# SPDX-License-Identifier: GPL-3.0-or-later
"""The holds (bootc/upgrade/holds.yaml, which documents its format), and the
rule for out-of-line updates: 14 days without a decision, then red."""

import collections
import datetime

from release_planner.bumps import parse, read_date

HOLDS = "bootc/upgrade/holds.yaml"
DECISION_DAYS = 14
FIELDS = ("component", "version", "reason", "expires")

Hold = collections.namedtuple("Hold", FIELDS)     # expires is a date
# held: hold still counts. red: it needs a human now. red_from: the day it is
# red without a hold. hold: the one that covers it (the last to expire),
# expired or not, or None.
Decision = collections.namedtuple("Decision", "held red red_from hold")


class HoldError(Exception):
    """The holds cannot be used at all."""


def _hold(number, fields, names):
    def need(condition, message):
        if not condition:
            raise HoldError("holds.yaml: hold %d: %s" % (number, message))

    need(isinstance(fields, dict), "not a mapping")
    unknown = sorted(set(fields) - set(FIELDS))
    need(not unknown, "unknown field %s" % ", ".join(unknown))
    for field in FIELDS:
        need(isinstance(fields.get(field), str) and fields[field].strip(), "no %s" % field)
    component, version = fields["component"], fields["version"]
    need(component in names, "component %s is not in bump-policy.yaml" % component)
    need(parse(version), "version %s is not a full final version (X.Y.Z)" % version)
    try:
        expires = datetime.date.fromisoformat(fields["expires"])
    except ValueError:
        need(False, "expires %s is not a date (YYYY-MM-DD)" % fields["expires"])
    return Hold(component, version, " ".join(fields["reason"].split()), expires)


def load_holds(path, names):
    """The holds, for the policy entries ``names``. No file is no hold.
    HoldError."""
    import yaml
    try:
        with open(path, encoding="utf-8") as fh:
            # every value as the text in the file: 1.10 is no number
            doc = yaml.load(fh, Loader=yaml.BaseLoader)
    except FileNotFoundError:
        return []
    except (OSError, ValueError, yaml.YAMLError) as exc:
        raise HoldError("cannot read holds.yaml: %s" % " ".join(str(exc).split())) from None
    holds = doc.get("holds") if isinstance(doc, dict) else None
    if not isinstance(holds, list):
        raise HoldError("holds.yaml: holds is not a list")
    return [_hold(number, fields, names) for number, fields in enumerate(holds, 1)]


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
