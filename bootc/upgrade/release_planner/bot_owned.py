# SPDX-License-Identifier: GPL-3.0-or-later
"""When a pull request is **bot-owned**: the release bot wrote all of it, and
would write the same today. Used by `bot-owned` and `bot-pull-request`;
nothing here reads a file or the network.

Each function gives the reasons against it, as texts; none is a yes. What it
does not know is a reason: only what the bot writes is described here.
"""

import itertools
import re

from release_planner import classifier, fragments, one_line
from release_planner.cluster_patches import RELEASES
from release_planner.cluster_track import DOCS, cell, moves
from release_planner.manifest_edit import apply, read_move
from release_planner.policy import MANIFEST, POLICY, PinError

BRANCH = "bot/cluster-track"
# GitHub links a commit to an account by this address; the number is the id
# of the App's user (api.github.com/users/k4all-release-bot[bot]).
EMAIL = "369203270+%s@users.noreply.github.com" % classifier.RELEASE_BOT
# The committer of the commits that GitHub makes itself, which it signs.
WEB_FLOW = "noreply@github.com"
# It moves pins of the release manifest only, never the upgrade tool.
FRAGMENT = "class: cluster\npreReboot: false\n"

# The checks that must hold a merge into main. Without them GitHub would merge
# at once, whatever the tests say.
REQUIRED = ("lint-and-test", "chart-pins", "coupled-pins", "kind-e2e")
# A change of one of these on main, after the branch was made: the bump would
# start from something else, the rules may be others, or a release is in the
# making whose last commit must stay the last one.
DECIDES = (MANIFEST, POLICY, RELEASES)

SHORT_LIST = 10     # reasons that a text lists; the rest is counted
FILE, NONE = "100644", "000000"
RAW = re.compile(r":(\d{6}) (\d{6}) [0-9a-f]+ [0-9a-f]+ ([A-Z])")
# In the message of the merge commit, so GitHub keeps it with auto-merge: the
# commit that the yes was for.
JUDGED = "Bot-owned-at: "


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
def wrong_pull(pull):
    """The pull request itself: whose it is, from where and to where."""
    wrong = []
    if pull["author"] != classifier.RELEASE_BOT:
        wrong.append("it was opened by %s, not by the release bot" % cell(pull["author"]))
    if not pull["headRepo"] or pull["headRepo"] != pull["baseRepo"]:
        wrong.append("it comes from the repository %s" % cell(pull["headRepo"]))
    if pull["headRef"] != BRANCH:
        wrong.append("its branch is %s, not the bot's" % cell(pull["headRef"]))
    if pull["base"] != "main":
        wrong.append("it goes into %s, not into main" % cell(pull["base"]))
    if pull["draft"] is not False:
        wrong.append("it is a draft")
    return wrong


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
    GitHub made and signed at the request of the App. Anybody can write the
    bot's name and address in a commit; only its key gets that signature."""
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
    return ["main does not require the check %s, so nothing would hold the merge" % cell(check)
            for check in REQUIRED if check not in required]


# --- on and off ----------------------------------------------------------------------
def turned_on_by_the_bot(pull):
    return bool(pull["autoMerge"]) and pull["autoMerge"]["by"] == classifier.RELEASE_BOT


def judged(pull):
    """The commit that the bot's yes was for, or None."""
    found = re.findall(r"^%s(.*)$" % JUDGED, pull["autoMerge"]["message"] or "", re.M)
    return found[0].strip() if len(found) == 1 and re.fullmatch(
        r"[0-9a-f]{40}", found[0].strip()) else None


def action(pull, merges):
    """What to do with auto-merge: on, off or none. merges: whether the bot may
    merge this pull request. What a person turned on stays: a person decided."""
    if pull["autoMerge"] and not turned_on_by_the_bot(pull):
        return "none"
    if not merges:
        return "off" if pull["autoMerge"] else "none"
    return "none" if pull["autoMerge"] and judged(pull) == pull["head"] else "on"


def taken_back(pull, changed):
    """Why the yes that turned auto-merge on does not count any more."""
    wrong = []
    if judged(pull) != pull["head"]:
        wrong.append("its last commit is %s, and the bot said yes to %s"
                     % (pull["head"][:7], (judged(pull) or "no commit that is known")[:23]))
    if pull["base"] != "main":
        wrong.append("it goes into %s, not into main" % cell(pull["base"]))
    return wrong + wrong_main(changed)


# --- the texts -------------------------------------------------------------------------
MARKER = "<!-- k4all: bot-owned -->\n"
ABOUT = "\n\n[When the release bot merges by itself](%s)\n" % DOCS
AGAIN = (MARKER + "This no longer waits for a human: the release bot wrote every changed line, and "
         "it merges by itself once the required checks are green." + ABOUT)
TAKEN_BACK = ("Auto-merge is off again, so this waits for a human:\n\n%s\n\nMerge it by hand, or "
              "start the cluster track: it judges this pull request again." + ABOUT)
REPORT_ONLY = ("This waits for a human: the release bot merges nothing by itself yet "
               "(`autoMerge: report-only` in `%s`). " % POLICY)


def short(reasons):
    """``reasons``, or the first ones and how many more there are."""
    more = len(reasons) - SHORT_LIST
    return reasons[:SHORT_LIST] + (["%d more" % more] if more > 0 else [])


def listed(reasons):
    return "\n".join("- " + one_line(reason) for reason in short(reasons))


def waits(reasons, merges):
    """The comment that says why the pull request waits for a human. merges:
    whether the bot merges anything by itself."""
    if merges:
        text = ("This waits for a human. The release bot merges only what it wrote itself, and "
                "this it does not:\n\n%s\n\nMerge it by hand, or close it: the next run of the "
                "cluster track then opens a new one." % listed(reasons))
    elif reasons:
        text = REPORT_ONLY + "This it would not merge in any case:\n\n" + listed(reasons)
    else:
        text = (REPORT_ONLY + "It wrote every changed line, so it would merge this once the "
                "required checks are green.")
    return MARKER + text + ABOUT


def comment(comments, text):
    """{id, body} of the one comment of the bot to write, or None when it is
    right. text: what it must say, or None: then only an old one changes. id
    is null for a new one."""
    mine = [each for each in comments if each["author"] == classifier.RELEASE_BOT
            and each["body"].replace("\r\n", "\n").startswith(MARKER)]
    if not mine and text is None:
        return None
    body = text or AGAIN
    if mine and mine[-1]["body"].replace("\r\n", "\n").strip() == body.strip():
        return None
    return {"id": mine[-1]["id"] if mine else None, "body": body}


def merge_body(pull, run_url):
    """The message of the merge commit; its last line is for `judged`."""
    return ("%s\n\nMerged by the release bot itself: it wrote every changed line (k4all#256).\n"
            "Verdict: %s\n%s%s\n" % (one_line(pull["title"]), run_url, JUDGED, pull["head"]))
