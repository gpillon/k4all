#!/bin/bash
# answer-facts.sh DIR [pull]
#
# The facts of "release-planner.py answers", in the directory DIR:
#   issues.json        the open issues that look like one of the two forms "Later" and "No":
#                      [{number, author, type, created, edited, body}]. edited: whether
#                      anybody ever changed the text
#   permissions.json   {login: what GitHub says that person may do here now}, for each of
#                      their authors
#   answers-pulls.json the open pull requests from the bot's branches for answers, of anybody:
#                      pulls_from of bot-lib.sh
#   release-pull.json  the number of the bot's open release pull request, or null
#   main/              the files of main, as it is now, that the answers are checked with
# and with "pull", to decide on a merge:
#   pull/              the bot's open pull request with answers (bot-owned-facts.sh), with
#                      pull/head/holds.yaml
#
# A stranger can open issues with any text. The ones that GitHub says are of a stranger are
# not looked at further, and a text is only kept as text. A file is there only when its fetch
# succeeded: the planner turns a gap into a red reason. It only reads.
#
# Runs in a checkout, with GH_TOKEN (contents, issues, pull-requests and checks: read) and
# GITHUB_REPOSITORY_OWNER.
set -uo pipefail

UPGRADE="$(dirname "$(readlink -f "$0")")"
MAIN=refs/remotes/origin/main
# shellcheck source=bootc/upgrade/bot-lib.sh
. "$UPGRADE/bot-lib.sh"
FILES=(bootc/upgrade/holds.yaml bootc/upgrade/bump-policy.yaml bootc/Containerfile
       bootc/overlay/usr/local/share/k4all-release.yaml bootc/overlay/etc/yum.repos.d)

mkdir -p "$1" && facts="$(cd "$1" && pwd)" && cd "$(git rev-parse --show-toplevel)" || exit 1
status=0

# save NAME COMMAND...
save() {
  local file="${facts}/$1"
  shift
  if "$@" > "${file}.part"; then
    mv "${file}.part" "${file}"
  else
    rm -f "${file}.part"
    echo "answer-facts: could not write ${file#"$facts/"}" >&2
    status=1
    return 1
  fi
}

# The first heading of each form is what the job in update-answers.yaml looks for too. An
# author who never had a commit here cannot write here.
# shellcheck disable=SC2016 # $owner and the others are GraphQL's
issues() {
  gh api graphql --paginate -F owner='{owner}' -F repo='{repo}' -f query='
    query($owner: String!, $repo: String!, $endCursor: String) {
      repository(owner: $owner, name: $repo) {
        issues(states: OPEN, first: 100, after: $endCursor) {
          nodes { number createdAt lastEditedAt includesCreatedEdit body authorAssociation
                  author { login __typename } }
          pageInfo { hasNextPage endCursor }
        }
      }
    }' | jq -es '[.[].data.repository.issues.nodes[]
      | select(.author != null)
      | select(.authorAssociation
               | IN("NONE", "FIRST_TIMER", "FIRST_TIME_CONTRIBUTOR", "MANNEQUIN") | not)
      | select(.body | startswith("### Update to postpone") or startswith("### Update to decline"))
      | {number, author: .author.login, type: .author.__typename, created: .createdAt,
         edited: (.lastEditedAt != null or .includesCreatedEdit), body}]'
}

# Who is not a collaborator has "read" in a public repository. A login has only letters,
# digits and hyphens; anything else is no person.
permissions() {
  local login found='{}' permission
  for login in $(jq -r '[.[] | select(.type == "User") | .author] | unique[]
                        | select(test("^[A-Za-z0-9-]+$"))' "${facts}/issues.json"); do
    # an author that GitHub does not know any more must not stop the answers of the others
    permission="$(gh api "repos/{owner}/{repo}/collaborators/${login}/permission" \
      --jq .permission 2> "${facts}/permission.err")" ||
      { grep 'HTTP 404' "${facts}/permission.err" >&2 && permission=none; } || return 1
    found="$(jq --arg login "$login" --arg permission "$permission" \
      '. + {($login): $permission}' <<< "$found")" || return 1
  done
  jq . <<< "$found"
}

# Anybody can open a pull request from a branch that is there: only an App has a [ in its name.
THE_BOTS='[.[] | select(.author | endswith("[bot]"))][0]'
release_pull() { pulls_from '^bot/release$' | jq "$THE_BOTS.number"; }

save issues.json issues && save permissions.json permissions
save answers-pulls.json pulls_from "$ANSWER_BRANCHES"
save release-pull.json release_pull
if [ "${2:-}" = pull ]; then
  mkdir -p "$facts/pull"
  branch="$(jq -r "$THE_BOTS.branch // \"bot/answers\"" "$facts/answers-pulls.json")"
  BOT_BRANCH="${branch:-bot/answers}" bash "$UPGRADE/bot-owned-facts.sh" "$facts/pull" || status=1
  head="$(jq -r '.head // empty' "$facts/pull/pull.json")"
  if [ -n "$head" ]; then
    mkdir -p "$facts/pull/head"
    save pull/head/holds.yaml git cat-file blob "${head}:bootc/upgrade/holds.yaml"
  fi
fi
# Last, so that it is main of this moment.
git fetch --quiet --no-tags origin "+refs/heads/main:${MAIN}" || exit 1
mkdir -p "$facts/main"
if ! git archive "$MAIN" -- "${FILES[@]}" | tar -x -C "$facts/main"; then
  rm -rf "$facts/main"
  status=1
fi
exit "$status"
