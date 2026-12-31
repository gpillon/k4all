#!/bin/bash
# build-facts.sh SHA [MINUTES]
#
# Prints the builds of the commit SHA that somebody started by hand, as the node track starts the
# one of its pull request (node-track.yaml, the job candidate), the newest first:
# [{id, status, conclusion, url, jobs: [{name, conclusion}]}]. The jobs are those of the last
# attempt. With MINUTES it first waits until the newest one has ended, at most that long: a build
# with its ISOs and its VM tests takes more than an hour. For one that did not start it waits ten
# minutes. It decides nothing: the planner says what is red (node_track.wrong_build).
#
# Runs anywhere, with GH_TOKEN (actions: read) and GITHUB_REPOSITORY. Exit 1 when GitHub did not
# answer: then it prints nothing.
set -euo pipefail

SHA="$1" MINUTES="${2:-0}"
[[ "$SHA" =~ ^[0-9a-f]{40}$ ]] || { echo "build-facts: no commit" >&2; exit 1; }

# A fork can have the same commit: only the runs of this repository.
runs() {
  gh api "repos/{owner}/{repo}/actions/workflows/build.yaml/runs?event=workflow_dispatch&head_sha=${SHA}&per_page=50" |
    jq -e --arg sha "$SHA" '[.workflow_runs[]
      | select(.head_sha == $sha and .head_repository.full_name == .repository.full_name)
      | {id, status, conclusion, url: .html_url, created_at}] | sort_by(.created_at, .id) | reverse'
}

end=$((SECONDS + MINUTES * 60)) start=$((SECONDS + 600))
while [ "$SECONDS" -lt "$end" ]; do
  # an answer that does not come is one more look
  state="$(runs | jq -r '.[0].status // "none"')" || state=unknown
  if [ "$state" = completed ] || { [ "$state" = none ] && [ "$SECONDS" -ge "$start" ]; }; then break; fi
  sleep 60
done

found="$(runs)"
jobs='[]'
id="$(jq -r '.[0].id // empty' <<< "$found")"
if [ -n "$id" ]; then
  jobs="$(gh api --paginate "repos/{owner}/{repo}/actions/runs/${id}/jobs?filter=latest&per_page=100" |
    jq -s '[.[].jobs[] | {name, conclusion}]')"
fi
# of an older one nobody asks
jq --argjson jobs "$jobs" 'to_entries | map(.value + {jobs: (if .key == 0 then $jobs else [] end)})' <<< "$found"
