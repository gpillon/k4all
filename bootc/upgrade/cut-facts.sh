#!/bin/bash
# cut-facts.sh DIR [notes] [node] [minor] [packages] [pull] [build] [commit SHA] [merge SHA]
#
# The facts of "release-planner.py cut", "entry", "in-flight" and "node-track" in the directory
# DIR (release_planner/cut.py and node_track.py say what each file has): GitHub's releases and tags, the
# open pull requests, the release branches, what came to main since the last release,
# and the commit that this checkout has. A file is there only when its fetch
# succeeded: the planner turns a gap into a red reason. What an earlier run left in DIR
# is taken away first. Exit 1 when one is missing.
#
#   notes       also what the notes need: the charts and manifests that changed
#               (chart-facts.sh, it needs helm), the architectures of the new images
#               (image-facts.sh, it needs skopeo) and upstream's versions of what moved
#   node        also what the node track needs: upstream's versions of the pins of the node
#               image, the last builds of main, what each patch of the newest stream changed
#               before the reboot, and the release manifests of that stream. And advisories.json,
#               the list of the security advisories in the environment ADVISORIES, "CVE-..., CVE-..."
#   minor       also what a minor needs (release_planner/minor_release.py): upstream's versions of
#               every pin of the policy, and when Kubernetes and Fedora reach their end of life
#   packages    also the packages of the image of the last release and of main's newest one.
#               It pulls both with podman, some GB, and starts no service of them
#   pull        also the release bot's open release pull request, in DIR/pull
#               (bot-owned-facts.sh; BOT_BRANCH says of which track), with what its merge into this checkout would give:
#                 merged-diff  git diff --raw -z to that tree
#                 merged/      the files of that tree that the diff names
#   build       also DIR/pull/build.json, the builds of the last commit of that pull request
#               (build-facts.sh). After `pull`
#   commit SHA  also commit.json, {commit, onMain} of the commit to tag. onMain: it is
#               one of the merges into main, or what they started from, and no commit of
#               a merged branch. And commit/, with releases.yaml and the notes that it has
#   merge SHA   for a checkout of main right before the merge SHA: the-merge.json, {commit, onMain,
#               follows}, where follows says whether that is so; what the merge changed, as for
#               `pull`; and now/, with the policy, releases.yaml and the notes of main as it is
#
# It only reads. Runs in a checkout of main with its history and all tags, with
# GH_TOKEN (contents, pull-requests and checks: read) and GITHUB_REPOSITORY. Only
# a token with contents: write sees a draft release. READ_TOKEN, when it is set, asks for the
# runs of workflows (actions: read): the release bot has no right to them.
set -uo pipefail

UPGRADE="$(dirname "$(readlink -f "$0")")"
MANIFEST=bootc/overlay/usr/local/share/k4all-release.yaml
RELEASES=bootc/upgrade/releases.yaml
PLANNER=(python3 "$UPGRADE/release-planner.py")

mkdir -p "$1" && facts="$(cd "$1" && pwd)" && cd "$UPGRADE/../.." || exit 1
shift
status=0

# As in promote-facts.sh. That one and classify.sh take away what they write themselves.
rm -rf "$facts"/{head,tag-dates,branches,branch-dates,draft-dates,pulls,written-by}.json \
  "$facts"/{listed-since,sources,upstream,platforms,commit,policy-upstream,eol-kubernetes,eol-fedora}.json \
  "$facts"/{latest.yaml,images.txt,pulls,charts,pull,commit} || exit 1

# save NAME COMMAND...
save() {
  local file="${facts}/$1"
  shift
  mkdir -p "$(dirname "$file")"
  if "$@" > "${file}.part"; then
    mv "${file}.part" "${file}"
  else
    rm -f "${file}.part"
    echo "cut-facts: could not write ${file#"$facts/"}" >&2
    status=1
    return 1
  fi
}

head_json() { jq -n --arg commit "$(git rev-parse HEAD)" '{$commit}'; }

# In a place of their own: a tag of this checkout stays as it is.
dates() {
  git fetch --quiet --no-tags --prune origin "+refs/tags/v*:refs/cut/tags/v*" &&
    TZ=UTC git for-each-ref refs/cut/tags \
      --format='%(refname:lstrip=3) %(creatordate:format-local:%Y-%m-%dT%H:%M:%SZ)' |
    jq -R 'split(" ") | {(.[0]): .[1]}' | jq -s add
}

branches() {
  git ls-remote --heads origin | sed 's#^.*refs/heads/##' | jq -R . | jq -s .
}

# What git log prints for a commit: when it was made, as tag-dates.json has it.
WHEN=(--date=format-local:%Y-%m-%dT%H:%M:%SZ --format=%cd)

