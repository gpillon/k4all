#!/bin/bash
# clear-stale-assets.sh VERSION [DIR]
#
# Deletes, from each draft GitHub release of VERSION, the assets whose
# upload did not finish (any state but "uploaded"). With DIR, the files that
# are to be uploaded, also each finished one that has another sha256 than its
# file there. The release jobs of .github/workflows/build.yaml run it before
# they upload, and then upload only what the draft does not have: a second
# upload of 21 GB takes its time, and GitHub makes each sha256 again.
#
# An upload that stalls leaves its asset in state "starter". The release
# object does not list such an asset, so a second upload does not know it is
# there, and GitHub refuses the name as taken. A published release is never
# touched: `release-path.py draft` prints nothing for it.
#
# Needs gh (GH_TOKEN, with contents: write: a draft is visible only to a
# token that may write) and jq. GITHUB_REPOSITORY: default gpillon/k4all.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VERSION=${1:?usage: clear-stale-assets.sh VERSION [DIR]}
DIR=${2:-}
REPOSITORY="${GITHUB_REPOSITORY:-gpillon/k4all}"

DRAFTS=$(gh api --paginate "repos/${REPOSITORY}/releases?per_page=100" --jq '.[]' \
    | jq -s . | python3 "$HERE/release-path.py" draft "$VERSION")
if [ -z "$DRAFTS" ]; then
    echo "${VERSION} has no draft release: nothing to clear"
    exit 0
fi
ARGS=()
if [ -n "$DIR" ]; then
    FILES="$(mktemp)"
    trap 'rm -f "$FILES"' EXIT
    (cd "$DIR" && sha256sum -- *) > "$FILES"
    ARGS=(--files "$FILES")
fi
for release in $DRAFTS; do
    STALE=$(gh api --paginate "repos/${REPOSITORY}/releases/${release}/assets?per_page=100" --jq '.[]' \
        | jq -s . | python3 "$HERE/release-path.py" stale-assets "${ARGS[@]}")
    if [ -z "$STALE" ]; then
        echo "the draft ${release} of ${VERSION} has no unfinished asset${DIR:+, and none that is another file}"
        continue
    fi
    while IFS=$'\t' read -r asset name state; do
        echo "deleting ${name} (${state}, id ${asset}) from the draft ${release} of ${VERSION}"
        gh api -X DELETE "repos/${REPOSITORY}/releases/assets/${asset}"
    done <<<"$STALE"
done
