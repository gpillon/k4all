# SPDX-License-Identifier: GPL-3.0-or-later
"""What happened, from the facts of history-facts.sh: the events of the history
(release_planner/history.py has their format). commands/history_events.py says
what each fact is.

Everything comes from a thing on GitHub that is still there and that has its own
time: a release, a tag, a run, a ticket, a commit of main. So nothing has to be
caught in the moment. An event that a run missed is found by the next one, and the
first files are made the same way. Two things leave no time behind, that a release
became the current one without a record, and that it is the current one no more:
these are seen, and seeing them twice is one event too.
"""

import datetime
import os
import re

import yaml

from release_planner import cluster_patches, given_up, history, last_runs, site, status, versions
from release_planner.entries import PUBLIC
from release_planner.facts import FactError
from release_planner.history import make, order, slug
from release_planner.holds import HOLDS
from release_planner.policy import (POLICY, PinError, load_pinned, load_policy, read_pin,
                                    read_steps)

FIRST = status.HISTORY_FROM         # the oldest release of the history
ACCEPTANCES = "bootc/upgrade/acceptances.yaml"
ACKNOWLEDGEMENTS = "bootc/upgrade/acknowledgements.yaml"
# GitHub needs up to ten minutes until every address gives the new Latest release.
SETTLED = datetime.timedelta(hours=1)
# A ticket is opened by the last job of its run.
TICKET_AFTER = datetime.timedelta(minutes=30)
RECORD = re.compile(r"promotion(-[0-9TZ-]+)?\.json", re.A)
PUBLISHERS = {"release", "release-cluster-patch"}    # the jobs of build.yaml that publish
CONCLUSIONS = {"success": "passed", "failure": "failed"}
# A test that ended like this found nothing out. status.py calls it failed: on the page of
# today it has to be looked at. Here it would be called that for ever.
STOPPED = ("cancelled", "startup_failure", "action_required")
# The entries of holds.yaml, acceptances.yaml and acknowledgements.yaml have a sentence for
# everybody since k4all#399. Two of these left their file before that, with the release of
# v2.8.0. The hold of Calico got a second reason two hours after its merge, and its entry has
# both: {the ID of the event: its sentence}.
EARLIER = {
    "updates/calico/held-v3.33.2-db3fe3b1eb":
        "An update of Calico can interrupt the pod network of clusters with a custom network "
        "configuration until a fix of the k4all operator is released.",
    "updates/cdi/accepted-v1.67.0-eaf138ad8c":
        "The removed setting, for the deletion of finished disk imports, was already obsolete in CDI "
        "and is not used by k4all.",
    "updates/k4all-operator/accepted-v0.8.0-eaf138ad8c":
        "The removed option selected keepalived, which is not part of v2.8.0, and a cluster with "
        "keepalived does not start the update to v2.8.0.",
}


def _run(number, attempt=1):
    return "%s/actions/runs/%d" % (site.OURS, int(number)) + (
        "/attempts/%d" % int(attempt) if int(attempt) > 1 else "")


def _decider(who):
    """by, from what the facts say of an account."""
    return {"bot": "automation", "person": "maintainer"}.get(who)


def _rows(path):
    """The entries of a file where people record decisions, each a mapping of texts;
    [] when the file is not there. An old file can have fields, and components, that
    the checks of today do not know."""
    key = os.path.splitext(os.path.basename(path))[0]
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as fh:
        rows = yaml.load(fh, Loader=yaml.BaseLoader)[key]
    return [row for row in rows or [] if isinstance(row, dict)]


def _texts(row, *fields):
    return tuple(history.cleaned(row.get(field) or "") for field in fields)


