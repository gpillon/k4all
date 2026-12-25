#!/bin/bash
# draft-files.sh VERSION FILE...
#
# Stops unless the draft GitHub release of VERSION has these files, with the
# same sha256, and nothing else. The release jobs of
# .github/workflows/build.yaml run it before they publish the draft: a file that
# is wrong in a published release would cost the version its number.
#
# GitHub makes the sha256 of a file after its upload. This asks again for 12
# minutes while one is missing. A file that is wrong is said at once.
#
# Needs gh (GH_TOKEN, with contents: write: a draft is visible only to a token
# that may write). GITHUB_REPOSITORY: default gpillon/k4all.
set -euo pipefail
export LC_ALL=C
VERSION=${1:?usage: draft-files.sh VERSION FILE...}
shift
REPOSITORY="${GITHUB_REPOSITORY:-gpillon/k4all}"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

for file in "$@"; do
    digest="$(sha256sum < "$file")"
    echo "sha256:${digest%% *}  $(basename "$file")"
done | sort -k 2 > "$WORK/built"

for look in {1..48}; do
    [ "$look" = 1 ] || sleep 15
    missing="no answer"
    gh release view "$VERSION" --repo "$REPOSITORY" --json assets \
        --jq '.assets | sort_by(.name)[] | "\(.digest)  \(.name)"' > "$WORK/draft" || continue
    # what is there, as if each sha256 that is missing were the right one
    awk -F '  ' 'NR == FNR { built[$2] = $1; next }
         $1 !~ /^sha256:/ && $2 in built { $1 = built[$2] }
         { print $1 "  " $2 }' "$WORK/built" "$WORK/draft" > "$WORK/there"
    if ! diff "$WORK/built" "$WORK/there"; then
        echo "::error::the draft of ${VERSION} does not have the files of this build, and nothing else (<: built, >: in the draft). Nothing was published. Delete every draft of ${VERSION}, then re-run the failed jobs."
        exit 1
    fi
    missing="$(awk -F '  ' '$1 !~ /^sha256:/ { print $2 }' "$WORK/draft" | paste -sd ' ')"
    [ -n "$missing" ] || exit 0
done
if [ "$missing" = "no answer" ]; then
    echo "::error::GitHub does not list the files of the draft of ${VERSION}. Nothing was published. Re-run the failed jobs later."
else
    echo "::error::GitHub has no sha256 yet of ${missing}. Nothing was published. The files are there: do not delete the draft. Re-run the failed jobs later: what is there with the right sha256 is not uploaded again."
fi
exit 1
