#!/bin/bash
# Facts of the watch: the end-of-life dates of Kubernetes and Fedora,
# as eol-<product>.json in the directory $1 (release_planner/watch_checks/eol.py).
# A file is there only when its fetch succeeded.
set -uo pipefail

EOL_API="${EOL_API:-https://endoflife.date/api/v1/products}"
status=0
for product in kubernetes fedora; do
  if curl -fsSL --retry 3 --retry-max-time 180 --max-time 60 -o "$1/${product}.part" "${EOL_API}/${product}"; then
    mv "$1/${product}.part" "$1/eol-${product}.json"
  else
    rm -f "$1/${product}.part"
    status=1
  fi
done
exit "$status"
