# The checks before an upgrade

For who runs a cluster and wants to know why a node is held, which fixes the operator can apply, and how to answer
with `kubectl`. The k4all addon shows and does the same on its Upgrades page: see
[Before you upgrade](headlamp-plugin.md#before-you-upgrade).

This is about upgrades that the operator drives, from k4all v2.7.2 on. The rollout of the
[node settings](node-settings.md#what-holds-a-node) makes the same check, with answers of its own. A hop that
`k4all-upgrade` drives itself reads the operator's verdict and applies no fix: see
[Drains that never end](upgrade-drains.md#drains-that-never-end).

## In short

```bash
# 1. ask for a check
kubectl annotate clusterupgrade k4all k4all.magesgate.com/check-readiness=now --overwrite
# 2. read it: in one line, then in full
kubectl get clusterupgrade k4all -o jsonpath='{.status.readiness.message}'
kubectl get clusterupgrade k4all -o jsonpath='{.status.readiness}' | jq
# 3. answer: write spec.approvals, see "Your answers"
kubectl edit clusterupgrade k4all
# 4. see what the upgrade waits for
kubectl get clusterupgrade k4all -o jsonpath='{.status.message}'
# 5. see what k4all changed, and whether it is back
kubectl get clusterupgrade k4all -o jsonpath='{.status.remediations}' | jq
```

A check takes some seconds: `checkedAt` says whether you read the new one.

You can answer before the upgrade starts, for the release that you will upgrade to, or later, while a node waits.

## When the operator looks

- every 30 minutes, while a release is available or an upgrade runs;
- before the cordon of each node, with a dry-run eviction of each of its pods;
- when you ask for it, with dry-run evictions on every node. **Check again** in the addon is the same.

A node that is held is looked at again every 30 seconds. When you have removed the cause, there is nothing to ask for.

A dry-run eviction asks the API server whether an eviction would pass, and evicts nothing. Every pod keeps running.

What it found is in `status.readiness` of the ClusterUpgrade `k4all`, new at each check. When the upgrade is over and no
other release is ahead, it is empty (from v2.8.4). A check that you ask for then has no `release`, and stays.

| Field | What it has |
|---|---|
| `checkedAt`, `release`, `hops` | when, for which release, and how many hops it is away. `hops: 0` is a [cluster patch](#a-cluster-patch-alone) |
| `dryRun` | whether evictions were tried |
| `message` | one line, such as `1 thing will stop the upgrade; 10 VMs will shut down, 7 of them until their node is back` |
| `summary` | the counts: `blocks`, `disrupts`, `info`, `vmShutdowns`, `vmsDownUntilNodeBack` |
| `cluster` | findings about the whole cluster, such as the health of Ceph |
| `nodes` | each node in the order of the upgrade, with its `findings`, and in `truncated` how many were left out |

A node lists at most 50 findings. What blocks is never left out.

## What it can find

Each finding has a `severity`, a `kind`, the `object` it is about, a `message`, and the fixes that it offers
(`remediations`).

| Severity | What it means | Kinds |
|---|---|---|
| **Blocks** | the drain cannot end, or must not start: the node is not cordoned | `PDBNeverAllows`, `PDBExhausted`, `CNPGSingleInstance`, `VMNotMigratable`, `BarePod`, `CephNotHealthy` and `NodeNotReady` (these two hold every node), `EtcdMemberAway` (from v2.8.4), `RemediationFailed`; while a node drains, `EvictionRefused` |
| **Disrupts** | something goes down for the reboot, or waits for its node | `VMShutdown`, `NodeBoundVolume`, `PinnedToNode`, `NoRoomElsewhere`, `Capacity`, `SingleNodeShortStop`, `CephBelowMinSize`, `CephNoRedundancy` |
| **Info** | it moves with at most a restart, or is good to know | `PDBSequential`, `PDBShort`, `CNPGSwitchover`, `VMLiveMigrates`, `AllReplicasHere`, `EmptyDir`, `StopsAtReboot`, `OperatorHere`, `CephHealthy`, `CephDaemonsHere`, `RookOSDBudget`, `RookMonBudget`, `RookUpdateStalls` (from v2.8.4) |

Two of them can have either of the two lower severities:

- `Capacity` disrupts when what moves does not fit on the other nodes, or may push other pods off a node there. It is
  Info when it fits, and takes more than 80 % of what is free;
- `SingleNodeShortStop` disrupts when a pod asks for more time to stop than the reboot gives it (`podStopMaxSeconds`).

With more nodes, a VM with `VMShutdown` is often one that could move live. It shuts down because it has no
`evictionStrategy`: see [VMs in an upgrade](virtualization.md#vms-in-an-upgrade). On a single node every VM shuts down,
whatever its `evictionStrategy` is. `VMShutdown` blocks for one kind of VM: one that nothing would make again (from v2.8.6), see
[A VM without a VirtualMachine](upgrade-drains.md#a-vm-without-a-virtualmachine).

`EtcdMemberAway` is only for control planes. A member of etcd is away on another node, and with this node down too etcd
would lose its quorum: the Kubernetes API would stop. Bring the member back, or accept the finding with an Accept that
names the node: one without a node counts for nothing. The check needs three control planes or more. With two, every
reboot takes the quorum.

`RookUpdateStalls` is about the update of Ceph's OSDs, not about a reboot: a pool keeps one copy, and Rook waits for
ever before it updates an OSD. See [Pools of one copy](rook.md#pools-of-one-copy).

### Ceph

No node drains while Ceph is not healthy. `HEALTH_OK` passes. `HEALTH_WARN` passes when it has only warnings that a
reboot cannot make worse:

- `RECENT_CRASH`, `RECENT_MGR_MODULE_CRASH` and `BLUESTORE_SLOW_OP_ALERT`;
- `POOL_NO_REDUNDANCY` and `TOO_FEW_OSDS`, only on a Ceph cluster that k4all created with
  `features.rook.smallCluster: Allow`.

For any other `HEALTH_WARN` you can let **one node** go on, with an Accept of `ceph-wait-health` that names the node. An
Accept without a node counts for nothing. `HEALTH_ERR`, and a Ceph that reports no health yet, cannot be accepted.

## What holds a node

| What was found | The node waits with the reason | Until |
|---|---|---|
| it blocks, and there is no fix to approve | `DrainBlocked` | the cause is gone, or you accept it. [Two findings](#your-answers) cannot be accepted |
| it blocks, and a fix in mode `ask` has no answer | `WaitingForApproval` | you apply the fix or accept |
| it is a finding of the node that disrupts, `spec.drain.confirmDisruptions` is `true`, and there is no answer | `WaitingForApproval` | you answer |
| a fix is in mode `auto`, or you approved it | `Remediating` | the fix is ready. Then the node is checked again and cordoned |

Every other finding holds nothing: the node is cordoned and drained. Without `confirmDisruptions`, which is the default, an
upgrade that nobody watches goes through everything that only disrupts.

While something holds the node, no fix is applied for it. So a VM is not stopped for a node that then waits.

While a node drains, an eviction that the API server refuses becomes a finding `EvictionRefused`, with the fixes of that
pod. Your answer applies at once, and the drain goes on until its timeout. When KubeVirt refuses the eviction of a VM
because it moves the VM live, that is no finding.

`status.message` of the ClusterUpgrade says what the upgrade waits for. When findings hold a node, they are in
`status.nodes[].blockers`, the condition `Blocked` is True, and each new one is also an Event on the ClusterUpgrade and on
its object.

### What else the next node waits for

These are no findings. `status.nodes[].blockers` is empty, `Blocked` is False, and **no answer lets the node go**. Only
`status.message` says it:

| The upgrade waits for | `status.message` has | It ends |
|---|---|---|
| a node that is not Ready, any node of the cluster | `waiting for w-0 to be Ready` | when it is Ready |
| budgets that miss healthy pods after a node is done | `waiting for PDB web/web: 1/2 healthy` | when they have them, at most `spec.drain.settleMinutes` (10) after that node |
| a hop that a node runs on its own, or a step of the node settings | `waiting for the hop … runs on its own`, `waiting for the node-settings step on …` | when that is over |
| the node settings, which put something back | `waiting for the node-settings rollout to put back what it changed` | when it is back |
| a change of the node network, or a CNI switch (from v2.8.0) | `an upgrade waits until the network change is over`, `a CNI switch is in work` | when it is over, or confirmed |
| a Cilium agent that k4all restarts after a change of the node network (from v2.8.4) | `k4all restarts the Cilium agent of node w-0` | when the agent is ready, at most 5 minutes later |
| a network change that could not be undone on a node (from v2.8.5) | `was not taken back (confirmation RevertFailed)` | when you repair the node or accept it: see [A node that cannot be taken back](headlamp-plugin.md#a-node-that-cannot-be-taken-back) |
| Ceph's daemons, which Rook replaces after a hop or a cluster patch (from v2.8.3; on a single node from v2.8.5) | `waiting for Rook` | 10 minutes after the last daemon, and at most 60 minutes after the last hop |

`spec.paused: true` also starts no node.

After the drain the node makes checks of its own, such as the space on its disks. One that fails puts the node on HOLD:
see [What a hop does](upgrade-internals.md#what-a-hop-does) and
[When an upgrade stops](upgrade-stopped.md).

## The fixes

There are three kinds. The addon has a button **Apply fix** only for the first.

- **A change**: k4all changes an object, keeps a record on it, and puts it back when the node is done.
- **An answer**: `acknowledge` changes nothing. With it the drain goes on, and what was reported happens.
- **A gate**: `ceph-wait-health` changes nothing. k4all waits for Ceph.

A finding offers its fixes in the order of this table.

| Id | For | What it does | Put back | What it costs | `auto` |
|---|---|---|---|---|---|
| `cnpg-disable-pdb` | `CNPGSingleInstance` | `spec.enablePDB: false` on the CloudNativePG Cluster, so the drain can evict the database | `enablePDB` as it was | the database is down until its pod runs again: seconds on network storage, the whole reboot on a volume of this node | yes |
| `cnpg-maintenance-window` | `CNPGSingleInstance` | `spec.nodeMaintenanceWindow: {inProgress: true, reusePVC: true}`: the pod waits for its node and its volume | `nodeMaintenanceWindow` as it was | the database is down until the node is back, on network storage too | yes |
| `cnpg-add-replica` | `CNPGSingleInstance`, unless a node selector or an affinity ties it to this node | `spec.instances: 2`, and waits up to 30 minutes for the replica on another node | `instances: 1`. The primary may stay where it went | no downtime. It needs room for a second volume, and time to copy the database | no |
| `vm-migrate-first` | `VMShutdown`, when the VM could move live, and another node has a fitting CPU and room for it. Not for a VM with the clipboard hook, or without a VirtualMachine | moves the VM live before the drain | nothing: the VM stays where it went | nothing | yes |
| `vm-stop-start` | `VMShutdown`, `VMNotMigratable`, `SingleNodeShortStop`, for a VM with `runStrategy: Always` or `RerunOnFailure`, or `running: true` | stops the VM cleanly before the drain | its run strategy: it starts again. On its own node only when a volume or a device ties it there | the VM is down for the hop | yes |
| `pdb-scale-up` | `PDBNeverAllows` of a Deployment, StatefulSet or ReplicaSet, when the budget would let a pod go with one replica more, and that one fits on another node | `spec.replicas` plus one | the count as it was | nothing | no |
| `pdb-relax-for-node` | `PDBNeverAllows` and `PDBExhausted`, for a budget without an owner that is not Rook's | sets `maxUnavailable` to the number of its pods on this node, and removes `minAvailable` | the budget as it was | the budget protects nothing during the hop | no |
| `acknowledge` | `BarePod`, `NodeBoundVolume`, `PinnedToNode`, `NoRoomElsewhere`, and each finding of a node without a fix of its own | nothing. A pod that declares no controller is then **deleted** by the drain, and nothing makes it again | nothing | what was reported | no |
| `ceph-wait-health` | `CephNotHealthy` with a `HEALTH_WARN` | nothing: it waits | nothing | nothing | no |

### What k4all does not do

- It does not delete a budget, set a flag of Ceph such as `noout`, or change the eviction strategy of a VM.
- It does not change an object when something else would undo it. `pdb-scale-up` is not there for a workload with an
  autoscaler, with Argo CD or Flux, or with a controller above it. `pdb-relax-for-node` is not there for a budget that
  has an owner, or that Rook manages.
- It does not offer `pdb-scale-up` where one more pod would not help. That is so for each budget with `maxUnavailable: 0`
  or `0%`, or with `minAvailable: 100%`.
- It does not stop a VM with `runStrategy: Manual` or `Once`, because such a VM does not start again by itself. Stop it
  before the upgrade and start it after, or accept that it shuts down.

## What runs without asking: the modes

`spec.upgrades.remediations` of the ClusterConfig sets a mode for each fix. In the addon: **Settings > Upgrades**.

```yaml
spec:
  upgrades:
    remediations:
      cnpg-maintenance-window: auto
      vm-migrate-first: auto
      pdb-relax-for-node: "off"
```

| Mode | What it does |
|---|---|
| `ask` | the fix is applied when you approve it for that object. **Every fix that you do not name is `ask`** |
| `auto` | it is applied without asking, at every hop. Only the fixes with "yes" in the table allow it. On an object of Argo CD or Flux it is read as `ask`, because their sync could undo the change |
| `"off"` | it is only reported, and never applied, also when you approve it. A finding that blocks still holds the node until an Accept |

**Quote `"off"`.** Without quotes YAML reads it as `false`, and the API server refuses that.

An id that does not exist, or `auto` where it is not allowed, is read as `ask`. The ClusterConfig then has the condition
`UnknownRemediation`, with the reason `UnknownId` or `AutoNotAllowed`.

The modes hold for the rollout of the node settings too.

## Your answers

An approval answers one fix for one object, in `spec.approvals` of the ClusterUpgrade. There can be 256.

```yaml
# Do not add spec.targetRelease to answer: that field starts the upgrade.
spec:
  approvals:
    - remediation: cnpg-maintenance-window
      target: {group: postgresql.cnpg.io, kind: Cluster, namespace: db, name: app-pg}
      decision: Apply             # Apply (also when left out) or Accept
      release: v2.8.0             # the release of this upgrade: what spec.targetRelease is, or will be
    - remediation: acknowledge
      target: {kind: Pod, namespace: tools, name: debug}
      decision: Accept
      uid: 4f0c2f5e-8f0e-4c55-9d1c-6b1f0f3a7d21   # that pod and no later one of its name (optional, from v2.8.6)
      node: worker-2              # only this node's drain; left out: every node
      release: v2.8.0
```

- **Apply** runs the fix, for each node and each hop on the way to that release. It wins over a fix in `auto`.
- **Accept** goes on without the fix. The node is cordoned and drained, up to `spec.drain.timeoutMinutes`. When the drain
  still cannot end, the node stops with `DrainTimeout`, and `k4all.magesgate.com/retry` (below) starts the drain again. With
  `spec.drain.continueOnTimeout: true` it does not stop: the hop goes on.
- **An Accept and a fix in mode `auto`:** from v2.8.3 the Accept wins, and the fix is not applied. Up to v2.8.2 the fix is
  applied all the same: there, set its [mode](#what-runs-without-asking-the-modes) to `ask` or `"off"` first.
- **`acknowledge` needs `decision: Accept` for a finding that blocks** (from v2.8.5). An entry with `Apply` or without a
  decision does not count there: it holds the node, and the message of the finding says so. An old entry of that kind,
  which let the drain go on before, holds its node again. For a finding that only disrupts, any decision is the answer.
- **An Accept of a pod is for the pod that is there** (from v2.8.5). When a pod with the same name is made later, it needs
  an Accept of its own, because the drain would delete that one too. k4all compares the pod with the last change of the
  approvals, so accept again in the addon, or take the old entry out and write it once more: saving the same list again
  changes nothing. Take an entry out when its pod is gone.
- **With `uid`, an Accept is for that one object** (from v2.8.6): the pod, or the virtual machine below, that you saw. The
  finding shows its `uid`, and the addon writes it. When another one has the name by now, the Accept does not count, and the
  message says that it is for another one. An entry without `uid` works as above.
- **A virtual machine that nothing makes again holds its node** (from v2.8.6): a VirtualMachineInstance that no
  VirtualMachine and no other controller makes again, when the drain would shut it down. Its `VMShutdown` then blocks, and
  the answer is `acknowledge` with
  `target: {group: kubevirt.io, kind: VirtualMachineInstance, namespace: <namespace>, name: <name>}`: see
  [A VM without a VirtualMachine](upgrade-drains.md#a-vm-without-a-virtualmachine).
- **`NodeNotReady`, and Ceph with `HEALTH_ERR` or without a health, cannot be accepted.** The upgrade waits until that is
  over.
- An answer counts only while its `release` is `spec.targetRelease`. It never carries over to the next upgrade.
- A finding with several fixes gets one of them: the first that you approved, else the first in `auto`. First is meant in
  the order of the table above, not in the order of your list.

`spec.approvals` is one list. A merge patch replaces all of it, so write the ones that you keep too.
`kubectl edit clusterupgrade k4all` is the simple way.

## What k4all changed, and how it goes back

The record of a change is on the changed object itself, so it is still there after a restart of the operator, and when the
ClusterUpgrade is deleted:

- the label `k4all.magesgate.com/remediated: "true"`;
- the annotation `k4all.magesgate.com/remediations`: for each fix the node, the hop, the time, what it `set`, and what was
  there before (`saved`).

To find them all:

```bash
kubectl get poddisruptionbudgets,deployments,statefulsets,replicasets -A -l k4all.magesgate.com/remediated=true
kubectl get clusters.postgresql.cnpg.io -A -l k4all.magesgate.com/remediated=true   # with CloudNativePG
kubectl get virtualmachines -A -l k4all.magesgate.com/remediated=true               # with KubeVirt
```

`status.remediations` of the ClusterUpgrade has the same list, with a phase for each: `Applying`, `Applied`, `Restoring`,
`Restored`, `Superseded` or `Failed`. What is done leaves the list when the upgrade ends.

**The way back.** When the node is done with the hop (Ready, uncordoned, on the release), each value gets back what was
saved. A value that somebody changed in the meantime is left alone, and the record ends as `Superseded`. The node has the
reason `Restoring` until the database or the VM is back, and the next node waits for that.

**When something comes in between:**

| What happens | Changes for a node not yet cordoned | Changes for the node in its hop |
|---|---|---|
| you pause (`spec.paused: true`) | go back at once | stay, and go back once the node is done |
| you stop (`targetRelease` empty or lower) | go back at once | stay until the node ends its hop, then go back |
| the drain runs into its timeout | none | stay, because the retry drains again |
| the node is on HOLD | none | stay: the hop goes on after `clear-hold` and `resume` |
| you give the hop up (`clear-hold --abandon`) | none | go back when the operator ends the node |
| the node does not come back | none | stay, until you put them back by hand |
| the operator restarts or moves | read again from the objects | read again from the objects |

### When a fix fails, or cannot be put back

The operator waits 10 minutes for a fix to be ready, and 30 for `cnpg-add-replica`. A fix that is not ready in time, that
fails, or that the API server refuses, is put back. `RemediationFailed` then holds the node before its cordon. When the
node drains already, the drain goes on until its timeout. You have three ways:

- go on without it: an Accept;
- approve another fix of the same finding;
- try again, all that failed, or only the ones you name:

  ```bash
  kubectl annotate clusterupgrade k4all k4all.magesgate.com/retry=now --overwrite
  kubectl annotate clusterupgrade k4all k4all.magesgate.com/retry-remediation=<record id> --overwrite   # ids with commas
  ```

  From k4all v2.7.3 you can name a record, and a fix whose finding you answered in another way is not tried again.

  For a fix of the rollout of the node settings, set the same annotations on the ClusterConfig `k4all-cluster-config`
  (from v2.8.6), or use **Try again** on the page Node settings of the addon. The records are in
  `status.nodes.remediations`.

**A change that cannot be put back** stops the upgrade: the node is `Failed` with `RestoreFailed`, the upgrade is `Failed`,
and no other node is cordoned. Fix the cause, then use `k4all.magesgate.com/retry`, or `k4all.magesgate.com/restore` as
below.

**For a node that will not come back**, put its changes back now, whatever the node does. In the addon: **Put back now**.

```bash
kubectl annotate clusterupgrade k4all k4all.magesgate.com/restore=<record id> --overwrite   # or =all
```

On a node that has not started yet, take your approval away first. If not, the fix is applied again at once.

## A single node

A single node is not drained. What a drain would do does not hold it, and neither does the health of Ceph, and no eviction
is tried. But it must be Ready, the [other waits](#what-else-the-next-node-waits-for) are for it too, and a fix that failed
holds it. The report says what stops at its reboot: each VM (`VMShutdown`), and each pod or VM that asks for more time than
`podStopMaxSeconds` (`SingleNodeShortStop`).

One fix is useful there: `vm-stop-start` stops the VMs cleanly before the hop, and starts them when the node is done. In
mode `auto` it does that at every hop, for every VM that it is offered for. Without it the reboot gives each VM its own
grace period, up to `podStopMaxSeconds`: see [VMs on a single node](upgrade-drains.md#vms-on-a-single-node). A database of
CloudNativePG with one instance needs nothing.

## A cluster patch alone

A [cluster patch](upgrade-cluster-patches.md) drains and reboots no node. So the check looks only at the cluster:
every node must be Ready, and Ceph must pass as above. A finding that blocks holds the sync. A pool of one copy, or one
that needs all of its hosts, is reported because the sync can restart Ceph's daemons. With `confirmDisruptions` it waits
for your answer.

An answer for Ceph must be an Accept, and name the node that syncs: the bootstrap node, where there is one. What else a
cluster patch waits for: [Why a cluster patch waits](upgrade-cluster-patches.md#why-a-cluster-patch-waits).

## Events and metrics

| Event, on the ClusterUpgrade and on the object | When |
|---|---|
| `DrainBlocked` (Warning) | something new that blocks holds a node |
| `WaitingForApproval` | something new that disrupts waits for your answer |
| `RemediationApplied`, `RemediationRestored` | a change is written, or put back |
| `RemediationSuperseded` | a value was left alone because somebody changed it, or its object is gone |
| `RemediationFailed` (Warning) | a fix or a put-back failed |

The metrics of the operator have three gauges:

- `k4all_upgrade_findings{node,severity}`: the findings of the last check. Those of the cluster have `node=""`;
- `k4all_upgrade_node_blocked{node,reason}`: 1 while the upgrade waits for that node;
- `k4all_remediations_active{operation}`: the changes that are not back yet. `operation` is empty for an upgrade, and
  `node-settings` for the rollout of the node settings, which is counted from v2.8.6.

Two conditions of the ClusterUpgrade: `Blocked` is True while a finding holds a node, while a fix is applied or a change
goes back, when that failed, and while a cluster patch waits. `RulesInvalid` is
True when a rule of the operator does not work (`CompileError`, `EvaluationError`). That rule then finds nothing.
