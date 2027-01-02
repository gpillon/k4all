# SPDX-License-Identifier: GPL-3.0-or-later
"""When the release bot merges its pull request: it is **bot-owned** (the bot
wrote all of it, and would write the same today), its required checks are green,
and nobody stopped it. Used by `bot-owned` and `bot-pull-request`; nothing here
reads a file or the network.

Each function gives the reasons against it, as texts; none is a yes. What it
does not know is a reason: only what the bot writes is described here.
"""

import datetime
import itertools
import re

from release_planner import bot_branches, classifier, fragments, in_flight, one_line
from release_planner.bot_branches import EMAIL, WEB_FLOW
from release_planner.cluster_patches import RELEASES
from release_planner.cluster_track import DOCS, cell, moves
from release_planner.manifest_edit import apply, read_move
from release_planner.policy import MANIFEST, POLICY, PinError

BRANCH = "bot/cluster-track"    # or bot/cluster-track.2 and so on: bot_branches.py
# It moves pins of the release manifest only, never the upgrade tool.
FRAGMENT = "class: cluster\npreReboot: false\n"

# The checks that hold a merge into main, all of them jobs of GitHub Actions.
REQUIRED = ("lint-and-test", "chart-pins", "coupled-pins", "kind-e2e")
ACTIONS = "github-actions"
# The label that stops the merge. The bot never adds or removes a label.
HOLD = "hold"
# How long a person's stop can last before it is red: one run of the track.
STOP = datetime.timedelta(days=14)
# What GitHub calls the author of a review who cannot write to the repository.
OUTSIDERS = ("CONTRIBUTOR", "FIRST_TIMER", "FIRST_TIME_CONTRIBUTOR", "MANNEQUIN", "NONE")
# A change of one of these on main, after the branch was made: the bump would
# start from something else, the rules may be others, or a release is in the
# making whose last commit must stay the last one.
DECIDES = (MANIFEST, POLICY, RELEASES)

# What a person does when a text says so: without dry_run=false it only says what it
# would do.
AGAIN = ("start the cluster track again with "
         "`gh workflow run cluster-track.yaml --ref main -f dry_run=false`")

SHORT_LIST = 10     # reasons that a text lists; the rest is counted
FILE, NONE = "100644", "000000"
RAW = re.compile(r":(\d{6}) (\d{6}) [0-9a-f]+ [0-9a-f]+ ([A-Z])")
SHA = re.compile(r"[0-9a-f]{40}")


# --- the facts ---------------------------------------------------------------------
def read_names(text):
    """The names in ``text``, each ended by a NUL. ValueError."""
    if text and not text.endswith("\0"):
        raise ValueError("not a list of names")
    return text.split("\0")[:-1]


def read_diff(text):
    """[(old mode, new mode, status, path)] of `git diff --raw -z --no-renames`.
    ValueError."""
    parts = read_names(text)
    if not parts or len(parts) % 2:
        raise ValueError("not a diff")
    entries = []
    for head, path in zip(parts[::2], parts[1::2]):
        found = RAW.fullmatch(head)
        if not found or not path:
            raise ValueError("not a diff")
        entries.append(found.groups() + (path,))
    return entries


# --- the reasons -------------------------------------------------------------------
def wrong_pull(pull, branch=BRANCH):
    """The pull request itself: whose it is, from where and to where. branch: the first name of
    the bot's branches of this kind of pull request."""
    wrong = []
    if pull["author"] != classifier.RELEASE_BOT:
        wrong.append("it was opened by %s, not by the release bot" % cell(pull["author"]))
    if not pull["headRepo"] or pull["headRepo"] != pull["baseRepo"]:
        wrong.append("it comes from the repository %s" % cell(pull["headRepo"]))
    if not bot_branches.is_one_of(branch, pull["headRef"]):
        wrong.append("its branch is %s, not the bot's" % cell(pull["headRef"]))
    if pull["base"] != "main":
        wrong.append("it goes into %s, not into main" % cell(pull["base"]))
    return wrong


def wrong_head(pull, written):
    """``written``: the commit that this run of the workflow pushed, or
    nothing. Its checks are then of today, and so are the lines."""
    return [] if written and pull["head"] == written else [
        "its last commit is not one that this run made"]


