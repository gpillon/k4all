# The drain of the only control plane moves what another node can take, and leaves the rest

With one control plane, the cluster has no API while that node is away. The pods on the other
nodes run on, and nothing starts anywhere. A pod that only this node can run, because of its
volume, its node selector or the taints of the others, starts again when the node is back,
whatever the drain did with it. A drain that evicts it only makes it be away for longer: for
the whole drain, and not for the reboot alone.

It can also do harm. What the other nodes need to reach the API server may be one of those
pods: the cluster's DNS, or a pod that connects the nodes. When it is evicted, the other nodes
are lost while the drain still runs. A budget that counts pods on them can then never be met,
and the node stays cordoned and half empty until the drain's timeout.

So, for the node that is the only control plane of a cluster with several nodes:

- **The operator evicts only the pods that at least one other node can take.** It asks what
  the scheduler asks: required node affinity and node selector, taints, the node affinity of
  the pod's volumes, host ports, required affinity and anti-affinity between pods, and spread
  constraints with `DoNotSchedule`. A cordoned node takes nothing. The rest runs until the
  reboot and comes back with the node.
- **It looks again at each step of the drain.** A pod whose last other node goes away stays
  from then on.
- **How full a node is does not count.** The requests of the others change every minute, and
  a full node takes a pod when another ends or gives way. The check before the drain says when
  there is no room. A pod that asks for more than a node has in all, or for a device that it
  does not have, does not fit there.
- **One Ready pod of the cluster's DNS stays**, also when another node could take it. It is
  found by the label that kubeadm gives it, `k8s-app=kube-dns` in `kube-system`.
- **A node that is not Ready for two minutes takes nothing.** With every other node lost, all
  that is left stays, the drain is over, and the hop is asked for.
- **The operator's own pod stays.** Without the API it can do nothing on another node.
- **Only a pod that is evicted asks its budget. What stays is asked about before the cordon.**
  When a budget allows fewer pods away than stay, the node waits for an answer, with the same
  findings and the same fixes as before. An answer that somebody gave already counts.
- **The rule knows no product.** It reads fields of Kubernetes and nothing else, so nobody has
  to tell k4all which pods a cluster needs.

A single node is not drained, as before. Where there are several control planes, each of them
is drained whole, and so is every worker. There the API answers during the reboot. A pod that waits
starts as soon as a node can take it, and a budget keeps its meaning. To leave the pods that fit
nowhere else would be good there as well, since they would be down for the reboot alone. It
is less needed, because no node loses the API by it, and a node that is drained to be
replaced has to be empty. The rule asks in one place for which nodes it holds, so it can be
widened.

## Considered options

- The full drain, and the reboot after some minutes whatever is left. Rejected: the pods that
  fit nowhere else are still away for the whole drain, and what connects the nodes still goes
  first. The time limit ends the harm and does not prevent it.
- No drain, as on a single node. Rejected: pods that can run on another node would be down for
  the reboot, and their budgets would not be asked.
- Only a DNS pod that always stays on the control plane. Rejected as the whole answer: DNS is
  one of the things that the other nodes can need. It is a part of the rule.
- A list of what stays, written by who runs the cluster. Rejected: one learns what is missing
  in the list when an upgrade stops.
- Requests of CPU and memory as a reason to stay. Rejected: on a cluster that is nearly full
  most pods would stay, and the same drain would do something else a minute later.
- A budget of pods that stay as a warning that holds nothing. Rejected: somebody wrote that
  budget so that the pod is not stopped without a question, and the reboot stops it. One
  answer per upgrade is little.
- An ordered shutdown by kubelet (`shutdownGracePeriod`). Not needed for the reboots of k4all:
  `k4all-upgrade` stops kubelet, and then each pod with the pod's own time, before it reboots.
  It would help only with a reboot by somebody else.

## Consequences

- A pod that stays gets the time that it asks for, up to `podStopMaxSeconds`, and its `preStop`
  hook does not run. Its network goes before its containers get the signal to stop: a database
  ends cleanly, but one that has to reach another pod while it stops cannot. More pods stop
  at the reboot than after a full drain, so the reboot can begin later.
- A pod without a controller stays without a question when kubelet starts it again
  (`restartPolicy: Always`). Any other holds the node, as in every drain.
- A cluster whose DNS pods are all on other nodes has none to keep. The check says so
  (`DNSElsewhere`), and nothing moves one back.
- The rollout of the node settings drains by the same rule. After a restart of kubelet alone
  the pods that stay run on, so they count when the settings are checked for room.
- `k4all-upgrade run` from the command line still drains the only control plane whole, with
  `kubectl drain`. The rule is in the operator, which can change without an OS image.
- The operator that is there before a hop drains for it. So the first hop that uses the rule
  is the one after the hop that brings it.
