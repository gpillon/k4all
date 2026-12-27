#!/bin/bash
# lab-network.sh up [SIZE] | down      (root)
# lab-network.sh node NAME      print "TAP MAC ADDRESS" of a nested node
#
# The private NAT bridge of the nested k4all nodes, inside the lab runner
# (network.env: the same addresses in every lab). up makes the bridge, a tap
# device per node for the user OWNER (default: who called sudo), DHCP and DNS
# (dnsmasq) and the NAT; down removes them. SIZE is only needed for lab-3control,
# which has nodes that the other sizes do not have.
#
# The nodes reach the internet and this VM, not the lab's network around it:
# what they forward to a private address is dropped. DNS works, because
# dnsmasq asks the VM's own resolver for them. No message names an address of
# the lab.
# shellcheck disable=SC2154 # LAB_*: from network.env
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=network.env
. "$HERE/network.env"
RUN="${LAB_RUN:-/run/k4all-lab-network}"
CHAIN=K4ALL-LAB
PRIVATE=(10.0.0.0/8 172.16.0.0/12 192.168.0.0/16 169.254.0.0/16 100.64.0.0/10)

node() {
    local name mac ip
    while IFS='=' read -r name mac ip; do
        [ "$name" = "$1" ] && { echo "lab-$name $mac $ip"; return 0; }
    done <<<"$LAB_NODES"$'\n'"$LAB_CONTROLS"
    echo "no node '$1' in network.env" >&2
    return 1
}

# The lab's own network must not be inside ours: the nodes' traffic, or the
# runner's to its gateway, would go to the wrong place.
check_overlap() {
    { ip -j -4 addr; ip -j -4 route; } | python3 -c '
import ipaddress, json, sys
ours, bridge = ipaddress.ip_network(sys.argv[1]), sys.argv[2]
text, decoder, found = sys.stdin.read().strip(), json.JSONDecoder(), []
while text:
    items, end = decoder.raw_decode(text)
    text = text[end:].strip()
    for item in items:
        if bridge in (item.get("ifname"), item.get("dev")):
            continue
        found += [a["local"] for a in item.get("addr_info", [])]
        found += [item[k] for k in ("dst", "gateway") if item.get(k, "default") != "default"]
sys.exit(any(ipaddress.ip_network(x, strict=False).subnet_of(ours) for x in found))
' "$LAB_SUBNET" "$LAB_BRIDGE" || {
        echo "the lab's own network overlaps the private bridge of network.env" >&2
        return 1
    }
}

uplink_mtu() {
    local dev
    dev=$(ip -j route get 1.1.1.1 | jq -r '.[0].dev')
    ip -j link show dev "$dev" | jq '.[0].mtu'
}

down() {
    local name rest
    if [ -f "$RUN/dnsmasq.pid" ]; then kill "$(cat "$RUN/dnsmasq.pid")" 2>/dev/null || true; fi
    rm -rf "$RUN"
    iptables -D FORWARD -j "$CHAIN" 2>/dev/null || true
    iptables -F "$CHAIN" 2>/dev/null || true
    iptables -X "$CHAIN" 2>/dev/null || true
    iptables -t nat -D POSTROUTING -s "$LAB_SUBNET" ! -d "$LAB_SUBNET" -j MASQUERADE 2>/dev/null || true
    # shellcheck disable=SC2034 # rest: the other fields of the line
    while IFS='=' read -r name rest; do
        ip link del "lab-$name" 2>/dev/null || true
    done <<<"$LAB_NODES"$'\n'"$LAB_CONTROLS"
    ip link del "$LAB_BRIDGE" 2>/dev/null || true
}

up() { # [SIZE]
    local owner="${OWNER:-${SUDO_USER:-root}}" name mac ip net side mss hosts=() nodes=$LAB_NODES
    [ "${1:-}" != lab-3control ] || nodes+=$'\n'$LAB_CONTROLS
    down
    check_overlap
    mkdir -p "$RUN"
    ip link add "$LAB_BRIDGE" type bridge
    ip addr add "$LAB_HOST_IP/${LAB_SUBNET#*/}" dev "$LAB_BRIDGE"
    ip link set "$LAB_BRIDGE" up
    while IFS='=' read -r name mac ip; do
        ip tuntap add dev "lab-$name" mode tap user "$owner"
        ip link set "lab-$name" master "$LAB_BRIDGE" up
        hosts+=("--dhcp-host=$mac,$ip")
    done <<<"$nodes"

    sysctl -qw net.ipv4.ip_forward=1
    iptables -N "$CHAIN"
    # Between the nodes, when bridged traffic passes iptables at all.
    iptables -A "$CHAIN" -i "$LAB_BRIDGE" -o "$LAB_BRIDGE" -j ACCEPT
    # The lab may carry less than the 1500 of the bridge (a VM on a pod network,
    # a VPN). Both ends of a connection then have to know.
    mss=$(( $(uplink_mtu) - 40 ))
    for side in -i -o; do
        iptables -A "$CHAIN" "$side" "$LAB_BRIDGE" -p tcp --tcp-flags SYN,RST SYN \
            -j TCPMSS --set-mss "$mss"
    done
    for net in "${PRIVATE[@]}"; do
        iptables -A "$CHAIN" -i "$LAB_BRIDGE" -d "$net" -j DROP
    done
    iptables -A "$CHAIN" -i "$LAB_BRIDGE" -j ACCEPT
    iptables -A "$CHAIN" -o "$LAB_BRIDGE" -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT
    iptables -I FORWARD -j "$CHAIN"
    iptables -t nat -A POSTROUTING -s "$LAB_SUBNET" ! -d "$LAB_SUBNET" -j MASQUERADE

    # No host names and no domain for the nodes: they keep their own.
    # --no-hosts: the VM's own /etc/hosts is the lab's business. --bogus-priv:
    # else the lab's DNS names the nodes, from the reverse of their address.
    dnsmasq --conf-file=/dev/null --pid-file="$RUN/dnsmasq.pid" \
        --dhcp-leasefile="$RUN/leases" --interface="$LAB_BRIDGE" \
        --except-interface=lo --bind-interfaces --no-hosts --bogus-priv \
        --dhcp-authoritative --dhcp-ignore-clid --dhcp-ignore-names \
        --dhcp-range="$LAB_DHCP_RANGE,12h" "${hosts[@]}"
    echo "bridge $LAB_BRIDGE $LAB_SUBNET, nodes of $owner:"
    echo "$nodes"
}

case "${1:-}" in
    up) up "${2:-}" ;;
    down) down ;;
    node) node "${2:?NAME}" ;;
    *) sed -n '2,3p' "${BASH_SOURCE[0]}" >&2; exit 2 ;;
esac
