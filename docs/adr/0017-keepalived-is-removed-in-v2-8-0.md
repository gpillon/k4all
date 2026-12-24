# keepalived is removed in v2.8.0; kube-vip alone holds the API address

Up to v2.7 a cluster could hold its API address with kube-vip or with
keepalived (`spec.cluster.ha.type`). From v2.8.0 there is one implementation,
kube-vip, which the host owns
([ADR-0007](0007-kube-vip-belongs-to-the-host.md)). `ha.type` is `kubevip` or
`none`.

k4all's keepalived was the weaker of the two. Its configuration was written
once, at install, and nothing updated it. It did not check whether the API
server answered. Every cluster had the same router id and password. Its
interface was fixed, so a bridge could not take the main address of a control
plane. kube-vip is written again after every hop and follows the main address
when `ha.interface` is `auto`.

The removal needs a minor, because an enum value leaves the ClusterConfig's
CRD ([ADR-0001](0001-minor-releases-are-mandatory-stops.md)). The stop could
not ship in that minor: the work before the reboot runs with the tool of the
release the node leaves
([ADR-0004](0004-one-upgrade-tool-in-every-release.md)). So it ships in
v2.7.8, and v2.8.0 has `minFrom: v2.7.8`. In the preflight of a hop into
v2.8.0 or later, a node that finds keepalived waits, with what it found and
the link to the guide. It is not a HOLD: the hop starts by itself once
keepalived is gone.

An admin with keepalived moves the API address to kube-vip before that hop,
with the guide
[Keepalived to kube-vip](https://github.com/gpillon/k4all/wiki/Keepalived-to-kube-vip).
The address stays the same, so no certificate and no kubeconfig changes.

## Considered options

- Keep both. Rejected: each change around the API address (the bridge on the
  main interface, backup and restore, the consoles) would have to be written
  and tested twice, and no lab round covers keepalived.
- Keep keepalived and let a bridge change move its interface. Rejected: that
  is new work on the implementation with fewer checks, for a result kube-vip
  already gives.

## Consequences

- The installer does not offer keepalived and refuses it in a kickstart.
- A backup of a cluster with keepalived is not restored on v2.8.0 or later.
  After the move, every control plane needs a new backup.
- A worker cannot read the ClusterConfig, so it may not see keepalived. The
  bootstrap node and the control planes do, and they hop first.
- A kube-vip whose `ha.interface` is set by hand does not follow the main
  address, so there a bridge on a control plane's main interface stays
  refused.
