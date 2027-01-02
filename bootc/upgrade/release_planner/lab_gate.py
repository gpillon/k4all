# SPDX-License-Identifier: GPL-3.0-or-later
"""The lab test of a candidate (k4all#259): which release needs it, what it
runs, and which run of lab.yaml is one. Used by `promote`, `lab-due` and `lab`.
For people: docs/lab-tests.md, "The lab test of a candidate".

The lab's result comes from the lab's own run and from nowhere else. The lab
machine belongs to somebody else, and every job of a run can upload an artifact
of any name. So this is who says what:

  GitHub      that the run was started by dispatch on main; its title, which
              lab.yaml makes of the inputs (run-name): the scenario, the version,
              three control planes, Cilium, the fault, and whether somebody gave a
              graph; its times, and its conclusion
  the job     `report` of the run, on a hosted runner, writes the artifact
              check-result-lab with one file, lab.json (check_result() below): the
              other inputs of the run, and what came out. It is green only when
              the test passed
  the lab     its own result.json, which that job reads

A run counts for a candidate only when its title and its other inputs are those of
TESTS. A run that says `passed` counts only when GitHub says that the whole run was
green.

A release that changes something about Cilium needs two tests, one on a cluster with
Calico and then the same one on a cluster with Cilium (tests_of() below). Every other
one needs the first. A class in CONTROLS_FOR needs one more, the last: on three control
planes behind kube-vip. A minor needs all three (tests_for() below). What a release changes about Cilium depends on where a cluster comes from: v2.8.2 can
follow v2.8.0, and then a cluster gets what v2.8.1 changed too. So it is counted from the
oldest release that takes the candidate in one step, and from Latest (steps_to() below).

Facts, written by promote-facts.sh for each candidate TAG:

  TAG/lab/runs.json   the runs of lab.yaml since TAG was published, on every
                      branch, with the names of GitHub's API: [{id,
                      display_title, event, head_branch, status, conclusion,
                      run_attempt, run_started_at, updated_at, html_url}]
  TAG/lab/ID.json     the lab.json of a run that may count, when it left one
  TAG/lab/ID-jobs.json
                      the jobs of such a run that did not end yet: [{name,
                      labels, runner_name}]
  TAG/release.json    the assets of the release (promotion.py)
  TAG/upgrade-graph.json
                      the graph that TAG publishes: which releases take it in one step
  TAG/k4all-release.yaml, and SINCE/k4all-release.yaml with SINCE/release.json
                      the release manifests: what the candidate moves. SINCE is each
                      release of steps_to(), which `lab-since` prints for the script
  TAG/since/SINCE/operator.json
                      when the two have another k4all-operator, GitHub's comparison
                      of its two tags: {from, to, status, files: [{filename,
                      previous_filename, patch}]}. A gap is no red reason here: the
                      release is then tested with Cilium too
  TAG/since/SINCE/image.json
                      the same of k4all's own tags, for a release with an image: from
                      the release whose image a cluster on SINCE runs
"""

import collections
import datetime
import hashlib
import os
import re

from release_planner import one_line, policy, versions
from release_planner.facts import FactError, read_file

LAB = "lab"
ALWAYS, BY_COMPONENT = "always", "by component"
# Which class needs a green lab test. To let a cluster patch that changes only
# cert-manager, MetalLB or Traefik go without (k4all#230, decision 3), change the
# word for `cluster` to BY_COMPONENT: that is all. Which components they are is
# data, `lab: false` in bump-policy.yaml. The maintainer decides when.
NEEDS_LAB = {"cluster": ALWAYS, "node": ALWAYS}
# The networks that lab.yaml can give a cluster (its input `cni`). The first one is what
# k4all has without a choice, and no title names it.
CALICO, CILIUM = "calico", "cilium"
# And a test of its own, with Calico, on a cluster of another layout.
CONTROLS = "three-control"
WITH = {CALICO: "", CILIUM: " with Cilium", CONTROLS: " on three control planes"}
# The classes whose releases need that one too. () is the switch turned off: nothing starts
# that test, and no release waits for it or is held by it. A green one that somebody started
# by hand is told all the same. ("node",) turns it on for every release with an image: each
# of them reboots one control plane after the other. A cluster patch reboots none, and
# k4all-upgrade refuses one that moves kube-vip or Kubernetes.
CONTROLS_FOR = ()
# A minor needs all of WITH, whatever is said above: each node of every cluster goes through
# it (ADR-0001), and it brings another Kubernetes minor or another Fedora (k4all#265).
THREE_CONTROL = "lab-3control"      # the size of lab.yaml
# A release that moves one of these is tested on a cluster with Cilium too. What else the
# lab does not have (Multus, Argo CD, ...) is only listed as NOT TESTED.
OF_CILIUM = ("cilium", "cilium-cli")
# k4all-operator sets the values of Cilium. A new one can change them, and the
# manifest then only says that there is a new operator. So what changed between its
# two tags is searched for this word, in any case. What is ASIDE changes no cluster.
# The same for the image's own files: they open the firewall for Cilium, and restart its
# agents. There a pod's interface can be the only word, "lxc+". The release manifest is
# one of them, and its entries are compared above.
OPERATOR, ABOUT = "k4all-operator", re.compile(r"cilium|lxc[+*.]", re.IGNORECASE)
IMAGE, IN_THE_IMAGE = "image", ("bootc/overlay/", "bootc/systemd/", "bootc/Containerfile")
ASIDE = re.compile(r"(_test\.go|\.md)$|(^|/)(tests?|testdata|docs)/")
MOST_FILES = 300                # GitHub lists no more, and does not say that there are more
NAMED = 5                       # files in the reason

