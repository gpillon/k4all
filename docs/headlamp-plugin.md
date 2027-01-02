# The k4all section in Headlamp

The Headlamp dashboard has a **k4all** section in its
sidebar. It shows the state of the cluster, runs upgrades, and changes the
common settings without editing YAML.

Open Headlamp on NodePort 32323 (`http://<node-ip>:32323/`, without TLS), or on
`https://dashboard.<IP>.nip.io/` through the ingress, and log in with the admin
token. A control plane shows it at root's login (`sudo -i`), or:

```bash
kubectl get secret headlamp-admin-token -n headlamp -o jsonpath='{.data.token}' | base64 -d
```

On a cluster restored from 1.x the Secret is `admin-user`.
`sudo k4all-login-info` prints whichever one exists.

## Pages

| Page | What it is for |
|---|---|
| **Overview** | The k4all release, whether an upgrade is available or running, health, components, features, ingress, and each node with its release and upgrade phase. |
| **Upgrades** | Move every node to a newer k4all release and follow it. |
| **Network** | How every node is wired, the bridges and networks for VMs and pods, storage and live migration, tests that the nodes really talk, and the ports open on the nodes. |
| **Settings** | Features (Virtualization, Rook/Ceph storage, Velero backups, hosted clusters with Cloister, the application store Galleria, Argo CD, OVS secondary networks), ingress (dedicated IP, ingress domain, default IngressClass, Ingresses still on the nginx class), Cilium options. Install-time settings are shown read-only, with the reason. It links the settings pages below and warns when Cilium's pod addresses overlap another network (`PodNetworkOverlap`). |
| **Virtualization** | The Virtualization switch and emulation, the KubeVirt feature gates k4all turns on or off, where the VMs' persistent EFI/TPM state lives, Hangar's node agent and its guest bridge, the metadata service. |
| **Node settings** | Max pods, CPU manager, reserved CPUs, topology manager, hugepages, IOMMU, for every node; the plan before saving and the rollout after. |
| **Add node** | Let one new machine join the cluster, as a worker or a control plane: with a file, from which the machine installs itself, with a code to type on it, or from a machine that waits in Cloister. The time that is left, and the node when it is there. For administrators of the cluster. See [add-and-remove-nodes.md](add-and-remove-nodes.md#add-a-node). |
| **Storage** | Rook/Ceph: turn it on, which disks it takes, what to do below 3 nodes; once created, Cairn manages it. Also the Ceph CSI image, the crash collector, monitoring and CephFS, the NFS servers and the default StorageClass. |
| **Backups** | Velero: turn it on, the node agent, what a backup does with the data of volumes, how long backups are kept, and the way to Cellar, the backup console. |
| **Components** | Every component of the release: state, versions, Helm value overrides that survive upgrades, management (Managed, Unmanaged, Removed), re-apply. Components the release removed (such as ingress-nginx and kubevirt-manager) are hidden unless you turn on "Show removed"; kubevirt-manager's page lists what its removal kept because it is still in use. |

The Node page of Headlamp also gets a k4all section: role, release, upgrade
phase, network interfaces, and one line about its bridges and networks.

Every change of a setting opens a review first. The API server checks it (dry run), and
the review lists what changes and what that does to the cluster, with the
YAML diff. Nothing is saved until you apply it. If someone else changed the
same resource in the meantime, the review says so before anything is
written.

When k4all-operator keeps a component it should remove (for example
KubeVirt while VMs exist, or Rook while a Ceph cluster exists), the Overview
and the feature's switch say so with the operator's reason; the component
goes once that is gone.

The Overview and Upgrades pages say when they were last updated, with a
**Refresh** button. While the cluster does not answer, for example while
the API server or Headlamp restarts during an upgrade, they keep the last
known state, say so, and retry by themselves; you do not need to reload.

## Ingresses still on the nginx class

Traefik is the ingress controller. It also serves the Ingresses of class `nginx`, through its ingress-nginx compatibility, but
they are best moved to the `traefik` class. **Settings > Ingress** lists
them, and the Overview counts them. **Switch to traefik** sets the class and
converts what has a Traefik equivalent:

- `nginx.ingress.kubernetes.io/force-ssl-redirect` or `ssl-redirect: "true"`
  become the HTTPS redirect middleware k4all provides;
- `nginx.ingress.kubernetes.io/backend-protocol: HTTPS` moves to the
  backend Services (`traefik.ingress.kubernetes.io/service.serversscheme`).

Other nginx annotations stay and stop having an effect: the review lists
them and asks you to confirm. An Ingress that Helm or Argo CD manage must
be changed where it comes from (chart values, Git), or the next upgrade or
sync puts the nginx class back; the review says when it sees one.

## When a new release is there

The bar at the top of Headlamp says it on every page of the cluster: "k4all
v2.8.6 is available". It names the newest release that the cluster can take,
and adds "(new minor)" when that one is of a later minor than the cluster's. A
click opens **Upgrades**, where an upgrade starts. The notice itself starts
nothing.

There is no notice:

- when the cluster runs the newest release, or the upgrade graph cannot be read;
- while an upgrade is under way, from Headlamp or on a node, also when it is
  paused or stopped at a fault;
- on the Upgrades page, which lists the releases;
- for a user who may not read the ClusterUpgrade (the roles are in
  [Users other than admin](#users-other-than-admin));
- in a window narrower than 600 pixels, such as a phone, where the bar has no
  room. There the Overview names the release.

The cross puts the notice away for that release, in this browser. The next
release shows it again. The Upgrades page and the Overview name the release all
the same.

The notice also shows on a cluster whose nodes update by themselves (`mode:
auto` in `/etc/k4all-upgrade.yaml`), because the nodes do not tell the cluster
their mode. It does not say whether a release repairs a security fault: the
upgrade graph has no such information.

## Upgrading the cluster

Every k4all upgrade can be run from **k4all > Upgrades**. The
k4all-operator moves the nodes one at a time: the bootstrap node, then the
other control planes, then the workers. Each release on the way is one *hop*;
every node reboots once per hop. A hop never skips a minor release, and a
node takes the latest patch of its release line before moving to the next
one (see [upgrades.md](upgrades.md)).

1. **Choose a release.** The page lists the releases the cluster can move
   to, newest first: whether it is a minor or a patch, its Kubernetes and
   Fedora versions, its notes, and the hops it takes from where you are. If
   k4all-operator cannot read the upgrade graph, the page says so instead of
   "up to date".
2. **Review.** The review shows the path hop by hop and what each hop
   changes, the node order, how nodes are drained, and how many reboots and
   how much downtime to expect. You can change the drain timeout and whether
   a node goes ahead when its drain times out. Tick the box and start.
3. **Follow it.** The page shows the hop in progress, each node's phase
   (waiting, draining, upgrading, done), what `k4all-upgrade` is doing on
   the node (staging, rebooting, syncing…), how long each hop and node took,
   and how long the current drain has left.

While the node that runs Headlamp reboots, the page loses its connection. It
comes back when the node is up; reload it if it does not.

**Pause** stops the upgrade before the next node; the node in progress
finishes its hop. **Resume** goes on. **Stop** clears the target: the node in
progress finishes, and the nodes already upgraded stay on their release until
you start again. Until k4all-operator has put back what it changed for the
drains, the upgrade reads "Stopping" ("Stopping: putting fixes back"), and
no node shows Done: the Release column says which nodes hopped. Prefer Pause
for a break.

### Cluster patches

A release can be a **cluster patch**: it changes only the
components of the cluster (k4all-operator, this addon and others) and has no
new OS image. The list marks it "cluster patch, no reboot". One control
plane applies it (the bootstrap node, where there is one); no node is drained or rebooted, and there is no rollback.

- The path to a cluster patch can start with hops. The review says which
  releases reboot the nodes, and that the last step does not.
- A cluster patch waits while a node is not Ready or another large change is
  in work. The page shows "Waiting" with the reason, and it starts by itself.
  When it waits for an answer to a finding, the page lists the finding with
  **Accept**, and it starts after the answer.
- After it the cluster and its nodes run two releases, for example the cluster
  v2.8.1 and the nodes the image of v2.8.0. This is normal: the nodes are not
  behind.
- If the sync fails it goes on hold. The page shows the commands to run on the
  node that syncs. If the request was taken off the node before the sync was
  done, the page shows "Stopped", and **Retry** asks for it again.

### Draining

On a cluster with more than one node, each node is cordoned and its pods are
evicted before its hop, respecting PodDisruptionBudgets. If that takes longer
than the drain timeout (30 minutes by default), the node fails and the
upgrade waits; or, with "continue when the drain times out", the hop runs
anyway and the pods left on the node stop when it reboots.

A single-node cluster is only cordoned: its workloads, the Kubernetes API and
the dashboard are down while it reboots.

k4all-operator does not start a drain that could never end, or would delete
pods for good; the node stays uncordoned and the page says why, with what to
do and the commands:

- a PodDisruptionBudget allows no disruption of a pod on the node (a
  single-instance database, for example): relax the budget or move the
  workload ([Drains that never end](upgrade-drains.md#drains-that-never-end));
- pods on the node declare no controller (started with `kubectl run`, or
  by hand): nothing would recreate them after the drain. Delete them, or
  recreate them under a Deployment, StatefulSet or Job
  ([Pods that declare no controller](upgrade-drains.md#pods-that-declare-no-controller)).

The upgrade, or the node-settings rollout, goes on by itself once they are
gone.

### Before you upgrade

The k4all-operator checks what each
node's drain and reboot would do: every 30 minutes while a release is
available or an upgrade runs, before each node's drain, and when you click
**Check again** (with dry-run evictions). The **Before you upgrade** panel
shows its verdict ("1 thing will stop the upgrade; 10 VMs will shut down, 7 of
them until their node is back", per hop when the path has several), then a card
per node in upgrade order:

- what **stops the drain** (a single-instance database, a VM that must
  move live and cannot, a pod that declares no controller, Ceph not healthy), each with
  its fixes;
- what **disrupts** (a VM that shuts down, a pod that waits for its node);
- what is good to know, folded.

Each fix says what it does, its risk (no downtime, or downtime), and its
mode: *auto* fixes k4all applies by itself, *ask* fixes wait for your
approval, *off* fixes are only reported (Settings → Upgrades sets the modes).

When you start an upgrade, the review begins with the same cards: choose a
fix (or **Fix it myself**, or go on anyway) for what stops a drain, and tick
the fixes you want for what disrupts. **Approve all safe fixes** picks every
fix without downtime. The choices are written with the upgrade, for that
release only: they never carry over to the next upgrade.

While the upgrade runs, a node that waits shows **what holds it now**, with
**Apply fix** and **Accept** (go on without a fix: for something that stops
the drain, the node is drained anyway, up to the drain timeout; a pod that
declares no controller is deleted by the drain). An approval that you wrote
by hand for something that stops the drain counts only with
`decision: Accept` (from v2.8.5). Without it, or when the pod was made after
the Accept, the card says so and has **Accept** again. **Accept** is for the pod
that the card shows, and for no later one of its name (from v2.8.6), and a VM
that nothing makes again has a card of its own. **What k4all changed**
lists every fix k4all applied and puts back once the node is done; **Put
back now** restores one at once, for a node that is not coming back. On a
node still waiting for its drain, the fix's standing approval applies it
again at once: withdraw the approval first (`spec.approvals`,
`kubectl edit clusterupgrade k4all`).

An approval counts only for the release it was given for, as k4all-operator
counts it. One left from an earlier upgrade shows as "approved for" that release,
"not for this upgrade": approve it again (**Apply fix**, or in the start
review) to have it applied.

A fix that failed (*A fix failed*, `RemediationFailed`: not ready in time,
or refused) holds its node, and its card says why. **Retry** applies it
again. It applies that fix only
(the annotation `k4all.magesgate.com/retry-remediation`, with the fix's
record), and never a fix you answered otherwise: with an Accept, or another fix of its finding
approved. While another failed fix holds the node, the retried fix waits
until that one is answered: What holds lists it as *An approved fix waits*,
with what it waits for (any fix k4all would apply for the node while
something else holds it is listed so). The other fixes of the
finding it was for are offered too: **Apply instead** withdraws your
approval of the failed fix, since k4all applies the first approved fix in
the order offered. **Accept** lets the node go without it. For the
node-settings rollout the button is **Try again** on its own page (from
v2.8.6); before, there is only Accept, or another fix.

Headlamp runs one replica: when the node that runs it drains, this page is
gone for a while (for the whole hop if Headlamp is pinned to that node), and
its card says so. Answer for that node before it starts, and follow the
upgrade from kubectl meanwhile: `kubectl get clusterupgrade k4all -w`,
`kubectl get events --field-selector involvedObject.name=k4all`.

"Ask also for disruptions" in the upgrade settings makes a node wait for an
answer to what would only disrupt too; off (the default), an unattended
upgrade goes through them as reported. The same in the API, for kubectl:
[upgrade-checks.md](upgrade-checks.md).

### When a node gets stuck

The page explains what happened and what to run. Commands to run on a node
need `ssh` to it and `sudo`.

- **On hold**: `k4all-upgrade` on the node stopped the hop and waits for you.
  Find the cause with `sudo k4all-upgrade status`, fix it, then
  `sudo k4all-upgrade clear-hold && sudo k4all-upgrade resume`. The upgrade
  continues by itself. To give up the hop on that node instead:
  `sudo k4all-upgrade clear-hold --abandon`, then **Retry** or **Stop**.
- **Refused the hop**: the node plans on a different upgrade graph than the
  cluster. The graph in
  the upgrade settings must be the one in `/etc/k4all-upgrade.yaml` on the
  nodes.
- **Rolled back**: the new image did not start, so the node went back to the
  previous one and holds; the same commands as for a hold.
- **Abandoned**: the hop was given up on the node. **Retry** drains the node
  again and asks it for the hop.
- **Waiting for a node to be Ready**: not an error; the next node starts once
  every node is Ready.
- **Drain did not finish**: find the pods left on the node
  (`kubectl get pods -A -o wide --field-selector spec.nodeName=<node>`) and
  the PodDisruptionBudgets that hold them, move or delete them, then
  **Retry**. Or turn on "continue when the drain times out" in the upgrade
  settings, then **Retry**: the drain starts over and, at the timeout, the
  hop runs anyway.
- **The upgrade stopped without a stuck node** (for example a target older
  than the cluster, or a node without the k4all-upgrade annotations): the
  page shows k4all-operator's message. Choose another target, or **Stop**.

## Virtualization settings

**k4all > Virtualization** (`/k4all/settings/virtualization`; Hangar links
to it). What k4all does for VMs, and what an upgrade does to them, is in
[virtualization.md](virtualization.md).

- **Feature gates** (`#feature-gates`): the gates of the KubeVirt version
  the cluster runs, with their maturity (GA, Beta, Alpha), whether they are
  on by default and now, and who set them: **k4all** (this page), **set
  elsewhere** (Hangar or an admin, in the KubeVirt CR), or nobody. For each
  gate choose **On** (k4all adds it, next to the others' gates), **Off**
  (k4all removes it, even where Hangar set it) or **Not set** (Hangar
  decides). GA gates are always on and cannot be turned off. Turning one of
  HotplugVolumes / DeclarativeHotplugVolumes on turns the other off.
- **VM state** (`#vm-state`): the StorageClass of the VMs' persistent EFI
  variables and TPM. Not set, the KubeVirt CR's value (Hangar) applies, else
  the default StorageClass. A ReadWriteOnce class works, but KubeVirt copies
  the state at each live migration.
- **Hangar node agent**: the privileged agent behind Hangar's Hardware tab
  and PCI passthrough; on by default with Virtualization.
- **Hangar guest bridge**: the API behind Hangar's Guest and
  Files tabs, one pod per node; on by default with Virtualization. When its
  APIService has been unavailable for more than 10 minutes the row says
  so, as k4all-operator reports it. See [guest-bridge.md](guest-bridge.md).
- **Metadata service** (`#metadata`): VMs reach `169.254.169.254` (OpenStack
  and EC2 formats) for their instance metadata, the SSH keys of their
  `accessCredentials` and ServiceAccount tokens; the user-data served is the
  one of the VM's cloud-init volume, and a VM without one gets no
  user-data. With **Labelled** a VM opts in with the template label
  `k4all.magesgate.com/metadata: enabled` (Hangar's wizard sets it) and picks
  its ServiceAccount with `k4all.magesgate.com/service-account`. The VM needs
  a pod-network (masquerade) interface, and namespaces that enforce
  PodSecurity `baseline` or `restricted` are skipped: their VMs keep a
  cloud-init disk. The server runs in the VM's own pod, and an update does not
  restart it: a running VM keeps its server, and gets the new one when it is
  stopped and started again.

## Node settings

**k4all > Node settings** (`/k4all/settings/nodes`) sets the same values on
every node. What each setting does, and what to do when a change does not go
on: [node-settings.md](node-settings.md).

Each field starts "not set by k4all": kubeadm's (or your own)
value stays until you set it. Clearing a value k4all set gives back what
`kube-system/kubelet-config` had before k4all set it (kubelet's default,
such as 110 pods, if it had none); the page names that value when it can
read it. A clear rolls out like any change: kubelet restarts for max pods,
the nodes drain for the CPU and topology settings.

| Change | What each node does |
|---|---|
| Max pods only | kubelet restarts; no drain, pods keep running, [as long as they fit](node-settings.md#settings-that-leave-too-little-room) |
| CPU manager, reserved CPUs, topology manager | drained, kubelet restarts |
| Hugepages, IOMMU | drained, reboots with the new kernel arguments |

Before you save, the page shows the plan: the nodes in order (workers,
control planes, the bootstrap node, the node running k4all-operator last),
what each does, and what stops. On a single node nothing can move: for a change
that drains, the node is only cordoned. The workloads stop while it reboots for
hugepages or the IOMMU; the CPU and topology settings restart kubelet alone. The hugepages
row shows how much of each node's memory they take: keep it at 50 % or less;
k4all-operator refuses more than 80 %. Reserved CPUs must exist on every
node (each node's CPU count is shown).

VMs with dedicated CPUs (`dedicatedCpuPlacement`) need more than the static
CPU manager: KubeVirt's `CPUManager` gate too, which KubeVirt 1.9 and
1.10 leave off. Without it those VMs stay unschedulable.
With Virtualization on, the CPU manager row says so while the gate is off, and
links to the gates of the Virtualization page (`#feature-gates`), where you
turn it on.

After saving, the rollout goes one node at a time; **Pause** stops it before
the next node (the one in progress finishes), **Resume** goes on. It never
runs during a cluster upgrade. When it is held (a node refuses the settings,
a drain cannot evict a pod, nodes still on an older release), the page says
why and what to do.

**Try again** (from v2.8.6, k4all-operator v0.9.0) is there when the rollout
waits for you: a fix that failed is applied again, and a node that runs
without its kernel arguments, as after `bootc rollback`, gets all of its
settings again. That node is drained and restarts. The page asks first. The
button needs the right to patch the ClusterConfig.

## Storage

**k4all > Storage** (`/k4all/settings/storage`; Cairn links to it) turns
Rook/Ceph on. k4all then creates, once, a Ceph cluster on the blank disks of
the nodes (or those matching **Disks for Ceph**, a regular expression such
as `^sdb$`; with Hangar's node agent the page lists the disks that would
become OSDs), the pool `vm-pool` and the StorageClass `ceph-rbd`. Below 3
nodes it creates nothing unless **Below 3 nodes** is **Allow**. On one node
a failed disk then loses data, and on two nodes Ceph stops while the node of
its only mon is down: see [Small clusters](rook.md#small-clusters).

Once the cluster exists the page says **Created: manage it in Cairn**:
disks, pools and daemon counts are Cairn's from then on, and the creation
inputs here do nothing.

The page also has:

- **Named devices**: instead of **Disks for Ceph**, name the devices of each
  node that become OSDs, one OSD each: `/dev/<vg>/<lv>` for a logical
  volume, `/dev/disk/by-id/<id>` or `/dev/sdX` for a disk. It is the only
  way to give Ceph a logical volume, which must be thick (outside TopoLVM's
  thin pool) and carry no signature:
  `lvcreate -L <size> -n <lv> --wipesignatures y --zero y <vg>`. The disks
  table shows a disk with LVM as "LVM: a logical volume can be named". The
  pool gets one replica per named node, and never more than 3; below 3 named
  nodes the **Below 3 nodes** rule applies to them.
- **Ceph CSI image** (`#csi-image`): Auto picks the cephcsi build from the
  nodes' CPUs (the standard build needs x86-64-v3 on amd64; the other is the
  same version for older CPUs). The page says which build runs and why, and
  the CPU level each node reports.
- **Crash collector** (`#crash-collector`): on or off as the CephCluster has
  it now. **Turn on** / **Turn off** changes the CephCluster itself, like
  Cairn does; k4all set it once (on) and never changes it again.
- **Monitoring** (`#monitoring`): Ceph's metrics and alert rules for a
  Prometheus Operator your cluster runs (k4all ships none), with the labels
  your Prometheus selects by. Without one the page says so before you turn
  it on.
- **CephFS** (`#cephfs`): a shared-files (ReadWriteMany) StorageClass
  `ceph-cephfs`. Not set, it comes with the Ceph cluster that k4all creates;
  **On** creates it on a Ceph cluster that has none. Pods that share a CephFS volume need the
  same `securityContext.seLinuxOptions.level`.

Turning Rook off is refused while a Ceph cluster exists; the page shows the
reason and the steps (move or delete what lives on Ceph in Cairn, then
delete the CephCluster). k4all never wipes disks: before turning Rook on
again, wipe `/var/lib/rook` on every node and the disks the OSDs used.
More in [rook.md](rook.md).

### NFS servers

**NFS storage** installs csi-driver-nfs. Each entry of **NFS servers**
(`#nfs`) becomes a StorageClass named after it, on one export of one
server: shared (ReadWriteMany) filesystem volumes, on which VMs can
move live; Hangar offers them as shared datastores. Turning NFS on also
installs the snapshot controller, if nothing else has installed it already.

- **Add an NFS server**: a name (the StorageClass's), the server (an
  address or a name the nodes resolve) and the share (the export path).
  These three cannot change later: to use another server or export, add a
  new entry. The other fields show their defaults: NFS 4.1 (4.2 and 4.0
  break volumes shared by several pods on a server that exports SELinux
  labels), the folder of each volume (`subDir`), the reclaim policy, what
  the driver does with a deleted volume's folder, the folder's mode, and
  whether the class is the default for VM disks (one class at most). Mount
  options go one per line; `nfsvers=`, `vers=`, Kerberos and `context=` are
  refused. Changing `subDir`, the reclaim policy, on delete or the mode
  recreates the StorageClass; changing the version or the options applies
  to new volumes only.
- **The probe**: k4all checks each server through its class, from two
  nodes, and the table says what it found: owners are numeric (what k4all
  needs), the server sends user names (set its NFSv4 ownership to numeric
  IDs), root is squashed (turn root squash off for the cluster's nodes), the
  server exports SELinux labels (use NFS 4.1), or the server does not answer
  on port 2049. See [nfs.md](nfs.md) for the server side. A probe runs when an
  entry is added or changed; **Probe now** runs it again, for example after
  you fixed the server (an unreachable server is not tried again by
  itself).
- **Remove**: the volumes of a removed entry keep working, and the table
  keeps a row for it while they exist; new volumes can no longer use the
  class. The default class cannot be removed: pick another default first.
- **Turning NFS off** is refused while volumes of `nfs.csi.k8s.io` exist,
  from k4all's classes or others; the switch lists them.

k4all owns every field of these StorageClasses and of their Secrets
`csi-nfs/<name>-mount-options`: change them here, not in another console.
StorageClasses of `nfs.csi.k8s.io` that k4all did not make are left alone.

**Default storage class** (`#default-class`): the class of the claims that
name none. Not set, TopoLVM is the default; pick an NFS server, or
`ceph-rbd` with Rook. k4all annotates the new default before the old one
gives it up. The page shows the class that is the default now, says when
k4all waits for the chosen class to exist, and warns when another
StorageClass is also marked as the default (Kubernetes then uses the
newest).

## Backups

**k4all > Backups** (`/k4all/settings/backup`; Cellar links to it for what
k4all owns) turns Velero on, with Cellar, the backup console. More in
[velero.md](velero.md).

- **Velero backups**: installs Velero and Cellar. Turning it off is refused
  while a backup or a restore runs, and the switch says so. Velero's CRDs,
  what Cellar made and the backups in the storage locations stay.
- **Node agent** (on by default): copies the data of volumes out of the
  cluster. Without it a backup keeps volumes only as snapshots.
- **Volume method**: what a backup does with the data of its volumes, unless
  it says otherwise. *Snapshot, then copy out of the cluster* (the default)
  is a real backup; *Snapshot only* is fast but stays in the cluster's
  storage; *File copy* reads the files from the running pods, without a
  snapshot, so not of one point in time. The two that copy need the node
  agent.
- **Keep backups for**: how long a backup that sets no lifetime is kept, in
  hours and minutes (`720h` is 30 days; empty: Velero's 30 days).

A change of the volume method or of the lifetime restarts the Velero
server, which fails a backup or restore running at that moment. The page
shows the condition `VeleroReady` (for example "no storage location yet")
and, while Headlamp has Cellar's plugin loaded, **Open Cellar**: storage
locations, schedules, backups and restores are managed there. The page reads
only the ClusterConfig and the ReleaseManifest.

## Network

**k4all > Network** (`/k4all/network`) shows how the nodes are wired and
lets you add what a virtualizer calls virtual switches and port groups:

- a **bridge** is a virtual switch (Open vSwitch) on every node, or on the
  nodes you choose. Its **uplink** is a NIC, a bond of NICs, or nothing;
- a **network** is a VLAN, or the untagged network, on a bridge. Nodes can
  have an address on it (storage, live migration), and VMs and pods can
  attach to it: a network for VMs and pods is a **workload network**.

The words are explained in the [glossary](../GLOSSARY.md#the-node-network).

The header names the cluster's pod network (Calico or Cilium); the page
does not change it and works the same with either.

### Topology

Each node is a row. From left to right: its NICs (link, speed, the switch
and port it is plugged into when the switch announces it), a bond if there
is one, the bridge, the networks on it, and who uses each network: the
node itself, with its address, or "VMs and pods". The interface the node
reaches the cluster through (its main interface) is marked **MGMT**, and
its address is shown as the **Main address**. A NIC nothing uses is dashed
and says **Free**. A bridge that is not for a node is not drawn on it.

Point at a box to light up its path and the same network on the other
nodes. Click it for the details (MAC, MTU, addresses, switch port) and for
what you can do there: make a bridge on a free NIC, add a network to a
bridge, edit, test. The details open in a panel on the right, below the
top bar. With many nodes use the filter, "Only nodes that need
attention", **Compact**, and expand or collapse all; nodes wired like an
earlier one start collapsed.

### Before you plug in a new NIC

From v2.8.3 the default route of the main bridge `ovs-bridge` wins over the one of
a new NIC, when the bridge gets its address from DHCP (metric 90). So a new NIC
does not take such a node off the network. The rest of this part is for a node on
an older release, a node with a static address (`ip route` shows the metric 100 for
its default route), and a node without `ovs-bridge`.

A NIC that you add to a running node can take the node off the other networks.
NetworkManager gives a new Ethernet NIC a profile of its own, with DHCP. When
the DHCP server of that network also gives a gateway, the node gets a second
default route, and the new one wins: its metric is about 100, and the one of
the main bridge is 800. Then the node answers only in its own networks, and so
do the API address and the Ingress on it.

So first tell NetworkManager, on that node, to make no profile for new NICs:

```bash
printf '[main]\nno-auto-default=*\n' | sudo tee /etc/NetworkManager/conf.d/90-new-nics.conf
sudo systemctl reload NetworkManager
```

Then plug the NIC in. It gets no address, so it is a free NIC, and you can put a
bridge on it. The profiles that are there already stay as they are. The option
is in the manual page `NetworkManager.conf`.

While the file is there, a NIC that replaces another one gets no profile
either. Before you change the NIC of the main interface, remove the file and
reload NetworkManager.

**When the node is away already**, use its console, or SSH from the new NIC's
network or its own. Find the profile that NetworkManager made for the new NIC
(the column `DEVICE` has the NIC), such as `Wired connection 1`, and delete it.
NetworkManager does not make it again for that NIC:

```bash
nmcli -f NAME,TYPE,DEVICE connection show
sudo nmcli connection delete "Wired connection 1"
```

### Make a bridge

**Bridges → New bridge**, or **Make a bridge on this NIC** from a free NIC
in the topology.

1. Name it (at most 15 characters: it is also the interface name on the
   nodes).
2. **Where**: which nodes get the bridge.
   - **All nodes** (the default): every node, and the nodes that join
     later.
   - **Chosen nodes**: tick the nodes in the map below. A node that joins
     later does not get the bridge.
   - **By label**: for nodes you label yourself, such as `rack=a`. The
     dialog suggests the labels some nodes have and shows which nodes match
     now; nodes that get the label later get the bridge too.

   A bridge whose node selector was written by hand in a way the dialog
   cannot show keeps it: the dialog shows it as written, read only, with a
   link to edit the YAML.
3. **Uplink**:
   - **Choose NICs** is the recommended way when the nodes have a free
     NIC.
   - **The node's main interface** is for nodes with a single NIC. The
     node keeps its address, which moves onto the bridge. This is the
     risky choice: read "Safe changes" below. On a cluster with a virtual
     API address (HA), see "The API address" there too: on control planes
     it can be refused.
   - **No uplink (internal)**: a network inside each node.
4. **On each node**: a map with a row per node and its NICs. Click a NIC to
   use it; lines show the picked NICs going into a bond (two or more NICs,
   with the bond mode) and into the bridge.
   - A NIC that is in use (in another bridge or bond, with an address, or
     the node's main interface) has a lock and cannot be picked; point at
     it to see why. A NIC without link can be picked, with a warning.
   - **Same NICs on every node** (the default): clicking a NIC picks the
     NIC of that name on every node. A node that has no NIC of that name
     is marked in red: set the NICs per node, or take it out of the
     bridge.
   - **Different per node**: a click changes that node only, and each row
     can copy its NICs to every node. A node keeps the NICs of the others
     until you change its own. To give a node the bridge with no uplink,
     use **No uplink on this node** on its row (a node whose NICs you all
     untick is marked in red until you pick some or choose that). Only the
     nodes that differ are written in the bridge.
   - With many nodes, filter by name or show only the nodes with a
     problem. **Compact** folds the nodes that have the same NICs as the
     others and nothing wrong to one line; **Show NICs** opens one.
5. **Review**, then **Apply changes**. The review lists every node: gets
   the bridge, uplink changes, unchanged, bridge removed, or not touched.
   When an edit takes the bridge off a node, its networks leave that node
   too, and the review warns which node addresses it loses.

Bridges k4all did not make (the one of the installation on the main
interface, or one made by hand) are listed as **Adopted**. The
page does not change them, but networks can go on them.

### Make a network

**Networks → New network** starts from what the network is for:
**Workload network** (VMs and pods attach to it; named `workloads` unless
you change it), Storage network, Storage replication, Live migration, or
Custom. That sets its roles and who gets access; you can change
everything.

- **Bridge** and **VLAN** (empty: untagged), optional MTU, subnet and
  gateway. The gateway is never used as a node's default route.
- **Node access**: none, **Static addresses** (type one per node the
  bridge is on, or give a start address and press **Fill**), or **DHCP**.
  Two networks cannot give a node the same address (from v2.8.4): it stays
  with the one that has it on the node, else with the older one, and the other
  says so on that node.
- **VMs and pods can attach**: makes an attachment named after the
  network, in `default` (usable from every namespace) or in the namespaces
  you list. It needs *OVS secondary networks* in Settings → Features; the
  dialog says so when it is off.

After a network that VMs and pods can attach to is created, the page shows
what to paste. The same is behind the `{ }` button of its row:

```yaml
# KubeVirt VirtualMachine
networks:
  - name: workloads
    multus:
      networkName: default/workloads
```

```yaml
# Pod
metadata:
  annotations:
    k8s.v1.cni.cncf.io/networks: default/workloads
```

### Safe changes

Every change of a bridge or a network opens a review: what changes, the
YAML diff as the API server would store it, and a line that says how risky
it is:

- "This does not touch the nodes' main interface", or
- "This changes the interface the nodes use to reach the cluster".

Three things protect the cluster. Each node rolls itself back if it loses
its gateway or the API server after the change. The change goes to one
node at a time and stops at the first failure. And **Undo automatically
unless I confirm within 2 min**: when the change is on every node, a banner
on the Network page (and a line on the Overview) counts down and asks.

- **Keep the change**: the change stays.
- **Undo now**: the last confirmed settings come back at once. A bridge or
  network that was never confirmed is deleted.
- Do nothing, for example because the change cut you off from this
  dashboard: k4all-operator undoes it when the time is over. The banner
  then says the change is being undone, and which nodes do not have the
  settings of before yet, until every node has them.

When the change stops before every node has it (a node failed, or it waits
for Cilium with some nodes done), you have 15 minutes to repair the cause, or
the time you picked if it is longer. The banner says where it stopped and
counts down to when it is undone. If it goes on, the countdown stops, and the
time to confirm starts when the change is on every node. From v2.8.4 the 15
minutes start again only when one more node has the change.

An undo does not wait for a cluster patch that a node was asked for and has
not started (from v2.8.4): the change can be what cut that node off. When the
undo fails on a node, see [A node that cannot be taken
back](#a-node-that-cannot-be-taken-back).

**What the state of a node says** (from v2.8.4), with the reason in words:

| State | The node's network |
|---|---|
| Rolled back | nmstate refused the change, or a check failed after it, and the node has the network it had before |
| Failed | the node did not get the change. When the message says to look at the node's network, the way back may have failed too: do that first |
| Applying, with a number of failed tries | nmstate tries the change again by itself. The message says how to end that sooner: correct the change, or undo it |

For a change of the main interface the confirmation cannot be turned off.
For the others it is on, and you can turn it off or pick another time. On
a cluster whose Cilium k4all manages, moving the main address onto a bridge
also restarts Cilium's agents once: k4all restarts the agent of one node,
waits until it is ready, moves that node's address, and goes to the next
node. You have nothing to run. The nodes after a node that waits for Cilium
wait too. It stops, with every address that has not moved where it was, in
two cases:

- the new agent is not ready after 5 minutes: the node's message has the
  command that shows its log, and the change goes on by itself once the
  agent is ready;
- the agent has not read other changes of Cilium's settings either. A
  restart would activate them, so k4all leaves it to you: the message names
  them, and the command to run when they may take effect.

**The API address.** On an HA cluster kube-vip holds the
cluster's API address on the main interface of a control plane. When a
bridge takes that interface, the API address must go with it:

- with kube-vip and `cluster.ha.interface: auto` (the default), k4all moves
  it, one control plane at a time; the review names the nodes;
- with kube-vip on an interface set by hand, the bridge is refused on the
  control planes: use free NICs, or first set `cluster.ha.interface` to
  `auto` in the ClusterConfig;
- while the ClusterConfig still says `keepalived`, which k4all does not
  support, the page says so and refuses the bridge on the control
  planes: move to kube-vip first, as in [Keepalived to kube-vip](https://github.com/gpillon/k4all/wiki/Keepalived-to-kube-vip).

**A Cilium that k4all does not manage.** If you set Cilium to Unmanaged,
k4all cannot add the bridge to Cilium's devices, and the bridge waits: the
node keeps its address where it is. The Network page then shows the steps
(add the bridge to `devices`, keep `forceDeviceDetection` on, restart
cilium-operator and the agents) with the commands. When you have done them,
click **I added it to Cilium's devices**: k4all then moves the address, one
node at a time. Do not say so before it is true: a Cilium agent that does
not know the bridge stops at its next restart, and the pods of the node
lose their network. The button sets the annotation
`network.k4all.magesgate.com/cilium-device-added: "true"` on the
NetworkBridge.

While a change is applied the tables show which nodes are done, for a
node that failed or was rolled back the message of nmstate, and for a
node that waits, why (not ready, waiting for Cilium...), with an icon for
the kind of reason. Deleting has
no confirmation timer: the dialog says what it removes. A bridge that is
in use cannot be deleted: the dialog lists the networks, the
NetworkAttachmentDefinitions, the virtual machines and the pods on it. When
something takes the bridge after the delete was sent, k4all-operator keeps the
bridge, and the page says what holds it. The delete then
waits. It cannot be taken back: the bridge goes by itself as soon as nothing
uses it. Do not take the finalizer off the object by hand: the bridge is then
removed at once, under what uses it. Neither the page nor the operator can see
a pod whose attachment was deleted while it ran, the pod of a VM included.

Before you delete a network, delete the VMs and pods that are attached to it,
or take them off the network. The k4all-operator waits for the running ones,
and the page says which. If you restart a VM while its network waits
to be deleted, the network can go between the old pod of the VM and the new
one, and the new pod then has no network to attach to.

**A pod or a VM whose bridge or network went away has no network, also after
you make them again.** The VM still shows `Running` and `Ready`. When the
bridge and the network are back, restart the VM (`virtctl restart <vm>`) or
delete the pod so that its controller makes a new one.

**Taking a namespace out of "VMs and pods can attach", or turning it off,** is
not refused. From v2.8.4 the attachment there stays while a pod or a virtual
machine uses it, running or not, and the network's message names them. It goes
when the last one is gone. To end the wait at once, delete the attachment by
hand. Up to v2.8.3 it goes at once, and what uses it cannot start again.

An edit of a bridge's nodes or uplink has no such check: a node that leaves
the bridge loses it, also under the VMs and pods attached there.

### A node that cannot be taken back

From v2.8.5 the banner says when a change could not be undone on every node. The
message has the node, the reason, and what the node has. The other nodes
have the settings of before. Upgrades and changes of the node settings
wait, because a node with a change that nobody confirmed may not be reached
any more after a reboot. There are two ways on:

- **Repair the node, then change the bridge or the network**, for example its
  MTU. A new description is not enough. The nodes are then written again.
  One that is being deleted cannot be changed: remove it from the node, and it
  goes.
- **Accept as it is**: upgrades and node settings go on, with their reboots.
  Nothing changes on the node: it keeps the network that it has. The bridge
  or the network stays *Failed*, and the banner stays without the button,
  until the node is taken back.

With kubectl, take the generation from the banner's message:

```bash
kubectl annotate networkbridge <name> network.k4all.magesgate.com/confirmed-generation=<generation> --overwrite
```

For a network it is `clusternetwork` in place of `networkbridge`. When the API
server refuses the undo, there is no button: k4all tries again by itself, and
an upgrade waits until the undo is written.

The hop of a control plane that runs a release before v2.8.5 does not wait for
such a node. So on a cluster with several control planes, make no change with a
time to confirm while an upgrade to v2.8.5 is on its way, until every control
plane runs it.

### The bridge on the main interface

The **main bridge**, `ovs-bridge`, is on the nodes' main interface and
carries their main address.

**The main bridge that the installation made cannot be edited or removed.**
It is listed as Adopted, read only; networks can go on it. A NetworkBridge
`ovs-bridge` that you make by hand for it is only shown as `Adopted`, and an
edit of it changes nothing on the nodes. Its `spec.mtu` is only for the
networks on it that have no MTU of their own. From v2.8.4 the bridge's message
says when it is more than the bridge's uplink has, and which value to set:
larger packets are lost until then.

On a cluster installed without the main bridge you can add it here, and it is
then a bridge like the others:

- **Delete** gives the main address back to the NIC, one node at a time.
  Each node loses the address for a moment. You type the name of the bridge
  to confirm. VMs and pods can then no longer attach to the nodes' own
  network.
- **Add the bridge on the main interface** makes it, with the
  confirmation timer. The button is there when no bridge is on the main
  interface.
- On a cluster with kube-vip and several control planes, another one takes
  the API address before the network of the node that holds it changes (from
  v2.8.6). The address is away for some seconds. With one control plane, or
  when no other one is ready, it can be away for up to about 25 seconds, when
  the bridge goes and when it comes back: kube-vip's lease has to run out.
  `kubectl` and this page then fail for a moment.

### Tests

**Tests → Run a test** checks that the nodes really talk on a network:
every node pings every other one, and the extra targets you name (the
gateway is filled in). It can also **probe a VLAN before anything is
configured**, on a bridge or on a free NIC: useful to see that the switch
passes the VLAN before you build on it. Give an **MTU** to check that
jumbo frames pass whole. A probe's temporary address must be one nobody
has: not a node's own, not a node's default gateway, and not the one of
another node of the test; the dialog refuses it.

The result is a table of who reached whom, with loss, round-trip time,
the MTU result and the MAC address that answered, then the targets and a
summary in words. A test with a single node has no one to ping but its
targets, so it shows only those. A test leaves nothing on the nodes. There is a test
button on every network and bridge too.

### Firewall

The **Firewall** tab is about the firewall of the nodes themselves
(firewalld), for services that listen on a node's own address, such as
Ceph on the host network or an NFS server.

- For each node it shows whether firewalld runs and, per zone, the
  interfaces and the open services and ports. On a node without firewalld
  it says "firewalld is not running: every port is open"; rules have
  nothing to do there, and that is not an error.
- **Open ports** makes a rule: ports (presets for Ceph monitors, Ceph
  OSDs, NFS and iSCSI), who may connect (anywhere, a network of the
  Networks tab, or subnets), and which nodes (all, chosen ones, or by
  label).
- k4all only opens ports here; it never closes one. Deleting a rule stops
  k4all opening its ports; a port something else opens stays open.
- Rules made by a console (for example "made by cairn") are shown so you
  see every opening in one place. They are read only: the console owns
  them.
- A rule k4all cannot apply (for example its network has no subnet) is
  Failed with the reason, and the nodes keep the openings they have. A
  node that is not ready waits, and the rule says so for that node.

Whether firewalld runs at all is chosen at installation.

### Advanced

The **Advanced** tab lists what is behind bridges and networks: nmstate's
policies, what each node made of them, and the network attachment
definitions, marked as made by k4all or not, with their YAML. Read only.

## Fixes for drains: Settings → Upgrades

**Settings → Upgrades** sets the mode of each fix the operator can apply
before a drain, for upgrades and the node-settings rollout alike: *auto*,
*ask* (the default) or *off*. *auto* is offered only for the fixes the
catalog allows it (a fix that creates a volume, changes a workload's size or
turns a budget's guarantee off always asks). Waiting for Ceph to be healthy
is built in. An entry the page does not know is shown read-only. The Node
settings page lists what holds the rollout's drain with the same fixes.

## Settings that need a newer operator

Each k4all release brings the addon and the k4all-operator that belong
together. When the operator in the cluster is older, because its component is
`Unmanaged` for example, a page that needs a newer one says which, and is
read-only.

## The CNI and the bridge on the main interface

**Settings → Networking** shows the CNI that runs: what the operator finds in
the cluster, not what the ClusterConfig asks for.

The CNI is chosen at installation. When someone changes
`networking.cni.type` on a running cluster, k4all-operator refuses the
change and removes nothing. The page shows the reason, and **Put the type
back** changes the setting back; review and apply it as any other change.

`features.ovsBridge.enabled` only says what the installation starts with: with
or without the bridge on the nodes' main interface. A later change is refused,
and **Settings → Features** shows it with a button that sets the field back.
The main bridge of an installation cannot be changed or removed: see
[The bridge on the main interface](#the-bridge-on-the-main-interface).

*OVS secondary networks* can be turned off from k4all-operator v0.9.0. The
operator takes Multus's configuration off the nodes, one after the other, and
then removes Multus and OVS CNI; the card names the nodes that are not done.
While a pod, a VM or a network attachment made by hand uses a secondary
network, or a node is not Ready, it keeps them, and removes them as soon as
nothing holds them. The card shows what does, and **Turn it back on** sets the
field back. Until then the Overview and the Network page show secondary
networks as on, because they are.

With k4all-operator v0.8 the switch stays on once Multus is installed. When
someone sets `features.ovsCni.enabled` to `false` in another way, the operator
refuses the change until the field is `true` again. What would happen without
that refusal:
[Turned off: no new pod starts](networking.md#turned-off-no-new-pod-starts).

## Applications: Galleria

[Galleria](https://github.com/kalik1/galleria) is an application store in
Headlamp's sidebar. It finds charts on Artifact Hub and in your own
repositories, and operators in OLM's catalogs, and installs them with Helm,
with Argo CD (the Argo CD feature), or as a commit to a Git repository that
Argo CD follows; what already runs can be saved to Git. It is optional:
turn on **Application store (Galleria)** in **Settings → Features**, or set
it in the ClusterConfig:

```yaml
spec:
  features:
    galleria:
      enabled: true
```

Headlamp restarts to load or unload the plugin, and the page reloads.

**Hosted clusters (Cloister)** sits next to it, and turns on
`features.cloister` the same way (see [Cloister](cloister.md)). Cloister's boot
server for physical machines has its switch on the page **Add node**.

The feature is the plugin only. By itself Galleria changes nothing in the
cluster: its backend, the hub (Helm releases, private chart repositories,
Git commits), and OLM are installed from its **Setup** page, when someone
asks, and every change is shown before it is made. Turning the feature off
removes the plugin from Headlamp at once; what was installed with Galleria,
its hub and OLM stay (remove them from its Setup page first, if you want
them gone). Galleria leaves k4all's own components to k4all and takes the
cluster's ingress domain for the web addresses of what it installs. Its
roles for users other than admin (`galleria-viewer`, `galleria-installer`,
`galleria-admin`, `galleria-credentials`) come with the hub, or from
`galleria-roles.yaml` of its release.

## Users other than admin

The admin token can do everything. For other users there are three
ClusterRoles in
[`headlamp-plugin/distribution/rbac.yaml`](../headlamp-plugin/distribution/rbac.yaml).
k4all does not install them: take the file and apply it. It gives no role to
anybody. The bindings at its end are examples in comments: to use one, copy it
without the `# ` to a file of your own, put your group or user in it, and apply
that file too.

The file of v2.8.5 and before gives `k4all-editor` and `k4all-upgrader` to every
member of a group `k4all-ops` when it is applied as it is. Those bindings stay
until you delete them:
`kubectl delete clusterrolebinding k4all-editor-ops k4all-upgrader-ops`.

| Role | Can |
|---|---|
| `k4all-viewer` | see every page (with read access to the KubeVirt CR, StorageClasses, StorageProfiles and CephClusters, and to nmstate's objects and the network attachment definitions for the Network page) |
| `k4all-editor` | also change settings, overrides, management, re-apply, and switch Ingresses to traefik; make, change and delete bridges, networks and firewall rules, run tests, keep or undo a network change |
| `k4all-upgrader` | also start, pause, resume, stop and retry upgrades; check again, approve fixes, accept, put back now (and read the ClusterConfig) |

Controls a user may not use are disabled, with the reason; the buttons
of the fixes are not shown at all. Settings → Upgrades and the rollout's fixes
need `k4all-editor`. The crash collector's Turn on / Turn off needs `patch`
on the CephCluster (Cairn's `cairn-editor`, or the admin token).

## Updates of the plugin itself

The plugin is part of the k4all release, like every component: a release
that brings a new version updates Headlamp during the release sync. Reload
the page afterwards. Developer notes: `headlamp-plugin/DESIGN.md` and
`headlamp-plugin/DISTRIBUTION.md`.

## The login token

`headlamp/headlamp-admin-token` has the token of the admin. A control plane shows it at each login of root, with the
addresses of the dashboard. To read it, or to make one that ends by itself:

```bash
kubectl get secret headlamp-admin-token -n headlamp -o jsonpath='{.data.token}' | base64 -d
kubectl -n headlamp create token headlamp-admin
```

The login message is `/usr/local/bin/k4all-login-info`. The block `K4ALL HELPER` in `/root/.bash_profile` calls it.
`k4all-login-info.service` puts a changed block back at each boot. A block that you delete stays away.

## A Headlamp from 1.x

A cluster restored from 1.x keeps its Headlamp, `Unmanaged` like the other components that the restore found. So it has
no k4all section, and its token is in `headlamp/admin-user`. Headlamp keeps no state of its own, so k4all can take it
over:

```bash
kubectl patch releasemanifest k4all --type merge \
  -p '{"spec":{"components":{"headlamp":{"management":"Managed"}}}}'
```

The operator upgrades the same Helm release, with the k4all addon. NodePort 32323 and the Secret `headlamp/admin-user`
stay, and `headlamp/headlamp-admin-token` comes next to it. When the component is Failed with `not taking over: …`,
carry or accept the values that it lists: see [To hand Cilium to
k4all](networking.md#to-hand-cilium-to-k4all-from-v271), step 4.
