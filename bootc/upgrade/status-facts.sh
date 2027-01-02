#!/bin/bash
# The facts of the status page (k4all#394), in the directory $1:
#   status-facts.sh DIR
# "release-planner.py status-page --help" says what each file has. It only
# reads GitHub's API, and takes no more of an answer than the page needs: no log,
# no name of a person or of a machine. A file is there only when its fetch
# succeeded; what is missing is "not known" on the page, and exit 1 here.
#
# Runs in a checkout with the history and the tags. Environment: GH_TOKEN with
# read access to contents, actions, checks, issues and pull requests;
# GITHUB_REPOSITORY.
set -uo pipefail

mkdir -p "$1" && facts="$(cd "$1" && pwd)" && cd "$(dirname "$0")/../.." || exit 1
# shellcheck source=bootc/upgrade/bot-lib.sh
. bootc/upgrade/bot-lib.sh || exit 1
export GITHUB_REPOSITORY="${GITHUB_REPOSITORY:-gpillon/k4all}"
repository="repos/${GITHUB_REPOSITORY}"
work="$(mktemp -d)" && trap 'rm -rf "${work}"' EXIT || exit 1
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
    '[.[] | {tagName: .tag_name, publishedAt: .published_at, updatedAt: .updated_at,
             isDraft: .draft, isPrerelease: .prerelease, isLatest: (.tag_name == $latest)}]'
}

tags() {
  get git/matching-refs/tags/v | jq -e '[.[].ref | ltrimstr("refs/tags/")]'
}

workflows() {
  get "actions/workflows?per_page=100" | jq -e '[.workflows[] | {path, state}]'
}

issues() {
  # the API lists pull requests with the issues. bot: track-issue.sh wrote it
  get "issues?state=open&labels=ready-for-human&per_page=100" |
    jq -e '[.[] | select(.pull_request | not) |
            {number, title, body, bot: (.user.login == "github-actions[bot]")}]'
}

# The open pull request of the bot from one of its branches of the cluster track: how a
# person can stop it, and its checks. Anybody can open one from a branch that is there.
# changesAsked: the last word of somebody who can write here is "changes
# requested"; a comment takes nothing back.
pulls() {
  local open number head pull checks reviews commit found='[]'
  open="$(get "pulls?state=open&base=main&per_page=100" |
    jq -r --arg names "${CLUSTER_BRANCHES}" '.[]
      | select(.head.repo.full_name == .base.repo.full_name and (.head.ref | test($names))
               and (.user.login // "" | endswith("[bot]")))
      | "\(.number) \(.head.sha)"')" || return 1
  while read -r number head; do
    [ -n "${number}" ] || continue
    pull="$(get "pulls/${number}")" && commit="$(get "commits/${head}")" &&
      checks="$(get "commits/${head}/check-runs?filter=latest&per_page=100")" &&
      reviews="$(get "pulls/${number}/reviews?per_page=100")" || return 1
    found="$(jq -en --argjson found "${found}" --argjson pull "${pull}" --argjson checks "${checks}" \
      --argjson reviews "${reviews}" --argjson commit "${commit}" '
      ["CONTRIBUTOR", "FIRST_TIMER", "FIRST_TIME_CONTRIBUTOR", "MANNEQUIN", "NONE"] as $outsiders |
      $found + [$pull | {
        number, title, draft, labels: [.labels[].name], state: .mergeable_state,
        committed: $commit.commit.committer.date,
        changesAsked: ([$reviews[]
          | select(.state != "COMMENTED" and (.author_association | IN($outsiders[]) | not))]
          | group_by(.user.login) | any(.[]; last.state == "CHANGES_REQUESTED")),
        checks: [$checks.check_runs[] | {id, name, app: .app.slug, status, conclusion,
                                         completed: .completed_at}]}]')" || return 1
  done <<< "${open}"
  jq . <<< "${found}"
}

# What the name of a run of the lab says (run-name in lab.yaml), or null. No
# other word of the name is kept: somebody wrote the version by hand.
lab_test='(capture("^Lab: (?<scenario>smoke|install|hop|sync) of "
  + "(?<version>v[0-9]+[.][0-9]+[.][0-9]+(-[0-9A-Za-z.]+)?|the newest release)"
  + "(?<controls>, on three control planes)?(?<cilium>, with Cilium)?(?<graph>, with another graph)?(, broken on purpose: (?<fault>[a-z0-9-]+))?$")
  | {scenario, version: (if .version == "the newest release" then "latest" else .version end),
     graph: (.graph != null), fault, cni: (if .cilium then "cilium" else "calico" end)}
    + (if .controls then {controls: true} else {} end)) // null'

