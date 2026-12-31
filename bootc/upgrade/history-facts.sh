#!/bin/bash
# The facts of the history (k4all#399), in the directory $1:
#   history-facts.sh DIR
# "release-planner.py history-events --help" says what each file has. It only
# reads: GitHub's API, and git. It takes no more of an answer than an event needs:
# no log, no name of a person or of a machine. A file is there only when its fetch
# succeeded; exit 1 when one is missing. The next run finds what this one missed.
#
# Only what belongs to main is asked for, and the pushes of tags: never a pull
# request, and no run of another branch.
#
# Runs in a checkout with the history and the tags. Environment: GH_TOKEN with
# read access to contents, actions, issues and pull requests; GITHUB_REPOSITORY.
set -uo pipefail

mkdir -p "$1" && facts="$(cd "$1" && pwd)" && cd "$(dirname "$0")/../.." || exit 1
export GITHUB_REPOSITORY="${GITHUB_REPOSITORY:-gpillon/k4all}"
repository="repos/${GITHUB_REPOSITORY}"
first=v2.7.0        # FIRST of release_planner/history_events.py
# What is older is asked for only while the history has nothing. A run can start
# again for 30 days, and this job can be off for some time.
recent="$(date -u -d '45 days ago' +%FT%TZ)" || exit 1
status=0

# get PATH: an answer of the API
get() { python3 bootc/upgrade/github_api.py "${repository}/$1"; }

missing() {
  echo "history-facts: no $1" >&2
  status=1
}

# keep NAME COMMAND...: the output of COMMAND as the fact NAME
keep() {
  local file="${facts}/$1"
  shift
  mkdir -p "$(dirname "${file}")"
  if "$@" > "${file}.part" && [ -s "${file}.part" ]; then
    mv "${file}.part" "${file}"
  else
    rm -f "${file}.part"
    missing "${file#"${facts}/"}"
  fi
}

# has PATTERN: whether the history has such an event
has() { compgen -G "${facts}/known/events/$1" > /dev/null; }

who='if . == null then null elif .type == "Bot" then "bot" else "person" end'

releases() {
  local latest
  latest="$(get releases/latest | jq -er .tag_name)" || return 1
  # records: what a promotion leaves (k4all#254), with the number of its run
  get "releases?per_page=100" | jq -e --arg latest "${latest}" '
    [.[] | {tag: .tag_name, published: .published_at, draft, prerelease,
            latest: (.tag_name == $latest), records: [.assets[]?
              | select(.name | test("^promotion(-[0-9TZ-]+)?[.]json$"))
              | {id, name, created: .created_at, run: null}]}]' |
    records
}

# records: the numbers of the runs that left the records, from the records
records() {
  local rows id run
  rows="$(cat)" && [ -n "${rows}" ] || return 1
  for id in $(jq -r '.[].records[].id' <<< "${rows}"); do
    run="$(gh api -H 'Accept: application/octet-stream' "${repository}/releases/assets/${id}" |
      jq '.run | if type == "string" then (capture("/actions/runs/(?<id>[0-9]+)") | .id | tonumber)
          // null else null end' 2> /dev/null)" || run=null
    rows="$(jq --argjson id "${id}" --argjson run "${run:-null}" \
      '(.[].records[] | select(.id == $id) | .run) = $run' <<< "${rows}")" || return 1
  done
  jq 'del(.[].records[].id)' <<< "${rows}"
}

# attempts RUN: RUN, and the ones that it had before, each as a line
attempts() {
  local at last id
  last="$(jq .run_attempt <<< "$1")" && id="$(jq .id <<< "$1")" || return 1
  for ((at = 1; at < last; at++)); do
    get "actions/runs/${id}/attempts/${at}" | jq -c . || return 1
  done
  jq -c . <<< "$1"
}

# build TAG: the attempts of the build that the push of the tag started, the newest first.
# []: GitHub answered, and has none any more
build() {
  local run rows='[]' jobs
  while read -r run; do
    [ "${run}" != null ] || return 1        # what is asked for in <() fails like this
    jobs="$(get "actions/runs/$(jq .id <<< "${run}")/attempts/$(jq .run_attempt <<< "${run}")/jobs?per_page=100")" ||
      return 1
    rows="$(jq -n --argjson rows "${rows}" --argjson run "${run}" --argjson jobs "${jobs}" '
      [$run | {id, attempt: .run_attempt, ended: .updated_at, status, conclusion,
               by: (.actor | '"${who}"'),
               jobs: [$jobs.jobs[] | {name, conclusion}]}] + $rows')" || return 1
  done < <(get "actions/workflows/build.yaml/runs?branch=$1&event=push&per_page=1" |
    jq -c '.workflow_runs[0] // empty' | while read -r run; do attempts "${run}"; done || echo null)
  jq . <<< "${rows}"
}

