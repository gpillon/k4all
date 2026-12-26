# The checks before an upgrade

## Before you upgrade (from v2.7.2)

From k4all v2.7.2 (k4all-operator v0.7.0) the operator checks what each
node's drain and reboot would do, before it drains the node. For what would
stop the drain or take a workload down, it offers fixes: it applies them
with your approval, keeps a record on the object it changed, and puts them
back once the node is done. The k4all addon shows the check and takes the
answers (*Before you upgrade* on its Upgrades page, see
[headlamp-plugin.md](headlamp-plugin.md#before-you-upgrade-from-v272)).
This section is the same thing in the API, for kubectl.

It works for a ClusterUpgrade, and with approvals of its own for the
node-settings rollout ([node-settings.md](node-settings.md#what-holds-a-node)). A hop that `k4all-upgrade` drives itself
reads the operator's verdict but applies no fix (see
[Drains that never end](upgrades.md#drains-that-never-end)).

### The readiness report

The operator checks:

- every 30 minutes while a release is available or an upgrade runs;
- before each node's cordon, with dry-run evictions of that node's pods;
- when asked, with dry-run evictions of every node's pods. **Check again**
  in the addon does the same as:

  ```bash
  kubectl annotate clusterupgrade k4all k4all.magesgate.com/check-readiness=now --overwrite
  ```

  The operator removes the annotation once the check ran.

A dry-run eviction asks the API server whether the eviction would pass (the
PodDisruptionBudgets, KubeVirt's webhook) and evicts nothing: every pod keeps
running, with the same UID. A single node is never sent one, and never held:
it is not drained.

The report is `status.readiness` of the ClusterUpgrade `k4all`, replaced at
each check:

```bash
kubectl get clusterupgrade k4all -o jsonpath='{.status.readiness}' | jq
```

- `checkedAt`, `release` (the target, else the release available), `hops`,
  and `dryRun` (whether evictions were tried);
- `message`: the headline, for example `1 thing will stop the upgrade, 10
  VMs will shut down, 7 until their node is back`;
- `summary`: `blocks`, `disrupts`, `info`, `vmShutdowns` and
  `vmsDownUntilNodeBack`;
- `cluster`: the findings about the whole cluster, such as Ceph's health;
- `nodes`: each node in upgrade order, with its `summary`, its `findings`
  and `truncated`, the number of findings left out.

Each finding has a `severity`, a `kind`, the `object` it is about, a
`message`, and the fixes it offers (`remediations`: id, target, mode, risk).

| Severity | Meaning | Kinds |
|---|---|---|
| **Blocks** | the drain cannot end without a change: the node is not cordoned | `PDBNeverAllows`, `PDBExhausted`, `CNPGSingleInstance`, `VMNotMigratable`, `BarePod`, `CephNotHealthy` (it holds every node), `NodeNotReady`; while a node drains, `EvictionRefused`; `RemediationFailed` |
| **Disrupts** | a workload goes down for the reboot, shuts down, or waits for its node | `VMShutdown`, `NodeBoundVolume`, `PinnedToNode`, `NoRoomElsewhere`, `Capacity`, `SingleNodeShortStop`, `CephBelowMinSize`, `CephNoRedundancy` |
| **Info** | it moves with at most a restart, or is worth knowing | `PDBSequential`, `CNPGSwitchover`, `VMLiveMigrates`, `AllReplicasHere`, `EmptyDir`, `StopsAtReboot`, `OperatorHere`, `CephHealthy`, `CephDaemonsHere`, `RookOSDBudget`, `RookMonBudget`, `PDBShort` |

`Capacity` is Info when what moves fits, but takes more than 80 % of what
the other nodes have free. From k4all-operator v0.7.2 (k4all v2.7.4) it is
also Disrupts for what a moving pod with a single possible node may preempt
there, when the pods that move with it can fill that node first: one finding
per VM ("the drain may preempt VM …"), and one about the node for the other
pods. `SingleNodeShortStop` is Disrupts for a pod whose stop the reboot cuts
short (it asks more than `podStopMaxSeconds`), and Info otherwise. A node lists at most 50 findings: Info is folded by kind first,
then left out, then Disrupts. Blocks are never left out. A message is cut at
256 characters.

**Ceph.** Every node is held while Ceph is not HEALTH_OK. A HEALTH_WARN
passes when it has only these checks: `RECENT_CRASH` and
`RECENT_MGR_MODULE_CRASH` (a reboot cannot make them worse), and, on a
CephCluster k4all created with `features.rook.smallCluster: Allow`,
`POOL_NO_REDUNDANCY` and `TOO_FEW_OSDS`. HEALTH_ERR always holds. Rook's own
OSD budgets never block: Rook manages them during a drain.

Each node's part of the report is also on its Node, in the annotation
`k4all.magesgate.com/drain-readiness`, for `k4all-upgrade`.

### What holds a node

Before each node's cordon the operator looks at that node's findings and
the cluster's:

| Findings | The node | Then |
|---|---|---|
| a Blocks finding with no fix to apply and no Accept | Pending, `DrainBlocked` | checked again at every reconcile, not cordoned |
| a fix in mode `ask` with no answer | Pending, `WaitingForApproval` | waits for an approval |
| a Disrupts finding, with `spec.drain.confirmDisruptions: true` and no answer | Pending, `WaitingForApproval` | waits for an approval |
| a fix in mode `auto`, or approved | Pending, `Remediating` | the fix is applied; once it is ready, the node is checked again and cordoned |
| nothing that holds | cordoned and drained, as before | |

Info never holds. The blockers of a node are in `status.nodes[].blockers`.
The ClusterUpgrade's condition `Blocked` is True while a node is held or
waits for its fixes (reason `DrainBlocked`, `WaitingForApproval`,
`CephNotHealthy` when only Ceph holds it, `Remediating`, `Restoring` or
`RestoreFailed`). `RulesInvalid` is True when one of the operator's rules
did not compile or failed (`CompileError`, `EvaluationError`); such a rule
gives no finding. Each new blocker gets an Event, on the ClusterUpgrade and
on its object: `DrainBlocked` (Warning), or `WaitingForApproval` for a
Disrupts finding that waits for an answer.

While a node drains, an eviction the API server refuses becomes a Blocks
finding `EvictionRefused`, with the fixes of that pod's findings. The drain
goes on until its timeout, as before. KubeVirt's own refusal of a VM that
it migrates instead is not a blocker.

### Fixes and their modes

The remediations of k4all-operator v0.7.0, in the order they are offered.
Each has an action, which the addon shows:

- a **change**: k4all changes an object, keeps a record on it and puts it
  back. Only a change is a fix: it has **Apply fix** in the addon, and only
  a change can run in mode `auto`;
- an **answer**: `acknowledge` changes nothing. The approval itself lets
  the drain go on;
- a **gate**: `ceph-wait-health` changes nothing. k4all waits, and never
  forces it. The addon shows it as a line on its finding, with no button.

An Apply of an answer or a gate applies nothing.

| Id | Action | Offered for | What it does | Put back | Risk | `auto` allowed |
|---|---|---|---|---|---|---|
| `cnpg-disable-pdb` | change | `CNPGSingleInstance` | sets `spec.enablePDB: false` on the CloudNativePG Cluster: CNPG deletes its budgets, and the drain evicts the primary | `enablePDB` as it was; CNPG makes the budgets again. Back once every instance is ready | downtime: until the pod runs again (seconds on network storage, the whole reboot on a volume bound to the node) | yes |
| `cnpg-maintenance-window` | change | `CNPGSingleInstance` | sets `spec.nodeMaintenanceWindow: {inProgress: true, reusePVC: true}`: CNPG drops the primary's budget and its self-healing, and the pod waits for its node and volume | `nodeMaintenanceWindow` as it was. Back once every instance is ready | downtime: until the node is back, on network storage too | yes |
| `cnpg-add-replica` | change | `CNPGSingleInstance` | sets `spec.instances: 2`. Ready once a replica is Ready on another node (k4all waits up to 30 minutes for it: the replica copies the database first); CNPG switches over at the cordon | `instances: 1` after the node is back (CNPG removes the newest instance; the primary may stay where it went) | none, but it needs room for a second volume and the replica's catch-up | no |
| `vm-migrate-first` | change | `VMShutdown`, when the VM could move live: KubeVirt says it is LiveMigratable, it has no clipboard hook, and a node with a compatible CPU has room for it | creates the VirtualMachineInstanceMigration `k4all-<record id>` before the drain. It sets no node selector: KubeVirt's scheduler picks the node. Ready once the migration Succeeded; a failed migration leaves the VM where it was | nothing: the VM stays where it went. k4all deletes its migration once the node is done | none | yes |
| `vm-stop-start` | change | `VMShutdown`, `VMNotMigratable`, `SingleNodeShortStop`, for a VM that KubeVirt keeps running: `runStrategy: Always` or `RerunOnFailure`, or the older `running: true` | stops the VM cleanly before the drain: `runStrategy: Halted` (`running: false` on a VM that uses `running`), with its own grace period. Ready once the VM's instance is gone | the saved run strategy: the VM starts again on its own node, with its disks and devices. Back once the VM is Ready | downtime | yes |
| `pdb-scale-up` | change | `PDBNeverAllows`, for a Deployment, StatefulSet or ReplicaSet with no HPA and no Argo CD or Flux, when a replica fits on another node | `spec.replicas` + 1. Ready once every budget of the pod allows a disruption | the saved count | none | no |
| `pdb-relax-for-node` | change | `PDBNeverAllows`, `PDBExhausted`, for a budget with no owner | sets the budget's `maxUnavailable` to its pods on the node and removes `minAvailable`, for that node's hop | the saved spec | downtime: the budget's guarantee is off for the hop | no |
| `acknowledge` | answer | `BarePod`, `NodeBoundVolume`, `PinnedToNode`, `NoRoomElsewhere`, and every finding that blocks or disrupts without a fix of its own | nothing: the answer lets the drain go on, and the disruption happens as reported. Pods that declare no controller are deleted by the drain | nothing | the disruption as reported | no |
| `ceph-wait-health` | gate | `CephNotHealthy`, on a HEALTH_WARN outside the allowlist (HEALTH_ERR offers nothing) | nothing: no node drains until Ceph passes the check above. An Accept with `node` set lets that one node go on | nothing | none | built in, no mode |

k4all never deletes a budget, forces an eviction, deletes a pod on a volume
bound to its node, sets a Ceph flag such as `noout`, or changes a VM's
eviction strategy. It does not change an object whose owner would undo the
change: `pdb-scale-up` refuses a workload with an HPA, GitOps or a
controller above it, `pdb-relax-for-node` a budget with an owner.

**`vm-stop-start` is not offered for a VM with `runStrategy: Manual`** in
this release, nor for `Once`. A Manual VM does not start again by itself,
and its start needs KubeVirt's `start` subresource, which the operator does
not call yet. Such a VM gets `vm-migrate-first` when it can move live, else
only `acknowledge`: stop it yourself before the upgrade and start it after,
or Accept its shutdown.

The modes are in the ClusterConfig, `spec.upgrades.remediations`. The addon
sets them in **Settings → Upgrades**.

```yaml
spec:
  upgrades:
    remediations:
      cnpg-maintenance-window: auto
      vm-migrate-first: auto
      pdb-relax-for-node: "off"
```

- An id left out is `ask`. Nothing defaults to `auto`.
- `auto`: applied without asking, for the entries that allow it. On an
  object that Argo CD or Flux manage, `auto` reads as `ask`, and the fix
  says so: their sync could undo the change.
- `ask`: applied once an approval says Apply for that object.
- `off`: reported only, and never applied, even when approved. A Blocks
  finding still holds the node until an Accept. A Disrupts finding does not
  wait, even with `confirmDisruptions`.
- An unknown id, or `auto` on an entry that does not allow it, reads as
  `ask`. The ClusterConfig's condition `UnknownRemediation` is then True,
  with the reason `UnknownId` or `AutoNotAllowed`.

**In YAML, quote `"off"`.** Unquoted, YAML reads `off` as the boolean false,
and the API server refuses it ("must be of type string"). The addon writes
JSON and is not affected; the installer's kickstart says to quote it.

The same modes apply to the node-settings rollout (see
[Node settings](node-settings.md#what-holds-a-node)).

### Approvals

An approval answers one fix for one object, in the ClusterUpgrade's
`spec.approvals` (at most 256). The addon writes them (**Apply fix**,
**Accept**, *Approve all safe fixes* in the start review).

```yaml
spec:
  targetRelease: v2.8.0
  approvals:
    - remediation: cnpg-maintenance-window
      target: {group: postgresql.cnpg.io, kind: Cluster, namespace: db, name: app-pg}
      decision: Apply             # Apply (also when left out) or Accept
      release: v2.8.0             # must be spec.targetRelease
    - remediation: acknowledge
      target: {kind: Pod, namespace: tools, name: debug}
      decision: Accept
      node: worker-2              # only this node's drain
      release: v2.8.0
```

- An approval counts only while its `release` is `spec.targetRelease`. It
  never carries over to the next upgrade. It holds for every hop of the path
  to that release, and the fix is applied and put back per node and per
  hop. With `node`, it counts only for that node's drain.
- **Apply** runs the fix. An Apply approval wins over `auto`. Among several
  fixes in `auto`, the first in the order above runs. One fix per finding,
  node and hop.
- **Accept** goes on without a fix. For a Blocks finding the node is
  cordoned and drained anyway, up to `spec.drain.timeoutMinutes`
  (`DrainTimeout` if nothing moves). An Accept of `acknowledge` on pods that
  declare no controller lets the drain delete them.
- **Ceph:** an Accept of `ceph-wait-health` on the CephCluster, with `node`
  set, lets that one node go on while Ceph is HEALTH_WARN outside the
  allowlist. HEALTH_ERR is never accepted.
- An approval written while the node drains applies at once.

`spec.approvals` is one list: a merge patch replaces it whole, so carry the
approvals you keep. `kubectl edit clusterupgrade k4all` is the simple way.

`spec.drain.confirmDisruptions: true` makes a node wait for an answer to its
Disrupts findings too ("Ask also for disruptions" in the addon). Off, the
default, an unattended upgrade goes through them as reported.

### What k4all changed

k4all keeps the record of a fix on the object it changed, so the record
survives an operator restart, a new leader and a deleted ClusterUpgrade:

- the label `k4all.magesgate.com/remediated: "true"`;
- the annotation `k4all.magesgate.com/remediations`: JSON, format `"v":1`,
  one entry per fix with its `id`, the fix, the node, the hop, when, what it
  `set` and what it `saved`;
- the field manager `k4all-remediation`.

The objects a fix can change are CloudNativePG Clusters, VirtualMachines,
PodDisruptionBudgets, Deployments, StatefulSets and ReplicaSets:

```bash
kubectl get poddisruptionbudgets,deployments,statefulsets,replicasets -A -l k4all.magesgate.com/remediated=true
kubectl get clusters.postgresql.cnpg.io -A -l k4all.magesgate.com/remediated=true   # with CloudNativePG
kubectl get virtualmachines -A -l k4all.magesgate.com/remediated=true               # with KubeVirt
```

`status.remediations` of the ClusterUpgrade (the addon's *What k4all
changed*) is rebuilt from those objects at every reconcile. Each record has
a phase: `Applying`, `Applied`, `Restoring`, `Restored`, `Superseded` or
`Failed`. Records that are done leave the status when the upgrade ends, at
the reconcile after the one that showed their last phase, so that the last
one's Event is recorded too.

- **Apply.** One patch writes the change, the label and the record
  together. Then the operator waits up to 10 minutes for the fix to be ready
  (30 for `cnpg-add-replica`): CNPG removed the primary's budget, the VM
  stopped, the migration succeeded. A fix that is not ready in time, that
  fails (a live migration that failed), or that the fix itself or the API
  server refuses (a 403 too), is put back, and a Blocks finding
  `RemediationFailed` holds the node with the reason, before its cordon. An
  Accept lets the node go without it;
  `kubectl annotate clusterupgrade k4all k4all.magesgate.com/retry=now --overwrite`
  applies it again, and an approval of another option of the same finding
  applies that one instead (k4all-operator#96). From k4all v2.7.3
  (k4all-operator v0.7.1),
  `kubectl annotate clusterupgrade k4all k4all.magesgate.com/retry-remediation=<record id> --overwrite`
  applies that fix only (ids comma-separated; the addon's **Retry** on the
  fix's card sends it), and no retry applies again a fix answered otherwise:
  an Accept, or another option of its finding approved (k4all-operator#100).
  A fix retried while another failed fix holds its node waits until that one
  is answered (k4all-operator#110).
- **Put back.** Once the node is done with the hop (Ready, uncordoned, on the
  release), each value k4all set that still has k4all's value gets the saved
  one back. A value someone changed since is left alone, and the record ends
  `Superseded`. The record goes, and the label with the last one. The node
  is Done with reason `Restoring` until the workload is back (the database
  instance Ready, the VM running), and the next node waits for it. That wait
  is as long as the wait for the fix to be ready, counted from the put-back.
  The operator keeps the time of the put-back in memory, because the API has
  no field for it: after an operator restart or a new leader, the wait
  starts over at the first reconcile.
- **Nothing new is applied while something else holds the node**, so that a
  stopped VM does not stay off while the node waits.

| Event | Records of a node not yet cordoned | Records of the node in its hop |
|---|---|---|
| `spec.paused: true` | put back at once | kept; put back once the node is done |
| `targetRelease` emptied or lowered (stop) | put back at once | kept until the node finishes its hop, then put back |
| the node fails with `DrainTimeout` | none | kept: the retry drains again; put back at a stop |
| HOLD on the node after STAGE | none | kept: the hop goes on after `clear-hold && resume` |
| `clear-hold --abandon` on the node | none | put back when the operator finishes the node |
| the node does not come back | none | kept: put them back by hand, below |
| the operator restarts or moves | read back from the objects | read back from the objects |

**For a node that will not come back**, put its records back now, whatever
the node does (**Put back now** in the addon):

```bash
kubectl annotate clusterupgrade k4all k4all.magesgate.com/restore=<record id> --overwrite   # or =all
```

**A failed put-back** (the API server refuses it, or the workload is not back
in time) marks the record `Failed`, the node `Failed` with reason
`RestoreFailed`, and the upgrade `Failed`: no other node is cordoned and
nothing new is applied. Fix the cause, then `k4all.magesgate.com/retry` tries
it again and `k4all.magesgate.com/restore` forces it.

The ClusterUpgrade and the changed object get an Event at each step of a
record (`kubectl describe` shows them on the object):

| Event | When |
|---|---|
| `RemediationApplied` | the change is written |
| `RemediationRestored` | the change is put back |
| `RemediationSuperseded` | a value someone changed since was left alone, or the record or its object is gone |
| `RemediationFailed` (Warning) | an apply or a put-back failed |

The operator's metrics endpoint has three gauges, set from the
ClusterUpgrade's status at each reconcile:

- `k4all_upgrade_findings{node,severity}`: the findings of the last check,
  per node and severity; the cluster's findings have `node=""`;
- `k4all_upgrade_node_blocked{node,reason}`: 1 while the upgrade waits on
  the node for that reason (`DrainBlocked`, `WaitingForApproval`,
  `Remediating`, `Restoring`, `RestoreFailed`), else 0;
- `k4all_remediations_active`: the records neither `Restored` nor
  `Superseded`, what k4all must still put back or failed to.

The node-settings rollout's records are not counted in them.

### A single node

A single node is not drained, so nothing holds it, and the report lists
what stops at its reboot: each VM (`VMShutdown`), and each pod or VM that
asks more than `podStopMaxSeconds` to stop (`SingleNodeShortStop`).
`vm-stop-start` is the fix that runs there:

- approved, or in mode `auto`, it stops those VMs cleanly before the
  operator writes the node's `upgrade-target`. The node is Pending with
  reason `Remediating` until each VM is off;
- once the node is done with its hop (Ready, uncordoned, on the release),
  each VM gets its run strategy back and starts again. The node is Done with
  reason `Restoring` until each one is Ready.

In mode `auto` it stops, at every hop and without asking, every VM it is
offered for. A VM with `runStrategy: Manual` is not offered it (see above).
From v2.6.7 the reboot also gives each pod its own grace period, up to
`podStopMaxSeconds` (see [VMs on a single node](upgrades.md#vms-on-a-single-node)); a
clean stop first stays the safe way for a VM that needs longer. A
single-instance CloudNativePG on a single node needs nothing.
