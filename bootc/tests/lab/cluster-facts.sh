# shellcheck shell=bash
# shellcheck disable=SC2034 # LAST_TEXT is for those who source it
# What lab-cluster-upgrade.sh and lab-workloads.sh share, to be sourced: they
# ask the cluster of CLUSTER_DIR, and keep its answers in the directory FACTS,
# with what the checks said of them in checks.txt.
: "${HERE:?}" "${CLUSTER_DIR:?}" "${FACTS:?}" "${POLL:?}"

say() { echo "$(date -u +%T) $*"; }
on() { "$HERE/lab-cluster.sh" ssh "$@"; }
kc() { on control "sudo KUBECONFIG=/etc/kubernetes/admin.conf kubectl $*"; }
verdict() { printf '%-4s %-18s %s\n' "$@" | tee -a "$FACTS/checks.txt"; }

# save NAME ARGS: what kubectl answers, in NAME.json. The control plane reboots
# during a hop: without an answer the last one stays, and the exit code is 1.
save() {
    local name=$1; shift
    if kc "$* -o json" >"$FACTS/.new" 2>/dev/null && [ -s "$FACTS/.new" ]; then
        mv "$FACTS/.new" "$FACTS/$name.json"
    else
        rm -f "$FACTS/.new"
        return 1
    fi
}

# not_yet: the verdict of a try that is made again, in words that are no verdict.
not_yet() { sed -E 's/^FAIL +([^ ]+) +/waiting: \1: /; s/^(PASS|WARN) +([^ ]+) +/so far: \2: /'; }

# until_done SECONDS COMMAND: run COMMAND until it exits with something else than
# 10 (it goes on), and say what changed, as not_yet while it goes on. Exit 124 at the
# end of the time. What it said last is in LAST_TEXT.
LAST_TEXT=""
until_done() {
    local deadline=$((SECONDS + $1)) rc text shown last=""; shift
    while [ "$SECONDS" -lt "$deadline" ]; do
        rc=0; text=$("$@") || rc=$?
        shown=$text LAST_TEXT=$text
        [ "$rc" != 10 ] || shown=$(not_yet <<<"$text")
        [ -z "$shown" ] || [ "$shown" = "$last" ] || say "$shown"
        last=$shown
        [ "$rc" = 10 ] || return "$rc"
        sleep "$POLL"
    done
    return 124
}