# {release branch: when its first commit was made that main does not have}, for the names
# of OF_A_RELEASE in release_planner/in_flight.py. For a branch with none it is the time of
# the commit that it points to: nobody works on it since then, or it is new.
branch_dates() {
  local ref
  git fetch --quiet --no-tags --prune origin "+refs/heads/release/*:refs/cut/heads/release/*" \
    "+refs/heads/release-*:refs/cut/heads/release-*" || return 1
  git for-each-ref refs/cut/heads --format='%(refname)' | while IFS= read -r ref; do
    { TZ=UTC git log "${WHEN[@]}" "HEAD..${ref}" | tail -1 | grep . ||
        TZ=UTC git log -1 "${WHEN[@]}" "$ref"; } |
      jq -R --arg branch "${ref#refs/cut/heads/}" '{($branch): .}'
  done | jq -s 'add // {}'
}

# {tag that a draft release names: when somebody changed that draft last}. GitHub does not say
# when it was made: `created_at` is the time of its tag or of its commit. Of two drafts with
# one name the newer change counts.
draft_dates() {
  gh api --paginate "repos/{owner}/{repo}/releases?per_page=100" |
    jq -s '[.[][] | select(.draft)] | sort_by(.updated_at) | map({(.tag_name): .updated_at}) |
           add // {}'
}

# {version of releases.yaml without a tag: when its entry came to main}
listed_since() {
  local version
  sed -n 's/^  - version: \(v[0-9A-Za-z.-]*\)$/\1/p' "$RELEASES" | while read -r version; do
    if jq -e --arg tag "$version" 'has($tag)' "${facts}/tag-dates.json" > /dev/null; then continue; fi
    TZ=UTC git log -1 --first-parent -m "${WHEN[@]}" --pickaxe-regex \
      -S"^  - version: ${version//./\\.}\$" -- "$RELEASES" |
      jq -R --arg version "$version" '{($version): .}'
  done | jq -s 'add // {}'
}

# The open pull requests into main, what the author of each may do here, and whether it
# changes releases.yaml. Of a fork's nobody asks: it holds nothing
# (release_planner/in_flight.py). Of an App (a [ in its name) nobody asks either: GitHub
# says "none" of each, also of one that can write.
pulls() {
  local number changes login permission
  gh api --paginate "repos/{owner}/{repo}/pulls?state=open&base=main&per_page=100" |
    jq -s '[.[][] | {number, author: .user.login, headRef: .head.ref, created: .created_at,
                     sameRepo: (.head.repo.full_name == .base.repo.full_name),
                     permission: null, releases: false}]' > "${facts}/pulls.part" || return 1
  for login in $(jq -r '[.[] | select(.sameRepo) | .author // empty] | unique[]
                        | select(test("^[A-Za-z0-9-]+$"))' "${facts}/pulls.part"); do
    # without an answer it stays null, and the pull request counts
    permission="$(gh api "repos/{owner}/{repo}/collaborators/${login}/permission" \
      --jq .permission)" || continue
    jq --arg login "$login" --arg permission "$permission" \
      'map(if .sameRepo and .author == $login then .permission = $permission else . end)' \
      "${facts}/pulls.part" > "${facts}/next.part" &&
      mv "${facts}/next.part" "${facts}/pulls.part" || return 1
  done
  for number in $(jq -r '.[] | select(.sameRepo) | .number' "${facts}/pulls.part"); do
    gh api --paginate "repos/{owner}/{repo}/pulls/${number}/files?per_page=100" |
      jq -s --arg path "$RELEASES" 'any(.[][]; .filename == $path)' \
        > "${facts}/changes.part" || return 1
    changes="$(cat "${facts}/changes.part")"
    [ -n "$changes" ] || return 1
    if [ "$changes" = true ]; then
      # Its file is only read. Without it, its versions are not known.
      git fetch --quiet --no-tags origin "refs/pull/${number}/head" || return 1
      save "pulls/${number}.yaml" git cat-file blob "FETCH_HEAD:${RELEASES}" || true
    fi
    jq --argjson number "$number" --argjson changes "$changes" \
      'map(if .number == $number then . + {releases: $changes} else . end)' \
      "${facts}/pulls.part" > "${facts}/next.part" &&
      mv "${facts}/next.part" "${facts}/pulls.part" || return 1
  done
  cat "${facts}/pulls.part"
}

# last_writers GIT-LOG-ARGUMENT...
# The address of the author of the last commit, and of each co-author that it names, one a
# line: a squash of the bot's commit and a person's has the bot as its author. A co-author
# without an address is there as he is: he is not the bot. A merge is nobody's change.
last_writers() {
  git log -1 --no-merges --format='%ae%n%B' "$@" |
    sed -E '1b; /^[[:space:]]*co-authored-by:/I!d; s/.*<([^<>]*)>.*/\1/'
}

