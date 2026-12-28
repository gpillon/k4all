#!/bin/bash
# Builds the documentation site of releases (k4all#542):
#   docs-site-build.sh OUTPUT VERSION...
# Each one is in OUTPUT/VERSION afterwards, and was looked at: a dead link stops it. It needs
# Node (docs-site/.node-version) and "npm ci" in docs-site/, and it writes nothing else than
# OUTPUT and the ignored folders of docs-site/. On GitHub it runs in a job without rights.
set -euo pipefail

mkdir -p "$1"
output="$(cd "$1" && pwd)"
shift
here="$(cd "$(dirname "$0")" && pwd)"
project="$(cd "${here}/../../docs-site" && pwd)"
export ASTRO_TELEMETRY_DISABLED=1

for version in "$@"; do
  # nothing of the release before: Astro keeps the pages that it has seen
  rm -rf "${project}/dist" "${project}/.astro" "${project}/node_modules/.astro" "${output:?}/${version}"
  python3 "${here}/docs-site.py" text "${version}"
  (cd "${project}" && npm run --silent build -- --silent)
  python3 "${here}/docs-site.py" check "${project}/dist" "${version}"
  mv "${project}/dist" "${output}/${version}"
done
