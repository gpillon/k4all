# k4all Headlamp plugin: design

Status: built and unit-tested (1,136 tests). Ships from k4all v2.4.0
(k4all-operator v0.5.0, Traefik, Headlamp chart 0.46.0, Kubernetes 1.35
and later); plugin 0.2.0 adds the k4all v2.7.0 pages (k4all-operator
v0.6.0, section 3.8-3.10); plugin 0.3.0 adds upgrade readiness (k4all
v2.7.2, k4all-operator v0.7.0, section 3.11), the Rook settings of v0.7.0,
the NFS servers and the default StorageClass (3.10), and the guest bridge
switch (3.8); plugin 0.4.0 adds Settings → Backups (k4all v2.7.5,
k4all-operator v0.7.3), 0.5.0 the Cloister, Galleria and load balancer
settings (k4all v2.7.6, k4all-operator v0.7.4), and 0.6.0 the Network page
(k4all v2.7.7, k4all-operator v0.7.5, section 3.12), not yet tried in a
browser on a lab cluster since its last review round. User guide:
`docs/headlamp-plugin.md`. Packaging and release: `DISTRIBUTION.md`.

## 1. Summary

A Headlamp plugin that adds a **k4all** section to the sidebar, so the common
k4all tasks are done through guided screens instead of editing
`ClusterConfig`, `ReleaseManifest` and `ClusterUpgrade` by hand:

- **Overview**: release, upgrade summary, health, component state, features,
  ingress, nodes with their release and upgrade phase, in one screen.
- **Upgrades**: move every node to a newer k4all release through the
  operator's `ClusterUpgrade`: choose a target, review the path, the node
  order, the drain and the downtime, then follow the hops node by node,
  pause, resume, stop, retry, with guidance when a node gets stuck.
- **Settings**: features, ingress, Cilium options as forms with validation.
  Install-time fields are shown read-only with the reason. The CNI that
  runs is shown as the operator reports it, with a change it refuses.
- **Components**: the ReleaseManifest components with state, versions and
  upgrade paths; per component: Helm value overrides (stored in the
  ClusterConfig, so they survive upgrades), management policy, re-apply.
- A **k4all** section on Headlamp's Node page (role, release, upgrade phase,
  interfaces).