# reached RUNS: whether a lab took the last runs of the lab that failed. One that
# was refused, or for which no lab was on, tested nothing. Not more than 10 are
# asked for. null: not known, and then it counts as a test that failed.
reached() {
  local runs id jobs answer
  runs="$(cat)"
  for id in $(jq -r '[.runs[] | select(.test != null and .test.fault == null
                       and .conclusion == "failure") | .id][:10][]' <<< "${runs}"); do
    jobs="$(get "actions/runs/${id}/jobs?per_page=100")" || jobs=null
    answer="$(jq 'if . == null then null else
      any(.jobs[]; (.labels | index("self-hosted")) and (.runner_name // "") != "") end' \
      <<< "${jobs}")" || answer=null
    runs="$(jq --argjson id "${id}" --argjson answer "${answer:-null}" \
      '.runs |= map(if .id == $id then .reached = $answer else . end)' <<< "${runs}")" || return 1
  done
  jq . <<< "${runs}"
}

# failed_jobs RUNS: the names of the jobs that failed in the newest build of main with a result,
# when that one is red. null: not known. The events are the ones that a fork cannot have. main has
# builds, so a list without any is no answer.
failed_jobs() {
  local runs id jobs
  runs="$(cat)"
  id="$(jq -r '[.runs[] | select((.event | IN("push", "schedule", "workflow_dispatch"))
                 and (.conclusion | IN("success", "failure")))]
               | max_by(.created_at, .id) | select(.conclusion == "failure") | .id' <<< "${runs}")" || return 1
  if [ -n "${id}" ]; then
    jobs="$(get "actions/runs/${id}/jobs?per_page=100" | jq -e '[.jobs[]
      | select(.conclusion | IN("failure", "timed_out")) | .name]')" || jobs=null
    runs="$(jq --argjson id "${id}" --argjson jobs "${jobs}" \
      '.runs |= map(if .id == $id then .jobs = $jobs else . end)' <<< "${runs}")" || return 1
  fi
  jq -e 'select(.runs != [])' <<< "${runs}"
}

# The runs of a list that did the work of their workflow: no dry run, and none of the cluster
# track for the components that a person asked for. The name of a run says it.
real='select((.display_title // "") | endswith(", dry run") | not)
  | select((.display_title // "") | startswith("Cluster track, a person asked for ") | not)'

# runs WORKFLOW: since when it is on main, and its last runs there. A run of
# another branch is somebody's experiment, and a dry run of the cluster track did
# none of its work. As many as GitHub gives at once: every new issue is a run of
# "Update answers", and the one of the morning must not fall out of the list.
runs() {
  local since test='' real="${real}" more=cat
  since="$(git log --first-parent -m --diff-filter=A --format=%cI -1 -- ".github/workflows/$1")"
  [ -n "${since}" ] || return 1
  case "$1" in
    lab.yaml) test="+ {test: (.display_title | ${lab_test})}" more=reached ;;
    build.yaml) real=. more=failed_jobs ;;    # it has no dry run, and its title is a commit's
  esac
  get "actions/workflows/$1/runs?branch=main&per_page=100" | jq -e --arg since "${since}" \
    "{since: \$since,
      runs: [.workflow_runs[] | ${real}
             | {id, created_at, event, status, conclusion} ${test}]}" | "${more}"
}

# build TAG: the newest build that the push of the tag started
build() {
  local run id
  run="$(get "actions/workflows/build.yaml/runs?branch=$1&event=push&per_page=1" |
    jq -e '.workflow_runs[0]')" || return 1
  id="$(jq -r .id <<< "${run}")"
  get "actions/runs/${id}/jobs?per_page=100" | jq -e --argjson run "${run}" \
    '{id: $run.id, started: $run.run_started_at, status: $run.status, conclusion: $run.conclusion,
      bot: ($run.actor.type == "Bot"), jobs: [.jobs[] | {name, status, conclusion}]}'
}

