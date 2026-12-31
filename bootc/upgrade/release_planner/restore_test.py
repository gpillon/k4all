# SPDX-License-Identifier: GPL-3.0-or-later
"""The restore test of a candidate (k4all#572): which release needs it, and its
result (results.py makes it). Used by `promote`, `restore-due` and `restore-result`.
For people: docs/lab-tests.md, "The restore test".

restore-test.yaml runs it when the build of the tag has ended, next to the lab: one
node in a VM, installed from the published ISO, backed up, installed anew and
restored (bootc/tests/vm/restore-test.sh). Its job `result` leaves the check result
as the artifact check-result-restore of that run, in the form that promotion.py
gives. promote-facts.sh takes it from the newest run on main with the title of the
release, and from no build.
"""

from release_planner import versions

CHECK = "restore"
WHAT = "a backup, restored on a new installation from the published ISO"
# The first release that needs it, and the only place that says so. The older ones are
# not tested, and a result of one counts for nothing: a restore on them takes the
# settings back to those of the installation (k4all#562).
SINCE = "v2.8.5"
WORKFLOW = "restore-test.yaml"


def needed(version, kind):
    """Whether the release ``version`` of the class ``kind`` needs the test. A cluster
    patch has no image and no ISO, and a rehearsal is never promoted."""
    key = versions.release_key(version)
    return kind == "node" and key is not None and key >= versions.release_key(SINCE)


def by_hand(version):
    return "gh workflow run %s --ref main -f version=%s" % (WORKFLOW, version)
