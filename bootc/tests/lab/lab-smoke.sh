#!/bin/bash
# lab-smoke.sh VERSION GRAPH OUT: the smoke scenario of the lab workflow.
# Installs one nested k4all node from the bootstrap ISO of the release
# VERSION, on the private bridge (lab-network.sh up, before), and runs the
# node checks on it: the VM test's own scripts, on another network.
#
# GRAPH: the published upgrade graph. OUT gets what may leave the lab once
# lab-redact.py has been over it: the evidence, the logs, and result.json,
# {scenario, version, fault (none), passed, seconds, failures}, which `release-planner.py
# lab` reads. Exit 0 when the test passed.
#
# WORK_DIR (default OUT.work) holds the ISO and the node's disk.
# shellcheck disable=SC2154 # LAB_*: from network.env
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TESTS="$(dirname "$HERE")"
VERSION=${1:?}
GRAPH=${2:?}
OUT=${3:?}
WORK_DIR="${WORK_DIR:-$OUT.work}"
mkdir -p "$OUT/evidence" "$WORK_DIR"
START=$SECONDS

# shellcheck source=network.env
. "$HERE/network.env"
read -r NET_TAP NET_MAC SSH_HOST < <("$HERE/lab-network.sh" node control)
export NET_TAP NET_MAC SSH_HOST WORK_DIR
export SSH_PORT=22 GUEST_HOST_IP="$LAB_HOST_IP"
export KEEP_WORK_DIR=true REQUIRE_KVM=true
# A lab may have slow disks, and etcd in the node waits for each flush.
export DISK_CACHE=unsafe
export INSTALL_TIMEOUT=3600 BOOT_TIMEOUT=900 CLUSTER_TIMEOUT=1800 OPERATOR_TIMEOUT=3600
export AFTER_INSTALL="$TESTS/vm/after-install.sh"
export KNOWN_UNITS="$TESTS/vm/known-failed-units.txt" INSTALLED_RELEASE="$VERSION"
export VM_JOB=fresh VM_CANDIDATE="$VERSION" VM_GRAPH="$GRAPH" EVIDENCE_DIR="$OUT/evidence"

RC=0
if ISO=$("$TESTS/vm/fetch-iso.sh" release "$VERSION" "$WORK_DIR/iso" | tail -1); then
    "$TESTS/test-iso-install.sh" "$ISO" || RC=$?
    cp "$WORK_DIR"/*.log "$OUT/" 2>/dev/null || true
else
    RC=1
    echo "FAIL iso: cannot fetch the bootstrap ISO of $VERSION" >"$OUT/evidence/checks.txt"
fi

python3 - "$OUT" "$VERSION" "$RC" "$((SECONDS - START))" <<'PY'
import json, os, sys
out, version, rc, seconds = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4])
checks = os.path.join(out, "evidence", "checks.txt")
lines = []
if os.path.exists(checks):
    with open(checks, encoding="utf-8", errors="replace") as fh:
        lines = fh.read().splitlines()
failures = [line for line in lines if line.startswith("FAIL ")]
if rc and not failures:
    failures = ["the install or the boot failed: see the job's log"]
with open(os.path.join(out, "result.json"), "w", encoding="utf-8") as fh:
    json.dump({"scenario": "smoke", "version": version, "fault": "none", "passed": rc == 0,
               "seconds": seconds, "failures": failures if rc else []}, fh, indent=2)
PY
exit "$RC"
