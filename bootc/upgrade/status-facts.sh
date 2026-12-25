#!/bin/bash
# The facts of the status page (k4all#394), in the directory $1:
#   status-facts.sh DIR
# "release-planner.py status-page --help" says what each file has. It only
# reads GitHub's API, and takes no more of an answer than the page needs: no log,
# no name of a person or of a machine. A file is there only when its fetch
# succeeded; what is missing is "not known" on the page, and exit 1 here.
#
# Runs in a checkout with the history and the tags. Environment: GH_TOKEN with
# read access to contents, actions, issues and pull requests; GITHUB_REPOSITORY.
set -uo pipefail

mkdir -p "$1" && facts="$(cd "$1" && pwd)" && cd "$(dirname "$0")/../.." || exit 1
repository="repos/${GITHUB_REPOSITORY:-gpillon/k4all}"
status=0

# get PATH: an answer of the API
get() { python3 bootc/upgrade/github_api.py "${repository}/$1"; }

# keep NAME COMMAND...: the output of COMMAND as the fact NAME
keep() {
  local file="${facts}/$1"
  shift
  mkdir -p "$(dirname "${file}")"
  if "$@" > "${file}.part" && [ -s "${file}.part" ]; then
    mv "${file}.part" "${file}"
  else
    rm -f "${file}.part"
    echo "status-facts: no ${file#"${facts}/"}" >&2
    status=1
  fi
}

releases() {
  local latest
  latest="$(get releases/latest | jq -er .tag_name)" || return 1
  get "releases?per_page=100" | jq -e --arg latest "${latest}" \
    '[.[] | {tagName: .tag_name, publishedAt: .published_at, isDraft: .draft,
             isPrerelease: .prerelease, isLatest: (.tag_name == $latest)}]'
}

tags() {
  get git/matching-refs/tags/v | jq -e '[.[].ref | ltrimstr("refs/tags/")]'
}

workflows() {
  get "actions/workflows?per_page=100" | jq -e '[.workflows[] | {path, state}]'
}

issues() {
  # the API lists pull requests with the issues
  get "issues?state=open&labels=ready-for-human&per_page=100" |
    jq -e '[.[] | select(.pull_request | not) | {number, title, body}]'
}

pulls() {
  local open checks number head
  open="$(get "pulls?state=open&base=main&head=${GITHUB_REPOSITORY%%/*}:bot/cluster-track")" ||
    return 1
  checks='{}'
  while read -r number head; do
    checks="$(get "commits/${head}/check-runs?per_page=100" | jq -e --arg number "${number}" \
      --argjson checks "${checks}" \
      '$checks + {($number): [.check_runs[] | {name, conclusion}]}')" || return 1
  done < <(jq -r '.[] | "\(.number) \(.head.sha)"' <<< "${open}")
  jq -e --argjson checks "${checks}" \
    '[.[] | {number, title, autoMerge: (.auto_merge != null),
             checks: $checks[.number | tostring]}]' <<< "${open}"
}

# runs WORKFLOW [QUERY]: since when it is on main, and its last runs
runs() {
  local since
  since="$(git log --first-parent -m --diff-filter=A --format=%cI -1 -- ".github/workflows/$1")"
  [ -n "${since}" ] || return 1
  get "actions/workflows/$1/runs?per_page=50${2:-}" | jq -e --arg since "${since}" \
    '{since: $since,
      runs: [.workflow_runs[] | {id, created_at, event, status, conclusion}]}'
}

# build TAG: the newest build that the push of the tag started
build() {
  local run id
  run="$(get "actions/workflows/build.yaml/runs?branch=$1&event=push&per_page=1" |
    jq -e '.workflow_runs[0]')" || return 1
  id="$(jq -r .id <<< "${run}")"
  get "actions/runs/${id}/jobs?per_page=100" | jq -e --argjson run "${run}" \
    '{id: $run.id, status: $run.status, conclusion: $run.conclusion,
      bot: ($run.actor.type == "Bot"), jobs: [.jobs[] | {name, status, conclusion}]}'
}

keep releases.json releases
keep tags.json tags
keep workflows.json workflows
keep issues.json issues
keep pulls.json pulls

# MACHINES of release_planner/status.py. A workflow that is not in the
# repository is not built yet, and has no fact.
while read -r key workflow query; do
  if [ -e ".github/workflows/${workflow}" ]; then
    keep "runs-${key}.json" runs "${workflow}" "${query}"
  fi
done << 'MACHINES'
watch release-watch.yaml &branch=main
cluster cluster-track.yaml &branch=main
node node-track.yaml &branch=main
promotion promotion.yaml &branch=main
vm-weekly vm-test-weekly.yaml &branch=main
lab lab.yaml
MACHINES

# The releases that the page shows, one more to compare the oldest with, and
# what is tagged above the newest.
final='^v[0-9]+\.[0-9]+\.[0-9]+$'
if [ -e "${facts}/releases.json" ]; then
  latest="$(jq -r '.[] | select(.isLatest) | .tagName' "${facts}/releases.json")"
  published="$(jq -r '.[] | select(.isDraft | not) | .tagName' "${facts}/releases.json" |
    grep -E "${final}" | sort -rV)"
  below="$(sed -n "/^${latest//./\\.}\$/,\$p" <<< "${published}" | head -6)"
  above=""
  if [ -e "${facts}/tags.json" ]; then
    above="$(jq -r '.[]' "${facts}/tags.json" | grep -E "${final}" | sort -rV |
      sed "/^${latest//./\\.}\$/,\$d" | head -3)"
  fi
  for tag in ${above} $(head -5 <<< "${below}"); do
    keep "builds/${tag}.json" build "${tag}"
  done
  for tag in ${below}; do
    for path in bootc/Containerfile bootc/overlay/usr/local/share/k4all-release.yaml; do
      keep "tags/${tag}/${path}" git show "${tag}:${path}"
    done
  done
fi

# The new versions of the components. A test replaces it.
${STATUS_UPSTREAM:-bash bootc/upgrade/watch-facts/upstream.sh "${facts}"} ||
  { echo "status-facts: no upstream.json" >&2; status=1; }
exit "${status}"
