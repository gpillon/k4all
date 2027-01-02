# Distributing the k4all Headlamp plugin

## How it ships

The built plugin is a small OCI image,
`ghcr.io/gpillon/k4all-headlamp-plugin:<version>`, pinned per k4all release in
the `headlamp` component of `bootc/overlay/usr/local/share/k4all-release.yaml`.
An initContainer copies it into an `emptyDir` that Headlamp sees as
`/headlamp/plugins/k4all-headlamp-plugin`. A k4all release that bumps the tag
upgrades the plugin through the normal ReleaseManifest sync. **No operator
change is needed.** k4all v2.4.0 pins plugin 0.1.2 (changelog below).

| File | What |
|---|---|
| `Containerfile` | the image: multi-stage, builds the plugin on the build platform, final stage busybox (uid 100:101) with `/plugins/k4all-headlamp-plugin/{main.js,package.json}` |
| `.github/workflows/headlamp-plugin.yaml` | CI: lint, tsc, tests, build, helm check on every change; the image on a `headlamp-plugin-v<version>` tag |
| `distribution/v2.4.0-headlamp-values.patch` | the change to `k4all-release.yaml` (headlamp values) and to `test_image_contract.py` for the v2.4.0 release commit |
| `distribution/test-helm-template.sh` | renders the Headlamp chart of a k4all-release.yaml with its headlamp values and checks the plugin wiring |
| `distribution/values-imagevolume.yaml` | the alternative wiring as an image volume (same image) |
| `distribution/rbac.yaml` | `k4all-viewer`, `k4all-editor`, `k4all-upgrader` ClusterRoles for non-admin users |

## How Headlamp 0.46.0 loads plugins (checked)

- `helm show chart headlamp --repo https://kubernetes-sigs.github.io/headlamp/ --version 0.46.0`:
  `appVersion: 0.46.0`; the Deployment runs `ghcr.io/headlamp-k8s/headlamp:v0.46.0`.
- k4all sets `config.pluginsDir: /headlamp/plugins`, rendered as
  `-plugins-dir=/headlamp/plugins`. Every sub-folder with `main.js` and
  `package.json` is a plugin.
- The plugin API to build with is the `@kinvolk/headlamp-plugin` version
  Headlamp v0.46.0 carries in its own tree: **0.14.0**
  (`plugins/headlamp-plugin/package.json` at tag v0.46.0). Headlamp loads a
  plugin only if the `@kinvolk/headlamp-plugin` version declared in the
  plugin's `package.json` (`devDependencies`) satisfies `>=0.8.0-alpha.3`, so
  the image ships `package.json` next to `main.js`.
- In Headlamp's image, `/headlamp/plugins` is whatever `.plugins` folder was in
  its build context (nothing in the official image); the bundled plugins live
  in `/headlamp/static-plugins`. Mounting a sub-folder of `/headlamp/plugins`
  hides nothing and leaves the folder usable by other plugins or the chart's
  `pluginsManager`.
- The chart passes `initContainers`, `volumes` and `volumeMounts` through
  unchanged; `values.schema.json` accepts them.
- In-cluster, Headlamp loads every plugin of `pluginsDir` for every user (no
  per-user enable list in web mode) and does not watch the folder; a new
  plugin version arrives with a new pod, which is exactly what a values change
  produces.

## The image

```bash
# from headlamp-plugin/
podman build -f Containerfile --build-arg PLUGIN_VERSION=0.1.2 \
  -t ghcr.io/gpillon/k4all-headlamp-plugin:0.1.2 .
```

- Stage 1 (`node:22-alpine`, on the build platform): `npm ci` from the
  lockfile, `npm run build`. The JavaScript is architecture independent.
