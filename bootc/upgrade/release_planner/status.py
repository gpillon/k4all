# SPDX-License-Identifier: GPL-3.0-or-later
"""What the release automation is doing, for the status page (k4all#394): the
rules that turn facts into the state, status.json. It has codes and dates, no
sentence: those are in status_texts.py, and status_html.py makes the page.

The items
---------
Everything that goes on is an item, and its kind gives its colour (KINDS):

  green   goes on by itself, nothing to know
  yellow  goes on by itself, and there is something to know
  orange  waits for the maintainer: a yes, or a step that only a person can do
  red     went wrong, or stopped, and cannot go on without a person

The page has the worst colour of its items, and is never greener than what it
knows. So a fact that is missing is an item too, and an item is green only when
the facts say that something happens: a test that runs, a decision that is
made. "Nobody said no" is not green. commands/status_page.py documents the
facts and the state.
"""

import collections
import datetime
import os
import re

import yaml

from release_planner import (bumps, candidates, cluster_patches, fragments, given_up, highlights,
                             last_runs, site, versions)
from release_planner.commands import bump
from release_planner.entries import EntryError
from release_planner.facts import FactError
from release_planner.holds import HOLDS, decision, load_holds
from release_planner.policy import (POLICY, PinError, PolicyError, load_auto_merge,
                                    load_node_track, load_pinned, load_policy, read_pin)

FORMAT = 1
COLOURS = ("green", "yellow", "orange", "red")      # the worst is last

# The colour of each kind of item, in the order of the page.
KINDS = {
    # --- cannot go on without a person ---
    "stopped": "red",               # the next release: a test failed, no lab is on, ...
    "security": "red",
    "lab-release": "red",           # the release that users have fails a test in the lab
    "weekly-failed": "red",         # the same, in the weekly test
    "run-failed": "red",            # a red run that left no question
    "main-failed": "red",           # the newest build of main that has a result
    "late": "red",                  # did not run when it should
    "off": "red",
    "published-files": "red",
    "changed-files": "red",         # users read files that nobody tested
    "other-graph": "red",           # nodes download another upgrade graph than Latest has, or none
    "end-of-life-over": "red",
    "pull-failed": "red",           # the bot's pull request fails a check
    "own-work": "red",              # somebody works in the bot's pull request
    "refused": "red",               # an update whose package does not fit
    "unchecked": "red",             # the watch or the update run could not check
    "asked": "red",                 # any other reason of a red track
    "not-known-long": "red",        # not read for UNREAD_HOURS
    "updates-not-known-long": "red",
    # --- waits for the maintainer ---
    "withdrawn": "orange",          # the release that users have is blocked
    "candidate-lab": "orange",      # nothing says that a lab tested it: a person starts that
    "candidate-no-lab": "orange",   # that starts by itself, and gave no result for LAB_WAITS_LONG
    "candidate-person": "orange",   # it moves a part that no automatic test runs
    "candidate-look": "orange",     # a patch from a branch, or the first after one that was withdrawn
    "candidate-ready": "orange",    # tested, and nothing promotes it by itself yet
    "candidate-big": "orange",      # tested, and a minor always waits for the maintainer
    "candidate-rejected": "orange",     # the maintainer said no to it
    "candidate-no-review": "orange",    # nobody can be asked: approval.py, NOT_SET_UP
    "pull": "orange",               # the bot's pull request, green, not merged by itself
    "pull-held": "orange",          # a person stopped it
    "pull-stuck": "orange",         # nothing happens in it
    "decision": "orange",           # an update that is a bigger step
    "decisions": "orange",          # the same, when only the issue knows how many
    "by-hand": "orange",            # an update that the bot cannot prepare
    "by-hands": "orange",           # the same, when only the issue knows it
    "system-due": "orange",         # updates of the system image wait for SYSTEM_DAYS, or
                                    # for MERGED_DAYS when they are on main
    "merged-long": "orange",        # the other updates on main, in no release for MERGED_DAYS
    "end-of-life": "orange",        # from the warning until the date
    "lab-other": "orange",          # another release failed the last test in the lab
    # --- goes on, and there is something to know ---
    "not-known": "yellow",
    "candidate-not-known": "yellow",
    "candidate-lab-waits": "yellow",    # for its test in the lab, LAB_WAITS hours or more
    "candidate-lab-again": "yellow",    # it passed there, and a person started a second one
    "candidate-early": "yellow",    # not a day old on the next Thursday: one later
    "candidate-overtaken": "yellow",    # a newer one is on its way
    "candidate-next": "yellow",     # a tag whose build waits for the release before it
    "updates-not-known": "yellow",
    "pull-waits": "yellow",         # the bot does not merge while a release is on its way
    "system-soon": "yellow",        # SYSTEM_SOON_DAYS to go, a high security problem, or an
                                    # update that is on main and in no release
    "merged": "yellow",             # updates on main that no release has yet
    "security-unsure": "yellow",    # the list names no version: a person has to look
    "security-part": "yellow",      # a high security problem in a component of the clusters
    "needs-lab": "yellow",          # the bot takes it, and a lab must be on
    "asks-soon": "yellow",          # a bigger step, not 7 days old yet
    "hold-ends": "yellow",          # a hold with HOLD_ENDS_DAYS or less to go
    "answered": "yellow",           # an open issue whose reasons are all gone
    "no-result": "yellow",          # the last run was cancelled, or ran out of time
    "lab-failed": "yellow",         # a test of no release, or nobody knows of what
    "lab-extra": "yellow",          # a test of the next release that does not count for it
    # --- goes on by itself ---
    "candidate-runs": "green",
    "pull-runs": "green",
    "next-update": "green",
    "system": "green",              # what the next system release brings
    "security-later": "green",      # the weekly check did not see this system release yet
    "together": "green",            # waits for another part of its group
    "too-new": "green",
    "on-hold": "green",
}
NOT_KNOWN = ("not-known", "candidate-not-known", "updates-not-known")
# The release on its way has one of these.
CANDIDATE = ("stopped", "candidate-lab", "candidate-no-lab", "candidate-person", "candidate-look", "candidate-ready",
             "candidate-big", "candidate-not-known", "candidate-lab-waits", "candidate-lab-again",
             "candidate-early", "candidate-rejected", "candidate-no-review",
             "candidate-runs", "candidate-overtaken", "candidate-next")
# A new version that the next cluster update takes without a decision.
COMES_BY_ITSELF = ("next-update", "needs-lab", "together", "too-new")
HOLD_ENDS_DAYS = 14
# The updates of the system image wait for a release that a person makes about
# every three months. The days count from the oldest version that was skipped.
SYSTEM_DAYS = 90
SYSTEM_SOON_DAYS = 14
# An update that is on main gets to nobody before a person makes the release.
MERGED_DAYS = 14
HISTORY_FROM = "v2.7.0" # the oldest release on the page; status-facts.sh has it too
NOTES = "docs/release-notes/%s.md"
TITLE_LIMIT = 120       # of the title of a pull request
TEXT_LIMIT = 300        # of any other text from outside; the longest reason of a hold has 204

# How long something may take, in hours. After that it is not green any more.
UNREAD_HOURS = 24       # a fact that could not be read
BUILD_HOURS = 6         # the build of a release; the longest took two
LAB_HOURS = 10          # a test in the lab: lab.yaml stops it after nine and a half
CHECKS_START_HOURS = 1  # until the checks of a pull request are there
CHECKS_HOURS = 3        # until they end; kind-e2e stops after one and a half
MERGE_HOURS = 2         # until the bot merges it, while its run lasts
LAB_WAITS = 24          # for a test in the lab that starts by itself
LAB_WAITS_LONG = 72
PROMOTION_AGE = 24      # the promotion takes no release that is younger (promotion.py)
# GitHub starts a run of the clock hours after its time, and leaves some out. So long
# after it, a time that is over counts as still to come when no run started since.
START_HOURS = 24

# What runs by itself: (its key, its workflow). One that is not in the
# repository is not built yet.
MACHINES = (("watch", "release-watch.yaml"), ("cluster", "cluster-track.yaml"),
            ("ready-updates", "ready-updates.yaml"), ("update-answers", "update-answers.yaml"),
            ("node", "node-track.yaml"), ("promotion", "promotion.yaml"),
            ("vm-weekly", "vm-test-weekly.yaml"), ("lab", "lab.yaml"), ("build", "build.yaml"))
# A last run this many days ago is too old: one day more than the time between two, as
# GitHub leaves a run out now and then, and for the daily ones another day, because the run
# of today can come in the evening. last_runs.py has the watch and the cluster track.
LATE_DAYS = {"promotion": 8, "vm-weekly": 8, "ready-updates": 3, "update-answers": 3,
             "build": 3}
# Starts the test in the lab of a release by itself (k4all#259).
LAB_STARTER = "lab-candidate.yaml"
# What starts a run that counts, and how one ends that has a result. A fork's
# branch can be named main, and can add a trigger to its copy of a workflow.
EVENTS = ("schedule", "workflow_dispatch")
SCHEDULED = ("promotion",)      # by hand it is about one release, most often a dry run
# A push to main starts these too, and cancels the run of the push before it.
PUSHED = ("build",)
RESULT = ("success", "failure")

# What a red reason of a track's issue is about, by the words that the planner
# writes. The first that matches counts. One that is not here is "asked".
REASONS = (
    ("unchecked", r"could not check the updates of (?P<name>\S+): |could not (check|make)\b"),
    ("security", r".*\. Ship the fix, or, if it does not matter"),
    ("decision", r"(?P<name>\S+) .* needs a decision: "),
    ("late", r"The [\w ]+ did not run for \d+ days"),
    ("end-of-life", r"(?P<product>Kubernetes|Fedora) (?P<version>[\d.]+) reaches end of life on "
                    r"(?P<end>\d{4}-\d\d-\d\d)"),
    ("published-files", r".*\bin the graph of |the graph of "),
    ("own-work", r"#(?P<number>\d+) has work that is not the bot's"),
    ("refused", r".* is left to a human, it does not pass the chart pin check: "),
    ("by-hand", r"(?P<name>\S+) .* is left to a human: "),
    ("changed-files", r"the Latest release \S+ does not have the assets that were tested before "),
    ("other-graph", r"nodes do not download the upgrade graph of the Latest release |"
                    r"the Latest release \S+ has no upgrade-graph\.json: |"
                    r"the upgrade graph that nodes download |nodes still get the upgrade graph of "),
    ("waits-for-lab", r"(?P<version>v\S+) is waiting for a lab\b|the check lab( with Cilium| on three control planes)? "
                      r"is not green: "),
    ("for-a-person", r"(?P<version>v\S+) .*\bno automatic test runs .* promote it by hand: "),
    ("look", r"(?P<version>v[\d.]+)(, to look at: | (comes|may come|follows) [^:]*, and a person "
             r"looks at it before )"),
    ("approval", r"(?P<version>v[\d.]+)( was rejected on |: it was rejected|: nobody approved it|"
                 r" was approved, and nothing came of it|"
                 r" is green, and nobody can be asked| is not what was approved)"),
    ("required-check", r"the required check \S+ (is red|did not )"),
    ("release-hangs", r"the release (?P<version>v\S+) was tagged more than \d+ days ago"),
)
# What the cluster track waits for, by the first words of its plan (cut.py, in_flight.py).
WAITS = (
    ("release", r"the release v\S+ is on its way"),
    ("taken-back", r"the release v\S+ was promoted before"),
    ("rehearsal", r"the rehearsal v\S+ is tagged"),
    ("draft", r"v\S+ is a draft release"),
    ("tag", r"releases\.yaml on main lists v"),
    ("pull-request", r"#\d+ is an open release pull request"),
    ("asked-for", r"#\d+ has versions that a person asked for"),
    ("branch", r"the branch \S+ is there: somebody prepares a release"),
    ("node-change", r"no cluster patch may be cut: #\d+ is `class: "),
    ("next-minor", r"no cluster patch may be cut: v\S+ was given up"),
)
# What the promotion looks at in the Latest release whenever it promotes nothing.
USERS_READ = ("changed-files", "other-graph")
# What the promotion says of the test in the lab of the release that waits
# (decision["lab"], k4all#259): it knows which run of the lab counts.
LAB_STATES = {"waiting": "waits", "running": "running", "red": "failed", "green": "passed",
              "not-needed": "not-needed"}