# What the lab runs for a candidate of each class: inputs of lab.yaml. A cluster
# patch starts from its image release (the default of `start`). A release with an
# image hops from the newest release or cluster patch before it and from its minFrom:
# lab.yaml reads both in the graph of the release, whose sha256 is in the result.
TESTS = {
    "cluster": {"scenario": "sync", "size": "lab-3node", "workloads": "ceph-vm", "via": "operator"},
    "node": {"scenario": "hop", "size": "lab-3node", "workloads": "ceph-vm", "start": "both"},
}
DEFAULTS = {"workloads": "none", "start": "", "via": "command", "fault": "none", "graph": "",
            "cni": CALICO}
# The run-name of lab.yaml.
TITLE = "Lab: %(scenario)s of %(version)s%(controls)s%(cni)s%(graph)s%(fault)s"
LATEST = "the newest release"
TITLE_RE = re.compile(r"Lab: \w+ of (?P<version>v[^\s,]+|%s)"
                      r"(?P<controls>, on three control planes)?(, with Cilium)?(, with another graph)?(, broken on purpose: \S+)?" % LATEST)
# The inputs that the title does not say: lab.json does.
UNNAMED = ("size", "workloads", "start", "via")

GRAPH, MANIFEST = "upgrade-graph.json", "k4all-release.yaml"
# The published files that the lab uses. The image is in the graph, by digest.
FILES = {"cluster": (GRAPH, MANIFEST), "node": (GRAPH,)}

# What a result says. Only the first two are about the release.
PASSED, FAILED = "passed", "failed"
NO_LAB = "no-lab"               # no lab took the job, and GitHub dropped it
NO_START = "no-start"           # red before the candidate had any part in it
INCOMPLETE = "incomplete"       # green, and a check that a release needs is not there, or a WARN
ERROR = "error"                 # no clear answer
# After the first run without an answer one more starts by itself, and no third.
TRIES = 2
# GitHub drops a job after 24 hours in the queue. A run that ended sooner without
# a lab was cancelled by somebody, and that is a try.
DROPPED = datetime.timedelta(hours=23)

# The checks of result.json without which a green run is no lab test of a
# release: `node` on every node, the others where they are named.
ON_NODES = ("boots", "image", "release", "manifest", "node", "apiserver", "upgrade-status",
            "up-to-date", "pods", "systemd", "avc")
AT_THE_END = ("nodes", "pdb", "readiness-after", "ceph-rollout", "ceph", "kubevirt", "guest", "ceph-crash")
CHECKS = {
    "sync": {"node": ON_NODES + ("evidence", "no-reboot", "sync-status"),
             "control": ("cluster-sync", "sync-asked"),
             "cluster": AT_THE_END + (
                 "evidence", "sync", "sync-readiness", "cluster-release", "operator-release",
                 "conditions", "components", "no-drain", "ceph-sync")},
    "hop": {"node": ON_NODES,
            "control": (),
            "cluster": AT_THE_END + ("readiness-before", "hop", "cluster-upgrade", "ceph-hop",
                                     "old-image", "old-image-avc")},
}
NODES = {"lab-3node": ("control", "worker1", "worker2"), "lab-2node": ("control", "worker1"),
         "lab-3small": ("control", "worker1", "worker2"),
         THREE_CONTROL: ("control", "control2", "control3")}
# Here a WARN is not good enough, because no person reads it before the release goes
# out: the operator never checked the cluster before the sync; Rook, KubeVirt or CDI did
# not finish their own update in time; the guest stood still, or a migration of it failed;
# a crash of Ceph; a label that the policy does not know (selinux-label is there only when it
# found one); or, in a hop, nobody knows whether the new components run on the nodes that
# still have the old image, or SELinux denied them something there.
# Every other WARN of the lab, and why it does not stop a release: docs/lab-tests.md,
# "What a WARN means for a release".
MUST_PASS = {"sync-readiness", "ceph-rollout", "kubevirt", "guest", "selinux-label", "ceph-crash",
             "old-image", "old-image-avc"}
