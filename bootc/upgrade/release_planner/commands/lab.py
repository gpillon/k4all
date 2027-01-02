# SPDX-License-Identifier: GPL-3.0-or-later
"""What a run of the lab workflow says.

Reads the run's jobs, as GET /repos/O/R/actions/runs/N/jobs returns them,
and the result.json of the lab job's artifact (which may be missing). A run
with several lab jobs (two hops) gives --job and --result once for each, in
the same order. Prints a report in Markdown, and with --output adds one line
outcome=OUTCOME to a file ($GITHUB_OUTPUT). Of several jobs it is the first of
failed, error, no-lab and passed that one of them has:

  passed   the lab took the job and the test is green. Never with a fault: such a
           run says nothing good of the release
  failed   the lab took the job and the test is red
  no-lab   no lab runner took the job: GitHub drops it after 24 hours in the
           queue. It says nothing about the release: run it again
  error    neither: the job never queued, or the lab left no answer (it was
           switched off, the job ran into its timeout, the redaction refused),
           or its answer is of another test than the one asked for, or a hop from a
           cluster patch never began, because the sync to that one was red

With --run and --check-result it also writes the check result of the lab, which
`promote` reads, when the run has the name of the lab test of a candidate
(release_planner/lab_gate.py). With the inputs of one, too, it has to have every
check that a release needs: without one it is an error, also when the lab says that
it passed.

--files has the sha256 of what the lab got. A lab says what it used: another
graph or manifest is another test.

--untested names a cluster patch that is Latest, when the run was started
without a version: it has no ISO, so the run tested its image release. The report
says first that Latest was not tested; the outcome is about --version.

Exit 0 for passed only. A runner took the job when the job names one: a job
nobody took has "started_at" too, so that field proves nothing.
"""

import datetime
import json
import sys

from release_planner import lab_gate, verdict

HELP = "tell a passed lab test from a failed one, and from no lab at all"


# What each fault must turn red, and nothing else (docs/lab-tests.md).
MUST_BE_RED = {
    "no-join": "the start of the cluster, and no check runs",
    "stuck-pdb": "readiness-before, and there is no hop",
    "failed-unit": "systemd on the last node, after the hop",
    "ceph-unhealthy": "ceph the second time, after every other check",
    "lost-vmi": "guest, after the hop",
    "old-image": "old-image, for virt-handler on the node that hops last, and the hop ends well",
    "hold": "sync, which the operator's check of Ceph holds; the check held is a PASS",
    "wrong-sha256": "sync, which the tool refuses, and no check runs after it",
    "cilium-agent": "cni, after the sync has restarted the agents, and what depends on that agent",
    "etcd-away": "etcd-members: two of the three went away. The API stops too",
    "address-away": "api-address: no node has it, and it does not come back",
    "etcd-stays-away": "etcd-members: the one of the first node does not come back. etcd-next says what the hop did then: "
                       "FAIL, it went on to the next control plane, or PASS, it held",
}


def add_arguments(parser):
    parser.add_argument("--jobs", required=True, metavar="FILE", help="the run's jobs")
    parser.add_argument("--job", required=True, metavar="NAME", action="append",
                        help="a lab job's name; with its --start, --image and --result, once per hop")
    parser.add_argument("--start", required=True, action="append",
                        help="that job's start release, or empty without a hop or a sync")
    parser.add_argument("--image", required=True, action="append",
                        help="the image release of a cluster patch that the hop starts from, else empty")
    parser.add_argument("--result", required=True, metavar="FILE", action="append",
                        help="the result.json of that job")
    parser.add_argument("--scenario", required=True, help="smoke, install, hop or sync")
    parser.add_argument("--version", required=True, help="the release under test")
    parser.add_argument("--size", required=True, help="lab-2node, lab-3node, lab-3small or lab-3control; smoke has none")
    parser.add_argument("--workloads", required=True, help="none or ceph-vm; for a hop and a sync")
    parser.add_argument("--via", default="command", help="who asks for a sync: command, operator or timer")
    parser.add_argument("--cni", default="calico", help="calico or cilium; smoke has calico")
    parser.add_argument("--fault", required=True, help="what was broken on purpose, or none")
    parser.add_argument("--untested", metavar="VERSION",
                        help="the Latest release, a cluster patch, when the run took its image release")
    parser.add_argument("--files", metavar="JSON", default="",
                        help="for a hop and a sync, the sha256 of the files: {graph: as the release "
                             "has it, given: as the lab got it, manifest: of the cluster patch}")
    parser.add_argument("--asked-start", metavar="START", default="",
                        help="the input `start` of the run, as somebody gave it")
    parser.add_argument("--run", dest="this_run", metavar="FILE", help="the run, as GitHub's API returns it")
    parser.add_argument("--check-result", metavar="FILE",
                        help="write the check result there, for the lab test of a candidate")
    parser.add_argument("--output", metavar="FILE", help="add outcome=... to this file")