- From k4all v2.7.0 (operator v0.6.0), three settings pages with stable
  routes the Hangar and Cairn consoles link to: **Virtualization** (KubeVirt
  gates k4all owns, VM state StorageClass, Hangar's node agent, the metadata
  service), **Node settings** (max pods, CPU manager, reserved CPUs, topology
  manager, hugepages, IOMMU, with the plan of the rollout and its progress),
  **Storage** (Rook/Ceph, created once, then Cairn's).

Every save is a JSON Patch checked by a server-side dry run, shown as a
human-readable change list plus a YAML diff, guarded against concurrent edits.

## 2. Users and what they come for

| Who | Context | Needs |
|---|---|---|
| Home-lab / edge admin (main user) | 1-3 nodes installed from the k4all ISO; logs in to Headlamp with the `headlamp-admin` token; knows Kubernetes a little | "Is there a new release, what does it change, how long are my apps down?", run the upgrade without SSH, "is my cluster fine after the upgrade?", turn Virtualization or Argo CD on, give the ingress a LoadBalancer IP, tweak a component's Helm values without losing them at the next upgrade |
| Platform operator | several k4all clusters, kubectl-fluent | the same tasks faster and with guard rails: dry run, diff, conflict detection, a clear list of what a change re-applies, the node commands when a hop holds |
| Viewer | read-only access | status of release, upgrade, components, nodes |

The common settings were chosen from what the installer exposes
(`k4all-anaconda-addon/.../constants.py`, `kickstart.py`: CNI, HA, virt,
Argo CD, ingress IPs/default, firewalld, networks), the default node config
(`k4all-config.yaml.default`), what k4all-operator applies live (its hooks),
and `docs/upgrades.md` (release ladder, node upgrade hops, the sync rules of
the ReleaseManifest).

Jobs, most frequent first:

1. Check health after an upgrade: release version, components installed or
   failed, a component walking its `upgradePath`, a node mid-hop.
2. Upgrade the cluster to a newer k4all release, and follow it.
3. Turn a feature on or off: Virtualization (with emulation mode), Argo CD,
   OVS secondary networks.
4. Ingress: dedicated IP and default IngressClass of the release's ingress
   controller (Traefik from v2.4.0, the first release with the plugin;
   ingress-nginx where a cluster kept it); Cilium ingress IP.
5. Cilium options: L2 announcements, Hubble, Gateway API, devices.
6. Customize a component's Helm values so the customization survives k4all
   upgrades (`componentOverrides`).
7. Take a component out of the operator's hands (Unmanaged), or put it back;
   re-apply a component that drifted (force-resync).

Non-goals (and why):

- **Running a hop on a node directly.** The node's `k4all-upgrade` runs the
  hop; the plugin only sets the ClusterUpgrade target, and the operator asks
  the nodes one at a time (node annotations). When a node holds, the fix is
  on the node, and the plugin gives the commands.
- **Editing ReleaseManifest versions or values.** The release sync of
  `k4all-upgrade` replaces every component spec except `custom` and
  `management: Unmanaged`, so such edits would silently vanish at the next
  upgrade. Customization goes to `componentOverrides` instead.
- **Install-time settings** (pod/service networks, API endpoint, HA,
  firewalld, proxy): shown read-only, see 4. The CNI is one of them, except
  on an operator that has the switch (4.1). The bridge on the main interface
  is on the Network page, read only when the installation made it.
- **What a console owns**: Ceph day-2 (OSDs, pools, mon/mgr counts) is
  Cairn's, gates k4all does not list and the other KubeVirt settings are
  Hangar's. The pages show them and link there.
- **NodeConfig**: it has no spec, only status, shown on the Node page.

## 3. Screens

Sidebar (cluster scope): `k4all` (icon `mdi:hexagon-multiple-outline`) with
Overview, Upgrades, Network, Settings, Virtualization, Node settings,
Add node, Storage, Components. Routes, all cluster-prefixed by Headlamp:

| Route name | Path | Screen |
|---|---|---|
| `k4all-overview` | `/k4all` | Overview |
| `k4all-upgrades` | `/k4all/upgrades` | Upgrades |
| `k4all-network` | `/k4all/network?tab=topology\|interfaces\|bridges\|networks\|tests\|firewall\|advanced` | Network (3.12) |
| `k4all-settings` | `/k4all/settings?tab=features\|ingress\|networking\|install` | Settings |
| `k4all-settings-virtualization` | `/k4all/settings/virtualization` (anchors `#feature-gates`, `#vm-state`, `#metadata`) | Virtualization (3.8) |
| `k4all-settings-nodes` | `/k4all/settings/nodes` | Node settings (3.9) |
| `k4all-add-node` | `/k4all/add-node` | Add node (3.13) |
| `k4all-settings-storage` | `/k4all/settings/storage` | Storage (3.10) |
| `k4all-components` | `/k4all/components` | Components |
| `k4all-component` | `/k4all/components/:name` | Component detail |
| (details section) | Headlamp `/node/:name` | k4all section on the Node page |
| (app bar) | every page of the cluster | The notice of a new release (3.14) |

### 3.1 Overview

```
 [hex] k4all                                [k4all v2.4.0] [Kubernetes v1.35.10] (● Healthy)
       Kubernetes for All: release, components and node upgrades
 ┌ banners: upgrade hop on node X (v2.4.0 → v2.5.0) · settings being applied ·
 │          operator idle for 40 min · N components failed (list)
 ├─────────────────────────────────────────────────────────────────────────────┤
 │ [⟳] Upgrades (● Upgrade available)  The cluster runs k4all v2.4.0.          │
 │     4 newer releases, latest v2.7.0 (Kubernetes 1.36.4, Fedora 45). [Plan →]│
 ├────────────────┬──────────────────┬───────────────────┬────────────────────┤
 │ Components     │ Features  [Change]│ Ingress  [Change] │ Release            │
 │ 14/14 active   │ Virtualization ●On│ Traefik address   │ k4all-operator     │
 │ installed      │ Argo CD      ○Off │ 192.168.1.240     │ v0.5.0             │
 │ ▇▇▇▇▇▇▇▇▇▁▁    │ OVS networks ○Off │ ● Default class   │ Operator status    │
 │ cert-manager → │ OVS bridge   ●On  │ CNI: calico       │ 14/14 installed    │
 │ v1.18.6 (+3)   │ (set at install)  │                   │ Last reconcile 2m  │
 ├────────────────┴──────────────────┴───────────────────┴────────────────────┤
 │ Nodes: name · role · Ready · Kubernetes · OS · runtime · address ·          │
 │        k4all release · k4all upgrade (idle / host phase / v2.4.0 → v2.5.0)  │
 └─────────────────────────────────────────────────────────────────────────────┘
```

The upgrade card follows the upgrade while one runs (current → target, hop
x of y, nodes done, progress bar). With an operator older than v0.4.0 it
says which release brings upgrades from Headlamp.

From operator v0.6.0 the Features panel adds Rook/Ceph (readiness from the
`RookReady` condition) and links the consoles (Hangar under Virtualization,
Cairn under Rook). Banners, each with a button to its page: components
k4all-operator keeps installed though they should go (status message
`uninstall refused: …`, Components), components uninstalled in order
behind another member of their group (`uninstall queued: …`, #96; their
state reads "Uninstall queued"), components that wait (`waiting: …`, the
neutral wait of v0.6.0), and the node-settings rollout while Rolling,
Paused or Blocked (`status.nodes`, Node settings). The messages after the
prefixes are shown as the operator writes them; every member of a held
group carries the same message, which is listed once with the components
it holds (here and on the feature switches). A refusal of a component whose
state is Unmanaged has a banner of its own, "k4all-operator does not remove
…", without "It removes it once that is gone": from v0.7.1 the operator
refuses management Removed on a component it does not manage, and the way
on is the user's (gpillon/k4all-operator#104).

Health headline: Healthy, Reconciling (components busy, settings not yet
applied, Ready not True), Upgrading (node annotation or Ready reason
`UpgradeInProgress`), Needs attention (failed components,
`ClusterConfigNotFound`, `DependencyCycle`). The operator is called idle when
`ClusterConfig.status.lastReconcileTime` is older than 15 minutes (it requeues
every 5) and no hop is running.

While the condition `Ready` of the ReleaseManifest has an `observedGeneration`
below `metadata.generation`, its status is the one of the release before (the
first minute of a cluster patch). The Overview and the Components pages then
say "The operator has not looked at this release yet" in place of the count,
the notices and the failures, each active component is "Not looked at yet",
and the headline is Reconciling (`releaseNotSeen`). Versions stay: they are
what was installed last.

### 3.2 Upgrades

```
 [⟳] Upgrades                          [k4all v2.4.1] [Kubernetes v1.35.10] (◌ Upgrading)
     Move every node to a newer k4all release, one hop and one node at a time
 ┌ banner per state: waiting for the operator · stopped (message, Retry) ·
 │ paused (Resume) · complete · spec not processed yet · False conditions
 ├ v2.4.1 → v2.6.0 ────────────────────────────── [Retry] [Pause] [Stop] ┐
 │ (◌ Upgrading) [hop 2 of 3: v2.5.0] [1 of 3 nodes done in this hop]    │
 │  (✓)v2.4.1 ──── (◌)v2.5.0 ──── ( )v2.6.0      ← hop trail             │
 │  ▇▇▇▇▇▇▇▇▁▁▁▁▁▁▁  44% of the node hops                                │
 │  ⓘ Draining cp-2                              ← status.message        │
 │  [guidance per stuck node, with copyable commands and Retry]          │
 │  # node  role  release  upgrade   on the node  node status  detail    │
 │  1 cp-1  boot  v2.5.0   ● Done    —            ● Ready                │
 │  2 cp-2  ctrl  v2.4.1   ◌ Draining —           ● Ready, cordoned  ▇▇▁ 6 min of 30 min │
 │  3 w-1   work  v2.4.1   ○ Waiting —            ● Ready                │
 ├ Available releases (newest first) ─────────┬ How upgrades run [Change] ┤
 │ v2.7.0 [minor][latest]     [Change target]  │ node order 1.cp-1 › 2.cp-2│
 │  Kubernetes 1.35.10 → 1.36.4 · Fedora 45    │ drain: 30 min, then fail  │
 │  3 hops: v2.5.0 → v2.6.0 → v2.7.0           │ graph: k4all releases     │
 │  release notes…                             │                           │
 └─────────────────────────────────────────────┴───────────────────────────┘
```

- **Targets**: `status.availableReleases` (newer than `currentRelease`,
  blocked releases left out), newest first, with kind (minor/patch, with
  what that means), Kubernetes and Fedora (as a change from
  `status.currentReleaseInfo`) and CRI-O when it changes, the hops the
  operator plans to it (`availableReleases[].path`; no path → the button is
  disabled with "a release on the way is blocked or missing"), and the notes
  (collapsed when long). With `GraphAvailable=False` the empty list says the
  graph cannot be read instead of "nothing newer". The newest is marked latest; during an upgrade the target is
  marked and the others offer "Change target to".
- **Review dialog** (on "Upgrade to vX"): from → to with the Kubernetes and
  Fedora change, then
  1. the path, hop by hop: from → release, kind, what it changes
     (Kubernetes, Fedora, CRI-O), its notes, reboots per hop: the
     operator's own path (4.3);
  2. the node order (bootstrap, control planes, workers, one at a time);
  3. the drain: what happens (cordon and evict with PodDisruptionBudgets,
     timeout, then fail or continue), with the timeout and
     continue-on-timeout editable; editing them turns the main button into
     "Check again with these options" (a new dry run); a single node is
     only cordoned, and the options are hidden;
  4. reboots and downtime: hops × nodes reboots, a rough time
     (5-15 minutes per node and hop plus drains, labelled as an estimate),
     what goes down (single node: everything, API and dashboard included;
     one control plane: the API while it reboots; two: etcd quorum on each
     reboot), that this page loses its connection while Headlamp's node
     reboots, and that Kubernetes minor hops run kubeadm upgrade;
  5. the ClusterUpgrade changes in words, the dry-run YAML diff and the JSON
     Patch, as in Settings; a warning when a target is already set.

  "Start upgrade" needs the acknowledgement "every node reboots once per
  hop …".
- **Progress** (Progressing, Paused, Failed): the hop trail from
  `status.path` (Done ✓, InProgress spinning, Pending), overall progress
  (hops done × nodes + nodes done in the current hop), `status.message`,
  "pausing" while a paused upgrade waits for the node mid-hop, the
  guidance (4.3), and the nodes table: order, release, operator phase
  (Waiting, Draining, Upgrading, Done, Failed), host phase (PREFLIGHT …
  COMMIT, HOLD, ABANDONED, ROLLBACK_REBOOT with a tooltip of what it does),
  the Node's readiness and cordon from the core Node, how long the node's
  latest hop took (or has been running, `startedAt`/`completedAt`), and the
  drain timer (elapsed of timeout, and what happens at the timeout) or the
  node message. The hop trail shows each hop's duration the same way.
- **Actions**: Pause / Resume (`spec.paused`), Stop (clears
  `spec.targetRelease`, after a confirmation that explains the mixed
  releases it leaves and suggests Pause), Retry (the retry annotation; shown
  only for a node Failed with reason DrainTimeout or Abandoned, the only ones
  the operator retries).
- **Banners**: waiting for the operator; stopped (the message, and for a
  failed plan what its reason means: NoPath, Downgrade, OlderKubernetes, NodeNotReported);
  paused; complete (since when, from the Succeeded condition); spec not
  processed yet; `GraphAvailable=False` with the error and the URL, in every
  phase.
- **How upgrades run** panel: node order, drain settings, graph; "Change"
  opens a small form for the drain timeout, continue-on-timeout and the graph
  URL (empty = k4all releases), saved through the same review.
- **Nodes** panel when no upgrade runs: the same table, with each node's
  release.

**Cluster patches** (k4all v2.8.0, operator v0.8.0, gpillon/k4all#300): a
release that changes the cluster's components and has no OS image. The
operator marks it with `clusterPatch: true` (its `kind` stays `patch`). An
operator that does not send the field is shown as before.

- **List**: the chip "cluster patch, no reboot" in place of "patch", and
  what the path does: nothing to the nodes, or "2 steps: … the last step is a
  cluster patch and reboots none".
- **Review**: when the path ends with a cluster patch, the dialog says which
  releases reboot the nodes and that the last step does not; the reboots
  count the hops only. For a cluster patch alone there is no node order, no
  drain and no reboot section. Of the readiness report only the findings
  about the whole cluster are shown, with a wording for a sync, and no answer
  is written for a node's findings. The acknowledgement is about the
  components and that there is no rollback.
- **Two releases**: `currentRelease` is the cluster's, `nodeRelease` the
  nodes'. When they differ the header has a second chip, "nodes: image of
  v2.8.0", and the Nodes panel says that the nodes are not behind.
- **Progress**: at the cluster step a box names the node that syncs and its
  state: Waiting with the reason (the `Blocked` condition, else
  `status.message`; once the node is asked, its own `upgrade-message`),
  Syncing, On hold, Refused (`TargetRejected`), or Stopped (the upgrade is
  Failed with no HOLD, for example `Abandoned`: Retry asks again). A wait is
  not a failure. The box says that the step starts by itself only when it
  does: not while it waits for an answer, nor after a failed restore.
  The nodes table has no upgrade, drain or hop columns then. The step counts
  as one in the progress bar, not one per node.

### 3.3 Settings

Tabs with a badge counting pending changes per tab; an unsaved-changes bar
slides up from the bottom (N changes, their names, Discard, Review changes).
Every row carries an apply badge: **Live** (the operator applies it),
**Install-time** (lock) or **Node file** (read by the nodes from
`/etc/k4all-config.yaml`). Changed rows get a coloured edge and a "changed" chip.

- **Features**: one card per feature with a switch, live status from
  `ClusterConfig.status.features` (Ready / Installing / Off, or "Will be
  installed/removed" while pending), the components it brings (read from the
  ReleaseManifest `featureGate`s, so it follows the release), and for
  Virtualization the emulation select, what turning it off does with the
  installed operator, and "Removal refused" with the operator's reason for
  each component whose status message starts with `uninstall refused: `,
  and "Waiting" for `waiting: `. Below the cards, one line
  about the bridge on the main interface, by its NetworkBridge: a link to
  the Network page where k4all made it; "shown there, cannot be changed" where
  it is Adopted; no link where there is none and the installation made the
  bridge. When
  someone changed `features.ovsBridge.enabled`, the condition `MainBridge`
  (False, `Refused`) shows its message there, with a button that sets the
  field back in the draft. The card of OVS secondary networks does the same
  for `features.ovsCni.enabled` (condition `SecondaryNetworks`). With
  operator v0.8.x its switch cannot be turned off while
  `status.features.ovsCniReady` is true. From operator v0.9.0 it can: the
  card and the review say what is removed and what keeps it, and with the
  reason `Removing` the card shows the message, which names the nodes that
  are not done. With an operator before v0.8.0 it can too, and the card and
  the review say that no new pod starts then. The Overview and
  the Network page read `secondaryNetworksOn`: on while the refusal stands.
  What shows the state of the cluster (the Overview, the Components pages, the
  Install-time tab) reads `specAsRuns`: the spec without the refused changes.
- **Ingress**: the release's ingress controller, from the ReleaseManifest
  (`traefik` active → Traefik; else `ingress-nginx` active → ingress-nginx):
  dedicated IP (validated) and default IngressClass, and a computed
  "Result:" line that mirrors the operator's hook (host ports 80/443,
  LoadBalancer on the node address, through kube-vip, or on the dedicated
  IP; both hooks follow the same rules). Clusters that kept ingress-nginx
  (a ReleaseManifest changed by hand: k4all has Traefik from v2.4.0, the
  first release with the plugin) show `spec.ingress.nginx` read-only, with a
  note that Traefik takes these settings over: the ClusterConfig has no such
  key from v2.9.0. On Traefik releases (v2.4.0+) the page
  shows and writes `spec.ingress.traefik` only, never the nginx key; while
  that key is still missing (before the operator's migration, v0.4.2 and
  later, which runs in the v2.4.0 sync) it
  shows the values Traefik inherited and the first change saves them to
  `spec.ingress.traefik`. As long as `spec.ingress.nginx` is there, alone or
  next to the new key, a warning says that v2.9.0 does not have it any more
  and that a file, for example in Git, has to change before. Ingress domain
  (`spec.ingress.domain`, from operator v0.9.0, hidden before; empty removes
  the key). Cilium ingress IP (only shown on Cilium clusters, or when set).
- **Ingresses still on the nginx class** (Ingress tab, Traefik releases): the
  cluster's Ingresses with `ingressClassName: nginx` or the
  `kubernetes.io/ingress.class: nginx` annotation, which Traefik serves
  through its ingress-nginx provider. Each row shows the hosts, how many
  annotations convert and how many cannot, and whether Helm or Argo CD
  manage it; "Switch to traefik" opens a review (5.8) and applies at once,
  outside the settings draft. The Overview's Ingress card counts them, with
  a link here.
- **Networking**: a CNI panel with what runs (`status.activeCNI`, from
  operator v0.8.0; an older one copies the spec there, so the type is shown
  as before). The condition `CNISwitch` (False, `Refused`) shows its message
  and "Put the type back to ...", which changes the draft; the review calls
  that change harmless. The message of an older generation is not shown. With `status.cniSwitch` in the cluster, the switch
  (4.1). Then, on clusters that run Cilium, switches for
  L2 announcements, Hubble, Gateway API and a chip input for devices, with
  suggestions from the interfaces the nodes report (NodeConfig status).
- **Install-time**: four read-only panels (cluster network, API endpoint,
  control plane HA, nodes) with a help tooltip giving the reason for each.
- Above the tabs (plugin 0.2.0): cards linking the three v2.7.0 pages (with
  the capability chip on older operators), and the `PodNetworkOverlap`
  banner: True (warning, the operator's message: what overlaps and what to
  do) or Unknown (the check failed); False shows only the `Note: …` of its
  message, as information, when there is one (a 10.0.0.0/8 pool holding the
  service network).

### 3.4 Components

Filter (All / Needs attention / Active / Off), and "Show removed": components
with `management: Removed` (ingress-nginx from v2.4.0, kubevirt-manager from
v2.7.0) are hidden unless it is on. Categories cover the v2.7.0 components
(hangar, hangar-node-agent, k4all-metadata under Virtualization; cairn,
rook-ceph, ceph-csi-drivers, snapshot-controller under Storage). The
kubevirt-manager row says it was replaced by Hangar and what its removal
keeps while in use; its page checks each kept object on the cluster
(PriorityClasses vm-standard and vm-preemptible, CRD
images.kubevirt-manager.io, namespace kubevirt-manager: kept, removed or
unknown), since the operator only logs it (D25). Needs attention lists failed,
busy and upgrading components, and Unmanaged ones the cluster uses, unless the
release keeps them Unmanaged by design. kube-vip, which the release sets to
Unmanaged (k4all#190), is Off with "Not used: control plane HA is none". With
HA kube-vip it is Unmanaged with an info pill, and its notes and page say why:
each control plane writes its static pod, at install and at each hop
(docs/upgrades.md). Neither is listed under Needs attention. A
sortable, searchable table
(Headlamp's `Table`): component (with icons for "has overrides" and "re-apply
requested"), category, state pill (with the operator message as tooltip),
version (`installed → release` with the upgrade path as tooltip), management
chip, notes (why a component is off, or its failure message). A Removed
component whose uninstall k4all-operator refused says "Removed, but not
uninstalled:" with the operator's reason, in place of "the operator
uninstalls it" (gpillon/k4all-operator#104). "Re-apply all"
sets `force-resync: all` after a confirmation.

### 3.5 Component detail

Header with state, management chip, **Re-apply** (only Installed and Managed
components, as the operator only resyncs those) and **Management**. Banners for
a failure (full message), an inactive component (with "Open features" when a
feature gates it), Unmanaged and Removed (what they mean, including the sync
rule; for kube-vip, why the release keeps it Unmanaged). Panels:

- Version: release version, installed version, last change, and the upgrade
  path as a stepper (installed → next → … → target), computed like the
  operator's `UpgradeStep`.
- Source: repo/chart/sources/image, namespace (link to Headlamp's namespace
  page), feature gate, depends on / required by (links; dependencies on
  inactive components are hidden, as the operator ignores them).
- **Your overrides** (Helm components only): Helm values as YAML and `--set`
  arguments, one per line, validated as you type, then the same review flow as
  Settings.
- Release definition (read-only, collapsed): values, helmArgs, upgradePath,
  patches, inline manifests, with a note that edits there are lost at the next
  release sync.

Management dialog: three radio cards (Managed, Unmanaged, Removed) with what
each does. Removed is disabled with the reasons when the component is
protected (k4all-operator, headlamp itself), is the active CNI, is gated by a
feature (use the feature switch), is required by an active component, or its
state is Unmanaged: k4all-operator removes nothing it does not manage, so
"switch it to Managed first, then to Removed" (with any operator version;
v0.7.1 refuses it, older ones marked it Removed and left it running,
gpillon/k4all-operator#104). Under management Managed a state still Unmanaged
is a static pod whose manifest the operator did not write ("delete the
manifest on the nodes") or one the operator has not adopted yet. When
allowed it needs the component name typed in. A removal the operator refused
shows its reason on the component page and in the dialog, and can be
switched back.

### 3.6 Node page section

On Headlamp's Node details: k4all role (bootstrap/control/worker from
NodeConfig), release (`k4all.magesgate.com/release`), upgrade phase on the
node (`upgrade-phase`, with its message in HOLD), or the hop in progress
(`upgrade-in-progress`), interfaces with MAC addresses, and from 0.6.0 one
line about its wiring from `status.network` ("4 NICs, 1 free · bridges
br-mgmt, br-data · networks storage, workloads"). Hidden on non-k4all clusters.

### 3.7 Look and feel

Built from Headlamp's CommonComponents (`Table`, `Link`, `SectionBox`) and MUI
with the Headlamp theme, so it follows light/dark mode. A small visual
vocabulary is reused everywhere: tone pills (dot or spinner + label), panels
with icon titles, setting rows (label and help left, control right, apply
badge), a segmented bar for component states, gradient icon tiles in page
headers, kind chips (minor filled, patch outlined), the hop trail, copyable
command lines. Icons are `mdi:` names; the plugin registers the 77 it uses
with Headlamp's Iconify instance (`src/icons.ts`), because Headlamp bundles
only a handful and fetches the rest from api.iconify.design, which an
air-gapped cluster cannot reach (a test keeps the list complete). All
controls carry accessible names; dialogs use RadioGroup/FormControlLabel;
destructive actions (feature off, CNI/OVS change, starting an upgrade,
stopping one) need an explicit acknowledgement or confirmation.

### 3.8 Virtualization (k4all v2.7.0)

`/k4all/settings/virtualization`, one edit session on the ClusterConfig
like Settings (same review, dry run, diff, rebase). With an operator before
v0.6.0 a notice says which operator brings the settings and the new
controls are read-only; the virt switch and emulation stay editable.

- **Virtualization** card: the Features card (switch, emulation, refused
  uninstalls and waits per component, #93's behaviour); its "turning off"
  text names only what goes (the snapshot controller stays while Rook is
  on). Next to it, **Hangar**: the node agent switch
  (`features.virt.hangar.nodeAgent`: off is written `false`, on goes back to
  the release default unless it was `true`), its component state, a link to
  Hangar. From 0.3.0 (operator v0.7.0, capability `guestBridge`), the
  **guest bridge** switch below it (`features.virt.hangar.guestBridge`, the
  same rule: absent is installed with virt, off is `false`), for Hangar's
  Guest and Files tabs, with the `hangar-guest-bridge` component state; an
  `installed but hook failed: APIService … unavailable …` message (the
  bridge's APIService down for more than 10 minutes) shows as
  "Unavailable" with the operator's text.
- **KubeVirt feature gates** (`#feature-gates`): one row per gate of the
  running KubeVirt's minor (Hangar's `gateTables.ts`, copied verbatim as
  `src/model/gateTables.ts` with a header naming the Hangar commit), plus
  the gates listed in the CR, its annotations or the ClusterConfig. Columns:
  maturity (GA, Beta, Alpha, Deprecated, Discontinued, unknown), on by
  default, on now (and the state once the operator applied the draft, from
  the §7.2 merge), set by (**k4all**: in the ClusterConfig, with "not
  applied yet" until the annotation agrees; **set elsewhere**: in the CR but
  not in `k4all.magesgate.com/feature-gates` /
  `disabled-feature-gates`; none), and k4all's setting: Not set, On
  (`featureGates`), Off (`disabledFeatureGates`; disabled for GA). Turning
  one hot-plug gate on turns the other off (as Hangar does), with a notice.
  Filter: gates someone set plus Alpha/Beta (default), or all; search; a
  field to turn on a gate the tables do not know. Without a KubeVirt CR the
  release's kubevirt version picks the table. Errors (block saving): GA gate
  off, a gate in both lists, both hot-plug gates; warnings: GA or
  Discontinued entries that do nothing, gates the version does not know, a
  hot-plug rival set elsewhere (the live one wins in the operator).
- **VM state** (`#vm-state`): `vmStateStorageClass` picker (Not set by k4all
  + the StorageClasses), with where new state volumes go now and their
  access mode as KubeVirt 1.9 picks them (backend-storage: Filesystem
  volumes; the StorageProfile's Filesystem RWX, else RWO, else RWX when the
  class is set). Warnings: no such StorageClass; RWO (KubeVirt copies the
  state at each live migration, spec §7.1); no Filesystem entry in the
  StorageProfile (KubeVirt then asks for RWX Filesystem, which RBD cannot
  give: `ceph-rbd`'s seeded profile is RWX Block only).
- **Metadata service** (`#metadata`): enabled, scope (Labelled / All),
  token audiences and lifetime, vendor-data ConfigMap; an explanation of the
  opt-in label `k4all.magesgate.com/metadata: enabled`, the ServiceAccount
  label, the masquerade interface it needs, and that PodSecurity baseline
  and restricted namespaces are skipped (their VMs keep a cloud-init disk).
  Errors: lifetime under 600 s, an empty audience or the API server's own,
  a ConfigMap name that is not one. The sub-settings wait for the switch.
- Conditions `KubeVirtSettings` and `MetadataService` show when not True.

### 3.9 Node settings (k4all v2.7.0)

`/k4all/settings/nodes`: kubelet (max pods, CPU manager, reserved CPUs with
each node's CPU count, topology manager policy and scope; each "Not set by
k4all" by default) and hugepages (1Gi, 2Mi per node, with the memory per
node: capacity, hugepage bytes, share with a bar) and IOMMU. Clearing a
field removes it (and the objects it leaves empty), so k4all stops owning
it. Checks (`model/nodeSettings.ts`): max pods 10-1000, at most 250 with
Cilium (/24 per node); the static CPU manager needs reserved CPUs; reserved
CPUs must parse as a cpuset, exist on every node and leave one for pods;
hugepages over 50 % of a node warn, over 80 % are refused (the operator's
limit); a topology manager without the static CPU manager only aligns
devices (info). From 0.2.1 (k4all#111), with Virtualization on, the page
lists the KubeVirt CR as the Virtualization page does (same request, no new
RBAC): while the draft's CPU manager is static and the CR does not run
KubeVirt's `CPUManager` gate (`cpuManagerGateMissing` in `model/gates.ts`:
`gateOn` with the version's table), the CPU manager row says that VMs with
dedicated CPUs need it, with a link to `#feature-gates`. Without a CR it can
read, it says nothing.

**The plan**, shown under the form while editing and again in the review:
the action class from the changed fields (max pods only: kubelet restart,
no drain; CPU manager, reserved CPUs, topology: drain and kubelet restart;
hugepages, IOMMU: drain and reboot; the strongest wins; 0 hugepages and
IOMMU off count as absent, as the operator reads them), the nodes in the
operator's order (`nodesettings.ordered`: workers, nodes without a known
`node-type` annotation, control planes, the bootstrap node, by name; the
node running k4all-operator last of all, when its pod can be listed), per
node the drain (none,
drain, or on a single node cordon only) and what follows, nodes on a
release before v2.7.0 skipped until their hop, and what stops (single
node: the workloads, only when it reboots). The review asks for the
acknowledgement on drain classes.

**Rollout** (when `status.nodes` or `spec.nodes` exists): phase (Idle,
Rolling, Pausing, Paused, Blocked), the current node and the message, the
`NodeSettingsRollout` condition with what to do for each reason that holds
the rollout (Invalid, UpgradeInProgress, NodeRefused, DrainBlocked,
DrainTimeout, NodesSkipped, KubeletConfigMissing, KubeletConfigUnreadable;
none for RolledOut, Rolling, Paused), nodes done of total (applied hash
equal to `settingsHash`), per node the phase (done, pending, draining,
applying, skipped) and the message: a pending node's `next: <class>` in
words, and while applying the node agent's message, `waiting: …` as
progress and anything else as a refusal.

Clearing a kubelet field is a change like any other (max pods: restart; CPU
or topology fields: drain and restart). The operator puts back what
`kube-system/kubelet-config` had before k4all first wrote the field, or
removes the field when it had none (kubelet's default: 110 pods, CPU
manager none, ...). It records those values in the ConfigMap's annotation
`k4all.magesgate.com/node-settings` (`prior`); the page reads it when the
user may, and the field's note and the review name the value it goes back
to ("250 (before k4all)", "kubelet default (110)"), else the rule. Pause / Resume write
`spec.nodes.rollout.paused` at once (a JSON Patch on the latest object,
guarded by its generation, rebuilt and sent once more on a conflict), like
Pause on the Upgrades page.

### 3.10 Storage (k4all v2.7.0)

`/k4all/settings/storage`: the Rook/Ceph card (switch, components, refused
uninstalls and waits), the `RookReady` condition, and:

- before the CephCluster exists, the creation inputs: disks
  (`storage.deviceFilter`, a regular expression, with the disks of each node
  from Hangar's node agent inventory: becomes an OSD, in use: skipped, not
  matched; "unknown" without the agent or the permission), below 3 nodes
  (`smallCluster` Refuse / Allow, with what k4all creates for the node
  count: mons, mgrs, pool size, and the no-redundancy warning);
- once it exists: "Created: manage it in Cairn", the CephClusters with
  phase and health, links to Cairn (overview, hosts and OSDs, pools), and
  the creation inputs as read-only facts that do nothing now;
- **Turning Rook off**: while a CephCluster exists the operator keeps Rook
  (the refusal as written), with the steps (Cairn: move or delete what lives
  on Ceph; delete the CephCluster with its cleanup policy if wanted; then
  the uninstall follows); k4all never wipes disks: wipe `/var/lib/rook` and
  the OSD disks by hand before turning Rook on again (D24).

From 0.3.0, with k4all-operator v0.7.0 (capability `rookOptions`; before,
the controls are read-only with "coming with k4all-operator v0.7.0"), the
page adds (k4all#135):

- **Named devices** (`features.rook.storage.nodes`, a creation input like
  `deviceFilter` and exclusive with it): per node, the device paths
  (`/dev/<vg>/<lv>`, `/dev/disk/by-id/<id>`, `/dev/<name>`), checked as the
  CRD and the operator check them (a node named twice, no device, a path
  that is not one; a node not in the cluster or tainted against Rook's pods
  is a warning: the operator waits). The plan counts the named nodes for
  the pool size and the small-cluster rule, the mons every node. The disks
  table shows a disk with LVM (an LVM signature, or device-mapper holders)
  as "LVM: a logical volume can be named" instead of "in use: skipped"
  (Hangar's inventory has no logical volumes, only their disks); with named
  devices it shows "named: becomes an OSD", "named, but in use", "blank:
  can be named". `RookReady` `StorageNodesUnusable` and
  `NamedDevicesWithoutOSD` get what to do (the OSD prepare log, the
  `lvcreate --wipesignatures y --zero y` recipe).
- **Ceph CSI image** (`#csi-image`, `features.rook.csi.imageVariant`: Auto,
  written as absent, Standard, OlderCPUs) and `RookCSIImage` in words, per
  reason (StandardImage, OlderCPUNode, NodeLevelUnknown, NodeLevelPending,
  Override, ComponentOverride, which says when the override can be dropped,
  CheckFailed), with the operator's message as written and each node's
  `k4all.magesgate.com/x86-64-level`. Forcing Standard while a node reports
  v1 or v2 is a warning.
- **Crash collector** (`#crash-collector`): the live
  `spec.crashCollector` of each CephCluster (on, days kept, who last set
  `disable`, from `managedFields`) and Turn on / Turn off, which patches the
  CephCluster itself after a confirm: a JSON Patch testing the
  `spec.crashCollector` read, then `add …/disable`, with
  `fieldManager=k4all-headlamp`, like Cairn's edits. It is not a ClusterConfig
  field (k4all seeds it once and never owns it), so the page never writes it
  there and a change made in Cairn stays; a change made meanwhile fails the
  test and is reported. The button needs `patch` on the CephCluster (a
  SelfSubjectAccessReview); without it the value only.
- **Monitoring** (`#monitoring`, `features.rook.monitoring.enabled` and up to
  8 `labels`) and `RookMonitoring` in words (Enabled, Disabled,
  PrometheusOperatorMissing, CheckFailed). The page reads the discovery of
  `monitoring.coreos.com/v1` and says "install a Prometheus Operator (k4all
  ships none)" before the switch is turned on when ServiceMonitor or
  PrometheusRule is not served (a warning in the review once on); label keys
  and values are checked as Kubernetes does.
- **CephFS** (`#cephfs`, `features.rook.filesystem.enabled`): Not set (with a
  Ceph cluster k4all creates from v2.7.2; an older one stays without it),
  On (created now if missing), Off (never created, nothing deleted), whether
  the StorageClass `ceph-cephfs` exists, and the SELinux limit: pods sharing
  a CephFS volume need the same `seLinuxOptions.level`.

These panels show once Rook is on in the draft or a CephCluster exists.

From 0.3.0, with k4all-operator v0.7.0 (capability `nfs`; before, the
section says "NFS servers need k4all v2.7.2" and writes nothing, since an
older CRD prunes the fields), the page also has NFS StorageClasses
(k4all#128, operator gpillon/k4all-operator#63):

- **NFS storage**: the feature card of `features.nfs.enabled`, with its
  components (csi-driver-nfs, and the snapshot controller, which NFS alone
  now installs: the note says so on a cluster with neither virt nor Rook)
  and the uninstall guard's refusal as written ("uninstall refused:
  csi-driver-nfs: N PersistentVolumes of nfs.csi.k8s.io exist (ns/pvc, …)"),
  as for virt and Rook.
- **NFS servers** (`#nfs`, `features.nfs.classes`): a table with name,
  server:share, NFS version, reclaim policy, on delete, default for VMs,
  volumes (`persistentVolumes`, "N with older mount options" from
  `persistentVolumesOtherOptions`) and the probe in words (numeric owners,
  user names with a link to `docs/nfs.md`, root squashed, a broken check
  with the probe's message, an unreachable server, SELinux labels; a running
  probe says what it waits for), with the operator's own message under it
  and `probe.at` as an age. A removed entry whose volumes still exist
  (`inSpec: false`) reads "Removed; N volumes still use it", without
  actions. An entry the hook skips (a StorageClass or Secret of its name
  that k4all did not make, from the "installed but hook failed" message)
  shows the operator's sentence. StorageClasses of `nfs.csi.k8s.io` that k4all
  did not make are listed: k4all leaves them alone, their volumes keep the
  driver.
- **Add / Edit** dialog: every field, the defaults shown (4.1, the suggested
  `subDir` `${pvc.metadata.namespace}/${pvc.metadata.name}-${pv.metadata.name}`,
  Delete, delete, "0"; empty `subDir` is the driver's folder named after the
  PV), checked as the CRD checks them before the dry run (a DNS-1123 name,
  not `topolvm-provisioner`, `ceph-rbd`, `ceph-cephfs` or another entry's;
  a mount option per line, no comma, no `nfsvers=`, `vers=`, `sec=krb5*` or
  `context=`; the `subDir` variables; the octal mode; one default for VMs).
  A new entry writes every field shown; an edit writes only the fields
  changed, so an absent field stays absent. 4.2 and 4.0 carry the SELinux
  note. On edit, name, server and share are read-only ("to use another
  server or export, add a new entry"); `subDir`, reclaim policy, on delete
  and mount permissions say the class is recreated, the version and the
  mount options that they apply to new volumes only.
- **Remove**: with volumes, a confirmation (they keep working, new volumes
  can no longer use the class); the default class cannot be removed ("pick
  another default first"). A removed entry stays in the table, marked, with
  Keep, until saved.
- **Probe now**: a merge patch that adds the entry to the ClusterConfig
  annotation `k4all.magesgate.com/nfs-probe` (names, comma-separated),
  guarded by the resourceVersion read and sent again on a conflict; the row
  says "Probing" while the annotation names it, or until `probe.at` changes
  after a click. Offered for saved entries whose class exists.
- **Default storage class** (`#default-class`, `spec.storage.defaultClass`):
  TopoLVM (k4all's default, written as absent), each entry, `ceph-rbd` with
  Rook; the live default (`storageclass.kubernetes.io/is-default-class:
  "true"`), topolvm's "waiting: the default StorageClass stays as it is
  until StorageClass X exists", and a warning for a default k4all did not
  make (two defaults: Kubernetes uses the newest).

k4all's NFS classes and their Secrets carry `k4all.magesgate.com/component:
csi-driver-nfs` and `k4all.magesgate.com/nfs-class: <entry>`; the page says
k4all owns every field. It reads no Secret.

### 3.11 Upgrade readiness (k4all v2.7.2)

From k4all-operator v0.7.0 (capability `upgradeReadiness`) the operator
checks what each node's drain and reboot would do, holds a node that
cannot be drained before its cordon, offers fixes (remediations) and puts
back what they changed. The plugin reads only its structured fields
(`src/model/readiness.ts`); messages are quoted, never parsed. Without the
capability none of this is shown and nothing new is written: the page is
0.2.1's, with `drainBlock.ts`'s advice.

- **Before you upgrade** (`/k4all/upgrades`, a panel above the release
  list, and the first step of the start review): the headline
  (`status.readiness.message`, "per hop" when `hops > 1`), the check time,
  whether it sent dry-run evictions, **Check again** (the
  `check-readiness` annotation, a merge patch; "checking" until
  `checkedAt` changes), the cluster's findings, then a card per node in
  upgrade order: Blocks first, Disrupts, Info folded, the `truncated`
  count. Each option shows its catalog name, its risk (None / Downtime),
  its mode (auto: k4all does it by itself; off: reported only) and its
  summary. Only options whose action changes an object are fixes; the
  catalog's other actions change nothing (k4all-operator's `Changes()`):
  `acknowledge` (Acknowledge) is the finding's Accept, and
  `ceph-wait-health` (WaitFor) is a gate, shown as "k4all waits: wait for
  Ceph to be healthy", never applied, approved or chosen as a safe fix,
  whatever mode the operator writes on it (the API needs one); its Accept
  lets one node go on a warning. In the start review, Blocks take a radio (one fix, "fix it
  myself", or "go on") and Disrupts checkboxes (fixes, "accept");
  **Approve all safe fixes** ticks every fix with `risk: None`, the first
  one for a finding that blocks, never "go on". The choices become
  `spec.approvals` with `release` = the release being started, merged into
  the start patch (generation test, dry run, diff): approvals of that
  release that answer an option the review showed are replaced, all others
  stay. While an upgrade runs, the same cards answer at once (below). A
  report for another release (the operator checks `targetRelease`, else
  the newest available) says so.
- **Live blockers**: on the progress panel, `status.nodes[].blockers` with
  the same cards. **Apply fix** adds one approval (`add /spec/approvals/-`,
  or the list created under a generation test, rebuilt once on a
  conflict), `release` = `spec.targetRelease`, no `node` (the fix holds for
  every node of the upgrade). **Accept** adds one with `decision: Accept`
  and the node; for a Blocks finding a confirmation says that the node is
  cordoned and drained anyway, up to the drain timeout (bare pods: deleted
  by the drain; an etcd member that is away: the Kubernetes API stops). An
  answer given shows as "approved" / "accepted". For a Blocks finding an
  approval of `acknowledge` without `decision: Accept` is none (operator
  v0.8.5): the card says so and offers Accept. An Accept older than its pod is
  known only from the operator's message on the blocker, so the report does not
  show it. Accept then writes the entry anew: the same one once more, or one
  of two taken out, because only a changed list has a new time. A fix that is applied
  (a record `Applying` or `Applied` for the node) takes the place of the
  Accept, here and in the report: an Accept does not undo it. The card says
  how to go on without it: pause before the node is cordoned, accept in
  "Before you upgrade", resume. Before operator v0.8.3 (`acceptStopsAuto`)
  a fix in mode auto also has to be set to ask, and an approval always has
  to go, because it wins over an Accept. A fix
  that failed (`RemediationFailed`) shows as failed with why, the other
  options of its finding, Accept and **Retry**. From operator v0.7.1
  (`retryRemediation`) Retry names the card's record: the
  `retry-remediation` annotation gets the id of the record with the card's
  fix, target and node, phase `Failed` and `hop` = `status.currentHop`,
  after the ids still there, in a merge patch with the resourceVersion read
  (the operator removes the annotation once read: a patch on an older object
  would set those ids again); "retry asked" while the annotation names it.
  No such record: no Retry, never the wide one. Before v0.7.1 the card keeps
  the wide `retry` annotation, which applies every failed fix of the node
  again. The caption says which, and that a fix retried while another
  failed fix holds the node waits for that one (gpillon/k4all-operator#100,
  gpillon/k4all-operator#110). The node-level Retry stays the wide one. The
  `Blocked` condition is a banner under the header (its reason as the
  title, the message), `RulesInvalid` another.
- **What k4all changed**: `status.remediations`: object, fix, node, hop,
  by (approval, auto), what was set (`message`), when (`appliedAt`), phase.
  **Put back now** (records Applying, Applied or Failed) sets the `restore`
  annotation to the record id after a confirmation (for a node that is not
  coming back; a field changed since is left alone).
- **Headlamp moves**: Headlamp runs one replica. Its pod's node (a list of
  pods in `headlamp`, `app.kubernetes.io/name=headlamp`, when the user may)
  gets a note on its card: the page is gone while the pod moves, or for the
  whole hop when the report has a `PinnedToNode` finding in `headlamp`,
  with `kubectl get clusterupgrade k4all -w` and `kubectl get events
  --field-selector involvedObject.name=k4all`. Without the right to list
  those pods it says so once, above the cards.
- **Settings → Upgrades** (`/k4all/settings?tab=upgrades`,
  `spec.upgrades.remediations`): the catalog of operator v0.7.0 as a table
  constant (the operator publishes none; the plugin is pinned with it): what
  each fix does, its risk spelled out, a mode (auto, ask, off; left out:
  ask, and choosing ask removes the entry). `auto` is disabled for the
  entries the catalog does not allow it, with the reason;
  `ceph-wait-health` is built in, with no mode. An id the table does not
  know is shown read-only, "unknown to this addon"; the `UnknownRemediation`
  condition is a banner. Saved through the settings flow.
- **Node settings** (3.9): the rollout panel lists
  `status.nodes.perNode[].blockers` with the same cards; Apply fix and
  Accept write `spec.nodes.rollout.approvals` at once with `settingsHash` =
  `status.nodes.settingsHash`, as Pause does; `status.nodes.remediations`
  as a table (no Put back now: the restore annotation is the
  ClusterUpgrade's). A paused rollout lists no blockers, so the card
  of an applied fix says to set a fix in auto to ask, then to accept after
  the resume. The parsed advice stays for a rollout without
  structured blockers.
- **Drain settings**: `spec.drain.confirmDisruptions` ("ask also for
  disruptions") in the start review and the upgrade settings.

### 3.12 Network (k4all v2.7.7)

`/k4all/network`, plugin 0.6.0: how the nodes are wired, and the bridges
and networks k4all makes on them, for someone who knows a virtualizer's
"virtual switch" and "port group" and not nmstate. The page writes four
kinds of `k4all.magesgate.com/v1alpha1`, all cluster-scoped, and reads the
inventory k4all-operator keeps in `NodeConfig.status.network` and
`status.firewall`:

| Kind | In the page | What the operator makes of it |
|---|---|---|
| `NetworkBridge` | a bridge: an Open vSwitch bridge on every node or on the nodes its `nodeSelector` picks, with a NIC, a bond or nothing as uplink | one nmstate policy per node |
| `ClusterNetwork` | a network: a VLAN (or the untagged network) on a bridge; node access (an address per node) and/or workload access (VMs and pods) | an interface per node, NetworkAttachmentDefinitions |
| `NetworkTest` | a network test, on a network or as a probe of a VLAN not configured yet | pings between the nodes, results in status |
| `FirewallRule` | ports opened on the nodes | firewalld rules where firewalld runs |

The words are the glossary's (`GLOSSARY.md`, "The node network"): network
bridge, uplink, cluster network, workload network (never "VM network": pods
attach too), main interface and main address (the one the node reaches the
cluster through), node address, free NIC.

The header shows the cluster's CNI by name ("Pod network: Cilium",
`status.activeCNI`, else `spec.networking.cni.type`). Nothing else on the
page branches on the CNI, with one exception in the review (below). The
recommended path never involves it: a bridge on free NICs.

**Tabs** (`?tab=`):

- **Topology** (default). One lane per node; in it, left to right: NICs
  (link, speed, MAC, the switch port LLDP reports) → bond (mode) → bridge →
  networks (VLAN, the node's address) → who uses it (the node itself, or
  "VMs and pods" with the attachment's name). Lines join them; a network
  has the same colour on every node. The main interface carries a **MGMT**
  badge, wherever it is (a NIC, or the bridge's port once the address
  moved), and its address is drawn as "Main address". A bridge whose node
  selector leaves a node out is not drawn there. Free NICs are dashed and
  say "Free"; their details offer **Make a bridge on this NIC** and a
  probe. Every box has a tooltip with its full name and detail (the bond
  column is wide enough for "bond-br-data" and "LACP").
  Hovering or focusing a box lights up its path on the node and the same
  network on the other nodes; a click opens a side panel with the
  inventory's facts and the actions (edit, add a network, test, how to
  attach); the panel opens below Headlamp's app bar (its top is measured,
  `SidePanel` in `parts.tsx`), and its backdrop leaves the app bar alone.
  State is a colour and an icon and a word: Up, Down, Free,
  Applying, Waiting for confirmation, Failed, Rolled back, Adopted. A node
  where firewalld runs has a shield. For many nodes: filter by name, "only
  nodes that need attention", compact rows, expand/collapse all; with more
  than three nodes, a node whose layout equals an earlier node's starts
  collapsed with "same layout as node-1" (unless something is wrong on
  it). The drawing is HTML buttons over an SVG of lines, placed by
  `layoutNode` (`model/networkTopology.ts`): text stays text, every box is
  reachable by keyboard and has an aria-label that says kind, name, node,
  state and detail.
- **Networks**: name, bridge, VLAN, subnet, roles, node access ("3/3
  nodes"), attachments, phase, with create, edit, delete, test and "how to
  attach". A new network starts from what it is for (Workload network,
  role `workload`, default name `workloads`; Storage network, Storage
  replication, Live migration, Custom), which fills roles and access.
  Static node addresses are typed per node, for the nodes the bridge is
  on, or filled from a start address (checked: inside the CIDR, no
  duplicates); an address a node outside the bridge's nodes has already is
  shown, kept, and said to be unused.
  With workload access and `features.ovsCni` off the dialog says so and
  links Settings → Features; the network can still be saved. After
  creation: the snippets to copy (KubeVirt `multus.networkName:
  default/<name>`, the pod annotation `k8s.v1.cni.cncf.io/networks`).
- **Bridges**: name, uplink per node (and "only on ..." when the node
  selector does not pick every node), MTU, whether it carries the main
  address, networks, phase. The dialog (`BridgeDialog.tsx`) has three
  steps on one page:
  1. **Where**: **All nodes** (default, no selector), **Chosen nodes**
     (written as `matchExpressions: [{key: kubernetes.io/hostname,
     operator: In, values}]` with each node's hostname label, its name when
     it has none), or **By label** (`matchLabels`, typed as `key=value`,
     with the labels some nodes have as suggestions and the nodes that
     match shown live). A selector the form cannot show (other operators,
     several expressions) is
     shown as written, read only, with a link to the object in Headlamp;
     it is kept unless another way is chosen. `NodeTargetPicker`
     (`NodePicker.tsx`), shared with the firewall dialog;
     `model/nodeSelection.ts`.
  2. **Uplink**: **Choose NICs** (first, and the choice when a node has a
     free NIC: it does not touch the nodes' main interface), **The node's
     main interface** (for nodes with a single NIC; shows the risk line at
     once), **No uplink (internal)**. The main interface is refused, per
     node, where the operator would refuse it (`mainInterfaceProblem`,
     mirroring the `defaultRoute` case of `network_plan.go` and `uplink()`
     in `nodeconfig_ovs.go`): no default route; the main address on an OVS
     bridge already (the legacy `ovs-bridge`, or another k4all bridge),
     unless it is the bridge being edited and the route goes through it; a
     main interface that is not an ethernet, bond or VLAN interface, or is
     a port of something else.
  3. **On each node**, the mapping editor (`BridgeMap.tsx`,
     `model/bridgeMap.ts`): one row per node of the cluster's Nodes and
     of the inventory, shown even before any node has reported its NICs
     (so Chosen nodes can be ticked; a row without an inventory says so)
     (name, role, an in/out checkbox with Chosen nodes), its NICs as ports in a line (the name, whole up to
     15 characters, then a line with MGMT, speed or "no link", the use that
     locks it; MAC and LLDP neighbour in the tooltip; a test pins the port
     and box widths to 15 characters), and from the picked ones wires down to a line that runs
     into a bond box (two or more NICs; the bond's name and mode as the
     operator makes them: the spec's `bond.name`, else the bond the node
     reports, else `bond-<bridge>` shortened past 15 characters as
     `shortInterfaceName` does, with a SHA-256) and on into the bridge
     box. Ports are buttons with `aria-pressed` and an aria-label
     with node, state and link. A NIC another bridge, bond, VLAN or address
     uses is hatched with a lock and cannot be picked, the reason on hover;
     the main interface cannot be picked as a NIC (the second uplink choice
     is the way); a NIC without link can, with a warning mark and a dashed
     wire. **Same NICs on every node** (default): a click picks the NIC of
     that name on every selected node; a node that lacks it gets a dashed
     ghost port and an error ("set the NICs per node, or take the node
     out"). **Different per node**: every node keeps the common NICs until
     it is given its own; a click changes that node only, each row has
     "use these NICs on every node" and **No uplink on this node**, and
     the spec gets `spec.nodes[]` entries only for the nodes given an
     uplink of their own that differs from the NICs most nodes have. A
     node with no uplink of its own, or one that has not reported its
     NICs, gets no entry; while one does, the common uplink stays the
     form's. Only "No uplink" writes `uplink: {}`; a node whose NICs were
     all unticked is an error ("pick its NICs, or choose No uplink"), never
     an empty uplink. With more than six nodes: a filter, "only nodes with a
     problem", a scrolling list, and **Compact** (on): a node with the
     common NICs and nothing wrong folds to one line ("eno4 · like the
     others", **Show NICs**); the first node, and any node with a problem
     or its own NICs, stays open. Per-node uplinks the editor does not edit
     (`defaultRoute` on one node, any override when the common uplink is
     not NICs) are shown as "set in the bridge's YAML" and kept; so are the
     entries of nodes outside the selection, a bond's name, and a bond
     mode nobody changed (bonds with different modes keep theirs until a
     mode is chosen for all). The spec is minimal and round-trips:
     `bridgeSpecOf(bridgeFormOf(b), b.spec)` is `b.spec` for every spec
     the API takes (a test generates them: `uplink: {}`, `interfaces: []`,
     `defaultRoute: false`, bonds of one NIC, named bonds, mixed modes,
     entries that repeat the common uplink, entries of unknown or
     unselected nodes, a description with spaces), so an edit that changes
     nothing sends nothing. What the form did not change is written as the
     bridge wrote it; a new bridge's common uplink is the NICs most nodes
     have, an edit keeps the bridge's own.

  The review adds **On each node**: for every node, the uplink before and
  after and what happens: gets the bridge, uplink changes (rebuilt),
  unchanged, bridge removed (its NICs become free, and its networks leave
  with it: the node addresses it loses are listed, with a warning item per
  node), or not touched. Bridges no NetworkBridge describes are listed as
  **Adopted**, read only; networks can go on them.

  **The main bridge** is `ovs-bridge`, on the nodes' main interface. The one
  that the installation made is Adopted, with no Edit
  (`isInstalledMainBridge`): k4all-operator does not change or remove it. A
  NetworkBridge made by hand for it is Adopted too, and its Delete says that
  the bridge stays. On a cluster installed without it, **Add the bridge on
  the main interface** opens the dialog with the name and the uplink fixed,
  and the bridge is then one as any other. It is offered when no bridge has,
  or asks for, the main interface of a node.

  **Delete** first reads what uses the bridge (`readBridgeUse`,
  `src/model/bridgeUse.ts`), by the operator's own rules: networks on it,
  NetworkAttachmentDefinitions k4all did not make that name it (as bridge, as
  the master of a macvlan, ipvlan or vlan, or by resource), VMs whose spec
  names an attachment on it, and pods attached through one or that ask for
  the bridge's ovs-cni resource. With one of
  them there is no Delete button, only the list. The lists are read again
  right before the delete is sent. A list the user may not read stops the
  delete with an operator before v0.8.0, which does not look itself
  (capability `bridgeInUse`). The main bridge also asks for its name. A
  bridge or a network that is deleted and held by the operator (condition
  `InUse`) shows the operator's message on every tab (`HeldDeletes`); without
  the condition nothing is said. An error is not an empty list: "no such
  kind" counts as none only when the CustomResourceDefinition is not there.
  A user who may not list pods can still delete a bridge that no attachment
  names, and is told that a leftover pod is not seen.
  Lists that do not answer in 30 seconds are said to be unknown, with "Look
  again"; nothing is sent. An Adopted node with the reason
  `WaitsForTakeOver` (no operator writes it today) has the bridge of the
  installation, which k4all takes over first; on one with `Adopted` the
  bridge stays.
- **Interfaces**: the inventory as a table, filtered by node, type, "free
  NICs only".
- **Tests**: run a NetworkTest on a network (its gateway is a target
  already) or probe a VLAN on a bridge or on a NIC that is in no bridge,
  with optional temporary addresses, nodes, extra targets and an MTU
  check. Nodes and addresses are offered only for the nodes the test can
  run on (`testNodesOf`: those of the network's bridge, of the bridge, or
  with the NIC), and a change of network, bridge or NIC drops the ticks
  and addresses outside them (`fitTestForm`). A probe address in use is
  refused under the node's address, as the operator refuses it: a node's
  own address, a node's default gateway, or one given to another node of
  the test. A test changes nothing, so it is created at once
  (`generateName`), without a review. The result is a node × node table
  (reachable, loss, round trip, MTU, the peer's MAC), the targets and the
  operator's summary, filled in while the test runs; with a single node
  the node × node table is left out and a line says so. The newest twenty
  tests are listed and can be deleted.
- **Firewall** (shown when `firewallrules` is served): per node whether
  firewalld runs, its zones with interfaces and open services and ports
  (read only), and the FirewallRules (ports, open to, nodes, made by,
  phase). "k4all only opens ports here; it never closes one." Where
  firewalld does not run the page says "firewalld is not running: every
  port is open", and a rule there is *Not enforced*, in a neutral tone:
  not an error. Creating starts from presets (Ceph monitors, Ceph OSDs,
  NFS, iSCSI, Custom); the source is Anywhere, a ClusterNetwork (the rule
  follows its CIDR) or CIDRs, and the spec has only the chosen one (the
  operator adds a network's CIDR to the sources, so a network left behind
  would open more); a rule written with both keeps both, said in a note,
  until another source is chosen; nodes are all, chosen (node chips with
  `aria-pressed`) or by label, the same `NodeTargetPicker` and selector as
  a bridge's. A rule with
  `app.kubernetes.io/managed-by` is shown as "made by cairn" and is read
  only: that console writes it again. Whether firewalld runs is
  `spec.networking.firewalld`, an install-time choice the page only shows.
- **Advanced**: nmstate's policies and enactments and the
  NetworkAttachmentDefinitions, each marked "made by k4all" (label
  `network.k4all.magesgate.com/managed`) or "not k4all's", with the YAML
  and a link to Headlamp's own page. Read only.

**Safe changes.** Creating or editing a bridge or a network opens a review
like every settings change (server dry run, change list, YAML diff of the
spec, the payload), plus:

- a **risk line** from the model (`bridgeRisk`, `networkRisk`): "This
  changes the interface the nodes use to reach the cluster" when the change
  takes or releases the main interface of a node the bridge is on, before
  or after (a `defaultRoute` uplink, a NIC that carries the main address,
  or an edit or MTU change of a bridge that carries it); "Whether this
  touches the nodes' main interface is not known: a node has not reported
  its NICs" when the bridge takes or gives back NICs on a node without an
  inventory (it is treated as risky: the confirmation is on and fixed);
  else "This does not touch the nodes' main interface";
- when the main address moves onto a bridge and the CNI is Cilium, one more
  line: "Cilium is told to use the bridge as its device, and k4all restarts
  the Cilium agent of each node once, one node at a time. A node's address
  moves onto the bridge once its new agent is ready; if the agent does not
  come back, the change stops there with the address where it was" (the
  operator does it in the node's turn: `RestartsCilium`, or
  `CiliumNotReady` when it does not come back). Never on the free-NIC path.
  Where k4all does not manage Cilium (the release's component is
  Unmanaged) the line says instead that the bridge will wait until the
  admin adds it to Cilium's devices, and that the page then shows how;
- when the main address of a control-plane node (bootstrap or control)
  moves onto a bridge or off one and the cluster has a VIP: "The cluster's
  API address", with what happens to it on those nodes, by name. The VIP is
  bound to an interface, so it must follow. `vipOutcome(ha, nodeKind,
  uplinkMode)` (`networkVip.ts`) is the operator's rule, and the one place
  that has it:

  | `cluster.ha` | On a control plane whose main interface the bridge takes |
  |---|---|
  | `type: none`, or `kubevip` without `apiControlEndpoint` | nothing |
  | `kubevip`, `interface` empty or `auto` | k4all moves the API address to the bridge, one control plane at a time (a line of the review) |
  | `kubevip` with an `interface` set by hand | refused: free NICs, or `auto` first |
  | `keepalived` | not supported from k4all v2.8.0: refused, with the link to the guide |

  A refusal is an error of the form, under the uplink, and marks the nodes'
  rows in the map, so it never gets to a review. Only nodes whose main
  address moves count: an MTU change of a bridge that carries it already is
  not refused. Off a bridge (it is deleted, or leaves the node) the form
  refuses nothing: the review and the delete dialog say that k4all moves
  the API address back, or, where it cannot, that the main address goes
  back only to the NIC that has the API address already. What only the node
  knows (the host tool missing, another interface in its manifest) the
  operator reports there: `VIPRefused`, `MovesVIP`, `VIPNotMoved`;
- the three protections, in words: nmstate's own rollback when a node loses
  its gateway or the API server, one node at a time, and the confirmation;
- **Undo automatically unless I confirm within [1, 2, 5, 10 min]**: on and
  fixed for a risky change, on and optional otherwise. Saving writes the
  annotation `network.k4all.magesgate.com/confirm-timeout` in the same
  request as the spec.

While `status.confirmation` is `Waiting` for the object's current
generation and has a `deadline`, every tab (and, as one line, the
Overview) shows a banner with a countdown to the deadline and two
buttons. The Overview's line reads the bridges and networks through
`useWaitingNetworkLists` (api layer), and only when discovery lists
`networkbridges` and `clusternetworks`: an older operator gets no
requests. **Keep the change** is one merge patch on one annotation:
`confirmed-generation: "<status.confirmation.generation>"`; the operator
then drops the timeout itself (the plugin does not remove it: without a
timeout the operator confirms whatever generation is current). **Undo
now** reads the object and decides on that read: it JSON-Patches the
spec back to the `last-confirmed-spec` annotation, removing the timeout
(so the operator applies the old spec as confirmed), under a test of the
generation; an object that was never confirmed has nothing to go back to
and is deleted, with `preconditions` (uid and resourceVersion of the read)
so that a confirmation recorded meanwhile makes the delete fail instead;
without the timeout annotation there is nothing left to undo. Both are disabled for a user who
may not patch. If the change cut the admin off from Headlamp, nobody
clicks, and the operator undoes it at the deadline: the banner is for the
case where the page still works. `Waiting` without a deadline means the
change is still on its way to the nodes (the operator sets the deadline
once every node has it): the banner says so, with the progress ("1 of
3 nodes done · now node-2") and, before a node's address moves under a
Cilium k4all manages, what k4all does with its agent ("k4all restarts the
Cilium agent of node-2 ...") or what the bridge waits for, in the
operator's words. **Keep the change** is disabled and **Undo
now** is offered. A `deadline` with `stoppedAt` is of a rollout that
stands still before every node has the change: the banner says "the change
is not on every node" with the operator's message (how many have it, where
it stopped, when it is undone), the countdown to that, and both buttons.
When it goes on the deadline goes and `stoppedAt` stays until one more node
has the change: the banner of a change on its way adds the operator's
message, which says what happens if it stops again. `Reverting` means nobody
kept the change and the operator is taking the nodes back to the last
confirmed spec (or removing an object never confirmed): the banner says
"the change is being undone" with the operator's message, which names the
nodes not there yet, and offers no button; the tables and the topology
say "Being undone", except on a node that has it back, until `Reverted`.
`RevertFailed` (operator v0.8.5) means that a node could not be taken back
and upgrades wait for a person: an error banner with the operator's message
alone, which has the node, the reason and the ways on. **Accept as it is**
asks first (what goes on, what the node keeps, the warning about a reboot),
then writes `confirmed-generation` with the generation the object has now,
not the one in the confirmation: the undo made a new one. Once it is written
the banner is an info without the button. No button either while the phase is
`Applying`: the API server refuses the undo, and an Accept would free no upgrade.
A bridge or network that is being deleted with its change not kept ("Undo
now" on an object never confirmed) shows "it is being removed: the change
is being taken back", also while its confirmation still says `Waiting`,
and offers no button either.
The page writes only the confirm timeouts it offers (1, 2, 5, 10 min:
Go durations inside the operator's 30s–30m), as the operator fails a
change whose timeout is no duration; that message shows as the object's.
Tables show the rollout ("2 of 3 nodes done · now node-3"), nmstate's
message for each node that failed or was rolled back, and for each node
not done that says why its message, as the operator words them and
wrapped. In front of a message an icon stands for the node's
`status.nodes[].reason`, the operator's enum: `NODE_REASONS` and
`REASON_VIEW` for bridges and networks (`NetworkNodeReasons`, 25 values),
`FIREWALL_REASONS` and `FIREWALL_REASON_VIEW` for firewall rules
(`FirewallNodeReasons`, 13 values); a test pins both lists. A box of the
topology has the same after the phase ("Pending · waits for Cilium"). The
page reads the reason, never the words, with one fallback for an operator
that gives no reason: a message that starts with "outside the
nodeSelector" is `OutsideSelector`. A reason the page does not know, from
a newer operator, gets a neutral icon named by the reason, and its message
as it is. A node the object is being removed from reports Applying with
`OutsideSelector` (an edit took it out of the node selector), `NoAddress`
(a network has no address for it any more) or `Removing` (the object is
being deleted): it is counted apart, "Being removed from node-3: outside
its nodes now", not as a node to roll out to. A
selector the API server takes but the operator cannot use makes the object
Failed with "the nodeSelector is not valid: …", shown as its message.

**A Cilium k4all does not manage.** The operator lets a bridge take a
node's address only once Cilium names it among its devices, and there it
cannot see to that itself. A bridge that is Pending with the reason
`WaitsForCilium` while the release's `cilium` component is not Managed
gets a notice on every tab (`CiliumNotice.tsx`, `networkCilium.ts`): the
steps in order (the devices, `forceDeviceDetection`, the restarts, a
check), with the commands, and **I added it to Cilium's devices**. After a
dialog that says what is declared, and what happens if it is not so, the
button writes `network.k4all.magesgate.com/cilium-device-added: "true"` on
the bridge. The operator still checks what it can read (cilium-config names
the bridge, the agent started after its last change): while it waits, the
notice says it is declared, with the operator's message of what is missing.

Edits are JSON Patches (`application/json-patch+json`), so going from
chosen nodes to a label, or to All nodes, leaves no key of the old
selector behind; an empty Chosen nodes is refused in the form, as `In`
with no values is not a valid selector.

A delete is not covered by the confirmation (there is nothing left to put
back) and its dialog says so; a bridge that carries networks cannot be
deleted. FirewallRules use the same review without the risk line and the
confirmation: an opening cannot cut a node off.

**What the cluster supports.** The page asks for its lists; a 404 means
the kind is not served. Bridges and networks are managed when both kinds
are served; tests and the Firewall tab each need their own kind. The
operator version (`nodeNetwork`, v0.7.5 / k4all v2.7.7, 4.1) only words
the explanation, so a development operator with the CRDs works whatever
its number. Without the kinds the page still shows the topology and the
interfaces, read only, from nmstate's `NodeNetworkState`
(`nmstate.io/v1beta1`), with the interfaces the CNI makes for pods left
out (`cali*`, `vxlan.calico`, `tunl0`, `cilium_*`, `lxc*`, and veths); the
main interface is then the one with the node's InternalIP. Without
nmstate it says that nothing reports the interfaces. The same fallback
fills in a node whose NodeConfig has no `status.network` yet.

**Data.** The four lists are polled every 5 s, every 2 s while a change is
applying, waits for confirmation or a test runs; a write refreshes them at
once. NodeNetworkStates are asked only when a node lacks the operator's
inventory, the Advanced tab's objects only while that tab is open.

### 3.13 Add node (k4all v2.8.6)

`/k4all/add-node`: the operator's `NodeJoinRequest` (v0.9.0), one request
per new node. `src/model/nodeJoin.ts` and `nodeFile.ts`,
`src/api/nodeJoinApi.ts`, `src/components/nodes/AddNodePage.tsx`,
`joinParts.tsx` and `joinFile.tsx`.

**Two ways.** With a file (`form: profile`) a k4all ISO installs the machine
and joins it, and nothing is typed on it. With a command the admin installs
the machine first. The file is first and chosen, because it has fewer steps
and cannot be typed wrong. It cannot erase a disk by accident: the form has
no disk until the admin writes one. The choice is on the page only when both
ways work (`fileWorks`): the served CustomResourceDefinition has
`spec.profile`, and every node runs `FILE_SINCE` (v2.8.6) or later, whose
ISO reads the file. Else the page has the command, and one quiet sentence
says from which release the file works. Nodes on several releases that all
read it: the operator waits for the end of the upgrade, and the form says so.

**The form of the file** has the name (optional), the disk, DHCP or a fixed
IPv4 address, and SSH keys. The checks (`fileErrors`) are the ones of the
operator, the patterns of its CRD and `checkProfile`: change both. An error
is at its field, after the admin has left it or pressed the button, which
brings the keyboard to the first one. The button is never off for an error.
A comment of an SSH key that the operator refuses is left out of the
request. No password: a hash would stand in the request. The network card
and the password hash are in the API only.

**The code** opens the cluster, and for a control plane it is worth the whole
cluster. The rules of the page:

- The Secret of `status.secretRef` is read once, when the page shows the
  code: for the request that was made here, or after "Show the code".
- Only while the phase is `Ready` and the request is not being deleted
  (`codeSecret`). The component that holds the code goes with the phase.
  While the cluster does not answer, the code goes at `expiresAt`.
- It is not in the address, a storage, a log or an attribute such as an
  `aria-label`. An error of that read is said in the page's own words: the
  message of the API client could quote the answer.
- It must be base64, because it goes into a root shell on the new node.

**The file** (`k4allnode.iso` of the same Secret) is worth the same:

- It is read at each press of the download button, and goes to the browser as
  a Blob. No state of the page has it. The object URL is let go 10 seconds
  later, because a browser may take it only after the click.
- When the join closes while it is read, it is not handed out. It must be an
  ISO 9660 image with the label `K4ALLNODE`.
- Its name is the one of the node, or of the request when the node has none.
- The page names the ISO `k4all-attended`, although each one takes the file:
  it is the one that asks, and erases nothing, when it does not find the
  file. The release is the one in the operator's message, which is in the
  file too, and not what the nodes run later.

**What to type** follows the releases of the nodes (`nodeRelease` and
`nodes[].release` in `ClusterUpgrade.status`, not `currentRelease`, which a
cluster patch changes alone): from v2.8.3 `join_cluster.sh` asks for the code,
which keeps it out of the node's journal, and the page says that in one
sentence; before, the code is its argument.
The page asks nothing. The button "My ISO has another release"
(`aria-expanded`) opens the question, and closing it goes back to the nodes.
With no known release, or with nodes on both sides of v2.8.3, the question is
open, with the reason and with nothing chosen, and the page shows the
argument, which works everywhere.

**A control plane** needs a second confirmation. The page reads
`controlPlaneEndpoint` from `kubeadm-config`, as the operator does, and makes
no request when it is missing. When it cannot be read, the request says it.

**Data.** The requests are polled every 10 s, every 2 s while one is open or
its node is not Ready. Closed ones are polled too: `Expired` can become
`Joined`, and `Joined` can become `Failed`. `otherNodeNames` is an alarm at
the top of the page until the request is deleted.

**Rights.** Three SelfSubjectAccessReviews: create, delete, read the Secret.
Without create the page is one sentence. Without the Secret it makes no
request. A review that fails is not a no.

**Machines that wait** (`WaitingMachines.tsx`, `model/waitingHosts.ts`,
`api/waitingHostsApi.ts`), below the ways: Cloister's Hosts of
`cloister-system` in the phase `Discovered`, not approved and not claimed,
polled every 10 s. The approval for a hosted cluster is on Cloister's page,
and so are the boot media. The part is there when the served ClusterConfig has
`features.cloister.bootServer`; without the setting, or without the kind
Host, the page has no such part and no word about it.

| What is so | What the part says |
|---|---|
| the setting is off | what the boot server is for, and the button, with a question before: what runs then, and the ports |
| hosted clusters are on, and Cloister's settings have the condition `BootServerReady` | on: an admin added the boot server. Hosted clusters alone start none |
| the release has no component `cloister-boot`, or `NotInRelease` | it needs a newer k4all, and no button |
| `CloisterBootServerReady` is not True | the message of the operator, and the machines that are in the list all the same |
| Cloister's `BootServerReady` is False | the message of Cloister: machines have no address to reach |
| the Hosts are forbidden | the right is missing. Never "No machine waits" |
| the cluster does not answer | the same, but the machines that it knew stay |

A start from the network needs values in the DHCP server of the admin. The part
links to them, on Cloister's page of the boot media, in the list and beside
the port in the question. Only when the served kind BootMedia has
`status.networkStart` (`servesNetworkStart`): the values came with it. Without
that kind, or when it cannot be read, there is no word about them.

The button writes `features.cloister.bootServer.enabled` at once, outside
any settings draft. The sentence on what becomes of a machine
(`DESTINATION`) names this cluster only when it can be one.

**A machine that waits becomes a node** (`machineJoin.tsx`,
`model/machineJoin.ts`): a request with `form: machine`. The button is there
when the served kind has `spec.machine` and every node runs v2.8.6
(`machineHere`); with an older operator the list has only the link to
Cloister. A machine without `status.start`, `status.startedFrom` or a disk,
or with an open request, has a sentence in the place of the button.

- The form takes the place of the list, and has the machine on top. It is for
  the start (`status.start`) that the admin looked at. When the list has
  another start, or the machine does not wait any more, the form says so and
  has no button. The Host is read once more just before the request, because
  the list is up to 10 s old. After "Look at it again" the disk is chosen
  again; what was typed stays.
- The disk is chosen from the inventory, in advance only when the machine has
  one. `diskChoices` gives the name that is sent: under `by-id`, or the one
  under `by-path` for a disk that has the same serial number and size as
  another, which is the rule of the operator (`machineDisk`). A name that two
  disks have is never sent. A disk with no such name cannot be chosen.
- Name, address and keys have the checks and the fields of the file. The card
  of a fixed address is sent always, by its MAC address; in advance it is the
  one that reached Cloister. The time is 2 h at least, 3 h in advance. How
  much of it the machine has to begin is the operator's rule: the request
  says it (`status.machine.beginBefore`), and the page has no copy.
- `startedFrom` other than `Media`: the list and the form say it, and the form
  goes on only with a ticked box (`allowNetworkStart`). A value that the
  page does not know counts as the network.
- One question before the request, with the machine, its serial number and the
  disk. No word to type: the disk was chosen by hand, one step before.
- The role is a worker, and the form asks for it only when the operator can also
  make a control plane (`servesMachineControl`): an operator that cannot has a
  rule in the served kind that such a machine is a worker. For a control plane
  there is a question of its own before the one about the disk: what such a node
  can reach, and how many there are then (`countWords`, which refuses none). The
  time is 2 h, the only one that the operator takes.
- `whyNoControlPlane` has the reasons why the cluster or the machine cannot do
  it, which are the ones of the operator: change both. No shared API address, a
  start other than `CONTROL_STARTS`, an open request for a control plane, a
  ClusterUpgrade under way or paused, a member of etcd that is not Ready. The
  form says each reason that is known, first what does not pass by itself, and
  its button is off; a question that is open goes away.
  What the page cannot read is no reason: the operator says it before anything
  is erased.
- In the list of requests: the machine with its model and serial number, which
  the request keeps when the Host is gone, the phase of Cloister, a bar while it
  installs, and the operator's message as it is. "Take back" deletes the
  request until `status.machine.fetchedAt`. After that there is no button and
  a sentence says why: deleting the request would not stop the installation.
  `afterwards` says what to do with the machine after a failure, except when
  a node is named: then the message is an alarm of its own. After `fetchedAt`
  the disk can be partly written, unless the message says "Nothing was erased":
  the installer stops before it writes when it does not reach the registry.

### 3.14 The notice of a new release (k4all v2.8.6)

```
 [hl] Headlamp      [ Search          ]      [ (^) k4all v2.8.6 is available | x ]  [cog] [user]
```

An action of Headlamp's app bar (`registerAppBarAction`,
`upgrades/ReleaseNotice.tsx`), so that it shows on every page and not only on
the k4all ones. A panel (`registerUIPanel`) would take a line of every page, and
the k4all Overview is not the page after the login.

- **What**: `releaseNews` (`model/upgrades.ts`): the newest of
  `status.availableReleases` with a path, and "(new minor)" when its stream is
  not the one of `currentRelease`. Nothing while an upgrade is active, while
  `spec.targetRelease` is ahead of `currentRelease` (asked for, not looked at
  yet), or while a node has a `hostPhase` other than ABANDONED (a hop or sync
  that the node runs without the ClusterUpgrade).
- **Data**: one `get` of the ClusterUpgrade `k4all`, on each page and every 60 s.
  `K4allLive` is not there outside the k4all routes. 401, 403 and 404 are no
  notice; when the cluster does not answer, the last answer stays.
- **Put away**: `localStorage`, key `k4all-release-notice-put-away/<cluster>`,
  value the release. Another release is another value, so it shows.
- **Looks**: the colours of the app bar, a border, words and no colour of its
  own. A link and a button, each with its name and a focus ring.
- **Narrow windows** (below `sm`): Headlamp puts the actions into a menu and
  drops for good one that is empty when the menu is made, as this one is before
  its first answer. So the notice is not there.
- **Not known**: the mode of the nodes (`/etc/k4all-upgrade.yaml` is on each
  node only), and whether a release repairs a security fault (no field in the
  upgrade graph or in `availableReleases`).

## 4. Field mapping

Paths are under `ClusterConfig.spec` unless stated. "Consumer" is what acts
on the field with k4all-operator v0.4.0.

| UI control | CR path | Plugin | Consumer and effect |
|---|---|---|---|
| Virtualization switch | `features.virt.enabled` | edit | operator feature gate: installs/uninstalls kubevirt, cdi, virtctl, hangar, hangar-node-agent (Hangar, the VM console, from k4all v2.7.0; kubevirt-manager before) |
| Software emulation | `features.virt.emulation` (`auto`/`true`/`false`) | edit | operator virt hook patches KubeVirt `useEmulation` |
| Argo CD switch | `features.argocd.enabled` | edit | operator feature gate: argocd chart |
| OVS secondary networks | `features.ovsCni.enabled` | edit; with operator v0.8.x not off once installed; set back when refused | operator feature gate: multus-cni, ovs-cni. Off on a running cluster: refused before v0.9.0, from then on only while something needs Multus (condition `SecondaryNetworks`, `Refused` or `Removing`) |
| Bridge on the main interface at install | `features.ovsBridge.enabled` | read-only; set back when refused | what the install starts with. From operator v0.8.0 a later change is refused (condition `MainBridge`) |
| CNI | `networking.cni.type` | read-only; put back when refused; edit where `status.cniSwitch` is | chosen at install. From operator v0.8.0 a change is refused (condition `CNISwitch`), or asks for a cold switch where the operator has it |
| CNI switch approval | ClusterConfig annotation `k4all.magesgate.com/cni-switch-approved` | write at once, merge patch guarded by resourceVersion | JSON `{"to", "accept"}`; the operator starts the switch, and removes the annotation when it ends |
| (status) | ClusterConfig `status.{activeCNI,cniSwitch}`, conditions `CNISwitch`, `MainBridge`, `SecondaryNetworks` | read | what runs, the refusals, the switch's report and progress |
| Ingress dedicated IP (ingress-nginx) | `ingress.nginx.dedicatedIP`, not in the CRD from v2.9.0 | read-only (ingress-nginx releases) | ingress-nginx hook: LoadBalancer on that IP; MetalLB pool |
| Default IngressClass (ingress-nginx) | `ingress.nginx.isDefault`, not in the CRD from v2.9.0 | read-only (ingress-nginx releases) | ingress-nginx hook: `ingressClassResource.default`, host ports vs LoadBalancer |
| Traefik dedicated IP | `ingress.traefik.dedicatedIP` | edit (Traefik releases) | Traefik hook: LoadBalancer Service on that IP; MetalLB pool (`DedicatedIPs`, v0.4.0) |
| Traefik default class | `ingress.traefik.isDefault` (always written) | edit (Traefik releases) | Traefik hook: `ingressClass.isDefaultClass`, host ports vs LoadBalancer |
| Ingress domain | `ingress.domain` | edit (operator v0.9.0+) | the dashboard's host `dashboard.<domain>`, CDI's upload proxy, `status.ingress.domain` for the consoles |
| (inherited) | `ingress.nginx.*` on Traefik releases | read only while `ingress.traefik` is absent | Traefik falls back to it until the operator migrates the key (v0.4.2); a change in the plugin writes `ingress.traefik` |
| Ingress class | Ingress `spec.ingressClassName`, annotations; Service annotation `traefik.ingress.kubernetes.io/service.serversscheme` | edit (Switch to traefik) | Traefik serves the Ingress as class traefik (5.8) |
| Cilium ingress IP | `ingress.cilium.dedicatedIP` | edit | MetalLB pool only; Cilium's ingress controller is not enabled by the operator (O-6) |
| L2 announcements | `networking.cni.cilium.l2announcements` | edit (Cilium) | Cilium hook values |
| Hubble | `networking.cni.cilium.hubble` | edit (Cilium) | Cilium hook values (relay + UI) |
| Gateway API | `networking.cni.cilium.gatewayAPI` | edit (Cilium) | Cilium hook values |
| Additional devices | `networking.cni.cilium.additionalDevices` | edit (Cilium) | Cilium hook `devices` (plus `ovs-bridge`) |
| firewalld | `networking.firewalld.enabled` | read-only | node scripts at install |
| Pod / service network | `cluster.podNetwork`, `cluster.serviceNetwork` | read-only | kubeadm init; Calico Installation at first install |
| API endpoint | `cluster.apiEndPointUseHostName`, `cluster.customApiEndPoint` | read-only | kubeadm certificates and kubeconfigs |
| HA | `cluster.ha.type`, `.apiControlEndpoint`, `.apiControlEndpointSubnetSize`, `.interface` | read-only | install-time VIP (kube-vip); `type` also selects the kube-vip component and the ingress loadBalancerClass |
| Proxy | `proxy.httpProxy`, `.httpsProxy`, `.noProxy` | read-only | `setup-proxy.sh`, once per node at install, from `/etc/k4all-config.yaml`; not used in-cluster (H-3) |
| Overrides of component X | `componentOverrides.X.values`, `componentOverrides.X.helmArgs` | edit (Helm components) | operator deep-merges values over the release values, then applies helmArgs with Helm's `--set` parser |
| Management | ReleaseManifest `spec.components.X.management` | edit | operator: Managed / Unmanaged / Removed (uninstall) |
| Re-apply | ReleaseManifest annotation `k4all.magesgate.com/force-resync: X\|all` | write | operator resets Installed+Managed components to Pending and removes the annotation |
| KubeVirt gates k4all turns on / off | `features.virt.kubevirt.featureGates` / `.disabledFeatureGates` | edit (operator ≥ v0.6.0) | VirtHook merges them into the KubeVirt CR (§7.2 of the v2.7.0 spec), records them in the CR annotations |
| VM state StorageClass | `features.virt.kubevirt.vmStateStorageClass` | edit (≥ v0.6.0) | VirtHook writes the KubeVirt CR's `vmStateStorageClass` |
| Hangar node agent | `features.virt.hangar.nodeAgent` | edit (≥ v0.6.0) | `hangar-node-agent` component installed unless `false` |
| Metadata service | `features.virt.metadata.{enabled,scope,tokens.audiences,tokens.expirationSeconds,vendorDataConfigMap}` | edit (≥ v0.6.0) | `k4all-metadata` component (MutatingAdmissionPolicy) |
| Rook/Ceph | `features.rook.enabled`, `.storage.deviceFilter`, `.smallCluster` | edit (≥ v0.6.0); the inputs read-only once a CephCluster exists | rook gate: rook-ceph, ceph-csi-drivers, cairn; RookHook creates the cluster once |
| Named devices | `features.rook.storage.nodes[].{name,devices[].name}` | edit (≥ v0.7.0); read-only once a CephCluster exists | RookHook: `storage.nodes` of the CephCluster it creates, `useAllDevices: false` |
| Ceph CSI image | `features.rook.csi.imageVariant` (absent = Auto) | edit (≥ v0.7.0) | ceph-csi-drivers hook: the image set `rook-ceph/k4all-cephcsi-<tag>`, condition `RookCSIImage` |
| Ceph metrics | `features.rook.monitoring.{enabled,labels}` | edit (≥ v0.7.0) | RookHook: Rook's monitoring values, the CephCluster's `spec.monitoring` and `spec.labels.monitoring` (owned), PrometheusRule `rook-ceph/k4all-ceph-alerts`; condition `RookMonitoring` |
| CephFS | `features.rook.filesystem.enabled` | edit (≥ v0.7.0) | RookHook seeds `rook-ceph/cephfs`, StorageClass `ceph-cephfs` once |
| Crash collector | CephCluster `spec.crashCollector.disable` | write at once (Turn on / off), JSON Patch on the CephCluster | Rook; k4all seeded it once and never owns it |
| Hangar guest bridge | `features.virt.hangar.guestBridge` | edit (≥ v0.7.0) | `hangar-guest-bridge` component installed unless `false` |
| NFS storage | `features.nfs.enabled` | edit (≥ v0.7.0) | nfs gate: csi-driver-nfs; the snapshots gate also with nfs; uninstall refused while PVs or VolumeSnapshotContents of `nfs.csi.k8s.io` exist |
| NFS servers | `features.nfs.classes[].{name,server,share,nfsVersion,mountOptions,subDir,reclaimPolicy,onDelete,mountPermissions,defaultForVMs,cloneStrategy}` | edit (≥ v0.7.0); server and share fixed per entry | NFSHook: one StorageClass and Secret `csi-nfs/<name>-mount-options` per entry, the probe |
| Probe now | ClusterConfig annotation `k4all.magesgate.com/nfs-probe: <name>[,<name>…]` | write at once, merge patch guarded by resourceVersion | NFSHook starts the probes and removes the annotation |
| Default storage class | `storage.defaultClass` (absent = TopoLVM) | edit (≥ v0.7.0) | the new default annotated before TopoLVM's goes; topolvm waits while the class does not exist |
| (status) | ClusterConfig `status.features.nfs.classes[].{storageClass,inSpec,persistentVolumes,persistentVolumesOtherOptions,probe}` | read | the NFS servers table |
| Node settings | `nodes.kubelet.{maxPods,cpuManagerPolicy,reservedSystemCPUs,topologyManagerPolicy,topologyManagerScope}`, `nodes.hugepages.{1Gi,2Mi}`, `nodes.iommu` | edit (≥ v0.6.0) | node-settings controller: `kube-system/kubelet-config`, kernel arguments, one node at a time |
| Rollout pause | `nodes.rollout.paused` | write at once (Pause / Resume) | stops before the next node |
| (status) | ClusterConfig `status.{observedGeneration,lastReconcileTime,features}` | read | applied/stale indicators, feature readiness |
| (status) | ClusterConfig `status.nodes.{settingsHash,rollout,perNode}`, conditions `PodNetworkOverlap`, `KubeVirtSettings`, `NodeSettingsRollout`, `RookReady`, `MetadataService` | read | rollout progress, banners |
| (other APIs) | KubeVirt CR (`developerConfiguration` gates, the k4all annotations, `observedKubeVirtVersion`), StorageClasses, CDI StorageProfiles, CephClusters, the operator's pod node, Hangar's node agent `inventory.json` (pods/proxy) | read, polled every 30-60 s | gates, VM state, Rook, plan order, disks |
| (status) | ReleaseManifest `status.{conditions,components}`, `spec.osImage.imageTag`, `status.resolvedOSImageTag` | read | health, states, versions, k4all release, operator version (4.1) |
| (status) | Node annotations `k4all.magesgate.com/upgrade-in-progress`, `release`, `node-type`, `upgrade-phase`, `upgrade-message` | read | hop per node, release, role, host phase and HOLD reason |
| (status) | NodeConfig `status.{nodeType,availableInterfaces}` | read | node role, device suggestions |

### 4.1 Capabilities of the installed operator

The plugin is pinned per k4all release, the operator moves with the
ReleaseManifest sync. What the plugin offers is read from the operator
version (`status.components["k4all-operator"].installedVersion`, else the
release's spec version) in one table, `src/model/capabilities.ts`:

| Capability | Since | Effect in the plugin |
|---|---|---|
| `clusterUpgrade` | v0.4.0 (k4all v2.4.0) | explains a missing ClusterUpgrade API (the API itself is detected by discovery) |
| `activeCNI` | v0.8.0 (k4all v2.8.0) | `status.activeCNI` is shown as what runs (before, a copy of the spec) |
| `virtSettings` | v0.6.0 (k4all v2.7.0) | gates, VM state, node agent, metadata on the Virtualization page |
| `nodeSettings` | v0.6.0 (k4all v2.7.0) | the Node settings page and its Pause / Resume |
| `rookStorage` | v0.6.0 (k4all v2.7.0) | the Storage page; Rook in the Overview |
| `rookOptions` | v0.7.0 (k4all v2.7.2) | named devices, the Ceph CSI image, monitoring and CephFS on the Storage page (3.10) |
| `guestBridge` | v0.7.0 (k4all v2.7.2) | the guest bridge switch on the Virtualization page (3.8) |
| `nfs` | v0.7.0 (k4all v2.7.2) | NFS storage, the NFS servers and Probe now, the default StorageClass on the Storage page (3.10); NFS in the Overview |
| `upgradeReadiness` | v0.7.0 (k4all v2.7.2) | the readiness report, live blockers, records, Check again, approvals, Put back now, `confirmDisruptions`, Settings → Upgrades, the rollout's blockers and approvals (3.11) |
| `bridgeInUse` | v0.8.0 (k4all v2.8.0) | a list of a bridge's users that the user may not read does not stop a delete: the operator holds it itself (3.12) |
| `nodeJoin` | v0.9.0 (k4all v2.8.6) | words why the Add node page cannot work; the page itself is gated on the kind being served, its file on `spec.profile` in the kind and on the release of the nodes (3.13) |
| `machineJoin` | v0.9.0 (k4all v2.8.6) | the release that every node has to run before a machine that waits can become a node; the operator's part is gated on `spec.machine` in the served kind (3.13) |
| `nodeNetwork` | v0.7.5 (k4all v2.7.7) | words why the Network page cannot manage bridges and networks; the page itself is gated on the kinds being served (3.12) |
| `ovsCniOffGuard` | v0.8.0 (k4all v2.8.0) | the switch of OVS secondary networks cannot be turned off once Multus is installed, and the warning of an older operator goes (4.1) |
| `ovsCniOff` | v0.9.0 (k4all v2.8.6) | the switch can be turned off, with what is removed and what keeps it; the Components page sends there to remove Multus (4.1) |
| `clusterPatches` | v0.8.0 (k4all v2.8.0) | the sentence on cluster patches in "How upgrades run"; everything else about them follows the fields of the ClusterUpgrade (3.2) |
| `virtUninstallGuard` | v0.5.7 (k4all v2.6.6) | turning Virtualization off is reviewed as "uninstalls once nothing runs on them" (the operator keeps KubeVirt and kubevirt-manager while VMs exist, CDI while DataVolumes or PVCs made by CDI exist); older operators are reviewed as deleting KubeVirt and CDI from under running VMs |

An unknown or unparsable version has no optional capability.

**The CNI switch has no version here.** Its gate and the one of the OVS
bridge stood at v0.8.0 and opened by the number alone, while that operator
refuses both changes (plugins up to 0.6.0 still open them; the operator
answers with the refusal). A switch is cold: the whole cluster stops, every
node is cleaned and rebooted, every pod gets a new address. So the plugin
offers it only where the operator writes its view, `status.cniSwitch`
(`src/model/cni.ts`):

- `Idle` (or no phase): no switch is asked for. The operator always writes
  this, so the first switch can be asked for. The type is a select, and
  there is no panel.
- `Refused`, `WaitingForApproval`, `Done`: the type is a select. A change
  asks for a report and stops nothing. The panel lists the findings: what
  blocks, what is disrupted, and what is good to know.
- `WaitingForApproval` with nothing that blocks: "Approve the switch" lists
  what stops, with one box per kind of severity Disrupts. The write reads
  the ClusterConfig again first: an approval for another type, or for a
  report with a kind the admin has not accepted, is not sent.
- `Preparing` to `Finishing`, and any phase the plugin does not know: the
  select is closed; the panel shows the phase, the message and each node's
  step, `stalled` with its reason, and the command to follow the switch when
  this console has stopped.

The v2.7.0 settings are in CRD fields older operators do not have: with
them the pages are read-only (and `fieldValidation=Strict` would refuse the
fields anyway).

### 4.2 ClusterUpgrade

`k4all.magesgate.com/v1alpha1`, cluster-scoped, one object named `k4all`
that the operator creates (v0.4.0+).

| UI | Path | Plugin | Consumer |
|---|---|---|---|
| Upgrade to / Change target | `spec.targetRelease` | write (review, dry run) | operator plans the path and drives the nodes; lowering or clearing stops after the node in progress |
| Pause / Resume | `spec.paused` (removed on resume and on start) | write | no new node starts its hop |
| Stop | `spec.targetRelease` removed (and `paused`) | write (confirmed) | stops after the node in progress |
| Drain timeout, continue on timeout | `spec.drain.{timeoutMinutes,continueOnTimeout}` | write (review) | operator's drain |
| Upgrade graph | `spec.graphUrl` (empty = default) | write (review) | operator's planner; must match the nodes' graph |
| Retry | annotation `k4all.magesgate.com/retry` (timestamp) | write (merge patch) | operator retries failed nodes (and, from v0.7.0, a failed restore) and removes it |
| Retry on a failed fix's card (v0.7.1) | annotation `k4all.magesgate.com/retry-remediation` (record ids, comma-separated) | write (merge patch with the resourceVersion read) | operator retries those records only and removes it |
| Ask also for disruptions (v0.7.0) | `spec.drain.confirmDisruptions` | write (review) | a Disrupts finding waits for an answer too |
| Pre-approve, Apply fix, Accept (v0.7.0) | `spec.approvals[]` (`remediation`, `target`, `node`, `decision`, `release`) | write (start review; one append at once) | operator applies or goes on, for that release only |
| Check again (v0.7.0) | annotation `k4all.magesgate.com/check-readiness` (timestamp) | write (merge patch) | operator checks every node with dry runs and removes it |
| Put back now (v0.7.0) | annotation `k4all.magesgate.com/restore` (record id) | write (merge patch) | operator restores the record now and removes it |
| (status) | `phase`, `message`, `currentRelease`, from v0.8.0 `nodeRelease` and `clusterPatch` (in `path[]` and `availableReleases[]`), `currentReleaseInfo`, `currentHop`, `path[]` (with `startedAt`/`completedAt`), `availableReleases[]` (with `minFrom`, `crio`, `path`), `nodes[]` (with `reason`, `hostPhase`, `startedAt`/`completedAt`, from v0.7.0 `blockers`), `graphUrl`, `observedGeneration`, `conditions` (`GraphAvailable`, `Progressing`, `Succeeded`, `Failed`, from v0.7.0 `Blocked`, `RulesInvalid`), from v0.7.0 `readiness`, `remediations` | read | all of 3.2, 3.11 |

### 4.3 Upgrade logic in the plugin (`src/model/upgrades.ts`)

- **Path**: `releasePlan` takes the hops from
  `status.availableReleases[target].path`, which the operator computes with
  the planner the nodes use (never skip a minor, a release line's latest
  patch first, no blocked release); an empty path means there is no way and
  the target cannot be chosen. Each hop's details come from its own
  `availableReleases` entry. A hop starts from `nodeRelease` (else
  `currentRelease`), a cluster patch alone from `currentRelease`.
- **Cluster step**: `clusterStep` reads the step from the first entry of
  `status.path` that is not Done. The node is the one with that
  `upgrade-target`, else the entry of `status.nodes` that is in work or
  failed, or carries the wait or the findings, else the bootstrap node (a
  control plane syncs where no node is bootstrap). A step of a Failed
  upgrade is never a wait. The node's phase, message and reason
  come from `status.nodes`, else from the Node's annotations.
- **What a hop changes**: Kubernetes, Fedora and CRI-O of each step against
  the previous one, starting from `status.currentReleaseInfo`.
- **Node order**: `status.nodes` sorted bootstrap, control, worker (stable);
  before the operator lists them, the Nodes (node-type annotation, NodeConfig,
  control-plane label).
- **View**: one stage per state: waiting (no phase yet), graph unreadable
  (Idle or Succeeded with `GraphAvailable=False`: not "up to date"),
  available / up to date (Idle), progressing, pausing (Progressing with `spec.paused`
  and a node still draining or upgrading), paused, failed, succeeded;
  `stale` while `observedGeneration < generation`; the graph state, the
  Failed reason and the Succeeded time come from the conditions.
- **Durations**: `startedAt`/`completedAt` of hops and nodes, "took N min"
  or "running for N min". A node is running only while it drains or
  upgrades: in any other phase a `startedAt` with no `completedAt` reads
  "—", since k4all-operator does not always write `completedAt` (k4all#207).
- **Guidance** per node, by `nodes[].reason` (never by message text; the
  message is only quoted):
  - HostHold: on the node `sudo k4all-upgrade status`,
    `sudo k4all-upgrade clear-hold && sudo k4all-upgrade resume`, or
    `sudo k4all-upgrade clear-hold --abandon`; the upgrade goes on by itself
    after a resume, so no Retry;
  - TargetRejected: the node's graph differs from the ClusterUpgrade's;
    `sudo k4all-upgrade plan`; the node tries again every minute;
  - RollbackRebooted: the new image did not boot, the node is back on the
    previous one and holds: the same commands as a HOLD;
  - Abandoned (also a hop request removed before it was done): the node
    stays on its release; Retry (drains again and asks for the hop) or Stop;
  - DrainTimeout: `kubectl get pods -A -o wide --field-selector
    spec.nodeName=<node>`, `kubectl get pdb -A`; Retry, or turn on
    continue-on-timeout and then Retry (the drain starts over for a full
    timeout); the text names pods that declare no controller among the
    causes (the drain never evicts them, operator v0.5.8) and links "Drains
    that never end" and "Pods that declare no controller" (docs/upgrades.md);
  - NodeNotReady: not a failure, the upgrade waits for that node to be Ready
    (`kubectl describe node`);
  - from operator v0.7.0: DrainBlocked (with `blockers`: "cannot be
    drained", or "the drain is held" while Draining, the list with its
    fixes; without: the parsed text below), WaitingForApproval (answer
    each finding, or change the modes), Remediating and Restoring (info),
    RestoreFailed (the next node does not start; Retry tries the restore
    again, Put back now forces it);
  - host phase ROLLBACK_REBOOT while it happens; any other Failed node: its
    message, `k4all-upgrade status`, no Retry;
  - the one exception to "never from message texts", for want of a reason
    (O-10): a node the operator does not cordon because its drain could
    never end (a PodDisruptionBudget that allows no disruption, k4all#87) or
    would delete pods that declare no controller (k4all#99, operator
    v0.5.8), or a drain that waits for such pods. `model/drainBlock.ts`
    reads only the phrases of the operator's shared drain
    (`drain.BlockedMessage`, `drain.Drain`): the budgets and pods it names,
    what to do (relax the budget or move the workload; delete the pods or
    recreate them under a controller), a `kubectl delete pod` per named pod,
    and the docs sections. The Node settings rollout panel shows the same
    advice for DrainBlocked.
  Retry is offered only for DrainTimeout and Abandoned (a Failed node) and
  RestoreFailed (whatever phase the operator gives that node). A failed plan (Failed
  condition reason NoPath, Downgrade, OlderKubernetes or NodeNotReported) shows the message
  with what to do: another target, or Stop.
- **Writes** are built from the user's intent (start vX with drain options,
  settings, pause, resume, stop) on the current object: `desiredSpec` →
  `buildSpecPatch` (generation test + minimal ops). Fields the plugin does
  not touch are kept.

## 5. How edits are applied

### 5.1 Patch semantics

- **JSON Patch (RFC 6902)**, computed as the minimal diff between the object
  the user started from and the draft: per-key `add`/`remove`/`replace`
  for objects, whole-value `replace` for arrays and scalars. Fields the plugin
  does not manage are never in the patch, so unknown or newer fields survive.
- Why not merge patch: a JSON merge patch cannot set a literal `null`, and
  Helm uses `null` in values to delete a chart default. Why not apply
  (server-side apply): SSA would make the plugin the owner of every field it
  sends and conflict with `kubectl apply` users and `k4all-upgrade`'s field
  manager; a precise patch touches only what changed.
- Every write sends `fieldManager=k4all-headlamp` (visible in `managedFields`)
  and `fieldValidation=Strict` (a field the installed CRD does not know is an
  error, not silently pruned).
- Exceptions: re-apply sets the `force-resync` annotation and Retry the
  `retry` annotation (from v0.7.1 a failed fix's Retry the
  `retry-remediation` annotation, with the resourceVersion read), each with
  a JSON merge patch on that single key. A JSON
  Patch `add /metadata/annotations` would replace the whole map when the
  object had none at load time, wiping annotations someone added meanwhile.
- **Keep the change** and **I added it to Cilium's devices** on the Network
  page are such merge patches too, each on one annotation of the bridge or
  the network (`confirmed-generation`, `cilium-device-added`).
- The Network page writes the confirm-timeout annotation in the same JSON
  Patch as the spec (the operator must see both at once). The spec ops and
  the generation test come from the object the user edited; the annotation
  op is built on the object read right before the dry run and again right
  before the apply, one key at a time. When that object has no
  annotations, the map is added whole behind a `test` of the
  resourceVersion read, and a conflict reads and sends again (at most three
  times). Never replace the annotations map from an older copy.

### 5.2 Dry run and review

"Review changes" (and "Upgrade to vX", and the upgrade settings) sends the
same patch with `dryRun=All`. The API server runs defaulting, validation and
admission and returns the object it would store. The review dialog shows:

1. the changes in words, each with severity (info / warning / danger) and its
   consequence (e.g. "Uninstalls cdi, hangar, hangar-node-agent, kubevirt, virtctl
   once nothing runs on them…"), with the components a feature
   brings read from the ReleaseManifest;
2. for settings: "After saving, k4all-operator applies these components
   again": every active component with an operator hook when settings change
   (their `appliedHash` includes the whole ClusterConfig spec), or the
   overridden component; with a note when headlamp is among them (its hook
   resets the dashboard Ingress, see O-2); for an upgrade: the plan of 3.2;
3. values the server stores differently from what was sent (defaults, prunes);
4. non-blocking validation warnings;
5. a unified YAML diff of `spec`, current vs dry-run result, with folded context;
6. the JSON Patch itself (collapsed).

Danger items (turning a feature off, starting an upgrade) need an "I understand" checkbox before the apply button is enabled.
Apply sends the same patch without `dryRun`.

### 5.3 Concurrency and conflicts

- The first operation is `test /metadata/generation == <generation when
  editing started>`. Generation only moves on spec changes, so the operator's
  status writes (every reconcile) never cause a false conflict.
- While the draft is clean, the form follows the watch. Once edited, it keeps
  its base; a banner says when someone saved a newer generation meanwhile.
- Settings: a failed test (HTTP 422 "testing value … failed", or 409)
  triggers a three-way rebase: the latest object is fetched; each path the
  user changed is checked. If the server still holds the original value there
  (or already the user's value), the user's change is replayed on the newer
  spec and the review opens again (with a note). If both sides changed the
  same path, a conflict table shows original / saved meanwhile / yours, and
  the user keeps theirs or mine for those fields; the other side's other
  changes are kept either way.
- ClusterUpgrade: the patch is rebuilt from the same intent on the latest
  object and dry-run again; the review reopens with "the upgrade changed
  while you were choosing". Pause, resume and stop are applied at once and
  retried once on a conflict.
- Management changes test the ReleaseManifest generation too: a release sync
  between loading and clicking fails cleanly with "reload and try again".
  Re-apply and Retry only set one annotation key (merge patch) and need no
  precondition.
- Closing the dialog while a dry run, rebase or apply is in flight ends that
  attempt: late results are dropped instead of reopening the dialog (an
  applied write is still recorded, so the form does not go stale).

### 5.4 Compatibility rules baked into the draft

- `isDefault` of Traefik is always written explicitly. Operator
  v0.3.0 read a missing value as false; from v0.4.0 the CRD defaults it to
  true. Explicit values mean the same to both.
- Setting the ingress IP materializes `ingress.traefik` with both fields.
- Nothing is written to `ingress.nginx` (0.1.0 mirrored
  the Traefik IP there for operators before v0.4.0, which the plugin never
  meets: it ships from v2.4.0 with v0.5.0).
- Settings that are only for Cilium clusters are only offered there; a Cilium
  ingress IP on a Calico cluster is a warning.

### 5.5 Validation

Errors block "Review changes", warnings are repeated in the review:

- dedicated IPs: IPv4/IPv6 syntax (no leading zeros, no CIDR); not inside the
  pod or service network; not the control plane VIP; ingress and Cilium IPs
  differ (errors); equal to a node address (warning: leave it empty instead);
- Cilium devices: Linux interface names (1-15 chars, no space or `/`, a
  trailing `+` wildcard allowed), no duplicates (errors); `ovs-bridge` when the
  OVS bridge is on (warning: added automatically);
- emulation mode in `auto|true|false`;
- overrides: values must parse as a YAML mapping (YAML 1.2 core rules, so
  `yes`/`on` stay strings; error with line number); each helmArg must be
  `--set key=value`, `--set=key=value` or `key=value` (the operator strips
  only those prefixes; `--set-string` & co. would become bogus keys or fail
  the component); values on a non-Helm component and, for headlamp, overriding
  `initContainers`/`volumes`/`volumeMounts` (lists replace, which would drop
  this plugin) are warnings;
- upgrades: the drain timeout is a whole number ≥ 1; the graph URL is
  http(s) or empty; targets come from `availableReleases` only.

### 5.6 What survives what

| Change made in the plugin | k4all release sync (`k4all-upgrade`) | Operator |
|---|---|---|
| ClusterConfig settings and overrides | untouched (the sync only writes the ReleaseManifest) | applied on next reconcile |
| `management: Unmanaged` | kept explicitly by `merge_release_manifest` | leaves the component alone |
| `management: Removed` | not kept explicitly; the server-side apply overwrites it when the release entry sets `management` for that component (today: nmstate, ingress-nginx, k4all-operator), otherwise the plugin's field manager keeps owning it and it stays (H-2) | uninstalls |
| force-resync annotation | untouched (the sync only applies spec fields it owns) | consumed and removed |
| ClusterUpgrade spec | untouched | drives the upgrade |

The UI words the Removed caveat as "a later release can set it back"; the
server-side-apply detail comes from reading `k4all-upgrade` and should be
confirmed on the lab cluster.

### 5.7 Keeping the pages live (0.1.1)

During an upgrade the API server restarts several times (kubeadm upgrade,
the reboot) and, on a single node, Headlamp's own pod is recreated.
Headlamp's list watches then stop without an error, and its multiplexed
WebSocket reconnects only when something subscribes again: the page froze
until F5 (lab, v2.7.0 upgrade of a single node). Every k4all route is
therefore wrapped in `K4allLive` (`src/api/live.tsx`, logic in
`src/model/live.ts`):

- ClusterConfig, ReleaseManifest, NodeConfig, ClusterUpgrade and Node lists
  are watched (each watch is a small component keyed by a counter) and
  polled with plain list requests: every 10 s while an upgrade is active
  (Progressing or Paused, or a node outside Done/Pending) or the cluster
  does not answer, every 60 s otherwise.
- Per object the copy with the newer resourceVersion wins (numbers; the
  later copy when not comparable); creations and deletions follow the newer
  list. A failed watch or poll keeps the last good copy on screen.
- The watches are remounted, which subscribes them again, after a watch
  error that a new watch can fix (not 401/403/404, and not while the
  cluster is down), when the cluster answers again, when the poll found
  them behind twice in a row, and on Refresh; at most every 10 s.
- A watch reports its list only when names or resourceVersions change.
- Upgrades and Overview show "Updated N s ago" with Refresh, and "The
  cluster is not answering (for N s) … retrying every 10 s" while polls
  fail with network errors or 5xx. When Headlamp's pod comes back, the next
  poll succeeds and the watches are remounted: no reload needed, unless
  Headlamp itself asks to log in again.

### 5.8 Switching an Ingress from nginx to traefik (0.1.1)

`src/model/ingressMigration.ts`, applied by "Switch to traefik":

- `spec.ingressClassName: traefik`; the `kubernetes.io/ingress.class`
  annotation is removed (the API server refuses both).
- `nginx.ingress.kubernetes.io/force-ssl-redirect` or `ssl-redirect`
  `"true"` → `traefik.ingress.kubernetes.io/router.middlewares:
  traefik-redirect-https@kubernetescrd` (appended to existing middlewares,
  once; the Middleware is created by k4all); `"false"` is dropped.
- `backend-protocol: HTTPS` → `traefik.ingress.kubernetes.io/service.serversscheme:
  https` on every backend Service (merge patch on that key); `HTTP` is
  dropped.
- Every other `nginx.ingress.kubernetes.io/*` annotation (including other
  backend protocols) stays and has no effect any more: listed as a warning.
- Helm (managed-by label, release annotations, chart label) or Argo CD
  (tracking annotation, instance label): warning that the change must be
  made at the source, or the next upgrade or sync reverts it.
- Kept annotations or a managing tool require ticking "I understand"
  before applying. A TLS Ingress without a redirect annotation gets a note:
  ingress-nginx redirected it to HTTPS by default, Traefik does not.
- The Ingress patch is a JSON Patch guarded by its generation; everything
  is dry-run first, then the Services and the Ingress are written
  (fieldManager k4all-headlamp).

## 6. RBAC

| Action | Verbs |
|---|---|
| All pages | `get,list,watch` on `clusterconfigs`, `releasemanifests`, `nodeconfigs`, `clusterupgrades` (`k4all.magesgate.com`) and core `nodes` |
| Save settings / overrides | `patch` on `clusterconfigs` |
| Management, re-apply | `patch` on `releasemanifests` |
| Start, pause, resume, stop, retry upgrades; upgrade settings; from v0.7.0 Check again, pre-approve, Apply fix, Accept, Put back now | `patch` on `clusterupgrades`, name `k4all` |
| Settings → Upgrades (remediation modes); the rollout's Apply fix and Accept | `patch` on `clusterconfigs` |
| Ingresses on the nginx class | `list,watch` on `ingresses` (`networking.k8s.io`); "Switch to traefik": `patch` on `ingresses`, and on `services` for backend-protocol HTTPS |
| v2.7.0 pages | `list` on `kubevirts` (`kubevirt.io`), `storageclasses`, `storageprofiles` (`cdi.kubevirt.io`), `cephclusters` (`ceph.rook.io`); `get` on the kubevirt-manager leftovers; saving and Pause / Resume: `patch` on `clusterconfigs` |
| Network page (3.12) | `list` on `networkbridges`, `clusternetworks`, `networktests`, `firewallrules`; `list` on nmstate's `nodenetworkstates`, `nodenetworkconfigurationpolicies`, `nodenetworkconfigurationenactments` and on `network-attachment-definitions` (`k8s.cni.cncf.io`). Before a bridge is deleted: `list` on `pods` and `virtualmachines` (`kubevirt.io`). Changes: `create,patch,delete` on the four k4all kinds (Keep the change and Undo now are patches; undoing an object never confirmed is a delete) |
| Add node (3.13) | `create,list,delete` on `nodejoinrequests`, `get,list` on Cloister's `hosts` in `cloister-system`, `get` on Secrets in `k4all-operator-system` (the code, the file), `get` the ConfigMap `kube-system/kubeadm-config` and the CustomResourceDefinitions of the kind and of Cloister's boot media, `list` pods in `kube-system` (the members of etcd, for a control plane from a waiting machine). For cluster admins only: no role of `distribution/rbac.yaml` has them |
| Optional | `list` pods in `k4all-operator-system` (the operator's node, last in the plan), `list` pods and `get` pods/proxy in `hangar-system` (the disks Ceph would take), `get` the ConfigMap `kube-system/kubelet-config` (what a cleared kubelet field goes back to), `list` pods in `headlamp` (the node this page runs on, 3.11); without them the pages say "unknown" or give the rule |

The plugin asks the API server (SelfSubjectAccessReview via
`getAuthorization('patch')`, with the name `k4all` for the ClusterUpgrade)
and disables the controls with an explanation instead of failing on click.
The readiness controls of 0.3.0 (3.11) are not shown at all to a user
without the right: a viewer sees the report, the blockers and the records,
and no button of theirs. Only the Add node page reads a Secret.
`distribution/rbac.yaml` has `k4all-viewer`, `k4all-editor` and
`k4all-upgrader` (patch on the ClusterUpgrade `k4all` only; an upgrade
reboots every node, so it is a role of its own). k4all's default login
(`headlamp-admin` token, cluster-admin) needs none of this.

## 7. Error and edge states

| Situation | Behaviour |
|---|---|
| k4all CRDs missing (404) | one discovery request on `/apis/k4all.magesgate.com/v1alpha1` decides it at once (the list hooks would retry a 404 for seconds): "k4all-operator is not installed"; the Node section renders nothing and sends no NodeConfig request |
| ClusterUpgrade not served (operator before v0.4.0) | the same discovery lists the group's resources: the Upgrades page says "Upgrades from Headlamp need k4all-operator v0.4.0", which operator runs, that k4all v2.4.0 brings it, and `sudo k4all-upgrade run --to v2.4.0` per node meanwhile (bridge first on v2.0-v2.2.3); with an operator that should serve it, it points at the installation instead; the Overview card says the same in a line. A list without clusterupgrades is asked again on the next mount |
| ClusterUpgrade `k4all` missing | "No ClusterUpgrade yet": the operator creates it at start; `kubectl -n k4all-operator-system get pods` |
| ClusterUpgrade without status | "Waiting for k4all-operator"; targets disabled |
| Single-node cluster | review: cordon only, everything down while it reboots; drain options hidden |
| No list permission (slow path) | Headlamp's query client retries failed list requests (about 7 s) before the 403 shows; acceptable, noted |
| No list permission (403) | "No access to the k4all resources" (or "to the cluster upgrade") with the role to ask for |
| No patch permission | read-only notice, controls disabled, tooltips name the missing verb |
| No ClusterConfig / ReleaseManifest | explanation (created by `deploy-operator.sh`); Settings works without a ReleaseManifest |
| Several ClusterConfigs | warning: the operator uses the first by name; the plugin edits that one |
| Operator idle | banner after 15 minutes without a reconcile |
| Settings saved but not applied | "Applying settings" banner while `status.observedGeneration < generation`; same on the Upgrades page |
| Node upgrade hop | banner and per-node pill; the operator is paused, which the overview says |
| Node in HOLD / ABANDONED / drain timed out | guidance with commands, Retry where it helps (4.3) |
| Component failed | Overview banner, attention list, full message on the detail page |
| Dry run rejected (400/422) | message from the API server; unknown fields get "upgrade k4all first" |
| Conflict | rebase or conflict table (5.3) |
| API unreachable / 5xx | writes: "could not be reached, try again" with Retry; pages: the last known state with "The cluster is not answering … retrying", polls every 10 s, watches remounted when it answers again (5.7) |
| Watch silently stopped (API server restarted) | the poll shows newer data; after two polls ahead the watches are remounted (5.7) |
| Session expired (401) | Headlamp's own logout flow; hint in the dialog |
| Component name in URL not found | warning with a link back to the list |

## 8. Changes needed outside the plugin (proposals)

None is required for the plugin to work; each improves correctness or lets the
plugin do more. O = k4all-operator (coordinate with its session), H = k4all
host side (this repo), U = ClusterUpgrade API (before operator v0.4.0 is
tagged, if possible).

| Id | Where | Proposal | Plugin impact today |
|---|---|---|---|
| ~~O-1~~ | operator | MetalLB counts the Traefik IP. **Done** in v0.4.0 (k4all-operator#7). | mirror only for older operators (5.4) |
| ~~O-2~~ | operator `headlamp_hook.go` | One owner of the dashboard's routes. **Done** in v0.9.0: the headlamp hook writes all names at every reconcile, and the host only shows them in the login message. | none; an older operator rewrites its own rule when headlamp is re-applied |
| **O-3** | operator `appliedHash` | Hash only the ClusterConfig fields each hook reads, so turning on Argo CD does not `helm upgrade` the ingress controller, Headlamp, MetalLB, Calico… | the review lists what gets re-applied |
| **O-4** | CRD (kubebuilder markers) | `format: ipv4/ipv6` (or CEL) on dedicated IPs; CEL `self == oldSelf` with a message on install-time fields (networks, API endpoint, `ha.*`), not on fields a migration rewrites | the plugin already treats them as read-only; server messages would show up in the dry run |
| **O-5** | operator status | Set `status.features.ovsBridgeReady` (declared, never written); per-component `observedGeneration` or a ReleaseManifest `status.observedGeneration` | Overview could show a sync in progress |
| **O-6** | operator `cilium_hook.go` | Enable Cilium's ingress controller when `ingress.cilium.dedicatedIP` is set; today the IP only reaches the MetalLB pool | the field is labelled "added to the MetalLB address pool" |
| **O-7** | operator v0.8.0 | The cold CNI switch on `networking.cni.type`, with `status.cniSwitch`. An operator that has the switch always writes the view, with the phase `Idle` when no switch is asked for; one that only refuses the change writes none | the refusal is shown; the switch's controls wait for `status.cniSwitch` (4.1) |
| **O-8** | operator v0.6.0 (RookHook) | The seeded `ceph-rbd` StorageProfile lists RWX Block only. KubeVirt 1.9 creates VM state (EFI/TPM) volumes in Filesystem mode and, without a Filesystem entry, asks for RWX Filesystem, which RBD cannot provide: `vmStateStorageClass: ceph-rbd` would leave such VMs Pending. A Filesystem ReadWriteOnce entry in the seeded profile fixes it (KubeVirt then copies the state on migration) | the VM state row warns |
| **O-10** | operator (ClusterUpgrade API) | A machine-readable reason for a node whose drain is blocked before the cordon (`nodes[].reason`, e.g. `DrainBlocked`, with the kind: budget or pods without a controller). Today the node stays Pending with only `drain.BlockedMessage` as its message; the enum change is an API change | the plugin reads the shared drain's phrases (4.3) |
| ~~O-9~~ | operator v0.6.0 | Activation rules of v0.6.0 (`engine.FeatureEnabled`, `shouldInstall`), mirrored in `components.ts`: gate `rook` = `features.rook.enabled`; gate `snapshots` (snapshot-controller) = virt or Rook; gate `virtMetadata` (k4all-metadata) = virt and `features.virt.metadata.enabled`; `hangar-node-agent` left out by name when `features.virt.hangar.nodeAgent` is `false`. **Done** (operator feat/270-remainders, feat/270-metadata) | the Components page and the feature cards show these states |
| ~~U-1~~ | `ReleaseInfo` | `minFrom`, `crio`, and `path` (the hops the operator would plan) in `availableReleases`. **Done** (k4all-operator 7ef70c4). | the review and the list show the operator's own path |
| ~~U-2~~ | status | `currentReleaseInfo`. **Done**. | the "from" of every change |
| ~~U-3~~ | `nodes[]` | `reason` (DrainTimeout, HostHold, Abandoned, TargetRejected, RollbackRebooted, NodeNotReady) and `hostPhase` for every node. **Done**. | guidance by reason only |
| ~~U-4~~ | retry annotation | Semantics documented on the constant: DrainTimeout and Abandoned only, the drain starts over. **Done**. | Retry offered exactly there |
| ~~U-5~~ | `path[]`, `nodes[]` | `startedAt`/`completedAt`. **Done**. | durations in the trail and the nodes table |
| ~~U-6~~ | conditions | `GraphAvailable`, `Progressing`, `Succeeded`, `Failed` with machine-readable reasons. **Done**. | graph banner, failed-plan reasons, completion time |
| ~~U-7~~ | status | An unreadable graph shows in every phase (condition and, when Idle, message). **Done**. | "graph unreadable", not "up to date" |
| **U-8** | host `k4all-upgrade` | Write `k4all.magesgate.com/upgrade-reason` (TargetRejected, RollbackRebooted) next to HOLD; until then every HOLD reaches the plugin as HostHold, and a refused target gets the generic hold guidance | handled when it appears |
| **H-1** | `k4all-upgrade` | Node annotations for release and HOLD reason. **Done** in the v2.4.0 host tool (`release`, `upgrade-phase`, `upgrade-message`). | shown on Overview, Upgrades and the Node page |
| **H-2** | `k4all-upgrade` `merge_release_manifest` | Make the Removed rule explicit: keep a cluster-side `management: Removed` unless the release changed that component's management itself | the UI warns that a release can set it back |
| **H-3** | node scripts | Proxy: read `spec.proxy` from the ClusterConfig on boot (or document it as install-time in the CRD) | read-only with explanation |
| **H-4** | bootc `Containerfile` | Pre-load the plugin image with the other images (DISTRIBUTION.md) | the first Headlamp start after a sync pulls it |

## 9. Decisions (made without asking, revisit as needed)

1. **Patch, not update; JSON Patch, not merge patch or SSA** (5.1).
2. **Precondition on `metadata.generation`, not `resourceVersion`**: status
   writes bump resourceVersion every reconcile and would make every save a
   conflict.
3. **The CNI is read-only unless the operator shows the switch**
   (`status.cniSwitch`), never by its version (4.1). **The bridge on the main
   interface** has no control in Settings: the Network page changes one that
   k4all made, and nothing changes the one of the installation.
4. **Proxy is read-only**: the cluster resource does not reach the nodes. From
   k4all v2.8.6 it is the proxy of the operator's downloads and of CDI's
   imports, and the help of the three fields says so.
5. **No ReleaseManifest value/version editing**; overrides go to
   `componentOverrides` so they survive upgrades. Values editor only for Helm
   components (the operator ignores values elsewhere).
6. **Removed is guarded**: protected components (k4all-operator, headlamp),
   the active CNI, feature-gated components (use the switch) and components
   another active one depends on cannot be removed from the plugin; others need
   the name typed.
7. **The nginx key is never written** (user decision for 0.1.1): no
   MetalLB mirror, no "move" button; inherited values are shown and the
   first change writes `spec.ingress.traefik`.
8. **Plain text editor for YAML** (monospace TextField) instead of Monaco: no
   dependency on how Headlamp configures the Monaco loader, works offline;
   validation gives line numbers. Monaco is a later nicety.
9. **YAML 1.2 core schema** for override values: `yes`/`on` stay strings.
10. **English only** for now; strings are plain so Headlamp's i18n can be added.
11. **Plugin name** `k4all-headlamp-plugin` (folder and package name), API
    `@kinvolk/headlamp-plugin` **0.14.0**, the version Headlamp v0.46.0 ships
    in its own tree (chart 0.46.0 → appVersion 0.46.0). Headlamp loads plugins
    whose declared headlamp-plugin version is `>=0.8.0-alpha.3`.
12. **License** `GPL-3.0-only` in package.json, like the k4all repo.
13. **Upgrade writes are intent-based**: a conflict rebuilds the patch from
    "target vX" on the newest object and shows the review again, instead of
    a three-way merge of a draft.
14. **Starting an upgrade lifts a pause** left in the spec: the user asked to
    go, and the review lists it.
15. **Retry only where it helps**: a hold resumes by itself on the node, so
    Retry is not offered for it.
16. **Downtime is an estimate** (5-15 minutes per node and hop plus drains),
    labelled as such; it exists to set expectations, not to schedule.
17. **Stop asks for a confirmation**, Pause does not: stopping leaves the
    nodes on two releases until the next start.
18. **`k4all-upgrader` is a role of its own** in `rbac.yaml`, limited to the
    ClusterUpgrade `k4all`.
19. **Watch plus poll, not poll only** (0.1.1): the watch keeps the page
    instant in the normal case; the poll is the safety net, every 60 s when
    nothing runs.
20. **Switching an Ingress applies at once** after its own review, outside
    the settings draft; Helm and Argo CD are only detected and warned about,
    the plugin does not touch their sources.
21. **The v2.7.0 settings live on their own pages**, each its own edit
    session on the ClusterConfig (the same save flow), not more Settings
    tabs: consoles link to stable paths and anchors, and a page shows the
    live objects its settings act on (KubeVirt CR, nodes, CephClusters).
22. **Absent means not owned**: every new control has a "Not set by k4all"
    state, and clearing a value removes the field and the objects it leaves
    empty, never an explicit empty value.
23. **Gate ownership from the annotation, maturity from Hangar's tables**,
    copied verbatim (one source for both consoles); the plugin refuses a GA
    gate in the off list, which the operator would write anyway.
24. **The node plan is predicted from the changed fields**, in the
    operator's own order (workers, control planes, the bootstrap node, the
    operator's node last); once saved the rollout shows its real state.
25. **Pause / Resume of the node rollout apply at once**, like the upgrade's,
    outside the draft.
26. **The Network page is gated on the kinds, not on the version** (3.12):
    a 404 on the list is the only "no"; the version words the explanation.
27. **Undo now restores the last confirmed spec from its annotation**, or
    deletes an object that was never confirmed; it does not wait for the
    operator's timer or invent a rollback verb.
28. **Network lists are polled, not watched**: four small cluster-scoped
    lists on one page, faster while something moves; K4allLive stays as it
    is.
29. **A conflict on a network save is an error to repeat**, not a rebase:
    the dialogs are short and a bridge changed by someone else should be
    looked at again.
30. **The CNI appears by name in the header and in one review line**
    (Cilium, when the node address moves onto a bridge); the page has no
    other CNI branch, and the default path (free NICs) has none.

## 10. Code layout, build, tests

```
plugin/
  package.json, package-lock.json, tsconfig.json
  src/index.tsx                     registrations (sidebar, routes, Node section)
  src/model/                        pure logic, no React, fully unit-tested
    types.ts                        CRD types (mirror of api/v1alpha1, v0.6.0)
    capabilities.ts                 what the installed operator supports
    objects.ts                      path get/set, JSON equality, JSON pointers
    patch.ts                        diff → JSON Patch, preconditions, applyOps, query
    rebase.ts                       three-way rebase and conflict resolution
    editor.ts                       edit-session reducer (base / latest / draft)
    settings.ts                     draft setters: ingress controller, Traefik
                                    (inherited values), overrides
    fields.ts                       field catalog: labels, help, live/install/node, why,
                                    liveWith capability
    validation.ts, net.ts           IP/CIDR, devices, helmArgs, YAML values
    changes.ts                      change list, consequences, re-applied components
    components.ts, semver.ts        activation (port of shouldInstall), rows,
                                    upgrade path (port of UpgradeStep), guards
    live.ts                         watch/poll merge by resourceVersion, poll
                                    interval, when to remount the watches
    ingressMigration.ts             nginx-class Ingresses and their move to traefik
    upgrades.ts                     path (operator's), view, conditions, durations,
                                    node order, drain timer, estimate, guidance by
                                    reason, ClusterUpgrade writes
    readiness.ts                    operator v0.7.0: the remediation catalog, the
                                    finding kinds' labels and advice, answers and
                                    approvals (pre-approve merge, the append), the
                                    report's view, records, remediation modes
    drainBlock.ts                   the drain texts, read only without structured
                                    blockers (an operator before v0.7.0)
    gates.ts, gateTables.ts         KubeVirt gates: tables (generated copy of
                                    Hangar's), the §7.2 merge, state, ownership
                                    from the annotations, setter, checks
    nodeSettings.ts                 action classes, the plan, hugepage math, CPU
                                    checks, the rollout view, pause
    storage.ts                      Rook view, defaults per node count, disks
                                    Ceph would take, checks
    nfs.ts                          NFS entries and their form, the CRD rules,
                                    probe results in words, the nfs-probe
                                    annotation, the default class, review texts
    virtSettings.ts                 VM state StorageClass and access mode,
                                    metadata service checks
    health.ts                       health headline, banners, node rows
    overrides.ts                    overrides form <-> componentOverrides
    textDiff.ts                     line diff, folding, YAML dump
    errors.ts                       API error classification
    networkTypes.ts                 NetworkBridge, ClusterNetwork, NetworkTest,
                                    FirewallRule, nmstate and NAD types, annotations
    network.ts                      inventory (NodeConfig, else NodeNetworkState
                                    without CNI interfaces), phases in words,
                                    rollout, pending confirmations, table rows,
                                    what the cluster supports
    networkTopology.ts              elements and edges of a node, highlight
                                    paths, equal layouts, box and line layout
    networkFields.ts                what both forms share: names, numbers, MTU
    bridgeForm.ts                   the bridge form, its spec, NIC choices,
                                    validation node by node
    clusterNetworkForm.ts           the network form, presets, its spec, auto-fill
                                    of addresses, snippets
    networkRisk.ts                  risk of a change, address moves, the plan
                                    node by node
    networkVip.ts                   the API address when a control plane's main
                                    address moves: the operator's rule
                                    (vipOutcome), the form's refusal, the review
    networkCilium.ts                bridges that wait for a Cilium k4all does not
                                    manage, and the steps
    networkConfirm.ts               confirm timeouts, the patch with them,
                                    Keep the change, Undo now, the Cilium word
    networkChanges.ts               the review's change lists
    nodeSelection.ts                node selectors (LabelSelector): matching, the
                                    All / Chosen / By label target of a form, the
                                    selector it writes, labels as text
    bridgeMap.ts                    the bridge dialog's map: a row per node, its
                                    ports, problems, and the row's geometry
    networkTests.ts                 test form, node × node matrix, targets
    networkFirewall.ts              ports text, presets, rule form, rows, owners
    sha256.ts                       SHA-256 at once, for interface names as the
                                    operator shortens them
  src/icons.ts                      offline registration of the mdi icons used
  src/api/                          KubeObject classes, discovery, K4allLive (live
                                    data for every route), hooks, writes
  src/api/clusterObjects.ts         KubeVirt CR, StorageClasses, StorageProfiles,
                                    CephClusters, operator pod, agent inventories,
                                    kubevirt-manager leftovers, Headlamp's pod (polled)
  src/api/networkApi.ts             the Network page's lists (polled), writes,
                                    Keep the change, Undo now, permissions
  src/components/                   pages and widgets (MUI + Headlamp)
    network/                        the Network page: NetworkPage (tabs, dialogs),
                                    pageData (one value the view renders; tests
                                    build it from fixtures), TopologyView,
                                    tables (Interfaces, Bridges, Networks),
                                    TestsTab, FirewallTab, AdvancedTab, the
                                    dialogs, BridgeMap (the NIC mapping
                                    editor), NodePicker (where a bridge or a
                                    rule goes), NetworkReview, ConfirmBanner,
                                    CiliumNotice, parts (SidePanel below the app bar)
    settings/editorShell.tsx        the edit session, stale notice, unsaved bar
                                    every settings page shares
    virtualization/, nodes/, storage/  the k4all v2.7.0 pages and their sections
    upgrades/                       Upgrades page, review and settings dialogs,
                                    progress, release list, Overview card, write flow;
                                    readiness.tsx: findings, node cards, Before you
                                    upgrade, live blockers, What k4all changed
    settings/UpgradesSection.tsx    Settings → Upgrades (remediation modes)
```

```bash
cd plugin
npm ci
npm run lint && npm run tsc && npm test && npm run build   # dist/main.js
```

Tests: 1,136 (vitest, jsdom). NFS (0.3.0) adds model tests for the CRD's
entry rules (names, server and share, mount options, `subDir` variables,
one default for VMs), the form (defaults written for a new entry, only the
changed fields on an edit), every probe result and its text, the nfs-probe
annotation, the skipped-entry and topolvm messages, the default class
picker, the rows and the removal guard, the review items, the gate and the
patch; the Probe now write as sent (merge patch, resourceVersion, retry);
and rendering tests of the switch, the table with the four probe results,
the dialogs and their checks, Probe now, the picker, a viewer and an older
operator. Before: 615 (531 before the Rook settings). The upgrade
readiness of 0.3.0 adds model tests for the
catalog (auto allowed per entry), a label and advice for every finding kind
of the seed set and an unknown one, the answers (choices per mode, existing
approvals by release or settings hash and node), the approval append and
its creation under a generation test, the pre-approve selection, Approve all
safe fixes and the merge into `spec.approvals`, the report's view (headline,
per hop, another release, Headlamp's node), the remediation modes, the
guidance of the five new node reasons and Retry for RestoreFailed; the
writes as sent (check-readiness, restore, the approval appends, the
rollout's approvals); and rendering tests of a finding of every kind,
Before you upgrade (nothing, Blocks, several hops, Check again), the
start review's first step, the live blockers (Apply fix, Accept with its
confirmation), every node reason, What k4all changed (Put back now), the
page as a viewer and with an older operator, Settings → Upgrades (auto
disabled, unknown ids, the condition, read-only before v0.7.0) and the
rollout's blockers. Before: 426. Plugin 0.2.0 added model tests for the gates
(tables by version, the operator's merge, KubeVirt's on/off rules, owner
from the annotations, pending, the hot-plug pair, GA refusal), the node
settings (action classes from the changed fields, the plan and its order,
single node, skipped nodes, hugepage math, CPU and max pods checks, the
rollout view, pause), Rook (defaults per node count, created vs creation
inputs, refused turn-off and its steps, disks Ceph would take), the VM
state access mode and the metadata checks, the new component activation
rules, capabilities by operator version, the refusal/waiting prefixes, the
health banners, the change texts and the pause write (requests as sent,
one retry on a conflict); and rendering tests of every new section, the
review with the plan, the links and banners. Before: 277. The model tests cover patch generation and
application, preconditions, rebase/conflicts, the editor reducer, the
ingress controller of the release (ingress-nginx and Traefik), Traefik
inherited values and exposure, capabilities, the live data (watch or poll
by resourceVersion, membership, poll interval by phase, remounts), the move
of nginx-class Ingresses (class, redirect, backend protocol, kept
annotations, Helm/Argo CD, TLS note), Removed components hidden, overrides form round-trips
(including Helm nulls), validation (IPs, CIDRs, devices, helmArgs, YAML),
operator parity (`shouldInstall` of v0.4.0, `UpgradeStep`, semver), change
descriptions and re-applied components, health and node rows, error
classification, text diff, and the upgrade logic (the operator's path and
what each hop changes from `currentReleaseInfo`, an unreachable release,
node order, estimates, drain timer, durations, stages including an
unreadable graph, the Failed and Succeeded conditions, guidance for every
node reason and none from message texts, Retry, and the spec of every
intent). Rendering
tests (Testing Library) cover the Ingress (both controllers), Features and
Networking sections (including the capability-gated controls), the review
dialog's acknowledgement gate, the conflict table, and for upgrades the
release list (including an unreadable graph and a release without a path),
the review dialog (path, order, drain, downtime, single node, the
acknowledgement, re-checking with new drain options), the progress panel
(order, drain timer, durations, pause, stop, retry, HOLD and ABANDONED
guidance), the states without ClusterUpgrade, the Overview card, the
freshness bar, and the nginx-class Ingress list and its switch (confirmation,
dry runs before writes, Services before the Ingress). K4allLive runs against
fake watches and a fake API: a poll filling a missed update, the intervals,
remounts after an error, after falling behind, after an outage, refresh. The two save flows run against a fake
API server applying the patches (dry run then apply, rebase or rebuild on a
newer version, conflict then "keep mine", late results after closing, API
errors, pause with a conflict retried once, the retry annotation), and the
ClusterUpgrade requests are checked as sent (path, query, content type,
body). One more test checks that every icon used is registered for offline
use.

An independent review of the Headlamp integration (against the 0.14.0 lib
sources) found two bugs, both fixed: Headlamp keeps a route mounted when only
`:name` changes, so the component page is now keyed by name (otherwise unsaved
overrides of one component could be saved into the next one); and closing the
dialog during a dry run let the result reopen it. The upgrade flow uses the
same session guard.

A second independent review compared the Upgrades page with the operator's
controller (`feat/cluster-upgrade`, `decide.go`) and found that abandoned
hops and drain timeouts were told apart wrongly (fixed, and since operator
7ef70c4 read from `nodes[].reason` instead of messages), Retry was offered for failed plans
where the operator ignores it (fixed), the upgrade settings form reset on
every status write (fixed: filled when it opens), and smaller issues (a
bounded conflict loop, "Try again" on the newest object, discovery and
permissions following a cluster switch, "pausing" only with a node in
flight, the "target already set" warning only while an upgrade is active),
all fixed.

Not done: a run against a live Headlamp/cluster (planned on the lab cluster,
see DISTRIBUTION.md) with the real ClusterUpgrade controller.

The Network page (0.6.0) adds model tests for the inventory from NodeConfig
and from NodeNetworkState (Calico's and Cilium's interfaces left out, the
main-interface mark), phases, rollout and pending confirmations, the topology
(elements, edges, highlight, equal layouts, layout of one node × one NIC
and of the lab), the forms and their validation, address auto-fill, risk,
the patch with the confirm timeout, confirm and undo, tests and their
matrix, firewall ports, presets and rows; and rendering tests of the page
from fixtures (`components/network.test.tsx`): both topologies, the
fallback with an older operator, the banner's countdown and its two
writes, each dialog through its review to the request sent, viewers, the
Firewall and Advanced tabs. Not done: the page in a real Headlamp against
operator v0.8.0; the drawing has not been looked at in a browser.

Node selection and the mapping editor add model tests for selectors (the
four operators, kubectl-style text, label suggestions),
the three ways a form says where and the selectors it keeps as written,
the bridge spec round trip over every kind of spec (per-node entries,
`uplink: {}`, kept `defaultRoute` overrides, bonds of one NIC, nodes
outside the selection, unknown hostnames), same-or-per-node picking, the
map's rows (locked, missing, no-link and main-interface ports, chosen
rows) and geometry, the plan node by node and its review items; and
rendering tests of the map (a locked NIC, a pick on every node, per node),
chosen nodes and their review table, a node taken out losing its
addresses, a selector kept as written, the firewall's node chips, the side
panel below the app bar, and a one-node test result.

## 11. Later

- An app-bar indicator while an upgrade runs (needs a cheap watch).
- Overrides editor with Monaco and the chart's values schema for completion.
- Network page: watches instead of polls if the lists grow; a rebase on
  conflict; a diagram of the switches from LLDP across nodes; creating a
  ClusterNetwork straight from a successful probe.
- Per-node groups of node settings (the v2.7.0 field names are chosen for
  them), and per-node kernel arguments in the plan from Hangar's inventory.
- Italian (and other) translations through Headlamp's i18n.
- Storybook stories for the pages with mocked resources.
