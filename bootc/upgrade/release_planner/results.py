# SPDX-License-Identifier: GPL-3.0-or-later
"""The check results that the build of a tag leaves for the promotion
(k4all#254). promotion.py says what a result is; this module makes them from the
jobs of build.yaml that test the published files."""

import json

from release_planner import code, lab_gate, one_line, promotion, release_notes, restore_test

# Lint and unit tests read no published file, so no class needs their result.
# Red, it counts as any other. It is there for "What was tested".
LINT = "lint-and-test"

# Which job of build.yaml each check is. The lab and the restore test have none: they
# leave their results themselves.
JOBS = {
    LINT: "test",
    "kind-e2e": "published-kind-e2e",
    "vm-sync": "published-vm-sync",
    "vm-test": "published-vm-test",
}
# What each check is in "What was tested" (release_notes.py): its level, and a
# name where the level alone says too much or too little.
LEVELS = {
    LINT: ("checks", None),
    "kind-e2e": ("kind", None),
    "vm-sync": ("vm", "the update of the components, without a reboot"),
    "vm-test": ("vm", "a new installation, and the updates from older releases"),
    restore_test.CHECK: ("vm", "a backup, restored on a new installation"),
    lab_gate.LAB: ("lab", None),
    lab_gate.CHECK[lab_gate.CILIUM]: ("lab", "with Cilium as the network"),
    lab_gate.CHECK[lab_gate.CONTROLS]: ("lab", "with three control planes behind one address (kube-vip)"),
}
# The class of a release, by the `path` of the version job.
KINDS = {"cluster-patch": "cluster", "image": "node"}
# Nobody can say for which files: never green.
NO_ASSETS = "the assets of the release could not be read"


def _result(jobs, check, assets):
    job = jobs.get(JOBS[check])
    if job is None:
        return "not run: this build has no job %s" % JOBS[check]
    if job["result"] != "success":
        return job["result"]
    return promotion.PASSED if assets else NO_ASSETS


def reason_of(job, result):
    """{"reason": why the check is red}, or {}: the output `reason` of the
    workflow that ``job`` calls, which only knows of refused downloads
    (bootc/tests/refused.py)."""
    if result == promotion.PASSED:
        return {}
    reason = ((job or {}).get("outputs") or {}).get("reason")
    return {"reason": one_line(reason)[:300]} if reason else {}


def of_build(jobs, run):
    """[the result of each check of the release's class], from ``jobs``, the
    `needs` of a job of build.yaml. A check that failed, was cancelled or did not
    run has a result with that word. ValueError for what is not such a list."""
    try:
        build = jobs["version"]["outputs"]
        version, kind = build["version"], KINDS[build["path"]]
        assets = json.loads(jobs["published"]["outputs"].get("assets") or "{}")
        if not version or not isinstance(assets, dict):
            raise ValueError("no version, or the assets are not a mapping")
        found = [{"check": check, "version": version, "result": _result(jobs, check, assets),
                  "assets": assets, "run": run}
                 for check in [LINT] + sorted(promotion.CHECKS[kind])]
        return [dict(one, **reason_of(jobs.get(JOBS[one["check"]]), one["result"])) for one in found]
    except (KeyError, TypeError, AttributeError, ValueError) as exc:
        raise ValueError("cannot read the jobs of the build: %r" % exc) from None


def of_restore(jobs, run):
    """The result of the restore test, from ``jobs``, the `needs` of the job `result` of
    restore-test.yaml. ValueError for what is not such a list."""
    try:
        look, job = jobs["look"]["outputs"], jobs["restore"]
        version, assets = look["version"], json.loads(look["assets"])
        if not version or not isinstance(assets, dict):
            raise ValueError("no version, or the assets are not a mapping")
        word = job["result"] if job["result"] != "success" else \
            promotion.PASSED if assets else NO_ASSETS
        return dict({"check": restore_test.CHECK, "version": version, "result": word,
                     "assets": assets, "run": run}, **reason_of(job, word))
    except (KeyError, TypeError, AttributeError, ValueError) as exc:
        raise ValueError("cannot read the jobs of the restore test: %r" % exc) from None


def table(found):
    """``found``, what of_build() returns, as a table in Markdown."""
    return "\n".join(["| Check | Result |", "|---|---|"] + [
        "| %s | [%s](%s) %s|" % (
            one["check"], one["result"], one["run"],
            code(one["reason"].replace("|", "/")) + " " if "reason" in one else "")
        for one in found]) + "\n"


def tested(found):
    """"What was tested", for the text of the release: ``found``, the results
    [{check, result, run}] of the promotion. ValueError for a check that has no
    place there."""
    unknown = [one["check"] for one in found if one["check"] not in LEVELS]
    if unknown:
        raise ValueError("no level for the check %s" % " and ".join(unknown))
    return release_notes.tests_section([
        dict(zip(("level", "name"), LEVELS[one["check"]]), result=one["result"], link=one["run"])
        for one in found])