# What a cluster with Cilium has too (lab-cni-checks.py). A probe that nobody could ask is
# a WARN. The last two may be one in a hop, where the one who looks reboots too. In a sync
# cni-agents must PASS: each agent that was replaced was seen, or none was. And cni-new-pod
# when Cilium itself moves. Else no agent has to restart, and then no pod had to wait.
WITH_CILIUM = ("cni", "cni-service", "cni-policy", "cni-ingress", "cni-guest", "cni-new-pod", "cni-agents")
MUST_PASS |= set(WITH_CILIUM[:-2])
# What three control planes have too (lab-control-checks.py). etcd-members is a WARN when a
# member went away and no hop asked it to, or when nobody saw one go away in a hop.
WITH_CONTROLS = ("controls", "api-address", "etcd-members", "ingress-nodes")
MUST_PASS |= set(WITH_CONTROLS)

# word: PASSED, FAILED, or None without an answer. run: the run that says so, else
# the last one that counts. ended: how that one ended. open: a run that did not
# end yet. again: the newest of them that is this test. at_work: the one that a lab
# works on now, for this test. tries: the runs without an answer that a lab could
# have given.
Look = collections.namedtuple("Look", "word run result ended open again at_work tries")

# What `promote` says of the lab test, for programs: they read no sentence.
WAITING = "waiting"             # no lab has tested it, and that is no fault of the release
RUNNING = "running"             # a lab tests it now
RED = "red"                     # the test failed
GREEN = "green"
NOT_NEEDED = "not-needed"

# The check of each test, in the results of a promotion.
CHECK = {CALICO: LAB, CILIUM: LAB + "-cilium", CONTROLS: LAB + "-" + CONTROLS}

# red: the reasons that nobody can wait away. missing: the reasons for what has no
# result yet. green: [{check, result, run}]. lines: what else there is to say. state:
# the same for a program, or None when it is not known.
Verdict = collections.namedtuple("Verdict", "red missing green lines state")


# --- the run ----------------------------------------------------------------------
def title_of(inputs):
    """The title that GitHub gives a run of lab.yaml with these inputs."""
    values = dict(DEFAULTS, **inputs)
    fault = values["fault"]
    return TITLE % dict(values, version=values["version"] or LATEST,
                        controls="," + WITH[CONTROLS] if values.get("size") == THREE_CONTROL
                        and values["scenario"] != "smoke" else "",
                        cni="," + WITH[values["cni"]] if WITH[values["cni"]] else "",
                        graph=", with another graph" if values["graph"] else "",
                        fault="" if fault == "none" else ", broken on purpose: " + fault)


def inputs_of(kind, version, cni=CALICO):
    """The inputs of lab.yaml for the test of the candidate ``version``. ``cni``: a key of
    WITH. On three control planes a hop starts from one release only, the newest one with an
    image before it: they have no golden disks, so each start is an install."""
    inputs = dict(TESTS[kind], version=version)
    if cni == CONTROLS:
        inputs["size"] = THREE_CONTROL
        inputs.pop("start", None)
    elif cni != CALICO:
        inputs["cni"] = cni
    return inputs


def unnamed(kind, cni=CALICO):
    """What the lab test of a candidate has for the inputs that no title says."""
    values = dict(DEFAULTS, **inputs_of(kind, "", cni))
    return {key: values[key] for key in UNNAMED}


def by_hand(kind, version, cni):
    return "gh workflow run lab.yaml --ref main" + "".join(
        " -f %s=%s" % item for item in inputs_of(kind, version, cni).items())


def is_minor(version, latest):
    """Whether ``version`` is of a newer stream than ``latest``. The numbers decide, as they do
    for the nodes, and not the `kind` that somebody wrote."""
    new, old = versions.release_key(version), versions.release_key(latest)
    return bool(new and old) and new[:2] > old[:2]


def tests_for(kind, minor=False):
    """The tests that count for a candidate of this class: the keys of WITH, without the one
    on three control planes while the switch is off. A minor needs that one always."""
    return [cni for cni in WITH if cni != CONTROLS or minor or kind in CONTROLS_FOR]


def _is_spare(run, kind, minor):
    """Whether the run is on three control planes and no release of this class waits for that.
    It holds no other test back."""
    match = TITLE_RE.fullmatch(run["display_title"])
    return bool(match and match["controls"]) and CONTROLS not in tests_for(kind, minor)


def can_run(repo_path, cni):
    """Whether lab.yaml of this tree can run that test: it has the size with three control
    planes, or the test needs none (k4all#437)."""
    try:
        with open(repo_path(".github/workflows/lab.yaml"), encoding="utf-8") as fh:
            return cni != CONTROLS or THREE_CONTROL in fh.read()
    except OSError:
        return cni != CONTROLS


def version_of(title):
    """The version that a title names, or None for a title that is not one of
    lab.yaml on main today."""
    match = TITLE_RE.fullmatch(title)
    return match and match["version"]


def test_of(run):
    """(kind, version, cni) when ``run``, as GitHub's API gives it, has the name of a
    lab test of a candidate, else None. Its other inputs are in its lab.json."""
    if (run["event"], run["head_branch"]) != ("workflow_dispatch", "main"):
        return None
    version = version_of(run["display_title"])
    return next(((kind, version, cni) for kind in TESTS for cni in WITH
                 if version and run["display_title"] == title_of(inputs_of(kind, version, cni))), None)