class Events:
    """found: {id: event} of all that the facts show, also of what the history has.
    missing: the facts that could not be read. known: the events of the history, as
    history.shown gives them."""

    def __init__(self, facts, now, known):
        self.facts, self.now, self.known = facts, now, known
        self.there = {event["id"] for event in known}
        self.found, self.missing = {}, []
        self.graph = {}
        self.releases, self.commits, self.builds, self.tickets = [], {}, {}, None
        # the later ones need what the ones before them found
        for name, read in (("releases.yaml", self._graph), ("tags", self._tags),
                           ("releases", self._releases), ("builds", self._tests),
                           ("lab", self._lab), ("changes", self._changes),
                           ("tickets", self._tickets), ("runs", self._runs),
                           ("declined", self._declined), ("current", self._current)):
            try:
                read()
            except status.BROKEN as exc:
                self.missing.append((name, exc))

    def new(self):
        """The events that the history does not have, the oldest first. One that is not
        in the format is told as missing: the branch would refuse it."""
        events = []
        for identity, event in self.found.items():
            wrong = identity not in self.there and history.problems(event)
            if wrong:
                self.missing.append((identity, "; ".join(wrong)))
            elif identity not in self.there:
                events.append(event)
        return sorted(events, key=lambda event: (event["time"], event["id"]))

    def _add(self, kind, identity, time, proof, **more):
        if not isinstance(time, datetime.datetime):
            time = status.read_time(time)
        self.found.setdefault(identity, make(kind, identity, time, proof, self.now, **more))

    def _all(self):
        """The events of the history and the ones that were just found."""
        return self.known + [dict(event, known=True) for identity, event in self.found.items()
                             if identity not in self.there]

    @staticmethod
    def _counts(version):
        """Whether the history is about this version."""
        return versions.release_key(version) is not None and order(version) >= order(FIRST)

    # --- the releases ---
    def _graph(self):
        doc = cluster_patches.load(self.facts.repo_path(cluster_patches.RELEASES))
        self.graph = {row["version"]: "minor" if row.get("kind") == "minor" else "node"
                      for row in doc["releases"]}
        for patch in cluster_patches.read(doc)[0]:
            self.graph[patch.version] = "cluster"
        self.graph.update({version: "minor" if given_up.is_minor(version) else "node"
                           for version in given_up.read(doc)})

    def _tags(self):
        self.commits = dict(self.facts.json("tags.json"))

    def _releases(self):
        """The publications. Each says what its release was then: one with a mark of a
        prerelease or a record of its promotion, and a cluster patch, was a candidate. Its
        event waits for the next run until all that it says is known: it is never changed."""
        rows = self.facts.json("releases.json")
        for row in rows:
            row["published"] = row["published"] and status.read_time(row["published"])
        self.releases = [row for row in rows if not row["draft"] and self._counts(row["tag"])]
        for row in self.releases:
            tag, identity = row["tag"], self._published(row["tag"])
            if identity in self.there:
                continue
            try:
                builds = self.facts.json("builds/%s.json" % tag)    # [] when GitHub has none any more
                if tag not in self.commits or tag not in self.graph:
                    raise FactError("no commit of its tag, or not in releases.yaml")
            except FactError as exc:
                self.missing.append((identity, exc))
                continue
            waits = row["prerelease"] or row["records"] or self.graph[tag] == "cluster"
            self._add("release-published", identity, row["published"],
                      "%s/releases/tag/%s" % (site.OURS, tag), release=tag,
                      by=_decider(builds[0]["by"]) if builds else None,
                      as_="candidate" if waits else "current", type=self.graph[tag],
                      commit=self.commits[tag])

    @staticmethod
    def _published(tag):
        """The ID of the event of its publication."""
        return "releases/%s/published" % tag

    def _current(self):
        """Which release is the Latest one, when the events say another one."""
        [latest] = [row for row in self.releases if row["latest"]]
        events, tag = self._all(), latest["tag"]
        if self._published(tag) not in {*self.there, *self.found}:
            raise FactError("the publication of %s is not known yet" % tag)
        before = history.current(events)
        if before == tag:
            return
        if before is not None and order(before) > order(tag):
            since = max(status.read_time(event["time"]) for event in events
                        if event["known"] and event["release"] == before
                        and event["kind"] in ("release-current", "release-published"))
            if self.now - since >= SETTLED:
                self._add("release-taken-back", "releases/%s/taken-back-%d" % (
                    before, len(self._taken_back(before)) + 1), self.now,
                          "%s/releases/tag/%s" % (site.OURS, before), release=before, current=tag)
            return
        # with or without a record it is the same event: the one after so many ends
        ends = self._taken_back(tag)
        records = sorted((status.read_time(record["created"]), record["name"], record["run"])
                         for record in latest["records"] if RECORD.fullmatch(record["name"]))
        records = [record for record in records if not ends or record[0] > max(ends)]
        time, name, run = records[-1] if records else (self.now, None, None)
        if run is None and name not in (None, "promotion.json"):
            # history-facts.sh could not read the record: the next run can
            raise FactError("the run that left %s cannot be read" % name)
        self._add("release-current", "releases/%s/current-%d" % (tag, len(ends) + 1), time,
                  _run(run) if run else "%s/releases/tag/%s" % (site.OURS, tag), release=tag,
                  by="maintainer" if name == "promotion.json" else self._promoted_by(run),
                  seen=not records)

    def _promoted_by(self, run):
        """Who decided the promotion that left the record of ``run``: a schedule decided by
        itself, and any other was asked for. approval.yaml promotes only what somebody
        approved, whatever started it."""
        if not run:
            return None
        starts = {str(each["id"]): each["event"] for each in self._runs_of("promotion")}
        if str(run) in starts:
            return {"schedule": "automation", "workflow_dispatch": "maintainer"}.get(starts[str(run)])
        approved = str(run) in {str(each["id"]) for each in self._runs_of("approval")}
        return "maintainer" if approved else None

    def _taken_back(self, tag):
        """When this release stopped to be the current one."""
        return [status.read_time(event["time"]) for event in self._all() if event["known"]
                and event["release"] == tag and event["kind"] == "release-taken-back"]

    # --- their tests ---
    def _tests(self):
        folder = os.path.join(self.facts.directory, "builds")
        for name in sorted(os.listdir(folder)):
            tag = name.removesuffix(".json")
            for run in self.facts.json("builds/" + name) if self._counts(tag) else ():
                if run["status"] == "completed":
                    result, tests = CONCLUSIONS.get(run["conclusion"], "no-result"), _tests(run["jobs"])
                    self._add("release-tested", "releases/%s/tested-%d-%d" % (
                        tag, int(run["id"]), int(run["attempt"])), run["ended"],
                              _run(run["id"], run["attempt"]), release=tag, result=result,
                              tests=tests,
                              at=None if result == "passed" else _ended_at(run["jobs"], tests))

    def _lab(self):
        """The runs that tested the files of a release as they are published. One that
        was broken on purpose says something about the test, and one with another graph
        about a release that is not there yet. One of "the newest release" is of no release
        here: nothing that stays says which one that was."""
        published = {row["tag"]: row["published"] for row in self.releases}
        for run in self.facts.json("lab.json"):
            test, created = run["test"], status.read_time(run["created"])
            if test is None or test["fault"] or test["graph"] or run["status"] != "completed":
                continue
            tag = test["version"]       # or "latest", which is no release
            if tag not in published or created < published[tag]:
                continue
            result = CONCLUSIONS.get(run["conclusion"], "no-result")
            if result == "failed" and run["reached"] is False:
                result = "no-result"        # no lab took it, so it tested nothing
            self._add("lab-tested", "releases/%s/lab-%d-%d" % (
                tag, int(run["id"]), int(run["attempt"])), run["ended"],
                      _run(run["id"], run["attempt"]), release=tag, result=result,
                      scenario=test["scenario"] + ("-three-control" if test.get("controls") else ""),
                      network=test["network"])

    # --- what main says ---
    def _changes(self):
        """The merges that moved a pin, or wrote down a decision."""
        self.policy = load_policy(self.facts.repo_path(POLICY))
        self.packages = {entry.name for entry in self.policy if entry.line == "chart"}
        for at, change in enumerate(self.facts.json("changes.json")):
            before = dict(self.found)
            try:
                self._change(change, *(os.path.join(self.facts.directory, "changes", str(at), when)
                                       for when in ("before", "after")))
                wrong = ["%s: %s" % (identity, "; ".join(history.problems(event)))
                         for identity, event in self.found.items()
                         if identity not in before and history.problems(event)]
                if wrong:
                    raise FactError(", ".join(wrong))
            except status.BROKEN as exc:    # an old file that cannot be read stops no other
                self.found = before         # all the events of a merge, or none
                self.missing.append(("commit %s" % str(change.get("commit"))[:10], exc))

    def _change(self, change, before, after):
        """What one of them changed. before, after: the trees with the files."""
        commit, pull = change["commit"], change["pull"] or {}
        more = {"time": change["time"], "by": _decider(pull.get("by")),
                "proof": "%s/pull/%d" % (site.OURS, int(pull["number"])) if pull
                         else "%s/commit/%s" % (site.OURS, commit)}
        key = commit[:10]
        old, new = _pins(before, self.policy), _pins(after, self.policy)
        moved = [{"name": name, "from": start, "to": end, "package": name in self.packages,
                  "step": is_step}
                 for name in sorted({*old, *new})
                 for start, end, is_step in _moved(old.get(name, ()), new.get(name, ()))]
        if moved and old and new:
            self._add("updates-merged", "updates/merged-" + key, changes=moved,
                      prepared=_decider(pull.get("author")), **more)
        self._holds(_rows(os.path.join(before, HOLDS)), _rows(os.path.join(after, HOLDS)), key,
                    more)
        fields = "component", "version", "release"
        for row in _added(before, after, ACCEPTANCES, *fields):
            name, version, tag = _texts(row, *fields)
            identity = "updates/%s/accepted-%s-%s" % (slug(name), slug(version), key)
            self._add("change-accepted", identity, release=tag, name=name, version=version,
                      package=name in self.packages,
                      reason=self._sentence(identity, ACCEPTANCES, fields, [row]), **more)
        for row in _added(before, after, ACKNOWLEDGEMENTS, "advisory"):
            [advisory] = _texts(row, "advisory")
            identity = "advisories/%s/accepted-%s" % (slug(advisory), key)
            self._add("advisory-accepted", identity, advisory=advisory,
                      reason=self._sentence(identity, ACKNOWLEDGEMENTS, ["advisory"], [row]), **more)
        old, new = _given_up_in(before), _given_up_in(after)
        gone = {tag: entry for tag, entry in new.items() if tag not in old}
        blocked = blocked_in(before)
        self._blocks({tag: blocked[tag] for tag in blocked if tag not in gone}, blocked_in(after), key,
                     more)
        for tag in filter(self._counts, gone):
            self._add("release-given-up", "releases/%s/given-up-%s" % (tag, key), release=tag,
                      reason=history.cleaned(gone[tag].reason), replacedBy=gone[tag].replaced_by, **more)

    def _sentence(self, identity, path, fields, rows):
        """What everybody can read of the reason of the entries ``rows``: their own
        sentence, the one of EARLIER, or the one that the same entry of the file ``path``
        got on main since. None: there is none, and the reason itself is not for the
        history."""
        same = {_texts(row, *fields) for row in rows}
        today = [row for row in _rows(os.path.join(self.facts.repo, path)) if _texts(row, *fields) in same]
        own, later = (next(filter(None, (_texts(row, PUBLIC)[0] for row in each)), None)
                      for each in (rows, today))
        return own or EARLIER.get(identity) or later

    def _holds(self, before, after, key, more):
        fields = "component", "version", "expires"
        entries = [{_texts(row, *fields): row for row in rows} for rows in (before, after)]
        # by what that merge said, which is the same for ever: a sentence can come later
        groups = {}
        for (name, version, until), row in entries[1].items():
            if (name, version, until) not in entries[0]:
                groups.setdefault((name, until, _texts(row, "reason", PUBLIC)), []).append(row)
        for (name, until, _), rows in groups.items():
            held = [_texts(row, "version")[0] for row in rows]
            identity = "updates/%s/held-%s-%s" % (slug(name), slug(held[0]), key)
            self._add("update-held", identity, name=name, version=held[0],
                      package=name in self.packages, also=held[1:], until=until,
                      reason=self._sentence(identity, HOLDS, fields, rows), **more)
        still = {entry[:2] for entry in entries[1]}
        for name, version in sorted({entry[:2] for entry in entries[0]} - still):
            self._add("hold-ended", "updates/%s/hold-ended-%s-%s" % (slug(name), slug(version), key),
                      name=name, version=version, package=name in self.packages, **more)

    def _blocks(self, before, after, key, more):
        for tag in sorted(set(before) | set(after)):
            if self._counts(tag) and (tag in before) != (tag in after):
                if tag in after:
                    self._add("release-blocked", "releases/%s/blocked-%s" % (tag, key), release=tag,
                              replacedBy=after[tag], **more)
                else:
                    self._add("release-unblocked", "releases/%s/unblocked-%s" % (tag, key),
                              release=tag, **more)

    # --- what was red ---
    def _tickets(self):
        self.tickets = []
        for ticket in self.facts.json("tickets.json"):
            body = (ticket["body"] or "").replace("\r", "")
            jobs = [job for job in status.MARKER.findall(body) if history.name(job)]
            if not jobs:
                continue
            if ticket["main"] is False:     # somebody tried the workflow out on a branch
                continue
            number, job = int(ticket["number"]), jobs[0]
            opened, closed = (each and status.read_time(each)
                              for each in (ticket["opened"], ticket["closed"]))
            self.tickets.append((job, opened, closed))
            if ticket["main"] is None:
                continue
            about = {}      # of its first text: later runs write what they found into it
            for reason in re.findall(r"^- (.*\S)", (ticket["first"] or "").replace("\r", ""), re.M):
                kind = status.reason_kind(reason)[0]
                about[kind] = about.get(kind, 0) + 1
            proof = "%s/issues/%d" % (site.OURS, number)
            self._add("problem-opened", "problems/%d/opened" % number, opened, proof, job=job,
                      about=about)
            if closed:
                self._add("problem-closed", "problems/%d/closed-%s" % (
                    number, closed.strftime("%Y%m%d-%H%M%S")), closed, proof,
                          by=_decider(ticket["closedBy"]), job=job, since=history.write_time(opened))

    def _runs(self):
        """The jobs that failed and left no ticket. The tests in the lab are told with
        their release."""
        if self.tickets is None:
            raise FactError("nobody knows which runs left a ticket")
        for job, _ in status.MACHINES:
            if job != "lab" and os.path.exists(os.path.join(self.facts.directory,
                                                            "runs-%s.json" % job)):
                self._runs_that_failed(job)

    def _runs_of(self, job):
        return self.facts.json("runs-%s.json" % job)["runs"]

    def _runs_that_failed(self, job):
        events = status.EVENTS[:1 if job in status.SCHEDULED else None]
        runs = sorted((status.read_time(run["created"]), int(run["id"]), run)
                      for run in self._runs_of(job)
                      if run["event"] in events and run["conclusion"] in status.RESULT)
        # with more runs than these, nobody knows whether the first one is the first red
        good = True if self.facts.json("runs-%s.json" % job)["complete"] else None
        # {the run that failed: when}. GitHub's list has the last attempt of a run only, so
        # one that failed and passed when it was started again is a red of the history alone
        began, passed = self._red_runs(job), []
        for created, number, run in runs:
            if job == "cluster" and not last_runs.cluster_track_is_due(run["event"], created.date()):
                continue
            ended = status.read_time(run["ended"])
            if run["conclusion"] == "success":
                passed.append((ended, number))
            elif good and not self._has_a_ticket(job, created, ended):
                began.setdefault(number, ended)
                self._add("problem-opened", "problems/run-%d/opened" % number, ended, _run(number),
                          job=job, about={})
            good = run["conclusion"] == "success"
        for first, since in began.items():
            ends = [(ended, number) for ended, number in passed if number >= first and ended >= since]
            if ends:
                ended, number = min(ends)
                self._add("problem-closed", "problems/run-%d/closed" % first, ended, _run(number),
                          by="automation", job=job, since=history.write_time(since))

    def _red_runs(self, job):
        """{run: when it failed} of the runs of ``job`` that the history has as a red. An end
        that it has too is there already, and is not added again."""
        found = {}
        for event in self.known:
            run = re.fullmatch(r"problems/run-(\d+)/opened", event["id"])
            if run and event["known"] and event["data"]["job"] == job:
                found[int(run.group(1))] = status.read_time(event["time"])
        return found

    def _has_a_ticket(self, job, created, ended):
        return any(job == of and opened <= ended + TICKET_AFTER and (closed is None or closed >= created)
                   for of, opened, closed in self.tickets)

    def _declined(self):
        for pull in self.facts.json("declined.json"):
            if pull["by"] == "person":      # the bot closes the one that has nothing left
                number = int(pull["number"])
                self._add("updates-declined", "updates/declined-%d" % number, pull["closed"],
                          "%s/pull/%d" % (site.OURS, number), by="maintainer",
                          what=history.cleaned(str(pull["title"]).removeprefix("chore(pins): ")))


