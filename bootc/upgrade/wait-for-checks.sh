#!/bin/bash
# wait-for-checks.sh MINUTES SHA
#
# Waits until the required checks of the commit SHA have ended, green or red,
# at most MINUTES. SHA is the last commit of the release bot's pull request as
# this run of the cluster track wrote it; without one, or when somebody pushed
# another, there is nothing to wait for. For a moment after the push GitHub may
# still show what was there before, so that has to be so twice, a minute apart.
#
# It decides nothing and always exits 0: "release-planner.py bot-owned judge"
# looks at the checks again, and says which one is red, or did not end. An
# answer of GitHub that does not come is one more look.
#
# Runs in a checkout of the repository, with GH_TOKEN (pull-requests and
# checks: read), and BOT_BRANCH as bot-owned-facts.sh has it.
set -uo pipefail

MINUTES="$1" WRITTEN="$2"
UPGRADE="$(dirname "$(readlink -f "$0")")"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

end=$((SECONDS + MINUTES * 60))
other=0
while true; do
  rm -rf "$WORK/facts"
  mkdir "$WORK/facts"
  bash "$UPGRADE/bot-owned-facts.sh" "$WORK/facts" checks
  status=0
  python3 "$UPGRADE/release-planner.py" bot-owned ended \
    --facts "$WORK/facts" --written "$WRITTEN" || status=$?
  if [ "$status" = 3 ]; then other=$((other + 1)); else other=0; fi
  if [ "$status" = 0 ] || [ "$other" = 2 ]; then exit 0; fi
  if [ "$SECONDS" -ge "$end" ]; then
    echo "::warning::the required checks did not end in ${MINUTES} minutes"
    exit 0
  fi
  sleep 60
done