# --- what the job `report` writes ---------------------------------------------------
LONGEST = 300       # characters of a text of the lab


def _short(text):
    """A text of the lab, for the log and the report of the promotion."""
    text = one_line(str(text))
    return text if len(text) <= LONGEST else text[:LONGEST - 4] + " ..."


def _component(text):
    """The component of a line of the check `component`."""
    return str(text).split()[0].rstrip(":") if str(text).split() else ""


def missing_checks(result, cni=CALICO):
    """What a green result.json of a hop or a sync does not have, and a lab test
    of a release needs: [text]."""
    found = {}
    for check in result.get("checks") or []:
        found.setdefault((check.get("node"), check.get("name")), []).append(check)
    needed = CHECKS[result["scenario"]]
    wanted = [(node, name) for node in NODES[result["size"]] for name in needed["node"]]
    wanted += [(node, name) for node in ("control", "cluster") for name in needed[node]]
    wanted += [("cluster", name) for name in {CILIUM: WITH_CILIUM, CONTROLS: WITH_CONTROLS}.get(cni, ())]
    gone = ["%s: %s" % place for place in wanted if place not in found]
    gone += ["%s: %s: %s" % (check["node"], check["name"], check.get("text"))
             for check in result.get("checks") or []
             if check.get("name") in MUST_PASS and check.get("result") != "PASS"]
    if result["scenario"] == "hop" and not any(
            move.get("by") == "drain" for move in result.get("migrations") or []):
        gone.append("cluster: guest: no drain had to move it")
    if result["scenario"] == "sync" and not any(
            check.get("result") == "PASS" for check in found.get(("cluster", "component"), [])):
        gone.append("cluster: component: no component that the cluster patch changes was compared")
    network = CILIUM if cni == CILIUM else CALICO
    if result.get("cni", CALICO) != network:
        gone.append("the lab made a cluster with %s, not %s" % (result.get("cni", CALICO), network))
    if cni == CILIUM:
        gone += ["cluster: component: %s" % text for text in not_compared(result)
                 if _component(text) in OF_CILIUM]
    if cni == CILIUM and result["scenario"] == "sync":
        moves = any(check.get("result") == "PASS" and _component(check.get("text")) == "cilium"
                    for check in found.get(("cluster", "component"), []))
        gone += ["cluster: %s: %s%s" % (name, check.get("text"), more)
                 for name, more in [("cni-agents", "")] + [("cni-new-pod", ", and Cilium has a new version")] * moves
                 for check in found.get(("cluster", name), []) if check.get("result") != "PASS"]
    return gone


def _began(result):
    """Whether the candidate had a part in what is red. The lab installs an older
    release, and Ceph and the guest on it. It says `start` when that cluster is
    ready, and `can-start` when it never was: from then on the cluster reads the
    candidate's graph."""
    return any(check.get("node") == "cluster" and (check.get("name"), check.get("result")) in (
        ("start", "PASS"), ("can-start", "FAIL")) for check in result.get("checks") or [])


def not_compared(result):
    """The components that the release changes and this lab does not have: a
    green test says nothing about them."""
    return [check.get("text") for check in result.get("checks") or []
            if (check.get("node"), check.get("name"), check.get("result"))
            == ("cluster", "component", "WARN")]


def check_result(run, inputs, outcome, results, files):
    """lab.json for a run with the name of the lab test of a candidate. ``inputs``:
    {name: text} of the run, for UNNAMED. ``outcome``: of `lab`. ``results``: the
    result.json of each lab job, or None. ``files``: {asset: the sha256 of what the
    lab got}, without what is not known. A run with other inputs than those of
    TESTS is a test for a person: it is not looked at any closer."""
    kind, version, cni = test_of(run)
    asked = {key: inputs[key] for key in UNNAMED}
    missing = []
    if outcome == PASSED and asked == unnamed(kind, cni):
        missing = [text for result in results for text in missing_checks(result, cni)]
        if missing:
            outcome = INCOMPLETE
    elif outcome == FAILED:
        red = [result for result in results if result and not result["passed"]]
        if red and not any(_began(result) for result in red):
            outcome = NO_START
    elif outcome == ERROR and any(result and result.get("sync") and not result["sync"]["passed"]
                                  for result in results):
        outcome = NO_START      # red in the sync to the cluster patch that the hop starts from
    return {"check": LAB, "version": version, "result": outcome,
            "assets": {name: "sha256:" + files[name] for name in FILES[kind] if files.get(name)},
            "run": run["html_url"], "attempt": run["run_attempt"],
            "scenario": TESTS[kind]["scenario"], **asked,
            "starts": [_short(result.get("start")) for result in results if result],
            "missing": [_short(text) for text in missing],
            "notCompared": list(dict.fromkeys(
                _short(text) for result in results if result for text in not_compared(result)))}


