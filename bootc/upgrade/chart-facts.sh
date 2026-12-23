#!/bin/bash
# Facts of `release-planner.py chart-pins check`: pulls and renders each chart
# of the plan $1 into the directory $2, as <render id>/chart/ (unpacked) and
# <render id>/manifests.yaml, and fetches each source of a manifest component,
# as <render id>/source-<n>.yaml. Each is there only when it worked: the planner
# turns a gap into a red reason, so this script goes on after a failure.
#
# The values schema is left to the planner: with Helm's own check a chart that
# refuses k4all's values would not render, and its CRDs would stay unchecked.
# Needs helm (the version the image ships, HELM_VERSION in the Containerfile),
# jq and python3.
set -uo pipefail

plan="$1" facts="$2"
kubernetes="$(sed -n 's/^ARG KUBERNETES_VERSION=//p' "$(dirname "$0")/../Containerfile")"
status=0

pull() {   # DIR CHART VERSION [REPO]
  local try
  for try in 1 2 3; do
    rm -rf "$1/pull"
    helm pull "$2" --version "$3" ${4:+--repo "$4"} --untar --untardir "$1/pull" \
      && mv "$1"/pull/* "$1/chart" && rmdir "$1/pull" && return 0
    sleep $((try * 5))
  done
  return 1
}

while IFS=$'\t' read -r id component namespace chart version repo; do
  echo "== ${id}"
  dir="${facts}/${id}"
  mkdir -p "$dir"
  jq --arg id "$id" '.renders[] | select(.id == $id) | .values' "$plan" > "$dir/values.json"
  if pull "$dir" "$chart" "$version" "$repo" \
     && helm template "$component" "$dir/chart" --namespace "$namespace" \
          --values "$dir/values.json" --include-crds --skip-schema-validation \
          --kube-version "$kubernetes" > "$dir/manifests.part"; then
    mv "$dir/manifests.part" "$dir/manifests.yaml"
  else
    echo "${id}: cannot pull or render ${chart} ${version}" >&2
    status=1
  fi
done < <(jq -r '.renders[] | select(.chart) | [.id, .component, .namespace, .chart, .version, .repo] | @tsv' "$plan")

fetch="$(dirname "$0")/fetch-upstream.py"
while IFS=$'\t' read -r file url; do
  echo "== ${file}: ${url}"
  mkdir -p "$(dirname "${facts}/${file}")"
  if python3 "$fetch" --url "$url" > "${facts}/${file}.part"; then
    mv "${facts}/${file}.part" "${facts}/${file}"
  else
    rm -f "${facts}/${file}.part"
    status=1
  fi
done < <(jq -r '.renders[] | select(.urls) | .id as $id | .urls | to_entries[]
                | ["\($id)/source-\(.key).yaml", .value] | @tsv' "$plan")
exit "$status"
