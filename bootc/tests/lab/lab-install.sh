#!/bin/bash
# lab-install.sh VERSION SIZE GRAPH OUT: the install scenario of the lab
# workflow. Installs a cluster of SIZE (lab-3node, lab-2node) from the ISOs of
# the release VERSION and runs the node checks on every node: lab-cluster.sh
# does the work.
#
# GRAPH: the published upgrade graph. OUT gets what may leave the lab once
# lab-redact.py has been over it: nodes/NAME (logs and consoles),
# evidence/NAME, and result.json (lab-result.py), which
# `release-planner.py lab` reads.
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
export INSTALLED_RELEASE="$VERSION"
mkdir -p "$OUT" "$CLUSTER_DIR"
START=$SECONDS
# shellcheck source=scenario.sh
. "$HERE/scenario.sh"

RC=0
limited "$UP_TIMEOUT" cluster up "$VERSION" "$SIZE" \
    && limited "$CHECK_TIMEOUT" cluster check "$VERSION" "$GRAPH" "$OUT" || RC=1
limited "$LOGS_TIMEOUT" cluster logs "$OUT" || true

"$HERE/lab-result.py" "$OUT" "$CLUSTER_DIR" --scenario install --version "$VERSION" \
    --size "$SIZE" --fault "${LAB_FAULT:-none}" --exit-code "$RC" --seconds "$((SECONDS - START))" || RC=1
exit "$RC"
