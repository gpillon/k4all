#!/bin/bash
# lab-install.sh VERSION SIZE GRAPH OUT: the install scenario of the lab
# workflow. Installs a cluster of SIZE (lab-3node, lab-2node) from the ISOs of
# the release VERSION and runs the node checks on every node: lab-cluster.sh
# does the work.
#
# GRAPH: the published upgrade graph. OUT gets what may leave the lab once
# lab-redact.py has been over it: nodes/NAME (logs and consoles),
# evidence/NAME, and result.json, which `release-planner.py lab` reads:
# {scenario, version, passed, seconds, failures} as lab-smoke.sh writes it,
# with size, nodes, download_seconds and install_seconds (from the first
# installer's start until every node is Ready; null when it never was).
#
# Every step has its limit, and all together stay under the job's: a job that
# GitHub stops uploads nothing. WORK_DIR (default OUT.work) holds the ISOs and
# the nodes' disks.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VERSION=${1:?} SIZE=${2:?} GRAPH=${3:?} OUT=${4:?}
UP_TIMEOUT="${UP_TIMEOUT:-9000}" CHECK_TIMEOUT="${CHECK_TIMEOUT:-3600}"
LOGS_TIMEOUT="${LOGS_TIMEOUT:-1800}"
export CLUSTER_DIR="${WORK_DIR:-$OUT.work}"
export REQUIRE_KVM=true
# A lab may have slow disks, and etcd in the node waits for each flush.
export DISK_CACHE=unsafe
export INSTALL_TIMEOUT=3600 BOOT_TIMEOUT=900 CLUSTER_TIMEOUT=1800 OPERATOR_TIMEOUT=3600
export KNOWN_UNITS="$HERE/../vm/known-failed-units.txt" INSTALLED_RELEASE="$VERSION"
mkdir -p "$OUT" "$CLUSTER_DIR"
START=$SECONDS
trap '"$HERE/lab-cluster.sh" down' EXIT

limited() { # SECONDS COMMAND ARGS...
    local rc=0 limit=$1; shift
    timeout -k 30 "$limit" "$HERE/lab-cluster.sh" "$@" || rc=$?
    [ "$rc" != 124 ] || echo "$1: not done after ${limit}s" | tee -a "$CLUSTER_DIR/failures"
    return "$rc"
}

RC=0
limited "$UP_TIMEOUT" up "$VERSION" "$SIZE" \
    && limited "$CHECK_TIMEOUT" check "$VERSION" "$GRAPH" "$OUT" || RC=1
limited "$LOGS_TIMEOUT" logs "$OUT" || true

python3 - "$OUT" "$CLUSTER_DIR" "$VERSION" "$SIZE" "$RC" "$((SECONDS - START))" <<'PY'
import json, os, sys
out, state, version, size, rc, seconds = sys.argv[1:]

def lines(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8", errors="replace") as fh:
        return fh.read().splitlines()

times = dict(line.split() for line in lines(os.path.join(state, "times")))
nodes = lines(os.path.join(state, "nodes"))
failures = lines(os.path.join(state, "failures"))
for node in nodes:
    failures += ["%s: %s" % (node, line) for line in
                 lines(os.path.join(out, "evidence", node, "checks.txt"))
                 if line.startswith("FAIL ")]
passed = rc == "0"
if not passed and not failures:
    failures = ["see the job's log"]
result = {"scenario": "install", "version": version, "size": size, "nodes": len(nodes),
          "passed": passed, "seconds": int(seconds), "failures": [] if passed else failures}
for what in ("download", "install"):
    result[what + "_seconds"] = int(times[what]) if what in times else None
with open(os.path.join(out, "result.json"), "w", encoding="utf-8") as fh:
    json.dump(result, fh, indent=2)
PY
exit "$RC"
