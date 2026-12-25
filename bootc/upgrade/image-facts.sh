#!/bin/bash
# Facts of `release-planner.py release-notes`: the architectures of each image
# on stdin (one reference a line, as `release-notes images` prints them), as
# JSON on stdout: {"IMAGE": ["amd64", "arm64"]}, and null for an image that its
# registry does not give to a reader without a password, or that does not say.
# Exit 1 when one is null. It goes on after a failure: the planner turns a gap
# into a line.
#
# A registry that does not answer costs a minute, and the whole list at most
# IMAGE_FACTS_SECONDS (default: 15 minutes) and that minute: the images that are
# left are null.
#
# It reads the manifests of the images and pulls nothing. Needs skopeo and jq.
set -uo pipefail

limit="${IMAGE_FACTS_SECONDS:-900}"
SECONDS=0

inspect() {
  local left=$((limit - SECONDS))
  if [ "$left" -le 0 ]; then
    echo "$2: no time left" >&2
    return 1
  fi
  skopeo --command-timeout "$((left < 60 ? left : 60))s" \
    inspect --no-creds --retry-times 2 "$1" "docker://$2"
}

architectures() {   # IMAGE
  local at="$1" raw
  # skopeo refuses NAME:TAG@DIGEST, and a node pulls the digest
  if [[ "$at" =~ ^(.*/[^/:@]+):[^/@]+(@sha256:.*)$ ]]; then
    at="${BASH_REMATCH[1]}${BASH_REMATCH[2]}"
  fi
  raw="$(inspect --raw "$at")" || return 1
  if jq -e 'has("manifests")' <<< "$raw" > /dev/null; then
    jq -ce '[.manifests[].platform | select(.os == "linux") | .architecture] | unique
            | select(length > 0)' <<< "$raw"
  else      # one image, for one architecture
    inspect --config "$at" | jq -ce '[.architecture // empty] | select(length > 0)'
  fi
}

status=0
facts='{}'
while IFS= read -r image || [ -n "$image" ]; do
  [ -n "$image" ] || continue
  if ! found="$(architectures "$image" < /dev/null)"; then
    echo "${image}: cannot read its architectures" >&2
    found=null
    status=1
  fi
  facts="$(jq -c --arg image "$image" --argjson found "$found" '.[$image] = $found' <<< "$facts")"
done
jq . <<< "$facts"
exit "$status"
