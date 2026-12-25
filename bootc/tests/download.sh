#!/bin/bash
# download.sh COMMAND [ARG...]
#
# Runs a COMMAND that downloads something for a test. When it fails, it runs
# again, after 10, 20, 40 and 80 seconds: one broken connection is then no red
# test (k4all#398). Not when the answer is that the thing does not exist.
#
# COMMAND begins again each time, so it writes to a file (curl -o, gh release
# download --clobber), or prints nothing when it fails.
set -uo pipefail
GONE='(error|HTTP|status)[: ]+404\b|not found|manifest unknown|no assets match'
SAID="$(mktemp)"
trap 'rm -f "$SAID"' EXIT

for pause in 10 20 40 80 ""; do
    "$@" 2>"$SAID"
    status=$?
    cat "$SAID" >&2
    if [ "$status" = 0 ] || [ -z "$pause" ] || grep -qiE "$GONE" "$SAID"; then
        exit "$status"
    fi
    echo "download.sh: once more in $pause seconds" >&2
    sleep "$pause"
done
