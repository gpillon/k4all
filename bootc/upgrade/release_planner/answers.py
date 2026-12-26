# SPDX-License-Identifier: GPL-3.0-or-later
"""The answers "later" and "no" to an update that needs the maintainer (k4all#396): an
issue of one of the two forms in .github/ISSUE_TEMPLATE, and the hold that it becomes in
holds.yaml. Used by `answers`; nothing here reads a file or the network.

Every open issue of a form is looked at in each run, so a run that did not end loses
nothing. An answer is a function of its issue alone: the same issue gives the same hold on
every day, or the bot could not make the file again before it merges it.

An answer is done when main has a hold with its number. What that hold says is not compared:
the maintainer may have changed it by hand, and then that counts and not the form.

Whose answer counts: a person who can write to the repository at this moment. What anybody
else sends has no effect, no comment and no error. All of the text is of somebody else, also
in an answer that counts: it becomes a component of the policy, a version, a date, and one
line of printable text in quotes, or nothing.
"""

import collections
import datetime
import json
import re

from release_planner import bumps
from release_planner.bot_owned import MARKER, listed
from release_planner.cluster_track import cell
from release_planner.holds import Hold

BRANCH = "bot/answers"          # or bot/answers.2 and so on: bot_branches.py
LATER, NO = "Later", "No"
# {answer: the labels of its form, in their order}. GitHub writes each as a heading of the
# issue, and under it what was filled in.
FORMS = {
    LATER: ("Update to postpone", "Ask again on", "Why (optional)"),
    NO: ("Update to decline", "Why (optional)"),
}
EMPTY = "_No response_"
WRITERS = ("admin", "write")    # what GitHub says of who can write; maintain is write there
YEAR = datetime.timedelta(days=365)
# How long a "No" holds where the policy leaves every update to a person (`line: none`): the
# line is then the one that clusters run, and its later versions are the repairs of it.
QUARTER = datetime.timedelta(days=90)
# An answer whose tests did not end is no fault for this long: a run each day tries again.
PATIENCE = datetime.timedelta(days=1)
REASON = 200                    # letters of it that the file gets
UPDATES = 5                     # in one answer; the largest group has two
# Python reads no number of more than 4300 digits
UPDATE = re.compile(r"([a-z0-9-]+) (v?\d{1,9}\.\d{1,9}\.\d{1,9})")
# How the reason of a hold begins that is of an answer
NUMBER = re.compile(r"(?:%s|%s) \(#(\d{1,9})\)(?::|$)" % (LATER, NO))

# to_write: {number: [Hold]}. done: the same, as main has them already. refused: {number:
# why}, all of people whose answers count.
Plan = collections.namedtuple("Plan", "to_write done refused")


class Refused(Exception):
    """An answer that cannot be written, and why, for the person who sent it."""


def read_form(body):
    """(LATER or NO, [what each field has]), or None: not one of the forms."""
    text = (body or "").replace("\r\n", "\n").strip()
    for kind, labels in FORMS.items():
        found = re.fullmatch("\n\n".join("### %s\n\n(.*)" % re.escape(label) for label in labels),
                             text)      # a field is one line: `.` takes no line break
        if found:
            return kind, [value.strip() for value in found.groups()]
    return None


def _updates(text, pinned):
    """[(component, version)] of the first field. pinned: {component: (entry, version)}."""
    found = []
    parts = [part.strip() for part in text.split(",")]
    if len(parts) > UPDATES:
        raise Refused("it names more than %d updates" % UPDATES)
    for part in parts:
        match = UPDATE.fullmatch(part)
        if not match:
            raise Refused("%s is not a component and its version, for example `topolvm 17.4.0`"
                          % cell(part))
        name, version = match.groups()
        if name not in pinned:
            raise Refused("%s is not a component of `bootc/upgrade/bump-policy.yaml`" % cell(name))
        entry, now = pinned[name]
        key, old = bumps.parse(version), bumps.parse(now)
        if key <= old:
            raise Refused("%s has %s already, so there is nothing to decide about %s"
                          % (name, cell(now), cell(version)))
        if entry.line == "major.minor" and key[:2] == old[:2]:
            raise Refused("%s %s only fixes the version of today. Such an update ships by itself, "
                          "and this answer would not stop it" % (name, cell(version)))
        if name in [each for each, _ in found]:
            raise Refused("it names %s two times" % name)
        found.append((name, bumps.restyle(now, key)))
    return found


def _day(text, sent):
    try:
        day = datetime.date.fromisoformat(text) if re.fullmatch(r"\d{4}-\d\d-\d\d", text) else None
    except ValueError:
        day = None
    if day is None:
        raise Refused("%s is not a day, for example `2027-03-01`" % cell(text))
    if not sent < day <= sent + YEAR:
        raise Refused("the day %s is not between the day of the answer and one year later" % day)
    return day


def _reason(text):
    """One line of printable text, not too long."""
    text = "" if text == EMPTY else text
    text = " ".join("".join(char if char.isprintable() else " " for char in text).split())
    return text if len(text) <= REASON else text[:REASON - 1].rstrip() + "…"


def lasts(entry):
    """How long a "No" to an update of this policy entry holds."""
    return QUARTER if entry.line == "none" else YEAR


def holds_of(issue, pinned):
    """[Hold] of an issue. Refused."""
    if issue["edited"]:
        raise Refused("its text was changed after it was sent")
    kind, fields = read_form(issue["body"])
    sent = datetime.datetime.strptime(issue["created"], "%Y-%m-%dT%H:%M:%SZ").date()
    updates = _updates(fields[0], pinned)
    until = _day(fields[1], sent) if kind == LATER else None
    why = _reason(fields[-1])
    reason = "%s (#%d)%s" % (kind, issue["number"], ": " + why if why else "")
    return [Hold(name, version, reason, until or sent + lasts(pinned[name][0]))
            for name, version in updates]