def _wrong_commit(commit):
    if len(commit["parents"]) != 1:
        return "is a merge"
    if commit["author"] != classifier.RELEASE_BOT or commit["email"] != EMAIL:
        return "is not the release bot's"
    if commit["committer"] != WEB_FLOW or commit["verified"] is not True:
        return "says it is the release bot's, and is not signed by GitHub"
    return None


def wrong_commits(base, head, commits):
    """The commits from ``base``, on main, to ``head``: one line of commits that
    GitHub made and signed in the bot's name. Anybody can write the bot's name
    and address in a commit, and has no such signature then. It says nothing
    about the lines: GitHub also signs the squash of a pull request in the name
    of who opened it. `wrong_lines` compares those."""
    wrong = ["the commit %s %s" % (commit["sha"][:7], why)
             for commit in commits for why in [_wrong_commit(commit)] if why]
    left, sha = {commit["sha"]: commit for commit in commits}, head
    while sha != base and sha in left:
        sha = (left.pop(sha)["parents"] or [None])[0]
    if sha != base or left or head == base:
        wrong.append("its history does not lead from main to its last commit")
    return wrong


def _change(old, new, status):
    """What a line of the diff does to its file, in words."""
    known = {"A": "is a new file", "D": "is deleted", "T": "becomes another kind of file"}
    return known.get(status) or ("changes its mode" if old != new else "changes")


def wrong_files(entries, number):
    """The bot changes the text of the release manifest and adds the change
    fragment of pull request ``number``, both ordinary files."""
    fragment = fragments.path_of(number)
    expected = {MANIFEST: (FILE, FILE, "M"), fragment: (NONE, FILE, "A")}
    wrong = ["%s %s" % (cell(path), _change(*entry))
             for *entry, path in entries if expected.get(path) != tuple(entry)]
    paths = [path for *_, path in entries]
    if MANIFEST not in paths:
        wrong.append("%s does not change" % cell(MANIFEST))
    if fragment not in paths:
        wrong.append("its change fragment %s is missing" % cell(fragment))
    return wrong


def _has(components, group):
    """Whether ``components`` have a place of ``group`` at its new version."""
    for move in moves([group]):
        try:
            if read_move(components, move["pin"])[0] == move["to"]:
                return True
        except (PinError, AttributeError, TypeError):   # not even its shape is right
            pass
    return False


def wrong_lines(old, new, groups):
    """The bump made again: ``old``, the release manifest of main, with the
    updates of ``groups`` that ``new`` has, whole, must be ``new``, byte for
    byte. ``groups`` are the ones that the planner finds in line today, so
    nothing that the pull request says is believed: not a version, not a
    digest. A group that is not in it is no reason: the run may have left it
    out for its chart. EditError."""
    import yaml
    try:
        components = yaml.safe_load(new)["spec"]["components"]
    except (yaml.YAMLError, KeyError, TypeError, ValueError, RecursionError):
        return ["the release manifest is not one any more"]
    taken = [group for group in groups if _has(components, group)]
    remade = apply(old, moves(taken)) if taken else old
    for number, (mine, theirs) in enumerate(itertools.zip_longest(
            remade.split("\n"), new.split("\n")), 1):
        if mine != theirs:
            return ["line %d of the release manifest is not what the bot writes" % number]
    return [] if taken else ["none of its lines is an update that the bot makes today"]


def wrong_main(changed):
    """``changed``: the files that changed on main after the branch was made."""
    return ["main changed %s after the bot made this" % cell(path)
            for path in DECIDES if path in changed]


def wrong_rules(rules):
    """``rules``: what GitHub enforces on main."""
    required = {check["context"] for rule in rules if rule["type"] == "required_status_checks"
                for check in rule["parameters"]["required_status_checks"]}
    return ["main does not require the check %s, so GitHub would not hold the merge"
            % cell(check) for check in REQUIRED if check not in required]