# How a person promotes a release: the end of decision["lab"]["why"].
COMMAND = re.compile(r"gh workflow run promotion\.yaml -f version=(?P<version>v\d+\.\d+\.\d+) "
                     r"-f dry_run=false$")
# Its start, when a test passed and another one did not end yet.
AGAIN = re.compile(r"v\S+ is waiting for a lab( with Cilium| on three control planes)? since \S+: it has a green test \(")
PART = re.compile(r"[a-z0-9][a-z0-9-]{0,40}")
# A line of the weekly check about a security problem that it does not call red
# (watch_checks/advisories.py), of the system image or, with its name in the bump
# policy, of a component of the release manifest.
ADVISORY = re.compile(
    r"(?P<name>the kernel|Kubernetes|[a-z0-9-]+) (?P<version>\S+) \((?P<release>v[\d.]+)\) "
    r"(is affected by|(?P<maybe>may be affected by)|is older than) (?P<id>[^()]+) \(high\)"
    r"(, fixed in (?P<fixed>[\w.-]+))?[^`]*?"
    r"(, its title is `(?P<title>[^`]*)`[^`]*?)?: (?P<link>https://\S+?)"
    r"(?P<acknowledged>\. Acknowledged by .*)?$")
LOOKED_AT = re.compile(r"(the kernel|[\w-]+) \S+ \((?P<release>v[\d.]+)\)[ :]")
MOVE = re.compile(r"(?:^|, )(\S+)(?: \(upgrade path step\))? \S+ → ")
# How the title of a pull request begins: "fix(installer): ".
CHANGE_TYPE = re.compile(r"(build|chore|ci|docs|feat|fix|perf|refactor|style|test)(\([^()]*\))?!?:\s*",
                         re.I)
MARKER = re.compile(r"^<!-- k4all-track: (\S+) -->\s*$", re.M)

# Why bumps.py calls an update out of line, as codes.
WHY = {"component major": "major", "component minor": "feature", "chart major": "package",
       "new component upgrade path step": "step",
       "the policy leaves every update to a human": "always"}

# The jobs of build.yaml that test a release, and what a release of each kind
# must have.
TESTS = (("code", r"test( / lint-and-test)?$"), ("install", r"vm-test / fresh$"),
         ("upgrade", r"vm-test / hop from (?P<from>v[\d.]+)$"),
         ("sync", r"vm-sync / sync from (?P<from>v[\d.]+)$"))
# The ones of the files that it published (k4all#254): each may be many jobs.
PUBLISHED = ("published-kind-e2e", "published-vm-sync", "published-vm-test")
# What the promotion says of such a test when nothing else made it red (k4all#398):
# promotion.why_not_green(), with the reason of bootc/tests/refused.py.
REFUSED = re.compile(r"the check (?P<check>\S+) is not green: failure: "
                     r"`refused download: (?P<what>[A-Za-z0-9._:/(), -]{1,300})` \(")
# What it says of the restore test (k4all#572; promotion.read_results()). Its run is no
# job of the build, so only the promotion says that it is missing or red.
RESTORE = re.compile(r"(?P<missing>v\S+ has no result of the check restore )|"
                     r"the check restore (is not green: |did not test the assets )")
# Why the promotion holds back a release whose tests before that are green.
HELD = ("held", "restore-missing", "restore-failed")
EXPECTED = {"minor": ("code", "install", "upgrade"), "node": ("code", "install", "upgrade"),
            "cluster": ("code", "sync")}
# The first release whose build had the tests in VMs. Before it a person did them,
# and the build does not say what came of it.
VM_TESTS_FROM = "v2.7.4"
RESULTS = {"success": "passed", "failure": "failed", "timed_out": "failed", "cancelled": "failed",
           "startup_failure": "failed", "action_required": "failed", "skipped": "not-needed",
           "neutral": "not-needed", None: "running"}

# The checks that GitHub holds a merge into main for, all of them jobs of GitHub
# Actions; the bot merges when each of them is `success` (k4all#256).
REQUIRED = ("lint-and-test", "chart-pins", "coupled-pins", "kind-e2e")
ACTIONS = "github-actions"
HOLD = "hold"           # the label with which a person stops the merge
# The unit tests run in parts (checks.yaml). GitHub lists their last job, which
# has the word for all, only when the jobs before it have ended.
UNIT_TESTS = "lint-and-test"
BEFORE_IT = re.compile(r"(test / )?(tests \d+|lint)$")

# The test in the lab that a release of each kind needs. It is the one of the
# published files, on several computers.
LAB_TEST = {"cluster": "sync", "node": "hop", "minor": "hop"}
SCENARIOS = ("smoke", "install", "hop", "sync")

STEPS = ("built", "tested", "lab", "thursday", "out")
# Where a candidate is, and the step that this is on the page.
AT = {"building": 0, "testing": 1, "lab": 2, "waiting": 3}
STOPPED = ("build", "tests", "lab", "no-lab", "publish")

# The steps of a release that a person makes.
DOCS = site.OURS + "/blob/main/docs/releasing.md"
STEPS_OF = {"cluster": DOCS + "#cutting-a-cluster-patch"}
STEPS_OF_ANY = DOCS + "#how-releases-are-cut"
ACKNOWLEDGE = site.OURS + "/blob/main/docs/security-advisories.md#acknowledgements"
PROMOTION = site.OURS + "/actions/workflows/promotion.yaml"
APPROVAL = site.OURS + "/actions/workflows/approval.yaml"
STEPS_OF_APPROVAL = DOCS + "#approving-a-minor"
LAB_RUNS = site.OURS + "/actions/workflows/lab.yaml"
STEPS_OF_PROMOTION = DOCS + "#promoting-a-candidate"

ACCEPT = re.compile(re.escape(site.OURS) + r"/pull/\d+")
ANSWER = re.compile(re.escape(site.OURS) + r"/issues/new\?.+")

# What a fact raises that is not there, or not in its format.
BROKEN = (FactError, fragments.FragmentError, PolicyError, PinError, EntryError, AttributeError,
          IndexError, KeyError, OSError, OverflowError, StopIteration, TypeError, ValueError,
          yaml.YAMLError)

# good: True, False, or None when it ended without a result, or runs. test: what
# a run of the lab tested, or None.
Run = collections.namedtuple("Run", "time good number test")
# What the promotion decided. version: None for no release. red: why not, lab:
# decision["lab"], or None. changed: the kinds of USERS_READ that are red.
# approval: decision["approval"], or {}. look: decision["look"], or None.
Decision = collections.namedtuple("Decision", "action version red lab changed approval look")
# What it says of the test in the lab. result: a value of LAB_STATES, or stuck: it
# waits, and nobody starts another one. run: the page of that run, or None.
# untested: the parts that a person has to test, person: only that is missing now.
# again: it passed, and run is a second one that did not end yet.
Said = collections.namedtuple("Said", "result run untested person command again")


# --- small rules -----------------------------------------------------------------------
def read_time(text):
    """An ISO 8601 time as a datetime in UTC. ValueError."""
    time = datetime.datetime.fromisoformat(text)
    if time.tzinfo is None:
        raise ValueError("%s has no time zone" % text)
    return time.astimezone(datetime.timezone.utc)


def next_run(cron, now, due=lambda day: True):
    """The time of the next run of ``cron``, or None when it is not a time on
    every day or on one day of the week, of each month or of some. due: whether it works on a day."""
    match = re.fullmatch(r"(\d+) (\d+) \* (\*|\d+(?:,\d+)*) (\*|[0-7])", " ".join(str(cron).split()))
    if not match or int(match.group(1)) > 59 or int(match.group(2)) > 23:
        return None
    start = now.replace(hour=int(match.group(2)), minute=int(match.group(1)), second=0,
                        microsecond=0)
    months = match.group(3).split(",")
    for days in range(1 if start <= now else 0, 100):       # to the next quarter
        time = start + datetime.timedelta(days=days)
        day = time.date()
        if match.group(4) in ("*", str(day.isoweekday()), str(day.isoweekday() % 7)) \
                and (months == ["*"] or str(day.month) in map(str, map(int, months))) and due(day):
            return time
    return None


def _first_time(crons, after, due=lambda day: True):
    """The first time of any of ``crons`` after ``after``, or None."""
    return min(filter(None, (next_run(cron, after, due) for cron in crons)), default=None)


def reason_kind(reason):
    """(kind, what the text names) of a red reason."""
    for kind, pattern in REASONS:
        match = re.match(pattern, reason)
        if match:
            found = match.groupdict()
            if "end" in found:
                try:
                    datetime.date.fromisoformat(found["end"])
                except ValueError:
                    break
            return kind, found
    return "asked", {}


def places(policy):
    """The Links of a page: k4all's own, and where the policy says that
    upstream's notes are."""
    found = set()
    for entry in policy:
        for source in filter(None, (entry.source, entry.releases)):
            if source.startswith("github:"):
                found.add(("github.com", "/%s/" % source[len("github:"):]))
        if entry.notes:
            host, _, path = entry.notes.partition("{")[0].removeprefix("https://").partition("/")
            found.add((host, "/" + path.rpartition("/")[0] + "/"))
    return site.Links(found)


def _counts_from(released):
    """The first day on which a version is old enough (bumps.py): 7 full days
    at the start of the day."""
    date = bumps.read_date(released)
    days = bumps.MINIMUM_AGE_DAYS + (date.time() != datetime.time())
    return (date + datetime.timedelta(days=days)).date()


def _iso(date):
    return date.isoformat() if date else None


def _time(time):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ")


def _lab_test(given):
    """What a run of the lab tested, {scenario, version, fault, graph, cni}, or None:
    its name does not say it. version: "latest" is the one of that day. controls is there,
    and true, for a cluster with three control planes."""
    if not isinstance(given, dict) or given.get("scenario") not in SCENARIOS \
            or not isinstance(given.get("version"), str) \
            or not isinstance(given.get("graph"), bool) \
            or given.get("cni") not in ("calico", "cilium") \
            or given.get("controls", True) is not True \
            or not isinstance(given.get("fault", 0), (str, type(None))):
        return None
    if given["version"] != "latest" and not versions.tool().is_version(given["version"]):
        return None
    return given