- Stage 2 (`busybox:1.37-musl`, per target platform, about 1.5 MB plus the
  plugin's 240 kB): the plugin files and a default command that copies them.
  `busybox` is only there for `cp`; for the image-volume variant the files
  alone would do (a `scratch` image), but one image serving both keeps the
  switch a values-only change. The final stage runs nothing, so the
  multi-arch build needs no emulation.
- Labels: OCI title/source/version/license plus
  `io.k4all.headlamp-plugin.version` and `.path`.
- No `:latest`: each k4all release pins its version, and a contract test
  (`test_headlamp_carries_the_pinned_k4all_plugin`) refuses anything but a
  release tag.

## Release flow

1. Bump `plugin/package.json` `version` (semver of its own, 0.1.0 first) in
   the change that needs it.
2. Tag `headlamp-plugin-v<version>` (e.g. `headlamp-plugin-v0.1.2`) on that
   commit and push the tag. `.github/workflows/headlamp-plugin.yaml` runs the
   checks, then builds and pushes
   `ghcr.io/gpillon/k4all-headlamp-plugin:<version>` for amd64 and arm64 and
   prints the reference and digest in the run summary. The tag must match
   `package.json`, or the job fails. A manual run (`workflow_dispatch` with a
   `version` input) does the same from any branch, e.g. for a lab build:
   `gh workflow run headlamp-plugin.yaml --ref <branch> -f version=0.1.2`.
3. The k4all release commit pins that tag in `k4all-release.yaml`. **The
   image must exist before the release reaches a cluster**: otherwise the
   Headlamp pod stays in `Init:ImagePullBackOff` after the sync.

**A candidate** (`0.7.0-rc.1` was the first) goes the same way: bump
`package.json` to `X.Y.Z-rc.N`, tag `headlamp-plugin-vX.Y.Z-rc.N`, and pin it
only on the branch of a rehearsal
([a rehearsal with a test build](../docs/releasing.md#a-rehearsal-with-a-test-build)):
a k4all release refuses a prerelease pin. Then bump to `X.Y.Z` and tag again, also
when nothing else changed: the tag must match `package.json`.

Release ladder: a plugin bump is a component change of headlamp with no
migration, so it fits a patch release (`v2.Y.z`). A plugin that needs new
CRD fields ships in the release that ships the operator with those fields;
the plugin also checks the operator version itself (DESIGN.md 4.1), and it
writes with `fieldValidation=Strict`, so a mismatch shows as "upgrade k4all
first" instead of silently dropped settings.

Headlamp chart bumps: check the `@kinvolk/headlamp-plugin` version in the new
Headlamp tag (`plugins/headlamp-plugin/package.json`), bump the
devDependency, run lint/tsc/tests/build, then `test-helm-template.sh`
against the release file with the new chart version.

| k4all | operator | Kubernetes | Headlamp chart / app | headlamp-plugin API | plugin |
|---|---|---|---|---|---|
| v2.4.0 | v0.5.0 | 1.35 | 0.46.0 / v0.46.0 | 0.14.0 | 0.1.2 |
| v2.7.0 | v0.6.0 | 1.36 | 0.46.0 / v0.46.0 | 0.14.0 | 0.2.0 |
| v2.7.1 | v0.6.1 | 1.36 | 0.46.0 / v0.46.0 | 0.14.0 | 0.2.1 |
| v2.7.2 | v0.7.0 | 1.36 | 0.46.0 / v0.46.0 | 0.14.0 | 0.3.0 |
| v2.7.3 | v0.7.1 | 1.36 | 0.46.0 / v0.46.0 | 0.14.0 | 0.3.1 |
| v2.7.4 | v0.7.2 | 1.36 | 0.46.0 / v0.46.0 | 0.14.0 | 0.3.2 |
| v2.7.5 | v0.7.3 | 1.36 | 0.46.0 / v0.46.0 | 0.14.0 | 0.4.0 |
| v2.7.6 | v0.7.4 | 1.36 | 0.46.0 / v0.46.0 | 0.14.0 | 0.5.0 |
| v2.7.7 | v0.7.5 | 1.36 | 0.46.0 / v0.46.0 | 0.14.0 | 0.6.0 |
| v2.7.8 | v0.7.5 | 1.36 | 0.46.0 / v0.46.0 | 0.14.0 | 0.6.0 |
| v2.8.0 | v0.8.0 | 1.36 | 0.46.0 / v0.46.0 | 0.14.0 | 0.7.1 |
| v2.8.1 | v0.8.1 | 1.36 | 0.47.0 / v0.47.0 | 0.14.0 | 0.7.1 |
| v2.8.2 | v0.8.2 | 1.36 | 0.47.0 / v0.47.0 | 0.14.0 | 0.7.2 |
| v2.8.3 | v0.8.3 | 1.36 | 0.47.0 / v0.47.0 | 0.14.0 | 0.7.2 |
| v2.8.4 | v0.8.4 | 1.36 | 0.47.0 / v0.47.0 | 0.14.0 | 0.7.3 |
| v2.8.5 | v0.8.5 | 1.36 | 0.47.0 / v0.47.0 | 0.14.0 | 0.7.4 |
| v2.8.6 | v0.9.0 | 1.36 | 0.47.0 / v0.47.0 | 0.14.0 | 0.8.1 |

## Changelog

### 0.8.1

For k4all v2.8.6, in place of 0.8.0.

- Add node: after the installer stopped before it wrote, for a registry that the
  machine cannot reach for one, the page no longer says that the disk can be
  partly written.
- Settings: the help of the proxy fields says what uses the proxy of the cluster
  from v2.8.6.

### 0.8.0

For k4all v2.8.6 (k4all-operator v0.9.0). With an older operator the pages do
not offer what it does not know.

- **Add node**, a new page: a machine becomes a worker or a control plane, with
  a file beside a k4all ISO, with a command that is typed on it, or, when it
  waits in Cloister, from the page itself (gpillon/k4all#554, #559, #560, #561).
- The app bar says on every page of the cluster that a new release is there,
  with a link to Upgrades. A cross puts it away for that release
  (gpillon/k4all#656).
- Settings > Ingress: the ingress domain. The page no longer writes
  `ingress.nginx`, and warns while the ClusterConfig still has it.
- Settings > Features: **OVS secondary networks** can be turned off. The card
  names what still holds them.
- Node settings: **Try again** for a fix that failed and for a node that was
  rolled back.
- Upgrades and node settings: an Accept is for the pod or the VM that the card
  shows, by its `uid`. A VM that nothing makes again has a card of its own.
- Overview and Components: until the operator has looked at a new release, they
  say so, and do not show the status of the one before
  (gpillon/k4all-operator#216).
- The review of a new Traefik address names the host that the dashboard moves
  to, and no longer says that it keeps the old one. The review no longer says
  that Headlamp's Ingress loses its other names.

### 0.7.4

For k4all v2.8.5 (k4all-operator v0.8.5).

- Network: a change that a node could not take back (`RevertFailed`) has its
  own banner, with the operator's message and **Accept as it is**. Upgrades and
  the node settings wait until then. An older operator never reports it.
- Upgrades and node settings: for a finding that blocks, an approval of
  `acknowledge` counts only with `decision: Accept`. The card says so, and
  offers Accept again, also for an Accept that is older than its pod. An
  operator before v0.8.5 still takes an approval without a decision.
- Node settings: the page speaks of a drain only where there is one, and says
  that settings with too little room are refused (gpillon/k4all#490).

### 0.7.3

- Upgrades: a text for a target with an older Kubernetes (`OlderKubernetes`),
  and for the findings about etcd and Rook of k4all-operator v0.8.4
  (`EtcdMemberAway`, `RookUpdateStalls`).
- No Accept for a finding whose fix is applied already. In its place the page
  says how to go on without the fix, for upgrades and for the node settings
  (gpillon/k4all#521).

### 0.7.2

- Settings > Storage: a DVD drive says "DVD drive: skipped" in the list of
  disks, and a device with no size says "no medium: skipped". Before, an
  empty DVD drive "becomes an OSD" (gpillon/k4all#390).

### 0.7.1

For k4all v2.8.0 (k4all-operator v0.8.0), in place of 0.7.0.

- The Network page's command that restarts a Cilium k4all does not manage
  ends on a cluster of one node too. It waited ten minutes for a rollout of
  cilium-operator that cannot end there, and then did not restart the agents.
  The new command is also the repair for someone who ran the old one.

### 0.7.0

For k4all v2.8.0 (k4all-operator v0.8.0). With an older operator the pages
work as in 0.6.0, but for the warning on OVS secondary networks, the main
bridge and the delete of a bridge (below).

- **Cluster patches** on the Upgrades page: releases that change only the
  cluster's components are marked "cluster patch, no reboot". The review says
  which steps reboot nodes. The progress has one box for the cluster step,
  with the reason of a wait, an answer it waits for, a hold or a failure. The
  cluster's release and the nodes' release are shown when they differ.
- **The CNI**: Settings shows the CNI that runs, says why a change is refused,
  and puts the setting back. No text promises a change node by node any more.
  Where the operator can switch the CNI (`status.cniSwitch`), the report, the
  approval and the progress of the switch.
- **The bridge on the main interface** (`ovs-bridge`): the switch in Settings,
  which promised a change, is gone. The bridge that the installation made
  cannot be changed or removed in this version: the Network page shows it as
  Adopted, read only. On a cluster installed without it, the Network page can
  add it, and then edit and delete it.
- **OVS secondary networks** cannot be turned off once Multus is installed: the
  operator refuses it on a running cluster (condition `SecondaryNetworks`). The
  card shows the reason and turns the switch back on. With an operator before
  v0.8.0 the switch works as before, with a warning: Multus's CNI configuration
  stays on every node, and then no new pod starts.
- **The delete of a bridge** first looks for the networks, attachments, VMs
  and pods on it, and is not sent while there is one. With an operator before
  v0.8.0 it is also not sent when a list cannot be read. A delete that the
  operator holds (condition `InUse`, on a bridge or a network) says what holds
  it.
- keepalived is not supported from k4all v2.8.0: the pages say so, with the
  way to kube-vip.
- The readiness text for a VM that a drain may preempt: it stays down until
  room frees on its own node (#226).

### 0.6.0

For k4all v2.7.7 (k4all-operator v0.7.5). The new page is gated on the
kinds being served, not on the operator's number; with an older operator
it says what is missing and shows the topology read only.

- **Network** (`/k4all/network`, in the sidebar between Upgrades and
  Settings), for the kinds NetworkBridge, ClusterNetwork, NetworkTest and
  FirewallRule:
  - **Topology**: every node from its NICs to the workloads (NIC → bond →
    bridge → network → who uses it), the main interface marked MGMT, free
    NICs offered for a bridge, state by colour, icon and word, a details
    panel, filter and compact mode for many nodes.
  - **Networks** and **Bridges**: tables with create, edit and delete.
    Networks start from a purpose (workloads, storage, replication, live
    migration); static node addresses fill from a start address; after
    creation the snippets for a VM and a pod. Bridges offer free NICs
    first and the node's main interface second; other bridges show as
    Adopted, read only.
  - **Safe changes**: the review says whether the change touches the
    nodes' main interface, names the three protections, and writes
    `network.k4all.magesgate.com/confirm-timeout` (fixed on for a risky
    change). While a change waits, a banner on every tab and a line on the
    Overview count down, with **Keep the change** and **Undo now**.
  - A bridge on a control plane's main interface: the review says that
    k4all moves the cluster's API address with it (kube-vip); with
    keepalived (not supported from k4all v2.8.0), or an interface set by
    hand, the form refuses it and says what to do instead.
  - Where k4all does not manage Cilium, a bridge that takes the nodes'
    address waits; the page shows the steps, and **I added it to Cilium's
    devices** writes `network.k4all.magesgate.com/cilium-device-added`.
  - Why a node waits or failed is an icon and a few words from the
    operator's `status.nodes[].reason`, next to its message.
  - **Interfaces**, **Tests** (a node × node result table, probes of a
    VLAN before anything is configured), **Firewall** (firewalld per
    node, rules that open ports, console-owned rules read only) and
    **Advanced** (nmstate policies, enactments, attachment definitions).
- Without the operator's inventory (`NodeConfig.status.network`) the page
  reads nmstate's NodeNetworkState and leaves out the interfaces the CNI
  makes for pods (Calico's and Cilium's alike).
- Settings → Features: the OVS bridge card links the Network page. The
  node's page gets one line about its wiring.
- **RBAC** (`distribution/rbac.yaml`): `k4all-viewer` reads the four new
  kinds, nmstate's states, policies and enactments, and the network
  attachment definitions; `k4all-editor` also creates, patches and deletes
  the four kinds. Apply the file again on clusters that use these roles.

### 0.5.0

For k4all v2.7.6 (k4all-operator v0.7.4); with an older operator the new
switches say they need k4all-operator v0.7.4 (k4all v2.7.6), are read-only
and write nothing.

- Settings → Features (k4all#270): **Hosted clusters
  (Cloister)**, `features.cloister`, and **Application store (Galleria)**,
  `features.galleria`, each a switch of the ClusterConfig like Velero's.
  Cloister's card lists Cloister and its engine, is Ready when both are
  installed, and says what k4all-operator keeps while hosted clusters
  exist when it is turned off. Galleria is a Headlamp plugin and nothing
  else: On, Will be loaded or Will be unloaded, and turning it off says
  that what Galleria installed stays.
- The components with the gate `cloister` belong to the Cloister feature,
  no longer shown as an unknown feature gate.
- Settings → Networking: a **Load balancer (MetalLB)** panel wherever
  MetalLB runs (Calico, or Cilium with a dedicated ingress IP): Automatic,
  On or Off for `networking.loadBalancer.announceFromControlPlane`;
  Automatic takes the field away. The review says the three values in
  words.
- No new permission: the switches write only the ClusterConfig.

### 0.4.0

For k4all v2.7.5 (k4all-operator v0.7.3); with an older operator the
Backups page says it needs k4all-operator v0.7.3 (k4all v2.7.5), is
read-only and writes nothing.

- Settings → Backups (`/k4all/settings/backup`, k4all#231): Velero
  (`features.velero`) in the editor shell of the other settings pages. The
  Velero switch, which installs Velero and Cellar, says what turning it off
  keeps (the CRDs, Cellar's objects and every backup) and shows the
  operator's refusal while a backup or restore runs; the node agent
  (absent = on); the default volume method (Snapshot, then copy;
  Snapshot only; File copy) in plain words; how long backups are kept (a
  Go duration); the `VeleroReady` condition in words, every reason the
  operator sets (`NotInRelease`, `InstallFailed`, `NotManaged`,
  `UninstallRefused`, `VeleroUninstalling` among them). The review says
  that a change of the defaults, or of the node agent when no method is
  set, restarts the Velero server.
- **Open Cellar** shows only while Headlamp has Cellar's `/backup` route.
  The Settings page links Backups, the sidebar lists it, and the Overview
  has a Velero line with Cellar's link.
- Components: `velero` and `cellar` in the Backup category; the snapshot
  controller comes with Velero too.
- No new permission: the page reads only the ClusterConfig and the
  ReleaseManifest.

### 0.3.2

For k4all v2.7.4 (k4all-operator v0.7.2). Needs no operator change.

- Upgrades: the Nodes table's "Latest hop" reads "running for" only for a
  node that drains or upgrades. A node Done, Failed or waiting whose
  status has a start but no `completedAt` (k4all-operator v0.7.1 and
  older do not always write it: a node done while the next one runs, the
  nodes of a stopped upgrade) reads "—" where 0.3.1 counted "running for"
  up from its start (k4all#207). k4all-operator v0.7.2 writes it in both
  cases (k4all-operator#120), so these nodes read "took N min"; entries an
  older operator left open keep "—".

### 0.3.1

For k4all v2.7.3 (k4all-operator v0.7.1). With k4all-operator v0.7.0
the Retry of a failed fix stays as in 0.3.0; the rest needs no operator
change.

- Components: kube-vip with control plane HA `none` (or `keepalived`, which
  k4all v2.8.0 no longer supports) is Off, "Not used: control plane HA is
  none.", and no longer under Needs attention. With HA `kubevip` it stays Unmanaged with an info pill: the
  release keeps it Unmanaged by design, since each control plane writes
  its static pod (k4all#190). A component the user set Unmanaged keeps
  its warning.
- Upgrades: **Retry** on a failed fix's card retries that fix only, with
  k4all-operator v0.7.1 (capability `retryRemediation`): it writes the
  record's id into `k4all.magesgate.com/retry-remediation` (a merge patch
  with the `resourceVersion` read, read again on a conflict), never the
  wide `retry`. A card whose record is not found has no Retry. The
  node-level Retry is unchanged (k4all-operator#100).
- A removal k4all-operator refuses reads as refused: from k4all-operator
  v0.7.1 a component whose state is Unmanaged is not removed ("switch it
  to Managed first"). The Overview banner says "k4all-operator does not
  remove X", the row and the component page "Removed, but not
  uninstalled: …". The management dialog no longer offers Removed for a
  component whose state is Unmanaged, with every operator version
  (k4all-operator#104).
- Upgrades: "Before you upgrade" says "No release ahead" for a check with
  no release (k4all-operator v0.7.1 sends release "" when none is ahead),
  where 0.3.0 printed "For " and a blank (k4all-operator#112).
- Components: an Unmanaged component no longer reads "Installed: not
  installed". k4all-operator keeps no installed version while it does not
  manage a component, so its page says "not tracked while Unmanaged" and
  the table "not tracked" (a removal refused included); an Unmanaged
  component that is not used keeps the release version (k4all#202).
- Upgrades: while an upgrade stops (Stop clears the target), the heading
  says what k4all-operator still does ("Stopping: putting fixes back",
  "Stopping: <node> finishes its hop") instead of "v2.7.3 → ?", the pill
  reads Stopping, and Pause, Stop and the progress bar are gone. A node
  shows Done only in the hop under way or when it runs the target: with no
  hop the operator writes Done for every node, so a node that never hopped
  no longer reads Done after a Stop (k4all#203).
- Upgrades: a fix k4all-operator would apply for the next node, but not
  while something else holds it, is listed under "What holds" as "An
  approved fix waits" (or "An automatic fix waits"), with what it waits
  for. After Retry on one of two failed fixes of a node the retried fix
  (its record dropped) no longer vanishes from the page, and the page does
  not rely on the "retry asked" chip, which lasts as long as the
  annotation (k4all#204, k4all-operator#110).

### 0.3.0

For k4all v2.7.2 (k4all-operator v0.7.0); with an older operator nothing
new is shown or written (DESIGN.md 3.11).

- Upgrades: "Before you upgrade" (the readiness report per node, Check
  again), its first step in the start review with the fixes to pre-approve
  and "Approve all safe fixes", the live blockers of a node with Apply fix
  and Accept, "What k4all changed" with Put back now, the `Blocked` and
  `RulesInvalid` conditions, the note on the node that runs this page;
  "ask also for disruptions" (`spec.drain.confirmDisruptions`). The new
  node reasons (DrainBlocked, WaitingForApproval, Remediating, Restoring,
  RestoreFailed) have their guidance; Retry also retries a failed restore.
  The drain texts are read only without structured blockers.
- Settings → Upgrades: the mode of each remediation
  (`spec.upgrades.remediations`), `auto` only where the catalog allows it.
- Node settings: the rollout's blockers with Apply fix and Accept
  (`spec.nodes.rollout.approvals`), and its records.
- The CNI switch and the OVS bridge toggle wait for k4all-operator v0.8.0
  (0.2.x gated them on v0.7.0, which does not have them).
- Optional read: pods in `headlamp`, for the node this page runs on.
- Storage (k4all#135): named OSD devices per node, logical volumes included
  (`features.rook.storage.nodes`; the disks table shows a disk with LVM as
  "can be named"), the Ceph CSI image (`features.rook.csi.imageVariant`)
  with `RookCSIImage` in words, the crash collector as the CephCluster has
  it with Turn on / off (a JSON Patch on the CephCluster, never the
  ClusterConfig), monitoring (`features.rook.monitoring`, the Prometheus
  Operator check, labels) with `RookMonitoring`, CephFS
  (`features.rook.filesystem.enabled`) with the SELinux limit.
- Virtualization: the Hangar guest bridge switch
  (`features.virt.hangar.guestBridge`).
- Storage (k4all#128): NFS storage (`features.nfs.enabled`, with the
  uninstall guard's reason; on a cluster without virt or Rook it brings the
  snapshot controller), the NFS servers (`features.nfs.classes`: add, edit,
  remove, checked as the CRD checks them; server and share fixed per
  entry), the probe results in words with Probe now (the ClusterConfig
  annotation `k4all.magesgate.com/nfs-probe`), and the default StorageClass
  (`spec.storage.defaultClass`; absent, TopoLVM stays the default). Before
  k4all-operator v0.7.0 the section says it needs k4all v2.7.2 and writes
  nothing. No new RBAC: it reads StorageClasses, and no Secret.
- `k4all-upgrader` reads the ClusterConfig (the Upgrades page said "No
  ClusterConfig" without it). The crash collector switch needs `patch` on
  the CephCluster (Cairn's `cairn-editor`); without it the page shows the
  value.

### 0.2.1

For k4all v2.7.1.

- Node settings: with Virtualization on, while the CPU manager is static
  (saved or being edited) and the KubeVirt CR does not run KubeVirt's
  `CPUManager` gate, the CPU manager row says that VMs with dedicated CPUs
  need the gate, with a link to the Virtualization page's
  `#feature-gates` (k4all#111). On KubeVirt 1.9 the gate is Alpha and off
  by default, and without it those VMs stay unschedulable. The page reads
  the KubeVirt CR as the Virtualization page does: no new RBAC, and nothing
  shown when the CR cannot be read. The CPU manager help names the gate too.

### 0.2.0

For k4all v2.7.0 (k4all-operator v0.6.0); the pages are read-only with an
older operator.

- New pages with stable routes, linked from Hangar and Cairn:
  `/k4all/settings/virtualization` (`#feature-gates`, `#vm-state`,
  `#metadata`), `/k4all/settings/nodes`, `/k4all/settings/storage`.
- KubeVirt gates from Hangar's gate tables (generated copy,
  `src/model/gateTables.ts`), owned by k4all vs set elsewhere from the
  KubeVirt CR annotations; VM state StorageClass; Hangar node agent;
  metadata service.
- Node settings with the plan before saving and the rollout with Pause /
  Resume; hugepage memory per node; reserved CPUs per node.
- Rook/Ceph: switch, creation inputs, disks per node, "created, manage it in
  Cairn", turning it off.
- Settings: links to the pages, `PodNetworkOverlap` banner. Components: the
  v2.7.0 components' categories, kubevirt-manager Removed with what was
  kept; re-applied components include cdi, kubevirt-manager and the Rook
  charts. Overview: Hangar/Cairn, Rook, the rollout, refused uninstalls and
  waits.
- The CNI switch and the OVS bridge toggle wait for k4all-operator v0.7.0
  (0.1.2 gated them on v0.6.0, which does not have them).
- RBAC: the viewer and editor roles read the KubeVirt CR, StorageClasses,
  StorageProfiles, CephClusters and the kubevirt-manager leftovers.
- Blocked drains (k4all-operator v0.5.8, k4all#99): a node the operator
  does not cordon because of a budget that allows no disruption or pods
  that declare no controller gets what to do, a `kubectl delete pod` per
  pod and the docs sections, on the Upgrades page and in the node-settings
  rollout (DrainBlocked).

### 0.1.2

For the shorter ladder: Traefik replaces ingress-nginx in k4all v2.4.0,
which pins k4all-operator v0.5.0 and this plugin.

- Traefik, Settings > Ingress on `spec.ingress.traefik` and "Ingresses still
  on the nginx class" from v2.4.0 (0.1.1 said v2.6.0). The behaviour does
  not change: the plugin follows the ReleaseManifest, not the version.
- The CNI switch and the OVS bridge toggle stay read-only until
  k4all-operator v0.6.0. 0.1.1 unlocked them with v0.5.0, which does not
  have them.
- Without ClusterUpgrade: "k4all v2.4.0 brings the ClusterUpgrade API
  (k4all-operator v0.4.0 or later)", no longer "brings v0.4.0".

### 0.1.1

- Pages stay live through API server and Headlamp restarts: the lists are
  watched and polled (10 s while an upgrade is active or the cluster does
  not answer, 60 s otherwise), the newer resourceVersion wins, and the
  watches are remounted after an error, when they fall behind, or when the
  cluster answers again. "Updated N s ago", Refresh, and a "the cluster is
  not answering, retrying" notice on Upgrades and Overview. Fixes the
  Upgrades page freezing during a single-node upgrade until F5.
- Traefik releases (v2.6.0+): Settings > Ingress shows and writes
  `spec.ingress.traefik` only (inherited values shown until the operator's
  migration; no mirror to the nginx key, no "move" button).
- "Ingresses still on the nginx class" with "Switch to traefik":
  `ingressClassName: traefik`, the SSL redirect annotations converted to
  the k4all redirect middleware, backend-protocol HTTPS moved to the
  Services, other nginx annotations kept with a warning, Helm and Argo CD
  detected. Counted on the Overview.
- Components: `management: Removed` hidden unless "Show removed".
- RBAC: `k4all-viewer` lists Ingresses; `k4all-editor` patches Ingresses
  and Services for the switch.

### 0.1.0

First version: Overview, Upgrades (ClusterUpgrade), Settings, Components,
Node section.

## Wiring in k4all-release.yaml (k4all v2.4.0)

The v2.4.0 release commit carries this wiring (it was prepared as
`distribution/v2.4.0-headlamp-values.patch`, made on 9fc29b6, kept for
reference with the 0.1.0 tag it had then). A plugin bump changes only the
image tag. To apply the patch to a tree that does not have it yet:

```bash
git apply headlamp-plugin/distribution/v2.4.0-headlamp-values.patch
headlamp-plugin/distribution/test-helm-template.sh --require
python3 -m pytest -q bootc/tests/upgrade
```

What it adds to the `headlamp` component values (the rest of the entry is
unchanged):

```yaml
        initContainers:
          - name: k4all-plugin
            image: ghcr.io/gpillon/k4all-headlamp-plugin:0.1.0
            imagePullPolicy: IfNotPresent
            command: [sh, -c, "cp -R /plugins/k4all-headlamp-plugin/. /k4all-plugin/"]
            resources:
              requests: {cpu: 10m, memory: 16Mi}
              limits: {memory: 32Mi}
            securityContext:
              runAsNonRoot: true
              runAsUser: 100
              runAsGroup: 101
              allowPrivilegeEscalation: false
              readOnlyRootFilesystem: true
              capabilities: {drop: [ALL]}
              seccompProfile: {type: RuntimeDefault}
            volumeMounts:
              - name: k4all-plugin
                mountPath: /k4all-plugin
        volumes:
          - name: k4all-plugin
            emptyDir:
              sizeLimit: 16Mi
        volumeMounts:
          - name: k4all-plugin
            mountPath: /headlamp/plugins/k4all-headlamp-plugin
            readOnly: true
```

and to `bootc/tests/upgrade/test_image_contract.py`:
`test_headlamp_carries_the_pinned_k4all_plugin` (the initContainer exists
once, its image is `ghcr.io/gpillon/k4all-headlamp-plugin:<X.Y.Z>`, the
emptyDir volume and the read-only mount under `pluginsDir` are there).

`test-helm-template.sh` output on the patched v2.4.0 file (helm v3.16.2,
chart 0.46.0):

```
ok: chart 0.46.0, release values (image ghcr.io/gpillon/k4all-headlamp-plugin:0.1.0; mounts: /headlamp/plugins/k4all-headlamp-plugin)
ok: chart 0.46.0, release values + pluginsManager (image ghcr.io/gpillon/k4all-headlamp-plugin:0.1.0; mounts: /headlamp/plugins, /headlamp/plugins/k4all-headlamp-plugin)
ok: image volume variant renders (volume + subPath mount, no initContainer)
```

It checks the initContainer (pinned image, securityContext, its mount), the
emptyDir, the read-only mount, `-plugins-dir=/headlamp/plugins`, coexistence
with the chart's `pluginsManager` (nested mounts), and that the image-volume
variant renders with the same image. Without `--require` it skips a release
file that does not wire the plugin (so CI stays green on branches before
v2.4.0). The contract tests of the patched v2.4.0 tree pass (109), and the
new one fails on `:latest`.

### Lifecycle

1. A k4all release changes the image tag (nothing else).
2. `k4all-upgrade` syncs the new ReleaseManifest.
3. The headlamp component spec changed, so its `appliedHash` changes and the
   operator runs `helm upgrade`.
4. The pod template changed, so the Deployment rolls; the new pod's
   initContainer copies the new plugin into a fresh emptyDir.
5. Users reload the page.

Nothing persists between versions (emptyDir), so there is no cleanup and no
stale file. Rolling back the OS (`bootc rollback`) does not touch the cluster;
like every component, the plugin moves forward with the release ladder only.
To hold an older plugin on purpose, set the three lists in
`componentOverrides.headlamp.values` (lists replace, they do not merge; the
plugin's overrides editor warns about exactly this).

### Pre-pulled image (proposal H-4)

The bootc image pre-loads the operator image (and Traefik from v2.4.0). Adding
the plugin image keeps the Headlamp rollout offline-safe. In
`bootc/Containerfile`, where `/tmp/k8s-images.txt` is filled:

```sh
    PLUGIN_IMAGE="$(yq '.spec.components.headlamp.values.initContainers[] | select(.name == "k4all-plugin") | .image' /usr/local/share/k4all-release.yaml)"; \
    if [ -n "$PLUGIN_IMAGE" ]; then echo "$PLUGIN_IMAGE" >> /tmp/k8s-images.txt; fi; \
```

The bootc build then fails if the plugin image was not pushed first, which
also enforces step 3 of the release flow. If a release pins
`tag@sha256:…`, the `docker-archive:` destination needs the reference without
the digest (`${img%@*}`).

## Alternatives

| Option | How | For | Against | Verdict |
|---|---|---|---|---|
| **A. OCI image + initContainer** | this document | pinned per release; upgrades through the existing sync; offline with pre-pull; no operator code; works on any kubelet/CRI-O; leaves `pluginsDir` free | one more image to build; a tiny initContainer per Headlamp start | **used** |
| B. Same image as an image volume | `volumes[].image.reference` + `subPath` mount (`values-imagevolume.yaml`) | no copy, no initContainer, read-only and noexec by construction | ImageVolume is beta (on by default) in 1.35 and GA in 1.36, subPath on image volumes and CRI-O support need a lab test; k4all v2.4.0 runs 1.35 | next step after a lab test; a values-only switch |
| C. Headlamp `pluginsManager` sidecar | chart runs `npx @headlamp-k8s/pluginctl install --watch` from a `plugin.yml` | upstream mechanism, no own image | needs the plugin published (ArtifactHub/npm or a tarball URL) and Internet on every pod start; a `node:lts-alpine` sidecar running forever; not air-gap friendly | no |
| D. Operator hook | `headlamp_hook.go` writes `main.js` into a ConfigMap and patches the Deployment | no registry | couples plugin releases to operator releases; patches a Helm-owned Deployment; ConfigMap limit 1 MiB | no |
| E. Custom Headlamp image | `FROM ghcr.io/headlamp-k8s/headlamp:v0.46.0` + plugin | simplest pod | a Headlamp fork image to rebuild for every Headlamp bump | no |
| F. In the bootc node image + hostPath | plugin under `/usr/share`, hostPath mount | no registry | ties the plugin to the OS image of whatever node Headlamp lands on; mixed versions during multi-node hops; hostPath | no |

## Lab test checklist

1. Build the image: `gh workflow run headlamp-plugin.yaml --ref <branch> -f
   version=0.1.2` (or tag `headlamp-plugin-v0.1.2`), or locally
   `podman build … && podman save … | ssh <node> sudo podman load` (CRI-O
   reads the same containers-storage).
2. Wire it: either the patched v2.4.0 release through the normal sync, or,
   on a running cluster without touching the ReleaseManifest, the three
   lists in `componentOverrides.headlamp.values` of the ClusterConfig (they
   survive syncs). The operator re-applies headlamp.
3. `kubectl -n headlamp logs deploy/headlamp -c k4all-plugin`, then the
   **k4all** sidebar entry in Headlamp.
4. Settings and components: toggle a feature (dry run, diff, apply); edit
   the ClusterConfig with kubectl while a form is dirty (rebase / conflict
   table); ingress settings on a v2.4.0 cluster write `spec.ingress.traefik`;
   overrides on a Helm component; Unmanaged and back on a leaf component;
   re-apply; a viewer token with `k4all-viewer` (read-only UI); the plugin
   on a non-k4all cluster (empty state).
5. Upgrades (needs the operator's ClusterUpgrade controller and the v2.4.0
   host agent): the target list matches the graph; the review's path matches
   `sudo k4all-upgrade plan --to <target>` on the bootstrap node; start
   an upgrade to the next release on a 3-node cluster and follow it (drain
   timer, host phases, the page reconnecting when Headlamp's node reboots);
   pause and resume between nodes; a PodDisruptionBudget that blocks the
   drain (minAvailable equal to replicas) → failed drain → guidance →
   relax it → Retry; a HOLD (e.g. fill `/sysroot`) → guidance → `clear-hold
   && resume`; `clear-hold --abandon` → ABANDONED → Retry; Stop mid-hop;
   a `k4all-upgrader` token; a single-node cluster (cordon only).
6. Watch the dashboard Ingress after a settings save (O-2).
7. Optional: repeat step 2 with `values-imagevolume.yaml` to qualify option B.

For UI work without an image, `npm start` in `plugin/` builds in watch mode
and copies the plugin into the Headlamp desktop app's plugin folder; point the
app at the lab kubeconfig.
