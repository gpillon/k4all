# SPDX-License-Identifier: GPL-3.0-or-later
"""The check results that the build of a tag leaves for the promotion
(k4all#254). promotion.py says what a result is; this module makes them from the
jobs of build.yaml that test the published files."""

import json

from release_planner import one_line, promotion, release_notes

# Lint and unit tests read no published file, so no class needs their result.
# Red, it counts as any other. It is there for "What was tested".
LINT = "lint-and-test"

# Which job of build.yaml each check is. The lab has none: it leaves its result
# itself.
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
    promotion.LAB: ("lab", None),
    "lab-sync": ("lab", "the update of the components, without a reboot"),
}
# The class of a release, by the `path` of the version job.
KINDS = {"cluster-patch": "cluster", "image": "node"}


def _result(jobs, check, assets):
    job = jobs.get(JOBS[check])
    if job is None:
        return "not run: this build has no job %s" % JOBS[check]
    if job["result"] != "success":
        return job["result"]
    # Nobody can say for which files: never green.
    return promotion.PASSED if assets else "the assets of the release could not be read"


def _reason(jobs, check, result):
    """{"reason": why the check is red}, or {}: the output `reason` of its
    workflow, when it has one. None has it today (k4all#398)."""
    if result == promotion.PASSED:
        return {}
    reason = ((jobs.get(JOBS[check]) or {}).get("outputs") or {}).get("reason")
    return {"reason": one_line(reason)[:300]} if reason else {}


def of_build(jobs, run):
    """[the result of each check of the release's class], from ``jobs``, the
    `needs` of a job of build.yaml. A check that failed, was cancelled or did not
    run has a result with that word. ValueError for what is not such a list."""
    try:
        build = jobs["version"]["outputs"]
        version, kind = build["version"], KINDS[build["path"]]
        checks = set(promotion.checks_of(kind, build.get("sync_of"))) - set(promotion.IN_A_LAB)
        assets = json.loads(jobs["published"]["outputs"].get("assets") or "{}")
        if not version or not isinstance(assets, dict):
            raise ValueError("no version, or the assets are not a mapping")
        found = [{"check": check, "version": version, "result": _result(jobs, check, assets),
                  "assets": assets, "run": run}
                 for check in [LINT] + sorted(checks)]
        return [dict(one, **_reason(jobs, one["check"], one["result"])) for one in found]
    except (KeyError, TypeError, AttributeError, ValueError) as exc:
        raise ValueError("cannot read the jobs of the build: %r" % exc) from None


def table(found):
    """``found``, what of_build() returns, as a table in Markdown."""
    return "\n".join(["| Check | Result |", "|---|---|"] + [
        "| %s | [%s](%s) %s|" % (
            one["check"], one["result"], one["run"],
            one["reason"].replace("|", "/") + " " if "reason" in one else "")
        for one in found]) + "\n"


def tested(found):
    """"What was tested", for the text of the release: ``found``, the results
    [{check, result, run}] of the promotion, with `of` when a result is about the
    release that it took over. ValueError for a check that has no place there."""
    unknown = [one["check"] for one in found if one["check"] not in LEVELS]
    if unknown:
        raise ValueError("no level for the check %s" % " and ".join(unknown))
    def row(one):
        level, name = LEVELS[one["check"]]
        if "of" in one:
            name += ", tested with %s, whose changes are in this release" % one["of"]
        return {"level": level, "name": name, "result": one["result"], "link": one["run"]}
    return release_notes.tests_section([row(one) for one in found])
