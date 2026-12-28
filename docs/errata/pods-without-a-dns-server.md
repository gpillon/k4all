---
versions: ">=2.8.0 <=2.8.2"
page: networking
section: "Pods that start late after a boot, with Cilium"
action: add
title: "The DNS servers of the pods"
---
The kubelet gives CoreDNS, and every pod that uses the node's DNS, the file
`/run/systemd/resolve/resolv.conf` as it is when the pod starts.

This file can be without any DNS server on a node whose main bridge has a static
address, when a second network card with DHCP knows the same DNS server as the
bridge. CoreDNS then stops with `plugin/forward: no nameservers found`, mostly
after a reboot, although the node itself resolves names. It is a fault of
systemd-resolved, repaired in systemd 262.3 (`rpm -q systemd` on the node says
which one it has). On a node with an older one:

1. Take the DNS server away from the second card, on the node.
   `nmcli connection show` has the name of its profile:

   ```bash
   sudo nmcli connection modify "Wired connection 1" ipv4.ignore-auto-dns yes ipv6.ignore-auto-dns yes
   sudo nmcli connection up "Wired connection 1"
   ```

   If the profile names the server itself, empty its `ipv4.dns` instead.

2. Make the pods of CoreDNS new:

   ```bash
   kubectl -n kube-system delete pod -l k8s-app=kube-dns
   ```