# last_run WORKFLOW CONCLUSION...: {id, created_at} of the newest run on main that
# ended like that, or null. The branch of a fork can be named main too, but these
# events are never the ones of a fork.
last_run() {
  local workflow="$1"
  shift
  get "actions/workflows/${workflow}/runs?branch=main&status=completed&per_page=50" |
    jq '[.workflow_runs[] | select(.event | IN("schedule", "workflow_dispatch", "workflow_run"))
         | select(.conclusion | IN($ARGS.positional[]))][0]
        | if . then {id, created_at} else null end' --args "$@"
}

# packed RUN NAME FILE: FILE of the artifact NAME of a run, or nothing when the
# run has none
packed() {
  local id
  id="$(get "actions/runs/$1/artifacts?name=$2" |
    jq -r '[.artifacts[] | select(.expired | not) | .id][0] // ""')" || return 1
  [ -n "${id}" ] || return 0
  gh api "${repository}/actions/artifacts/${id}/zip" > "${work}/$2.zip" || return 1
  python3 -I -c 'import sys, zipfile
sys.stdout.buffer.write(zipfile.ZipFile(sys.argv[1]).read(sys.argv[2]))' "${work}/$2.zip" "$3"
}

# What the last page could not read, and since when: a gap that lasts is another
# thing than one of today. The page is in the artifact of its run.
previous() {
  local run page=''
  run="$(last_run status-page.yaml success)" || return 1
  if [ "${run}" != null ]; then
    page="$(packed "$(jq .id <<< "${run}")" status-page status.json)" || return 1
  fi
  jq -e '{unread: (.unread // {})}' <<< "${page:-{\}}"
}

# What the last weekly check says of the security problems that it does not call
# red. To look again takes the whole system image, so its answer is read.
advisories() {
  local run verdict
  run="$(last_run release-watch.yaml success failure)" && [ "${run}" != null ] &&
    verdict="$(packed "$(jq .id <<< "${run}")" watch-verdict verdict.json)" || return 1
  jq -e --argjson run "${run}" '[.sections[] | select(.title == "Security advisories")][0]
    | select(.) | {run: $run.id, day: $run.created_at[:10], lines}' <<< "${verdict}"
}

# What the cluster track waited for in its last real run: its own plan says it (cut.py). A run of
# a week that is not the track's has no plan, so the one before it counts. null: none has one.
cluster_waits() {
  local id plan
  for id in $(jq -r '[.runs[] | select(.conclusion | IN("success", "failure")) | .id][:4][]' \
    "${facts}/runs-cluster.json"); do
    plan="$(packed "${id}" release decision.json)" || return 1
    if [ -n "${plan}" ]; then
      jq -e '{day: .judged[:10], action, waits: [.waits[].why]}' <<< "${plan}"
      return
    fi
  done
  [ -e "${facts}/runs-cluster.json" ] && echo null
}

# What the promotion would do with the release that waits, at the last time of its next
# Thursday (k4all#254). Its own programs say it, and they only read.
promotion() {
  local at
  at="$(date -u -d 'thursday 12:37' +%s)" || return 1
  [ "${at}" -gt "$(date +%s)" ] || at=$((at + 7 * 24 * 3600))
  bash bootc/upgrade/promote-facts.sh "${work}/promote" >&2 || true
  # its red reasons are no error of this run: no annotation for them
  env -u GITHUB_ACTIONS \
    python3 bootc/upgrade/release-planner.py promote --facts "${work}/promote" --kind schedule \
    --now "$(date -u -d "@${at}" +%FT%TZ)" --output "${work}/decision.json" >&2
  jq -e '{action, version, red, lab} + {approval: (.approval // {} | {state, run, since})}
    + with_entries(select(.key == "unseen"))' \
    "${work}/decision.json"
}

# The changes of the pins on main since the release $1, each with its files.
merged() {
  local at=0 sha date path to
  git log --first-parent -50 --format='%H %cI' "$1..HEAD" -- "${pins[@]}" |
    while read -r sha date; do
      for path in "${pins[@]}"; do
        to="${facts}/merged/${at}/${path}"
        mkdir -p "$(dirname "${to}")" && git show "${sha}:${path}" > "${to}" || return 1
      done
      echo "${date}"
      at=$((at + 1))
    done | jq -Rn '[inputs]'
}