def _which(run):
    """Which test of a release a run of the lab is: a green one says nothing of another."""
    return run.test["scenario"], run.test["cni"], "controls" in run.test


def _on_purpose(run):
    """Whether a run of the lab was broken on purpose. It cannot pass."""
    return bool(run.test and run.test["fault"])


class State:
    """Reads the facts one by one. Afterwards ``doc`` is the state."""

    def __init__(self, facts, now):
        self.facts, self.now, self.today = facts, now, now.date()
        self.items, self.missing = [], []
        # {what could not be read: since when}: of the last page, and of this one
        self.before, self.unread = self._optional(self._previous), {}
        self.policy = self._optional(lambda: load_policy(facts.repo_path(POLICY))) or []
        self.links = places(self.policy)
        # these have a package with numbers of its own
        self.packages = {entry.name for entry in self.policy if entry.line == "chart"}

        self.releases = self._read("releases", self._releases)
        self.listed = {}                # what candidates.py reads in releases.yaml
        self.graph = self._read("graph", self._graph) or {}
        self.issues = self._read("issues", self._issues)
        self.workflows = self._read("workflows", self._workflows) or {}
        self.lab, self.lab_now = [], []     # its runs that ended, the newest first; that run
        # by themselves. GitHub lists a workflow that only a branch has, too
        self.lab_starts = self.workflows.get(LAB_STARTER) is True and os.path.exists(
            facts.repo_path(".github/workflows/" + LAB_STARTER))
        self.promotion_times = []       # its crons
        self.machines = [self._machine(key, file) for key, file in MACHINES]
        self.waiting = self._waits_for_a_release()
        self._updates()
        self._system()
        self._merged()
        self.pulls = self._read("pulls", self._pulls)
        self._pull()
        self.decision = None        # what the promotion does with the candidate, and
        self.lab_said = None        # what it says of its test in the lab
        self.candidate = self._candidate()
        self._users_files()
        self._lab()
        latest = self._latest()
        if latest and self._withdrawn(latest["tag"]):
            self._item("withdrawn", "withdrawn:" + latest["tag"], STEPS_OF_ANY,
                       version=latest["tag"])
        self._questions()
        self._attach()
        self.doc = site.without_secrets(self._doc())

    # --- helpers ---
    def _optional(self, read, *args):
        """What ``read`` gives, or None when its fact is not there."""
        try:
            return read(*args)
        except BROKEN:
            return None

    def _read(self, name, read, *args):
        """The same for a fact that the answer needs: without it, the page says
        that it does not know."""
        found = self._optional(read, *args)
        if found is None:
            self.missing.append(name)
        return found

    def _item(self, kind, name, /, link=None, machine=None, tests=None, **data):
        # a link is checked, and never cut
        data = {key: value if key == "news" else _cut(value) for key, value in data.items()}
        item = {"id": name, "kind": kind, "colour": KINDS[kind], "machine": machine,
                "data": data, "link": self.links.safe(link), "tests": tests, "choices": {},
                "ai": None}
        self.items.append(item)
        return item

    def _of(self, *kinds):
        return [item for item in self.items if item["kind"] in kinds]

    def _machine_of(self, key):
        return next(machine for machine in self.machines if machine["key"] == key)

    def _hours_since(self, text):
        """How many hours ago a time was; for one that nobody can use, for ever."""
        time = self._optional(read_time, text)
        hours = (self.now - time).total_seconds() / 3600 if time else -float("inf")
        return hours if hours > -1 else float("inf")

    # --- what could not be read ---
    def _previous(self):
        """{what the last page could not read: since when}."""
        found = {}
        for what, since in self.facts.json("previous.json")["unread"].items():
            time = self._optional(read_time, since)
            if time and time <= self.now:
                found[what] = time
        return found

    def _not_known(self, asked):
        """An item for the facts, and one for the sources of new versions, that
        could not be read; when it lasts, a red one. asked: {what: (since when
        a track says the same, the link of its issue, its items)}."""
        for kind, start, names in (("not-known", "", self.missing),
                                   ("updates-not-known", "update:", sorted(self.unknown))):
            new, lasts = [], []
            for name in names:
                times = [(self.before or {}).get(start + name),
                         asked.get(start + name, (None,))[0], self.now]
                since = min(time for time in times if time)
                self.unread[start + name] = _time(since)
                old = self.now - since >= datetime.timedelta(hours=UNREAD_HOURS)
                (lasts if old else new).append((name, since))
            if self.before is None and kind == "not-known" and (self.missing or self.unknown):
                new.append(("previous", self.now))
            for given, found in ((kind, new), (kind + "-long", lasts)):
                if not found:
                    continue
                about = [asked[start + name] for name, _ in found if start + name in asked]
                item = self._item(given, given, about[0][1] if about else site.RUNS,
                                  since=_iso(min(since for _, since in found).date()), **{
                                      "names" if start else "facts": [name for name, _ in found]})
                for _, _, items in about:
                    items.append(item)

    # --- the facts ---
    def _releases(self):
        """[{tag, key, time, date, latest, candidate}] of the published final
        versions, the newest first. A candidate is a prerelease: users do not get
        it."""
        found = []
        for row in self.facts.json("releases.json"):
            key = versions.release_key(row["tagName"])
            if key and not row["isDraft"]:
                time = read_time(row["publishedAt"])
                found.append({"tag": row["tagName"], "key": key, "latest": row["isLatest"],
                              "candidate": row["isPrerelease"], "time": time,
                              "date": _iso(time.date())})
        if len([each for each in found if each["latest"]]) != 1:
            raise FactError("not one Latest release")
        return sorted(found, key=lambda each: each["key"], reverse=True)

    def _latest(self):
        return next((each for each in self.releases or [] if each["latest"]), None)

    def _graph(self):
        """{version: (kind, whether it is blocked or given up)} of releases.yaml."""
        doc = cluster_patches.load(self.facts.repo_path(cluster_patches.RELEASES))
        found = {row["version"]: ("minor" if row.get("kind") == "minor" else "node",
                                  bool(row.get("blocked")))
                 for row in doc["releases"]}
        patches = cluster_patches.read(doc)[0]
        found.update({patch.version: ("cluster", bool(patch.withdrawn())) for patch in patches})
        found.update({version: ("minor" if given_up.is_minor(version) else "node", True)
                      for version in given_up.read(doc)})
        self.images = {patch.version: patch.image_release for patch in patches}
        self.listed = candidates.entries(doc)[0]
        return found

    def _image_of(self, tag):
        """The release whose system image ``tag`` has: its own, but for a cluster
        patch; None when that is not known."""
        kind = self.graph.get(tag, (None,))[0]
        return self.images.get(tag) if kind == "cluster" else tag if kind else None

    def _withdrawn(self, tag):
        return self.graph.get(tag, (None, False))[1]

    def _issues(self):
        """[{number, body, tracks}]. tracks: the ones that the bot wrote it for;
        anybody can write the line with the marker."""
        issues = self.facts.json("issues.json")
        if not isinstance(issues, list):
            raise FactError("not a list")
        found = []
        for issue in issues:
            body = (issue["body"] or "").replace("\r", "")
            found.append({"number": int(issue["number"]), "body": body,
                          "tracks": MARKER.findall(body) if issue["bot"] is True else []})
        return found

    def _issues_of(self, key):
        """The open issues of a track."""
        return [issue for issue in self.issues or [] if key in issue["tracks"]]

    def _workflows(self):
        """{file: whether it is switched on}."""
        states = {os.path.basename(row["path"]): row["state"] == "active"
                  for row in self.facts.json("workflows.json")}
        if not states:
            raise FactError("no workflow")
        return states

    # --- the machines ---
    def _runs(self, key):
        """([Run], the newest first; since when it is on main). good is None, and
        not False, for a run that ended without a result; one that nobody needed
        is left out. running: the ones that did not end."""
        doc = self.facts.json("runs-%s.json" % key)
        since, runs, running, cancelled = read_time(doc["since"]).date(), [], [], []
        for run in doc["runs"]:
            time, done = read_time(run["created_at"]), run["conclusion"]
            events = EVENTS[:1 if key in SCHEDULED else None] + (("push",) if key in PUSHED else ())
            if run["event"] not in events or not last_runs.is_due(key, run["event"], time.date()):
                continue
            good = done == "success" if done in RESULT else None
            if key == "lab" and good is False and run.get("reached") is False:
                good = None     # no lab took it, so it tested nothing
            found = Run(time, good, int(run["id"]),
                        _lab_test(run.get("test")) if key == "lab" else None)
            if run["status"] != "completed":
                running.append(found)
                if run["status"] == "in_progress" \
                        and self.now - time < datetime.timedelta(hours=LAB_HOURS):
                    self.lab_now += [found] if key == "lab" else []
            elif done == "cancelled" and key in PUSHED:
                cancelled.append(found)
            elif done != "skipped":
                runs.append(found)
        runs = runs or cancelled    # they say something only when there is nothing else
        order = {"key": lambda run: (run.time, run.number), "reverse": True}
        return sorted(runs, **order), since, bool(running)

    def _failed_jobs(self, build):
        """The jobs that failed in a build of main, as tests."""
        [jobs] = [run["jobs"] for run in self.facts.json("runs-build.json")["runs"]
                  if int(run["id"]) == build.number]
        names = [_name(job.removeprefix("test / ")) for job in jobs]
        if any(BEFORE_IT.match(name) for name in names):    # the last job only has the word for all
            names = [name for name in names if name != UNIT_TESTS]
        return [{"name": name, "from": None, "result": "failed"} for name in names]

    def _schedule(self, file):
        """The crons of a workflow; none when only a person starts it."""
        with open(self.facts.repo_path(".github/workflows/" + file), encoding="utf-8") as fh:
            workflow = yaml.safe_load(fh)
        on = workflow[True] if True in workflow else workflow["on"]     # YAML 1.1 reads on as true
        return [each["cron"] for each in on["schedule"]] if "schedule" in on else []

    def _last_start(self, key):
        """When the clock started the last run of a machine, or since when it is on main."""
        doc = self.facts.json("runs-%s.json" % key)
        return max([read_time(doc["since"])] + [
            read_time(run["created_at"]) for run in doc["runs"] if run["event"] == "schedule"])

    def _worked_in(self, key):
        """The ISO weeks in which a machine did its work, so that its later runs of the
        same week do nothing. Only the two tracks have such weeks (last_runs.py)."""
        if key not in last_runs.DUE:
            return set()
        runs, _, _ = self._runs(key)
        return {run.time.isocalendar()[:2] for run in runs if run.good}

    def _next_start(self, key, crons):
        """The next time of a machine, or None when it is not known. One that is over
        counts until its run started: GitHub starts it hours later."""
        started = self._optional(self._last_start, key)
        after = self.now if started is None else max(
            started, self.now - datetime.timedelta(hours=START_HOURS))
        if key == "promotion":      # what starts after its day promotes nothing
            after = max(after, self.now.replace(hour=0, minute=0, second=0, microsecond=0))
        worked = self._optional(self._worked_in, key) or set()
        return _first_time(crons, after, lambda day: last_runs.is_due(key, "schedule", day)
                           and day.isocalendar()[:2] not in worked)

    def _is_late(self, key, last):
        if key in last_runs.LIMITS:
            return self.today >= last_runs.red_from(key, last)
        days = LATE_DAYS.get(key)
        return bool(days) and (self.today - last).days >= days

    def _machine(self, key, file):
        """What is known of one machine, and its item when something is wrong."""
        machine = {"key": key, "result": "not-built", "colour": None, "last": None,
                   "unfinished": None, "next": None, "byHand": False, "onRelease": False,
                   "running": False}
        if not os.path.exists(self.facts.repo_path(".github/workflows/" + file)):
            return machine
        page = "%s/actions/workflows/%s" % (site.OURS, file)
        try:
            crons = self._schedule(file)
            machine["byHand"] = not crons
            machine["onRelease"] = key == "lab" and self.lab_starts
        except BROKEN:
            crons = []          # the page says that the next run is not known
        if crons:
            time = self._next_start(key, crons)
            machine["next"] = _iso(time and max(time, self.now).date())
            if key == "promotion":
                self.promotion_times = crons
        found = self._read("runs-" + key, self._runs, key)
        if self.workflows.get(file) is False:
            machine.update(result="off", colour="red", next=None)
            self._item("off", "off:" + key, page, key)
            return machine
        if found is None:
            return dict(machine, result="not-known", colour="yellow")
        runs, since, machine["running"] = found
        if key == "lab":
            self.lab = runs
        done = [run for run in runs if run.good is not None]
        last = done[0] if done else None
        machine["last"] = date = _iso(last and last.time.date())
        if self._is_late(key, max([since] + [run.time.date() for run in done])):
            machine.update(result="late", colour="red")
            self._item("late", "late:" + key, page, key, last=date)
        elif not last or last.good:
            machine.update(result="fine" if last else "never", colour="green")
        elif self._issues_of(key):
            machine["result"] = "asked"     # its colour is the one of what it asks
        elif _on_purpose(last):
            machine.update(result="on-purpose", colour="green")
        else:
            machine.update(result="failed", colour="red")
            data, kind, tests = {"last": date}, "run-failed", None
            if key == "build":
                kind, tests = "main-failed", self._optional(self._failed_jobs, last)
            if key == "vm-weekly":
                latest, kind = self._latest(), "weekly-failed"
                data.update(before=not latest or last.time < latest["time"],
                            version=latest and latest["tag"])
            if key != "lab":        # _lab() has the ones of the lab
                # without the list of issues nobody knows whether it asked something
                self._item(kind, "failed:" + key, _run_page(last), key, tests, **data,
                           asked=None if self.issues is None else False)
        if runs and runs[0].good is None:
            machine["unfinished"] = _iso(runs[0].time.date())
            machine["colour"] = max(machine["colour"] or "green", "yellow", key=COLOURS.index)
            self._item("no-result", "no-result:" + key, _run_page(runs[0]), key,
                       last=machine["unfinished"])
        return machine

    # --- the lab ---
    def _tested(self, run):
        """The version that a run of the lab tested, or None: not known, or not
        the published files, or broken on purpose."""
        if not run.test or run.test["fault"] or run.test["graph"]:
            return None
        if run.test["version"] != "latest":
            return run.test["version"]
        # a test without a version is one of a system image (lab.yaml)
        image = self._latest() and self._image_of(self._latest()["tag"])
        release = next((each for each in self.releases or [] if each["tag"] == image), None)
        return image if release and run.test["scenario"] != "sync" \
            and run.time >= release["time"] else None

    def _lab_of(self, tag, kind):
        """What the tests in the lab say of a published release: passed, failed,
        running, or None: nothing. ``kind`` says which test it needs, and the
        newest of each counts."""
        release = next((each for each in self.releases if each["tag"] == tag), None)
        if release is None:
            return None
        newest = {}
        for run in self.lab:
            if run.good is not None and self._tested(run) == tag and run.time >= release["time"]:
                newest.setdefault(_which(run), run)
        if not all(run.good for run in newest.values()):
            return "failed"
        needed = LAB_TEST.get(kind)
        if any(self._tested(run) == tag and run.test["scenario"] == needed
               for run in self.lab_now):
            return "running"
        return "passed" if (needed, "calico", False) in newest else None    # each release needs that one

    def _failed_in_the_lab(self, tag):
        """The newest test of a release that failed, and was not good since."""
        newest = {}
        for run in self.lab:
            if run.good is not None and self._tested(run) == tag:
                newest.setdefault(_which(run), run)
        return next((run for run in newest.values() if not run.good), None)

    def _lab(self):
        """The items of the tests in the lab: of the release that users have, and
        of the last test. The next release has its own item."""
        latest, machine, found, told = self._latest(), self._machine_of("lab"), [], []
        # what users have: that release, and the one that its system image is from
        users = (latest["tag"], self._image_of(latest["tag"])) if latest else ()
        for tag in dict.fromkeys(filter(None, users)):
            failed = self._failed_in_the_lab(tag)
            if failed:
                told.append(failed)
                found.append(self._item(
                    "lab-release", "failed:lab:" + tag, _run_page(failed), "lab", version=tag,
                    newest=latest["tag"] if tag != latest["tag"] else None,
                    last=_iso(failed.time.date())))
        last = next((run for run in self.lab if run.good is not None and not _on_purpose(run)),
                    None)
        stopped = [item for item in self._of("stopped") if item["data"]["why"] == "lab"]
        if last and not last.good and last not in told:
            version = self._tested(last)
            if stopped and version == stopped[0]["data"]["version"]:
                found += stopped        # one failure, told once
            else:
                kind = "lab-other" if version and versions.release_key(version) else "lab-failed"
                if self.lab_said and version == self.candidate["version"]:
                    kind = "lab-extra"      # the promotion knows which test counts
                found.append(self._item(kind, "failed:lab", _run_page(last), "lab",
                                        version=version, last=_iso(last.time.date())))
        if found:
            colours = [item["colour"] for item in found]
            if machine["result"] != "failed":       # an older one failed
                colours.append(machine["colour"])
            machine["colour"] = max(colours, key=COLOURS.index)

    # --- the updates ---
    def _updates(self):
        holds = self._read("holds", self._holds) or []
        found = self._read("upstream", lambda: bump.decide(self.facts, "upstream.json"))
        self.updates_known = found is not None
        self.unknown = {error["name"] for error in found["errors"]} if found else set()
        self.offered = set()        # what a run of the bot would take now
        self.system = []            # the updates of the system image
        if found is None:
            return
        rows = []       # (kind, the update of bumps.py, what this kind adds)
        for group in found["inLine"]:
            self.offered |= {update["name"] for update in group["updates"]}
            if any(update["byHand"] for update in group["updates"]):
                kind = "by-hand"
            elif group["track"] == "cluster":
                kind = "needs-lab" if group["lab"] else "next-update"
            else:
                self.system += group["updates"]
                continue
            rows += [(kind, update, {"next": self._machine_of("cluster")["next"]})
                     for update in group["updates"]]
        for update in found["outOfLine"]:
            rows.append(self._out_of_line(update, decision(update, holds, self.today)))
        for update in found["notYet"]:
            counts = _iso(_counts_from(update["released"]))
            if update["group"] is None:
                rows.append(("asks-soon", update, {"counts": counts}))
            elif update["why"] == bumps.TOO_YOUNG:
                rows.append(("too-new", update, {"counts": counts}))
            else:
                names = update["why"].removeprefix("moves with ").split(", ")
                rows.append(("together", update, {"with": names}))
        self._add_updates(rows)

    def _holds(self):
        return load_holds(self.facts.repo_path(HOLDS), {entry.name for entry in self.policy})

    def _out_of_line(self, update, state):
        if state.held:
            soon = (state.hold.expires - self.today).days <= HOLD_ENDS_DAYS
            return ("hold-ends" if soon else "on-hold", update,
                    {"since": update["since"][:10], "until": _iso(state.hold.expires),
                     "reason": state.hold.public})
        return "decision", update, {
            "since": update["since"][:10], "overdue": state.red, "redFrom": _iso(state.red_from),
            "ended": _iso(state.hold and state.hold.expires),
            "why": sorted({WHY[why] for why in update["why"] if why in WHY}, key=list(
                WHY.values()).index)}

    def _add_updates(self, rows):
        """One item for all that is the same to a person: a component has more
        than one newer line, and older versions on the way to the pinned one."""
        same = {}
        for kind, update, more in rows:
            key = (kind, update["name"], more.get("until"), more.get("reason"))
            same.setdefault(key, []).append((update, more))
        for (kind, name, _, _), found in same.items():
            found.sort(key=lambda each: (any(".upgradePath[" in pin["pin"]
                                             for pin in each[0]["pins"]),
                                         [-part for part in bumps.parse(each[0]["to"])]))
            (update, data), others = found[0], found[1:]
            data.update(name=name, released=update["released"][:10], app=update.get("app"),
                        package=name in self.packages,
                        also=[each["to"] for each, _ in others
                              if each["from"] == update["from"]], **{
                                  "from": update["from"], "to": update["to"]})
            link = None
            if "since" in data:
                # ``released`` is the date of the version that is named, and
                # ``since`` the one that counts for the 14 days
                data["first"] = data["since"] if data["since"] != data["released"] else None
                data["since"] = min([data["since"]] + [more["since"] for _, more in others])
            if kind == "decision":
                data["redFrom"] = min([data["redFrom"]] + [more["redFrom"] for _, more in others])
                data["overdue"] = data["overdue"] or any(more["overdue"] for _, more in others)
                data["news"] = self.links.safe(update["notes"])
                link = "%s/blob/main/%s" % (site.OURS, HOLDS)
            elif kind == "by-hand":
                link = "%s/blob/main/%s" % (site.OURS, POLICY)
            elif kind in ("on-hold", "hold-ends"):
                link = "%s/blob/main/%s" % (site.OURS, HOLDS)
            # with the version: a choice, or a text, is about this one alone
            self._item(kind, "update:%s:%s" % (name, update["to"]), link, **data)

    # --- on main, and in no release ---
    def _waits_for_a_release(self):
        """{track: [(what _changes gives, since when)]} of the updates that are
        on main and in no release. A release that is on its way has them, but a
        cluster patch has no system image."""
        found, latest = {"cluster": [], "node": []}, self._latest()
        if latest is None or "graph" in self.missing or not self.policy:
            return found        # it is said already that this is not known
        return self._read("merged", self._found_waiting, latest["tag"]) or found

    def _found_waiting(self, latest):
        newer = self._newer()
        images = [tag for tag in newer if self.graph.get(tag, (None,))[0] in ("minor", "node")]
        tags = {"cluster": (newer or [latest])[-1],
                "node": images[-1] if images else self._image_of(latest)}
        if tags["node"] is None:
            raise FactError("nobody knows which system image %s has" % latest)
        pins, found, before = self._pins_of(self.facts.repo), {}, None
        for track, tag in tags.items():
            released, found[track] = self._pins(tag), []
            for entry in self.policy:
                name, new = entry.name, pins.get(entry.name)
                old = released.get(name)
                if entry.track != track or new in (None, old):
                    continue
                if before is None:
                    before = self._merges()
                since = None
                for time, then in before:       # the newest first
                    if then.get(name) == old:
                        break
                    since = time
                else:
                    if old and bumps.parse(new) < bumps.parse(old):
                        continue        # main never had it: a release was made elsewhere
                if since is None:
                    raise FactError("nobody knows since when main has %s %s" % (name, new))
                found[track].append(({"name": name, "from": old, "to": new,
                                      "package": name in self.packages}, _iso(since.date())))
            found[track].sort(key=lambda each: each[0]["name"])
        return found

    def _merges(self):
        """[(time, the pins that main had then)] of its changes, the newest
        first."""
        return [(read_time(time), self._pins_of(
            os.path.join(self.facts.directory, "merged", str(at))))
                for at, time in enumerate(self.facts.json("merged.json"))]

    def _merged(self):
        """One item for all the updates but the ones of the system image."""
        waiting = self.waiting["cluster"]
        if not waiting:
            return
        since = min(day for _, day in waiting)
        asks = datetime.date.fromisoformat(since) + datetime.timedelta(days=MERGED_DAYS)
        self._item("merged-long" if asks <= self.today else "merged", "merged", STEPS_OF["cluster"],
                   changes=[change for change, _ in waiting], since=since, asks=_iso(asks),
                   minor=self._ships_in_a_minor())

    def _ships_in_a_minor(self):
        """The next minor, when main has the content of one that was given up: no patch
        brings the merged updates then. None otherwise."""
        newest = max(self.listed, key=versions.release_key, default=None)
        latest = versions.release_key(self._latest()["tag"])
        if newest and versions.release_key(newest) > latest \
                and candidates.of_given_up_minor(newest, self.listed):
            return candidates.minor_after(newest)
        return None

    # --- the system image ---
    def _system_updates(self):
        """The updates for the image that users have. When main has some of them
        already, nothing is newer there."""
        ready = {change["name"] for change, _ in self.waiting["node"]}
        if not ready:
            return self.system
        root = os.path.join(self.facts.directory, "tags", self._image_of(self._latest()["tag"]))
        found = bumps.decide(
            [entry for entry in self.policy if entry.track == "node"],
            load_pinned(lambda path: os.path.join(root, path)),
            self.facts.json("upstream.json")["sources"], self.today)
        # these are not newer than what users have only when nobody could tell
        return [update for group in found["inLine"] for update in group["updates"]
                if update["name"] in ready] + [
                    update for update in self.system if update["name"] not in ready]

    def _system(self):
        """One item for all that the next system release brings: its updates, and
        the security problems that the weekly check knows and calls high."""
        checked = self._read("advisories", self._advisories) or {}
        high, updates = checked.get("high", {}), {}
        found = self._optional(self._system_updates)
        found = self.system if found is None else found
        for update in found:            # a component can be in more than one place
            known = updates.get(update["name"])
            if known is None or bumps.parse(update["to"]) > bumps.parse(known["to"]):
                updates[update["name"]] = {key: update[key] for key in ("name", "from", "to")}
        waiting = self.waiting["node"]
        ready = [{"name": change["name"], "to": change["to"]} for change, _ in waiting]
        if checked.get("later"):
            self._item("security-later", "security-later", checked["run"],
                       version=checked["later"], next=self._machine_of("watch")["next"])
        if checked.get("unsure"):
            self._item("security-unsure", "security-unsure", checked["run"],
                       entries=checked["unsure"], count=len(checked["unsure"]),
                       checked=checked["day"], steps=self.links.safe(ACKNOWLEDGE))
        if checked.get("parts"):
            self._item("security-part", "security-part", checked["run"], parts=checked["parts"],
                       names=sorted({part["name"] for part in checked["parts"]}),
                       count=len(checked["parts"]), checked=checked["day"],
                       steps=self.links.safe(ACKNOWLEDGE))
        if not updates and not high and not ready:
            return
        node = self._machine_of("node")
        # the track prepares the release only while its switch is on
        by_itself = node["result"] not in ("not-built", "off") and self._optional(
            load_node_track, self.facts.repo_path(POLICY)) is True
        since = min((update["since"][:10] for update in found), default=None)
        since_ready = min((day for _, day in waiting), default=None)
        days, kind = [None, None], "system"
        if not by_itself:
            days = [day and datetime.date.fromisoformat(day) + datetime.timedelta(days=limit)
                    for day, limit in ((since, SYSTEM_DAYS), (since_ready, MERGED_DAYS))]
        asks = min(filter(None, days), default=None)
        if high or (asks and (ready or (asks - self.today).days <= SYSTEM_SOON_DAYS)):
            kind = "system-soon"
        if asks and asks <= self.today:
            kind = "system-due"
        run = checked["run"] if high else None
        due = kind == "system-due"      # then the steps come first
        self._item(kind, "system", run if run and not due else None if by_itself else STEPS_OF_ANY,
                   updates=[updates[name] for name in sorted(updates)], since=since,
                   # the oldest one, when its days are over
                   skipped=since if days[0] and days[0] <= self.today else None,
                   ready=ready, sinceReady=since_ready, asks=_iso(asks), high=high,
                   checked=checked["day"] if high else None, check=run if due else None,
                   steps=self.links.safe(ACKNOWLEDGE) if high else None,
                   byItself=by_itself, next=node["next"] if by_itself else None)

    def _advisories(self):
        """What the last weekly check says of the system image that users have now:
        {high: {name: how many}, unsure, later, day, run, parts}. unsure: [{name,
        title, link}] of the entries that name no version. later: that image, when
        the check looked at another one. parts: [{name, from, to, link}] of the
        components in the release manifest; to is the version with the fix."""
        doc, latest = self.facts.json("advisories.json"), self._latest()
        if latest is None or "graph" in self.missing:
            return {}           # the same
        image = self._image_of(latest["tag"])
        run = "%s/actions/runs/%d" % (site.OURS, int(doc["run"]))
        looked_at = {match["release"] for match in map(LOOKED_AT.match, doc["lines"]) if match}
        if not image or not looked_at:
            raise FactError("nobody knows what the weekly check looked at")
        parts = {entry.name for entry in self.policy if entry.track == "cluster"}
        found = {"high": {}, "unsure": [], "parts": [], "later": None if image in looked_at else image,
                 "day": datetime.date.fromisoformat(doc["day"]).isoformat(), "run": run}
        for match in filter(None, map(ADVISORY.match, doc["lines"])):
            if match["acknowledged"]:
                continue
            if match["name"] in parts and self._still_has(match):
                found["parts"].append({"name": match["name"], "from": match["version"],
                                       "to": match["fixed"],
                                       "link": self.links.safe(match["link"]) or run})
            elif match["name"] not in ("the kernel", "Kubernetes") or match["release"] != image:
                continue
            elif match["maybe"]:
                found["unsure"].append({"name": match["name"],
                                        "title": match["title"] or match["id"],
                                        "link": self.links.safe(match["link"]) or run})
            else:
                found["high"][match["name"]] = found["high"].get(match["name"], 0) + 1
        return found

    def _still_has(self, match):
        """Whether the release that users have now can have the problem of an
        ADVISORY line about a component: its version is not the one with the fix or
        a later one, or nobody can compare them."""
        then, now = ((self._optional(self._pins, tag) or {}).get(match["name"])
                     for tag in (match["release"], self._latest()["tag"]))
        then, now, said, fixed = map(bumps.parse, (then, now, match["version"], match["fixed"]))
        # the pin can be the number of a chart, and the line has the application's
        return None in (then, now, fixed) or then != said or now < fixed

    # --- the pull request of the bot ---
    def _pull(self):
        for pull in self.pulls or []:
            kind, why = self._pull_kind(pull)
            link = "%s/pull/%d" % (site.OURS, pull["number"])
            item = self._item(kind, "pull:%d" % pull["number"], link, tests=pull["tests"],
                              what=pull["title"], why=why, stops=pull["stops"],
                              release=self._on_its_way() if kind == "pull-waits" else None,
                              next=self._machine_of("cluster")["next"])
            if kind == "pull":
                item["choices"]["accept"] = link

    def _pull_kind(self, pull):
        """(kind, why). Green only while something happens: its checks run, or
        are about to start, or the run of the bot that merges it lasts."""
        required = {test["result"] for test in pull["tests"] if test["name"] in REQUIRED}
        if any(test["result"] == "failed" for test in pull["tests"]):
            return "pull-failed", None
        if pull["stops"]:
            return "pull-held", None
        if pull["conflict"]:
            return "pull-stuck", "conflict"
        if required == {"passed"}:
            if not self._optional(self._bot_merges):
                return "pull", None
            if self._machine_of("cluster")["running"] \
                    and self._hours_since(pull["ended"]) < MERGE_HOURS:
                return "pull-runs", "merges"
            return ("pull-waits", None) if self._on_its_way() else ("pull-stuck", "open")
        limit = CHECKS_START_HOURS if "not-run" in required else CHECKS_HOURS
        if required <= {"passed", "running", "not-run"} \
                and self._hours_since(pull["committed"]) < limit:
            return "pull-runs", "testing"
        return "pull-stuck", "tests"

    def _on_its_way(self):
        """The newest release that users do not have yet, or None. The bot merges
        nothing while there is one (in_flight.py)."""
        found = self._optional(self._newer)
        return found[-1] if found else None

    def _bot_merges(self):
        """Whether the bot merges by itself: the switch of k4all#256."""
        return load_auto_merge(self.facts.repo_path(POLICY))

    def _pulls(self):
        pulls = self.facts.json("pulls.json")
        if not isinstance(pulls, list):
            raise FactError("not a list")
        found = []
        for pull in pulls:
            newest = {}
            for check in sorted(pull["checks"], key=lambda check: check["id"]):
                # another program can use the name of a check
                if check["name"] not in REQUIRED or check["app"] == ACTIONS:
                    newest[check["name"]] = check
            names = list(REQUIRED) + [name for name in newest if name not in REQUIRED]
            tests = [{"name": _name(name), "from": None,
                      "result": _check(newest[name]) if name in newest else "not-run"}
                     for name in names]
            if UNIT_TESTS not in newest and any(
                    BEFORE_IT.match(name) and check["app"] == ACTIONS for name, check in newest.items()):
                tests[REQUIRED.index(UNIT_TESTS)]["result"] = "running"
            held = {"label": any(label.lower() == HOLD for label in pull["labels"]),
                    "draft": pull["draft"] is not False,
                    "changes": pull["changesAsked"] is not False}
            ends = [str(newest[name]["completed"]) for name in REQUIRED if name in newest]
            found.append({"number": int(pull["number"]), "tests": tests,
                          "title": str(pull["title"]).removeprefix("chore(pins): "),
                          "stops": [why for why, there in held.items() if there],
                          "conflict": pull["state"] == "dirty", "committed": pull["committed"],
                          "ended": max(ends, default=None)})
        return found

    # --- the next release ---
    def _build(self, tag):
        """What the build of a tag left, or None."""
        return self._optional(self._checked_build, tag)

    def _checked_build(self, tag):
        build = self.facts.json("builds/%s.json" % tag)
        return dict(build, id=int(build["id"]), started=read_time(build["started"]), jobs=[
            {"name": str(job["name"]), "status": job["status"], "conclusion": job["conclusion"]}
            for job in build["jobs"]])

    def _tests(self, tag):
        """[{name, from, result}] of a release's tests, or None: not known. One
        that its kind needs and that did not run is in it."""
        build = self._build(tag)
        if build is None:
            return None
        found = []
        for name, pattern in TESTS:
            rows = []
            for job in build["jobs"]:
                match = re.match(pattern, job["name"])
                if match:
                    done = job["status"] == "completed"
                    rows.append({"name": name, "from": match.groupdict().get("from"),
                                 "result": _result(job["conclusion"] if done else None)})
            # skipped is what a release of another kind has
            rows = [row for row in rows if row["result"] != "not-needed"]
            if not rows and name in EXPECTED.get(self.graph.get(tag, (None,))[0], ()):
                by_hand = versions.release_key(tag) < versions.release_key(VM_TESTS_FROM)
                runs = name == "code" and build["status"] != "completed" \
                    and any(BEFORE_IT.match(job["name"]) for job in build["jobs"])
                rows = [{"name": name, "from": None, "result":
                         "running" if runs else "not-known" if by_hand else "not-run"}]
            found += rows
        for name in PUBLISHED:
            results = {_result(job["conclusion"] if job["status"] == "completed" else None)
                       for job in build["jobs"] if job["name"].split(" / ")[0] == name}
            worst = next((result for result in ("failed", "not-known", "running", "passed")
                          if result in results), None)
            if worst:
                found.append({"name": name, "from": None, "result": worst})
        return found

    def _candidate(self):
        """The release that is on its way, {"version": None} for none, or None
        when that is not known."""
        if self.releases is None:
            return None
        given = os.path.exists(os.path.join(self.facts.directory, "candidate.json"))
        found = self._read("candidate", self._given_candidate) if given \
            else self._read("tags", self._found_candidate)
        if found is None or found["version"] is None:
            return found
        version, step, stopped = found["version"], found["step"], found["stopped"]
        name, kind = "candidate:" + version, self.graph.get(version, (None,))[0]
        if version in self.listed and self._latest() \
                and candidates.is_minor_after(version, self._latest()["tag"], self.listed):
            kind = "minor"
        works = self._machine_of("promotion")["result"] not in ("not-built", "off")
        run, item, said = found["run"], "candidate-runs", None
        lab = _lab_result(step, stopped, found["lab"])
        if step is None:
            item = "candidate-not-known"
        elif step == "waiting" and not stopped:
            seen = self._lab_of(version, kind)
            if works:
                self.decision = self._optional(self._decided, version)
                said = self.lab_said = self._optional(self._said_of_the_lab, version)
            if said:
                lab = "running" if (seen, said.result) == ("running", "waits") else said.result
            elif seen and (seen == "failed" or lab == "not-known"):
                lab = seen
            elif self.decision == "promote" and lab == "not-known":
                lab = "passed"      # it looked at the result
            step, stopped, item = self._after_its_tests(version, kind, lab, works, given)
            if stopped == "lab":
                failed = self._failed_in_the_lab(version)
                run = said and said.run or (_run_page(failed) if failed else LAB_RUNS)
            elif stopped in HELD:
                run = PROMOTION
        for older in self._overtaken(version):
            self._item("candidate-overtaken", "candidate:" + older, "%s/releases/tag/%s"
                       % (site.OURS, older), version=older, newer=version)
        for later in self._behind(version):
            why = "waits" if not stopped else "minor" if candidates.is_minor(version) \
                and not candidates.is_minor(later) else "stopped"
            self._item("candidate-next", "candidate:" + later, "%s/actions/workflows/build.yaml"
                       % site.OURS, version=later, older=version, why=why,
                       minor=candidates.minor_after(version))
        by_itself = works and kind in ("cluster", "node") \
            and item not in ("candidate-ready", "candidate-person", "candidate-look")
        candidate = {"version": version, "step": step, "stopped": stopped, "byItself": by_itself,
                     "steps": step and _steps(step, stopped, lab, item),
                     "changes": self._changes(version, self._latest()["tag"]),
                     **self._notes(version)}
        stuck, untested = lab == "stuck", said.untested if said else []
        if lab in ("waits", "stuck"):
            lab = "not-run"
        if item == "candidate-lab-again":
            lab = "passed"
        if item == "candidate-not-known":
            self._item(item, name, "%s/releases/tag/%s" % (site.OURS, version), version=version,
                       why="tests" if step is None else "promotion")
            return candidate
        tests = self._tests(version)
        if tests is not None or lab != "not-known":
            tests = (tests or []) + [{"name": "lab", "from": None, "result": lab}]
        data = {"version": version, "step": step}
        if found.get("refused"):
            data["refused"] = found["refused"]
        steps = STEPS_OF.get(kind, STEPS_OF_ANY)
        if stopped:
            self._item("stopped", name, self.links.safe(run)
                       or site.OURS + "/actions/workflows/build.yaml", tests=tests, why=stopped,
                       **data)
        elif item == "candidate-lab-again":
            self._item(item, name, said.run or LAB_RUNS, tests=tests, untested=untested, **data)
        elif item in ("candidate-runs", "candidate-lab-waits", "candidate-no-lab"):
            # stuck: nobody starts another test in the lab
            self._item(item, name, None if item == "candidate-runs"
                       else said and said.run or LAB_RUNS,
                       tests=tests, version=version, step="lab-waits" if step == "lab"
                       and lab != "running" else step, since=self._published(version), stuck=stuck,
                       untested=untested,
                       next=self._promoted_on(version) if by_itself else None)
        elif item == "candidate-early":
            self._item(item, name, "%s/releases/tag/%s" % (site.OURS, version), tests=tests,
                       later=self._promoted_on(version), **data)
        elif item == "candidate-lab":
            # somebody may have tested it, with a run that this page cannot read
            self._item(item, name, LAB_RUNS, tests=tests, steps=self.links.safe(steps), **data)
        elif item == "candidate-person":
            self._item(item, name, PROMOTION, tests=tests, since=self._published(version),
                       untested=untested, command=said.command, **data)
        elif item == "candidate-look":
            self._item(item, name, PROMOTION, tests=tests, since=self._published(version),
                       **self._what_to_look_at(version), **data)
        elif item in ("candidate-big", "candidate-rejected", "candidate-no-review"):
            asked = self._optional(self._promotion)
            asked = asked and asked.approval.get("state") in ("waiting", "rejected") \
                and asked.approval or {}
            # a rejected one leads to where a new one is made
            self._item(item, name, item == "candidate-big" and self.links.safe(asked.get("run")) or (
                STEPS_OF_APPROVAL if item == "candidate-no-review" else APPROVAL),
                tests=tests, since=asked.get("since"), **data)
        else:
            self._item(item, name, steps, tests=tests, lab=lab, **data)
        return candidate

    def _what_to_look_at(self, version):
        """The releases before ``version`` that were withdrawn, when that is why a person looks at
        it, and the command that promotes it."""
        look = self._optional(self._promotion).look
        back = look.get("takenBack")
        if not back:
            return {"why": "branch"}        # the issue of the promotion has the points and the command
        command = COMMAND.fullmatch(str(look.get("command")))
        return {"why": "withdrawn", "withdrawn": [tag for tag in back if versions.release_key(tag)],
                "command": command.group() if command and command["version"] == version else None}

    def _published(self, tag):
        return next((each["date"] for each in self.releases if each["tag"] == tag), None)

    def _overtaken(self, version):
        """The releases that users never got, and that ``version`` comes after."""
        return [tag for tag in self._optional(self._newer) or []
                if tag != version and self._published(tag)
                and versions.release_key(tag) < versions.release_key(version)]

    def _behind(self, version):
        """The tags whose build does not go on before ``version`` is Latest."""
        return [tag for tag in self._optional(self._newer) or []
                if versions.release_key(tag) > versions.release_key(version)]

    def _waits_for_the_lab(self, version, stuck):
        """The kind of a release that waits for its test in the lab, or has it
        now, when that starts by itself: how long ago it was published counts.
        It is not green when a person has to test it too."""
        time = next((each["time"] for each in self.releases if each["tag"] == version), None)
        hours = (self.now - time).total_seconds() / 3600 if time else float("inf")
        if stuck or hours >= LAB_WAITS_LONG:
            return "candidate-no-lab"
        return "candidate-lab-waits" if hours >= LAB_WAITS \
            or (self.lab_said and self.lab_said.untested) else "candidate-runs"

    def _promoted_on(self, version):
        """The first day of the promotion with a time at which ``version`` is a day old,
        or None."""
        following = self._machine_of("promotion")["next"]
        time = next((each["time"] for each in self.releases if each["tag"] == version), None)
        old_enough = time and _first_time(self.promotion_times, time + datetime.timedelta(
            hours=PROMOTION_AGE, microseconds=-1))
        return max(following, _iso(old_enough.date())) if following and old_enough else following

    def _is_early(self, version):
        """Whether the promotion of the next Thursday does not take it because it
        is not a day old then."""
        return self._promoted_on(version) != self._machine_of("promotion")["next"]

    def _after_its_tests(self, version, kind, lab, works, given):
        """(step, stopped, kind of item) of a release whose build is green. It is
        green only when the lab tested it, or did not need to, and the promotion
        takes it. ``given``: candidate.json says so."""
        if lab == "failed":
            return "lab", "lab", "stopped"
        if self.decision == "refuse":
            return "waiting", self._held(version), "stopped"
        if self.decision == "rejected":
            return "waiting", None, "candidate-rejected"    # whatever its results do now
        if self.lab_said and self.lab_said.again:
            return "lab", None, "candidate-lab-again"   # that one ends by itself
        if lab not in ("passed", "not-needed"):
            if self.lab_starts:
                return "lab", None, self._waits_for_the_lab(version, lab == "stuck")
            return "lab", None, "candidate-runs" if lab == "running" else "candidate-lab"
        if self.lab_said and self.lab_said.person:
            return "waiting", None, "candidate-person"      # a minor too
        if self.decision == "look":
            return "waiting", None, "candidate-look"
        if not works or self.decision == "lab":
            return "waiting", None, "candidate-ready"
        if kind is None:
            return "waiting", None, "candidate-not-known"
        if kind == "minor":
            return "waiting", None, "candidate-no-review" if self.decision == "not-set-up" \
                else "candidate-big"
        if self.decision == "promote":
            return "waiting", None, "candidate-runs"
        if self.decision == "nothing" and self._is_early(version):
            return "waiting", None, "candidate-early"
        if self._issues_of("promotion"):
            return "waiting", self._held(version), "stopped"
        if given and self.decision is None:
            return "waiting", None, "candidate-runs"
        return "waiting", None, "candidate-not-known"

    def _held(self, version):
        """Which of HELD it is: the restore test only when nothing else is missing or red."""
        found = self._optional(self._promotion)
        others = _not_of_the_lab(found.red) if found and found.version == version else []
        told = [RESTORE.match(reason) for reason in others]
        if not told or not all(told):
            return "held"
        return "restore-missing" if all(each["missing"] for each in told) else "restore-failed"

    def _decided(self, version):
        """What the promotion does with ``version`` on its next day: promote;
        nothing, as it was published less than 24 hours before, or is a minor;
        refuse; or lab: only the result of the lab is missing. rejected: and no
        check is red. not-set-up: everything else is green (approval.py). look: a person
        looks at it first, and no check is red."""
        found = self._promotion()
        action, about, red = found[:3]
        if about is None and red:
            return "refuse"     # more than one waits, and it takes none
        if about != version:
            raise FactError("no decision about %s" % version)
        asked = found.approval.get("state")
        if asked == "not-set-up" or asked == "rejected" and not red:
            return asked
        if found.look and not red:
            return "look"
        if action != "stay":
            return action
        # the lab is all that it waits for, only when no other check is missing or red
        others = _not_of_the_lab(red)
        if others and all(reason_kind(reason)[0] == "unchecked" for reason in others):
            raise FactError(others[0])
        return "lab" if red and not others else "refuse"

    def _said_of_the_lab(self, version):
        """The Said of the promotion about ``version``. FactError when it does
        not say it."""
        found = self._promotion()
        if not isinstance(found.lab, dict) or found.version != version:
            raise FactError("it does not say it")
        said, needed = LAB_STATES[found.lab["state"]], found.lab.get("needsPerson") is not False
        why = str(found.lab.get("why"))
        # The second one of a test, or the test of the other network?
        others = [one for one in found.lab.get("tests") or [] if one["state"] in ("waiting", "running")][1:]
        command = COMMAND.search(why)
        return Said("stuck" if said == "waits" and needed else said,
                    self.links.safe(found.lab.get("run")),
                    [name for name in found.lab.get("untested") or [] if PART.fullmatch(name)],
                    said in ("passed", "not-needed") and needed,
                    command.group() if command and command["version"] == version else None,
                    said in ("waits", "running") and not others and bool(AGAIN.match(why)))

    def _promotion(self):
        """The Decision of promotion.json; red is without the reasons for
        ``changed``."""
        doc = self.facts.json("promotion.json")
        if doc["action"] not in ("promote", "stay", "nothing") or not isinstance(doc["red"], list):
            raise FactError("no decision")
        red = [reason for reason in doc["red"] if reason_kind(reason)[0] not in USERS_READ]
        changed = {reason_kind(reason)[0] for reason in doc["red"]}.intersection(USERS_READ)
        return Decision(doc["action"], doc["version"], red, doc.get("lab"),
                        changed, doc.get("approval") or {}, doc.get("look"))

    def _users_files(self):
        """Whether the files that users read are the ones that were tested, and their graph is
        the one of the Latest release: the promotion compares them whenever it promotes
        nothing (k4all#254). read_known: the kinds of USERS_READ that it could look at."""
        self.read_known = ()
        if self._machine_of("promotion")["result"] in ("not-built", "off"):
            return
        found = self._optional(self._promotion)
        if found is not None:
            blind = self.facts.json("promotion.json").get("unseen")
            self.read_known = USERS_READ[:1] if blind else USERS_READ
        # one of these says so
        told = self._of("stopped", "candidate-not-known", "candidate-lab", "candidate-ready",
                        "candidate-person", "candidate-look", "candidate-big", "candidate-rejected",
                        "candidate-no-review")
        if not told and (found is None or _not_of_the_lab(found.red)):
            self.missing.append("promotion")
        for kind in sorted(found.changed) if found else ():
            self._item(kind, kind, STEPS_OF_PROMOTION)

    def _given_candidate(self):
        """candidate.json, checked."""
        doc = self.facts.json("candidate.json")
        version = doc["version"]
        if version is None or (self._latest()["key"] >= (versions.release_key(version) or ())):
            if version is not None and versions.release_key(version) is None:
                raise FactError("%r is no release" % version)
            return {"version": None}
        if doc["step"] not in AT:
            raise FactError("no such step")
        stopped, lab = doc.get("stopped"), doc.get("lab")
        if stopped is not None and stopped not in list(STOPPED):
            stopped = "unknown"
        return {"version": version, "step": doc["step"],
                "stopped": stopped,
                "lab": lab if isinstance(lab, bool) else None, "run": doc.get("run")}

    def _newer(self):
        """The final versions above Latest that nobody gave up, the newest last."""
        tags, latest = self.facts.json("tags.json"), self._latest()
        if not isinstance(tags, list) or latest["tag"] not in tags:
            raise FactError("not the tags of this repository")
        return candidates.on_its_way(
            latest["tag"], {*tags, *(each["tag"] for each in self.releases)}, self.listed)

    def _found_candidate(self):
        """What the tags and the builds say, while nothing writes candidate.json:
        the newest one that is published, or the oldest tag when none is. The build
        of a tag does not go on while a release before it is on its way (k4all#255)."""
        newer = self._newer()
        if not newer:
            return {"version": None}
        version = ([tag for tag in newer if self._published(tag)] or newer[:1])[-1]
        build, found = self._build(version), {"version": version, "step": None, "stopped": None,
                                              "lab": None, "run": None}
        if build is None:
            return found
        found["run"] = "%s/actions/runs/%d" % (site.OURS, build["id"])
        failed = [job["name"] for job in build["jobs"] if _result(job["conclusion"]) == "failed"]
        if build.get("status") != "completed":
            testing = any(job["name"].startswith("vm-") for job in build["jobs"])
            slow = self.now - build["started"] > datetime.timedelta(hours=BUILD_HOURS)
            return dict(found, step="testing" if testing else "building",
                        stopped="slow" if slow else None)
        if build.get("conclusion") == "success":
            published = any(each["tag"] == version for each in self.releases)
            return dict(found, step="waiting", stopped=None if published else "publish")
        if any(name.split(" / ")[0] in PUBLISHED for name in failed):
            refused = self._refused(version, failed)
            return dict(found, step="waiting", refused=refused,
                        stopped="refused-download" if refused else "published-tests")
        if any(re.match(r"vm-|test\b", name) for name in failed):
            return dict(found, step="testing", stopped="tests")
        if any(name.startswith("release") and name != "release-pins" for name in failed):
            return dict(found, step="waiting", stopped="publish")
        return dict(found, step="building", stopped="build")

    def _refused(self, version, failed):
        """What refused a download, when that is all that made the jobs ``failed`` red;
        else None."""
        decision = self._optional(self._promotion)
        if decision is None or decision.version != version:
            return None
        told = {found["check"]: found["what"] for found in map(REFUSED.match, decision.red)
                if found}
        jobs = {name.split(" / ")[0] for name in failed if name != "check-results"}
        checks = {job.removeprefix("published-") for job in jobs}
        # `vm-sync` is the test before the publishing: no reason is about it
        if not jobs <= set(PUBLISHED) or not checks <= set(told):
            return None
        return ", ".join(sorted({told[check] for check in checks}))

    # --- the issues of the tracks ---
    def _questions(self):
        """The items of the issues, the ones of what could not be read, and the
        colours of the machines that ask."""
        asks, unread = {}, {}
        for machine in self.machines:
            for issue in self._issues_of(machine["key"]):
                asks.setdefault(machine["key"], []).append(
                    self._question(machine, issue, unread))
        self._not_known(unread)
        for machine in self.machines:
            if machine["result"] == "asked":
                items = [item for about in asks[machine["key"]] for item in about]
                machine["colour"] = max((item["colour"] for item in items), key=COLOURS.index,
                                        default="red")
                if items and all(item["kind"] == "answered" for item in items):
                    machine["result"] = "answered"

    def _question(self, machine, issue, unread):
        """What an issue is about: its items. It is as old as the last run of its
        track, so what was done since is not asked again: the page looks at the
        thing itself, where it can."""
        link, key = "%s/issues/%d" % (site.OURS, issue["number"]), machine["key"]
        name = "issue:%d:" % issue["number"]
        reasons = re.findall(r"^- (.*\S)", issue["body"], re.M)
        about, counts, updates, gone = [], {}, [], 0
        for reason in reasons:
            kind, found = reason_kind(reason)
            if kind == "end-of-life":
                over = datetime.date.fromisoformat(found["end"]) < self.today
                about.append(self._item(kind + "-over" if over else kind,
                                        name + found["product"].lower(), link, key, **found))
                continue
            if kind == "unchecked" and found["name"] in self.unknown:
                # not known here either, so it lasts since that run
                self._remember(unread, "update:" + found["name"], machine, link, about)
                continue
            names = MOVE.findall(reason.partition(" is left to a human")[0])
            items = self._still(kind, found, names, link, key)
            if items is None:
                kind = {"decision": "decisions", "by-hand": "by-hands", "late": "asked"}.get(
                    kind, kind)
                kind = "asked" if kind not in KINDS else kind
                counts[kind] = counts.get(kind, 0) + 1
                updates += names if kind == "refused" else []
            elif items:
                about += items
            else:
                gone += 1
        if not reasons:
            counts["asked"] = 0
        for kind, count in counts.items():
            more = {"names": updates} if kind == "refused" else {}
            about.append(self._item(kind, name + kind, link, key, count=count, **more))
        if "refused" in counts:
            # the bot does not take these: no line may say that it does
            self.items = [item for item in self.items if not (
                item["kind"] in ("next-update", "needs-lab") and item["data"]["name"] in updates)]
        if gone and not about:
            about.append(self._item("answered", name + "answered", link, key, count=gone,
                                    last=machine["last"], next=machine["next"]))
        return about

    def _remember(self, unread, what, machine, link, about):
        since = self._optional(lambda: read_time(machine["last"] + "T00:00:00Z"))
        unread[what] = (since, link, about)

    def _still(self, kind, found, names, link, key):
        """The items that a reason of an issue is about; [] when it is done, and
        None when nothing here can tell."""
        if kind in USERS_READ:
            items = self._of(kind)
            for item in items:
                item["link"] = link
            return items if items or kind in self.read_known else None
        if key == "promotion":
            if self.decision == "promote":
                return []
            held = [item for item in self._of("stopped") if item["data"]["why"] in HELD]
            for item in held:
                item["link"] = link
            if held:
                return held
        if kind in ("waits-for-lab", "approval", "look"):
            return self._about_release(found["version"])
        if kind == "for-a-person":
            items = self._about_release(found["version"])
            # the decision is newer than this; without it, only what waits for a
            # person is an answer
            return items if not items or self.lab_said or items[0]["colour"] in ("orange", "red") \
                else None
        if kind == "release-hangs":
            items = self._about_release(found["version"])
            # a green one is no answer to it
            return items if not items or items[0]["colour"] != "green" else None
        if kind == "required-check" and self.pulls is not None:
            return [item for item in self.items if item["id"].startswith("pull:")]
        if kind in ("decision", "by-hand") and self.updates_known \
                and found["name"] not in self.unknown:
            items = [item for item in self._of(kind) if item["data"]["name"] == found["name"]]
            for item in items if kind == "decision" else ():
                item["link"] = link
            return items
        if kind == "unchecked" and found["name"] and self.updates_known:
            return []
        if kind == "refused" and names and self.updates_known \
                and not set(names) & (self.unknown | self.offered):
            return []
        if kind == "own-work" and self.pulls is not None \
                and int(found["number"]) not in [pull["number"] for pull in self.pulls]:
            return []
        if kind == "late" and not any(fact.startswith("runs-") for fact in self.missing):
            return self._of("late", "off")
        return None

    def _about_release(self, version):
        """The items of a release that users do not have yet; [] when they have
        it, or nobody gets it any more. version: None for the one on its way."""
        items = self._of(*CANDIDATE)
        if version:
            items = [item for item in items if item["data"]["version"] == version]
        newer = self._optional(self._newer)
        if items or newer is None:
            return items or None
        return None if version in newer or (newer and not version) else []

    # --- what others add ---
    def _attach(self):
        """The choices of the orange items. They come after the colours, and
        cannot change them. The texts of an AI come later still (ai_texts.py)."""
        choices = self._optional(self.facts.json, "choices.json")
        for item in self.items:
            given = choices.get(item["id"]) if isinstance(choices, dict) else None
            if item["colour"] == "orange" and isinstance(given, dict):
                for name, form in (("accept", ACCEPT), ("later", ANSWER), ("no", ANSWER)):
                    link = self.links.safe(given.get(name))
                    if link and form.fullmatch(link):
                        item["choices"][name] = link
                item["tests"] = self._optional(_checks, given.get("tests")) or item["tests"]

    # --- the last releases ---
    def _pins(self, tag):
        """{name: version} of the policy's components in a release."""
        return self._pins_of(os.path.join(self.facts.directory, "tags", tag))

    def _pins_of(self, root):
        """The same of the repository, or of its files with the pins, in ``root``."""
        components, pins = load_pinned(lambda path: os.path.join(root, path)), {}
        for entry in self.policy:
            try:
                pins[entry.name] = read_pin(components, entry.pins[0])[0]
            except PinError:
                continue        # it was not part of k4all then
        return pins

    def _changes(self, tag, before):
        """[{name, from, to, package}] since the release before, or None: not
        known."""
        new = self._optional(self._pins, tag)
        old = self._optional(self._pins, before) if before else None
        if not new or not old:
            return None
        return [{"name": name, "from": old.get(name), "to": version,
                 "package": name in self.packages}
                for name, version in sorted(new.items(), key=lambda pin: pin[0] != "kubernetes")
                if old.get(name) != version]

    def _notes(self, tag):
        """{summary, highlights} of a release: what it is, or None, and [{group,
        text}] of what it brings (highlights.py)."""
        def read():
            with open(self.facts.repo_path(NOTES % tag), encoding="utf-8") as fh:
                return highlights.read(fh.read(), tag)
        return self._optional(read) or {"summary": None, "highlights": []}

    def _history(self):
        if self.releases is None:
            return None
        # the ones that users got, and the ones that were taken back
        given = [each for each in self.releases if self._withdrawn(each["tag"]) or (
            not each["candidate"] and each["key"] <= self._latest()["key"])]
        rows, first = [], versions.release_key(HISTORY_FROM)
        for at, release in enumerate(given):
            if release["key"] < first:
                break
            tag, build = release["tag"], self._build(release["tag"])
            kind = self.graph.get(tag, (None,))[0]
            before = next((each["tag"] for each in given[at + 1:]
                           if not self._withdrawn(each["tag"])), None)
            tests, lab = self._tests(tag), self._lab_of(tag, kind)
            if tests is not None and lab:
                tests.append({"name": "lab", "from": None, "result": lab})
            rows.append({
                "version": tag, "date": release["date"], "kind": kind,
                "withdrawn": self._withdrawn(tag), **self._notes(tag),
                "changes": self._changes(tag, before), "tests": tests,
                "by": build and ("bot" if build.get("bot") is True else "hand")})
        return rows

    # --- what is on main, and comes after the newest release (k4all#536) ---
    def _in_preparation(self):
        """What the next release of each kind brings, as far as it is known now. It is a
        preview and no check: a fact that is missing here makes no item, and no colour."""
        newest = self._optional(self._newest)
        found = {kind: self._optional(self._waiting_changes, kind, newest)
                 or {"changes": None, "more": 0} for kind in fragments.CLASSES}
        # one that a person prepares does not come by itself, not even while it is too new
        parts = {entry.name for entry in self.policy
                 if entry.track == "cluster" and not entry.by_hand}
        found["cluster"].update(
            merged=self._optional(self._since_release, newest),
            updates=[{"id": item["id"], "kind": item["kind"], "counts": item["data"].get("counts"),
                      **{key: item["data"][key] for key in ("name", "from", "to", "package")}}
                     for item in self._of(*COMES_BY_ITSELF) if item["data"]["name"] in parts]
            if self.updates_known else None,
            unread=sorted(self.unknown & parts), nextRun=self._machine_of("cluster")["next"],
            waits=self._optional(self._cluster_waits))
        return found

    def _cluster_waits(self):
        """{day, for}: what the last plan of the cluster track waits for, [] for nothing."""
        plan = self.facts.json("cluster-waits.json")
        found = {next(kind for kind, words in WAITS if re.match(words, why)) for why in plan["waits"]} \
            if plan["action"] != "stop" else {"finding"}
        return {"day": datetime.date.fromisoformat(plan["day"]).isoformat(), "for": sorted(found)}

    def _newest(self):
        """The highest version that is published and was not stopped, a candidate too."""
        if "graph" in self.missing:
            raise FactError("nobody knows which releases were stopped")
        found = [each["tag"] for each in self.releases if not self._withdrawn(each["tag"])]
        return found[0]         # an IndexError when every one was stopped

    def _waiting_changes(self, kind, newest):
        """{changes, more} of the pull requests of a class on main. A node release and a minor
        delete the fragments that they ship; a cluster patch keeps them, in its tree too."""
        found = self._fragments()
        waiting = [number for number, given in found.items() if given.release_class == kind]
        if kind == "cluster" and waiting:
            if newest is None:
                raise FactError("nobody knows the newest release")
            shipped = self.facts.json("tags/%s/fragments.json" % newest)
            if not isinstance(shipped, list) or not all(isinstance(each, int) for each in shipped):
                raise FactError("not the changes of a release")
            waiting = [number for number in waiting if number not in shipped]
        # these are only counted: a security repair is not named before its release
        named = [number for number in waiting if not found[number].hidden]
        titles = {number: _line(found[number].summary) for number in named if found[number].summary}
        if len(titles) < len(named):
            asked = self.facts.json("titles.json")
            if not isinstance(asked, list):
                raise FactError("not a list")
            titles = {**{int(row["number"]): _change_title(row["title"]) for row in asked}, **titles}
        listed = [{"number": number, "title": titles[number]}
                  for number in sorted(named, reverse=True) if number in titles]
        return {"changes": listed, "more": len(waiting) - len(listed)}

    def _fragments(self):
        """{number: Fragment} of the change fragments on main."""
        try:
            names = os.listdir(self.facts.repo_path(fragments.CHANGES))
        except FileNotFoundError:
            return {}           # the last release deleted all, and git keeps no empty folder
        numbers = filter(None, (fragments.number_of("%s/%s" % (fragments.CHANGES, name))
                                for name in names))
        return {number: fragments.load(self.facts.repo, number) for number in numbers}

    def _since_release(self, newest):
        """[{name, from, to, package}] of the components that main has in another version."""
        released, pins, found = self._pins(newest), self._pins_of(self.facts.repo), []
        for entry in self.policy:
            old, new = released.get(entry.name), pins.get(entry.name)
            if entry.track != "cluster" or new in (None, old):
                continue
            if old and bumps.parse(new) < bumps.parse(old) \
                    and not any(then.get(entry.name) == old for _, then in self._merges()):
                continue        # main never had it: a release was made elsewhere
            found.append({"name": entry.name, "from": old, "to": new,
                          "package": entry.name in self.packages})
        return sorted(found, key=lambda each: each["name"])

    # --- the state ---
    def _doc(self):
        order = list(KINDS)
        self.items.sort(key=lambda item: (
            -COLOURS.index(item["colour"]), order.index(item["kind"]),
            not item["data"].get("overdue"), item["data"].get("since") or "", item["id"]))
        colours = [item["colour"] for item in self.items]
        if {"orange", "red"} & set(colours):
            answer = "needs-you"
        elif self._of(*NOT_KNOWN):
            answer = "not-known"
        else:
            answer = "look" if "yellow" in colours else "nothing"
        latest = self._latest()
        return {
            "format": FORMAT, "made": _time(self.now),
            "oldAfterHours": site.OLD_AFTER_HOURS,
            "colour": max(colours, key=COLOURS.index, default="green"), "answer": answer,
            "items": self.items,
            "latest": latest and {"version": latest["tag"], "date": latest["date"]},
            "candidate": self.candidate, "machines": self.machines, "history": self._history(),
            "inPreparation": self._in_preparation(),
            "otherIssues": None if self.issues is None else len(
                [issue for issue in self.issues if not issue["tracks"]]),
            "unread": self.unread,
        }


