# Node settings

For who runs a cluster: how to set max pods, the CPU manager, hugepages and the IOMMU, what that does to the
nodes, and what to do when it does not go on.

The settings are in the ClusterConfig, in `spec.nodes`, and are the same for every node. There is no setting for
one node only. The k4all addon has them on its page
[Node settings](headlamp-plugin.md#node-settings) (`/k4all/settings/nodes`), and the installer takes them in the
body of its `%addon` section. A node on a release older than v2.7.0 does not get them.

```yaml
spec:
  nodes:
    kubelet:
      maxPods: 250                      # 10 to 1000
      cpuManagerPolicy: static          # none | static
      reservedSystemCPUs: "0-1"         # required with static
      topologyManagerPolicy: single-numa-node   # none | best-effort | restricted | single-numa-node
      topologyManagerScope: container   # container | pod
    hugepages:
      "1Gi": 4                          # pages per node; 0: none
      "2Mi": 0
    iommu: true                         # intel_iommu=on or amd_iommu=on, and iommu=pt
    rollout:
      paused: false                     # true: stop before the next node
```

A change goes to one node at a time, by itself. What a node does depends on its heaviest change:

| Setting | What each node does | Class |
|---|---|---|
| `kubelet.maxPods` | kubelet restarts. No drain, the pods keep running, [as long as they fit](#settings-that-leave-too-little-room) | `restart` |
| `kubelet.cpuManagerPolicy`, `reservedSystemCPUs`, `topologyManagerPolicy`, `topologyManagerScope` | it is drained, then kubelet restarts | `drain-restart` |
| `hugepages`, `iommu` | it is drained, then it reboots with the new kernel arguments | `drain-reboot` |

**On a cluster of one node nothing can move.** For a change that drains, the node is only cordoned. Hugepages and the
IOMMU reboot it, and its workloads stop for that time. The CPU and topology settings restart kubelet alone: the pods
keep running, [as long as they fit](#settings-that-leave-too-little-room).

## A field that you leave out

A field that is not in `spec.nodes` is not k4all's. k4all writes nothing for it, and leaves what kubeadm or you set.

When you clear a field, k4all undoes what it wrote for it, and only that:

- a kubelet field gets back the value that `kube-system/kubelet-config` had before k4all first wrote it, or goes, if
  there was none;
- the kernel arguments that k4all added are removed. One that you set by hand is never touched.

Clearing is a change like any other, with the same drains and reboots.

A new cluster has `maxPods: 250` in its ClusterConfig. In an older one the field can be missing. Then the limit is
what `kubelet-config` has: 250 in a cluster installed from v2.6.5, kubelet's default of 110 before that. To raise it,
set `maxPods`.

## Dedicated CPUs for VMs

A VM with dedicated CPUs (`dedicatedCpuPlacement: true`) needs two things: `cpuManagerPolicy: static`, and KubeVirt's
feature gate `CPUManager`, which is off by default. Without the gate no node gets the label
`kubevirt.io/cpumanager=true`, and the VM stays `ErrorUnschedulable` ("didn't match Pod's node affinity/selector").

Turn the gate on in one of two ways:

- in the addon, on the Virtualization page, under KubeVirt feature gates
  (`/k4all/settings/virtualization#feature-gates`). With Virtualization on, the Node settings page says
  so when the static policy is set and the gate is off;
- in the ClusterConfig:

  ```yaml
  spec:
    features:
      virt:
        kubevirt:
          featureGates: [CPUManager]
  ```

The nodes have the label within about a minute, and the VM then starts, pinned. Neither KubeVirt nor a running VM
restarts. KubeVirt picks the node by itself. In a `nodeSelector` or an affinity of your own, use
`kubevirt.io/cpumanager: "true"`. A label `cpumanager` without the prefix can be on older nodes: from v2.8.0
nothing keeps it up to date.

## The rollout

The operator takes the workers first, then the control planes, then the bootstrap node, and the node that it runs on
last of all. For each node it:

1. checks what the drain would do, and can hold the node before it is cordoned: see
   [What holds a node](#what-holds-a-node);
2. cordons and drains the node, with the drain of an upgrade. Its settings are `spec.drain` of the ClusterUpgrade
   `k4all`: by default 30 minutes for the drain and 10 minutes to settle. The class `restart` needs neither;
3. gives the node its settings. The node restarts kubelet or reboots, and says when kubelet is Ready with them;
4. uncordons the node when it is Ready. A node that you had cordoned yourself stays cordoned;
5. waits for the PodDisruptionBudgets to have their healthy pods back, at most the settle time, and goes on.

No node starts while any node of the cluster is not Ready. A node that is gone for good holds the rollout until you
delete it from the cluster.

- **To stop it**, set `spec.nodes.rollout.paused: true`, or use **Pause** in the addon. The node in progress finishes.
- **A new change while a node drains** goes to that node at once. When you take the change back, or what is left needs no
  drain, the node is uncordoned without it. A node that restarts or reboots already ends its step first.
- **A node on a release older than v2.7.0** is skipped, with a message, and gets the settings after its upgrade.
- **A node that joins later** gets its step too. The kubelet settings it has from kubeadm already.
- **An upgrade and the rollout never run together.** The rollout starts no node while a ClusterUpgrade is Progressing or
  Paused, while a hop runs on a node, also one started by hand, or while a cluster patch is synced. A node in its step
  finishes.

### What is refused

The API server refuses a value that is wrong in itself when you save it: another word for a policy, `maxPods` outside of
10 to 1000, `static` without `reservedSystemCPUs`, a page size other than `1Gi` and `2Mi`.

The operator checks the rest before it writes anything, and names the node that the settings do not fit:

- the reserved CPUs must exist on every node, and leave a CPU for its pods;
- the hugepages may take at most 80 % of the memory of the smallest node. The addon warns above 50 %;
- `maxPods` must fit the pod CIDR of each node. With Cilium's /24 that is 250. Calico has no such limit.

A node refuses kernel arguments that clash with yours: hugepages that you set by hand, or another value for the
IOMMU. Remove yours (`sudo rpm-ostree kargs --delete=...`), or leave the setting out. It also refuses the IOMMU on a
CPU that is neither Intel's nor AMD's, and a reboot while another deployment is staged. The rollout waits at this node:
see [`NodeRefused`](#when-it-does-not-go-on).

### Settings that leave too little room

**From v2.8.4 the operator refuses settings that the running pods do not fit.** No node changes then. The condition
`NodeSettingsRollout` has the reason `Invalid`, and its message says which setting it is, on which node, and which value
fits:

- `maxPods` has to be at least 10 more than the pods of each node, because an update starts new pods beside the old ones.
  The same holds when you clear the field, and the value before was lower.
- The CPUs that `reservedSystemCPUs` leaves, and the memory that hugepages leave, have to be enough for what the pods
  request. On a cluster of one node all its pods count. On a larger one the node is drained first, so only its static and
  DaemonSet pods count.

A node that has the settings already is not checked.

**Up to v2.8.3 nothing checks this.** When kubelet starts again, it stops the pods that do not fit any more, with the
reason `OutOfpods` or `OutOfcpu`. A pod of a Deployment gets a new one, which waits for room. A pod without a controller
is gone. Look before you save:

- **`maxPods`, on a cluster of any size:** keep it well above the number of pods on the fullest node. An update starts new
  pods beside the old ones. The same holds when you clear the field, and the value before was lower.

  ```bash
  kubectl get pods -A --field-selector=status.phase=Running --no-headers -o custom-columns=NODE:.spec.nodeName | sort | uniq -c
  ```

- **`reservedSystemCPUs`, on a cluster of one node:** the CPUs that are not reserved must be enough for all that the pods
  ask for. `kubectl describe node` has the sum, under "Allocated resources", in the line `cpu`.

With a `maxPods` that is too low, the k4all-operator can be one of the pods that stop, and then a correction in the
ClusterConfig does nothing. Correct it there all the same. Then do this on a node that takes ordinary pods, so that the
operator can start there:

```bash
sudo sed -i 's/^maxPods: .*/maxPods: 250/' /var/lib/kubelet/config.yaml   # your own value
sudo systemctl restart kubelet
```

The operator then brings the right value to every node.

## What holds a node

Before a node drains, the operator makes the same check as before a hop, from v2.7.2 on, with the same fixes in the same
modes (`spec.upgrades.remediations`): see [The checks before an upgrade](upgrade-checks.md). A change of
`maxPods` alone drains nothing and is not checked, and neither is a single node.

Every finding that blocks holds the node before its cordon. A finding that only disrupts never waits: the rollout has no
`confirmDisruptions`. While a node drains, an eviction that is refused becomes a blocker too (`EvictionRefused`).

You answer in the addon, with **Apply fix** and **Accept** on the Node settings page, or in
`spec.nodes.rollout.approvals`. An answer counts at once, also while the node drains. It belongs to the settings that it
was given for, not to a release:

```yaml
spec:
  nodes:
    rollout:
      approvals:
        - remediation: pdb-scale-up
          target: {group: apps, kind: Deployment, namespace: shop, name: api}
          decision: Apply                   # Apply (also when left out) or Accept
          settingsHash: 3f9c0a1b2c3d4e5f    # status.nodes.settingsHash
          # node: worker-2                  # only this node's drain; left out: every node.
          #                                   An Accept of ceph-wait-health needs it
```

An approval for another `settingsHash` is ignored, so it never carries over to the next change of `spec.nodes`. Writing
approvals does not change the hash. The installer refuses approvals in a kickstart.

**What a fix changed is put back** once the node has the settings, is Ready and is out of its step. The next node waits
for that. The changes made for a node that is not in its step come back at once when the rollout is paused, waits for
an upgrade or has settings that do not fit, when `spec.nodes` changes, and when the node is gone.

**When a fix fails, or cannot be put back:**

- a fix that could not be applied holds its node (`RemediationFailed`), until an Accept, or an approval of another fix of
  the same finding, or until you have repaired the cause yourself. From v2.8.6 you can also have it applied again: with
  **Try again** in the addon, or with the annotation `k4all.magesgate.com/retry=now` on the ClusterConfig;
- a put-back that failed holds the rollout (`RestoreFailed`). Fix the cause: the operator tries again by itself. The
  rollout has no "Put back now".

An upgrade and the rollout also wait for each other's changes to be put back. The message of the one that waits names the
change, and says what to do.

**No node starts while a change of the node network is in work** (from v2.8.4), on that node or on another one: the reason
is `NetworkChangeInWork`, and the message names the NetworkBridge or the ClusterNetwork. The rollout goes on when the
change is over, or confirmed. A change that failed holds nothing, unless it still waits to be confirmed or is being
undone. A Cilium agent that k4all restarts after such a change holds the rollout too, for 5 minutes at most.

## When it does not go on

```bash
kubectl get clusterconfig -o jsonpath='{.items[0].status.nodes}' | jq
```

- `settingsHash`: the settings that every node must have;
- `rollout.phase`: `Idle` (every node has them), `Rolling`, `Paused` or `Blocked`, with `currentNode` and `message`;
- `perNode`: for each node its `appliedHash`, its `phase` (`Done`, `Pending`, `Draining`, `Applying`, `Skipped`), a
  `message` and its `blockers`;
- `remediations`: what the fixes changed. The hop is `nodes-<settingsHash>`.

What holds a node, and each change of a fix, is also an Event on the ClusterConfig and on the object.

The condition `NodeSettingsRollout` is True (`RolledOut`) once every node has the settings. Otherwise its reason says
why not:

| Reason | What it means, and what to do |
|---|---|
| `Rolling` | it goes on, or waits for a node to be Ready or for a budget. The message says which. **A node that never gets Ready holds it here** |
| `Paused` | `spec.nodes.rollout.paused` is true |
| `Invalid` | the settings do not fit a node: change them |
| `UpgradeInProgress` | an upgrade runs, or has a change to put back. The rollout goes on after it |
| `NetworkChangeInWork` (from v2.8.4) | a change of the node network is in work, or waits to be confirmed. The rollout goes on after it. The message names the object |
| `NodeRefused` | a node refuses the settings, or could not apply them. If it was drained, it stays cordoned. The message says why. Remove the cause: the node tries again within a minute. One that booted without the kernel arguments [tries once more at most](#bootc-rollback-after-a-change-of-the-kernel-arguments). Or change the settings: the operator then lets the node go |
| `NodeRolledBack` | a node counts as having the settings, but runs without their kernel arguments, [as after `bootc rollback`](#bootc-rollback-after-a-change-of-the-kernel-arguments). It waits for you |
| `DrainBlocked` | a finding that blocks has no fix that you can approve, or a fix failed. `perNode[].blockers` names it: [a budget](upgrade-drains.md#drains-that-never-end), [a pod that declares no controller](upgrade-drains.md#pods-that-declare-no-controller), a VM that must move live and cannot, or Ceph that is not healthy, which holds every node. Repair the cause, or let the node go on with an Accept, where the finding offers one |
| `WaitingForApproval` | a fix waits for your answer in `spec.nodes.rollout.approvals` |
| `Remediating` | a fix is applied before the drain |
| `DrainTimeout` | the drain took longer than its timeout. The node stays cordoned and the drain goes on: let the pods go, or set `spec.drain.continueOnTimeout` of the ClusterUpgrade `k4all` |
| `Restoring` | what a fix changed is put back |
| `RestoreFailed` | that failed: fix the cause |
| `NodesSkipped` | the nodes that are left run a release older than v2.7.0: upgrade them |
| `KubeletConfigMissing`, `KubeletConfigUnreadable` | the ConfigMap `kube-system/kubelet-config` is not there, or cannot be read |

On the node:

```bash
kubectl get node <name> -o jsonpath='{.metadata.annotations}' | jq   # what it was asked for, and its message
sudo cat /etc/k4all/node-settings.json                               # kargs: what k4all added on this node
sudo rpm-ostree kargs                                                # the kernel arguments of the next boot
```

## `bootc rollback` after a change of the kernel arguments

Kernel arguments belong to the deployment of the operating system. A new kernel argument makes a new deployment of the
same release. So `bootc rollback` boots the **same release** with the previous kernel arguments, and the release before
it cannot be reached by a rollback any more. The next hop keeps the kernel arguments.

On a node that has had no hop since its installation, `bootc rollback` prints `Next boot: rollback deployment` and then
ends with the error `Updating storage root mtime`. The rollback is set all the same: reboot the node. Do not run the
command a second time, that takes the rollback back.

**From v2.8.6 the node says so.** After each boot the agent compares the kernel arguments that run with the ones of the
settings that count as applied. When one is missing, or one that k4all added is left over, it writes it into
`node-settings-message` and changes nothing: no argument, no reboot. The k4all-operator, from v0.9.0, then shows the node
as `Pending` with that message, and the rollout is `Blocked` with the reason `NodeRolledBack`. No other node gets
the settings meanwhile. The same is said of a node that was booted into the other deployment from the boot menu, or
installed again under its old name.

k4all does not put the arguments back by itself, because they can be the reason for the rollback. You choose:

- **Give the node its settings again.** The rollout then takes it like any other node, one at a time, with its drain and
  its reboot. In the addon: **Try again** on the page Node settings. Or:

  ```bash
  kubectl annotate clusterconfig k4all-cluster-config k4all.magesgate.com/retry=now
  ```

- **Change `spec.nodes`**, for example to take the setting out. That goes to every node. The node that was rolled back is
  drained and rebooted for any change, also for `maxPods` alone, and gets **all** of the settings: the arguments come
  back when they are still in `spec.nodes`.
- **Boot the other deployment again**: drain the node, run `sudo bootc rollback` once more, and reboot. The message
  goes by itself. This works only while the node got no new deployment since.

**When the new arguments do not boot**, choose the entry before in the boot menu. The node comes up drained, and refuses
the settings: `NodeRefused`, "booted without them". The agent does not try them again, also not after a
`bootc rollback` and more reboots. Change `spec.nodes`, and the operator lets the node go. When the new deployment was
not made at all, for example after a power loss, the agent tries once more after the next boot, and then stops too.

A rollback to the release before, after a hop, is another thing: the arguments are the same in both deployments, and
nothing is said here.

With a node before v2.8.6 or an operator before v0.9.0, the node still counts as `Done` after a rollback. A later change
that needs no drain, such as `maxPods`, then stops at this node with `NodeRefused` when it lacks an argument: boot the
other deployment again first. A node before v2.8.6 can also refuse with "set by hand" what k4all set. Remove the arguments
that the message names, with `sudo rpm-ostree kargs --delete=...` on the node: it does the rest at its next look.

## How the operator and a node talk

Through annotations on the Node, as for upgrades. Why that way:
[ADR-0011](adr/0011-node-settings-roll-out-through-node-annotations.md).

| Annotation (`k4all.magesgate.com/…`) | Written by | Meaning |
|---|---|---|
| `node-settings-target` | operator | hash of the settings that the node must apply, written once it is drained |
| `node-settings-applied` | node | hash of the settings that it applied, once kubelet is Ready with them. `unknown`, from the operator: a node that was rolled back gets its settings again |
| `node-settings-message` | node | why it waits (`waiting: …`) or refuses the settings (any other text). `waiting: other kernel arguments than its settings: …` next to a target that is applied: the node was rolled back |
| `node-settings-step` | operator | the node is in its step, from the cordon to the uncordon (JSON) |
| `draining` (a label) | operator | from the cordon to the uncordon, as in an upgrade |

The settings themselves are in the ConfigMap `kube-system/kubelet-config`, which is kubeadm's KubeletConfiguration for
every node. The operator writes its fields there, and the rest in its annotation `k4all.magesgate.com/node-settings`:
the hash, the hugepages and the IOMMU, and what each field had before. A field of k4all's that somebody changes there
gets k4all's value back within ten minutes, but not during an upgrade.

On the node, `k4all-upgrade agent` looks every minute. When the target is not what it applied, it:

1. waits while a hop runs on the node;
2. runs `kubeadm upgrade node phase kubelet-config`, which writes `/var/lib/kubelet/config.yaml`;
3. sets and removes its kernel arguments;
4. when the CPU manager or the reserved CPUs change, stops kubelet and removes `/var/lib/kubelet/cpu_manager_state` and
   `memory_manager_state`;
5. restarts kubelet, or stops the pods and reboots;
6. writes `node-settings-applied` when kubelet is Ready.

It changes nothing that needs a drain on a node that is not cordoned. A Kubernetes hop writes the kubelet's
configuration from the same ConfigMap: when that brings new CPU manager settings, the hop removes the two state files
too, before its reboot.
