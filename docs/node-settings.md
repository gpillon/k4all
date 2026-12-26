# Node settings

## Node settings (from v2.7.0)

From k4all v2.7.0 (k4all-operator v0.6.0) the ClusterConfig sets node
settings for every node in `spec.nodes` (#60). The k4all addon writes them on
its Nodes page (`/k4all/settings/nodes`).

```yaml
spec:
  nodes:
    kubelet:
      maxPods: 250
      cpuManagerPolicy: static          # none | static
      reservedSystemCPUs: "0-1"         # required with static
      topologyManagerPolicy: single-numa-node
      topologyManagerScope: container   # container | pod
    hugepages:
      "1Gi": 4                          # pages per node; 0 or absent: none
      "2Mi": 0
    iommu: true                         # intel_iommu=on / amd_iommu=on, iommu=pt
    rollout:
      paused: false                     # stop before the next node
```

A field left out is not k4all's. k4all writes nothing for it and leaves what
kubeadm or the admin set. A cluster that moves to v2.7.0 changes nothing until
someone sets a field. Clearing a field undoes what k4all had written for it,
and only that. A kubelet field gets back the value `kubelet-config` had
before k4all first wrote it: a cluster's maxPods goes back to the 250 kubeadm
gave it, not to the kubelet's default of 110. A field that was not there
before goes again. The kernel arguments k4all added are removed. Putting a
value back is a rollout like any other, with the action class of what
changes back.

| Setting | Where k4all writes it | What the node does (action class) |
|---|---|---|
| `kubelet.maxPods` | `kube-system/kubelet-config` | `restart`: kubelet restarts; no drain |
| `kubelet.cpuManagerPolicy`, `reservedSystemCPUs`, `topologyManagerPolicy`, `topologyManagerScope` | `kube-system/kubelet-config` | `drain-restart`: drained; the CPU and memory manager state files are removed; kubelet restarts |
| `hugepages`, `iommu` | kernel arguments (`rpm-ostree kargs`) | `drain-reboot`: drained, then reboots |

`kube-system/kubelet-config` is kubeadm's KubeletConfiguration for every
node. Nodes that join later get it, and `kubeadm upgrade` keeps it. A node
does what its heaviest change needs. Only maxPods changes: a restart. Hugepages
change too: a drain and a reboot.

### Dedicated CPUs for VMs

`cpuManagerPolicy: static` is not enough for a VM with dedicated CPUs
(`dedicatedCpuPlacement: true`). Such a VM also needs KubeVirt's
`CPUManager` feature gate (#111). On KubeVirt 1.9 (k4all v2.7.x) and 1.10
(v2.8.0) that gate is Alpha and off by default. Without it, virt-handler never
labels the nodes `kubevirt.io/cpumanager=true`, and the VM stays
`ErrorUnschedulable` ("didn't match Pod's node affinity/selector").

Turn the gate on in one of two ways:

- in the addon's Virtualization page, under KubeVirt feature gates
  (`/k4all/settings/virtualization#feature-gates`). From v2.7.1 the Node
  settings page says so when the static policy is set and the gate is off;
- or in the ClusterConfig:

  ```yaml
  spec:
    features:
      virt:
        kubevirt:
          featureGates: [CPUManager]
  ```

virt-handler labels the nodes within about a minute, and the VM then
schedules, pinned. KubeVirt picks the node by that label on its own. Up to
KubeVirt 1.9 the nodes also had a label `cpumanager` without the prefix. From
1.10 (v2.8.0) nothing writes it: nodes that had it keep its last value, new
nodes never get it. In a `nodeSelector` or an affinity of your own, use
`kubevirt.io/cpumanager: "true"`.

Turning the gate on restarts neither KubeVirt's infra nor running VMs.

### The rollout

The operator takes one node at a time: the workers, then the control planes,
then the bootstrap node, and the node that runs the operator last. It talks
to each node through annotations on its Node, as for upgrades
([ADR-0011](adr/0011-node-settings-roll-out-through-node-annotations.md)).

| Annotation (`k4all.magesgate.com/…`) | Written by | Meaning |
|---|---|---|
| `node-settings-target` | operator | settings hash the node must apply, written once it is drained |
| `node-settings-applied` | node | settings hash the node applied, once kubelet is Ready with it |
| `node-settings-message` | node | why the node waits (`waiting: …`) or refuses the settings (any other text); removed with `applied` |
| `node-settings-step` | operator | the node is in its step, from the cordon to the uncordon (JSON: hash, action class, who cordoned it, the drain's start) |
| `draining` (a label) | operator | from the cordon to the uncordon, as in an upgrade |

On `kube-system/kubelet-config` the operator keeps the annotation
`k4all.magesgate.com/node-settings`. It is JSON with the settings hash, the
kubelet fields k4all wrote, what each of them had before k4all first wrote
it, the hugepages and IOMMU, and the settings of older hashes some node still
has. The nodes read the kernel arguments from there.

For each node, the operator:

1. writes the settings into `kubelet-config`, the first time for these
   settings;
2. cordons and drains the node, with the drain of a ClusterUpgrade and its
   `spec.drain` (timeout, PDB settle time, `continueOnTimeout`). A single node
   is cordoned only: its workloads stop for the reboot. A `restart` needs no
   drain, so the node is not cordoned. A node whose drain could never end
   (a budget that allows no disruption) is not cordoned, as in an upgrade;
3. writes `node-settings-target`;
4. waits for `node-settings-applied` to name the target and the node to be
   Ready, then uncordons the node;
5. waits for the PodDisruptionBudgets to have their healthy pods back, at most
   the settle time, and goes on with the next node.

On the node, `k4all-upgrade agent` (every minute) sees a target other than
`applied`:

- While an upgrade hop runs on the node, it waits and says so in the message.
- It checks that `kubelet-config` carries that settings hash.
- It refuses, with a message, kernel arguments set by hand that would clash
  (hand-set hugepages, or another IOMMU value), and a CPU manager or kernel
  argument change on a node that is not cordoned.
- It runs `kubeadm upgrade node phase kubelet-config`, which writes
  `/var/lib/kubelet/config.yaml` from `kubelet-config`.
- When the CPU manager policy or the reserved CPUs change, it stops kubelet
  and removes `/var/lib/kubelet/cpu_manager_state` and
  `memory_manager_state`.
- It sets or removes only the kernel arguments it added itself. It keeps
  their list in `/etc/k4all/node-settings.json`, and a kernel argument set by
  hand is never touched.
- It restarts kubelet, or reboots when the kernel arguments changed, the same
  way a hop does: kubelet and the pods are stopped first.
- Once kubelet is Ready, it writes `node-settings-applied`.

`spec.nodes.rollout.paused: true` stops the rollout before the next node; the
node in progress finishes. Settings changed while a node drains go to that
node at once. A node that refuses the settings holds the rollout until the
cause is fixed or the settings change.

The rollout does not start a node while a ClusterUpgrade is Progressing or
Paused, or while a node runs a hop (also one started by hand). It does not
write `kubelet-config` then either. A node in its step finishes.

Nodes on a release older than v2.7.0 have no agent for the settings. They
are skipped, with a message, and get them after their upgrade. A
Kubernetes hop's kubeadm also writes `config.yaml` from `kubelet-config`.
So a node the rollout has not reached yet (paused, or older) can get new CPU
manager settings without their reset. From v2.7.0 the hop then removes the
two state files before its reboot, when kubelet and every pod are stopped.

### Status and validation

`status.nodes` of the ClusterConfig shows the rollout:

- `settingsHash`: the settings every node must have;
- `rollout.phase`: `Idle` (every node has them), `Rolling`, `Paused` or
  `Blocked`, with `currentNode` and `message`;
- `perNode`: each node's `appliedHash`, `phase` (`Done`, `Pending`,
  `Draining`, `Applying`, `Skipped`) and `message`.

The condition `NodeSettingsRollout` is True once every node has the settings.
Otherwise it is False, and its reason says why:

| Reason | Meaning |
|---|---|
| `Rolling` | the rollout is moving |
| `Paused` | `spec.nodes.rollout.paused` |
| `Invalid` | the settings do not fit a node |
| `UpgradeInProgress` | a ClusterUpgrade or a hop runs, or (v2.7.2) a ClusterUpgrade still has a change to put back (see [the rollout and a ClusterUpgrade](#the-node-settings-rollout)) |
| `NodeRefused` | a node's agent refuses the settings |
| `DrainBlocked` | a budget that allows no disruption, or a pod that declares no controller, keeps a node's drain from ending (the message names them; see [Drains that never end](upgrades.md#drains-that-never-end) and [Pods that declare no controller](upgrades.md#pods-that-declare-no-controller)) |
| `DrainTimeout` | a drain took longer than the timeout; the node stays cordoned and the drain goes on |
| `WaitingForApproval` (v2.7.2) | a fix in mode `ask` waits for an approval in `spec.nodes.rollout.approvals` (see [Before you upgrade](#the-node-settings-rollout)) |
| `Remediating` (v2.7.2) | a fix is applied before the node's drain |
| `Restoring` (v2.7.2) | the node is done, and what k4all changed for its drain is put back |
| `RestoreFailed` (v2.7.2) | a put-back failed: fix the cause; the operator tries it again at each reconcile |
| `NodesSkipped` | the nodes left are older than v2.7.0 |
| `KubeletConfigMissing` | there is no `kube-system/kubelet-config` |

The operator refuses settings that do not fit, before it writes anything, and
names the node:

- the reserved CPUs must exist on every node and leave CPUs for its pods;
- the hugepages may take at most 80 % of the smallest node's memory (the
  addon warns from 50 %);
- maxPods must fit each node's pod CIDR. That is at most 250 with Cilium's
  /24 (`cluster-pool-ipv4-mask-size` of `cilium-config`), or each node's
  `spec.podCIDR`. Calico takes its address blocks on demand, so there is no
  limit.

To follow a rollout:

```bash
kubectl get clusterconfig -o jsonpath='{.items[0].status.nodes}'
kubectl get node <name> -o jsonpath='{.metadata.annotations}'
sudo cat /etc/k4all/node-settings.json; sudo rpm-ostree kargs
```

Kernel arguments live in the OS deployment, like
`/etc/k4all/node-settings.json`. A `bootc rollback` therefore boots the
previous deployment with the kernel arguments it had. A change of kernel
arguments (hugepages, IOMMU) makes a new deployment of the same release. So
after such a change, `bootc rollback` boots the same release with the
previous kernel arguments, and the release before it can no longer be
reached by rollback. The next hop's image keeps the kernel arguments.

## The node-settings rollout

The node-settings rollout gets the same check before each node that drains
(CPU manager, reserved CPUs, topology manager, hugepages, IOMMU; a `maxPods`
change drains nothing and is not checked, and neither is a single node),
and the same fixes with the same modes, `spec.upgrades.remediations`. Every
Blocks finding holds the node before its cordon; v2.7.1 held it only on a
budget that never allows a disruption and on pods that declare no
controller. Its blockers are in `status.nodes.perNode[].blockers` of the
ClusterConfig, its records in `status.nodes.remediations`, with the hop
`nodes-<settingsHash>`. Its approvals are its own,
`spec.nodes.rollout.approvals`, bound to the settings they were given for
instead of a release:

```yaml
spec:
  nodes:
    rollout:
      approvals:
        - remediation: pdb-scale-up
          target: {group: apps, kind: Deployment, namespace: shop, name: api}
          decision: Apply                   # Apply (also when left out) or Accept
          settingsHash: 3f9c0a1b2c3d4e5f    # status.nodes.settingsHash
          # node: worker-2                  # only this node's drain; left out: every node
```

- **An approval counts only for its `settingsHash`.** An approval for
  another hash is ignored, so it never carries over to the next change of
  `spec.nodes`. Writing approvals does not change the hash.
- **The rollout has no `confirmDisruptions`:** a Disrupts finding does not
  wait.
- **A budget that never allows a disruption** held the v2.7.1 rollout with
  `DrainBlocked`. It offers `pdb-scale-up` or `pdb-relax-for-node`, both
  `ask` by default, so the rollout now reports `WaitingForApproval`, with
  the same message as v2.7.1. With both fixes `off`, or neither offered, it
  is `DrainBlocked`.
- **Put back.** A node's fixes are put back once it reports the new
  settings, is Ready and is out of its step (k4all's cordon lifted: a node
  you cordoned yourself gets them back too). The next node waits for that.
  The records of a node not in its step come back at once when the rollout
  is paused, waits for a ClusterUpgrade, has settings that do not fit, or
  `spec.nodes` changes, and when the node is gone.
- **No retry, restore or Put back now in this release.** The rollout has
  no `retry` or `restore` annotation, and the addon no **Put back now** for
  its records. A failed put-back holds the rollout with `RestoreFailed`: fix
  the cause, and the operator tries it again at each reconcile. A fix that
  could not be applied holds its node (`RemediationFailed`) until an
  Accept.
- While a node drains, a refused eviction becomes an `EvictionRefused`
  blocker with the fixes of the node's findings, and an answer to it is
  applied at once.
- The condition `NodeSettingsRollout` gets the reasons
  `WaitingForApproval`, `Remediating`, `Restoring` and `RestoreFailed`,
  next to `DrainBlocked`. The Events go on the ClusterConfig and on the
  changed object.
- The installer refuses `nodes.rollout.approvals` in a kickstart: a new
  cluster has no rollout to answer.

**A ClusterUpgrade and the rollout never run together**, so an object
carries the records of one of them at a time. Each waits while the other
still has a change to put back, and its message names the record and says
what to do:

- **The rollout waits** (reason `UpgradeInProgress`) while a ClusterUpgrade
  record is on its object: "it has changes to put back (`<fix>` on
  `<object>` for `<node>`): it does once that node is done with its hop; if
  its restore failed (ClusterUpgrade RestoreFailed), fix the cause, then
  annotate the ClusterUpgrade with k4all.magesgate.com/retry".
- **A ClusterUpgrade starts no node** while a rollout record is on its
  object. The upgrade's message and the next node's read: "waiting for the
  node-settings rollout to put back what it changed (…): it does once that
  node has its settings; if its restore failed (NodeSettingsRollout
  RestoreFailed), fix the cause and it tries again".