def _result(conclusion):
    return RESULTS.get(conclusion, "not-known") if conclusion is None \
        or isinstance(conclusion, str) else "not-known"


def _name(text):
    """The name of a check, which its own workflow chose."""
    return _short(site.without_secrets(" ".join(str(text).split())), 80)


def _line(text):
    """A text that somebody wrote for the page, on one line and without a private address."""
    return text and " ".join(site.without_secrets(text).split())


def _change_title(text):
    """The title of a pull request for the page, or None. Somebody wrote it: no private
    address stays in it, and it is cut."""
    if text is None:
        return None
    text = _line(text)
    text = text[CHANGE_TYPE.match(text).end():] if CHANGE_TYPE.match(text) else text
    if re.match(r"[a-z]+(?![\w.-])", text):     # but not the name of a program: k4all-upgrade
        text = text[0].upper() + text[1:]
    return _short(text, TITLE_LIMIT) or None


def _checks(rows):
    """[{name, from, result}] of checks as {name, conclusion}."""
    return [{"name": _name(row["name"]), "from": None, "result": _result(row["conclusion"])}
            for row in rows]


def _check(run):
    """The result of a check run of GitHub."""
    if run["status"] != "completed":
        return "running"
    return _result(run["conclusion"]) if run["conclusion"] else "not-known"


