#!/bin/bash
# register.sh                  register this VM with GitHub (root); the
#                              registration token is read from stdin
# register.sh --needs-token    exit 0 when it waits for a registration
#
# Settings > Actions > Runners > New self-hosted runner shows a token, valid
# for one hour. It is never written down here: only the runner's own
# credentials stay, which can take jobs and nothing else.
set -euo pipefail
LAB_ETC="${LAB_ETC:-/etc/k4all-lab}"
LAB_STATE="${LAB_STATE:-/var/lib/k4all-lab}"
RUNNER_DIR="${RUNNER_DIR:-/opt/actions-runner}"
RUNNER_USER="${RUNNER_USER:-runner}"
LAB_REPO_URL="${LAB_REPO_URL:-https://github.com/gpillon/k4all}"

setting() { sed -n "s/^$1=//p" "$LAB_ETC/settings.env" | tail -1 | tr -d "\"' "; }
needs_token() {
    [ ! -e "$RUNNER_DIR/.runner" ] && [ ! -e "$LAB_STATE/used" ] \
        && [ "$(setting LAB_REGISTRATION)" != jit ]     # ARC registers it
}
if [ "${1:-}" = --needs-token ]; then needs_token; exit; fi
needs_token || { echo "this VM is registered, was not reset since its last job, or is in jit mode" >&2; exit 1; }

SIZE=$(setting LAB_SIZE)
MODE=()
case "$(setting LAB_REGISTRATION)" in
    ephemeral) MODE=(--ephemeral) ;;
    persistent) ;;
    *) echo "LAB_REGISTRATION must be ephemeral or persistent" >&2; exit 1 ;;
esac

read -r ACTIONS_RUNNER_INPUT_TOKEN || true
[ -n "$ACTIONS_RUNNER_INPUT_TOKEN" ] || { echo "no registration token on stdin" >&2; exit 1; }
export ACTIONS_RUNNER_INPUT_TOKEN       # config.sh reads it; no command line has it
AS=()
[ "$(id -un)" = "$RUNNER_USER" ] || AS=(runuser -u "$RUNNER_USER" --)
# The name is public: a random one, never the VM's.
cd "$RUNNER_DIR"
"${AS[@]}" ./config.sh --unattended --url "$LAB_REPO_URL" \
    --name "k4all-lab-$(od -An -N4 -tx1 /dev/urandom | tr -d ' ')" \
    --labels "k4all-lab,$SIZE" --work _work "${MODE[@]}"
