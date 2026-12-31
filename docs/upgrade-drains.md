# Pods and VMs that a drain meets

Before a node reboots, its pods go to other nodes. That is the drain. Two kinds of pods would hold it for ever, so k4all
looks for them first and changes nothing when it finds one. A single node is not drained, and
[the only control plane](upgrade-several-nodes.md#the-only-control-plane) keeps the pods that no other node can take.

## Drains that never end

A PodDisruptionBudget can allow no disruption (`disruptionsAllowed: 0`) while all its pods are healthy. It then refuses
each eviction, and the drain of that node never ends. The usual cases:

- **a CloudNativePG cluster with one instance**: its budget `<cluster>-primary` wants one healthy pod, and there is only
  that one;
- **a Deployment with one replica** and a budget with `minAvailable: 1`.

With more instances CloudNativePG moves the primary to another node when its node is cordoned, and the drain ends.

`kubectl get pdb -A` shows them, with a `0` under ALLOWED DISRUPTIONS. k4all looks before it drains, so nothing is
changed when it finds one:

| Who drains | What happens |
|---|---|
| a ClusterUpgrade | the node is not cordoned. The message of the ClusterUpgrade and the report of [the check](upgrade-checks.md) name the budget, and it goes on by itself when the budget lets go. The check looks for more: VMs that must move live and cannot, Ceph that is not healthy |
| `k4all-upgrade` on a control plane | HOLD in PREFLIGHT with `the drain of <node> would never end`, or `the k4all-operator holds the drain of <node>` |
| you, for a worker | `Waiting:` in `status` names what stops the drain, when the k4all-operator has checked the node |
| nobody, on a single node | it is not drained, so nothing holds it |

**What to do.** k4all does not decide whether a database may be down. In a ClusterUpgrade it can make the change for you
when you approve it, and puts it back when the node is done: see [upgrade-checks.md](upgrade-checks.md#the-fixes). By
hand, for a CloudNativePG cluster:

- **It has to stay up**: give it a second instance on another node (`instances: 2`) before the hop.
- **It may be down while its node reboots**: take the budget away, and put it back after the hop:

  ```bash
  kubectl -n <namespace> patch clusters.postgresql.cnpg.io <cluster> --type merge -p '{"spec":{"enablePDB":false}}'
  ```

  ```bash
  kubectl -n <namespace> patch clusters.postgresql.cnpg.io <cluster> --type merge -p '{"spec":{"enablePDB":true}}'
  ```

- **The same, and the pod stays with its volume**, which a TopoLVM volume needs: its maintenance window, before and
  after the hop:

  ```bash
  kubectl -n <namespace> patch clusters.postgresql.cnpg.io <cluster> --type merge \
    -p '{"spec":{"nodeMaintenanceWindow":{"inProgress":true,"reusePVC":true}}}'
  ```

  ```bash
  kubectl -n <namespace> patch clusters.postgresql.cnpg.io <cluster> --type merge \
    -p '{"spec":{"nodeMaintenanceWindow":{"inProgress":false}}}'
  ```

A ClusterUpgrade then goes on by itself. For a hop of `k4all-upgrade`, let the operator look again first. Else its old
answer, which counts for 35 minutes, holds the hop once more:

```bash
kubectl annotate clusterupgrade k4all k4all.magesgate.com/check-readiness=now --overwrite
sudo k4all-upgrade resume      # after some seconds: the check has to be over
```

**The line `Readiness:`** of `status`, on a control plane, is the last answer of the operator for this node:

| It says | It means |
|---|---|
| `1 blocks, 12 disrupts (… checked …, for v2.8.3)` | what it found for the hop to that release. Up to three findings follow |
| the same with `(stale)` | the answer is older than 35 minutes, or for another release. The tool does not use it, and looks at the budgets and the pods itself |
| `up to date: …` | there is no newer release for this node, so the answer is about no hop |
| `no check yet` | the operator makes one before it drains this node, and `run` looks itself |
| `unreadable annotation` | the tool cannot read the answer, and looks itself |

`status --json` has the whole answer under `readiness`.

## Pods that declare no controller

A pod that nothing would make again, such as one of `kubectl run` or `kubectl debug node/<node>`, makes `kubectl drain`
refuse the drain. With `--force` it is deleted for good. k4all does not do that. It looks before the drain, and waits:

- `k4all-upgrade` on a control plane is on HOLD in PREFLIGHT with
  `the drain of <node> would refuse the pods that declare no controller`, and names them;
- a ClusterUpgrade does not cordon the node, and its message names them. When such a pod comes while the node is
  drained, the drain waits for it until its timeout;
- for a worker that you drain, `Waiting:` in `status` names them.

Delete the pod, or make it again as a Deployment or a Job:

```bash
kubectl delete pod -n <namespace> <pod>
```

When the pod can go for good, you can also let the drain delete it. For a ClusterUpgrade, choose **Accept** in the
addon, or write an approval of `acknowledge` with `decision: Accept`: see [Your answers](upgrade-checks.md#your-answers).
From vNEXT an approval without that decision does not count, and an Accept is for the pod that is there: one that is made
later with the same name holds its node again.

A ClusterUpgrade then goes on by itself, and so does a HOLD in PREFLIGHT at its next check. On a single node nothing is
drained, and the pod starts again after the reboot. From vNEXT a ClusterUpgrade leaves such a pod on
[the only control plane](upgrade-several-nodes.md#the-only-control-plane) too, unless its `restartPolicy` is `Never` or
`OnFailure`.

### A VM without a VirtualMachine

A running VirtualMachineInstance that no VirtualMachine and no other controller makes again is the same case: a drain that
shuts it down loses it for good. From v2.8.6 a ClusterUpgrade, and a change of the node settings, does not cordon its node.
The message says so, and names the VirtualMachineInstance, not its `virt-launcher` pod.

- When its eviction strategy lets it move live, and it can, the drain moves it. It holds nothing.
- When it could move but its strategy is `None`, move it yourself: `virtctl migrate <name>`.
- Else stop it yourself (`kubectl delete vmi -n <namespace> <name>`), or choose **Accept**: the drain shuts it down. Only
  what is on a volume of its own stays.

One that ends by itself holds its node no longer. `k4all-upgrade` on a control plane has the same HOLD as long as the
`Readiness:` of the operator is fresh, but it takes no Accept: move the VM or stop it. Without a fresh answer, and with
`kubectl drain`, nothing holds it: the VM is shut down.

On a single node nothing is drained and nothing asks: such a VM is lost at the reboot.

## VMs on a single node

A single node is not drained, so its VMs run until the reboot and then shut down. The pod of a VM gets the VM's own
`terminationGracePeriodSeconds` (KubeVirt's default is 30) and 30 seconds more, but not more than `podStopMaxSeconds`. A VM
that needs longer is switched off. The preflight warns about each pod that asks for more, for example a Windows VM with 3600
seconds: `status` has it as `Warning:` while the hop runs.

For such a VM set `podStopMaxSeconds` higher, or stop it before the hop with `virtctl stop <vm>`, and start it after it.