# --- what the runs say ----------------------------------------------------------------
def _time(text):
    time = datetime.datetime.fromisoformat(text)
    if time.tzinfo is None:
        raise ValueError("%r has no time zone" % text)
    return time


def _read_runs(facts, version):
    """The runs, the newest first, with their times."""
    name = "%s/lab/runs.json" % version
    runs = facts.json(name)
    try:
        if not isinstance(runs, list):
            raise TypeError
        for run in runs:
            for key in ("display_title", "event", "head_branch", "status", "html_url"):
                if not isinstance(run[key], str):
                    raise TypeError
            run["began"], run["took"] = _time(run["run_started_at"]), \
                _time(run["updated_at"]) - _time(run["run_started_at"])
            run["conclusion"], run["run_attempt"] = run["conclusion"], int(run["run_attempt"])
        return sorted(runs, key=lambda run: (run["began"], int(run["id"])), reverse=True)
    except (KeyError, TypeError, ValueError):
        raise FactError("%s is not a list of runs of GitHub's API" % name) from None


def _files(facts, version, kind):
    """({asset: sha256} of the files that the lab uses, when the newest of them
    was uploaded). An asset that is not there is a red reason of `promote`."""
    name = "%s/release.json" % version
    try:
        assets = [asset for asset in facts.json(name)["assets"] if asset["name"] in FILES[kind]]
        return {asset["name"]: asset["digest"] for asset in assets}, max(
            (_time(asset["created_at"]) for asset in assets), default=None)
    except (KeyError, TypeError, ValueError):
        raise FactError("%s is not a release of GitHub's API" % name) from None


def _left(facts, version, run):
    """The lab.json of the run, or None when it left none that can be used."""
    name = "%s/lab/%s.json" % (version, run["id"])
    if not os.path.exists(os.path.join(facts.directory, name)):
        return None
    try:
        result = facts.json(name)
    except FactError:
        return None
    if not isinstance(result, dict) or not isinstance(result.get("assets"), dict) or \
            (result.get("check"), result.get("version")) != (LAB, version) or \
            result.get("attempt") != run["run_attempt"]:
        return None
    return result


def _at_work(facts, version, run):
    """Whether a lab works on the run. One that waits in the queue has no machine
    for its lab job, and neither has the second hop while the first one has ended. False
    also when that is not known: nothing depends on it but the word for people."""
    try:
        return any("k4all-lab" in job["labels"] and bool(job["runner_name"]) and job["status"] != "completed"
                   for job in facts.json("%s/lab/%s-jobs.json" % (version, run["id"])))
    except (FactError, KeyError, TypeError):
        return False


def _how_it_ended(run, result, files):
    if result is None:
        # GitHub keeps no lab job for more than ten hours: this one waited.
        return NO_LAB if run["took"] >= DROPPED else ERROR
    word = result.get("result")
    if word == NO_LAB:
        return NO_LAB if run["took"] >= DROPPED else ERROR
    if word in (PASSED, FAILED) and any(result["assets"].get(name) != files.get(name)
                                        for name in set(files) | set(result["assets"])):
        return ERROR
    if word == PASSED:
        return PASSED if run["conclusion"] == "success" and files else ERROR
    return word if word in (FAILED, NO_START, INCOMPLETE) else ERROR


def look(facts, version, kind, cni=CALICO, minor=False):
    """What the lab says of the candidate, in that test (a key of WITH): a Look. Of
    several answers the newest one counts. A run that began before the files of the
    release were uploaded is about other files. FactError."""
    runs, this = _read_runs(facts, version), (kind, version, cni)
    files, uploaded = _files(facts, version, kind)
    # One whose title says nothing may be for this version too.
    unfinished = next((run for run in runs if run["status"] != "completed" and not _is_spare(run, kind, minor)
                       and version_of(run["display_title"]) in (None, version)), None)
    tests = [run for run in runs if run["status"] != "completed" and test_of(run) == this]
    again = next(iter(tests), None)
    at_work = next((run for run in tests if _at_work(facts, version, run)), None)
    last, how, tries = None, None, 0
    for run in runs:
        if run["status"] != "completed" or test_of(run) != this or \
                (uploaded and run["began"] <= uploaded):
            continue
        result = _left(facts, version, run)
        if result and any(result.get(key) != text for key, text in unnamed(kind, cni).items()):
            continue        # with fewer nodes, or without Ceph: a test for a person
        ended = _how_it_ended(run, result, files)
        if ended in (PASSED, FAILED):
            return Look(ended, run, result, ended, unfinished, again, at_work, tries)
        tries += ended != NO_LAB
        if last is None:
            last, how = run, ended
    return Look(None, last, None, how, unfinished, again, at_work, tries)


HOW = {NO_LAB: "no lab took it",
       NO_START: "it was red before the candidate had a part in it",
       INCOMPLETE: "it was green, and checks that a release needs are missing or only a WARN",
       ERROR: "it left no clear answer"}


NO_CONTROLS = ("lab.yaml on main has no size %s, so nothing can run it. Merge the change that brings that "
               "size first (k4all#437)" % THREE_CONTROL)