def _result(conclusion):
    return "not-known" if conclusion in STOPPED else status._result(conclusion)


def _tests(jobs):
    """[{name, from, result}] of the tests among the jobs of a build. One that was
    skipped was not needed for this kind of release."""
    found = []
    for name, pattern in status.TESTS:
        for job in jobs:
            match = re.match(pattern, str(job["name"]))
            if match:
                start = match.groupdict().get("from")
                found.append((name, start if history.release(start) else None,
                              _result(job["conclusion"])))
    for name in status.PUBLISHED:       # each may be many jobs, and the worst one counts
        results = {_result(job["conclusion"]) for job in jobs
                   if str(job["name"]).split(" / ")[0] == name}
        found += [(name, None, result) for result in ("failed", "not-known", "passed")
                  if result in results][:1]
    return [{"name": name, "from": start, "result": result} for name, start, result in found
            if result in ("passed", "failed", "not-known")]


def _ended_at(jobs, tests):
    """Where a build that did not pass ended, or None: no job says it."""
    results = {test["result"] for test in tests}
    if "failed" in results:
        return "tests"
    ended = {str(job["name"]) for job in jobs if status._result(job["conclusion"]) == "failed"}
    if ended and ended <= PUBLISHERS:
        return "publication"
    return "tests" if "not-known" in results else "build" if ended else None


