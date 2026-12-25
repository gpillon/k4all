#!/bin/bash
# Turns auto-merge of the release bot's pull request on and off, as
# "release-planner.py bot-owned" decided:
#   bot-merge.sh apply DECISION    applies the decision in that file
#   bot-merge.sh guard [VERDICT]   does the yes that turned it on still count?
#                                  If not, takes it back. Exit 1 then: a human
#                                  is needed. VERDICT is for track-issue.sh
# GitHub does the merge itself, when the required checks of main are green.
#
# Runs in a checkout of main with its history, with GITHUB_REPOSITORY_OWNER and
# GH_TOKEN: contents and pull-requests write. "apply" wants the token of the
# release bot: a merge with the default token of a workflow starts no build of
# main. To take a yes back the default token is enough.
set -euo pipefail

UPGRADE="$(dirname "$(readlink -f "$0")")"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

live() { gh api "repos/{owner}/{repo}/pulls/${NUMBER}" --jq "$1"; }

turn_off() {
  local try
  for try in 1 2 3; do
    if [ "$(live '.auto_merge == null')" = true ]; then break; fi
    gh pr merge "$NUMBER" --disable-auto || sleep "$try"
  done
  if [ "$(live '.auto_merge == null')" != true ]; then
    echo "::error::auto-merge of #${NUMBER} is still on: turn it off by hand"
    exit 1
  fi
}

apply() {
  local decision="$1" action head comment
  NUMBER="$(jq -r '.number // empty' "$decision")"
  action="$(jq -r .action "$decision")"
  head="$(jq -r '.head // empty' "$decision")"
  if [ -z "$NUMBER" ]; then return; fi
  echo "Auto-merge of #${NUMBER}: ${action}"
  case "$action" in
    none) ;;
    off) turn_off ;;
    on)
      # its message has the commit of the yes: an old one is not kept
      turn_off
      jq -j .mergeBody "$decision" > "$WORK/message"
      # Only for the commit that was judged: GitHub refuses when there is a
      # newer one.
      gh pr merge "$NUMBER" --auto --merge --match-head-commit "$head" \
        --body-file "$WORK/message"
      ;;
    *) echo "::error::unknown action '${action}'"; exit 1 ;;
  esac
  if [ "$(jq -r '.comment != null' "$decision")" = true ]; then
    comment="$(jq -r '.comment.id // empty' "$decision")"
    if [ -n "$comment" ]; then
      set -- PATCH "repos/{owner}/{repo}/issues/comments/${comment}"
    else
      set -- POST "repos/{owner}/{repo}/issues/${NUMBER}/comments"
    fi
    jq '{body: .comment.body}' "$decision" | gh api -X "$1" "$2" --input - --silent
  fi
}

guard() {
  local status=0
  mkdir "$WORK/facts"
  # what could not be fetched is a reason of the planner
  bash "$UPGRADE/watch-facts/bot-owned.sh" "$WORK/facts" || true
  python3 "$UPGRADE/release-planner.py" bot-owned keep --facts "$WORK/facts" \
    --decision "$WORK/decision.json" --verdict "$WORK/verdict.json" |
    tee -a "${GITHUB_STEP_SUMMARY:-/dev/null}" || status=$?
  apply "$WORK/decision.json"
  if [ -n "${1:-}" ]; then mv "$WORK/verdict.json" "$1"; fi
  return "$status"
}

cd "$(git rev-parse --show-toplevel)"
case "${1:-}" in
  apply) apply "$2" ;;
  guard) guard "${2:-}" ;;
  *) echo "usage: bot-merge.sh apply DECISION | guard [VERDICT]" >&2; exit 2 ;;
esac