def _why_waiting(found, kind, version, cni, turn=True, can=True):
    """``turn``: whether the tests before this one are green. ``can``: whether lab.yaml can run it."""
    if found.open:
        return "a lab run did not end yet (%s)" % found.open["html_url"]
    if not can:
        return NO_CONTROLS
    if found.run is None:
        return "no lab run of it began yet. " + (
            "lab-candidate.yaml starts one" if turn else
            "It starts when the others are green" if cni == CONTROLS else
            "It starts when the one with Calico is green")
    last = "the last lab run gave no result: %s (%s)" % (HOW[found.ended], found.run["html_url"])
    if found.tries < TRIES:
        return last + ". Another one starts by itself"
    return ("%s. It was try %d, and no other one starts by itself. Look at the run, then: %s"
            % (last, found.tries, by_hand(kind, version, cni)))


def _in_the_operator(path):
    return not ASIDE.search(path)


def _in_the_image(path):
    return path.startswith(IN_THE_IMAGE) and path != policy.MANIFEST and not ASIDE.search(path)


def steps_to(graph, version, latest):
    """[(release, image)] that ``version`` is compared with, the oldest first: the oldest
    release from which a cluster takes ``version`` in one step, so with all that the ones
    between them changed, and ``latest``, which can have what ``version`` takes back.
    One that is blocked counts too: a cluster that has it gets out of it with this step,
    and the lab starts from it (lab_hops() of bootc/tests/vm/vm-graph.py).
    ``image``: the release whose image the nodes have there, or None for a cluster patch,
    which has none to compare. Which step a cluster takes is k4all-upgrade's own choice in
    ``graph``, the upgrade graph that ``version`` publishes. ValueError."""
    tool = versions.tool()
    key = tool.parse_version(version)
    releases = [release for release in tool.load_graph(graph) if release.key <= key]
    patches = [patch for patch in tool.load_cluster_patches(graph, releases) if patch.key <= key]
    images = {patch.version: patch.image_release for patch in patches}

    def takes(release):
        if version in images:
            after = tool.next_cluster_patch(patches, release.version, release.version)
            return after is not None and after.version == version
        try:
            return [hop.version for hop in tool.plan_path(releases, release.version, version)] == [version]
        except tool.NoPathError:
            return False

    oldest = next((release.version for release in releases if release.key < key and takes(release)), None)
    if not oldest and version not in [release.version for release in releases if not release.blocked]:
        raise ValueError("it offers no cluster %s" % version)
    return [(release, None if version in images else images.get(release, release))
            for release in sorted({oldest or latest, latest}, key=tool.parse_version)]


def _steps(facts, version, latest):
    name = "%s/%s" % (version, GRAPH)
    graph = facts.json(name)
    try:
        return steps_to(graph, version, latest)
    except (KeyError, TypeError, AttributeError, ValueError) as exc:
        raise FactError("%s does not say from which releases a cluster takes %s: %s"
                        % (name, version, exc)) from None


def _about_cilium(facts, name, part, counts, repository, old, new):
    """What a new ``part`` of the release says about Cilium, or None when it says
    nothing new. ``name``: GitHub's comparison of its tags ``old`` and ``new``, of
    which only the files count that ``counts`` takes. What is not known is not
    nothing."""
    which = "%s %s -> %s" % (repository, old, new)
    try:
        compared = facts.json(name)
        files = [(file["filename"], file.get("previous_filename") or "", file.get("patch"))
                 for file in compared["files"]]
        if (compared["from"], compared["to"], compared["status"]) != (old, new, "ahead") \
                or len(files) >= MOST_FILES:
            raise ValueError
        found = [name if patch or ABOUT.search(name + before)
                 else "%s (GitHub does not show its change)" % name
                 for name, before, patch in files
                 if (counts(name) or before and counts(before))
                 and (not patch or ABOUT.search("\n".join((name, before, patch))))]
    except (FactError, KeyError, TypeError, AttributeError, ValueError):
        return ("has an %s that may change something about Cilium (%s: GitHub's comparison of "
                "the two cannot be used)" % (part, which))
    if not found:
        return None
    more = " and %d more" % len(found[NAMED:]) if found[NAMED:] else ""
    return "has an %s that changes something about Cilium (%s: %s%s)" % (
        part, which, ", ".join(found[:NAMED]), more)


def _moves_cilium(facts, version, since, image):
    """What the candidate changes about Cilium for a cluster on ``since``: [text].
    ``image`` as in steps_to(). FactError."""
    before, after = _spec(facts, since), _spec(facts, version)
    old, new = (str((spec["components"].get(OPERATOR) or {}).get("version")) for spec in (before, after))
    moved = changes(before, after)
    whys = ["moves " + " and ".join(name for name in moved if name in OF_CILIUM)] \
        if set(moved) & set(OF_CILIUM) else []
    compared = "%s/since/%s/" % (version, since)
    said = [_about_cilium(facts, compared + "operator.json", "operator", _in_the_operator,
                          OPERATOR, old, new) if OPERATOR in moved else None,
            _about_cilium(facts, compared + "image.json", IMAGE, _in_the_image, "k4all",
                          image, version) if image else None]
    return whys + [text for text in said if text]