def _pins(root, policy):
    """{component: [its version, *the steps of its upgrade path]} of a tree, {} when it has
    no pins. A pin that is not where ``policy``, the one of today, has it is looked for where
    the policy of the tree itself has it."""
    if not os.path.exists(os.path.join(root, "bootc/Containerfile")):
        return {}
    components, pins = load_pinned(lambda path: os.path.join(root, path)), {}
    places = _places(root)
    for entry in policy:
        for there in filter(None, (entry.pins, places.get(entry.name))):
            try:
                pins[entry.name] = [history.cleaned(version, 60) for version in (
                    read_pin(components, there[0])[0],
                    *(version for _, version in read_steps(components, entry._replace(pins=there))))]
                break
            except PinError:
                continue        # when it is in no place, it was not part of k4all then
    return pins


def _places(root):
    """{component: its pins} as the policy of a tree itself says, {} when it has none."""
    path = os.path.join(root, POLICY)
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as fh:
        return {name: entry["pins"] for name, entry in yaml.safe_load(fh)["components"].items()}


def _bare(version):
    """A version without its v: the same one can be written both ways in two places."""
    return version and version.removeprefix("v")


def _minor(version):
    """The first two numbers of a version, or None."""
    found = re.match(r"(\d+\.\d+)\.", _bare(version), re.A)
    return found and found.group(1)