# What the name of a run of the lab says (run-name in lab.yaml), or null.
lab_test='(capture("^Lab: (?<scenario>smoke|install|hop|sync) of "
  + "(?<version>v[0-9]+[.][0-9]+[.][0-9]+(-[0-9A-Za-z.]+)?|the newest release)"
  + "(?<controls>, on three control planes)?(, with (?<cni>Cilium|Calico))?"
  + "(?<graph>, with another graph)?(, broken on purpose: (?<fault>[a-z0-9-]+))?$")
  | {scenario, version: (if .version == "the newest release" then "latest" else .version end),
     network: (.cni | if . then ascii_downcase else null end), graph: (.graph != null), fault}
    + (if .controls then {controls: true} else {} end))
  // null'

# lab: the runs of the lab. reached: whether a lab took one that failed; null: not known
lab() {
  local run rows='[]' reached
  while read -r run; do
    [ "${run}" != null ] || return 1
    reached=null
    if jq -e '.conclusion == "failure"' <<< "${run}" > /dev/null; then
      reached="$(get "actions/runs/$(jq .id <<< "${run}")/attempts/$(jq .run_attempt <<< "${run}")/jobs?per_page=100" |
        jq 'any(.jobs[]; (.labels | index("self-hosted")) and (.runner_name // "") != "")')" ||
        reached=null
    fi
    rows="$(jq -c --argjson run "${run}" --argjson reached "${reached:-null}" '. + [$run
      | {id, attempt: .run_attempt, created: .created_at, ended: .updated_at, status, conclusion,
         reached: $reached, test: (.display_title | '"${lab_test}"')}]' <<< "${rows}")" || return 1
  done < <(get "actions/workflows/lab.yaml/runs?branch=main&per_page=100" |
    jq -c '.workflow_runs[] | select(.event | IN("schedule", "workflow_dispatch"))' |
    while read -r run; do attempts "${run}" || echo null; done || echo null)
  jq . <<< "${rows}"
}

# runs WORKFLOW: its last runs on main. A run of another branch is somebody's experiment.
runs() {
  get "actions/workflows/$1/runs?branch=main&per_page=100" | jq -e '
    {complete: (.total_count <= (.workflow_runs | length)),
     runs: [.workflow_runs[] | {id, created: .created_at, ended: .updated_at, event, conclusion}]}'
}

# first_text NUMBER: what a ticket said when it was opened: the next run changes its text.
# null: it was changed, and GitHub does not have that text any more
first_text() {
  gh api graphql -f query='query($owner: String!, $name: String!, $number: Int!) {
      repository(owner: $owner, name: $name) { issue(number: $number) {
        body lastEditedAt includesCreatedEdit userContentEdits(last: 1) { nodes { diff } } } } }' \
    -f owner="${GITHUB_REPOSITORY%%/*}" -f name="${GITHUB_REPOSITORY#*/}" -F number="$1" |
    jq '.data.repository.issue // error("no such ticket") | if .lastEditedAt == null then .body
        elif .includesCreatedEdit then .userContentEdits.nodes[0].diff else null end'
}

