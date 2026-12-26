#!/bin/bash
# fetch-iso.sh release TAG OUT_DIR    the ISO of a published release
# fetch-iso.sh dir DIR OUT_DIR        the ISO in DIR (the artifact
#                                     isos-bootstrap-amd64 of build.yaml)
#
# ISO_KIND: which one, bootstrap (default), control or worker.
# Both hold it as build.yaml's build-iso writes it:
# k4all-<kind>-<version>-x86_64.iso.zst, or its parts .zst.part-aa, -ab...
# when it is above 2000 MiB. The ISO is decompressed into OUT_DIR, the parts
# are deleted, and the ISO's path is the last line of the output.
# ISO_ASSETS: when it is set, {asset: "sha256:..."} of the release that has the
# ISO (release-planner.py published-assets, which needs PyYAML): every part of the
# ISO must be there, with that sha256.
# release uses gh with a GH_TOKEN, and curl without one, and GITHUB_REPOSITORY (default gpillon/k4all).
set -euo pipefail
MODE=${1:?release or dir}
SRC=${2:?}
OUT=${3:?}
REPO="${GITHUB_REPOSITORY:-gpillon/k4all}"
DOWNLOAD="$(dirname "$(readlink -f "$0")")/../download.sh"
KIND="${ISO_KIND:-bootstrap}"
mkdir -p "$OUT"

case "$MODE" in
    release)
        DL="$OUT/download"
        mkdir -p "$DL"
        echo "downloading the $KIND ISO of $SRC from $REPO" >&2
        if [ -n "${GH_TOKEN:-}" ]; then
            "$DOWNLOAD" gh release download "$SRC" --repo "$REPO" --dir "$DL" --clobber \
                --pattern "k4all-${KIND}-${SRC}-x86_64.iso.zst*" >&2
        else
            "$DOWNLOAD" curl -fsSL -o "$DL/release.json" \
                "https://api.github.com/repos/$REPO/releases/tags/$SRC"
            jq -r --arg name "k4all-${KIND}-${SRC}-x86_64.iso.zst" \
                    '.assets[] | select(.name | startswith($name)) | .browser_download_url' \
                    "$DL/release.json" \
                | while read -r url; do
                    "$DOWNLOAD" curl -fsSL -o "$DL/${url##*/}" "$url"
                done
        fi
        SRC_DIR="$DL"
        ;;
    dir)
        SRC_DIR="$SRC"
        ;;
    *)
        echo "unknown mode $MODE" >&2
        exit 2
        ;;
esac

mapfile -t PARTS < <(find "$SRC_DIR" -maxdepth 1 -name "k4all-${KIND}-*-x86_64.iso.zst*" | sort)
[ "${#PARTS[@]}" -gt 0 ] || { echo "no k4all-${KIND}-*-x86_64.iso.zst* in $SRC_DIR" >&2; exit 1; }
NAME=$(basename "${PARTS[0]}")
NAME=${NAME%%.zst*}
ISO="$OUT/$NAME"
ls -l "${PARTS[@]}" >&2
if [ -n "${ISO_ASSETS:-}" ]; then
    # before the parts are deleted, and before anything is installed
    python3 "$(dirname "$(readlink -f "$0")")/../../upgrade/release-planner.py" same-files \
        --assets "$ISO_ASSETS" --dir "$SRC_DIR" "$NAME.zst*" >&2
fi
cat "${PARTS[@]}" | zstd -d -q -f -o "$ISO"
rm -f "${PARTS[@]}"
echo "$(du -h "$ISO" | cut -f1) $ISO" >&2
echo "$ISO"