def _moved(old, new):
    """[(from, to, whether it is a step of the upgrade path)] of what changed between two
    values of _pins. A step that is gone and a new one are one change when they are the only
    ones of the same minor: nothing says it of any others."""
    pins = [(*old[:1], None)[0], (*new[:1], None)[0]]
    gone, come = ([each for each in one[1:] if _bare(each) not in map(_bare, other[1:])]
                  for one, other in ((old, new), (new, old)))
    rows = [(*pins, False)] * (_bare(pins[0]) != _bare(pins[1]))
    for minor in dict.fromkeys(map(_minor, gone + come)):
        out, into = ([each for each in steps if _minor(each) == minor] for steps in (gone, come))
        if minor and len(out) == len(into) == 1:
            rows.append((*out, *into, True))
        else:
            rows += [(each, None, True) for each in out] + [(None, each, True) for each in into]
    return rows


def _added(before, after, path, *key):
    """The entries of the file ``path`` that only ``after`` has."""
    there = {_texts(row, *key) for row in _rows(os.path.join(before, path))}
    return [row for row in _rows(os.path.join(after, path)) if _texts(row, *key) not in there]


def _given_up_in(root):
    """{version: its GivenUp} of releases.yaml in the tree ``root``."""
    path = os.path.join(root, cluster_patches.RELEASES)
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as fh:
        return given_up.read(yaml.safe_load(fh))


def blocked_in(root):
    """{version: the release that came in its place, or None} of the ones that
    releases.yaml blocks."""
    path = os.path.join(root, cluster_patches.RELEASES)
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as fh:
        doc = yaml.safe_load(fh)
    found = {}
    for row in (doc.get("releases") or []) + (doc.get("clusterPatches") or []):
        if row.get("blocked") is True:
            instead = row.get("takenOverBy") or row.get("fixedBy")
            found[str(row["version"])] = instead if history.release(instead) else None
    return found
