#!/bin/bash
# Facts of the watch about the code that the workflows run, in the directory $1
# (release_planner/watch_checks/workflow_tools.py):
#   workflow-tools.json  the upstream versions of the tools. A source that cannot be read
#                        is an error inside the file.
#   action-tags.json     {"OWNER/REPO VERSION": the commit of that tag, null without one}.
#                        One that could not be asked is left out.
set -uo pipefail

GITHUB_SERVER="${GITHUB_SERVER:-https://github.com}"

upgrade="$(cd "$(dirname "$0")/.." && pwd)"
planner=(python3 "${upgrade}/release-planner.py" workflow-tools)
status=0

if "${planner[@]}" | python3 "${upgrade}/fetch-upstream.py" > "$1/workflow-tools.part"; then
  mv "$1/workflow-tools.part" "$1/workflow-tools.json"
else
  rm -f "$1/workflow-tools.part"
  status=1
fi

tags='{}'
while read -r action version; do
  [ -n "${version}" ] || continue
  # The line with ^{} is the commit of an annotated tag, and comes after the tag's own.
  if ! found="$(GIT_TERMINAL_PROMPT=0 timeout 60 git ls-remote "${GITHUB_SERVER}/${action}" \
      "refs/tags/${version}" "refs/tags/${version}^{}" < /dev/null)"; then
    echo "${action}: its repository did not answer" >&2
    status=1
    continue
  fi
  tags="$(jq -c --arg action "${action} ${version}" --arg commit "$(tail -n 1 <<< "${found}" | cut -f1)" \
    '.[$action] = (if $commit == "" then null else $commit end)' <<< "${tags}")"
done < <("${planner[@]}" --actions)
echo "${tags}" > "$1/action-tags.json"
exit "${status}"
