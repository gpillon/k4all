#!/bin/bash
# bot-owned-facts.sh DIR [checks]
#
# Facts of "release-planner.py bot-owned": the open pull request of the release
# bot as it is on GitHub, in the directory DIR:
#   pull.json      the pull request into main, or null when none is open. BOT_BRANCH says
#                  which kind, by the first name of its branches or any later one: a
#                  pull request from bot/release.2 is found with bot/release too
#   checks.json    the check runs of its last commit
#   comments.json  its comments
#   commits.json   {base, commits}: from the commit of main that the branch was
#                  made on to the head, with GitHub's word on each signature
#   diff           git diff --raw -z between the two
#   base/, head/   the files that the verdict reads, of the two
#   main-changed   the files that changed on main since, each ended by a NUL
#   main/          the policy, with the switch, and the releases of main now
#   rules.json     what GitHub enforces on main
#   tags.json      {version tag: when it was made}; latest.json: the tag of the
#                  Latest release
#   stops.json     [{event, label, at}]: each time that it got a label or was made
#                  a draft
#   reviews.json   its reviews, oldest first; labels.json: the names of its
#                  labels. They come last: between this look and the merge a
#                  person's stop comes too late.
# With "checks" only the first two, to wait for the checks.
#
# Everything belongs to the one head in pull.json, by its SHA: a push in the
# meantime changes nothing here. Its files are only read, never run. A file is
# there only when its fetch succeeded; the planner turns a gap into a red
# reason. It changes nothing on GitHub.
#
# Runs in a checkout of the repository with the history of main, with GH_TOKEN
# (contents, pull-requests and checks: read).
set -uo pipefail

BRANCH="${BOT_BRANCH:-bot/cluster-track}"
BRANCH="${BRANCH%%.*}"
MAIN=refs/remotes/origin/main
MANIFEST=bootc/overlay/usr/local/share/k4all-release.yaml
POLICY=bootc/upgrade/bump-policy.yaml
RELEASES=bootc/upgrade/releases.yaml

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
    echo "bot-owned-facts: could not write ${file##*/}" >&2
    status=1
    return 1
  fi
}

# Anybody can open a pull request from a branch that is there: only an App has a [ in its name.
pull() {
  gh api --paginate "repos/{owner}/{repo}/pulls?state=open&base=main&per_page=100" |
    jq -s --arg branch "$BRANCH" '[.[][]
      | select(.head.repo.full_name == .base.repo.full_name)
      | select(.head.ref | sub("[.][0-9]+$"; "") == $branch)
      | select(.user.login // "" | endswith("[bot]"))
      | {number, author: .user.login, draft, base: .base.ref, head: .head.sha,
         created: .created_at, headRef: .head.ref, headRepo: .head.repo.full_name,
         baseRepo: .base.repo.full_name}] | .[0]'
}

checks() {
  gh api --paginate "repos/{owner}/{repo}/commits/${head}/check-runs?filter=latest&per_page=100" |
    jq -s '[.[].check_runs[] | {id, name, app: .app.slug, status, conclusion}]'
}

reviews() {
  gh api --paginate "repos/{owner}/{repo}/pulls/${number}/reviews?per_page=100" |
    jq -s '[.[][] | {author: .user.login, association: .author_association, state,
                     at: .submitted_at}]'
}

labels() {
  gh api --paginate "repos/{owner}/{repo}/issues/${number}/labels?per_page=100" |
    jq -s '[.[][].name]'
}

stops() {
  gh api --paginate "repos/{owner}/{repo}/issues/${number}/events?per_page=100" |
    jq -s '[.[][] | select(.event == "labeled" or .event == "convert_to_draft") |
            {event, label: .label.name, at: .created_at}]'
}

comments() {
  gh api --paginate "repos/{owner}/{repo}/issues/${number}/comments?per_page=100" |
    jq -s '[.[][] | {id, author: .user.login, body}]'
}

commits() {
  gh api "repos/{owner}/{repo}/compare/${base}...${head}" |
    jq --arg base "$base" '{$base, commits: [.commits[] | {
      sha, author: .author.login, email: .commit.author.email,
      committer: .commit.committer.email, parents: [.parents[].sha],
      verified: .commit.verification.verified}]}'
}

rules() { gh api "repos/{owner}/{repo}/rules/branches/main" | jq .; }

# In a place of their own: a tag of this checkout stays as it is.
tags() {
  git fetch --quiet --no-tags --prune origin "+refs/tags/v*:refs/bot-owned/tags/v*" &&
    TZ=UTC git for-each-ref refs/bot-owned/tags \
      --format='%(refname:lstrip=3) %(creatordate:format-local:%Y-%m-%dT%H:%M:%SZ)' |
    jq -R 'split(" ") | {(.[0]): .[1]}' | jq -s add
}

latest() { gh api "repos/{owner}/{repo}/releases/latest" | jq .tag_name; }

# files COMMIT DIR PATH...: the files of that commit
files() {
  local commit="$1" dir="${facts}/$2"
  shift 2
  mkdir -p "$dir"
  if ! git archive "$commit" -- "$@" | tar -x -C "$dir"; then
    rm -rf "$dir"
    echo "bot-owned-facts: could not write ${dir##*/}/" >&2
    status=1
  fi
}

save pull.json pull || exit 1
number="$(jq -r '.number // empty' "${facts}/pull.json")"
head="$(jq -r '.head // empty' "${facts}/pull.json")"
[ -n "$number" ] || exit 0
save checks.json checks
[ "${2:-}" != checks ] || exit "$status"

save comments.json comments
save rules.json rules
save tags.json tags
save latest.json latest
git fetch --quiet --no-tags origin "+refs/heads/main:${MAIN}" || exit 1
files "$MAIN" main "$POLICY" "$RELEASES"
git fetch --quiet --no-tags origin "$head" && base="$(git merge-base "$MAIN" "$head")" || exit 1
save commits.json commits
save main-changed git diff --name-only -z --no-renames "$base" "$MAIN"
save diff git diff --raw -z --no-renames --no-abbrev --no-ext-diff "$base" "$head"
files "$base" base "$MANIFEST" "$POLICY" bootc/Containerfile
mkdir -p "${facts}/head"
save head/manifest.yaml git cat-file blob "${head}:${MANIFEST}"
fragment="${head}:bootc/upgrade/changes/${number}.yaml"
if git cat-file -e "$fragment" 2>/dev/null; then
  save head/fragment.yaml git cat-file blob "$fragment"
fi
save stops.json stops
save reviews.json reviews
save labels.json labels
exit "$status"