def counts(issue, permissions):
    """Whether the issue is an answer of somebody whose answers count. permissions: {login:
    what GitHub says of who can write now}."""
    return (issue["type"] == "User" and permissions.get(issue["author"]) in WRITERS
            and read_form(issue["body"]) is not None)


def _line(hold):
    return hold.component, bumps.parse(hold.version)[:2]


def _there(holds):
    """{number of an answer: [its Holds]}"""
    found = {}
    for hold in holds:
        number = NUMBER.match(hold.reason)
        if number:
            found.setdefault(int(number[1]), []).append(hold)
    return found


def plan(issues, permissions, pinned, holds):
    """The Plan. issues: the open ones. holds: the ones of main."""
    found, refused = collections.OrderedDict(), collections.OrderedDict()
    done, there = collections.OrderedDict(), _there(holds)
    for issue in sorted(issues, key=lambda issue: issue["number"]):
        if not counts(issue, permissions):
            continue
        if issue["number"] in there:    # the first question: an edit comes too late then
            done[issue["number"]] = there[issue["number"]]
            continue
        try:
            found[issue["number"]] = holds_of(issue, pinned)
        except Refused as exc:
            refused[issue["number"]] = str(exc)
    newest = {_line(hold): number for number, mine in sorted({**found, **done}.items())
              for hold in mine}
    to_write = collections.OrderedDict()
    for number, mine in found.items():
        later = sorted({newest[_line(hold)] for hold in mine} - {number})
        longer = [hold for hold in holds for own in mine
                  if _line(hold) == _line(own) and hold.expires >= own.expires]
        if later:
            refused[number] = "there is a newer answer, #%d" % later[0]
        elif longer:
            refused[number] = ("%s %s is on hold until %s already. To change that, change its entry "
                               "in `bootc/upgrade/holds.yaml`"
                               % (longer[0].component, longer[0].version, longer[0].expires))
        else:
            to_write[number] = mine
    return Plan(to_write, done, refused)


# --- the file ------------------------------------------------------------------------------
def entry(hold):
    # every value but the reason has a form of its own; JSON's quotes are YAML's
    return ("  - component: %s\n    version: %s\n    reason: %s\n    expires: %s\n"
            % (hold.component, hold.version, json.dumps(hold.reason, ensure_ascii=False),
               hold.expires))


def with_answers(text, to_write):
    """The text of holds.yaml with the holds of ``to_write`` at its end. Whoever writes it
    reads it back."""
    return (text if text.endswith("\n") else text + "\n") + "".join(
        entry(hold) for _, mine in sorted(to_write.items()) for hold in mine)


# --- the texts --------------------------------------------------------------------------------
def _until(hold):
    return "%s %s: on hold until %s" % (hold.component, hold.version, hold.expires)


def title(to_write):
    return "chore(holds): the answers to %s" % ", ".join("#%d" % number for number in to_write)


def body(to_write):
    rows = ["- #%d: %s. %s" % (number, _until(hold), cell(hold.reason))
            for number, mine in to_write.items() for hold in mine]
    return ("The maintainer answered these on GitHub, and this writes the answers into "
            "`bootc/upgrade/holds.yaml`:\n\n%s\n\nNobody has to do anything. When the checks are "
            "green, the release bot makes this file again from the answers, compares it, and merges "
            "it.\n\nTo take an answer back, close its issue: it does not count then. To change one, edit "
            "the file here and merge this yourself: what you write counts, as long as the number stays "
            "in the reason. To stop this, add the label `hold`.\n" % "\n".join(rows))


def reply(mine=(), refused=None):
    """The comment on an issue, which then closes."""
    if refused:
        return ("This answer was not written, because %s. Nothing changed. To answer again, open "
                "the form from the pull request of the update.\n" % refused)
    return ("Done, and in `bootc/upgrade/holds.yaml`:\n\n%s\n\nThen you are asked again. Until then "
            "this hides the later versions of the same line too, also one with a security repair. To "
            "change it, change the entry in that file. The pull request of this version closes by "
            "itself, or goes on with a newer line.\n" % "\n".join("- " + _until(hold) for hold in mine))


def waits(reasons, stopped):
    """The comment on the pull request that says why the bot did not merge it."""
    if stopped:
        return MARKER + ("Somebody stopped this, so the release bot does not merge it:\n\n%s\n"
                         % listed(stopped))
    return MARKER + ("The release bot did not merge this:\n\n%s\n\nThe next run tries again, once a "
                     "day. Merge it by hand when that is not soon enough and the reason is no "
                     "problem.\n" % listed(reasons))


def branch_of(pull):
    """The name that the branch of ``pull`` may have: its own, when that is one of these."""
    return pull["headRef"] if re.fullmatch(re.escape(BRANCH) + r"(\.\d+)?", pull["headRef"]) else BRANCH


def merge_message(pull, answers, run_url):
    """(subject, text) of the merge commit, with nothing that somebody wrote."""
    return ("Merge pull request #%d from %s/%s" % (
                pull["number"], pull["baseRepo"].partition("/")[0], branch_of(pull)),
            "Merged by the release bot: it holds the answers of %s, and the bot made the same\n"
            "file again from them (k4all#396).\n\nVerdict: %s\n"
            % (", ".join("#%d" % number for number in answers), run_url))
