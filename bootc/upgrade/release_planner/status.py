# SPDX-License-Identifier: GPL-3.0-or-later
"""What the release automation is doing, for the status page (k4all#394): the
rules that turn facts into the state, status.json. It has codes and dates, no
sentence: those are in status_texts.py, and status_html.py makes the page.

The items
---------
Everything that goes on is an item, and its kind gives its colour (KINDS):

  green   goes on by itself, nothing to know
  yellow  goes on by itself, and there is something to know
  orange  ready, and waits for the maintainer's yes
  red     cannot go on without a person

The page has the worst colour of its items. A fact that is missing is an item
too, so it is never green. commands/status_page.py documents the facts and
the state.
"""

import datetime
import os
import re

import yaml

from release_planner import bumps, cluster_patches, last_runs, site, versions
from release_planner.commands import bump
from release_planner.entries import EntryError
from release_planner.facts import FactError
from release_planner.holds import HOLDS, decision, load_holds
from release_planner.policy import (POLICY, PinError, PolicyError, load_pinned, load_policy,
                                    read_pin)

FORMAT = 1
COLOURS = ("green", "yellow", "orange", "red")      # the worst is last

# The colour of each kind of item, in the order of the page.
KINDS = {
    # --- cannot go on without a person ---
    "stopped": "red",               # the next release: a test failed, no lab is on, ...
    "security": "red",
    "weekly-failed": "red",         # the release that users have fails its weekly test
    "run-failed": "red",            # a red run that left no question
    "late": "red",                  # did not run when it should
    "off": "red",
    "published-files": "red",
    "end-of-life": "red",
    "pull-failed": "red",           # the bot's pull request fails a check
    "own-work": "red",              # somebody works in the bot's pull request
    "by-hand": "red",               # an update that the bot cannot prepare
    "refused": "red",               # an update whose package does not fit
    "unchecked": "red",             # the watch or the update run could not check
    "asked": "red",                 # any other reason of a red track
    # --- ready, waits for a yes ---
    "candidate-ready": "orange",    # tested, and nothing promotes it by itself yet
    "candidate-big": "orange",      # tested, and a minor always waits for the maintainer
    "pull": "orange",               # the bot's pull request, green, not merged by itself
    "decision": "orange",           # an update that is a bigger step
    "decisions": "orange",          # the same, when only the issue knows how many
    # --- goes on, and there is something to know ---
    "not-known": "yellow",
    "candidate-not-known": "yellow",
    "updates-not-known": "yellow",
    "needs-lab": "yellow",          # the bot takes it, and a lab must be on
    "asks-soon": "yellow",          # a bigger step, not 7 days old yet
    "hold-ends": "yellow",          # a hold with HOLD_ENDS_DAYS or less to go
    "system-by-hand": "yellow",     # needs a new image, and a person starts those
    "answered": "yellow",           # an open issue whose reasons are all gone
    "lab-failed": "yellow",         # people break some of these runs on purpose
    # --- goes on by itself ---
    "candidate-runs": "green",
    "pull-runs": "green",
    "next-update": "green",
    "next-system": "green",
    "together": "green",            # waits for another part of its group
    "too-new": "green",
    "on-hold": "green",
}
NOT_KNOWN = ("not-known", "candidate-not-known", "updates-not-known")
HOLD_ENDS_DAYS = 14
HISTORY = 5             # releases on the page
AI_LIMIT = 400          # characters

# What runs by itself: (its key, its workflow). One that is not in the
# repository is not built yet.
MACHINES = (("watch", "release-watch.yaml"), ("cluster", "cluster-track.yaml"),
            ("node", "node-track.yaml"), ("promotion", "promotion.yaml"),
            ("vm-weekly", "vm-test-weekly.yaml"), ("lab", "lab.yaml"))
# A last run this many days ago is too old. last_runs.py has the watch and the
# cluster track.
LATE_DAYS = {"promotion": 8, "vm-weekly": 8}

# What a red reason of a track's issue is about, by the words that the planner
# writes. The first that matches counts. One that is not here is "asked".
REASONS = (
    ("unchecked", r"could not (check|make)\b"),
    ("security", r".*\. Ship the fix, or, if it does not matter"),
    ("decision", r"(?P<name>\S+) .* needs a decision: "),
    ("late", r"The [\w ]+ did not run for \d+ days"),
    ("end-of-life", r"(?P<product>Kubernetes|Fedora) (?P<version>[\d.]+) reaches end of life on "
                    r"(?P<end>\d{4}-\d\d-\d\d)"),
    ("published-files", r".*\bin the graph of |the graph of "),
    ("own-work", r"#\d+ has work that is not the bot's"),
    ("refused", r".* is left to a human, it does not pass the chart pin check: "),
    ("by-hand", r"(?P<name>\S+) .* is left to a human: "),
)
MARKER = re.compile(r"^<!-- k4all-track: (\S+) -->\s*$", re.M)

