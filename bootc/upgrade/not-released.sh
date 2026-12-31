#!/bin/bash
# not-released.sh NAME
#
# Fails when the GitHub release NAME is out, and when GitHub does not say. The jobs of
# .github/workflows/build.yaml that push the image NAME ask it just before: nodes have the
# image of a release that is out, and the upgrade graph has its digest. The job `version`
# asks this too, but a job that is started again by itself gets its answer of the first time.
#
# A draft is not out: a build that stopped before it published goes on. Nor is a name that is
# no release, as main or rehearsal-v2.9.0.
#
# Needs gh (GH_TOKEN, with contents: read). GITHUB_REPOSITORY: default gpillon/k4all.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
NAME=${1:?usage: not-released.sh NAME}
REPOSITORY="${GITHUB_REPOSITORY:-gpillon/k4all}"

if ! OUT="$("$HERE/../tests/download.sh" gh release list --repo "$REPOSITORY" --limit 1000 \
        --json tagName,isDraft | python3 "$HERE/release-checks.py" published "$NAME")"; then
    echo "::error::GitHub does not say whether the release ${NAME} is out, so its image was not pushed. When GitHub answers again, choose \"Re-run failed jobs\"."
    exit 1
fi
if [ "$OUT" != false ]; then
    echo "::error::the release ${NAME} is out, and its image never changes: nothing was pushed. To test its published files again choose \"Re-run all jobs\", which builds no image. A change needs a new release."
    exit 1
fi
echo "${NAME} is no release that is out: its image can be pushed"