def tests_of(facts, version, latest):
    """({cni} of the networks that the lab tests the candidate with, why Cilium is one of
    them, or None). FactError."""
    if is_minor(version, latest):
        return [CALICO, CILIUM], ("%s is a minor: it needs a lab test with each of the two networks, and one on "
                                  "three control planes" % version)
    for since, image in _steps(facts, version, latest):
        whys = _moves_cilium(facts, version, since, image)
        if whys:
            return [CALICO, CILIUM], "%s %s: it needs a second lab test, on a cluster with Cilium%s" % (
                version, " and ".join(whys), "" if since == latest else
                ". That is for a cluster on %s, which takes it in one step" % since)
    return [CALICO], None


# One test: what it adds to the Verdict, its state, the run that says so, whether nothing
# goes on by itself, and why.
Said = collections.namedtuple("Said", "cni state run person why")


def _say(found, kind, version, cni, since, turn, can=True):
    name = CHECK[CALICO] + WITH[cni]
    # The run of the other test is not the one that says something of this one.
    own = found.open if found.open and (test_of(found.open) or (kind, version, cni))[2] == cni else None
    if found.word == FAILED:
        return Said(cni, RED, found.run, True,
                    "the check %s is not green: the test failed (%s). A test that failed never starts "
                    "again by itself" % (name, found.run["html_url"]))
    waits = "%s is waiting for a lab%s since %s" % (version, WITH[cni], since)
    if found.word == PASSED and found.again and found.again["began"] > found.run["began"]:
        # Somebody was not sure of the green one, or tests it on fewer nodes: the title
        # does not say. GitHub ends a run that no lab takes.
        return Said(cni, RUNNING if found.at_work else WAITING, found.at_work or found.again, False,
                    "%s: it has a green test (%s), and a newer one did not end yet (%s). "
                    "Cancel that one if nobody needs it"
                    % (waits, found.run["html_url"], found.again["html_url"]))
    if found.word == PASSED:
        return Said(cni, GREEN, found.run, False, None)
    return Said(cni, RUNNING if found.at_work else WAITING, found.at_work or own or found.run,
                not found.open and (found.tries >= TRIES or not can),
                "%s: %s" % (waits, _why_waiting(found, kind, version, cni, turn, can)))


def _spare(facts, version, kind, minor):
    """(the green Look of the test on three control planes, or None; [what to say of it]),
    while no release of this class waits for it: a red one holds nothing. Nor does a fact
    about it that is missing."""
    if CONTROLS in tests_for(kind, minor):
        return None, []
    try:
        found = look(facts, version, kind, CONTROLS)
    except FactError:
        return None, []         # the tests that count say it
    if found.word == FAILED:
        return None, ["the lab test%s failed (%s). No release waits for that test" % (
            WITH[CONTROLS], found.run["html_url"])]
    return found if found.word == PASSED else None, []


def _passed(found, cni, kind):
    """(the green check, the line for people) of a test."""
    return {"check": CHECK[cni], "result": PASSED, "run": found.run["html_url"]}, "%s: passed (%s), %s from %s" % (
        LAB + WITH[cni], found.run["html_url"], TESTS[kind]["scenario"],
        " and from ".join(str(start) for start in found.result.get("starts") or ["?"]))


def _not_tested(results):
    """What no run compared: a cluster has only one of the networks."""
    texts = [[str(text) for text in result.get("notCompared") or []] for result in results]
    names = [{_component(text) for text in one} for one in texts]
    return [text for text in dict.fromkeys(text for one in texts for text in one)
            if all(_component(text) in one for one in names)]


def verdict(facts, version, latest, kind, since):
    """The Verdict for `promote`. ``since``: the day on which the release was
    published. A red test, and one that did not end yet, count also when the release
    does not need that test."""
    try:
        needed, why = need(facts, version, latest, kind)
        tests, second = tests_of(facts, version, latest)
        minor = is_minor(version, latest)
        tests = tests + [CONTROLS] * (minor or kind in CONTROLS_FOR)
        found = {cni: look(facts, version, kind, cni, minor) for cni in tests_for(kind, minor)}
    except FactError as exc:
        return Verdict(["could not check: %s" % exc], [], [], [], None)
    spare, spare_lines = _spare(facts, version, kind, minor)
    said, turn = [], True
    for cni, one in found.items():
        if (needed and cni in tests) or one.word or (one.again and cni not in tests):
            said.append(_say(one, kind, version, cni, since, turn, can_run(facts.repo_path, cni)))
            turn = turn and one.word == PASSED
    lines = ([second] if second else []) + spare_lines

    def state(word, one, reason):
        return {"state": word, "since": str(since), "run": one and one.run and one.run["html_url"],
                "needsPerson": any(each.person for each in said), "why": reason,
                "tests": [{"cni": each.cni, "state": each.state, "run": each.run and each.run["html_url"]}
                          for each in said]}

    for word in (RED, RUNNING, WAITING):
        first = next((one for one in said if one.state == word), None)
        if first:
            reds, waits = ([one.why for one in said if one.state in words]
                           for words in ((RED,), (RUNNING, WAITING)))
            return Verdict(reds, [] if reds else waits, [], lines, state(word, first, first.why))
    passed = [(one.cni, found[one.cni]) for one in said] + [(CONTROLS, spare)] * bool(spare)
    checks, texts = [list(each) for each in zip(*(_passed(one, cni, kind) for cni, one in passed))] or ([], [])
    if not said:
        return Verdict([], [], checks, texts + [why] + lines, state(NOT_NEEDED, None, None))
    lines = texts + ["NOT TESTED in the lab: %s" % text for text in _not_tested([
        one.result for _, one in passed])] + lines
    return Verdict([], [], checks, lines, state(GREEN, said[0], None))


