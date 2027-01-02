#!/bin/bash
# Facts of the watch and of the two tracks: when each of them, and the
# promotion, last ran on main, as last-runs-{watch,cluster,node,promotion}.json in the
# directory $1 (release_planner/last_runs.py). A dry run of a track did none of
# its work, so it is no run here: its name says it. Nor is one for the components that a
# person asked for (take_now of cluster-track.yaml). A file is there only when its fetch
# succeeded. Needs the history of main, and GH_TOKEN with actions: read.
set -uo pipefail

facts="$(cd "$1" && pwd)" && cd "$(dirname "$0")/../../.." || exit 1
status=0

# fetch TRACK WORKFLOW
fetch() {
  local file="${facts}/last-runs-$1.json" since
  # the commit of main's own line that brought the workflow
  since="$(git log --first-parent -m --diff-filter=A --format=%cI -1 -- ".github/workflows/$2")"
  if [ -n "${since}" ] && RATE_LIMIT_NOTE="${file}.rate-limit" python3 bootc/upgrade/github_api.py \
      "repos/{owner}/{repo}/actions/workflows/$2/runs?branch=main&status=completed&per_page=100" |
      jq -e --arg since "${since}" \
        '{since: $since, runs: [.workflow_runs[]
           | select((.display_title // "") | endswith(", dry run") | not)
           | select((.display_title // "") | startswith("Cluster track, a person asked for ") | not)
           | {created_at, event, conclusion}]}' \
        > "${file}.part"; then
    mv "${file}.part" "${file}"
  else
    rm -f "${file}.part"
    echo "last-runs: could not read the runs of $2" >&2
    status=1
  fi
}

fetch watch release-watch.yaml
fetch cluster cluster-track.yaml
fetch node node-track.yaml
fetch promotion promotion.yaml
exit "${status}"