# --- the required checks -----------------------------------------------------------
def states(runs):
    """{required check: its conclusion, "" while it runs, None when there is
    none}. runs: the check runs of the head; as for GitHub the newest one of a
    name counts."""
    newest = {run["name"]: run for run in sorted(runs, key=lambda run: run["id"])
              if run["app"] == ACTIONS}
    found = {}
    for check in REQUIRED:
        run = newest.get(check)
        found[check] = run and ((run["conclusion"] or "unknown")
                                if run["status"] == "completed" else "")
    return found


def ended(runs):
    """Whether there is nothing more to wait for: every required check has its
    last word, red or green. A red one that will run again by itself has not
    (k4all#398: such a run has to be told apart here)."""
    return all(states(runs).values())


def wrong_checks(runs):
    """Only `success` is green: GitHub would take a check that was skipped too."""
    texts = {None: "did not start", "": "did not end in time"}
    return ["the required check %s %s" % (check, texts.get(state) or "is red (%s)" % state)
            for check, state in states(runs).items() if state != "success"]


def red_checks(runs):
    """The required checks that ended, and not green."""
    return [check for check, state in states(runs).items() if state not in (None, "", "success")]


# --- what a person says --------------------------------------------------------------
def _asking(reviews):
    """{who asks for changes: that review}, of those who can write here. It counts until
    that person approves, or somebody dismisses it. reviews: oldest first."""
    last = {}       # a comment takes nothing back
    for review in reviews:
        if review["association"] not in OUTSIDERS and review["state"] != "COMMENTED":
            last[review["author"]] = review
    return {author: review for author, review in last.items()
            if review["state"] == "CHANGES_REQUESTED"}


def stops(draft, labels, reviews):
    """How a person stopped the merge: with the label, a draft, or a review that
    asks for changes, of somebody who can write here. It counts until a person
    takes it back. reviews: oldest first."""
    found = []
    if any(label.lower() == HOLD for label in labels):
        found.append("it has the label `%s`" % HOLD)
    if draft is not False:
        found.append("it is a draft")
    return found + ["%s asked for changes" % cell(author) for author in _asking(reviews)]


def forgotten(pull, labels, reviews, events, now):
    """Why a person has to look at the stop of ``pull``: it is there for longer than STOP,
    and all that comes later waits behind it. events: [{event, label, at}] of GitHub, in
    any order. A label or a draft that they do not name counts from when the pull request
    was opened. ValueError, KeyError, TypeError."""
    since = {event: max([each["at"] for each in events if each["event"] == event
                         and (each["label"] or HOLD).lower() == HOLD], default=pull["created"])
             for event in ("labeled", "convert_to_draft")}
    there = []
    if any(label.lower() == HOLD for label in labels):
        there.append((since["labeled"], "has the label `%s`" % HOLD,
                      "Take the label away, or close it"))
    if pull["draft"] is not False:
        there.append((since["convert_to_draft"], "is a draft",
                      "Mark it as ready for review, or close it"))
    there += [(review["at"], "has a review of %s that asks for changes" % cell(author),
               "%s has to approve it, or somebody who can write here dismisses that review "
               "or closes it" % cell(author)) for author, review in _asking(reviews).items()]
    return ["#%d %s since %s. What it brings waits for that, and so does all that the release "
            "bot would put in later. %s" % (pull["number"], how, when[:10], undo)
            for when, how, undo in there if in_flight.too_old(when, now, STOP)]


# --- a release on its way ------------------------------------------------------------
# What a later run of the track does by itself. node_track.py takes it off when none does.
LATER = ". This waits for the next run after its promotion"


def held(release, latest, track="cluster"):
    """Why ``track`` merges and prepares nothing while ``release`` (in_flight.Release) waits
    to become the Latest one. The same text in each run, so the track's issue says it once."""
    again, wait = {
        "cluster": (AGAIN, "two weeks"),
        "node": (AGAIN.replace("cluster", "node"), "a week, or a quarter after the last Monday of the month"),
        "minor": ("start this again with `gh workflow run minor-release.yaml --repo gpillon/k4all -f dry_run=false`",
                  "a month")}[track]
    if release.hangs:
        return ("the release %s was tagged more than %d days ago, and Latest is still %s: promote "
                "it or give it up in `%s` (docs/releasing.md, \"One candidate at a time\"), then %s"
                % (release.tag, in_flight.NORMAL.days, latest, RELEASES, again))
    return ("the release %s is on its way, and Latest is still %s%s, up to %s. To be faster, %s"
            % (release.tag, latest, LATER, wait, again))