def due(facts, version, latest, kind):
    """(the lab run that has to start for the candidate, a key of WITH, or None; why, or
    why not). One test after the other. FactError."""
    needed, why = need(facts, version, latest, kind)
    if not needed:
        return None, why
    files = _files(facts, version, kind)[0]
    gone = [name for name in FILES[kind] if name not in files]
    if gone:
        return None, "%s has no asset %s" % (version, " and no ".join(gone))
    minor = is_minor(version, latest)
    tests = tests_of(facts, version, latest)[0] + [CONTROLS] * (minor or kind in CONTROLS_FOR)
    found = {cni: look(facts, version, kind, cni, minor) for cni in tests_for(kind, minor)}
    for cni, one in found.items():
        if one.word == FAILED:
            return None, ("the lab test%s of %s failed (%s), and a test that failed never starts again by "
                          "itself" % (WITH[cni], version, one.run["html_url"]))
    for cni in tests:
        one = found[cni]
        if one.word == PASSED:
            continue
        can = can_run(facts.repo_path, cni)
        why = "%s%s: %s" % (version, WITH[cni], _why_waiting(one, kind, version, cni, can=can))
        if one.open:
            return None, why + ", and one is enough"
        if not can:
            return None, why
        return cni if one.tries < TRIES else None, why
    return None, "%s has a green lab test of its files (%s)" % (
        version, " and ".join(found[cni].run["html_url"] for cni in tests))


# --- which release needs it -------------------------------------------------------------
def _spec(facts, version):
    """spec of the release manifest of ``version``, without its stamp."""
    name = "%s/%s" % (version, MANIFEST)
    path = os.path.join(facts.directory, name)
    if not os.path.exists(path):
        raise FactError("no %s: its fetch failed, see the log of the run" % name)
    try:
        spec = dict(read_file(path, dict, yaml=True)["spec"])
        spec["osImage"] = {key: value for key, value in spec["osImage"].items()
                           if key != "imageTag"}
        spec["components"] = dict(spec["components"])
        with open(path, "rb") as fh:
            digest = "sha256:" + hashlib.sha256(fh.read()).hexdigest()
    except (KeyError, TypeError, AttributeError, ValueError) as exc:
        raise FactError("%s is not a release manifest: %s" % (name, exc)) from None
    listed = {asset.get("name"): asset.get("digest")
              for asset in facts.json("%s/release.json" % version)["assets"]}
    if listed.get(MANIFEST, digest) != digest:
        raise FactError("%s is not the one that the release has now" % name)
    return spec


def changes(before, after):
    """The components that are not the same in two specs, and every other part
    of the spec as "spec.NAME"."""
    old, new = before.pop("components"), after.pop("components")
    return sorted(name for name in set(old) | set(new) if old.get(name) != new.get(name)) + sorted(
        "spec." + name for name in set(before) | set(after) if before.get(name) != after.get(name))


def need(facts, version, latest, kind):
    """(whether the candidate needs the lab, why). What a cluster patch changes is
    counted from the same releases as in tests_of(). FactError."""
    if NEEDS_LAB[kind] == ALWAYS:
        return True, "every release needs the lab"
    if NEEDS_LAB[kind] != BY_COMPONENT or kind != "cluster":
        raise FactError("NEEDS_LAB has no rule for the class %s" % kind)
    steps = [since for since, _ in _steps(facts, version, latest)]
    changed = sorted({name for since in steps
                      for name in changes(_spec(facts, since), _spec(facts, version))})
    try:
        free = policy.load_without_lab(facts.repo_path(policy.POLICY))
    except policy.PolicyError as exc:
        raise FactError(str(exc)) from None
    others = [name for name in changed if name not in free]
    if others or not changed:
        return True, "%s changes %s" % (version, ", ".join(others) or "nothing in the manifest")
    return False, "%s changes only %s since %s, and needs no lab" % (
        version, ", ".join(changed), steps[0])
