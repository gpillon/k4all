#!/bin/bash
# component-faults.sh DIR
#
# Which updates of components take known faults out of their images (k4all#443): prints the
# report of "release-planner.py component-faults", in Markdown. DIR is new, and gets
# everything that it is made of. No rule is here: release_planner/component_faults.py.
#
# It asks upstream for the versions, renders the charts and manifests as they are pinned and
# with the updates of today, and lets the scanner Grype read each image out of its registry,
# without running it. An image that could not be read, or for which no time was left
# (FAULTS_SECONDS, default: 25 minutes for all), has no line in scans.jsonl, and the report
# says so. Exit 1 only without a report.
#
# Needs grype (GRYPE, default: from PATH), helm, jq and python3. GH_TOKEN is for GitHub's
# API, and Grype never gets it.
set -uo pipefail

UPGRADE="$(cd "$(dirname "$0")" && pwd)"
GRYPE="${GRYPE:-grype}"
FAULTS_SECONDS="${FAULTS_SECONDS:-1500}"
IMAGE_SECONDS="${IMAGE_SECONDS:-420}"
AT_ONCE="${AT_ONCE:-4}"

mkdir -p "$1/scans" "$1/tmp" && dir="$(cd "$1" && pwd)" || exit 1
planner=(python3 "$UPGRADE/release-planner.py" component-faults)

bash "$UPGRADE/watch-facts/upstream.sh" "$dir" &&
  "${planner[@]}" prepare --today "$(date -u +%F)" --dir "$dir" || exit 1
for set in "$dir"/*/plan.json; do
  # What is missing then, the planner sees.
  bash "$UPGRADE/chart-facts.sh" "$set" "$(dirname "$set")" >&2 ||
    echo "$(basename "$(dirname "$set")"): not every chart and manifest could be read" >&2
done
"${planner[@]}" images --dir "$dir" > "$dir/list" || exit 1

# Nothing of this job's environment: no token, and no login to a registry.
scanner() {
  env -i PATH="$PATH" HOME="$dir/tmp" TMPDIR="$dir/tmp" GRYPE_DB_CACHE_DIR="$dir/db" \
    GRYPE_CHECK_FOR_APP_UPDATE=false GRYPE_DB_AUTO_UPDATE="$AUTO_UPDATE" "$GRYPE" "$@"
}

scan() {   # IMAGE
  local file
  file="$dir/scans/$(sha256sum <<< "$1" | cut -c1-32)"
  if scanner --quiet --output json "registry:$1" > "$file.full" &&
     jq -ce --arg image "$1" '{image: $image, faults: [.matches[]
         | {id: .vulnerability.id, aliases: [.relatedVulnerabilities[]?.id],
            package: .artifact.name, severity: .vulnerability.severity,
            exploited: ((.vulnerability.knownExploited // []) | length > 0)}] | unique}' \
       "$file.full" > "$file.part"; then
    mv "$file.part" "$file.json"
    echo "$1: read after ${SECONDS} s" >&2
  else
    echo "$1: could not be read" >&2
  fi
  rm -f "$file.full" "$file.part"
}
export -f scan scanner
export dir GRYPE

echo "$(wc -l < "$dir/list") images" >&2
AUTO_UPDATE=true scanner db update >&2 || echo "the list of known faults could not be fetched" >&2
export AUTO_UPDATE=false
timeout -k 10 "$FAULTS_SECONDS" \
  xargs -a "$dir/list" -d '\n' -r -n 1 -P "$AT_ONCE" \
  timeout -k 10 "$IMAGE_SECONDS" bash -c 'scan "$1"' _ >&2
find "$dir/scans" -name '*.json' -exec cat {} + > "$dir/scans.jsonl"
rm -rf "$dir/tmp" "$dir/db"

"${planner[@]}" report --dir "$dir"
