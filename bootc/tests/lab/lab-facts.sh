#!/bin/bash
# lab-facts.sh: what the runner VM knows about the lab around it, one word a
# line, for lab-redact.py --words: its name, its addresses, MACs, gateways,
# DNS servers and search domains. A lab with DHCP has them in no settings
# file. Run it before lab-network.sh: the private bridge is public. Never
# print its output in a job's log.
set -euo pipefail
# The name every lab runner has (runner/install.sh): GitHub prints it.
PUBLIC_NAME=k4all-lab-runner

{
    hostname
    hostname --fqdn 2>/dev/null || true
    ip -j addr | python3 -c '
import json, sys
for link in json.load(sys.stdin):
    if link["ifname"] == "lo" or link["ifname"].startswith("docker"):
        continue
    print(link.get("address", ""))
    for addr in link.get("addr_info", []):
        print(addr["local"])
'
    ip -j route | python3 -c '
import json, sys
for route in json.load(sys.stdin):
    print(route.get("gateway", ""))
'
    for file in /etc/resolv.conf /run/systemd/resolve/resolv.conf; do
        if [ -r "$file" ]; then
            awk '$1 ~ /^(nameserver|search|domain)$/ { for (i = 2; i <= NF; i++) print $i }' "$file"
        fi
    done
} | sort -u | grep -vxE "|\.|127\.0\.0\.[0-9]+|::1|$PUBLIC_NAME"
