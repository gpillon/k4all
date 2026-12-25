# SPDX-License-Identifier: GPL-3.0-or-later
"""The check results that the build of a tag leaves for the promotion
(k4all#254). promotion.py says what a result is; this module makes them from the
jobs of build.yaml that test the published files."""

import json

from release_planner import promotion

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
        return [{"check": check, "version": version, "result": _result(jobs, check, assets),
                 "assets": assets, "run": run}
                for check in [LINT] + sorted(promotion.CHECKS[kind])]
    except (KeyError, TypeError, AttributeError, ValueError) as exc:
        raise ValueError("cannot read the jobs of the build: %r" % exc) from None


def table(found):
    """``found``, [{check, result, run}], as a table in Markdown."""
    return "\n".join(["| Check | Result |", "|---|---|"] + [
        "| %s | [%s](%s) |" % (one["check"], one["result"], one["run"]) for one in found]) + "\n"