# Why bumps.py calls an update out of line, as codes.
WHY = {"component major": "major", "component minor": "feature", "chart major": "package",
       "new component upgrade path step": "step",
       "the policy leaves every update to a human": "always"}

# The jobs of build.yaml that test a release, and what a release of each kind
# must have.
TESTS = (("code", r"test( / |$)"), ("install", r"vm-test / fresh$"),
         ("upgrade", r"vm-test / hop from (?P<from>v[\d.]+)$"),
         ("sync", r"vm-sync / sync from (?P<from>v[\d.]+)$"))
EXPECTED = {"minor": ("code", "install", "upgrade"), "node": ("code", "install", "upgrade"),
            "cluster": ("code", "sync")}
RESULTS = {"success": "passed", "failure": "failed", "timed_out": "failed", "cancelled": "failed",
           "startup_failure": "failed", "action_required": "failed", "skipped": "not-needed",
           "neutral": "passed", None: "running"}

STEPS = ("built", "tested", "lab", "thursday", "out")
# Where a candidate is, and the step that this is on the page.
AT = {"building": 0, "testing": 1, "lab": 2, "waiting": 3}
STOPPED = ("build", "tests", "lab", "no-lab", "publish")

STEPS_BY_HAND = site.OURS + "/blob/main/docs/upgrades.md#cutting-a-cluster-patch"

ACCEPT = re.compile(re.escape(site.OURS) + r"/pull/\d+")
ANSWER = re.compile(re.escape(site.OURS) + r"/issues/new\?.+")

# What a fact raises that is not there, or not in its format.
BROKEN = (FactError, PolicyError, PinError, EntryError, AttributeError, IndexError, KeyError,
          OSError, OverflowError, TypeError, ValueError, yaml.YAMLError)


# --- small rules -----------------------------------------------------------------------
def read_time(text):
    """An ISO 8601 time as a datetime in UTC. ValueError."""
    time = datetime.datetime.fromisoformat(text)
    if time.tzinfo is None:
        raise ValueError("%s has no time zone" % text)
    return time.astimezone(datetime.timezone.utc)


def next_run(cron, now, due=lambda day: True):
    """The day of the next run of ``cron``, or None when it is not a time on
    every day or on one day of the week. due: whether it works on a day."""
    match = re.fullmatch(r"(\d+) (\d+) \* \* (\*|[0-7])", " ".join(str(cron).split()))
    if not match or int(match.group(1)) > 59 or int(match.group(2)) > 23:
        return None
    start = now.replace(hour=int(match.group(2)), minute=int(match.group(1)), second=0,
                        microsecond=0)
    for days in range(1 if start <= now else 0, 60):
        day = (start + datetime.timedelta(days=days)).date()
        if match.group(3) in ("*", str(day.isoweekday()), str(day.isoweekday() % 7)) and due(day):
            return day
    return None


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


