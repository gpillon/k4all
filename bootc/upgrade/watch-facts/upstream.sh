#!/bin/bash
# Facts of the watch: the upstream versions of the pinned components,
# as upstream.json in the directory $1 (release_planner/watch_checks/bump.py).
# A source that cannot be read is an error inside the file. It needs PyYAML,
# which GitHub's runners have, and does not install it: the job that judges the
# release bot's pull request takes nothing from PyPI.
set -uo pipefail

upgrade="$(cd "$(dirname "$0")/.." && pwd)"
if python3 "${upgrade}/release-planner.py" bump-sources \
    | python3 "${upgrade}/fetch-upstream.py" > "$1/upstream.part"; then
  mv "$1/upstream.part" "$1/upstream.json"
else
  rm -f "$1/upstream.part"
  exit 1
fi
