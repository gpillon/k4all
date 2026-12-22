#!/bin/bash
# Facts of the weekly watch: what came to main since the last release of the
# cluster and of the node track, and whether the work before the reboot
# changed, as classify-{cluster,node,pre-reboot}.json in the directory $1
# (release_planner/classifier.py). A file is there only when its fetch succeeded.
set -uo pipefail

upgrade="$(cd "$(dirname "$0")/.." && pwd)"
python3 -c 'import yaml' 2>/dev/null || python3 -m pip install --user pyyaml
status=0

# keep NAME COMMAND...: the output of COMMAND as the fact NAME
keep() {
  local file="${facts}/classify-$1.json"
  shift
  if "$@" > "${file}.part"; then
    mv "${file}.part" "${file}"
  else
    rm -f "${file}.part"
    status=1
  fi
}

facts="$(cd "$1" && pwd)" && cd "${upgrade}" || exit 1
latest="$(gh api 'repos/{owner}/{repo}/releases/latest' --jq .tag_name)" || exit 1
since="$(python3 release-planner.py classify-since --latest "${latest}")" || exit 1
cluster="$(jq -er .cluster <<< "${since}")" || exit 1
node="$(jq -er .node <<< "${since}")" || exit 1

keep cluster python3 fetch-changes.py "${cluster}"
keep node python3 fetch-changes.py "${node}"
keep pre-reboot python3 release-planner.py pre-reboot --since "${node}"
exit "${status}"
