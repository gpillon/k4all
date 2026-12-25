#!/bin/bash
# Facts of "release-planner.py bot-owned": the open pull request of the
# release bot as it is on GitHub, in the directory $1:
#   pull.json      the pull request, or null when none is open
#   commits.json   {base, commits}: from the commit of main that the branch was
#                  made on to the head, with GitHub's word on each signature
#   diff           git diff --raw -z between the two
#   base/, head/   the files that the verdict reads, of the two
#   main-changed   the files that changed on main since, each ended by a NUL
#   rules.json     what GitHub enforces on main
#   comments.json  the comments of the pull request
# Everything belongs to the one head in pull.json, by its SHA: a push in the
# meantime changes nothing here. Its files are only read, never run. A file is
# there only when its fetch succeeded.
#
# Runs in a checkout of the repository with the history of main, with
# GH_TOKEN (pull-requests: read) and GITHUB_REPOSITORY_OWNER.
set -uo pipefail

BRANCH=bot/cluster-track
MAIN=refs/remotes/origin/main
UPGRADE=bootc/upgrade
MANIFEST=bootc/overlay/usr/local/share/k4all-release.yaml

facts="$(cd "$1" && pwd)" && cd "$(git rev-parse --show-toplevel)" || exit 1
status=0

# save NAME COMMAND...
save() {
  local file="${facts}/$1"
  shift
  if "$@" > "${file}.part"; then
    mv "${file}.part" "${file}"
  else
    rm -f "${file}.part"
    echo "bot-owned: could not write ${file##*/}" >&2
    status=1
    return 1
  fi
}

# One branch can have a pull request into another base too: the one with
# auto-merge first, then the one into main.
pull() {
  gh api "repos/{owner}/{repo}/pulls?state=open&head=${GITHUB_REPOSITORY_OWNER:?}:${BRANCH}" |
    jq '[.[] | {number, title, author: .user.login, draft, base: .base.ref, head: .head.sha,
                headRef: .head.ref, headRepo: .head.repo.full_name, baseRepo: .base.repo.full_name,
                autoMerge: (.auto_merge | if . == null then null
                            else {by: .enabled_by.login, message: .commit_message} end)}]
        | sort_by(.autoMerge == null, .base != "main") | .[0]'
}

commits() {
  gh api "repos/{owner}/{repo}/compare/${base}...${head}" |
    jq --arg base "$base" '{$base, commits: [.commits[] | {
      sha, author: .author.login, email: .commit.author.email,
      committer: .commit.committer.email, parents: [.parents[].sha],
      verified: .commit.verification.verified}]}'
}

comments() {
  gh api --paginate "repos/{owner}/{repo}/issues/${number}/comments" |
    jq -s '[.[][] | {id, author: .user.login, body}]'
}

rules() { gh api "repos/{owner}/{repo}/rules/branches/main" | jq .; }

save pull.json pull || exit 1
number="$(jq -r '.number // empty' "${facts}/pull.json")"
head="$(jq -r '.head // empty' "${facts}/pull.json")"
[ -n "$number" ] || exit 0

save rules.json rules
save comments.json comments
git fetch --quiet --no-tags origin "+refs/heads/main:${MAIN}" &&
  git fetch --quiet --no-tags origin "$head" &&
  base="$(git merge-base "$MAIN" "$head")" || exit 1
save commits.json commits
save main-changed git diff --name-only -z --no-renames "$base" "$MAIN"
save diff git diff --raw -z --no-renames --no-abbrev --no-ext-diff "$base" "$head"
mkdir -p "${facts}/base" "${facts}/head"
git archive "$base" -- "$MANIFEST" "$UPGRADE/bump-policy.yaml" bootc/Containerfile |
  tar -x -C "${facts}/base" || status=1
save head/manifest.yaml git cat-file blob "${head}:${MANIFEST}"
fragment="${head}:${UPGRADE}/changes/${number}.yaml"
if git cat-file -e "$fragment" 2>/dev/null; then
  save head/fragment.yaml git cat-file blob "$fragment"
fi
exit "$status"
