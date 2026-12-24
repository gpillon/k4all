#!/bin/bash
# Facts of the watch: what came to main since the last release of the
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
  if RATE_LIMIT_NOTE="${file}.rate-limit" "$@" > "${file}.part"; then
    mv "${file}.part" "${file}"
  else
    rm -f "${file}.part"
    status=1
  fi
}

facts="$(cd "$1" && pwd)" && cd "${upgrade}" || exit 1
# an answer of an earlier run says nothing about this commit
rm -f "${facts}"/classify-{cluster,node,pre-reboot}.json{,.part,.rate-limit}
note="${facts}/classify-cluster.json.rate-limit"
if ! latest="$(RATE_LIMIT_NOTE="${note}" python3 github_api.py 'repos/{owner}/{repo}/releases/latest' |
    jq -er .tag_name)"; then
  # without the release none of the three facts can be fetched
  if [ -e "${note}" ]; then
    cp "${note}" "${facts}/classify-node.json.rate-limit"
    cp "${note}" "${facts}/classify-pre-reboot.json.rate-limit"
  fi
  exit 1
fi
since="$(python3 release-planner.py classify-since --latest "${latest}")" || exit 1
cluster="$(jq -er .cluster <<< "${since}")" || exit 1
node="$(jq -er .node <<< "${since}")" || exit 1

keep cluster python3 fetch-changes.py "${cluster}"
keep node python3 fetch-changes.py "${node}"
keep pre-reboot python3 release-planner.py pre-reboot --since "${node}"
exit "${status}"
