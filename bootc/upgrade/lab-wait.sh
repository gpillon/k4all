#!/bin/bash
# lab-wait.sh RUN MINUTES [OUTPUT]
#
# Waits until the run RUN of lab.yaml has ended, at most MINUTES. The file OUTPUT gets
# green=true when GitHub says that the whole run was green: then the release may need its next
# lab test. It says so a minute after the end: the planner reads GitHub's lists of runs and of
# artifacts, and the end or the result may come into them late. After any other end, and when
# the time is over, nothing follows from here, and the clock of lab-candidate.yaml asks what is
# due. So a lab that is broken is not asked again at once, and a run that somebody cancelled
# does not come back at once.
#
# It decides nothing about the release, and takes nothing from the run but GitHub's own word
# on it. An answer of GitHub that does not come is one more look. It always exits 0.
#
# Needs a GH_TOKEN with actions: read. Environment: GITHUB_REPOSITORY (default
# gpillon/k4all); for the tests LOOK_WAIT, the seconds between two looks (default 60).
set -uo pipefail

RUN="$1" MINUTES="$2" OUTPUT="${3:-}"
REPOSITORY="${GITHUB_REPOSITORY:-gpillon/k4all}"

end=$((SECONDS + MINUTES * 60))
while :; do
  how="$(gh api "repos/$REPOSITORY/actions/runs/$RUN" |
    jq -r 'select(.status == "completed") | "ended: \(.conclusion)"')" || how=""
  if [ -n "$how" ]; then break; fi
  if [ "$SECONDS" -ge "$end" ]; then
    echo "The lab run $RUN did not end in $MINUTES minutes. The clock asks what is due after it"
    exit 0
  fi
  sleep "${LOOK_WAIT:-60}"
done
echo "The lab run $RUN $how"
if [ "$how" != "ended: success" ]; then
  echo "Only a green run is followed by the next test at once. The clock asks what is due"
elif [ -n "$OUTPUT" ]; then
  sleep "${LOOK_WAIT:-60}"
  echo "green=true" >>"$OUTPUT"
fi