def hours(job):
    try:
        first, last = (datetime.datetime.fromisoformat(job[key].replace("Z", "+00:00"))
                       for key in ("created_at", "completed_at"))
    except (KeyError, AttributeError, ValueError):
        return "an unknown time"
    return "%.0f h" % ((last - first).total_seconds() / 3600)


def read_result(path):
    """The result, or None when it is missing or not one."""
    try:
        with open(path, encoding="utf-8") as fh:
            result = json.load(fh)
    except (OSError, ValueError):
        return None
    if not isinstance(result, dict) or not isinstance(result.get("passed"), bool):
        return None
    return result


def minutes(result, key):
    return round((result.get(key) or 0) / 60)


def install_time(result):
    golden = result.get("golden") or {}
    if golden.get("used"):
        return ("%s nodes (%s) started from the golden disks of %s, built %s, in %d minutes"
                % (result.get("nodes"), result.get("size"), golden.get("set"),
                   golden.get("built"), minutes(result, "boot_seconds")))
    if result["install_seconds"] is None:
        return "The nodes were never all Ready"
    return ("%s nodes (%s) installed, joined and Ready in %d minutes, after %d minutes of "
            "downloads" % (result.get("nodes"), result.get("size"),
                           minutes(result, "install_seconds"),
                           minutes(result, "download_seconds")))


def hop_time(result):
    path = " -> ".join([str(result.get("start"))] + (result.get("path") or []))
    if result["hop_seconds"] is None:
        return "The hop %s did not end" % path
    return "%s through the ClusterUpgrade in %d minutes" % (path, minutes(result, "hop_seconds"))


def workloads(result):
    """What the run says of the machine's memory, and of Ceph and the guest when it
    had them."""
    lines = ["%s: %s %s" % (check["name"], check["result"], check["text"])
             for check in result.get("checks") or []
             if check.get("node") == "cluster"
             and check.get("name") in ("memory", "ceph", "ceph-hop", "ceph-cordon", "ceph-rollout", "ceph-settled",
                                      "ceph-sync", "kubevirt", "guest", "guest-log")]
    # Every node looks at the pods of the whole cluster.
    return lines + sorted({"pods: WARN %s" % check["text"] for check in result.get("checks") or []
                           if (check.get("name"), check.get("result")) == ("pods", "WARN")})


ETCD = ("etcd-pods", "etcd-next")       # for a person: no release waits for them


def noticed(result):
    """What a user would have noticed on a cluster with Cilium, or with three control planes."""
    return ["%s: %s %s" % (check["name"], check["result"], check["text"]) for check in result.get("checks") or []
            if check.get("node") == "cluster" and (str(check.get("name")).split("-")[0] == "cni"
                                                   or check.get("name") in (*lab_gate.WITH_CONTROLS, *ETCD))]


WAYS = {"command": "by k4all-upgrade run", "operator": "through the ClusterUpgrade",
        "timer": "by the node's own timer"}


def first_sync(sync):
    """The sync that a hop from a cluster patch begins with."""
    if "sync_seconds" not in sync:
        return ["Before the hop: the sync to %s, which left no result" % sync.get("version")]
    return ["Before the hop: %s. That step took %d minutes in all" % (sync_time(sync), minutes(sync, "seconds"))] + [
        "In that sync, %s" % line for line in workloads(sync) + noticed(sync) if line.split()[1] == "WARN"]


def sync_time(result):
    if result["sync_seconds"] is None:
        return "The sync to %s did not end" % result.get("version")
    return "%s synced on image release %s in %d minutes, %s" % (
        result.get("version"), result.get("image"), minutes(result, "sync_seconds"),
        WAYS.get(result.get("via"), "nobody knows how"))


SAID = {"no-drain": "No drain: %(result)s %(text)s", "images": "NOT TESTED: images %(text)s"}