# {version: the addresses of who last changed its entry, and its notes} for each file of
# notes whose version has no tag.
written_by() {
  local file version entry notes
  for file in docs/release-notes/v*.md; do
    version="$(basename "$file" .md)"
    if [ ! -f "$file" ] || jq -e --arg tag "$version" 'has($tag)' "${facts}/tag-dates.json" \
        > /dev/null; then continue; fi
    grep -qx -- "  - version: ${version}" "$RELEASES" || continue
    entry="$(last_writers -s \
      -L "/^  - version: ${version//./\\.}\$/,/^ *\$/:${RELEASES}")" || return 1
    notes="$(last_writers -- "$file")" || return 1
    jq -n --arg version "$version" --arg entry "$entry" --arg notes "$notes" \
      '{($version): ([$entry, $notes | split("\n")[]] | unique)}'
  done | jq -s 'add // {}'
}

save head.json head_json
"$UPGRADE/promote-facts.sh" "$facts" next || status=1
save tag-dates.json dates
save branches.json branches
save branch-dates.json branch_dates
save draft-dates.json draft_dates
save pulls.json pulls
rm -f "$facts"/*.part
if [ -f "$facts/tag-dates.json" ]; then
  save written-by.json written_by
  save listed-since.json listed_since
fi
bash "$UPGRADE/watch-facts/classify.sh" "$facts" || status=1
latest="$(jq -r '.[] | select(.isLatest) | .tagName' "$facts/releases.json" |
  grep -Ex 'v[0-9]+\.[0-9]+\.[0-9]+')"
save latest.yaml git show "refs/cut/tags/${latest}:${MANIFEST}"

notes() {
  local plan="$facts/charts/plan.json"
  save charts/plan.json "${PLANNER[@]}" release-notes plan --old "$facts/latest.yaml" \
    --new "$MANIFEST" || return 0
  bash "$UPGRADE/chart-facts.sh" "$plan" "$facts/charts" || status=1
  # Only of what moved: GitHub's rate limit is one for all the jobs of an hour.
  save sources.json "${PLANNER[@]}" release-notes sources --old "$facts/latest.yaml" \
    --new "$MANIFEST" && save upstream.json fetch_upstream
  # With a chart that is missing the list is not complete, and the planner says so.
  "${PLANNER[@]}" release-notes images --old "$facts/latest.yaml" --new "$MANIFEST" \
    --facts "$facts/charts" > "$facts/images.txt" || status=1
  bash "$UPGRADE/image-facts.sh" < "$facts/images.txt" > "$facts/platforms.json" || status=1
}

fetch_upstream() { python3 "$UPGRADE/fetch-upstream.py" < "$facts/sources.json"; }

# {last releases}: the newest one with an image is .node
last_image() { "${PLANNER[@]}" classify-since --latest "$latest" | jq -er .node; }

fetch_node_upstream() {
  "${PLANNER[@]}" node-track sources > "$facts/node-sources.json" &&
    python3 "$UPGRADE/fetch-upstream.py" < "$facts/node-sources.json"
}

# A fork's branch can be named main too, so only the runs of this repository.
main_runs() {
  GH_TOKEN="${READ_TOKEN:-$GH_TOKEN}" gh api "repos/{owner}/{repo}/actions/workflows/build.yaml/runs?branch=main&status=completed&per_page=50" |
    jq -e '[.workflow_runs[] | select(.head_repository.full_name == .repository.full_name)
            | {id, event, conclusion, created_at}]'
}

node() {
  local tag stream="${latest%.*}"
  save node-upstream.json fetch_node_upstream
  save main-runs.json main_runs
  save advisories.json jq -n --arg all "${ADVISORIES:-}" '[$all | splits(" *, *") | select(. != "")]'
  save pre-reboot-releases.json "${PLANNER[@]}" pre-reboot --releases
  while IFS= read -r tag; do
    save "manifests/${tag}.yaml" git show "refs/cut/tags/${tag}:${MANIFEST}"
  done < <(git for-each-ref refs/cut/tags --format='%(refname:lstrip=3)' |
    grep -E "^${stream//./\\.}\\.[0-9]+\$")
}

minor() {
  mkdir -p "$facts/watch"
  bash "$UPGRADE/watch-facts/upstream.sh" "$facts/watch" &&
    mv "$facts/watch/upstream.json" "$facts/policy-upstream.json" || status=1
  bash "$UPGRADE/watch-facts/eol.sh" "$facts" || status=1
}

# side NAME IMAGE: {image, created, packages} of the image, of which only rpm runs
side() {
  local packages created had=true
  podman image exists "$2" || had=false
  packages="$(podman run --rm --quiet --network none --entrypoint rpm "$2" -qa \
    --queryformat '%{NAME}\t%{EVR}\n' < /dev/null)" &&
    created="$(podman image inspect "$2" | jq -er '.[0].Created')" &&
    jq -n --arg side "$1" --arg image "$2" --arg created "$created" --arg packages "$packages" \
      '{($side): {$image, $created, packages: ($packages | split("\n"))}}' || return 1
  # a runner has no room for two of them
  [ "$had" = true ] || podman rmi "$2" > /dev/null || true
}

packages_json() {
  local release image="ghcr.io/${GITHUB_REPOSITORY_OWNER:-gpillon}/k4all-bootc"
  release="$(last_image)" || return 1
  { side old "${image}:${release}" && side new "${image}:main"; } > "$facts/sides.part" &&
    jq -es 'add' "$facts/sides.part"
}

pull() {
  local head tree
  mkdir -p "$facts/pull"
  BOT_BRANCH="${BOT_BRANCH:-bot/release}" bash "$UPGRADE/bot-owned-facts.sh" "$facts/pull" || status=1
  head="$(jq -r '.head // empty' "$facts/pull/pull.json")"
  [ -n "$head" ] || return 0
  # Two sides that do not merge have no tree: the planner then says that the diff is
  # missing.
  if ! tree="$(git merge-tree --write-tree HEAD "$head" 2> /dev/null)"; then
    echo "cut-facts: the pull request does not merge into this commit" >&2
    status=1
    return 0
  fi
  merged "$tree"
}

# merged TREE: what it changes of this checkout
merged() {
  local path
  save pull/merged-diff git diff --raw -z --no-renames --no-abbrev --no-ext-diff HEAD "$1"
  git diff --name-only -z --no-renames --diff-filter=d HEAD "$1" > "$facts/pull/names"
  while IFS= read -r -d '' path; do
    save "pull/merged/${path}" git cat-file blob "${1}:${path}"
  done < "$facts/pull/names"
}

build() {
  local head
  head="$(jq -r '.head // empty' "$facts/pull/pull.json")"
  [ -n "$head" ] || return 0
  GH_TOKEN="${READ_TOKEN:-$GH_TOKEN}" save pull/build.json bash "$UPGRADE/build-facts.sh" "$head"
}

commit_json() {
  local on_main=false
  if [[ "$1" =~ ^[0-9a-f]{40}$ ]] &&
      git rev-list --first-parent HEAD | grep -xF "$1" > /dev/null; then on_main=true; fi
  jq -n --arg commit "$1" --argjson onMain "$on_main" '{$commit, $onMain}'
}

commit() {
  save commit.json commit_json "$1"
  # Only of a commit that git found on main: the name comes from another job.
  if [ "$(jq -r .onMain "$facts/commit.json")" = true ]; then
    mkdir -p "$facts/commit"
    git archive "$1" -- "$RELEASES" docs/release-notes | tar -x -C "$facts/commit" || status=1
  fi
}

merge_json() {
  local on_main=false follows=false
  if [[ "$1" =~ ^[0-9a-f]{40}$ ]] &&
      git rev-list --first-parent refs/cut/main | grep -xF "$1" > /dev/null; then
    on_main=true
    if [ "$(git rev-parse --verify --quiet "$1^1")" = "$(git rev-parse HEAD)" ]; then follows=true; fi
  fi
  jq -n --arg commit "$1" --argjson onMain "$on_main" --argjson follows "$follows" \
    '{$commit, $onMain, $follows}'
}

merge() {
  git fetch --quiet --no-tags origin "+refs/heads/main:refs/cut/main" || { status=1; return 0; }
  save the-merge.json merge_json "$1"
  mkdir -p "$facts/now" "$facts/pull"
  git archive refs/cut/main -- "$RELEASES" docs/release-notes bootc/upgrade/bump-policy.yaml |
    tar -x -C "$facts/now" || status=1
  if [ "$(jq -r .follows "$facts/the-merge.json")" = true ]; then merged "$1"; fi
}

while [ "$#" -gt 0 ]; do
  case "$1" in
    notes) notes ;;
    node) node ;;
    minor) minor ;;
    packages) save packages.json packages_json; rm -f "$facts/sides.part" ;;
    pull) pull ;;
    build) build ;;
    commit) commit "$2"; shift ;;
    merge) merge "$2"; shift ;;
    *) echo "cut-facts: unknown part '$1'" >&2; exit 1 ;;
  esac
  shift
done
exit "$status"
