# Consoles name their routes under the ingress domain the operator publishes

Consoles such as Cairn and Hangar propose a host when an admin publishes
something through the ingress controller. The operator already chooses where
that controller answers, for the dashboard. It publishes two separate facts
in the ClusterConfig status (gpillon/k4all-operator#129):

- `status.ingress.ip`, the ingress IP: the controller's dedicated IP, or else
  the address of the control-plane node the operator chooses;
- `status.ingress.domain`, the ingress domain: the one that the admin chose in
  `spec.ingress.domain` (from k4all v2.8.6), or else `<ingress IP>.nip.io`.

It also publishes `status.ingress.className`, k4all's IngressClass.

A console names a default route `<name>.<ingress domain>` and never builds a
nip.io host itself. The dashboard is `dashboard.<ingress domain>`, computed
by the same code. So a domain of the admin's (gpillon/k4all-operator#131)
changes only what the operator publishes, and no console.

The two fields each have one owner. The operator observes the IP. The domain is
the admin's, and is derived from the IP when they chose none. The DNS record
behind a chosen domain belongs to the admin's DNS, which k4all does not control:
it neither makes the record nor checks it.

## Considered options

- One `address` field. Rejected: an IP and a DNS name are different facts,
  and a name chosen by the admin must not hide the IP.
- Each console builds `<name>.<ingress IP>.nip.io` itself. Rejected: every
  console would have to change when the admin can choose a domain, and they
  could disagree with the dashboard.
- The Kubernetes API endpoint name (`spec.cluster.customApiEndPoint`,
  `apiEndPointUseHostName`) as the domain. Rejected: kubeadm writes it into
  certificates and kubeconfigs at init, it may point at the control-plane VIP
  rather than the ingress IP, and it is one name, not a wildcard domain.
- The bootstrap node's FQDN as the domain. Rejected: it resolves only where
  the admin made a record for it, and nip.io always resolves.
  `dashboard.<FQDN>` stays as an extra route of the dashboard. From k4all v2.8.6
  the operator writes it, before that a timer on the node.

## Consequences

- `status.ingress.ip`, `status.ingress.domain` and `status.ingress.className`
  are a contract with the consoles, which ship on their own release cycle.
- Until the operator publishes them, a console falls back to the
  `k4all.magesgate.com/dashboard-host` annotation of Headlamp's Ingress, and
  the domain is that host without `dashboard.`.
- Routes made under an older domain stay as they are: they belong to the
  admin. A console warns about the stale host.