def sync_components(result):
    """What the sync changed and the lab looked at, and what it did not: a green
    test says nothing about a component that this cluster does not have."""
    found = [check for check in result.get("checks") or []
             if check.get("node") == "cluster" and check.get("name") == "component"]
    lines = ["Compared: %s" % check["text"] for check in found if check["result"] == "PASS"]
    return (lines or ["NOT TESTED: the sync compared no component"]) + [
        "NOT TESTED: %s" % check["text"] for check in found if check["result"] == "WARN"] + [
        SAID[check["name"]] % check for check in result.get("checks") or []
        if check.get("node") == "cluster" and check.get("name") in SAID]


def drains_blocked(result):
    names = {"drain-blocked": "Drain blocked", "approval-wait": "Waited for an approval"}
    return ["%s: %s" % (names[check["name"]], check["text"]) for check in result.get("checks") or []
            if check.get("name") in names]


def differences(result, asked):
    """What of the result is not what was asked for."""
    return ["%s %s, not %s" % (key, result.get(key) or "missing", value or "none")
            for key, value in asked.items() if (result.get(key) or "") != value]


def decide(jobs, name, result, asked):
    """(outcome, red reasons, other lines). ASKED: {field of the result: value}"""
    job = next((job for job in jobs if job["name"] == name), None)
    if job is None or job.get("conclusion") == "skipped":
        return "error", ["The lab job never queued: a job before it failed"], []
    if not job.get("runner_name"):
        size = [label for label in job.get("labels") or [] if label.startswith("lab-")]
        return "no-lab", ["No lab took the job (it waited %s): no lab%s was on. This says "
                          "nothing about the release; run it again when a lab is on"
                          % (hours(job), " that offers " + size[0] if size else "")], []
    lines = []
    if result:
        lines.append("%s of %s, %s minutes" % (result.get("scenario"), result.get("version"),
                                               minutes(result, "seconds")))
        if "install_seconds" in result:
            lines.append(install_time(result))
            # Also when the run is green.
            lines += ["Not a clean install: %s" % line
                      for line in result.get("install_stalls") or []]
        if (result.get("golden") or {}).get("reason"):
            # Each job pays for a set that is no good with an install, and is green.
            # Without its word (an older result) better one warning too many.
            lines.append("%s: %s" % (
                "WARN, the golden disks should have worked and did not"
                if result["golden"].get("warn", True) else "No golden disks", result["golden"]["reason"]))
        if result.get("sync"):
            lines += first_sync(result["sync"])
        if "hop_seconds" in result and (result.get("sync") or {}).get("passed", True):
            lines.append(hop_time(result))
            lines += ["NOT TESTED: %s" % text for text in lab_gate.not_compared(result)]
            lines += drains_blocked(result)
        if "sync_seconds" in result:
            lines.append(sync_time(result))
            if result["sync_seconds"] is not None:
                lines += sync_components(result)
        if result.get("hop"):
            # A sync that began on an older release: the hop before it.
            lines.append("First " + hop_time(result["hop"]))
            lines += drains_blocked(result["hop"])
            # What failed is in the failures. From golden disks that hop had Ceph.
            lines += ["In that hop, %s" % line for line in workloads(result["hop"])
                      if line.split()[1] == "WARN"]
        lines += workloads(result) + noticed(result)
        if result.get("fault") not in (None, "none"):
            lines.append("Broken on purpose: fault %s. It must turn red: %s"
                         % (result["fault"], MUST_BE_RED.get(result["fault"], "something")))
        wrong = differences(result, asked)
        if wrong:
            return "error", ["The result is of another test: %s" % "; ".join(wrong)], lines
    conclusion = job.get("conclusion")
    if result and result["passed"] and conclusion == "success":
        if asked.get("image") and (result.get("sync") or {}).get("passed") is not True:
            return "error", ["The hop passed, and the result does not say that the sync to %s, which "
                             "comes before it, did" % result["start"]], lines
        if asked["fault"] != "none":        # lab-result.py makes the job red
            return "failed", ["The fault %s broke nothing" % asked["fault"]], lines
        return "passed", [], ["The test passed"] + lines
    if result and not result["passed"] and conclusion == "failure":
        if result.get("sync") and not result["sync"]["passed"]:
            return "error", ["The hop never began: the sync to %s, which comes before it, was red. This says "
                             "nothing about %s" % (result.get("start"), result.get("version"))] \
                + (result.get("failures") or []), lines
        return "failed", ["The test failed"] + (result.get("failures") or []), lines
    steps = [step["name"] for step in job.get("steps") or []
             if step.get("conclusion") not in ("success", "skipped")]
    return "error", ["A lab took the job and left no clear answer (job: %s, result: %s, "
                     "steps not green: %s)"
                     % (conclusion, "none" if result is None else
                        "passed" if result["passed"] else "failed",
                        ", ".join(steps) or "none")], lines