# --- what the job with the bot's key was told --------------------------------------------
def wrong_told(told, pull, branch=BRANCH):
    """Why the verdict ``told`` is not about ``pull``, the open pull request that
    GitHub shows now, or about a pull request of the bot."""
    wrong = []
    if told["number"] != pull["number"]:
        wrong.append("the bot's open pull request is #%d" % pull["number"])
    if told["head"] != pull["head"]:
        wrong.append("the last commit is %s, and the verdict is about %s"
                     % (pull["head"][:7], told["head"][:7]))
    return wrong + wrong_pull(pull, branch)


# --- the texts -------------------------------------------------------------------------
MARKER = "<!-- k4all: bot-owned -->\n"
ABOUT = "\n\n[When the release bot merges by itself](%s)\n" % DOCS
MERGED = (MARKER + "This no longer waits: the release bot wrote every changed line, the required "
          "checks were green, and it merged this by itself." + ABOUT)
REPORT_ONLY = ("This waits for a human: the release bot merges nothing by itself yet "
               "(`autoMerge: report-only` in `%s`). " % POLICY)


def short(reasons):
    """``reasons``, or the first ones and how many more there are."""
    more = len(reasons) - SHORT_LIST
    return reasons[:SHORT_LIST] + (["%d more" % more] if more > 0 else [])


def listed(reasons):
    return "\n".join("- " + one_line(reason) for reason in short(reasons))


def waits(reasons, on_the_way, stopped, merges, again=AGAIN):
    """The comment that says why the pull request waits. on_the_way: the
    releases that it waits for, when nothing is wrong. stopped: how a person
    stopped it. merges: whether the bot merges anything by itself. again: how a person starts
    the track again."""
    only_a_release, reasons = not reasons, reasons + on_the_way
    if stopped:
        text = ("Somebody stopped this:\n\n%s\n\nThe release bot leaves it open, keeps it up to "
                "date, and does not merge it until a person takes that back." % listed(stopped))
        if reasons:
            text += "\n\nThis would keep it open too:\n\n" + listed(reasons)
    elif merges and only_a_release:
        text = ("This waits for a release and not for a human. Nothing is wrong:\n\n"
                + listed(reasons))
    elif merges:
        text = ("This waits for a human. The release bot did not merge it:\n\n%s\n\nMerge it by "
                "hand, or %s: it makes a new commit and looks again. Close it when somebody else's "
                "work is in it: the next run then opens a new one." % (listed(reasons), again))
    elif reasons:
        text = REPORT_ONLY + "Otherwise it would not merge it now either:\n\n" + listed(reasons)
    else:
        text = (REPORT_ONLY + "It wrote every changed line and the required checks are green, so "
                "it would have merged this.")
    return MARKER + text + ABOUT


def comment(comments, text):
    """{id, body} of the one comment of the bot to write, or None when it is
    right. text: what it must say, or None after a merge: then only an old one
    changes. id is null for a new one."""
    mine = [each for each in comments if each["author"] == classifier.RELEASE_BOT
            and each["body"].replace("\r\n", "\n").startswith(MARKER)]
    if not mine and text is None:
        return None
    body = text or MERGED
    if mine and mine[-1]["body"].replace("\r\n", "\n").strip() == body.strip():
        return None
    return {"id": mine[-1]["id"] if mine else None, "body": body}


def merge_message(pull, run_url):
    """(subject, text) of the merge commit. Nothing in it is from the pull
    request, whose title anybody who can write may edit: with [skip ci] in the
    message nothing would build main."""
    return ("Merge pull request #%d from %s/%s" % (
                pull["number"], pull["baseRepo"].partition("/")[0],
                bot_branches.named(BRANCH, pull["headRef"])),
            "Merged by the release bot itself: it wrote every changed line, and the required\n"
            "checks were green (k4all#256). Nobody has read upstream's changes.\n\n"
            "Verdict: %s\n" % run_url)
