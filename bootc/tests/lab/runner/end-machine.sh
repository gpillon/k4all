#!/bin/bash
# Switches the lab runner's VM off at once, without stopping any service
# first: job-started.sh calls it for a job that must not run here. Nothing is
# lost, the lab resets the VM from its template (reset-loop.sh).
if [ ! -e /etc/k4all-lab/settings.env ]; then
    echo "this machine is no lab runner: it stays on" >&2
    exit 1
fi
/usr/bin/sudo -n /usr/bin/systemctl poweroff --force --force
# Still here: ask the kernel itself.
echo o | /usr/bin/sudo -n /usr/bin/tee /proc/sysrq-trigger
exit 1