class State:
    """Reads the facts one by one. Afterwards ``doc`` is the state."""

    def __init__(self, facts, now):
        self.facts, self.now, self.today = facts, now, now.date()
        self.items, self.missing = [], []
        self.policy = self._optional(lambda: load_policy(facts.repo_path(POLICY))) or []
        self.links = places(self.policy)
        # these have a package with numbers of its own
        self.packages = {entry.name for entry in self.policy if entry.line == "chart"}

        self.releases = self._read("releases", self._releases)
        self.graph = self._read("graph", self._graph) or {}
        self.issues = self._read("issues", self._issues)
        self.workflows = self._read("workflows", self._workflows) or {}
        self.machines = [self._machine(key, file) for key, file in MACHINES]
        self._updates()
        self._pull()
        self.candidate = self._candidate()
        self._questions()
        if self.missing:
            self._item("not-known", "not-known", facts=self.missing)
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
        item = {"id": name, "kind": kind, "colour": KINDS[kind], "machine": machine,
                "data": data, "link": self.links.safe(link), "tests": tests, "choices": {},
                "ai": None}
        self.items.append(item)
        return item

    def _of(self, *kinds):
        return [item for item in self.items if item["kind"] in kinds]

    def _machine_of(self, key):
        return next(machine for machine in self.machines if machine["key"] == key)

    # --- the facts ---
    def _releases(self):
        """[{tag, key, date, latest, candidate}] of the published final versions,
        the newest first. A candidate is a prerelease: users do not get it."""
        found = []
        for row in self.facts.json("releases.json"):
            key = versions.release_key(row["tagName"])
            if key and not row["isDraft"]:
                found.append({"tag": row["tagName"], "key": key, "latest": row["isLatest"],
                              "candidate": row["isPrerelease"],
                              "date": _iso(read_time(row["publishedAt"]).date())})
        if len([each for each in found if each["latest"]]) != 1:
            raise FactError("not one Latest release")
        return sorted(found, key=lambda each: each["key"], reverse=True)

    def _latest(self):
        return next((each for each in self.releases or [] if each["latest"]), None)

    def _graph(self):
        """{version: (kind, whether it is blocked)} of releases.yaml."""
        doc = cluster_patches.load(self.facts.repo_path(cluster_patches.RELEASES))
        found = {row["version"]: ("minor" if row.get("kind") == "minor" else "node",
                                  bool(row.get("blocked")))
                 for row in doc["releases"]}
        found.update({patch.version: ("cluster", bool(patch.withdrawn()))
                      for patch in cluster_patches.read(doc)[0]})
        return found

    def _issues(self):
        """[{number, body}]."""
        issues = self.facts.json("issues.json")
        if not isinstance(issues, list):
            raise FactError("not a list")
        return [{"number": int(issue["number"]), "body": (issue["body"] or "").replace("\r", "")}
                for issue in issues]

    def _issue_of(self, key):
        """The open issue of a track, or None."""
        return next((issue for issue in self.issues or [] if key in MARKER.findall(issue["body"])),
                    None)

    def _workflows(self):
        """{file: whether it is switched on}."""
        states = {os.path.basename(row["path"]): row["state"] == "active"
                  for row in self.facts.json("workflows.json")}
        if not states:
            raise FactError("no workflow")
        return states

    # --- the machines ---
    def _runs(self, key):
        """(the runs that count, the newest first; since when it is on main;
        whether it runs now)."""
        doc = self.facts.json("runs-%s.json" % key)
        since, runs, running = read_time(doc["since"]).date(), [], False
        for run in doc["runs"]:
            time = read_time(run["created_at"])
            if run["event"] not in last_runs.EVENTS or (
                    key == "cluster"
                    and not last_runs.cluster_track_is_due(run["event"], time.date())):
                continue
            if run["status"] != "completed":
                running = True
            elif run["conclusion"] in last_runs.DONE:
                runs.append((time, run["conclusion"] == "success", int(run["id"])))
        return sorted(runs, reverse=True), since, running

    def _schedule(self, file):
        """The cron of a workflow; None when only a person starts it."""
        with open(self.facts.repo_path(".github/workflows/" + file), encoding="utf-8") as fh:
            workflow = yaml.safe_load(fh)
        on = workflow[True] if True in workflow else workflow["on"]     # YAML 1.1 reads on as true
        return on["schedule"][0]["cron"] if "schedule" in on else None

    def _is_late(self, key, last):
        if key in last_runs.LIMITS:
            return self.today >= last_runs.red_from(key, last)
        days = LATE_DAYS.get(key)
        return bool(days) and (self.today - last).days >= days

    def _machine(self, key, file):
        """What is known of one machine, and its item when something is wrong."""
        machine = {"key": key, "result": "not-built", "colour": None, "last": None,
                   "next": None, "byHand": False, "running": False}
        if not os.path.exists(self.facts.repo_path(".github/workflows/" + file)):
            return machine
        page = "%s/actions/workflows/%s" % (site.OURS, file)
        try:
            cron = self._schedule(file)
            machine["byHand"] = cron is None
        except BROKEN:
            cron = None         # the page says that the next run is not known
        if cron:
            machine["next"] = _iso(next_run(cron, self.now, lambda day: (
                key != "cluster" or last_runs.cluster_track_is_due("schedule", day))))
        found = self._read("runs-" + key, self._runs, key)
        if self.workflows.get(file) is False:
            machine.update(result="off", colour="red", next=None)
            self._item("off", "off:" + key, page, key)
            return machine
        if found is None:
            return dict(machine, result="not-known", colour="yellow")
        runs, since, machine["running"] = found
        time, good, number = runs[0] if runs else (None, True, None)
        machine["last"] = last = _iso(time and time.date())
        run = "%s/actions/runs/%s" % (site.OURS, number)
        if self._is_late(key, max([since] + [each[0].date() for each in runs])):
            machine.update(result="late", colour="red")
            self._item("late", "late:" + key, page, key, last=last)
        elif good:
            machine.update(result="fine" if runs else "never", colour="green")
        elif self._issue_of(key):
            machine["result"] = "asked"     # its colour is the one of what it asks
        else:
            kind = {"vm-weekly": "weekly-failed", "lab": "lab-failed"}.get(key, "run-failed")
            machine.update(result="failed", colour=KINDS[kind])
            # without the list of issues nobody knows whether it asked something
            self._item(kind, "failed:" + key, run, key, last=last,
                       asked=None if self.issues is None else False)
        return machine

    # --- the updates ---
    def _updates(self):
        holds = self._read("holds", self._holds) or []
        found = self._read("upstream", lambda: bump.decide(self.facts, "upstream.json"))
        self.updates_known = found is not None
        self.unknown = {error["name"] for error in found["errors"]} if found else set()
        if found is None:
            return
        rows = []       # (kind, the update of bumps.py, what this kind adds)
        for group in found["inLine"]:
            kind = self._kind_in_line(group)
            following = self._machine_of("cluster" if group["track"] == "cluster" else "node")
            rows += [(kind, update, {"next": following["next"]}) for update in group["updates"]]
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
        if found["errors"]:
            self._item("updates-not-known", "updates-not-known",
                       names=[error["name"] for error in found["errors"]])

    def _holds(self):
        return load_holds(self.facts.repo_path(HOLDS), {entry.name for entry in self.policy})

    def _kind_in_line(self, group):
        if any(update["byHand"] for update in group["updates"]):
            return "by-hand"
        if group["track"] != "cluster":
            built = self._machine_of("node")["result"] not in ("not-built", "off")
            return "next-system" if built else "system-by-hand"
        return "needs-lab" if group["lab"] else "next-update"

    def _out_of_line(self, update, state):
        if state.held:
            soon = (state.hold.expires - self.today).days <= HOLD_ENDS_DAYS
            return ("hold-ends" if soon else "on-hold", update,
                    {"since": update["since"][:10], "until": _iso(state.hold.expires),
                     "reason": state.hold.reason})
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

    # --- the pull request of the bot ---
    def _pull(self):
        pulls = self._read("pulls", self._pulls)
        for number, title, merges, tests in pulls or []:
            results = {test["result"] for test in tests}
            if "failed" in results:
                kind = "pull-failed"
            elif merges or not tests or results & {"running", "not-known"}:
                kind = "pull-runs"
            else:
                kind = "pull"
            link = "%s/pull/%d" % (site.OURS, number)
            item = self._item(kind, "pull:%d" % number, link, tests=tests, what=title,
                              merges=merges)
            if kind == "pull":
                item["choices"]["accept"] = link

    def _pulls(self):
        pulls = self.facts.json("pulls.json")
        if not isinstance(pulls, list):
            raise FactError("not a list")
        return [(int(pull["number"]), str(pull["title"]).removeprefix("chore(pins): "),
                 pull["autoMerge"] is True, _checks(pull["checks"])) for pull in pulls]

    # --- the next release ---
    def _build(self, tag):
        """What the build of a tag left, or None."""
        return self._optional(self._checked_build, tag)

    def _checked_build(self, tag):
        build = self.facts.json("builds/%s.json" % tag)
        return dict(build, id=int(build["id"]), jobs=[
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
                rows = [{"name": name, "from": None, "result": "not-run"}]
            found += rows
        return found

    def _candidate(self):
        """The release that is on its way, {"version": None} for none, or None
        when that is not known."""
        if self.releases is None:
            return None
        if os.path.exists(os.path.join(self.facts.directory, "candidate.json")):
            found = self._read("candidate", self._given_candidate)
        else:
            found = self._read("tags", self._found_candidate)
        if found is None or found["version"] is None:
            return found
        version, step, stopped = found["version"], found["step"], found["stopped"]
        page = "%s/releases/tag/%s" % (site.OURS, version)
        promotion, kind = self._machine_of("promotion"), self.graph.get(version, (None,))[0]
        works = promotion["result"] not in ("not-built", "off")
        by_itself = works and kind in ("cluster", "node")
        candidate = {"version": version, "step": step, "stopped": stopped, "byItself": by_itself,
                     "steps": step and _steps(step, stopped, found["lab"])}
        if step is None or (step == "waiting" and works and kind is None and not stopped):
            self._item("candidate-not-known", "candidate:" + version, page, version=version)
            return candidate
        tests = self._tests(version)
        if tests is not None or found["lab"] is not None:
            tests = (tests or []) + [{"name": "lab", "from": None,
                                      "result": _lab_result(step, stopped, found["lab"])}]
        data = {"version": version, "step": step, "next": promotion["next"] if by_itself else None}
        if stopped:
            run = self.links.safe(found["run"]) or site.OURS + "/actions/workflows/build.yaml"
            self._item("stopped", "candidate:" + version, run, tests=tests, why=stopped, **data)
            lab = self._machine_of("lab")
            if stopped == "lab" and self._of("lab-failed"):
                # one failure, told once
                self.items.remove(self._of("lab-failed")[0])
                lab["colour"] = "red"
        elif step == "waiting" and works and not by_itself:
            self._item("candidate-big", "candidate:" + version,
                       site.OURS + "/actions/workflows/promotion.yaml", tests=tests, **data)
        elif step == "waiting" and not by_itself:
            # by hand, with the lab first: the docs have the steps, in their order
            self._item("candidate-ready", "candidate:" + version, STEPS_BY_HAND, tests=tests,
                       **data)
        else:
            self._item("candidate-runs", "candidate:" + version, tests=tests, **data)
        return candidate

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

    def _found_candidate(self):
        """What the tags and the builds say, while nothing writes candidate.json:
        the newest version above Latest that is not blocked."""
        tags, latest = self.facts.json("tags.json"), self._latest()
        if not isinstance(tags, list) or latest["tag"] not in tags:
            raise FactError("not the tags of this repository")
        newer = {tag: versions.release_key(tag) for tag in tags if versions.release_key(tag)}
        newer.update({each["tag"]: each["key"] for each in self.releases})
        newer = [tag for tag, key in newer.items()
                 if key > latest["key"] and not self.graph.get(tag, (None, False))[1]]
        if not newer:
            return {"version": None}
        version = max(newer, key=versions.release_key)
        build, found = self._build(version), {"version": version, "step": None, "stopped": None,
                                              "lab": None, "run": None}
        if build is None:
            return found
        found["run"] = "%s/actions/runs/%d" % (site.OURS, build["id"])
        failed = [job["name"] for job in build["jobs"] if _result(job["conclusion"]) == "failed"]
        if build.get("status") != "completed":
            testing = any(job["name"].startswith("vm-") for job in build["jobs"])
            return dict(found, step="testing" if testing else "building")
        if build.get("conclusion") == "success":
            published = any(each["tag"] == version for each in self.releases)
            return dict(found, step="waiting", stopped=None if published else "publish")
        if any(re.match(r"vm-|test\b", name) for name in failed):
            return dict(found, step="testing", stopped="tests")
        if any(name.startswith("release") and name != "release-pins" for name in failed):
            return dict(found, step="waiting", stopped="publish")
        return dict(found, step="building", stopped="build")

    # --- the issues of the tracks ---
    def _questions(self):
        for machine in self.machines:
            issue = self._issue_of(machine["key"])
            if issue:
                self._question(machine, issue)
            if machine["result"] == "asked":
                # an update that the bot cannot prepare has another link
                link = "%s/issues/%d" % (site.OURS, issue["number"])
                colours = [item["colour"] for item in self.items if item["link"] == link]
                machine["colour"] = max(colours, key=COLOURS.index, default="red")
                if any(item["machine"] == machine["key"] for item in self._of("answered")):
                    machine["result"] = "answered"

    def _question(self, machine, issue):
        """The items of an issue. It is as old as the last run of its track, so
        an update that was decided since is not asked again, and one that still
        waits is asked by its own item."""
        link, key = "%s/issues/%d" % (site.OURS, issue["number"]), machine["key"]
        name = "issue:%d:" % issue["number"]
        reasons = re.findall(r"^- (.*\S)", issue["body"], re.M)
        waiting = {item["data"]["name"]: item for item in self._of("decision")}
        by_hand = {item["data"]["name"] for item in self._of("by-hand")}
        runs_known = not any(fact.startswith("runs-") for fact in self.missing)
        counts, gone, open_ = {}, 0, 0
        for reason in reasons:
            kind, found = reason_kind(reason)
            if kind == "end-of-life":
                open_ += 1
                self._item(kind, name + found["product"].lower(), link, key, **found)
            elif kind in ("decision", "by-hand") and self.updates_known \
                    and found["name"] not in self.unknown:
                if found["name"] in waiting:
                    waiting[found["name"]]["link"] = link
                    open_ += 1
                elif found["name"] in by_hand:
                    open_ += 1
                else:
                    gone += 1
            elif kind == "late" and runs_known:
                open_, gone = (open_ + 1, gone) if self._of("late", "off") else (open_, gone + 1)
            else:
                kind = {"decision": "decisions", "by-hand": "asked", "late": "asked"}.get(kind, kind)
                counts[kind] = counts.get(kind, 0) + 1
        if not reasons:
            counts["asked"] = 0
        for kind, count in counts.items():
            self._item(kind, name + kind, link, key, count=count)
        if gone and not open_ and not counts:
            self._item("answered", name + "answered", link, key, count=gone,
                       last=machine["last"], next=machine["next"])

    # --- what others add ---
    def _attach(self):
        """The choices of the orange items, and the texts of an AI. Both come
        after the colours, and cannot change them."""
        choices = self._optional(self.facts.json, "choices.json")
        ai = self._optional(self.facts.json, "ai.json")
        for item in self.items:
            given = choices.get(item["id"]) if isinstance(choices, dict) else None
            if item["colour"] == "orange" and isinstance(given, dict):
                for name, form in (("accept", ACCEPT), ("later", ANSWER), ("no", ANSWER)):
                    link = self.links.safe(given.get(name))
                    if link and form.fullmatch(link):
                        item["choices"][name] = link
                item["tests"] = self._optional(_checks, given.get("tests")) or item["tests"]
            text = ai.get(item["id"]) if isinstance(ai, dict) else None
            if isinstance(text, str) and text.strip():
                item["ai"] = _short(site.without_secrets(" ".join(text.split())), AI_LIMIT)

    # --- the last releases ---
    def _pins(self, tag):
        """{name: version} of the policy's components in a release."""
        root = os.path.join(self.facts.directory, "tags", tag)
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

    def _history(self):
        if self.releases is None:
            return None
        given = [each for each in self.releases if not each["candidate"]
                 and each["key"] <= self._latest()["key"]]
        tags, rows = [each["tag"] for each in given] + [None], []
        for at, release in enumerate(given[:HISTORY]):
            build = self._build(release["tag"])
            rows.append({
                "version": release["tag"], "date": release["date"],
                "kind": self.graph.get(release["tag"], (None,))[0],
                "changes": self._changes(release["tag"], tags[at + 1]),
                "tests": self._tests(release["tag"]),
                "by": build and ("bot" if build.get("bot") is True else "hand")})
        return rows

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
            "format": FORMAT, "made": self.now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "oldAfterHours": site.OLD_AFTER_HOURS,
            "colour": max(colours, key=COLOURS.index, default="green"), "answer": answer,
            "items": self.items,
            "latest": latest and {"version": latest["tag"], "date": latest["date"]},
            "candidate": self.candidate, "machines": self.machines, "history": self._history(),
            "otherIssues": None if self.issues is None else len(
                [issue for issue in self.issues if not MARKER.search(issue["body"])]),
        }


def _result(conclusion):
    return RESULTS.get(conclusion, "not-known") if conclusion is None \
        or isinstance(conclusion, str) else "not-known"


def _checks(rows):
    """[{name, from, result}] of the checks of a pull request."""
    return [{"name": _short(site.without_secrets(" ".join(str(row["name"]).split())), 80),
             "from": None, "result": _result(row["conclusion"])} for row in rows]


def _short(text, limit):
    return text if len(text) <= limit else text[:limit - 1].rsplit(" ", 1)[0] + "…"


def _steps(step, stopped, lab):
    """[{step, mark}] of a candidate."""
    marks = []
    for at, name in enumerate(STEPS):
        mark = "done" if at < AT[step] else "next"
        if at == AT[step]:
            mark = "stopped" if stopped else "now"
        if name == "lab" and at != AT[step] and lab is False:
            mark = "not-needed"
        elif name == "lab" and at < AT[step] and lab is None:
            mark = "not-known"
        marks.append({"step": name, "mark": mark})
    return marks


def _lab_result(step, stopped, lab):
    if lab is None:
        return "not-known"
    if not lab:
        return "not-needed"
    if AT[step] > AT["lab"]:
        return "passed"
    if step == "lab":
        return {None: "running", "no-lab": "not-run"}.get(stopped, "failed")
    return "not-run"