def not_latest(latest, version):
    """The section that keeps a green run from passing for a test of Latest."""
    return ("NOT TESTED: %s, the Latest release" % latest, [], [
        "The run was started without a version, and Latest is a cluster patch, which has no ISO. "
        "It took its image release%s" % (" " + version if version else ""),
        "To test %s, start the scenario `sync` with version `%s`" % (latest, latest)])


def check_result(args, files, outcome, results):
    """The section about the check result, or None when the run has not the name of
    the lab test of a candidate. Writes --check-result."""
    title = "The lab test of a candidate"
    try:
        with open(args.this_run, encoding="utf-8") as fh:
            this = json.load(fh)
        if not lab_gate.test_of(this):
            return None
        inputs = {"size": args.size, "workloads": args.workloads, "via": args.via,
                  "start": args.asked_start}
        said = lab_gate.check_result(this, inputs, outcome, results, {
            lab_gate.GRAPH: files.get("graph"), lab_gate.MANIFEST: files.get("manifest")})
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        return title, ["could not check whether this run is one: %r" % exc], []
    with open(args.check_result, "w", encoding="utf-8") as fh:
        json.dump(said, fh, indent=2)
        fh.write("\n")
    kind, _, cni = lab_gate.test_of(this)
    others = ["%s is %r, and the lab test of a candidate has %r" % (key, said[key], text)
              for key, text in lab_gate.unnamed(kind, cni).items() if said[key] != text]
    if others:
        return title, [], ["This run does not count for %s: %s"
                           % (said["version"], "; ".join(others))]
    red = ["No lab test of %s: it does not have %s" % (said["version"], text)
           for text in said["missing"]]
    return "%s: %s" % (title, said["result"]), red, [
        "%s of %s: %s" % (name, said["version"], digest) for name, digest in said["assets"].items()]


def run(args):
    if not len(args.job) == len(args.result) == len(args.start) == len(args.image):
        print("release-planner: one --start, one --image and one --result for each --job", file=sys.stderr)
        return 2
    sections, outcomes, results = [], set(), []
    files = json.loads(args.files) if args.files else {}
    for name, start, image, path in zip(args.job, args.start, args.image, args.result):
        asked = {"scenario": args.scenario, "version": args.version, "start": start,
                 "fault": args.fault,
                 "size": "" if args.scenario == "smoke" else args.size,
                 "workloads": args.workloads if args.scenario in ("hop", "sync") else ""}
        # A result with Calico does not say it.
        asked["cni"] = "" if args.cni == "calico" else args.cni
        if args.scenario == "hop":
            asked["image"] = image
        if args.scenario == "sync":
            asked["via"] = args.via
        if files and args.fault == "none":
            asked["graph_sha256"] = files["given"]
            if args.scenario == "sync":
                asked["manifest_sha256"] = files["manifest"]
        results.append(read_result(path))
        try:
            with open(args.jobs, encoding="utf-8") as fh:
                jobs = json.load(fh)["jobs"]
            outcome, red, lines = decide(jobs, name, results[-1], asked)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            outcome, red, lines = "error", ["could not check: the run's jobs: %r" % exc], []
        outcomes.add(outcome)
        sections.append(("Lab test%s: %s" % (" " + name if len(args.job) > 1 else "", outcome),
                         red, lines))
    if args.untested:
        sections.insert(0, not_latest(args.untested, args.version))
    outcome = next(o for o in ("failed", "error", "no-lab", "passed") if o in outcomes)
    section = check_result(args, files, outcome, results) if args.check_result else None
    if section:
        sections.append(section)
        if section[1] and outcome == "passed":
            outcome = "error"
    print(verdict.markdown(sections))
    if args.output:
        with open(args.output, "a", encoding="utf-8") as fh:
            fh.write("outcome=%s\n" % outcome)
    return 0 if outcome == "passed" else 1