# The tickets of the tracks; the API lists pull requests with them. first: the text that each
# was opened with. main: whether the run named in it was one of main, and not somebody's
# experiment; null: not asked, the ticket is older than what this run looks for. An issue
# starts "Update answers", and a change of main "Ready updates".
tickets() {
  local row number text run main rows='[]'
  while read -r row; do
    [ "${row}" != null ] || return 1
    number="$(jq .number <<< "${row}")" && text=null && main=null || return 1
    if has "problems/${number}/opened.json"; then
      main=true
    elif jq -e --arg since "${since}" '.opened >= $since' <<< "${row}" > /dev/null; then
      text="$(first_text "${number}")" || return 1
      run="$(jq -er --argjson text "${text}" '$text // .body
        | capture("(^|\n)Last red run: \\S*/actions/runs/(?<id>[0-9]+)") | .id' <<< "${row}")" &&
        main="$(get "actions/runs/${run}" |
          jq '.head_branch == "main" and (.event | IN("schedule", "workflow_dispatch", "push", "issues"))')" || return 1
    fi
    rows="$(jq --argjson row "${row}" --argjson first "${text}" --argjson main "${main}" \
      '. + [$row + {$first, $main}]' <<< "${rows}")" || return 1
  done < <(get "issues?state=all&creator=github-actions%5Bbot%5D&per_page=100" | jq -c '
    .[] | select((.pull_request | not) and .user.login == "github-actions[bot]"
                 and ((.body // "") | contains("<!-- k4all-track: ")))
    | {number, opened: .created_at, closed: .closed_at, closedBy: (.closed_by | '"${who}"'), body}' ||
    echo null)
  jq . <<< "${rows}"
}

# closed_pulls: the last pull requests of the bot from its branches of the cluster track that
# were closed and not merged, one a line. It uses the next name only when the one before it has
# a pull request (release_planner/bot_branches.py). Anybody can open one from such a branch.
closed_pulls() {
  local branch=bot/cluster-track name page nth=1
  name="${branch}"
  while page="$(get "pulls?state=all&base=main&head=${GITHUB_REPOSITORY%%/*}:${name}&per_page=50")"; do
    [ "$(jq length <<< "${page}")" != 0 ] || return 0
    jq -c --arg since "${since}" '.[]
      | select(.merged_at == null and .state == "closed" and .closed_at >= $since)
      | select(.user.login // "" | endswith("[bot]"))
      | {number, closed: .closed_at, title}' <<< "${page}" || return 1
    nth=$((nth + 1))
    name="${branch}.${nth}"
  done
  return 1
}

# The pull requests of the bot that were closed and not merged, and who did that.
declined() {
  local row by rows='[]'
  while read -r row; do
    [ "${row}" != null ] || return 1
    if has "updates/declined-$(jq .number <<< "${row}").json"; then continue; fi
    by="$(get "issues/$(jq .number <<< "${row}")" | jq '.closed_by | '"${who}")" || return 1
    rows="$(jq --argjson row "${row}" --argjson by "${by:-null}" '. + [$row + {by: $by}]' \
      <<< "${rows}")" || return 1
  done < <(closed_pulls || echo null)
  jq . <<< "${rows}"
}

# The files with the pins and with the decisions of the maintainer.
paths=(bootc/Containerfile bootc/overlay/usr/local/share/k4all-release.yaml
       bootc/upgrade/releases.yaml bootc/upgrade/holds.yaml bootc/upgrade/acceptances.yaml
       bootc/upgrade/acknowledgements.yaml)
# Where the pins are, in the words of each tree. A merge that changes it alone is no event.
policy=bootc/upgrade/bump-policy.yaml

# changes: the merges into main that touched one of them. One whose pull request
# could not be read is left out, so that the next run finds it with all that it has.
changes() {
  local at=0 sha time subject number pull when from rows='[]'
  git rev-parse --quiet --verify "${first}^{commit}" > /dev/null || return 1
  while IFS=$'\t' read -r sha time subject; do
    # all the events of a merge have its commit in their name
    if has "updates/merged-${sha:0:10}.json" || has "*/*/*-${sha:0:10}.json"; then continue; fi
    pull=null
    if [[ "${subject}" =~ ^Merge\ pull\ request\ \#([0-9]+)\  ]] ||
       [[ "${subject}" =~ \(\#([0-9]+)\)$ ]]; then
      number="${BASH_REMATCH[1]}"
      # whoever writes the message can write any number
      if ! pull="$(get "pulls/${number}" | jq --arg sha "${sha}" 'if .merge_commit_sha == $sha
          then {number, by: (.merged_by | '"${who}"'), author: (.user | '"${who}"')}
          else null end')"; then
        missing "pull request ${number}"
        continue
      fi
    fi
    for when in before after; do
      from="${sha}"
      if [ "${when}" = before ]; then from="${sha}^1"; fi
      for path in "${paths[@]}" "${policy}"; do
        mkdir -p "$(dirname "${facts}/changes/${at}/${when}/${path}")"
        if git cat-file -e "${from}:${path}" 2> /dev/null; then
          git show "${from}:${path}" > "${facts}/changes/${at}/${when}/${path}" || return 1
        fi
      done
    done
    rows="$(jq --arg commit "${sha}" --arg time "${time}" --argjson pull "${pull:-null}" \
      '. + [{$commit, $time, $pull}]' <<< "${rows}")" || return 1
    at=$((at + 1))
  done < <(TZ=UTC git log --first-parent --since="${since}" --date=format-local:%FT%TZ \
    --format='%H%x09%cd%x09%s' "${first}..HEAD" -- "${paths[@]}")
  jq . <<< "${rows}" > "${facts}/changes.json"
}

bash bootc/upgrade/history-read.sh "${facts}" || status=1
since=1970-01-01T00:00:00Z
if has '*'; then since="${recent}"; fi

keep releases.json releases
keep lab.json lab
keep declined.json declined
changes || { rm -f "${facts}/changes.json"; missing changes.json; }

# MACHINES of release_planner/status.py, and the runs in which somebody approved a
# release. A workflow that is not in the repository is not built yet, and has no fact.
while read -r key workflow; do
  if [ -e ".github/workflows/${workflow}" ]; then
    keep "runs-${key}.json" runs "${workflow}"
  fi
done << 'MACHINES'
watch release-watch.yaml
cluster cluster-track.yaml
ready-updates ready-updates.yaml
update-answers update-answers.yaml
node node-track.yaml
promotion promotion.yaml
approval approval.yaml
vm-weekly vm-test-weekly.yaml
MACHINES
# After the runs: one that ends in between is not in their list yet, and so no red that
# left no ticket.
keep tickets.json tickets

if [ -e "${facts}/releases.json" ]; then
  for tag in $(jq -r --arg since "${since}" '.[]
      | select((.draft | not) and .published >= $since) | .tag' "${facts}/releases.json" |
      grep -E '^v[0-9]+\.[0-9]+\.[0-9]+$'); do
    if [ "$(printf '%s\n' "${first}" "${tag}" | sort -V | head -1)" = "${first}" ]; then
      keep "builds/${tag}.json" build "${tag}"
    fi
  done
  mkdir -p "${facts}/builds"
fi
exit "${status}"