def _run_page(run):
    return "%s/actions/runs/%d" % (site.OURS, run.number)


def _cut(value):
    """``value`` with no text in it longer than a line or two."""
    if isinstance(value, str):
        return _short(value, TEXT_LIMIT)
    if isinstance(value, list):
        return [_cut(each) for each in value]
    if isinstance(value, dict):
        return {key: _cut(each) for key, each in value.items()}
    return value


def _short(text, limit):
    return text if len(text) <= limit else text[:limit - 1].rsplit(" ", 1)[0] + "…"


def _not_of_the_lab(red):
    return [reason for reason in red if reason_kind(reason)[0] != "waits-for-lab"]


def _steps(step, stopped, lab, item):
    """[{step, mark}] of a candidate. lab: the result of its test there; item:
    the kind of its item."""
    here = "now"
    if item == "candidate-lab":
        here = "not-known"      # whether somebody tested it
    elif step == "lab" and lab != "running":
        here = "waits" if item == "candidate-no-lab" else "waits-by-itself"
    marks = []
    for at, name in enumerate(STEPS):
        mark = "done" if at < AT[step] else "next"
        if at == AT[step]:
            mark = "stopped" if stopped else here
        elif name == "lab" and (lab == "not-needed" or at < AT[step]):
            mark = {"passed": "done", "not-needed": "not-needed"}.get(lab, "not-known")
        marks.append({"step": name, "mark": mark})
    return marks


def _lab_result(step, stopped, lab):
    """The result of the test in the lab, from candidate.json."""
    if lab is None or step is None:
        return "not-known"
    if not lab:
        return "not-needed"
    if AT[step] > AT["lab"]:
        return "passed"
    if step == "lab":
        return {None: "running", "no-lab": "not-run"}.get(stopped, "failed")
    return "not-run"
