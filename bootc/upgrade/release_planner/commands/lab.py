# SPDX-License-Identifier: GPL-3.0-or-later
"""What a run of the lab workflow says.

Reads the run's jobs, as GET /repos/O/R/actions/runs/N/jobs returns them,
and the result.json of the lab job's artifact (which may be missing). Prints
a report in Markdown, and with --output adds one line outcome=OUTCOME to a
file ($GITHUB_OUTPUT):

  passed   the lab took the job and the test is green
  failed   the lab took the job and the test is red
  no-lab   no lab runner took the job: GitHub drops it after 24 hours in the
           queue. It says nothing about the release: run it again
  error    neither: the job never queued, or the lab left no answer (it was
           switched off, the job ran into its timeout, the redaction refused),
           or its answer is of another test than the one asked for

Exit 0 for passed only. A runner took the job when the job names one: a job
nobody took has "started_at" too, so that field proves nothing.
"""

import datetime
import json

from release_planner import verdict

HELP = "tell a passed lab test from a failed one, and from no lab at all"


def add_arguments(parser):
    parser.add_argument("--jobs", required=True, metavar="FILE", help="the run's jobs")
    parser.add_argument("--job", required=True, metavar="NAME", help="the lab job's name")
    parser.add_argument("--result", required=True, metavar="FILE",
                        help="the result.json of the lab job")
    parser.add_argument("--version", required=True, help="the release under test")
    parser.add_argument("--start", required=True, help="the start release of a hop or a sync, else empty")
    parser.add_argument("--fault", required=True, help="what was broken on purpose, or none")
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


def sync_time(result):
    if result["sync_seconds"] is None:
        return "The sync to %s did not end" % result.get("version")
    return "%s synced on image release %s in %d minutes" % (
        result.get("version"), result.get("image"), minutes(result, "sync_seconds"))


def sync_components(result):
    """What the sync changed and the lab looked at, and what it did not: a green
    test says nothing about a component that this cluster does not have."""
    found = [check for check in result.get("checks") or []
             if check.get("node") == "cluster" and check.get("name") == "component"]
    lines = ["Compared: %s" % check["text"] for check in found if check["result"] == "PASS"]
    return (lines or ["NOT TESTED: the sync compared no component"]) + [
        "NOT TESTED: %s" % check["text"] for check in found if check["result"] == "WARN"]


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
        if "hop_seconds" in result:
            lines.append(hop_time(result))
            lines += drains_blocked(result)
        if "sync_seconds" in result:
            lines.append(sync_time(result))
            if result["sync_seconds"] is not None:
                lines += sync_components(result)
        if result.get("fault") not in (None, "none"):
            lines.append("Broken on purpose: fault %s" % result["fault"])
        wrong = differences(result, asked)
        if wrong:
            return "error", ["The result is of another test: %s" % "; ".join(wrong)], lines
    conclusion = job.get("conclusion")
    if result and result["passed"] and conclusion == "success":
        return "passed", [], ["The test passed"] + lines
    if result and not result["passed"] and conclusion == "failure":
        return "failed", ["The test failed"] + (result.get("failures") or []), lines
    steps = [step["name"] for step in job.get("steps") or []
             if step.get("conclusion") not in ("success", "skipped")]
    return "error", ["A lab took the job and left no clear answer (job: %s, result: %s, "
                     "steps not green: %s)"
                     % (conclusion, "none" if result is None else
                        "passed" if result["passed"] else "failed",
                        ", ".join(steps) or "none")], lines


def run(args):
    try:
        with open(args.jobs, encoding="utf-8") as fh:
            jobs = json.load(fh)["jobs"]
        asked = {"scenario": args.job, "version": args.version, "start": args.start,
                 "fault": args.fault}
        outcome, red, lines = decide(jobs, args.job, read_result(args.result), asked)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        outcome, red, lines = "error", ["could not check: the run's jobs: %r" % exc], []
    print(verdict.markdown([("Lab test: %s" % outcome, red, lines)]))
    if args.output:
        with open(args.output, "a", encoding="utf-8") as fh:
            fh.write("outcome=%s\n" % outcome)
    return 0 if outcome == "passed" else 1
