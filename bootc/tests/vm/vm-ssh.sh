#!/bin/bash
# vm-ssh.sh CMD...: run CMD on the VM of test-iso-install.sh, over its SSH
# port forward on this host (SSH_PORT, default 2222), or at SSH_HOST when it
# is on a bridge, as the kickstart's user core
# (bootc/iso/config/unattended-*.toml). sshpass reads the password from the
# environment: it is on no command line and in no log.
export SSHPASS=core
exec sshpass -e ssh -p "${SSH_PORT:-2222}" \
    -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null \
    -o ConnectTimeout=10 -o ServerAliveInterval=15 -o ServerAliveCountMax=4 \
    -o LogLevel=ERROR "core@${SSH_HOST:-127.0.0.1}" "$@"