# The numbers of the change fragments that a release has in its tree. One without the
# folder has none, and one that git does not know is no answer.
fragments() {
  git ls-tree --name-only "$1" bootc/upgrade/changes/ |
    jq -Rn '[inputs | capture("/(?<number>[1-9][0-9]*)[.]yaml$").number | tonumber]'
}

# The titles of the pull requests that have a change fragment on main, the newest first and
# not more than 40: a request for each. null: not known.
titles() {
  local number title found='[]'
  for number in $(git ls-tree --name-only HEAD bootc/upgrade/changes/ |
    sed -nE 's|.*/([1-9][0-9]*)\.yaml$|\1|p' | sort -rn | sed 40q); do
    if ! title="$(get "pulls/${number}" | jq -e '.title | strings')"; then
      echo "status-facts: no title of #${number}" >&2
      title=null status=1
    fi
    found="$(jq --argjson number "${number}" --argjson title "${title}" \
      '. + [{$number, $title}]' <<< "${found}")" || return 1
  done
  jq . <<< "${found}"
}

pins=(bootc/Containerfile bootc/overlay/usr/local/share/k4all-release.yaml)
keep releases.json releases
keep tags.json tags
keep workflows.json workflows
keep issues.json issues
keep pulls.json pulls
keep previous.json previous
keep advisories.json advisories

# MACHINES of release_planner/status.py. A workflow that is not in the
# repository is not built yet, and has no fact.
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
vm-weekly vm-test-weekly.yaml
lab lab.yaml
build build.yaml
MACHINES
keep cluster-waits.json cluster_waits

# The releases that the page shows, since HISTORY_FROM of release_planner/status.py,
# the one before them to compare the oldest with, and what is tagged above the
# newest. Their pins are in git, and their notes in the checkout. A build takes two
# requests: only the newest 20 are asked for, and one that GitHub does not have any
# more is not known.
first=v2.7.0
final='^v[0-9]+\.[0-9]+\.[0-9]+$'
if [ -e "${facts}/releases.json" ]; then
  latest="$(jq -r '.[] | select(.isLatest) | .tagName' "${facts}/releases.json")"
  published="$(jq -r '.[] | select(.isDraft or .isPrerelease | not) | .tagName' "${facts}/releases.json" |
    grep -E "${final}" | sort -rV)"
  shown="$(sed -n "/^${latest//./\\.}\$/,\$p" <<< "${published}" | sed "/^${first//./\\.}\$/q")"
  older="$(sed "0,/^${first//./\\.}\$/d" <<< "${published}" | head -1)"
  above=""
  if [ -e "${facts}/tags.json" ]; then
    above="$(jq -r '.[]' "${facts}/tags.json" | grep -E "${final}" | sort -rV |
      sed "/^${latest//./\\.}\$/,\$d" | head -3)"
  fi
  for tag in ${above} $(head -20 <<< "${shown}"); do
    keep "builds/${tag}.json" build "${tag}"
  done
  # five releases back is older than what waits on main
  keep merged.json merged "$(head -6 <<< "${shown}"$'\n'"${older}" | sed '/^$/d' | tail -1)"
  for tag in ${above} ${shown} ${older}; do
    for path in "${pins[@]}"; do
      keep "tags/${tag}/${path}" git show "${tag}:${path}"
    done
    keep "tags/${tag}/fragments.json" fragments "${tag}"
  done
fi

# STATUS_PROMOTION and STATUS_UPSTREAM: a test puts another command there.
if [ -e bootc/upgrade/promote-facts.sh ] || [ -n "${STATUS_PROMOTION:-}" ]; then
  keep promotion.json ${STATUS_PROMOTION:-promotion}
fi

# The new versions of the components.
${STATUS_UPSTREAM:-bash bootc/upgrade/watch-facts/upstream.sh "${facts}"} ||
  { echo "status-facts: no upstream.json" >&2; status=1; }

# The three answers to each update that needs the maintainer (k4all#396).
choices() {
  bash bootc/upgrade/ready-facts.sh "${work}/ready" >&2 &&
    cp "${facts}/upstream.json" "${work}/ready/" &&
    python3 bootc/upgrade/release-planner.py ready-updates choices --today "$(date -u +%F)" \
      --facts "${work}/ready" --web "https://github.com/${GITHUB_REPOSITORY}"
}
if [ -e "${facts}/upstream.json" ]; then keep choices.json choices; fi

# The last one: the page needs all the others more.
keep titles.json titles
exit "${status}"
