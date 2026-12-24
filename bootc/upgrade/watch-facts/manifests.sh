#!/bin/bash
# Facts of the watch: the Latest release's upgrade graph and the sha256 of each
# release manifest it names, blocked ones left out, as manifests.json in the directory $1
# (release_planner/watch_checks/manifests.py). An asset that does not exist is
# null; one that could not be fetched is left out. No graph, no file.
set -uo pipefail

REPOSITORY="${REPOSITORY:-gpillon/k4all}"

facts="$(cd "$1" && pwd)" && cd "$(dirname "$0")/.." || exit 1
work="$(mktemp -d)"
trap 'rm -rf "${work}"' EXIT
status=0
# an answer of an earlier run says nothing about the release of now
rm -f "${facts}"/manifests.json{,.rate-limit}

# fetch FILE URL [OPTION...]
fetch() {
  curl -sSL --proto '=https' --retry 3 --retry-max-time 180 --max-time 60 \
    -o "$1" --url "$2" "${@:3}"
}

release="$(RATE_LIMIT_NOTE="${facts}/manifests.json.rate-limit" \
  python3 github_api.py "repos/${REPOSITORY}/releases/latest" | jq -er .tag_name)" || exit 1
if ! fetch "${work}/graph" \
    "https://github.com/${REPOSITORY}/releases/download/${release}/upgrade-graph.json" -f ||
    ! python3 release-planner.py manifest-urls --graph "${work}/graph" > "${work}/urls"; then
  echo "manifests: could not read the upgrade graph of ${release}" >&2
  exit 1
fi

while IFS= read -r url; do
  code="$(fetch "${work}/asset" "${url}" -w '%{http_code}')" || code="no answer"
  case "${code}" in
    200) sha="$(sha256sum < "${work}/asset" | cut -d ' ' -f 1)" ;;
    404 | 410) sha="" ;;
    *)
      echo "manifests: could not fetch ${url} (${code})" >&2
      status=1
      continue
      ;;
  esac
  jq -n --arg url "${url}" --arg sha "${sha}" \
    '{($url): (if $sha == "" then null else $sha end)}' >> "${work}/assets"
done < "${work}/urls"

touch "${work}/assets"
jq -n --arg release "${release}" --slurpfile graph "${work}/graph" --slurpfile assets "${work}/assets" \
  '{release: $release, graph: $graph[0], assets: ($assets | add // {})}' \
  > "${work}/manifests.json" && mv "${work}/manifests.json" "${facts}/manifests.json" || exit 1
exit "${status}"
