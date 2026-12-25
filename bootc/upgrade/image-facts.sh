#!/bin/bash
# Facts of `release-planner.py release-notes`: the architectures of each image
# on stdin (one reference a line, as `release-notes images` prints them), as
# JSON on stdout: {"IMAGE": ["amd64", "arm64"]}, and null for an image that its
# registry does not give to a reader without a password. Exit 1 when one is
# null. It goes on after a failure: the planner turns a gap into a line.
#
# It reads the manifests of the images and pulls nothing. Needs skopeo and jq.
set -uo pipefail

inspect() { skopeo inspect --no-creds --retry-times 2 "$1" "docker://$2"; }

architectures() {   # IMAGE
  local at="$1" raw
  # skopeo refuses NAME:TAG@DIGEST, and a node pulls the digest
  if [[ "$at" =~ ^(.*/[^/:@]+):[^/@]+(@sha256:.*)$ ]]; then
    at="${BASH_REMATCH[1]}${BASH_REMATCH[2]}"
  fi
  raw="$(inspect --raw "$at")" || return 1
  if jq -e 'has("manifests")' <<< "$raw" > /dev/null; then
    jq -ce '[.manifests[].platform | select(.os == "linux") | .architecture] | unique' <<< "$raw"
  else      # one image, for one architecture
    inspect --config "$at" | jq -ce '[.architecture // empty] | select(length > 0)'
  fi
}

status=0
facts='{}'
while IFS= read -r image; do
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
