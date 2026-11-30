# Networking

## The API server's endpoint

The cluster's API endpoint, kubeadm's `controlPlaneEndpoint`, is the address
that every kubeconfig, kube-proxy, Cilium's agents and the join command
name. The bootstrap node sets it at its first boot, from `spec.cluster` of
`/etc/k4all-config.yaml` (the installer's K4All screen, or the kickstart),
in this order:

| Setting | Endpoint |
|---|---|
| `ha.type: kubevip` or `keepalived` | the VIP, `ha.apiControlEndpoint` |
| `customApiEndPoint` (`--custom-api-endpoint`) | that name or address |
| `apiEndPointUseHostName: true` (`--api-hostname=true`) | the bootstrap node's name, `hostname -f` |
| `apiEndPointUseHostName: short` (the installer's *Use short hostname*) | `hostname` |
| none of these (the default) | none: the bootstrap node's address |

The endpoint goes into the API server's certificates and every kubeconfig
at the installation, so it does not change later.

### A name must resolve on every node

kube-proxy, Cilium's agents, and kubeadm and the kubelet on the other nodes
look the name up as the cluster's pods do: in the node's `/etc/hosts`, then
at the network's DNS servers, the ones in kubelet's resolv.conf
(`/run/systemd/resolve/resolv.conf`). The name must resolve there on every
node, to the bootstrap node's address (or to the VIP, or to a load balancer
in front of the control planes).

The node's own resolver does not tell. On the bootstrap node,
systemd-resolved and nss-myhostname answer the node's own name with its
addresses whatever the DNS has, so `getent hosts $(hostname -f)` there
always works. When the DNS does not have the name, kube-proxy cannot reach
the API server, the `kubernetes` Service gets no rule, and the k4all-operator
cannot start the components.

With `apiEndPointUseHostName` the name is the one k4all gives the bootstrap
node at its first boot: `kube-bootstrap-<5 characters>`, plus the DNS domain
the network gives by DHCP. It cannot be in a DNS before the install. It
resolves only through a DNS that registers the names of DHCP clients, or
through `/etc/hosts`. If your DNS does not do that, keep the default (the
node's address), or set a `customApiEndPoint` that you add to the DNS. The
installer says so when you choose the node's name.

### The first boot checks it (from v2.7.2)

- **On the bootstrap node, before kubeadm init**, `k4all-upgrade
  check-endpoint` looks the endpoint up as the pods do. The node's own name
  must resolve to one of the node's own addresses (not CRI-O's bridge, not
  loopback). Another name may resolve to any address.
- **On the other nodes, before kubeadm join**, `join_cluster.sh` checks the
  join command's endpoint: it must resolve, and the API server must answer on
  its port at one of the addresses.
- An address needs no check.

When the check fails, the first boot stops at that step, with the error in
these places:
- the journal of the step: `journalctl -u fck8s-k8s-setup-init` on the
  bootstrap node, `journalctl -u fck8s-auto-join` on the other nodes;
- `k4all-upgrade status`, as `Install:   STOPPED: …`;
- SSH logins (the motd), and the console above the login prompt.

The error names the endpoint, says where it was looked up and what that
said, and says what to do. k4all checks again by itself: the bootstrap node
waits a minute, then systemd starts the step again 30 seconds later, and the
automatic join tries again at each retry. The first boot goes on once the
name resolves, with nothing left to restart. A join you run by hand is not
run again: run it again once the name resolves. Its error stays in
`status`, the motd and the console until then.

### What to do

- **Add the name to the network's DNS**, with the bootstrap node's address
  (or the VIP).
- **Or add it to `/etc/hosts` on every node**, the bootstrap node included,
  before each node joins:

  ```bash
  echo "<the bootstrap node's address> <the name>" | sudo tee -a /etc/hosts
  ```

  A pod in the host's network copies `/etc/hosts` when it starts.
- **Or turn the option off**, on the bootstrap node before kubeadm init.
  The endpoint is then the node's address:

  ```bash
  sudo yq -i '.spec.cluster.apiEndPointUseHostName = false' /etc/k4all-config.yaml
  sudo yq -i 'del(select(.kind == "ClusterConfiguration").controlPlaneEndpoint)' /etc/k8s-config.yaml
  ```

A cluster that already runs with a name as its endpoint is not checked
again at an upgrade. A node that joins it later checks the name before its
join.
