# Upgrading k4all nodes

k4all 2.x nodes are bootc images. An upgrade switches the node to a newer
image and reboots it. Kubernetes, CRI-O and kubelet live inside the image, so
an upgrade can also change the Kubernetes version. Doing that safely needs
kubeadm, and `k4all-upgrade` takes care of it.

## TL;DR

On v2.2.4 or newer:

```bash
sudo k4all-upgrade status      # where am I, what is the policy
sudo k4all-upgrade plan        # which releases would be visited
sudo k4all-upgrade run         # do it now (reboots once per release)
```

Over SSH, start a hop from v2.7.8 or older as a unit of its own. A plain `run`
stops when its session is lost, and the node can stay NotReady:

```bash
sudo systemd-run --unit k4all-upgrade-run --collect /usr/local/bin/k4all-upgrade run --yes
journalctl -fu k4all-upgrade-run       # the hop up to the reboot; Ctrl-C ends only the reading
journalctl -u k4all-upgrade-resume     # after the reboot: "upgrade finished: ..."
```

The terminal shows only `Running as unit: k4all-upgrade-run.service`: an error
is in the first log. After the reboot that unit "could not be found", which is
normal, but its log is still there. The same command typed twice says `was
already loaded` and does not disturb the first. If a session was lost in a
plain `run`, see
[The session was lost during a hop](#the-session-was-lost-during-a-hop).

On v2.0 – v2.2.3 (no `k4all-upgrade` yet), move to the v2.2.4 bridge first.
Do one node at a time: the bootstrap node, then the other control planes, then
the workers. On a cluster with more nodes, drain each one first and read
[Multi-node clusters](#multi-node-clusters):

```bash
curl -fsSL https://github.com/gpillon/k4all/releases/latest/download/k4all-bridge.sh \
  | sudo bash -s -- --now
```

Every release ships the script, always for the same v2.2.4 image. Without
`--now` the bridge is staged and applied on the next reboot. With `--now` the
script stages it, stops kubelet and the pods, then reboots. From the copy of
v2.6.7 each pod gets its own grace period to stop, at least 30 and at most 300
seconds (`K4ALL_POD_STOP_MAX_SECONDS`), as in a hop. Older copies give every
pod 30 seconds. The script checks the node first, and stops without
changing anything if a check fails.
It also turns off bootc's own auto-update timer (see below).

## Versions: minor and patch

| | Changes | How it is reached |
|---|---|---|
| **minor** (`v2.Y.0`) | the Kubernetes minor, the Fedora major or the CRI-O minor; replaces a platform component (e.g. the ingress controller); or carries a migration `bootc rollback` cannot undo (a CRD change that is not additive, the first component sync) | every minor is a mandatory stop |
| **patch** (`v2.Y.z`) | fixes, tooling, Kubernetes patches, component patches inside the same lines, additive CRD changes (new optional fields) | patches inside a stream can be skipped |

Kubernetes never moves more than one minor per release, and never in the
same release as a Fedora major. Before it leaves a stream, a node always takes
that stream's latest patch first. If no hop reaches that patch (its `minFrom`
is a blocked release, say), the plan stops with no path instead of leaving the
stream without it. The tools of v2.6.6 and before do not make this check, so CI
refuses a graph in which a patch cannot be reached from its stream's minor
release.

The 2.x upgrade path:

| Release | What changes |
|---|---|
| v2.2.4 | bridge: `k4all-upgrade` (the same tool in every later release), bootc timer masked, script fixes (Kubernetes 1.35, CRI-O 1.32, Fedora 43 unchanged) |
| v2.3.0 | CRI-O 1.35, matching Kubernetes 1.35, plus the latest 1.35 patch; image names without a registry (`nginx:latest`) resolve on docker.io only |
| v2.4.0 | first ReleaseManifest sync: k4all-operator v0.5.0 (ClusterUpgrade: from here every upgrade can run from the Headlamp plugin), the k4all Headlamp plugin, then every cluster component pinned and updated (intermediate versions where upstream needs them); kube-vip is the host's; Traefik replaces ingress-nginx, and k4all's routes and `spec.ingress` move to Traefik |
| v2.5.0 | Fedora 45 |
| v2.6.0 | Kubernetes 1.36; ingress-nginx leaves the release manifest (v2.4.0 removed it from every cluster) |
| v2.6.1 | patch with a ReleaseManifest sync: k4all-operator v0.5.1, which fixes the cleanup of the ingress-nginx namespace; `k4all-upgrade` matches an image staged by its index digest (`indexDigest` in the graph) |
| v2.6.2 | patch: a 1.x node moves to 2.x by reinstalling with a backup (`k4all-backup.sh`, the installer's Restore), and the restored cluster keeps its components (Unmanaged); the first boot no longer hangs on Open vSwitch; same components as v2.6.1 |
| v2.6.3 | patch: the installer's layout fits RAID controllers with a large optimal I/O size (a kept disk label reuses its BIOS boot partition), and the storage spoke shows when the layout could not be applied; same components as v2.6.2 |
| v2.6.4 | patch with a ReleaseManifest sync: every node pins the kubelet's `--node-ip` to its own address (no pod-network InternalIP after ovs-bridge); k4all-operator v0.5.3: with the OVS bridge Cilium 1.20 names `ovs-bridge` in its devices (its agents start again at every boot), with KubeVirt VMs on the pod network reach ClusterIPs and DNS, with Multus secondary networks attach; it includes v0.5.2 (a component switched from Unmanaged to Managed follows its upgrade path from the version it runs); KubeVirt's operator and infra prefer control planes (the drain of a cluster's only control plane can end) |
| v2.6.5 | patch with a ReleaseManifest sync: k4all-operator v0.5.4, whose KubeVirt emulation `auto` uses KVM on the nodes that have it (before, every cluster ran its VMs in software emulation); TopoLVM's `topolvm-node` waits for lvmd's socket instead of crash-looping on a new node; a first boot without network waits for it and keeps the DHCP domain; with firewalld on, each node opens the ports of the CNI it runs (`k4all-cni-firewalld`); new clusters accept 250 pods per node; `reinstall.sh --kubernetes` refuses on 2.x and a base reinstall no longer restores a local backup or re-applies the node's files over the cluster's |
| v2.6.6 | patch with a ReleaseManifest sync: k4all-operator v0.5.7: turning Virtualization off is refused while VMs or their disks exist and otherwise lets KubeVirt and CDI uninstall themselves first (#94); KubeVirt/CDI feature gates kept on apply; a recreated TopoLVM StorageClass keeps its CDI StorageProfile (#80); no Failed status for a fresh KubeVirt/CDI (#81) or for a Helm release a stopped operator left pending; drains label their node and a budget that allows no disruption holds the hop (#86, #87); `k4all-upgrade` checks a saved plan before each hop (#73) |
| v2.6.7 | patch with a ReleaseManifest sync: before the reboot each pod gets its own grace period (at most `podStopMaxSeconds`, 300 s), so VMs shut down cleanly on single-node clusters (#98); pods that declare no controller are named before anything changes: a CLI hop stops in PREFLIGHT, and k4all-operator v0.5.8's ClusterUpgrade waits instead of deleting them (#99); both protect the hops that start from v2.6.7 |
| v2.7.0 | ReleaseManifest sync: k4all-operator v0.6.0 and the ClusterConfig settings for node settings (#60), KubeVirt gates and the VM state StorageClass, the metadata service and optional Rook/Ceph; Hangar replaces kubevirt-manager (what is still in use stays), Cairn for Ceph, the k4all addon 0.2.0 settings pages; new Cilium clusters take their pool from `podNetwork`, and `PodNetworkOverlap` reports an overlap (#72); every new field is optional, so the hop changes no setting (Kubernetes unchanged) |
| v2.7.1 | patch with a ReleaseManifest sync: k4all-operator v0.6.1: virt-operator no longer rolls out twice at each KubeVirt apply (k4all-operator#44), the empty image catalog CRD kubevirt-manager's removal left is deleted (k4all-operator#45), Rook and snapshot-controller uninstalls are no longer refused with "cannot tell" when a CRD is gone (k4all-operator#47), Cilium keeps its API server address without kube-proxy, and the first upgrade of a Helm release k4all did not write last is held instead of dropping that release's values (`ValuesDropRefused`, #114); the k4all addon 0.2.1 says on the Node settings page when dedicated CPUs for VMs lack KubeVirt's `CPUManager` gate (#111); `k4all-upgrade status` no longer calls a newer release a rollback (#112) |
| v2.7.2 | patch with a ReleaseManifest sync, additive CRD changes only: Kubernetes 1.36.7, the first patch whose hops run kubeadm (#132); k4all-operator v0.7.0: upgrade readiness (a report before every drain, the blockers of each node, fixes k4all applies with your approval and puts back afterwards, see [Before you upgrade](#before-you-upgrade-from-v272)), NFS StorageClasses ([nfs.md](nfs.md)) and the default StorageClass, Rook OSDs on named devices and logical volumes, the cephcsi build for CPUs below x86-64-v3, the crash collector, opt-in monitoring, CephFS and the `.mgr` pool of small clusters ([rook.md](rook.md)), the OVS bridge of a node that already has one (#116); Hangar 0.2.0 with its guest bridge ([guest-bridge.md](guest-bridge.md)), Cairn 0.1.2, the k4all addon 0.3.0; the preflight checks the thin pool (`maxThinPoolPercent`) and reads the operator's `drain-readiness` |
| v2.7.3 | patch with a ReleaseManifest sync, from v2.7.2 (`minFrom`): k4all-operator v0.7.1: Retry on a failed fix retries that fix only, and no retry applies again a fix answered otherwise (k4all-operator#100), management Unmanaged to Removed is refused (k4all-operator#104), the ingress address and the dashboard host come from a control plane (k4all-operator#103), a finished pod no longer counts in the readiness check's placement (k4all-operator#105); Hangar 0.3.0 with the remote desktop console ([guest-bridge.md](guest-bridge.md)), the k4all addon 0.3.1; `k4all-upgrade status` reads a verdict for the release the node runs as up to date (#191) |
| v2.7.4 | node patch with a ReleaseManifest sync, from v2.7.2 (`minFrom`, so v2.7.3 can be skipped): Fedora's package updates; with firewalld on, `k4all-cni-firewalld` keeps watching through the CNI rewrites at boot (#212); k4all-operator v0.7.2: a Retry soon after a put-back applies the fix before the cordon (k4all-operator#116), the readiness check names a VM that a drain may preempt on another node (k4all-operator#118), `completedAt` is kept for a node that finished its hop and written for a node a Stop lets go, so the PDB settle wait runs after them (k4all-operator#120), a PDB that selects no pod no longer holds the next node for the settle time (k4all-operator#123), a node mid-hop reads "is upgrading", not "stopping", while the graph cannot be read (k4all-operator#124), a CephCluster k4all created gets `continueUpgradeAfterChecksEvenIfNotHealthy` when every pool has one copy, so Rook updates a single node's OSDs ([rook.md](rook.md), k4all-operator#125); the k4all addon 0.3.2 reads "running for" only for a node that drains or upgrades (#207) |
| v2.7.5 | node patch with a ReleaseManifest sync, from v2.7.2 (`minFrom`, so v2.7.3 and v2.7.4 can be skipped): Fedora's package updates; k4all-operator v0.7.3: Velero backups behind `features.velero` (off by default), with Cellar 0.1.0, its console in Headlamp ([velero.md](velero.md)); with Virtualization on, Velero's server runs on amd64 nodes, since KubeVirt's Velero plugin is amd64 only; TopoLVM's VolumeSnapshotClass `topolvm-provisioner-snapshot` once the snapshot API is served (#134); the ClusterConfig status publishes the ingress IP, domain and IngressClass (k4all-operator#129); Cairn 0.3.0 names an exposed object store `s3-<store>.<ingress domain>`; the k4all addon 0.4.0 with the Backups page |
| v2.7.6 | node patch with a ReleaseManifest sync, from v2.7.2 (`minFrom`, so v2.7.3 to v2.7.5 can be skipped): Fedora's package updates; k4all-operator v0.7.4: hosted clusters with Cloister 0.1.3 behind `features.cloister` (off by default, [cloister.md](cloister.md)), the Galleria application store 0.1.1 behind `features.galleria` (off by default), MetalLB announcing from control-plane nodes on clusters of control planes only (`networking.loadBalancer.announceFromControlPlane`, [networking.md](networking.md)), CDI's upload proxy published through Traefik (k4all-operator#138); Hangar 0.3.1; the k4all addon 0.5.0 with the Cloister, Galleria and MetalLB settings |
| v2.7.7 | node patch with a ReleaseManifest sync, from v2.7.2 (`minFrom`, so v2.7.3 to v2.7.6 can be skipped): Kubernetes 1.36.8, so the hop runs kubeadm (CVE-2026-126533, CVE-2026-124275); Fedora's package updates, with crun and runc fixed (CVE-2026-133553, CVE-2026-151720); the QEMU guest agent on nodes that are VMs, without the calls that run commands or touch files (#274); no 5-minute wait for Cilium after a sync that leaves it as it was (#273); Rook 1.21.4 with Ceph v20.2.5, Argo CD 3.6.7 (two critical advisories fixed, GHSA-32j2-vqvw-hj3m and GHSA-43vj-mr2c-f2gw), Velero's chart 12.2.6, Cellar 0.1.1, Cloister 0.1.5 with its hosted clusters in Headlamp's list ([cloister.md](cloister.md)); k4all-operator v0.7.5 and the k4all addon 0.6.0 with the Network page: bridges, VLAN networks, connectivity tests and firewall openings on the nodes ([headlamp-plugin.md](headlamp-plugin.md#network-v277), #282); a control plane that joins gets the cluster's HA settings in its `/etc/k4all-config.yaml` |
| v2.7.8 | node patch with a ReleaseManifest sync, from v2.7.2 (`minFrom`, so v2.7.3 to v2.7.7 can be skipped): v2.7.7's release manifest and versions, unchanged; the preflight of a hop into v2.8.0 or later waits while the node finds keepalived, which k4all does not support from v2.8.0 ([keepalived](#keepalived-not-supported-from-v280)); every later release takes nodes from v2.7.8 on |
| v2.8.0 | minor, from v2.7.8 (`minFrom`); Kubernetes stays on 1.36: keepalived is gone ([keepalived](#keepalived-not-supported-from-v280)); KubeVirt 1.10, CDI 1.67 and Traefik 3.8; k4all-operator v0.8.0, which refuses a change of the CNI on a running cluster; the first release that later cluster patches can build on (new component versions with no OS image and no reboot, [ADR-0012](adr/0012-patches-are-cluster-or-node-patches.md)) |
| v2.8.1 | the first cluster patch, on v2.8.0: no OS image, no drain and no reboot ([cluster patches](#cluster-patches-from-v280)); k4all-operator v0.8.1, which calls a component Installed only when it runs; and the components that need no minor: Cilium 1.20.6, Rook 1.21.5 with Ceph v20.2.6, cert-manager 1.22, Headlamp 0.47 and metrics-server v0.9.2 |
| v2.8.2 | cluster patch, on v2.8.0: k4all-operator v0.8.2, which repairs faults around Calico (the address of a node, the pod network), your own MetalLB pools, network changes and upgrades, and the k4all add-on 0.7.2 for Headlamp |
| v2.9.0 (planned) | Kubernetes 1.37 and CRI-O 1.37, once Cilium and TopoLVM support 1.37 |

Declarative `kubeadm init` and `join` (unattended join) come when they are
ready; no release is planned for them.

### How releases are cut

Every fix lands on main first, and releases are cut from main in version
order. A release therefore carries the fixes, the pinned component versions
and the operator migrations of every release before it, and no manifest sync
moves a component back to an older version. CI checks this on every path the
upgrade graph allows, target releases included. Once v2.(Y+1).0 ships, the
v2.Y stream is frozen. The only release it can still get is an exit patch:

- it fixes only the hop to v2.(Y+1).0 and changes nothing in the cluster;
- v2.(Y+1).0's `minFrom` moves up to it when the hop needs the fix;
- it shows up in the upgrade graph with the next release cut from main.

The release commit adds the release's notes as
`docs/release-notes/<version>.md` (see the README there): the release job
publishes them as the end of the GitHub release body. The release commit of a
minor also puts the CRD changes accepted for it into those notes and removes
their entries: see "CRD changes in a minor" in
[CONTRIBUTING.md](../CONTRIBUTING.md).

Once a week the watch of the release automation checks what the Latest release ships against
the security advisories, and turns red for a critical one: see
[security-advisories.md](security-advisories.md). One of the rating "high" in Kubernetes or in the
kernel does not make it red: the status page shows it, next to the updates that the next system
release brings.

The status page says in plain words what the release automation is doing, and what waits for a
maintainer. The newest run of
[Status page](https://github.com/gpillon/k4all/actions/workflows/status-page.yaml) has it as a
file, and once GitHub Pages is on it is at <https://gpillon.github.io/k4all/>. No other job
watches the one that makes it: when that stops, the page itself says after 26 hours that it is too
old. The rules of its colours are in `bootc/upgrade/release_planner/status.py`, its sentences in
`status_texts.py`. An AI can add a few short texts to it: see [status-page-ai-texts.md](status-page-ai-texts.md).

What happened to the releases, the updates and the decisions stays in git, on a branch of its own,
and the status page shows it: see [release-history.md](release-history.md).

A minor syncs the ReleaseManifest only when the sync is what makes it a
minor. The decision and the check are in
[ADR-0010](adr/0010-releases-come-from-main-in-version-order.md).

Publishing an exit patch, with v2.6.9 after v2.7.x as the example. The order
matters. Nodes read the upgrade graph of the Latest GitHub release, which is
the highest tag (except while a candidate waits for its
[promotion](#promoting-a-candidate)), and a published release keeps its graph. So
the exit patch reaches nodes only through the next release from main.

1. Fix the hop on main first, and merge it.
2. Branch from the tag of the stream's latest patch (`v2.6.8`) and
   cherry-pick the fix (`git cherry-pick -x`). Leave
   `k4all-release.yaml` as it is. Add v2.6.9 to `releases.yaml` with
   `syncManifest: false` and `minFrom` set to the patch before it. If no
   patch of the stream syncs, `minFrom` can be the stream's X.Y.0.
3. Tag `v2.6.9` on that branch and push the tag. The tag runs the branch's
   own release workflow, which publishes the image and the GitHub release.
   That release does not become Latest, so no node sees it yet. Only tags
   from v2.6.2 on have a safe workflow, one that gives Latest only to the
   highest tag and writes `indexDigest` (ADR-0009). So streams before 2.6
   cannot get an exit patch this way
   ([#79](https://github.com/gpillon/k4all/issues/79)). A branch that has the
   tests of the published files ("Cutting a node patch or a minor") publishes it
   as a prerelease, and runs them. The promotion never takes it: it is older than
   the Latest release.
4. On main, in the next release's PR, add the same v2.6.9 entry to
   `releases.yaml`. If the hop needs the fix, raise v2.7.0's `minFrom` to
   `v2.6.9`. CI reads v2.6.9's manifest from its tag, so the tag has to
   exist first.
5. Publish that release, and promote it. Its `upgrade-graph.json` is the first
   one that gives nodes v2.6.9. If v2.6.9 is a prerelease, take the mark and the
   notice "In test" off then, and do not make it Latest:

   ```bash
   gh release view v2.6.9 --json body --jq .body \
     | python3 bootc/upgrade/release-planner.py release-text promoted > notes.md \
     && gh release edit v2.6.9 --prerelease=false --latest=false --notes-file notes.md
   ```

### Cutting a node patch or a minor

With v2.8.2 as the example. The build of the tag never makes a release Latest: it
publishes a [candidate](#promoting-a-candidate), and tests its files.

1. On main, in one pull request: the entry in `releases` of `releases.yaml`, and
   `docs/release-notes/v2.8.2.md`. When another candidate waits, the same pull
   request takes it over: see
   ["One candidate at a time"](#one-candidate-at-a-time).
2. Tag `v2.8.2` on main and push the tag.
3. The first job of the build looks for another candidate. Then the build checks the
   pins and the graph, builds the image and the ISOs, and tests them on nodes in
   VMs: a fresh install, and the hops from the release before and from `minFrom`. A
   red test stops here, with nothing published. If it is no flake, ship the fix as
   v2.8.3, which blocks v2.8.2 all the same: the graph of v2.8.3 would offer it.
4. The job `release` makes a draft with all the files, compares their sha256 with
   the ones of the build, and publishes it as a prerelease, not as Latest. The
   text of the release says that clusters do not take it yet. The summary of the
   run prints the commands of steps 6 and 7.
5. The same run then tests the published files, about 15 minutes. Each check
   downloads them from the release and compares their sha256:

   | Job | Check | What it takes |
   |---|---|---|
   | `published-kind-e2e` | `kind-e2e` | the release manifest of the tag, which the image has |
   | `published-vm-test` | `vm-test` | the published ISO and the published `upgrade-graph.json`: a fresh install and the hops |

   The job `check-results` leaves one result for each check, as the artifact
   `check-result-CHECK` of the run, also for a check that failed or did not run.
   A red check changes nothing on the release. If it was a flake, choose "Re-run
   failed jobs": the new result replaces the old one. A result with
   `refused download: ADDRESS (ANSWER)` says nothing about the release: the test
   stopped there. Re-run the failed jobs. Any other red result needs a look. GitHub
   runs a job again for 30 days only, so a minor that waits longer keeps the
   results that it has.
6. The lab tests the published files, at the same time as step 5
   ([the hop scenario](lab-runner.md#the-hop-scenario)). `lab-candidate.yaml` starts
   that run by itself when the build has ended, and keeps trying while no lab is on
   ([the lab test of a candidate](lab-runner.md#the-lab-test-of-a-candidate)). To
   start it at once, use these inputs and no other ones:

   ```bash
   gh workflow run lab.yaml --repo gpillon/k4all --ref main \
     -f scenario=hop -f size=lab-3node -f workloads=ceph-vm -f start=both \
     -f version=v2.8.2
   ```

7. When the lab run and the whole run of the tag are green, the promotion makes it
   Latest on Thursday. A minor waits for a click: see
   ["Approving a minor"](#approving-a-minor). A release that changes something about Cilium gets
   [a second lab run](lab-runner.md#a-release-that-moves-cilium-is-tested-twice) by itself, with
   `-f cni=cilium`, and needs both. The summary of the run has the commands ready to copy.

**When a test of the published files or the lab is red**, and it is no flake, never
make v2.8.2 Latest. Say on its release that it failed, and ship the fix as v2.8.3,
which blocks it (["One candidate at a time"](#one-candidate-at-a-time) has both).

"Re-run all jobs" for a published release does not build its image again, because
nodes follow the tag and the graph has the digest. It only tests the published
files again. No re-run uploads a file to a published release.

A cluster patch on v2.8.2 can be cut only after v2.8.2 is promoted.

### Cutting a cluster patch

This is how a person cuts one. The release automation can do steps 1 and 2 by itself:
see ["The cluster track cuts a cluster patch"](#the-cluster-track-cuts-a-cluster-patch).

A cluster patch has no OS image and no ISO. `releases.yaml` decides what a
build does: a version listed in `clusterPatches` is a cluster patch, and its
build makes no image. The shape of the tag decides nothing. A version in both
lists stops the build.

The release of a cluster patch has three assets:

- `k4all-release.yaml`, the release manifest of the tag, stamped with the
  version. The upgrade graph pins it by its sha256;
- `upgrade-graph.json`, with the new entry of `clusterPatches`;
- `k4all-bridge.sh`, as in every release.

The steps, with v2.8.1 on the image release v2.8.0 as the example:

1. On main, in one pull request: add the entry to `clusterPatches` in
   `releases.yaml` (`version: v2.8.1`, `imageRelease: v2.8.0`, `notes`), and
   add `docs/release-notes/v2.8.1.md`. The release manifest of main at the
   tag is what ships, all of it. When another candidate waits, the same pull
   request takes it over: see
   ["One candidate at a time"](#one-candidate-at-a-time).
2. Tag `v2.8.1` on main and push the tag.
3. The build (`.github/workflows/build.yaml`, section 5) looks for another
   candidate first. Then it checks the cut, and each check stops it with a message:
   - the tag is on main;
   - the version is not in `releases` too, and its entry is not blocked;
   - the image release is in `releases`, is not blocked, and is a published
     GitHub release;
   - no change of the release manifest whose fragment says `class: node` or
     `class: minor` waits on main. The release planner answers this
     (`release-planner.py classify --track cluster`). When one waits, the
     next release must be a node patch or the minor. When the planner is
     red or a fact is missing, repair that and re-run the job;
   - every older cluster patch of the graph before (the Latest release's)
     is still in the new graph, with the same `imageRelease`, `manifest` and
     `manifestSha256`.
4. The VM test `vm-sync / sync from v2.8.0` installs v2.8.0 from its ISO,
   gives the node the new graph and syncs. It passes when the node did not
   reboot, the cluster's ReleaseManifest says `v2.8.1`, the components are at
   the versions of the new manifest, and `k4all-upgrade status` says the
   cluster runs v2.8.1.
5. The job `release-cluster-patch` then makes a draft with the three assets
   and publishes it, marked as a prerelease and not as Latest. No cluster takes
   v2.8.1 by itself yet, and none finds it by its name (`--to v2.8.1`,
   `spec.targetRelease`): clusters read the graph of the Latest release, and that
   graph does not list it. The text of the release says so. The summary of the
   run prints the commands of the next two steps.

   The same run then tests the published files, about 12 minutes. Each check
   downloads them from the release and compares their sha256:

   | Job | Check | What it takes |
   |---|---|---|
   | `published-kind-e2e` | `kind-e2e` | the published `k4all-release.yaml` |
   | `published-vm-sync` | `vm-sync` | the published graph and manifest, which the node reads at their URLs |

   The results, a red check and a re-run are as in step 5 of the section before.
6. The lab tests the published files. `lab-candidate.yaml` starts that run by
   itself when the build has ended, and keeps trying while no lab is on
   ([the lab test of a candidate](lab-runner.md#the-lab-test-of-a-candidate)).
   To start it at once, use these inputs and no other ones: the promotion counts
   no other run. Leave its input `graph` empty: the lab then takes the graph of
   this release, and the manifest that the graph names
   ([the sync scenario](lab-runner.md#the-sync-scenario)):

   ```bash
   gh workflow run lab.yaml --repo gpillon/k4all --ref main \
     -f scenario=sync -f size=lab-3node -f workloads=ceph-vm -f via=operator \
     -f version=v2.8.1
   ```

7. When the lab run and the whole run of the tag are green, `promotion.yaml` makes
   the release Latest on Thursday, at 07:37 UTC. A minor waits for a click:
   ["Approving a minor"](#approving-a-minor). A release
   that changes something about Cilium, also with a new k4all-operator or image only, gets
   [a second lab run](lab-runner.md#a-release-that-moves-cilium-is-tested-twice) by
   itself, with `-f cni=cilium`, and needs both. The
   next command says what it would do, and changes nothing. With `-f dry_run=false`
   it promotes the release now, with the same checks: for a minor, or for one
   that cannot wait.

   ```bash
   gh workflow run promotion.yaml --repo gpillon/k4all -f version=v2.8.1
   ```

   Open the run at
   https://github.com/gpillon/k4all/actions/workflows/promotion.yaml and read
   the lines of its summary, not its colour. Every red line comes first: do what it
   says. "is waiting for a lab" means that the lab run did not end, or does not
   count, and says why. Only v2.8.1 may have "has no result of the check": its
   build is from before those results.

   **First look at the clock.** Do not promote a release now, that way or by hand,
   while clusters sync by themselves, or in the hours before: people need time to
   read the notes first. By default that is on Saturday, 02:30 to 04:30 in the
   local time of each node, and nodes installed from our ISOs have UTC. Around the
   world that is from Friday 12:30 UTC to Saturday 16:30 UTC: on a Saturday it is
   safe for all only after that.

   **By hand, only when that workflow cannot do it.** Look at the dry run all the
   same: it finds what the steps below do not look for, a bad release that was
   blocked after v2.8.1 was built.

   The steps, in this order, in a checkout of main:
   1. Look at `releases.yaml` on main: if that blocks v2.8.1, stop: a newer release
      takes it over. Then check that it is still the highest tag. This must print
      `true`:

      ```bash
      git ls-remote --tags --refs https://github.com/gpillon/k4all \
        | python3 bootc/upgrade/release-checks.py latest v2.8.1
      ```

      `false` means that a higher tag exists. If its release is published, stop:
      v2.8.1 is never made Latest. If it has none, go on: its build does not go on
      while v2.8.1 waits. Re-run its failed jobs after step 5.

   2. Check that the lab used the graph of this release. The lab run keeps it
      as its artifact `lab-graph`. Both commands must print the same sha256:

      ```bash
      gh run download LAB_RUN_ID --repo gpillon/k4all --name lab-graph --dir lab-graph \
        && sha256sum lab-graph/upgrade-graph.json
      gh release view v2.8.1 --repo gpillon/k4all --json assets \
        --jq '.assets[] | select(.name == "upgrade-graph.json").digest'
      ```

      The graph has the sha256 of `k4all-release.yaml`, and the lab checks it.
      The lab does not use `k4all-bridge.sh`. The summary of the release's run
      has the sha256 of all three.
   3. Leave the record of the promotion on the release. With it, a release that
      somebody takes back later is never promoted again by the schedule
      ("Promoting a candidate"). Only the name of the file counts:

      ```bash
      echo '{"version": "v2.8.1", "run": "by hand"}' > promotion.json \
        && gh release upload v2.8.1 promotion.json --repo gpillon/k4all
      ```

      If GitHub says that the file exists, go on. After any other error stop:
      without the record, do not go on.

   4. Take the prerelease mark off and make it Latest, in one command. Not in
      the hours above. The first line takes the notice "In test" out of the text
      of the release. It needs PyYAML; when it fails, nothing changes.

      ```bash
      gh release view v2.8.1 --repo gpillon/k4all --json body --jq .body \
        | python3 bootc/upgrade/release-planner.py release-text promoted > notes.md \
        && gh release edit v2.8.1 --repo gpillon/k4all --prerelease=false --latest \
          --notes-file notes.md
      ```

   5. Check that it worked, after a minute. This must print `v2.8.1` and the
      sha256 of the graph. If not, run the command before it again: a release
      without the mark that is not Latest reaches no cluster, but the kind e2e
      of every pull request starts from it.

      ```bash
      gh api repos/gpillon/k4all/releases/latest --jq .tag_name
      curl -fsSL https://github.com/gpillon/k4all/releases/latest/download/upgrade-graph.json \
        | sha256sum
      ```

   To take it back, see "To take a promotion back" in
   ["Promoting a candidate"](#promoting-a-candidate).

**When the lab run is red**, never make v2.8.1 Latest. The same holds for a test of
the published files that is red and is no flake. Say on its release that it failed.
Ship the fix as v2.8.2, added after it as in step 1, and block v2.8.1 in the same
pull request, with `fixedBy: v2.8.2`. Both are in
["One candidate at a time"](#one-candidate-at-a-time). The
block alone can go to main before the fix is ready: `blocked: true`, and the
other line when the number of the fix is known. The `notes` of v2.8.2 name the
operator that main pins (`k4all-operator v0.8.2`): the check `next-release` and the
build of the tag ask that of each new release. `main` never pins an operator that is
older than the one that the newest release names. Only while that release is blocked,
and nothing has followed it, the pin may be the one that the blocked release names.

Only the run that the push of the tag starts publishes the release. A
dispatch of the workflow with the version of a cluster patch stops in the
first step of `release-cluster-patch`, before anything is created, and the
step that publishes asks GitHub for the tag (`--tag` with `--verify-tag`).

A published `k4all-release.yaml` is never uploaded again, by the job or by
hand: its sha256 is in the graph, and in the graph of every later release. A
rerun of the job for a published release changes nothing on it. It does not
make it Latest, and after step 7 it leaves it Latest and does not mark it as a
prerelease again.

`release-cluster-patch` publishes the graph that `cluster-patch` built and
that the VM test synced. "Re-run failed jobs" keeps that graph, for as long
as the run has its artifact (14 days). So the job first checks that the
graph is still the one to publish: the graph of the Latest release is the
one it was built on, and each digest and each manifest sha256 still matches.
When another release went out in between, the job stops and says so. Then
choose "Re-run all jobs": the graph is built again and the VM test syncs it.

### The cluster track cuts a cluster patch

Every two weeks, on a Monday, the cluster track (`.github/workflows/cluster-track.yaml`)
moves the pins that have an in-line update. After that it cuts a cluster patch of all
that `main` has then: its own updates, and the merged pull requests of people. The
decision is in [ADR-0020](adr/0020-ci-cuts-patch-releases-when-every-gate-is-green.md).

**The switch.** `autoCut` in `bootc/upgrade/bump-policy.yaml` is `report-only` now. The
track then changes nothing. Each run says which release it would cut, and its summary
shows the entry and the notes. With `cluster-patch` it cuts. The first such release is
the maintainer's decision ([#260](https://github.com/gpillon/k4all/issues/260)).

What happens, in one run:

1. The release planner looks at `main`. Is there a change that a cluster patch ships?
   Is something in the way? If all is well, it writes three files:
   - the entry in `clusterPatches` of `releases.yaml`, with `automatic: true`;
   - the notes, `docs/release-notes/<version>.md`;
   - the shared row of the automatic patches in the table of this page.
2. The release bot opens a **release pull request** with these three files, from the
   branch `bot/release`. `main` takes no change in another way, also not from the bot.
3. When the required checks are green, the planner makes the files again, from `main` as it
   is then. The bot merges the pull request only when the merge gives `main` the same three
   files, byte for byte, and nothing else.
4. The planner asks all its questions once more, on `main` after the merge. Then the bot
   tags the merge. If a change that ships came to `main` in the meantime, there is no tag,
   and the next run makes the files again. A change that ships nothing, for example in the
   docs, stops nothing. The build of the tag is the one of every cluster patch: see steps 3 to 7
   of ["Cutting a cluster patch"](#cutting-a-cluster-patch).

**What was tested when the tag is made.** Not the tagged commit as a whole:

- A change that ships nothing can come to `main` while the checks of the release pull request
  run. The tag has it, and those checks did not see it. It can also be a change of `build.yaml`
  or of a script of the build.
- `kind-e2e` is green on a release pull request without a test, because the release manifest
  does not change there. So nothing has tested all the updates together yet.

The tests come after the tag. Its build runs `lint-and-test` and the sync in VMs
(`vm-sync`) before it publishes anything. `kind-e2e` and the lab test the published files
before the promotion. So a bad commit costs a version number, and no cluster gets it. When
the build of a tag fails, no issue says so at once: the track is red in its next run on a
Monday, up to two weeks later, because the tag is in the way.

**The version** is the next patch number of the stream of the Latest release. Cluster
patches and node patches share the numbers. A number with a tag, a release or an entry
is never used again.

**What holds the cut.** These need nobody at first, and the run stays green. When one is
there for too long, the run is red, and the issue of the track says what waits, since when,
and what a person can do:

| What waits | Red after |
|---|---|
| a release on its way: a tag newer than the Latest release | 8 days |
| the tag of a rehearsal (`v2.8.3-rc.1`) that no final release has followed; only the last one counts | 8 days |
| an open pull request that adds a version to `releases.yaml`, or one from a branch `release/v2.8.3` or `release-v2.8.3` | 8 days |
| an entry on `main` that a person wrote and that has no tag | 8 days |
| the label `hold` on the release pull request of the bot, a review that asks for changes, or when somebody made it a draft | 2 weeks |
| a branch `release/v2.8.3` or `release-v2.8.3` with no pull request that counts, since its first own commit | 4 weeks |
| a change of the release manifest that needs a node patch or a minor, since its merge | 4 weeks |
| a [given-up minor](#giving-up-a-minor), until the next minor is Latest, since the `date` of its entry | 4 weeks |
| a draft release on GitHub: it has no date | never |

A branch without a version in its name, like `release-notes-typo`, does not count.

Anybody can open a pull request, so only one of somebody who can write to this repository
counts. One from a fork never does. One from a branch of this repository does not when GitHub
says that its author cannot write here: the summary of the run names it, with `Left out`.
When GitHub does not say what the author may do, it counts, and the reason says so. GitHub never
says it of an App. Close such a pull request when it is not for a release.

A release that a person makes always goes first, and the track touches nothing of it. Its
own open release pull request is then an old one, and the bot closes it with a comment. It
does the same when nothing is left to ship. The summary of each run says what it waits for
and since when. The same is in `decision.json` of the run's artifact `release`, as `waits`.

**What makes the run red**, with the issue of the track:

- a change of the release manifest that has no class;
- a fact that cannot be read. That is never the same as "nothing is in the way";
- a blocked release, when its entry does not say which release follows it
  (["One candidate at a time"](#one-candidate-at-a-time)): a person writes that;
- a release pull request that waits for a human;
- an entry of the bot on `main` with no tag, when this run will not make the tag. For
  example a person merged the release pull request, or turned the switch off after the
  merge. The run says what to do. It is red at once, also when a person changed the entry
  or the notes since;
- a switch that is not exactly one line, `autoCut: cluster-patch` or
  `autoCut: report-only`, without quotes and with one space. Change that line: with a
  second one the bot writes nothing;
- something that holds the cut for too long, as above.

**To hold one release**, add the label `hold` to the release pull request, make it a draft,
or ask for changes in a review. The run stays green for two weeks. Then it is red, because a
forgotten stop also holds all that comes later, and the issue says who can end it.

**With the commit of a person on its branch** the release pull request is not the bot's any more.
The run is red and says so. Then that person merges it and tags the version on `main`, or
closes it. The branch of a closed one stays, and the next release pull request comes from
`bot/release.2`: the bot
[never pushes over the commit of a person](../CONTRIBUTING.md#your-commit-on-a-branch-of-the-bot).

**A person's change of the entry or of the notes on `main`** makes the run red too, also when
it was squashed into the bot's commit, until that person tags the version, or takes the entry
and the notes out. The row in the table of this page is always the bot's: it writes it again.

**To stop the track for longer**, set `autoCut` to `report-only` on `main`. That is a pull
request with the required checks, so it takes about half an hour. The bot reads the switch
again before each thing that it writes. When there is no time for that, see
["Stop the track at once"](#stop-the-track-at-once).

**When a run stops half-way**, start the track again. "Re-run failed jobs" does not help: a
new attempt of an old run writes nothing for the release. The new run asks the same
question: does `main` have the files of today? If not, it makes them. If a change that ships
came to `main` in between, it makes them again, with the same version. If `main` has them,
only the tag is missing, and the run makes only that. GitHub refuses a second tag with the
same name, so two runs never make two.

To see what the track would do now, start a dry run. It writes nothing: no pull request, no
comment, no tag and no issue. Its summary says which pins would move, what would happen to
the bot's pull request, and which release it would cut from `main` as it is now. The pins
that would move first are not in that release yet:

```bash
gh workflow run cluster-track.yaml --repo gpillon/k4all --ref main
```

This one works as on a Monday. It moves the pins, and with the switch `autoCut` on it also
cuts. With the switch off you get only the pins:

```bash
gh workflow run cluster-track.yaml --repo gpillon/k4all --ref main -f dry_run=false
```

The messages of the track that say "start the cluster track again" name the second one. A
dry run does not count as a run of the track: when only dry runs happen, the watch still says that
the track is late.

A person can use the same writer in a checkout of `main`. `cut-facts.sh` needs `gh`,
`helm`, `skopeo` and `jq`:

```bash
bash bootc/upgrade/cut-facts.sh facts notes
python3 bootc/upgrade/release-planner.py in-flight --facts facts --now "$(date -u +%FT%TZ)"
python3 bootc/upgrade/release-planner.py entry --facts facts --now "$(date -u +%FT%TZ)" --write
```

The operator that `main` pins may be newer than the one that the clusters have. It then
waits for the next release, whoever cuts it, and the entry of that release names it. The
check `next-release` refuses a release that does not.

#### Stop the track at once

1. Cancel the run. What it did until then stays:

   ```bash
   gh run list --repo gpillon/k4all --workflow cluster-track.yaml --limit 3
   gh run cancel <the number of the run> --repo gpillon/k4all
   ```

2. Turn the workflow off, so that no other run starts. `enable` turns it on again:

   ```bash
   gh workflow disable cluster-track.yaml --repo gpillon/k4all
   ```

   The watch says after some time that the cluster track did not run. That is right.

3. Look how far it came, with `V` as the version of the release pull request:

   ```bash
   V=v2.8.2
   gh pr list --repo gpillon/k4all --state all --limit 100 --json number,state,headRefName,url \
     --jq 'map(select(.headRefName | startswith("bot/release")))[0]'
   git ls-remote https://github.com/gpillon/k4all "refs/tags/$V"
   gh release view "$V" --repo gpillon/k4all --json isPrerelease,url
   ```

   - **The release pull request is open, and there is no tag.** Nothing happened. Close
     the pull request, or leave it.
   - **It is merged, and there is no tag.** `main` has the entry and the notes, and nobody
     gets anything from them. Take both out with a pull request, or leave them there: with
     the track on again, its next run makes the tag.
   - **The tag is there, and no release.** The build of the tag runs. Cancel it, and look
     that it published nothing. Then delete the tag, and take the entry and the notes out:

     ```bash
     gh run list --repo gpillon/k4all --workflow build.yaml --branch "$V"
     gh run cancel <the number of the run> --repo gpillon/k4all
     git push https://github.com/gpillon/k4all ":refs/tags/$V"
     ```

   - **The release is there, as a prerelease.** Never delete it, or its tag. No cluster takes
     it by itself. Only the promotion makes it Latest. To keep it from that, set
     `blocked: true` on its entry on `main`. Then the next release repairs it or takes it
     over (["One candidate at a time"](#one-candidate-at-a-time)).
   - **It is Latest.** Go on with the next section.

### Blocking a cluster patch

This is for one that was Latest, so clusters can have it. A candidate, which no
cluster takes by itself, is blocked by the next release: see
["One candidate at a time"](#one-candidate-at-a-time).

Set `blocked: true` on its entry in `releases.yaml`, on main. Never delete
the entry: the next release's build fails when a cluster patch of the graph
before is gone or changed.

The block reaches the nodes with the graph of the next Latest release, so it
is as fast as that release. A cluster that has not synced the blocked cluster
patch never will; it takes the next one that is not blocked. A cluster that
already runs it stays on it. The fix ships as the next cluster patch, which
needs no image and no ISO.

The stop that needs no release: make the release before the bad one Latest
again (`gh release edit <the release before> --latest`). Its graph does not
list the bad cluster patch. Then also take the steps of "To take a promotion
back", below.

A release that was already built when you set the block does not have it in its
graph. If one waits for its promotion, it stays a prerelease: let the next release
take it over.

### Updates that need the maintainer

A new minor or major version of a component never ships by itself. The release bot prepares
each one as a pull request, and you give one of three answers. All of it is on GitHub. The
status page shows the same updates, with the same three links.

| Your answer | What you do | What the bot does then |
|---|---|---|
| **Accept** | Merge the pull request, when its checks are green | Nothing. The change is on `main` and ships with the next release that fits |
| **Later** | Open the link "Later", and create the issue. The form is filled in; you can change the day | Writes a hold until that day, and closes the pull request and the issue |
| **No** | Open the link "No", and create the issue | Writes a hold of one year for this line of versions (`17.4`), and closes the pull request and the issue. A newer line is a new question |

**No hides repairs too.** While a hold lasts, nobody asks about the later versions of its line,
also not about one with a security repair, and nothing here tells you about those. So for a
component of which every update waits for you (`line: none` in `bump-policy.yaml`), where the line
is the one that clusters run, a "No" ends after 90 days. "Later" does the same until its day.

A newer line of a component with upgrade steps, such as Cilium, gets no pull request while an
older line is on hold: a cluster takes one step at a time. Only the watch asks about it.

The bot **never merges** such a pull request, with no switch and with no label. Two pull
requests are open at a time, at most: the tests of each take up to an hour and a half, and
each merge starts the tests of the other one again. The text of the open ones, and the summary of
each run, name the updates that wait for a place.

**To take an answer back**, close its issue before the bot has merged it. Later, delete the entry
in `bootc/upgrade/holds.yaml`, and the update is asked again. To change the day or the words,
edit the entry, there or in the pull request of the bot. What you write by hand counts, and not
the form, as long as the number of the issue stays at the beginning of the reason, `No (#512)`.
To say something that a form cannot say, for example about a group of updates, write the entry
by hand, with a pull request.

**Who may answer.** Everybody can open an issue. The bot asks GitHub what the person who sent
it may do here, and only "write" or "admin" counts. An issue of anybody else changes nothing
and gets no comment. Do not edit your issue after you sent it: a text that was changed does
not count. Close it and send a new one. An old answer that you open again counts again.

**How an answer gets to `main`.** `main` takes only pull requests, also from the bot. So the
bot (`.github/workflows/update-answers.yaml`) writes all open answers into `holds.yaml`, in
one pull request from the branch `bot/answers`, and waits for the required checks. Then it
makes the file again from the issues, and merges only when it is the same, byte for byte,
and nothing else changed. That takes about as long as the tests. You have nothing more to do.

**What the pull request says.** What changes for a cluster, what was tested, what is not
known, and what happens after the merge: also which release brings it. When a change on `main`
waits for a node patch or a minor already, that one does. "Not ready yet" means that a person has
to add something first, for example an entry in `acceptances.yaml`. It was **not** tested in the
lab. Its release is, before users get it, and one that moves Cilium
[two times](lab-runner.md#a-release-that-moves-cilium-is-tested-twice).

A newer version of the same line updates the same pull request. When you push a commit to it,
the bot leaves it to you: it writes nothing there any more, and does not close it, also not
after an answer. When you close it, its branch stays with your commit, and the next pull request
comes from another one, for example `bot/update/metallb.2`. Delete the branch when nobody needs
it. [All branches of the bot](../CONTRIBUTING.md#your-commit-on-a-branch-of-the-bot) work like
that.

**A pull request that a stranger opened** from a branch of the bot takes no place and stops
nothing. The run is red after its work, and says which one to close, as long as it is open. The
status page never shows it as "Accept".

**What the bot does not prepare**, and only names in the summary of its run: Kubernetes, Helm
and the other programs of the system image, and components that `bump-policy.yaml` marks with
`byHand`. The watch asks about them, as before.

**Without an answer** nothing ships and nothing is lost. After 14 days the watch turns red, as
for every update that nobody decided. To close the pull request is no answer: the bot
opens it again.

**The switches** are in `bootc/upgrade/bump-policy.yaml`. The two forms are there also while a
switch is off. An answer from before the switch goes on gets no word, stays open, and is
written on that day: close old ones first
(["Before a switch is turned on"](#before-a-switch-is-turned-on)). The switches:

- `updateAnswers: merge` lets the bot write the answers;
- `readyUpdates: pull-requests` lets it open the pull requests. It needs the other one.

To see what the bot would do, with the whole texts, start a dry run. It writes nothing:

```bash
gh workflow run ready-updates.yaml --repo gpillon/k4all --ref main
gh workflow run update-answers.yaml --repo gpillon/k4all --ref main
```

With `-f dry_run=false` each of them works as on its own days: every morning.

**To stop it at once**, disable the workflow, and cancel its run when one is going on:

```bash
gh workflow disable update-answers.yaml --repo gpillon/k4all
```

To stop only one pull request with answers, add the label `hold` to it, make it a draft, or
ask for changes in a review. A switch that you turn off on `main` counts at once, also in a run
that already waits for the tests: it merges nothing, and says so in one last comment on the pull
request.

#### When a run is red

Each of the two workflows has one issue of its own with the label `ready-for-human`, "Release
automation: the workflow "Update answers" is red". The first red run opens it, the next one
updates it, and a green run closes it. It names each reason, and the run. The status page shows
the open issue. Of both workflows it shows the last run that the schedule or a person started: a
run after an answer shows only through the issue.

- A dry run does not touch the issue, and neither does a run with the switch off. When you turn a
  switch off while its issue is open, close the issue yourself.
- An answer that only waits for its tests is not red for a day: a run each morning tries again.
  After that it is. While an answer waits, an open issue stays open.
- A commit of a person in the pull request with the answers is red only while an answer waits
  for it.
- A new attempt of an old run writes nothing, and says so only in the run. Start the workflow
  itself again.

#### Before a switch is turned on

A switch is a line in a pull request of yours. Each of these things can be seen only on GitHub,
and no test in this repository shows it.

For `updateAnswers: merge`:

1. A dry run of "Update answers" on `main` is green, and only its job `read` ran.
2. With the switch still off, one real "Later" was sent from a phone: the form was filled in, a
   run started by itself, its summary has the right line, and nothing was written. This answer is
   the first one that the switch writes.
3. No other issue of the two forms is open. Everything that is open is written when the switch
   goes on, and `gh issue list` shows it.
4. The first run after it, started with `-f dry_run=false`, is watched to its end: the required
   checks start on `bot/answers`, GitHub lets the bot merge, only `holds.yaml` changed on `main`,
   and the issue has its comment and is closed. Look at the job `report` of this run too, because
   no dry run starts it: it is green, its log ends with "Issue of the track update-answers: none",
   and there is no new issue with the label `ready-for-human`. The rules of `main` ask for no
   review. When GitHub refuses the merge all the same, the run is red and the comment on the pull
   request has GitHub's words; you can then merge it yourself.

For `readyUpdates: pull-requests`:

1. `updateAnswers` is on, and one answer went the whole way.
2. There is an update to open. One that is on hold gets no pull request, so with a hold on each
   of them neither a dry run nor the switch shows anything: do this on the day when the first
   hold ends, or take one out of `holds.yaml` for it.
3. A dry run of "Ready updates" on `main` is green and shows the whole text of that update. It has
   no warning `classify.sh failed`, and the text does not say "this run could not check that".
4. The merge of the switch starts "Ready updates" by itself, so the first pull request can come
   some minutes later. Its job `report` ends as the one above, with `ready-updates`.
5. On the first pull request: its checks start, its text can be read on a phone, the next run
   writes the results of the checks into it, and a "Later" closes it by itself.

### One candidate at a time

Only one release at a time waits for its promotion
([#255](https://github.com/gpillon/k4all/issues/255)). The graph of a second one
would offer the first one to the nodes, before its tests are done. So a new release
has two ways:

- **It waits.** Merge its pull request when the other one is Latest. If its tag
  exists already, its build stopped in the first job, with nothing built: re-run the
  failed jobs of that run after the promotion.
- **It takes the other one over.** An urgent release does this. The other one never
  becomes Latest, and its content goes out in the new release.

A release that is listed and has no tag is not on its way: nobody ever had it. Take
its entry out in the pull request of the new one, with its file in
`docs/release-notes/`. That goes for a higher one too, whose build failed: the graph
of the new release would offer it to the nodes.

A takeover is two lines on the entry of the *old* release in `releases.yaml`, in the
same pull request that adds the new one. With v2.8.2, which waits, and v2.8.3:

```yaml
  - version: v2.8.2
    blocked: true
    takenOverBy: v2.8.3
```

When v2.8.2 failed its tests, or its build failed before it was published, write
`fixedBy: v2.8.3` in place of `takenOverBy`. It says that v2.8.3 does not have the
content of v2.8.2 as it was, but a repair of it.

This command writes the lines, after the entry of v2.8.3 is there. With `--failed
v2.8.2` it writes `fixedBy`, and also for a release that somebody blocked already
without the second line. It changes nothing when it cannot take everything over, and
it never blocks a release that was Latest before: only a person does that.

```bash
bootc/upgrade/promote-facts.sh /tmp/facts next
python3 bootc/upgrade/release-planner.py take-over v2.8.3 --facts /tmp/facts
```

The check `next-release` of the pull request says in one sentence what is missing.
It is red too when v2.8.3 has to wait: re-run it after the promotion of v2.8.2. The
first job of the build of the tag asks the same questions again. No release and no
tag with a release is ever deleted: v2.8.2 stays a prerelease.

No cluster takes a candidate by itself, but somebody can have installed v2.8.2 by
hand: from its ISO, or with `graphUrl`. On such a cluster the operator does not take
a component back when the repair does: the update stops on HOLD, and the message names
the annotation that allows it (["Things to know"](#things-to-know)). So say on the
release that it failed. Its text still says that it is in test, and this command puts
the warning in the place of that. It changes only a prerelease:

```bash
V=v2.8.2
gh release view "$V" --repo gpillon/k4all --json body,isPrerelease \
    --jq 'select(.isPrerelease) | .body' \
  | python3 bootc/upgrade/release-planner.py release-text failed > notes.md \
  && gh release edit "$V" --repo gpillon/k4all --notes-file notes.md
```

To take the warning out again, run it with `release-text promoted` in the place of
`release-text failed`. The notice "In test" does not come back. A promotion by the
workflow takes the warning out by itself.

**The tests of a takeover** are the ones of the new release's own class. No test syncs
v2.8.2 alone any more: no cluster will do that either. When v2.8.3 is a node patch,
its hop ends with the sync of its own manifest, which has the pins of both. Three
rules make that enough, and tests hold them:

- v2.8.3 syncs its manifest when v2.8.2 does;
- no pin of v2.8.3 is older than in v2.8.2. That is not for `fixedBy`: the repair of a
  release that failed may take a component back. When the release that failed had
  taken another one over, that goes for the pins of both, and the check asks for a look
  by hand, so that no fix of the first one is lost;
- the hop tests start from a release before v2.8.2, so they really move those pins.

What v2.8.3 moves is always counted from the Latest release. So when v2.8.2 moves
Cilium, v2.8.3 does too, and
[is tested twice](lab-runner.md#a-release-that-moves-cilium-is-tested-twice).

What a new release cannot do:

- **have a lower number than one that is published.** While v2.9.0 waits, or after it
  failed, there is no v2.8.3: it would never become Latest. Its changes need a number
  above v2.9.0, or v2.9.0 is [given up](#giving-up-a-minor) first. When the higher tag
  has no release, only one of the two can be built.
  If the build of the higher one does not run any more, delete that tag, which
  published nothing, and tag it again later;
- **take over a release with an image, as a cluster patch.** It has no image to carry
  the changes. Make it a node patch;
- **have an older Kubernetes or CRI-O than the release before it in the list**, also as
  the repair of one that failed. The tools of the nodes compare the neighbours in the
  list, blocked or not, and refuse the whole graph. When the new Kubernetes of a node
  patch is what failed, that patch leaves the list: it moves to `givenUp`, as a minor
  does ([below](#giving-up-a-minor)). Only when it was never Latest;
- **take over a release that syncs its manifest, without a sync of its own**, as a
  minor with `syncManifest: false`: a cluster that hops to it would not get the
  changes. Wait, or cut a node patch. When a minor that was given up closes both ways,
  the next minor syncs.

**A minor that waits closes the stream before it.** Once v2.9.0 is published, no v2.8.4
can go out, also not an urgent one. So tag a minor only when nothing urgent is open, and
promote it or [give it up](#giving-up-a-minor) soon. A minor is not blocked: a node
cannot go past a blocked minor, so nobody could reach the release after it.

If the build of v2.9.0 failed before it published anything, v2.8.4 can still go out:
delete the tag v2.9.0, and take its entry out. Main has the changes of v2.9.0 by then,
so v2.8.4 comes from a branch that starts at the tag of v2.8.3, as an exit patch does
(["How releases are cut"](#how-releases-are-cut)). List it on main too: the promotion
reads `releases.yaml` there.

### Giving up a minor

A minor that failed, or that an urgent fix cannot wait for, can be given up. The stream
before it is open again at once: with v2.9.0 given up, v2.8.4 can go out. The next minor
takes the place of v2.9.0, and that is v2.10.0. The number v2.9.0 is never used again, and
there is no v2.9.1. This needs no new node image and no new operator: the published tools and
operators, from v2.2.4 on, understand the upgrade graph with a given-up minor.
[ADR-0019](adr/0019-a-bad-minor-is-given-up-and-the-next-number-takes-its-place.md) has the reasons.

Only a person gives a release up. The steps, for a v2.9.0 that was never Latest:

1. In a pull request on main, move its entry in `releases.yaml` from `releases` to
   `givenUp`, and the entries of its patches too:

   ```yaml
   givenUp:
     - version: v2.9.0
       date: 2027-01-08
       reason: Cilium 1.21 loses the routes of a node that restarts.
       wasLatest: false
   ```

   The published graph has this list, so the `reason` is a sentence for everybody. The file
   in `docs/release-notes/` stays.
   The pull request also puts back what the build of v2.9.0 took out of `main`: its change
   fragments, so that the notes of v2.10.0 have these changes, and in `acceptances.yaml` the
   CRD changes that it had accepted, with `release: v2.10.0`. The check `chart-pins` names the
   CRD changes that are missing.
2. When it is merged, say it in the text of the GitHub release of v2.9.0. This command puts a
   warning after the title, with the `reason`, what a cluster on v2.9.0 does, and what takes its
   place. Run it again when `replacedBy` names a release:

   ```bash
   V=v2.9.0
   gh release view "$V" --repo gpillon/k4all --json body,isPrerelease \
       --jq 'select(.isPrerelease) | .body' \
     | python3 bootc/upgrade/release-planner.py release-text given-up --version "$V" > notes.md \
     && gh release edit "$V" --repo gpillon/k4all --notes-file notes.md
   ```

3. The next release says what became of the releases that v2.9.0 had taken over: they name
   v2.8.4 or v2.10.0 now, the one that comes first. The check `next-release` asks for it.

**A patch of the stream before**, such as v2.8.4, brings an urgent fix while v2.10.0 is not
there yet. main has the content of v2.9.0, so v2.8.4 comes from a branch:

1. Merge the fix into main. v2.10.0 has it from there.
2. Make a branch from the tag of the Latest release, v2.8.3, and pick the fix with
   `git cherry-pick -x`. After a conflict, git leaves out the line that names the commit of
   main: write it in the message, `(cherry picked from commit SHA)`, with the full SHA.

   When the Latest release is a cluster patch, its tag is on main, and its tree can have changes
   of the host that no image has shipped. v2.8.4 has an image of its own, so it ships them. Take
   each one with `class: minor` back on the branch: pick the commit of main that reverted it, if
   there is one, or use `git revert` (a merge needs `-m 1`). Keep the line
   `This reverts commit SHA`. The other ones may stay. What main reverted itself before the tag
   v2.8.3 needs nothing.
3. On the branch, move the entry of v2.9.0 to `givenUp` as on main, and add v2.8.4 to
   `releases`. It is a patch with an image of its own. It may sync its manifest.
4. Tag v2.8.4 on the branch. Then add the same entry to `releases.yaml` on main: the promotion
   reads it there. It is a candidate like every other one, with the same tests and the same
   promotion.

The check `next-release` of a pull request into the branch, the first job of the build, and the
promotion ask the same questions. They are red when v2.8.4:

- does not contain the Latest release, or has another commit of main that the Latest release
  does not have: it would bring the content of v2.9.0 to the nodes;
- would ship a change of `class: minor` that the Latest release, a cluster patch, has in its tree;
- picks a change with `class: minor` from main, of the host or of the release manifest, such as a
  new major version of a component. The class is the one that the change fragment has on main at
  that moment, also when the fragment came in a later pull request: it has the number of the pull
  request of the change;
- has a commit that names no source on main, and no such change that it takes back. A commit that
  changes only `docs/`, the change fragments, `releases.yaml` or `acceptances.yaml` needs none;
- pins a component newer than main does, because v2.10.0 would take it back;
- is a cluster patch. Only main builds one.

They cannot know why v2.9.0 was given up. So they name, for a person to look at:

- each component that both v2.8.4 and v2.9.0 move;
- each change of the host that no image of the stream has yet, when the Latest release is a
  cluster patch;
- each commit that is not the same change as its source on main, or that stands between other
  lines there;
- each pick of a single commit out of a pull request of `class: minor`, and each pick whose change
  fragment has no class that can be read, when it changes the host or the release manifest.

With one of these, the promotion on Thursday waits. Its run is green, and the issue of the
promotion says what to look at. When all of it is right, a person promotes the release:

```bash
gh workflow run promotion.yaml -f version=v2.8.4 -f dry_run=false
```

With none of them, v2.8.4 becomes Latest by itself, like every patch.

The stream is closed again when v2.10.0 has a tag. Until v2.10.0 is listed, no patch is cut from
main, because it would bring the content of v2.9.0 along.

**When v2.10.0 is bad too**, before it is Latest, it is given up with the same steps, and the
stream is open once more. The next patch, v2.8.5, starts at the tag of v2.8.4 when that is Latest.
The pull request that gives v2.10.0 up takes `replacedBy: v2.10.0` out of the entry of v2.9.0, and
v2.11.0 takes the place of both. Only when v2.9.0 was Latest, v2.10.0 stays in `releases` until the
pull request of v2.11.0 gives it up.

**The next minor**, v2.10.0, has a `minFrom` in the stream before v2.9.0, and the entry of v2.9.0
gets `replacedBy: v2.10.0` in the same pull request. It may have an older version of a component
than v2.9.0 had, which can be the repair. Two things are different:

- **k4all-operator never goes back.** main keeps the one of v2.9.0 or a newer one;
- **an older Kubernetes minor** than the one of v2.9.0 has to be accepted by a person, with
  `kubernetesGoesBack: true` on the entry of v2.9.0. Only a minor that was never Latest can have
  that. A control plane never goes back a minor, and the way to every later release goes through
  v2.10.0, so a cluster that was installed from v2.9.0 has to be installed again. The text of the
  release says it: the command above writes it. Only a node with `mode: auto` and
  `autoAllow: minor` starts that hop by itself, everywhere else a person asks for it. The upgrade
  tool of v2.8.3 and later refuses it in its preflight: the hop is on HOLD with this reason, and
  the tool has downloaded, drained and changed nothing. In the mode `managed`, on a cluster with
  several nodes, the k4all-operator has drained the first node by then, and that node stays
  cordoned. The ClusterUpgrade is `Failed` with the reason, and no other node is touched.
  The tool refuses one more hop: a bootstrap node whose image went back after its control plane had
  got the newer Kubernetes. That cluster does not have to be installed again. The node needs a
  release with the Kubernetes minor of its control plane, or a newer one.

**A cluster on the given-up v2.9.0**, which somebody installed by hand, stays as it is. Neither
the node's tool nor the operator does anything, and it gets no fix. When v2.10.0 is Latest, its
nodes go there like the ones on v2.8. When v2.10.0 takes a component back, the update of that
cluster stops on HOLD, and the message names the annotation that allows it
(["Things to know"](#things-to-know)).

**Limits.** A minor can be given up when the Latest release has the rules for a patch of an older
stream, because such a patch is built with the code of its branch. `next-release` refuses a new
minor, and its rehearsals, as long as that is not so. A minor that was Latest stays in
`releases` with `blocked: true` until the pull request of v2.10.0 gives it up with
`wasLatest: true`: see "To take a promotion back" [below](#promoting-a-candidate). The check
compares `wasLatest: false` with the releases on GitHub.

### Promoting a candidate

A **candidate** is a release that is published with its final name, but that
GitHub shows as a prerelease. Nodes and operators read the upgrade graph of the
Latest release, so none of them sees it yet. Its text says so: "In test: clusters
do not take it yet". The **promotion** makes it Latest. Do not confuse it with a
rehearsal (`vX.Y.Z-rc.N`), which is never promoted.

| What happens by itself | Where |
|---|---|
| Every final release is published as a candidate | the build of its tag |
| The published files are tested again on GitHub's runners, and leave results | the same run |
| A lab tests them on three nodes, and leaves a result. A release that changes something about Cilium is tested once more, on a cluster with Cilium | `lab.yaml`, which `lab-candidate.yaml` starts |
| The candidate becomes Latest on Thursday | `promotion.yaml` |
| A minor is shown to its reviewers, and becomes Latest when one of them approves it | `approval.yaml` |

**Nobody has to do anything for a release that is green.** Only a minor waits for a
click: ["Approving a minor"](#approving-a-minor). An urgent patch of an older stream can wait
for a look: ["Giving up a minor"](#giving-up-a-minor). When the promotion is red it opens its
`ready-for-human` issue. The first run with nothing to say closes it.

The steps by hand are only for when the workflow cannot do it. They are in step 7 of
["Cutting a cluster patch"](#cutting-a-cluster-patch), for every candidate, and the
summary of the release's run prints them.

**The workflow** (`.github/workflows/promotion.yaml`) runs on Thursday at 07:37
UTC, about 29 hours before the first default maintenance window opens anywhere.
It promotes the candidate when all of this holds, and otherwise it says why
not:

- it is the only candidate, and no newer final release is published. A newer tag
  without a release does not count: its build stopped
  (["One candidate at a time"](#one-candidate-at-a-time));
- `releases.yaml` on main says of every older release that never became Latest which
  release followed it;
- `releases.yaml` on main lists it, and does not block it;
- its own upgrade graph has every block of main. A candidate that was built
  before a bad release was blocked has the content of that release, and offers
  it to the nodes;
- each check of its class is green, on the assets that are published now:
  `kind-e2e`, `vm-sync` and `lab` for a cluster patch, `kind-e2e`, `vm-test`
  and `lab` for a node patch or a minor. A result that is missing or cannot be
  read is not green. The result of `lab` comes from the lab's own run and from no
  other place: ["The lab test of a candidate"](lab-runner.md#the-lab-test-of-a-candidate).
  A release that changes something about Cilium, its version or its values in the release
  manifest, or a k4all-operator or an image with changes about it, needs `lab-cilium` too,
  [the same test on a cluster with Cilium](lab-runner.md#a-release-that-moves-cilium-is-tested-twice);
- it was published at least 24 hours ago. Before that nobody has to act: the run
  is not red, also when a check did not end yet;
- it is not a minor. A minor waits for the maintainer, and the run is not red
  for that, also when the minor was rejected. It is red when nobody can be asked:
  ["Approving a minor"](#approving-a-minor);
- it is no patch of the stream before a given-up minor that has something for a person to
  look at. The run is not red for that: ["Giving up a minor"](#giving-up-a-minor);
- it was not promoted before: it has no asset `promotion.json` or
  `promotion-TIME.json`;
- it is Thursday in UTC. "Re-run" on another day promotes nothing.

"vX.Y.Z is waiting for a lab since DATE" is red, and is no fault of the release: no
lab has tested it yet, and DATE is the day of its publication. The text says what
the last lab run did. "The check lab is not green" is a test that failed: see
"When the lab run is red" above.

It then adds the record of the promotion, the asset `promotion-TIME.json`
(version, time, run, the sha256 of what was tested), and promotes the release. The
same command changes its text: the notice "In test" goes away, and "What was tested"
says which tests ran, with their runs, and which did not. All other text stays as
it is, also what somebody changed by hand. If the comments that mark the place are
gone, "What was tested" comes at the end. A promotion by hand does not write it.

Then the workflow compares the Latest release, and the graph that nodes download,
with what was tested. GitHub gets ten minutes to show the new release everywhere. A
Latest release that does not have the files of its newest record is red every
Thursday, also when another candidate is red, until somebody takes it back or, when
the change is right, leaves a new `promotion.json` on it
(`gh release upload vX.Y.Z promotion.json --clobber`).

The rules are in `release-planner.py promote`; the format of a result is in
`bootc/upgrade/release_planner/promotion.py`, and what counts as a lab test in
`lab_gate.py` next to it. The weekly watch is red when the
promotion stops running.

A dispatch by a person promotes one release on any day: an urgent one, a minor, or one
that was promoted before. The last four rules do not hold for it, and all the others
do, so it cannot promote a release without results either. It is also the way to
finish a promotion that stopped after its record. Without `dry_run=false` it
only says what it would do, and there the 24 hours count:

```bash
# by a robot (a workflow, an app) it is always a dry run
gh workflow run promotion.yaml -f version=vX.Y.Z                      # dry run
gh workflow run promotion.yaml -f version=vX.Y.Z -f dry_run=false
```

**To take a promotion back**, in this order:

1. If the release was promoted by hand without a record, leave one on it: the
   third step of step 7 of "Cutting a cluster patch".
2. Make the release before it Latest again. From here on nodes read the graph
   that does not list the bad release:

   ```bash
   gh release edit <the release before> --latest
   ```

   A node that saved a plan for the bad release does not start it, and gives the
   hop up when it has only downloaded the image: see
   [Saved plans](#saved-plans). These nodes still go to the bad release:

   - a node whose hop prepares or runs `kubeadm`, drains the node, or is past that;
   - a node whose hop the k4all-operator asked for, once that hop has started. A
     ClusterUpgrade starts no further node: it stops with the reason `NoPath`,
     and the nodes that are done stay on the bad release;
   - a node that has a saved plan and cannot read the published graph;
   - for some minutes, a node that still gets the graph from before this step: not
     every address of GitHub gives the new Latest release at once;
   - a node with a saved plan whose release is older than v2.8.3. Its tool does not
     look whether the graph still lists the release. Run
     `sudo k4all-upgrade clear-hold --abandon` on it before the hop starts.

   The nodes on the bad release and the ones on the release before it stay as they
   are until the next release. When the two differ in the patch version of
   Kubernetes, that is a mix which Kubernetes supports, also between control planes.

3. Mark the bad one as a prerelease. Not before step 2: GitHub would choose the
   next Latest itself. Without the mark, the kind e2e of every pull request
   starts from the bad release, also the one of the fix:

   ```bash
   gh release edit <the bad release> --prerelease
   ```

4. Set `blocked: true` on it in `releases.yaml`, on main. This does not have to
   wait for the fix, as in "When the lab run is red".

   **For a minor**, such as v2.9.0, that is only the first half: a node cannot go past a
   blocked minor. Block it at once all the same, because a node can have a saved plan that
   goes there, and only the blocked entry stops that. Make the next release the next minor,
   v2.10.0. Its pull request moves the entry of v2.9.0, and the entries of its patches, to
   `givenUp`, with `wasLatest: true` and `replacedBy: v2.10.0`: see
   ["Giving up a minor"](#giving-up-a-minor). Nodes on v2.8.z and on v2.9.0 both go to
   v2.10.0. Clusters run v2.9.0, so nothing in v2.10.0 may be older than in v2.9.0: no
   component of the release manifest, no Kubernetes, CRI-O or Fedora. While v2.9.0 is
   blocked no patch goes out, neither a v2.9.1 nor a v2.8.4.

Until it is blocked, the promotion is red every Thursday. It does not promote the
release again: the record says that it was promoted before. Do not delete the record.

### Approving a minor

A green minor waits for a yes. `approval.yaml` asks for it every day at 15:47 UTC, once
for each candidate, when every check is green and the release is a day old. GitHub tells
the reviewers, and the status page leads to the run.

The page of the run shows what the release is, what was tested and in which run, what was
not tested, the text of the release, and its files with their sha256. Then: **Review
deployments**, tick `release-approval`, and one of the two:

| Button | What happens |
|---|---|
| **Approve and deploy** | The run asks every question of the promotion again, with facts fetched now. When all is green and nothing changed, the minor becomes Latest, on any day. Anything else stops it, and the issue of the promotion says why |
| **Reject** | The minor stays a prerelease, and nobody is asked again for the same files. No patch is promoted either: see below |

One click of one reviewer is enough. Do not approve from Friday 12:30 to Saturday 16:30
UTC: somewhere clusters update by themselves then. Nothing checks that.

The click is for what the page shows: the version, the commit of its tag, the sha256 of its
files, the results of its tests, what was not tested, and the Latest release that it
follows. When one of them changed, the click does nothing, and the next run asks again. The
text of the release can change without that. The protection of the environment is asked for
again too, and only the approval of a person counts: GitHub lets an app approve as well. When
the click was lost, as when the job after it was cancelled, the issue says so, and the next run
asks again.

**While a minor waits, and after a rejection, no patch is promoted**, an urgent one included.
Only one candidate may wait, and with two the promotion is red for both. So answer soon, and
tag a minor only when nothing urgent is open. There are two ways on:

- **approve the minor.** After a rejection, ask once more, `gh workflow run approval.yaml`, and
  approve it then. An urgent patch can go out after it, as v2.9.1;
- **give the minor up**: ["Giving up a minor"](#giving-up-a-minor) has the steps. An urgent
  patch of the stream before it can go out then, as v2.8.4. The next minor, v2.10.0, takes the
  place of v2.9.0, and waits for its own approval.

Do not block the minor: no node can go past a blocked minor, so nobody could reach the release
after it.

**After a rejection** nothing is broken, so the promotion of each Thursday is green and says
"v2.9.0 was rejected on 2026-12-31, and stays a prerelease". Only GitHub shows the run with
the request as failed: it ends every rejected review that way. The issue of the promotion stays
open with what can be done, and the status page shows an open action. A check that turns red
after the rejection is a fault as ever: the run is red, and the issue has both. When the files of
the minor change, that is a new question, and the next daily run asks it.

**A rejection counts for 90 days** from its request, as long as GitHub keeps that. Then the
planner does not know of it any more, and the issue is closed, although the minor still keeps
every patch from its promotion. The minor would be asked for again, but as a rule its
test results are older and gone too, and then nobody is asked and it cannot become Latest.

More about the requests:

- **To ask now:** `gh workflow run approval.yaml`.
- **To see a request that can change nothing:** `gh workflow run approval.yaml -f trial=true`.
  It asks for the release that is Latest already. The next daily run closes it.
- **A request that nobody answers** ends after 30 days, GitHub's limit. The next daily run
  asks again. The same goes for a run that somebody cancels: that is no rejection.
- **"Re-run"** asks nobody and promotes nothing.
- **A request that can promote nothing any more** is cancelled by the next daily run: the
  minor has another result, is Latest or was given up, or a second candidate was published.
  One that somebody answered is never cancelled.
- **By hand**, without a click: a dispatch of `promotion.yaml` with the name of the minor, as
  above.

The run that waits has no runner and holds no lab, no build and no other run up. Only the minor
does, as above.

**The answer to a real request is always a person's own click.** GitHub knows only which
login answered. An agent or a script that has the login of a reviewer could answer through
the API, and the environment cannot tell it from the person. So no agent and no script
answers a real request, whatever it may do elsewhere. A trial can be answered that way:
it changes nothing.

**The setup**, once for a repository. The run asks nobody while the environment
`release-approval` is not there, has no required reviewer, or lets an administrator go on
without a review: a job in it would run without a yes. The issue of the promotion then says
so. GitHub takes up to six reviewers, users or teams. Each needs read access to the
repository. An administrator makes it, with the ids that `gh api users/NAME --jq .id` gives:

```bash
gh api --method PUT repos/OWNER/REPOSITORY/environments/release-approval --input - <<'EOF'
{"wait_timer": 0, "prevent_self_review": false, "can_admins_bypass": false,
 "reviewers": [{"type": "User", "id": 1}, {"type": "User", "id": 2}],
 "deployment_branch_policy": {"protected_branches": false, "custom_branch_policies": true}}
EOF
gh api --method POST repos/OWNER/REPOSITORY/environments/release-approval/deployment-branch-policies \
  -f name=main -f type=branch
gh api repos/OWNER/REPOSITORY/environments/release-approval     # read it back
```

`prevent_self_review` stays off: GitHub counts who last changed the schedule as the one who
started a daily run, and that person could not approve it. After a move of the repository to
an organization, look at the environment again.

### Rehearsing a release

A rehearsal runs a release's build without a release that clusters read.
The convention:

- The rehearsal build of a release with an image, `vX.Y.Z`, is a dispatch
  on the branch `test/vX.Y.Z`:
  `gh workflow run build.yaml --ref test/vX.Y.Z -f version=vX.Y.Z -f build_iso=true`.
  It pushes the image `vX.Y.Z`, keeps the ISOs as artifacts of the run for 3
  days, and publishes no GitHub release.
- The rehearsal of a cluster patch is a prerelease tag, `vX.Y.Z-rc.N`, on a
  `test/` branch. Its entry of `clusterPatches` lives only on that branch,
  never on main. A prerelease is a version with the suffix `-alpha`, `-beta`
  or `-rc`: the build has one rule for it. A tag with any other suffix
  (`v2.8.1-hotfix`) is not a rehearsal, and its build stops when the tag is
  not on main.

To rehearse the cluster patch v2.8.1 on v2.8.0, before v2.8.0 is tagged:

1. Make `test/v2.8.0`: the commit of the newest candidate, `v2.8.0-rc.N`,
   plus the v2.8.0 entry of `releases.yaml`. The node of the VM test runs
   the upgrade tool of that commit, so the candidate must have a tool that
   syncs a cluster patch asked for by name (`k4all-upgrade run --to`). Run
   the rehearsal build on it and wait for a green run: the ISO of a red run
   is not installed.

   ```bash
   gh workflow run build.yaml --ref test/v2.8.0 -f version=v2.8.0 -f build_iso=true
   ```

2. Branch `test/v2.8.1` from `test/v2.8.0`. On it, move one component in
   `bootc/overlay/usr/local/share/k4all-release.yaml`, and add the entry
   `version: v2.8.1-rc.1`, `imageRelease: v2.8.0`, `notes` to
   `clusterPatches` in `releases.yaml`. Push the branch. A release notes
   file is not needed: the build says that there is none and goes on.
3. Run the build once without a release. `cluster-patch` and `vm-sync` run,
   `release-cluster-patch` is skipped, and nothing is published:

   ```bash
   gh workflow run build.yaml --ref test/v2.8.1 -f version=v2.8.1-rc.1
   ```

4. When that run is green, tag the branch and push the tag:

   ```bash
   git tag v2.8.1-rc.1 origin/test/v2.8.1 && git push origin v2.8.1-rc.1
   ```

5. The build takes the path of a cluster patch, with four differences. The
   image release needs no GitHub release. Its ISO is the newest one that a
   dispatch on `test/v2.8.0` kept and that ended green: when there is none,
   or it is older than 3 days, the build says which dispatch to run again.
   The VM test stops when that ISO is not the ISO of v2.8.0 (a dispatch with
   another `version`). The check of the changes that wait on main does not
   run, because the manifest is the branch's. And the VM test asks the tool
   for the cluster patch by name (`--to v2.8.1-rc.1`): no cluster takes a
   prerelease cluster patch by itself. For a final cluster patch the VM
   test names nothing, as a real cluster.
6. The release is a prerelease, and never Latest. No cluster reads its
   graph by itself. A test cluster can, when its nodes run the image release
   that the entry names (here the image `v2.8.0` of the rehearsal build):
   set the tag's URL,
   `https://github.com/gpillon/k4all/releases/download/v2.8.1-rc.1/upgrade-graph.json`,
   in both places, `graphUrl` in `/etc/k4all-upgrade.yaml` on the nodes and
   `spec.graphUrl` of the ClusterUpgrade, and run
   `k4all-upgrade run --to v2.8.1-rc.1` on the sync node. The body of the
   release says the same: a prerelease gets its own text, with the URL of
   the graph and the commands that name it. A cluster on a candidate
   (`v2.8.0-rc.N`) is not served by this graph: it does not list that
   release.

7. The run then tests the published files and leaves the results, as for a final
   release. This is the only way to rehearse those jobs: they run for a tag. A
   rehearsal is never promoted, whatever its results say.

A second rehearsal, `v2.8.1-rc.2`, replaces the entry of the first one, or
gives it `blocked: true`. The graph before is the Latest release's, which
never lists a rehearsal, so the build has no manifest for `v2.8.1-rc.1`.

A rehearsal leaves on GitHub: the tag, the prerelease with its three assets,
the branch, and its runs (the dispatch and the tag's), each with its artifact
`cluster-patch` (kept 14 days). It pushes no image. Remove it before the real release is tagged: a leftover rc
tag that is newer than the latest final release makes the release automation
wait for ever.

```bash
gh release delete v2.8.1-rc.1 --cleanup-tag --yes
git push origin --delete test/v2.8.1

# The runs of the rehearsal: each keeps its artifact and its logs.
gh run list --workflow build.yaml --limit 200 --json databaseId,headBranch,event \
  > /dev/shm/runs.json
gh run delete <id>      # each run that the check below names
```

A run that failed before it made a release leaves no release, so `gh release
delete` fails and the tag stays. Delete the tag by itself:

```bash
git push origin --delete v2.8.1-rc.1
```

Then check. Nothing is left when this ends with 0. It names each tag,
release, branch and run that is still there:

```bash
gh release list --limit 1000 --json tagName,isDraft,isPrerelease > /dev/shm/releases.json
git ls-remote origin \
  | python3 bootc/upgrade/release-path.py leftovers v2.8.1-rc \
      --github-releases /dev/shm/releases.json \
      --runs /dev/shm/runs.json --branch test/v2.8.1
```

The rehearsal build of the image release is another rehearsal, with its own
leftovers: the branch `test/v2.8.0`, its runs, and the image tags `v2.8.0`,
`v2.8.0-amd64` and `v2.8.0-arm64`, which the real build of v2.8.0 writes
over.

### When the upload of a release stalls

The step that uploads the assets of a release can stall: for v2.7.8 it
uploaded 11 of 18 assets in two minutes and then hung. The steps that write
to a GitHub release have a timeout, so the job fails instead of waiting for
hours: 30 minutes.

Nothing was published: every release, a rehearsal too, is a draft until all its
files are there with the right sha256. Re-run the failed jobs of the run. The re-run
first deletes from the draft the assets that did not finish uploading (GitHub keeps
them in the state `starter`, and refuses a new upload with the same name) and those
that are not the file of this build. Then it uploads what is missing.
`bootc/upgrade/clear-stale-assets.sh <version>` is that first step, and it can be
run by hand. It never touches a published release.

The run keeps the ISOs for 3 days. After that choose "Re-run all jobs": it builds the
image and the ISOs again, which is allowed as long as nothing was published.

GitHub makes the sha256 of a file after its upload. The job waits 12 minutes for it.
When it stops with "GitHub has no sha256 yet", the files are there: do not delete the
draft, and re-run the failed jobs later.

### Before the v2.8.0 tag

v2.8.0 is the first release that this build cuts with two paths, and no run
has used the workflow before the merge. Run these first, the cheapest first:

1. On the release commit, on your machine, one minute:

   ```bash
   python3 bootc/upgrade/release-path.py decide v2.8.0
   VERSION=v2.8.0 bootc/upgrade/release-graph.sh /dev/shm/g.json
   ```

   The first must print `path=image`. The second must end with "each of the
   0 cluster patches of the graph before is there". This is the check that
   `release-pins` runs on the tag.
2. The build that the merge to main starts by itself. It is the first proof
   that GitHub accepts the workflow. In the `version` job, the step "Which
   path this build takes" prints `path=image`. `build-image` (twice) and
   `push-manifest` are green. `cluster-patch`, `vm-sync`,
   `release-cluster-patch`, `build-iso` and `release` are skipped. A second
   merge cancels this run: let one run finish.
3. The rehearsal build of v2.8.0, with `test/v2.8.0` on the merged main:
   `gh workflow run build.yaml --ref test/v2.8.0 -f version=v2.8.0 -f build_iso=true`.
   `fresh` and the hops are green, and `vm-summary` is written. It does not
   run the steps that only a tag runs.
4. The rehearsal of a cluster patch, as above (`v2.8.1-rc.1` on
   `test/v2.8.1`): first the dispatch, which publishes nothing, then the
   tag. It runs `release-graph.sh`, `bridge-script.sh` and
   `clear-stale-assets.sh` on a runner for the first time. Look at "Build
   upgrade graph and bridge script" in `cluster-patch`, at "Clear what a
   stalled upload left in the draft" (it says the release has no draft), and
   at the prerelease: three assets, not Latest. Then remove the rehearsal
   and run `leftovers`.
5. Two steps stay unproven until the real tag, because only a tag of the
   image path runs them: the check of the graph in `release-pins`, and the
   graph step of `release`. Steps 1 and 4 prove their scripts. At the real
   tag, look at `release-pins` in the first two minutes.

## Automatic or on command

The policy is `/etc/k4all-upgrade.yaml`. When that file is missing,
`/usr/local/share/k4all-upgrade.yaml.default` applies:

```yaml
mode: auto          # auto | manual | managed
autoAllow: patch    # patch | minor
window:
  days: [Sat]
  start: "02:30"    # node local time
  durationMinutes: 120
# podStopMaxSeconds: 300   # from v2.6.7, see below
# maxThinPoolPercent: 90   # from v2.7.2, see below
```

- `mode: auto`: `k4all-upgrade.timer` checks every 15 minutes, and inside the
  window it runs the hops that `autoAllow` permits. With the default
  (`patch`), minor releases wait for `k4all-upgrade run`. Set `autoAllow: minor`
  to run everything automatically. A patch can also sync the ReleaseManifest
  (v2.6.1 brings a new k4all-operator): that runs in the window too.
- `mode: manual`: nothing happens until you run `k4all-upgrade run`.
- `mode: managed`: the timer does nothing. Hops start only when the
  k4all-operator asks for one (see
  [Operator-driven upgrades](#operator-driven-upgrades-from-v240)), or with
  `k4all-upgrade run`.

In every mode the node also follows the k4all-operator's requests.

A plan of the timer or of `k4all-upgrade run` is saved, and is checked on the
upgrade graph before each hop: see [Saved plans](#saved-plans).

`podStopMaxSeconds` (from v2.6.7, default 300) is the most time one pod gets
to stop right before a reboot. Each pod gets its own grace period, at least
30 seconds and at most this. The pods on the pod network stop first and the
host-network ones after them, so the reboot waits at most twice this. On a single node the preflight warns about the
pods that ask for more (`k4all-upgrade status`, `Warning:`, while the hop
runs; from v2.7.2 the commit no longer keeps this advice, #119). A value that is
not a whole number stops every command until it is fixed.

`maxThinPoolPercent` (from v2.7.2, default 90) protects a node whose
`/sysroot` or `/var` sits on a thin LV, as on nodes installed by 1.x. `df`
sees only the filesystem: the thin pool under it can be almost full while
`df` shows plenty, a hop downloads an image, and a full pool takes its
filesystems down. The preflight reads the pool's data and metadata use
(`lvs`) and stops in HOLD when either is above this percentage. The HOLD names
the pool and both numbers. Free space in the pool (`fstrim --all`, which
`fstrim.timer` runs weekly from v2.7.2) or extend it (`lvextend`), then
`k4all-upgrade clear-hold && k4all-upgrade resume`. `100` turns the check off.
To see the pools, run `sudo lvs -a -o vg_name,lv_name,lv_attr,pool_lv,data_percent,metadata_percent`:
a thin pool's attributes start with `t`, a thin LV's with `V`.
On a node installed with 2.x the pool of the cluster's volumes is another one,
and the preflight does not check it: see [topolvm.md](topolvm.md).
A value that is not a number above 0 and at most 100 stops every command until
it is fixed. Hops that start from v2.7.2 run the check; the hop into v2.7.2
runs the preflight of the release it starts from.

For the room itself, see [Disk space and old images](#disk-space-and-old-images).

bootc ships its own `bootc-fetch-apply-updates.timer`, which runs
`bootc upgrade --apply`. That command would reboot a node into a new
Kubernetes minor without running kubeadm first, so k4all masks the timer.
Don't unmask it.

### Saved plans

A plan of the timer or of `k4all-upgrade run` is saved, and its hops can wait:
with `autoAllow: minor`, the rest of a plan waits for the next window. From
v2.6.6, before a hop starts (also a hop that waited), the tool checks it on the
graph it would plan with now: the published one, or offline the image's. The
plan is made again from the committed release when a release was blocked
since, a new patch now ends the stream, a `minFrom` was raised or, from v2.8.3,
the published graph does not list the next release (it was
[taken back](#promoting-a-candidate)). The new plan goes toward the same target
or, for the timer, toward the latest release when that target is gone, within
`autoAllow`. The log says `plan changed:` and why, and so does the plan's
history (`k4all-upgrade status --json`).

After a promotion, GitHub can serve the graph from before it for some minutes, and
that graph does not list the new release either. So when the next release is only
not listed, the tool reads the graph again after 2 minutes, and that answer counts.
A release that is blocked needs no second look. The wait is that short because the
node can be cordoned already. A good plan that is dropped all the same is made
again: by the timer at its next pass in the window, or with `k4all-upgrade run`.

A plan is dropped when nothing is left of it: a plan of the timer that has no
hop it may run, and from v2.8.3 a plan of `run` whose target was taken back. The
log says `plan dropped:` and why, and from v2.8.3 `status` has a `Dropped:`
line. Nothing is on HOLD then: the timer plans again in its next window, and
`k4all-upgrade run` makes a new plan. A plan of `run` whose target is blocked, or
is listed but no path reaches it, goes to HOLD.

From v2.8.3 the tool checks the graph once more when the image of the hop is
downloaded, and when a hop goes on after a HOLD in its drain. When the release of
the hop was blocked or taken back since, the tool gives the hop up: it removes the
downloaded image, uncordons the node if it had cordoned it, lets the k4all-operator
run again, and makes or drops the plan as above. A plan of `run` is dropped then,
also when its target is blocked, and `run` ends with exit code 3.

Two things can go wrong there. When the pause of the k4all-operator (the annotation
`k4all.magesgate.com/upgrade-in-progress`) cannot be removed, or the node cannot be
uncordoned, the hop goes to HOLD: `clear-hold` and `resume` give it up again. When
the image cannot be removed, the log has a `WARNING:`, and the next hop stops in its
preflight until the node was rebooted: a downloaded image does not survive a reboot.

After that check the hop goes to its end: when Kubernetes changes, from the moment
the tool prepares `kubeadm`, else from its drain. A hop that is on HOLD in its drain
is checked again when it goes on, unless it has prepared `kubeadm`. From v2.8.3, a
hop that goes on in one of these two steps and finds its image gone, after a reboot
by hand for example, downloads it again first.

When bootc cannot start the reboot, the hop is on HOLD in its drain, and the image can
be set for the next boot already. A reboot by hand then boots the new release. From
v2.8.3 `clear-hold` and `resume` see that, and go on with the checks after the reboot.

A node that cannot read the published graph goes on with its plan. The image's
graph lists no later release, so it cannot tell a release that was taken back from
one that is newer than the image. The download needs a registry, not GitHub, and a
node with a mirror of the images and no way to GitHub must still get its upgrades.

A release that is not Latest, such as a candidate, is reached by its own graph:
set `graphUrl` to it. The tool checks the plan on that graph, which lists it.

The k4all-operator plans at every reconcile, and the agent checks each hop that it
asks for before the hop starts, not after: the k4all-operator has cordoned and
drained the node, and waits for the end of the hop.

## What a hop does

1. **Preflight.** The node runs the release the hop starts from, and no other
   deployment is staged. There is enough space on `/sysroot` and `/var`
   and, from v2.7.2, in the thin pool under them (`maxThinPoolPercent`).
   The apiserver and all nodes are Ready. Right after a boot they may need a
   minute: on control planes the tool waits up to 5 minutes
   (`apiserverReadyTimeoutMinutes` in `/etc/k4all-upgrade.yaml`) before it
   stops in HOLD with the failed `/readyz` checks. On multi-node clusters, the
   order is respected (see below). From v2.6.6, a node that drains itself
   stops in HOLD when a PodDisruptionBudget would keep its drain from ever
   ending, and from v2.7.2 on the k4all-operator's verdict too (see
   [Drains that never end](#drains-that-never-end)).
   From v2.8.3, a hop to an older Kubernetes minor stops in HOLD: only a
   [given-up minor](#giving-up-a-minor) can meet one.
2. **Backup.** The tool runs `k4all-backup.sh` (etcd snapshot, PKI, configs)
   and copies the kubelet config to
   `/var/lib/k4all/upgrade/backup/<from>-<to>/`.
3. **Stage.** `bootc switch --download-only <image>`. It also adds the
   annotation `k4all.magesgate.com/upgrade-in-progress` on the Node, so the
   k4all-operator pauses. From v2.8.3 the tool then reads the upgrade graph again,
   and gives the hop up when its release was blocked or taken back (see
   [Saved plans](#saved-plans)).
4. **Pre-reboot.** Only when Kubernetes changes, the control plane is upgraded
   first: `kubeadm upgrade apply` on the bootstrap node, `kubeadm upgrade node`
   on the others. kubeadm is the binary of the staged image. The kubelet stays
   on the old version for now, which the Kubernetes version skew policy
   allows. kubeadm writes the new version into `kubeadm-config` before its
   addon phases, so from the tool of v2.7.2 on a hop resumed after a HOLD
   here runs `kubeadm upgrade apply` again, unless it exited 0 in this hop
   and kube-proxy, where kubeadm installed it, runs the new version. The tool
   of v2.7.1 and earlier skips kubeadm once `kubeadm-config` names the
   version. From the tool of v2.7.2 on, kubeadm first gets a
   `/var/lib/kubelet/instance-config.yaml` where it would write an empty CRI
   endpoint (see [kubelet's CRI endpoint](#kubelets-cri-endpoint-the-hop-into-v272)).
5. **Drain and reboot.** Control planes drain themselves; a bootstrap node
   alone in its cluster is not drained. A worker cannot drain itself: it
   waits until someone drains it (see [Multi-node clusters](#multi-node-clusters)).
   From v2.6.6 a node being drained carries the label
   `k4all.magesgate.com/draining=true` from its cordon to its uncordon: the
   k4all-operator tolerates the cordon (a single node must still run it), and
   prefers the nodes without that label, so a drain that evicts it does not
   put it back on the node that reboots.
   Right before the reboot kubelet stops, and so do the pods still on the
   node: DaemonSets, or all of them on a single node, its VMs included. From
   v2.6.7 each pod gets its own `terminationGracePeriodSeconds` to exit, at
   least 30 seconds and at most `podStopMaxSeconds` (see below). The pods on
   the pod network stop first, in parallel, while the CNI agent still runs:
   CRI-O tears a pod's network down before it stops its containers. The
   host-network pods (the CNI agent, the static pods) stop after them, in
   parallel. The reboot waits at most twice `podStopMaxSeconds`. A virt-launcher
   pod has its VMI's grace period plus 30 seconds, and its guest shuts down
   cleanly. Up to v2.6.6 every pod got 30 seconds, whatever it asked for
   ([#98](https://github.com/gpillon/k4all/issues/98)). A guest that needed
   longer lost QEMU halfway through its shutdown, as in a power cut. This
   work runs before the reboot, so the tool of the release the node leaves
   does it: a hop that starts from v2.6.6 or older still gives 30 seconds
   (see [VMs on a single node](#vms-on-a-single-node)).
   The log may say `kube-apiserver-<node> did not stop within 30 s: CRI-O
   killed it`. This has been seen on control planes in more than one hop, and
   those hops ended well.
6. **Post-boot.** kubelet runs the new version, the node is Ready and the
   apiserver answers. If not, the tool rolls back to the previous image once
   (`bootc rollback`) and stops in HOLD. From v2.7.2, before these checks,
   the tool gives kubelet CRI-O's socket back when a kubeadm left its
   endpoint empty, and restarts it (see
   [kubelet's CRI endpoint](#kubelets-cri-endpoint-the-hop-into-v272)).
7. **Sync.** Only for releases that update cluster components. The
   ReleaseManifest of the new image is applied to the cluster in two steps:
   the operator first, then everything else. A failure here stops in HOLD;
   it never rolls the OS back. A component whose uninstall the operator
   refuses (from k4all-operator v0.5.7: KubeVirt with Virtualization off
   while VMs exist, its status message starts with `uninstall refused:`)
   does not hold the hop: it waits on you. The tool logs a WARNING, and
   `k4all-upgrade status` shows it with the hop. From v2.7.2, before the
   sync, the bootstrap node of a cluster with more than one node gives a
   Cilium with kube-proxy replacement the API server's endpoint
   (`KUBERNETES_SERVICE_HOST`, `_PORT`) when its agents have none, so the
   workers find the API server again after its reboot (#172). After a manifest
   sync that brought another k4all-operator, the bootstrap node of a cluster
   with Cilium Managed waits until that operator has checked Cilium, 5
   minutes at most, and restarts its Cilium agent if `cilium-config` changed.
   The log says when it waits. Up to v2.7.6 it waited the whole 5 minutes, with nothing in
   the log, when the release left Cilium as it was (#273).
   Do not install another k4all-operator by hand, for example v0.8.0 on a
   cluster that is still on v2.7.x: it comes with the k4all release. A sync
   waits until the operator that runs is the one its release pins. On v2.7.x
   that is an older one, so the sync of a hop to another v2.7 release, or
   `sudo k4all-upgrade sync-manifest`, waits 45 minutes
   (`componentsTimeoutMinutes`) and then stops with `k4all-operator <version>
   not running after 45 minutes`.
8. **Commit.** The annotation is removed and the next hop starts.

The state of the upgrade is in `/var/lib/k4all/upgrade/state.json`.
`k4all-upgrade-resume.service` continues after every reboot.

## Cluster patches (from v2.8.0)

A cluster patch is a release with no OS image. It changes the cluster's
ReleaseManifest and nothing on the nodes: the k4all-operator and the
components update, and no node drains or reboots. The decision is
[ADR-0012](adr/0012-patches-are-cluster-or-node-patches.md).

A cluster patch belongs to one node release, its image release. `v2.8.1` can
be a cluster patch of `v2.8.0`: the nodes stay on v2.8.0 and the cluster
moves to v2.8.1. So a cluster has two releases:

- the release of each node, which `k4all-upgrade status` shows as
  `Release:`, and the Node shows in its `release` annotation. A cluster
  patch never changes it;
- the cluster's release, `spec.osImage.imageTag` of the cluster's
  ReleaseManifest. `status` shows it as `Cluster:` on a control plane. A worker
  may not read it, and its `status` says so from v2.8.3.

```text
Release:   v2.8.0
Cluster:   v2.8.1 (cluster patch, synced 2027-01-16)
```

Each cluster patch carries the whole manifest, so the newest one is enough:
the ones in between are skipped. A cluster patch that is blocked in the
upgrade graph is skipped too, and the next one that is not blocked takes
over. A cluster that already runs a blocked one stays on it. A node release
that is blocked blocks its cluster patches with it: its clusters get none
until the next node release.

Hops come first. When a node release is ahead that the node may take, the
node hops, and no cluster patch of the release it leaves is synced: the sync
of the newer release carries its versions.

### Who syncs it

One node syncs a cluster patch: the sync node. It is the bootstrap node.
When no Node of the cluster is a bootstrap node (the Node of a lost machine
was deleted), it is the first Ready control plane by name. A bootstrap node
that exists and is not Ready is not passed by: the cluster patch waits for
it.

The sync node fetches the manifest from the URL in the upgrade graph, into
`/var/lib/k4all/upgrade/cluster-patch/`. The URL must be `https`. It checks
the file before it applies it: its sha256 is the one in the graph, it is a ReleaseManifest for
that cluster patch, and it does not move kube-vip. A file that fails a
check is not applied. A node that reads only the graph in its image (the
graph cannot be fetched) never syncs a cluster patch: that graph has no
manifest.

### The three modes

| | Timer (`mode: auto`) | Command line | k4all-operator (`mode: managed`) |
|---|---|---|---|
| Who starts it | the timer on the sync node, inside the window | `sudo k4all-upgrade run` on the sync node | you, in the Upgrades page; the operator then asks the sync node |
| What allows it | `autoAllow: patch` is enough: a cluster patch is a patch | your command | the ClusterUpgrade's target and your approvals |
| When it cannot start | it waits and tries again at its next pass in the window | `run` ends with exit code 3 and "the sync cannot start yet; nothing changed" | the ClusterUpgrade waits, with its message |

`k4all-upgrade plan` shows a cluster patch as its own line, after the hops:

```text
v2.8.0 -> v2.8.1  [cluster patch] manifest sync, no reboot
```

On another control plane the line ends with `: node <name> syncs it`. A
worker cannot read the cluster's release and shows its own hops only. When
nothing is ahead, `plan` says `v2.8.0 is already the latest reachable
release; the cluster runs v2.8.1`. When the graph has a cluster patch and
the cluster's release cannot be read (the API does not answer), neither
command says that: `plan` shows `Not yet:   cannot tell whether cluster
patch v2.8.1 is ahead: ...`, and `run` ends with exit code 3.

`run` with no `--to` runs the hops to the newest release, then syncs that
release's newest cluster patch. `run --to v2.8.1` runs the hops to v2.8.0,
if any, then syncs v2.8.1. `run --to v2.8.0` runs hops only. After hops the
sync may have to wait for the other nodes: `sudo k4all-upgrade resume` on
the sync node tries again.

During the sync the Node of the sync node shows `upgrade-phase: SYNC`.
Nothing is cordoned. In managed mode the operator's request is
`upgrade-target: <cluster patch>` on that Node, and the node answers
`upgrade-done: <cluster patch>` once the components have settled.

A prerelease (`v2.8.1-rc.1`) is the rehearsal of a cluster patch. No
cluster takes one by itself: the timer and `run` with no `--to` skip it,
`plan` does not show it, and it is never "the newest". It is synced only
where it is asked for by name: `run --to v2.8.1-rc.1`, or a ClusterUpgrade
whose target is that version. A cluster on a prerelease gets the release
itself (`v2.8.1`) like any other cluster patch, and the next prerelease
only by name. That holds while the upgrade graph still lists the
prerelease the cluster runs: without its entry every cluster patch waits,
also one asked for by name ("the cluster runs v2.8.1-rc.1, a release the
upgrade graph does not list"). So a rehearsal's entry stays in its graph,
blocked or not, until no cluster runs it. A prerelease may be built on a prerelease image
(`v2.8.1-rc.1` on nodes of `v2.8.0-rc.2`): that is how a cluster patch is
rehearsed before the release it follows. A cluster patch that is no
prerelease is never built on one.

### Why a cluster patch waits

A sync starts only when all of this holds. Until then it waits: nothing
changed, nothing is on HOLD, and the next pass tries again. `status` on the
sync node says why:

```text
Cluster:   v2.8.0; cluster patch v2.8.1 waits: node worker-2 reports v2.7.8, every node must run v2.8.0
```

- **Every node runs the image release** and is Ready. One node that is
  behind, off, or has not reported yet holds cluster patches for the whole
  cluster.
- **Nothing else large is in work.** No node is in an upgrade hop that has
  started (also while it only downloads its image) or that is on HOLD, none
  is asked for a hop by the k4all-operator, none is taking new node
  settings, no bridge or network of the Network page is being rolled out or
  waits to be confirmed, and no change of the CNI is in work. A hop that
  only waits before its start (`upgrade-phase: PREFLIGHT`) holds nothing:
  it has changed nothing, and it may itself wait for the sync node.
- **The cluster is healthy enough.** The API server answers, and the
  k4all-operator's readiness check has nothing that blocks (Ceph not
  healthy, say).
- **The k4all-operator applies components.** While a CNI is half removed,
  or two CNIs are present, it leaves every component as it is
  (ReleaseManifest `Ready` False, reason `ComponentsHeld`). A sync would
  never end then. The wait shows the operator's own message.
- **No sync is owed and no plan is open** on the sync node (see HOLD below).
- **The manifest can be fetched** and passes its checks. A redirect that
  leaves https is not followed, and a file larger than 4 MiB is not read.
- **The upgrade graph lists the cluster's release.** A cluster that runs a
  release the graph does not know is left alone.

A bridge or network that was rolled out past a node (the node is not
Ready, or does not report its network) waits for that node, and no timer
ends that wait. The message names the object and the node, and the two ways
out: bring the node back, or remove the Node object of a node that is gone
for good.

When the timer's sync waits, `status` also says when the reason was seen
and what looks again, because the timer looks only inside its window:

```text
Waiting:   cluster patch v2.8.1, seen 2027-01-16 02:00; the timer tries again inside the window, or now: `k4all-upgrade resume`
```

An upgrade hop waits in the same way, in its PREFLIGHT, while a change of
the CNI or a rollout of the node network is in work. A rollout that passed
by the very node of the hop does not hold that hop. A hop that syncs the
ReleaseManifest also waits there while the k4all-operator holds the
components: before the reboot, where nothing has started, and not after
it, where the sync would wait 45 minutes and end in a HOLD.

### A cluster patch sync on HOLD

Once the sync has started, a failure is a HOLD of the sync. Nothing is
rolled back: the node did not change, and the operator does not move
components back. `status` shows the reason and the components that failed,
and the Node shows `upgrade-phase: HOLD`.

```bash
sudo k4all-upgrade resume                 # try again
sudo k4all-upgrade clear-hold --abandon   # or forget the sync
```

When the k4all-operator asks for the cluster patch (managed mode),
`clear-hold --abandon` also takes its request off the Node, as it does for a
hop: the Node shows `upgrade-phase: ABANDONED`, and the sync is not started
again until the operator asks again.

In mode auto the timer does not know about the abandon: at its next pass
inside the window it takes the same cluster patch again, and the same hop
after an abandoned hop. To keep it away, set `mode: manual` in
`/etc/k4all-upgrade.yaml` before the abandon, or wait for a graph that
blocks that release.

`resume` reads the upgrade graph first. When the manifest was already
written, the cluster is on the cluster patch, and `resume` only waits for
its components again. The tool reads the cluster's release to know that: a
sync that stopped right after it wrote the manifest is not taken for one
that never did. When the manifest was not written, and the cluster patch is
blocked now, `resume` drops it and applies nothing.

While a sync is on HOLD, `k4all-upgrade run` with nothing else ahead names
the HOLD and ends with exit code 1, and `plan` shows it. Neither says "the
latest reachable release" over a sync that failed.

A sync that was interrupted goes on by itself, whoever started it: the
session of `run --yes` dropped, the node rebooted, the tool was killed. The
agent finds it within a minute (it holds the node's lock, so nothing else
is working on that sync) and goes on with it; in `mode: auto` the timer
does too. One case waits for you, as a HOLD: the k4all-operator asked for
the sync, nothing was written in the manifest yet, and the operator no
longer asks (a ClusterUpgrade that was cancelled). `resume` goes on with
it, `clear-hold --abandon` forgets it.

A HOLD of a sync does not need you on every cluster. A newer cluster patch
of the same image release takes over by itself, and so does a hop to a
newer node release: the node's history keeps the sync as `superseded`. The
timer also drops a held sync whose cluster patch was blocked before its
manifest was written.

A hop that pauses the k4all-operator on another node while the sync waits
for the components is not a failure. The sync goes on waiting, and that
time does not count toward `componentsTimeoutMinutes`. This wait ends only
when that hop does. The Node of the sync node says so in `upgrade-message`,
and `status` shows it: `cluster patch v2.8.1 is being synced, and waits:
the hop of node worker-2 pauses the k4all-operator, ...`. When that hop is
on HOLD, fix it there.

No sync moves the cluster's release back. `k4all-upgrade sync-manifest`, and
the sync of a hop back into the image release after a `bootc rollback` by
hand, apply nothing when the cluster already runs a newer release: the
cluster keeps its cluster patch.

### Clusters without internet

Nothing more is built for them. The manifest's URL is in the upgrade graph.
Keep your own copy of the graph, with your own URLs for the manifests, and
point `graphUrl` to it in two places: `/etc/k4all-upgrade.yaml` on the
nodes, and `spec.graphUrl` of the ClusterUpgrade for managed mode. Leave
each `manifestSha256` as it is: it still binds the manifest you serve to
the graph. Serve the manifests over `https`. A manifest on plain `http` is
fetched only when `graphUrl` in `/etc/k4all-upgrade.yaml` is plain `http`
too. Component images are not part of this, as today.

## When something goes wrong (HOLD)

If the HOLD says `the node rebooted but is still on` the old release, read
[The session was lost during a hop](#the-session-was-lost-during-a-hop) first.

`k4all-upgrade status` shows the reason. Fix the cause, then:

```bash
sudo k4all-upgrade clear-hold
sudo k4all-upgrade resume
```

`status` also says since when, and in which phase:

```text
HOLD:      another deployment is already staged (quay.io/someone/else:1); remove it before upgrading
Since:     2026-12-19T00:21:10 (PREFLIGHT); the agent looks again every minute while upgrade-target asks for it
```

A HOLD of PREFLIGHT is looked at again (from v2.8.0). The preflight of a
hop refused it before anything started: nothing was downloaded, drained or
changed. So the hop needs no `clear-hold`. Whoever owns the plan runs the
preflight again, and the hop starts once the cause is gone. From v2.8.3 a plan of the
timer or of `run` is first checked on the upgrade graph (see
[Saved plans](#saved-plans)): when its release was blocked or taken back, the plan is
made again or dropped, and the HOLD ends with it. So the timer takes the release that
replaces one which this node can never start. A plan of `run` whose target is blocked
stays on HOLD, because a person chose that target.

- the timer, inside the window, for its own plan;
- the agent, every minute, while the k4all-operator's `upgrade-target`
  still asks for that hop. When the target is gone the plan is closed, and
  another target takes its place. A graph that cannot be fetched for a
  while changes nothing: the plan and its HOLD stay as they are. The agent
  also takes over a plan of the timer or of `run` that is on HOLD in
  PREFLIGHT when an `upgrade-target` arrives, as it takes over one that
  waits: the plan is the operator's from then on, with no entry in the
  history for the one it replaced;
- `sudo k4all-upgrade resume`, for a plan of `run`, and at any time for the
  other two, under the same rules.

When the cause is gone and the preflight then meets a wait (another node
has to go first, a CNI switch is in work), the HOLD ends and the hop waits:
the Node and `status` show what it waits for now, not the old cause. Two
cases keep the HOLD: bootc is busy, so nothing could be checked; and a HOLD
for the drain this node runs itself (a budget that allows no disruption, a
pod with no controller), which the preflight checks after its waits.

Every other HOLD stays until `clear-hold`: a HOLD in a later phase, where
something was done, and a plan that no path reaches any more, which needs
your decision. Before v2.8.0 no HOLD was looked at again: a HOLD of
PREFLIGHT whose cause was gone still stopped the next hop.

To give up the remaining hops instead, run
`sudo k4all-upgrade clear-hold --abandon`. A HOLD after the reboot keeps
the k4all-operator paused (annotation `upgrade-in-progress`). A HOLD before
the reboot leaves the cluster as it was: the operator runs again, and the
hop pauses it once more if it goes on.

A hop abandoned after its reboot leaves the node on the new release. When
that release syncs its ReleaseManifest and the node is the bootstrap node,
the sync has not run (or not to the end), and the next plan would start from
the new release without it. So the node remembers it: `status` shows a
`Sync:` line, `upgrade-message` says it, and `run`, the timer and the agent
start no hop, not even an `upgrade-done` for that release, until the sync is
done:

```bash
sudo k4all-upgrade sync-manifest
```

When the manifest reached the cluster some other way, `sudo k4all-upgrade
clear-hold --sync-done` forgets the sync instead.

While that sync is owed, no cluster patch is synced either. The HOLD of a
cluster patch sync is another thing, with its own rules: see
[A cluster patch sync on HOLD](#a-cluster-patch-sync-on-hold).

### The new release booted before kubeadm was over

A hop runs kubeadm on the old release, before its drain and its reboot. When a person
boots the new release while the hop is on HOLD before that point, for example with
`bootc switch <image> --apply`, the node has the new kubelet and the control plane can
still run the old Kubernetes. From v2.8.3 `resume` does not go on then, whatever image
the node booted with that version: the hop is on HOLD with `the node already runs
<release>, but the hop stopped before its step with kubeadm was over`.

What to do depends on one question: did somebody run `kubeadm upgrade` on this node
since it runs the new release?

**No.** Go back, and let the hop do its work. A control plane still has its pods and
VMs, because the hop drains it only after kubeadm. So drain it first (a worker, and a
node whose hop the k4all-operator asked for, are drained already):

```bash
kubectl drain <node> --ignore-daemonsets --delete-emptydir-data
```

On a single node there is no other node for them: stop the VMs instead. Then, on the
node:

```bash
sudo bootc rollback
sudo systemctl reboot
# once the node is back on the old release:
sudo k4all-upgrade clear-hold
sudo k4all-upgrade resume
```

The hop downloads the image again, runs kubeadm and reboots. What kubeadm did before
the HOLD is not lost: it is in `/etc` of the old release. At the end the hop uncordons a
control plane, and the k4all-operator uncordons a node of its own. A worker that you
drained stays cordoned until you run `kubectl uncordon <node>`.

After the rollback the tool of the old release runs. When that release is older than
v2.8.3, its `resume` does not see that the downloaded image is gone, and the hop can end
in a HOLD right before its reboot. So on such a release start the hop anew, in place of
`clear-hold` and `resume`:

```bash
sudo k4all-upgrade clear-hold --abandon
sudo k4all-upgrade run
```

When the k4all-operator asked for the hop, do not type `run`. After the abandon, retry
the ClusterUpgrade, from a control plane:

```bash
kubectl annotate clusterupgrade k4all k4all.magesgate.com/retry=now --overwrite
```

**Yes, or you do not know.** Do not go back. `/etc` belongs to a release: the old one
has the old static pods, and an older etcd would start on the data of a newer one. The
hop cannot end by itself here, so a person has to look:

1. Did kubeadm end without an error? Its output says so. An upgrade that failed in its
   last steps can already show the new version everywhere else. If it failed, or nobody
   knows, stop here: the control plane needs a repair first. The backup of the hop is in
   `/var/lib/k4all/upgrade/backup/<from>-<to>/`.
2. When the node is a control plane, look at the pods of its own control plane. Do not
   ask `kubectl version`: another control plane can answer it.

   ```bash
   kubectl -n kube-system get pods -l tier=control-plane \
     --field-selector spec.nodeName=<node> \
     -o 'custom-columns=NAME:.metadata.name,IMAGE:.spec.containers[0].image'
   ```

   The images of `kube-apiserver`, `kube-controller-manager` and `kube-scheduler` have
   the version that `kubelet --version` prints on the node. The image of `etcd` is the
   one of a control plane that has done the hop, when there is one. If an image is
   another one, stop here too.
3. `kubectl get nodes` shows the node Ready. Then give the hop up on the node. It starts
   from the new release after that:

   ```bash
   sudo k4all-upgrade clear-hold --abandon
   ```

4. On the bootstrap node, sync the manifest of the new release, which the hop did not do:

   ```bash
   sudo k4all-upgrade sync-manifest
   ```

5. A node that was drained stays cordoned after the abandon. From a control plane:

   ```bash
   kubectl uncordon <node>
   kubectl label node <node> k4all.magesgate.com/draining-
   ```

   When the k4all-operator asked for the hop, retry the ClusterUpgrade instead, as above:
   the operator then uncordons the node.

## Disk space and old images

The OS deployments, the container images, etcd and Rook's mon
(`/var/lib/rook`) share the root filesystem. Two kinds of images live there:

- **the OS images**, in the ostree repository (`/sysroot/ostree`). bootc keeps
  the booted deployment, the one a rollback boots and a staged one, and removes
  older ones by itself;
- **the container images**, in CRI-O's store (`/var/lib/containers`). Every hop
  pulls those of the new components and leaves the old ones. The kubelet removes
  unused ones only when the filesystem is 85 % used. Ceph warns from 70 %
  (`MON_DISK_LOW`), and that warning holds the next ClusterUpgrade
  (`CephNotHealthy`).

From v2.8.0 every node cleans up **once after each hop**.
`k4all-image-prune.timer` starts `k4all-image-prune` every day around noon. It
is idle until a hop has finished on the node (`k4all-upgrade` records it in
`/var/lib/k4all/upgrade/state.json`). Then each daily run is one look at what is
used. After 3 looks on 3 days in a row it makes one pass, and it is idle again
until the next hop has finished. A node that never hops loses no image. A day
without a look (the node was off) and a look that could not tell what is used
start the 3 days again. A hop that finishes during them does too.

The pass removes the images that all 3 looks found unused, and only while the
filesystem is at least 60 % used. With less than that it removes nothing, and
that was the pass. It keeps:

- the image of every container, stopped ones too, and of every pod of the node,
  also a pod that has not started yet;
- the images of the static pods, and the images a release ships in
  `/usr/local/share/k4all-images`: those of the booted OS deployment and of the
  one a rollback boots;
- the images CRI-O pins, and `localhost/` images;
- every `docker.io/library/busybox` image. The k4all-operator starts short-lived
  pods with it on a node (the firewall after a boot, a move of the API address, a
  CNI switch), also when the node reaches no registry. An operator that runs with
  another `--node-runner-image` needs that image pinned, as below.

**Every removal assumes that the image can be pulled again.** Know these cases:

- "Unused" means that none of the 3 looks, one a day, saw a pod or a container
  with the image. A use between two looks is not seen: a Job whose pod is deleted
  as soon as it ends, a workload scaled to zero, a stopped VM's containerDisk.
  Their images can go, and are pulled again at the next use. So is the image of a
  workload that moves to this node later.
- An image you loaded by hand (`podman load`) under a registry's name looks like
  any other. If that registry does not have it, name it `localhost/...`, or pin it
  in CRI-O (`pinned_images` in a file of `/etc/crio/crio.conf.d/`).
- A cluster without a registry in reach should turn the timer off:
  `sudo systemctl disable --now k4all-image-prune.timer`. That stays so after a hop.

It removes nothing while the API does not answer, while the node is not Ready or
is cordoned, and while a hop is past its preflight. When CRI-O cannot read an
image name in a pod (a typo), it says so in a `WARNING` and keeps every image with
the same last name. See what it did, and what a run would do today:

```bash
journalctl -u k4all-image-prune.service
sudo k4all-image-prune --dry-run         # the timer's run
sudo k4all-image-prune --now --dry-run   # everything nothing uses now
```

### Free space now

For example between two hops on the same day, while all workloads run:

```bash
sudo k4all-image-prune --now   # every image nothing uses now, however full the disk is
```

It keeps what the pass keeps, but does not wait for 3 looks. When it cannot tell
what is used it prints `REFUSED` with the reason, on a cordoned node or in a hop on
HOLD past its preflight for example, and exits 1. Then solve that first: uncordon
the node, or finish the hop (see [HOLD](#when-something-goes-wrong-hold)). If the
hop itself needs the space, remove single images that you know with
`sudo crictl rmi <image>`.

Before v2.8.0, so also before the hop into it, use `sudo crictl rmi --prune`
on each node. It removes every image no container has, also one that a pod
still waits to start with, so run it when all pods are Running. `df -h /var`
shows the result.

### A look every day, without a hop

`--always` does not wait for a hop: it looks every day for ever, and removes an
image as soon as 3 looks in a row found it unused, while the filesystem is at
least 60 % used. It helps on a node where other things than hops leave images. It
costs pulls: on a node that is always above 60 %, for its data for example, every
image without a pod at noon goes after 3 days, again and again.

```bash
sudo systemctl edit k4all-image-prune.service
# [Service]
# ExecStart=
# ExecStart=/usr/local/bin/k4all-image-prune --always
```

`--days` and `--used-percent` change the 3 days and the 60 % there, with
`--always` or without it.

## Multi-node clusters

From v2.4.0 a [ClusterUpgrade](#operator-driven-upgrades-from-v240) is the way
to upgrade a cluster with more nodes: the k4all-operator takes the nodes in
order, one at a time, drains each one and uncordons it once it is back. Set
`mode: managed` on every node and start it from the Headlamp plugin. The
bridge, v2.3.0 and v2.4.0 itself come before that operator, so they go node by
node from the command line, as below; later hops can too.

### The bridge, node by node

Move one node at a time: the bootstrap node, then the other control planes,
then the workers, each one Ready again before the next.

- The bridge reboots the node without a drain. Drain it first from a control
  plane, and uncordon it once it is Ready on v2.2.4:

  ```bash
  kubectl drain <node> --ignore-daemonsets --delete-emptydir-data
  # on the node: k4all-bridge.sh --now
  kubectl uncordon <node>
  ```

  Right before the reboot the bridge stops kubelet and the pods left on the
  node (DaemonSets). Each gets its own grace period, from 30 to 300 seconds
  with the script of v2.6.7 or later, and 30 seconds with older copies.
- After the bridge the node has the default policy: `mode: auto`, which runs
  patch hops on its own inside the window (Saturday 02:30), on each node
  apart and in no order. On a cluster with more nodes, right after the
  bridge, on each node:

  ```bash
  printf 'mode: manual\n' | sudo tee /etc/k4all-upgrade.yaml     # hops from the CLI
  printf 'mode: managed\n' | sudo tee /etc/k4all-upgrade.yaml    # from v2.4.0, ClusterUpgrade
  ```

### Hops from the command line

A hop started with `sudo k4all-upgrade run` over SSH must not depend on
that session. From v2.8.0 it does not: when the terminal goes away, the hop
goes on, and its lines go to the journal (`journalctl -t k4all-upgrade`).
`sudo k4all-upgrade status` from a new session shows where it is.

The work of a hop before its reboot is done by the tool of the release the
node leaves (ADR-0004). So for a hop that starts on a release before v2.8.0,
the hop into v2.8.0 included, the old tool runs, and it dies with its
session. There, start the hop as a unit of its own:

```bash
sudo systemd-run --unit k4all-upgrade-run --collect /usr/local/bin/k4all-upgrade run --yes
journalctl -fu k4all-upgrade-run    # Ctrl-C ends the reading, not the hop
```

After the reboot the hop never depends on a session: `k4all-upgrade-resume`
goes on at boot.

#### A hop that was stopped in the middle

A tool that is stopped (its session with an old tool, a kill, a machine out
of memory) writes no HOLD: the hop stays in the phase it was in, and
nothing goes on with it. From v2.8.0 `status` says so:

```text
Upgrade:   target v2.8.1, phase DRAIN
Hop:       v2.8.0 -> v2.8.1 (patch)
Stopped:   the upgrade is not running: no k4all-upgrade works on this hop. `sudo k4all-upgrade resume` continues it
```

It is the last line of `status`, and it says what goes on with the hop:

- **Before the reboot** (the line above): `sudo k4all-upgrade resume`.
- **In the phase REBOOT, when the reboot did not come:** the line adds
  `it REBOOTS the node into v2.8.1. It stops the pods first and does not
  drain again`. That is what `resume` does there, also on a node whose
  kubelet you started again and that you uncordoned. To give the hop up
  instead: `sudo systemctl reboot`, then
  `sudo k4all-upgrade clear-hold --abandon`.
  When the release the node runs cannot be read (the line `Release:` says
  `unknown`), the line says that instead: `resume` cannot tell whether the
  reboot came, and ends in a HOLD with that error. Fix it first.
- **After the reboot:** `Stopped:   no k4all-upgrade works on this hop now.
  The unit k4all-upgrade-resume goes on with it after the reboot: ...`. On
  a healthy hop this line shows for the first moments after the boot, until
  that unit starts: wait for it. Do not run `resume` by hand then: the unit
  would wait for it and give up. If the unit has ended,
  `sudo systemctl start k4all-upgrade-resume` starts it again.

`sudo k4all-upgrade resume` goes on from that phase. The steps before the
reboot are made to be run again:

| The tool stopped | What is left | `resume` |
|---|---|---|
| in PREFLIGHT or BACKUP | Nothing changed | Runs the step again |
| in STAGE, while it downloads | A download that was cut | Downloads the image and goes on |
| in PRE_REBOOT | The k4all-operator is paused. On a release with a new Kubernetes, kubeadm ran or was cut | Runs the step again. A `kubeadm upgrade apply` that ended is not run twice |
| in DRAIN | The node is cordoned, some pods are evicted | Drains again, then reboots |
| in REBOOT, before the reboot came (about a minute, while the pods are stopped) | The kubelet is stopped, pods are stopped, the node is NotReady. The downloaded image is still there | Runs the reboot step again: it stops the pods and **reboots the node** into the new release, with no new drain and no new cordon, and the hop ends as usual. The unit `k4all-upgrade-resume`, started by hand in that state, does the same |
| in REBOOT, and the node was then rebooted by hand | The node runs the old release, healthy. The downloaded image is gone: it was only downloaded, and only the hop's own reboot applies it | A HOLD that says so. `clear-hold && resume` downloads the image again and goes on; `clear-hold --abandon` gives the hop up |
| after the reboot | The node runs the new release | `k4all-upgrade-resume` goes on at boot. If that one was stopped too, `resume` |

The tool knows whether the reboot came from the kernel's boot id, which it
saves with the phase REBOOT, and from the release the node runs: a node on
the new release has rebooted.

**A hop that starts on v2.7.8 or older**, the hop into v2.8.0 included,
runs the old tool before its reboot. That tool does not know whether the
reboot came, and says nothing when it is stopped: see
[The session was lost during a hop](#the-session-was-lost-during-a-hop).
One step of that way out is the new tool's. When the downloaded image was
applied by hand and the node boots v2.8.0 or later with the old tool's
`HOLD: the node rebooted but is still on <old release>` in its state,
`k4all-upgrade-resume` sees at boot that the node runs the new release,
lifts that HOLD, and goes on with the checks after the reboot.
`sudo k4all-upgrade resume` does the same. No other HOLD is lifted.

Upgrade the bootstrap node first, then the other control planes, then the
workers, one at a time. What `k4all-upgrade` refuses, and what is up to you:

- On a control plane, a hop to a newer Kubernetes while the cluster
  (`kubeadm-config`) is older, and any hop while the bootstrap node is
  behind. The bootstrap node is the Node annotated
  `k4all.magesgate.com/node-type: bootstrap`, or else the one named
  `kube-bootstrap-*`. Its `k4all.magesgate.com/release` annotation says which
  release it committed last; `k4all-upgrade` publishes it from v2.2.4 (the
  agent, every minute). A bootstrap node without it (still before the
  bridge) is checked on its kubelet version only, which misses the hops that
  change no Kubernetes.
- On a worker, only a hop to a newer Kubernetes while the apiserver is older.
  A worker's `kubelet.conf` can read no other Node, so the tool cannot see
  where the bootstrap node and the control planes are: moving them first is
  up to you.
- Nothing checks that the nodes go one at a time, nor that the previous node
  is Ready again.

When the bootstrap node is gone for good, the other control planes cannot
take its place on their own: see
[When the bootstrap node is lost](#when-the-bootstrap-node-is-lost).

Every hop reboots the node, so every hop needs a drain. Control planes drain
themselves with the admin kubeconfig and uncordon after the reboot. A worker
(or a control plane without `admin.conf`) has `kubelet.conf`, which may not
evict pods: its hop waits until the node is cordoned. Drain it from a
control plane, with the label that keeps the k4all-operator off it:

```bash
kubectl label node <node> k4all.magesgate.com/draining=true
kubectl drain <node> --ignore-daemonsets --delete-emptydir-data
```

and the hop can start. A worker cannot read the PodDisruptionBudgets: if the
drain does not end, see [Drains that never end](#drains-that-never-end).

A wrong order and a missing drain are not a HOLD: they pass by themselves.
The hop does not start and nothing is downloaded; `k4all-upgrade status`
shows why (`Waiting:`), and so does the Node's `upgrade-message`.

- A hop of `k4all-upgrade run` that cannot start yet leaves no plan behind:
  the command says why and exits with 3; run it again once it can.
- A hop that waits in a plan goes on by itself at the next pass of the timer
  (mode `auto`, inside the window) or of the agent (while `upgrade-target`
  asks for it; if the operator gives the hop up, the plan is closed). For a
  try right now, `sudo k4all-upgrade resume`, under the same rules; a plan of
  `run` goes on only that way.
- At boot `resume` continues only hops past their reboot: a reboot for
  another reason never starts a hop that waits.

A bootstrap node without `admin.conf` cannot tell whether it is alone: it is
not drained, with a warning in the log.

The tool leaves your cordon alone, also after the reboot: once the node is
back, uncordon it and remove the label (the end of the hop reminds you):

```bash
kubectl uncordon <node>
kubectl label node <node> k4all.magesgate.com/draining-
```

#### The session was lost during a hop

This is for a hop that starts on v2.7.8 or older, the hop into v2.8.0
included: the tool of the release the node leaves does the work before the
reboot, and it dies with the SSH session it was typed in. A hop started with
`systemd-run` (see the [TL;DR](#tldr)) goes on without the session.

**1. Is the tool still running?** On the node, without `sudo`:

```bash
pgrep -af 'k4all-upgrade (run|resume)'
```

A line means that it runs: do nothing and look again later. No output means
that nothing runs. Do not look at the units with `systemctl is-active`: they
are `inactive` too while a hop typed in a terminal goes on well. This does not
see a hop that the timer or the k4all-operator started; those need no
session.

**2. Where did it stop?**

```bash
sudo k4all-upgrade status
sudo bootc status --json | jq .status.staged    # null: no downloaded image waits
```

A healthy hop also shows `phase REBOOT` for a while, so do step 1 first. A
staged image is an object with the new release (`"version"`) and
`"downloadOnly": true`. The node can still show Ready for about a minute after
the tool stopped.

| `status` shows | The staged image | Do this |
|---|---|---|
| a phase before REBOOT (`STAGE`, `PRE_REBOOT`...), no HOLD | any | A below |
| `phase REBOOT`, no HOLD, and the node is NotReady, or it soon will be | not `null` | B below |
| `HOLD: the node rebooted but is still on <old release>` | not `null`: the node did **not** reboot, the message is wrong | B below |
| the same HOLD, or `phase REBOOT` on the old release | `null`: the node was rebooted by hand, and that dropped the image | C below |

**A. Go on.** As a unit, so that this session does not matter either:

```bash
sudo systemd-run --unit k4all-upgrade-run --collect /usr/local/bin/k4all-upgrade resume
journalctl -fu k4all-upgrade-run
```

A download that was going on did not stop: bootc runs it in a unit of its own,
and `resume` waits for it.

**B. Do the reboot that the tool did not reach.** The kubelet is stopped, the
containers still run, and the new image is ready. Do not run `resume` here, and
do not use `systemctl reboot`: it drops the image.

```bash
sudo bootc upgrade --from-downloaded --apply
```

It prints `Staged deployment will now be applied on reboot`, and the node
reboots at once into the new release. `k4all-upgrade-resume` then ends the hop.
Follow it with `journalctl -fu k4all-upgrade-resume`, up to `upgrade finished:`
and the release. If `status` still shows the HOLD after the boot:

```bash
sudo k4all-upgrade clear-hold    # "cannot read Node ...: connection refused" does no harm here
sudo k4all-upgrade resume
```

With this command the shutdown stops the pods, not the tool, so they do not
get the order and the times of a normal hop. The tool's own reboot step also
resets the kubelet's CPU state when it must, and this command does not. That
matters only for a hop that changes Kubernetes, on a node with
[dedicated CPUs](#dedicated-cpus-for-vms). The hop from v2.7.8 to v2.8.0
does not change Kubernetes.

**C. Start the hop again.** The node is healthy on the old release:

```bash
sudo k4all-upgrade clear-hold --abandon
sudo k4all-upgrade plan          # offers the hop again
kubectl get nodes                # on a control plane
```

If the node shows `SchedulingDisabled`, the hop had drained it. Undo that
first, on a control plane:

```bash
kubectl uncordon <node>
kubectl label node <node> k4all.magesgate.com/draining-
```

Then start the hop as a unit, as in the [TL;DR](#tldr). The second download is
short: most of the image is still on the disk.

### Drains that never end

A PodDisruptionBudget that allows no disruption (`disruptionsAllowed: 0`)
although all its pods are healthy refuses every eviction of its pods, so the
drain of their node never ends. The usual case is the primary of a
single-instance CloudNativePG cluster: CNPG gives it the budget
`<cluster>-primary` with `minAvailable: 1`, healthy at 1/1 and never
disruptable. A Deployment of one replica with `minAvailable: 1` does the same.
With more instances the primary budget is the same, but CNPG switches the
primary over to a replica when its node is cordoned, and the drain ends.

From v2.6.6 the drivers of a hop check this before they drain, and name each
budget and pod. Pods of DaemonSets, terminating or not running pods, and
budgets whose pods are on other nodes do not count; nor do budgets short of
healthy pods (their pods are starting: the drain waits for them), nor a CNPG
primary with a ready replica on another node.

- `k4all-upgrade` on a node that drains itself stops in HOLD in the
  preflight, before anything is downloaded:
  `the drain of <node> would never end: PDB <namespace>/<name> allows no
  disruption of pod <namespace>/<pod> ...`. Nothing was changed.
- A [ClusterUpgrade](#operator-driven-upgrades-from-v240) does not cordon
  the node, and its status message names the budget until it allows a
  disruption.
- A worker's `k4all-upgrade` cannot read the budgets (from v2.7.2 it shows
  the k4all-operator's verdict, below); look for them before its drain:
  `kubectl get pdb -A` (a `0` under ALLOWED DISRUPTIONS) and
  `kubectl get pods -A -o wide --field-selector spec.nodeName=<node>`.

A single-node cluster is not drained, and is not checked.

**The k4all-operator's verdict (from v2.7.2).** From k4all-operator v0.7.0
the operator checks each node for more than budgets: VMs that cannot move,
Ceph not healthy (which holds every node), budgets with too little room for
the node's pods. It writes its verdict on each Node, in the annotation
`k4all.magesgate.com/drain-readiness`, at each of its checks: at most 30
minutes apart while a release is available or an upgrade runs. From v2.7.2
`k4all-upgrade` reads it for a hop it drives itself on a cluster of more
than one node. It runs no rules of its own, so its built-in check above
stays, as the fallback.

The tool uses the verdict when it is fresh: at most 35 minutes old (the
operator's 30, plus 5 for that period and for clock skew), and for the hop's
release or a later release of the plan. Otherwise the built-in check
decides alone:

- stale (older, or for another release): the log says
  `the k4all-operator's readiness check of <node> is from <at> (for
  <release>): too old, using the built-in check`, or `for another release
  than this plan's`;
- missing (an operator older than v0.7.0, or none): as in v2.7.1;
- unreadable (not JSON, a format version other than 1, a field of the wrong
  type): a WARNING in the log quotes its first 200 characters.

What a fresh verdict changes:

- On a node that drains itself, findings that block stop the hop in HOLD in
  the preflight, before anything is downloaded:
  `the k4all-operator holds the drain of <node>: 1 thing stops it (checked
  <at>, for <release>): <finding>. Nothing was changed. Approve a fix in the
  k4all addon (Upgrades) and run the upgrade as a ClusterUpgrade, or fix it
  by hand (see ...)`. It ends with what to run after a fix by hand (below).
  With none, the built-in check runs too: it is live and cheap.
- A worker that waits for its drain says the verdict first in `Waiting:`:
  `Node <node>: the k4all-operator found 1 thing that stops its drain
  (checked <at>): <finding>. Fix it (the k4all addon, Upgrades), then drain
  this node from a control plane.`
- A hop of a ClusterUpgrade does not read it: the operator checked before
  its cordon. A single node is not drained and never holds.

A verdict is as old as the operator's last check. After a fix by hand, ask
for a new check before `clear-hold` and `resume`, or the old verdict holds
the hop again until the next one (the HOLD says so):

```bash
kubectl annotate clusterupgrade k4all k4all.magesgate.com/check-readiness=now --overwrite
sudo k4all-upgrade clear-hold && sudo k4all-upgrade resume
```

`k4all-upgrade status` and `k4all-upgrade plan` (after the hops) show the
verdict on a node with a kubeconfig. On a single node it says what stops at
the reboot:

```text
Readiness: 1 blocks, 12 disrupts (k4all-operator, checked 2026-11-24T01:12:25Z, for v2.8.0)
           CNPGSingleInstance db/app-pg: single-instance CloudNativePG primary app-pg-1: PDB app-pg-primary allows no disruption
```

Up to 3 findings follow, the ones that block first. A stale verdict has
`(stale)` after its time. Without one the line is `Readiness: no check yet; the
k4all-operator makes one before it upgrades this node, and k4all-upgrade run uses
its own` (before v2.8.3 `Readiness: not reported by the k4all-operator`); an
unreadable one is `Readiness: unreadable annotation`, with why. A cluster patch
drains nothing, so from v2.8.3 `plan` shows for it only a check that was made for
that patch, and only on the node that syncs it. `status --json` has it under `readiness`: the
verdict's fields and `state` (`fresh`, `stale`, `missing`, `malformed`, or
`unknown` when the Node cannot be read).

From v2.7.3, outside a plan, `status` reads a verdict for the release the
node runs, or for an older one, as up to date, not stale (k4all#191). From
v2.8.3 a control plane does the same after a cluster patch, for the release the
cluster runs, when every node is Ready and on this node's release, and none is
in an upgrade. The
k4all-operator checks the newest release it can reach, every 30 minutes
while there is one. After the last hop it has nothing newer to check, so
its last verdict stays, for a release that is not ahead of the node, and
ages:

```text
Readiness: up to date: the k4all-operator's last check (2026-11-24T01:12:25Z) was for v2.8.0, the release this node runs
```

Its findings are not shown: they were about a hop already done. For an
older release the line ends `older than the release this node runs
(v2.8.0)`. `status --json` keeps the verdict's `state` and adds
`"upToDate": true`. Only a verdict for a release ahead of the node can be
`(stale)`, when it is old, and `plan` on the latest reachable release says
so and shows no verdict.

A verdict for no release reads as up to date too, outside a plan. Its
`release` is empty, or missing: the k4all-operator checked when it knew
of no release ahead, a check asked by hand (`check-readiness`, or the
addon's Check again) after the last hop (k4all-operator#112):

```text
Readiness: up to date: the k4all-operator's last check (2026-11-24T01:12:25Z) was for no release, none was ahead
```

`status --json` adds `"upToDate": true` to it as well. Such a verdict is
about no hop, so it is never fresh: a hop's preflight leaves it out and
runs the built-in checks, as for a stale one. Within a plan `status` and
`plan` show it as stale, like any verdict for a release outside the plan,
and its line ends `(stale), for no release)`.

What runs before a reboot is the
tool of the release the node leaves
([ADR-0004](adr/0004-one-upgrade-tool-in-every-release.md)): hops that start
from v2.7.2 read the verdict, and the hop into v2.7.2 runs the built-in
check of v2.7.1.

k4all does not change a database's safety settings: whether it may be down
while its node reboots is your call. For a single-instance CloudNativePG
cluster, either let CNPG drop its budget for the hop:

```bash
kubectl -n <namespace> patch clusters.postgresql.cnpg.io <cluster> --type merge \
  -p '{"spec":{"enablePDB":false}}'
# ... the hop ...
kubectl -n <namespace> patch clusters.postgresql.cnpg.io <cluster> --type merge \
  -p '{"spec":{"enablePDB":true}}'
```

or use its maintenance window, which with `reusePVC: true` keeps the
instance on its volume (a TopoLVM volume is local: the pod waits for its
node to come back):

```bash
kubectl -n <namespace> patch clusters.postgresql.cnpg.io <cluster> --type merge \
  -p '{"spec":{"nodeMaintenanceWindow":{"inProgress":true,"reusePVC":true}}}'
# ... the hop ...
kubectl -n <namespace> patch clusters.postgresql.cnpg.io <cluster> --type merge \
  -p '{"spec":{"nodeMaintenanceWindow":{"inProgress":false}}}'
```

The database is down until the node is back. To keep it up instead, give
the cluster a replica on another node (`instances: 2`) before the hop. Then
`sudo k4all-upgrade clear-hold && sudo k4all-upgrade resume` on the node, or
wait for the ClusterUpgrade to go on by itself.

**The fixes the k4all-operator may apply (from v2.7.2).** In a
ClusterUpgrade the operator can make the change above for you, with your
approval, and put it back once the node is done: `cnpg-disable-pdb` and
`cnpg-maintenance-window` are the two patches above, and `cnpg-add-replica`
the second instance. See [Before you upgrade](#before-you-upgrade-from-v272).

### Pods that declare no controller

A pod that no controller owns makes `kubectl drain` refuse the whole drain
(`cannot delete Pods that declare no controller (use --force to
override)`), unless you add `--force`, which deletes it. Nothing recreates
it. Examples are a pod of `kubectl run` and a `kubectl debug node/<node>`
pod left running. Up to v2.6.6:

- a ClusterUpgrade (k4all-operator v0.5.0 to v0.5.7) evicted it, and so
  deleted it, without a word;
- `k4all-upgrade` on a node that drains itself found out at DRAIN. That
  comes after STAGE and PRE_REBOOT, so the node was already cordoned, its
  image staged, and `kubeadm upgrade` already run on a hop that changes
  Kubernetes.

From v2.6.7 (k4all-operator v0.5.8,
[#99](https://github.com/gpillon/k4all/issues/99)) the drivers name such
pods before anything changes, and a hop waits instead of deleting them.
Finished pods, static pods' mirrors, DaemonSet pods and terminating pods do
not count.

- `k4all-upgrade` on a node that drains itself stops in HOLD in the
  preflight: `the drain of <node> would refuse the pods that declare no
  controller: <namespace>/<pod> ...`. Nothing was changed.
- A worker that waits for its drain names them first in `Waiting:`.
- A ClusterUpgrade does not cordon the node while it runs one, and its
  status message names them. A pod without a controller on a node already
  being drained is not evicted either: the drain waits for it until its
  timeout.

This is a change: a ClusterUpgrade that used to delete such a pod now waits
for you. Delete the pods (`kubectl delete pod -n <namespace> <pod>`), or
recreate them under a controller (a Deployment, a Job) first. Then run
`sudo k4all-upgrade clear-hold && sudo k4all-upgrade resume` on the node, or
let the ClusterUpgrade go on by itself. A single-node cluster is not drained:
kubelet starts such a pod again after the reboot. The CLI check helps the
hops that start from v2.6.7 or later
([ADR-0004](adr/0004-one-upgrade-tool-in-every-release.md)).

### VMs on a single node

A single node is not drained, so its VMs run until the reboot. From v2.6.7
each virt-launcher pod then gets its own grace period: the VMI's
`terminationGracePeriodSeconds` (KubeVirt's default is 30) plus 30 seconds,
at most `podStopMaxSeconds`. The preflight warns about the pods that ask for
more, for example a Windows VM with 3600 seconds. A hop that starts from
v2.6.6 or older gives every pod 30 seconds. On those releases, stop the VMs
with a slow shutdown yourself before the hop: `virtctl stop <vm>`, and
`virtctl start <vm>` after it. You can also set `mode: manual` and stop them
before `k4all-upgrade run`.

### Two control planes

etcd keeps a quorum only with more than half of its members. With two control
planes, etcd has two members and needs both: every reboot of a control plane
(the bridge, each hop, a `kubeadm upgrade node`) takes etcd, and so the API,
down until that node is back, also through the VIP. In the lab that was 35 to
80 seconds per reboot. Workloads keep running, but nothing can change them
meanwhile. Use one control plane or three.

### When the bootstrap node is lost

The bootstrap node is the control plane that created the cluster. In an
upgrade it has jobs that no other node does: it goes first, it runs `kubeadm
upgrade apply`, and it runs the manifest sync at the end of its hop. This
section is for a cluster with three or more control planes whose bootstrap
node is gone for good: a dead machine, a lost disk. A node that is only off
comes back: wait for it.

It assumes that the API endpoint still answers: a VIP (kube-vip), or a custom
endpoint that reaches the other control planes. When the lost node held the
VIP, the API is away for 16 to 21 seconds, until another control plane takes
it. When the endpoint is the bootstrap node's own name
(`apiEndPointUseHostName`, [networking.md](networking.md)), every kubeconfig
names the lost node, and this section does not cover it.

What keeps working: etcd has two of its three members and keeps its quorum,
so the API and the workloads go on. Every control plane can make a join
command, so nodes can still join. The script is not in sudo's path, so give
the full path. Without sudo it cannot read `admin.conf`: it shows an error and
prints a join command all the same. Do not use that one.

```bash
sudo /var/opt/k4all/bin/generate_join.sh control
```

Every control plane takes its own etcd snapshot in a hop.

For about 6 minutes after the loss, the pods of the lost node still show
`Running`. Then they start on other nodes. The k4all-operator can be one of
them, and so can TopoLVM's controller, CoreDNS and cert-manager.

What stops, and when:

| When | What happens |
|---|---|
| While the lost Node object exists | A ClusterUpgrade stands still with `waiting for <node> to be Ready`. When the k4all-operator ran on the lost node, it first shows `Idle` with no message for about 6 minutes, until the operator runs on another node. A hop from the command line waits 5 minutes (`apiserverReadyTimeoutMinutes`) and stops with `nodes not Ready: <node>`. Without a dedicated ingress IP, the ingress IP stays the lost node's address, where nothing answers |
| After the Node is deleted, a hop that keeps the Kubernetes version | The hop goes through on every node, and **no node runs the manifest sync**. The nodes run the new release and the cluster keeps the old components and the old operator. Nothing warns: the tool writes `no bootstrap Node found` in its log, and a ClusterUpgrade ends Succeeded |
| After the Node is deleted, a hop that changes Kubernetes | Every control plane waits with `the cluster is at <version>; run the upgrade on the bootstrap node first`, and every worker with `the apiserver is at <version>; upgrade the control plane to <version> first`. Nothing changes on any node |
| After the Node is deleted, without a dedicated ingress IP | The ingress IP moves to the first control plane by name. The ingress domain `<ip>.nip.io` changes with it, and so do the names of k4all's own routes. Your own Ingresses keep the old `<ip>.nip.io` name, where nothing answers: change them by hand |

The way out is to make another control plane the bootstrap node, by hand.

**1. Delete the Node and its etcd member.** From a control plane:

```bash
kubectl get nodes -o custom-columns='NODE:.metadata.name,TYPE:.metadata.annotations.k4all\.magesgate\.com/node-type'
kubectl delete node <lost-node>
kubectl -n kube-system get pods -l component=etcd
kubectl -n kube-system exec <etcd-pod> -- etcdctl \
  --cacert /etc/kubernetes/pki/etcd/ca.crt --cert /etc/kubernetes/pki/etcd/peer.crt \
  --key /etc/kubernetes/pki/etcd/peer.key member list
kubectl -n kube-system exec <etcd-pod> -- etcdctl \
  --cacert /etc/kubernetes/pki/etcd/ca.crt --cert /etc/kubernetes/pki/etcd/peer.crt \
  --key /etc/kubernetes/pki/etcd/peer.key member remove <member-id>
```

The first command shows which Node has the type `bootstrap`. In the first
minutes after the loss, `kubectl delete node` prints `deleted` and then waits
for about 5 minutes: the Node has the finalizer `topolvm.io/node`, and
TopoLVM's controller has to start on another node first. Do not interrupt it.

`<etcd-pod>` is the etcd pod of a control plane that runs; `<member-id>` is
the first column of the lost node's line in `member list`. After it,
`kubectl get nodes` no longer lists the lost node, and `member list` shows one
line for each control plane that is left, all `started`. Remove the member
also when no upgrade is near: with one member dead, etcd cannot lose another.

Two control planes have no member to spare. When one of them reboots, etcd has
no quorum and the API is away: 50 to 56 seconds for each control plane in a
hop. Join a third control plane soon.

A machine that comes back after this step must not start as it is: its etcd
member is gone. Install it again and join it as a new control plane.

**2. Choose the control plane that takes over.** Without a dedicated ingress
IP, the ingress IP follows the bootstrap node. Within half a minute after
step 1 it is on the first control plane by name: take that node, and it does
not move again.

```bash
kubectl get clusterconfig k4all-cluster-config -o jsonpath='{.status.ingress.ip}{"\n"}'
kubectl get nodes -o wide
```

**3. Write the node type.** On the chosen node:

```bash
cat /etc/node-type                     # control
ls /opt/k4all/k8s-setup-init.done      # must exist
echo bootstrap | sudo tee /etc/node-type
```

The file `k8s-setup-init.done` is what keeps the bootstrap node's first-boot
step, `kubeadm init`, from ever running on this node. Every control plane
that joined has it; if it is missing, stop here.

`k4all-upgrade` reads the file each time it runs, so the node goes first and
runs `kubeadm upgrade apply` and the manifest sync from now on. Within about a
minute the node says so in the cluster, and the operator's upgrade order and
the ingress IP follow that annotation:

```bash
kubectl get node <node> -o jsonpath='{.metadata.annotations.k4all\.magesgate\.com/node-type}{"\n"}'   # bootstrap
```

Change nothing else. The node keeps its name `kube-control-…`, which is
harmless. Do not enable the bootstrap node's units by hand:
`fck8s-operator-deploy.service` would apply this node's own
`/etc/k4all-config.yaml` as the ClusterConfig. A k4all backup carries the
node type, so a backup of this node taken before the change still restores it
as a control plane.

**4. If a hop went through without its sync.** Compare the cluster's release
with the nodes':

```bash
kubectl get releasemanifest k4all -o jsonpath='{.spec.osImage.imageTag}{"\n"}'
kubectl get nodes -o custom-columns='NODE:.metadata.name,RELEASE:.metadata.annotations.k4all\.magesgate\.com/release'
```

When every node reports one release and the first command prints an older
one, the manifest sync of that release did not run (every 2.7 release syncs
its manifest). Run it on a control plane that runs that release, the new
bootstrap node or another one:

```bash
sudo k4all-upgrade sync-manifest
```

It applies the ReleaseManifest of the release the node runs: the operator
first, then every component, and it waits for them. So do not run it on a
node that is behind the others. When it ends, the first command prints the
nodes' release.

**5. The next hop** starts on the new bootstrap node, as on any cluster: see
[Hops from the command line](#hops-from-the-command-line), or start a
ClusterUpgrade.

### kube-vip on HA clusters

On HA clusters with kube-vip, `/etc/kubernetes/manifests/kube-vip.yaml` belongs
to the host: `setup-k8s-ph3.sh` writes it. Up to v2.2.3 the ReleaseManifest
also lists kube-vip as a component the k4all-operator manages, and operators
v0.1.x to v0.4.x apply it by writing that file with the image alone: no
`manager` argument, no settings. kube-vip exits and the API VIP is gone. They
do it whenever they apply the component: with `version: "latest"` at every
new kube-vip release, and at the latest at the first manifest sync (v2.4.0).

The bridge sets kube-vip to `management: Unmanaged` on the bootstrap node, and
every operator leaves an Unmanaged component alone; from v2.4.0 the release
manifest says the same. On a cluster that has not taken the bridge yet, do it
now, on the bootstrap node:

```bash
sudo kubectl --kubeconfig /etc/kubernetes/admin.conf patch releasemanifest k4all \
  --type merge -p '{"spec":{"components":{"kube-vip":{"management":"Unmanaged"}}}}'
```

If the VIP is already gone, `admin.conf` (which points at the VIP) does not
answer: add `--server https://<bootstrap node IP>:6443`. Then look at the
manifest:

```bash
sudo grep -c manager /etc/kubernetes/manifests/kube-vip.yaml
```

`0` means the operator rewrote it, and the bridge stops on such a node
while the VIP does not answer. Write the file again: kubelet starts kube-vip
as soon as it changes. Below is an **example**, what
`k4all-upgrade kube-vip-manifest` prints for a bootstrap node (from v2.4.0;
on v2.2.4 and v2.3.0 add `--version <tag>`, see below).
Fill in `ADDRESS` (`spec.cluster.ha.apiControlEndpoint` in
`/etc/k4all-config.yaml`), `INTERFACE` (`spec.cluster.ha.interface`; for
`auto` the device of the default route, `ip route show default`:
`ovs-bridge` on a node with the OVS bridge) and `VERSION` (the tag of the
image in the rewritten file). On a control plane other than the bootstrap
node the kubeconfig is `/etc/kubernetes/admin.conf`.

```yaml
apiVersion: v1
kind: Pod
metadata:
  name: kube-vip
  namespace: kube-system
spec:
  containers:
  - name: kube-vip
    image: ghcr.io/kube-vip/kube-vip:VERSION
    imagePullPolicy: IfNotPresent
    args:
    - manager
    env:
    - name: vip_arp
      value: 'true'
    - name: port
      value: '6443'
    - name: vip_nodename
      valueFrom:
        fieldRef:
          fieldPath: spec.nodeName
    - name: vip_interface
      value: INTERFACE
    - name: vip_subnet
      value: '32'
    - name: dns_mode
      value: first
    - name: cp_enable
      value: 'true'
    - name: cp_namespace
      value: kube-system
    - name: svc_enable
      value: 'true'
    - name: lb_class_only
      value: 'true'
    - name: svc_leasename
      value: plndr-svcs-lock
    - name: vip_leaderelection
      value: 'true'
    - name: vip_leasename
      value: plndr-cp-lock
    - name: vip_leaseduration
      value: '15'
    - name: vip_renewdeadline
      value: '10'
    - name: vip_retryperiod
      value: '2'
    - name: address
      value: ADDRESS
    - name: prometheus_server
      value: :2112
    resources: {}
    securityContext:
      capabilities:
        add:
        - NET_ADMIN
        - NET_RAW
        drop:
        - ALL
    volumeMounts:
    - mountPath: /etc/kubernetes/admin.conf
      name: kubeconfig
  hostAliases:
  - hostnames:
    - kubernetes
    ip: 127.0.0.1
  hostNetwork: true
  volumes:
  - name: kubeconfig
    hostPath:
      path: /etc/kubernetes/super-admin.conf
```

One generator writes kube-vip's static pod on every control plane of a
cluster with `spec.cluster.ha.type: kubevip`:
`sudo k4all-upgrade kube-vip-manifest` prints it, `--write` writes it when it
differs. It reads the HA settings from the ClusterConfig when the API answers,
else from `/etc/k4all-config.yaml`, and the kube-vip version from
`/etc/k4all-release.yaml`, else from the image's release manifest. A control
plane that joins gets the cluster's HA settings in that file (`--save-ha`,
from v2.7.7): the installer asks for them on the bootstrap node only. On a
node that joined before, `sudo k4all-upgrade kube-vip-manifest --write
--save-ha` does the same. On v2.7.7 and v2.7.8 this wrote nothing on a node
installed from an ISO: it logged "its spec.cluster.ha is not as k4all writes
it", because the installer writes that file with every key in quotes. From
v2.8.0 it reads such a file, and a control plane whose file still says
`ha.type: none` gets the settings at its next hop, after the reboot. The
generator ships with `k4all-upgrade` from v2.2.4, but the release manifests
of v2.2.4 and v2.3.0 say kube-vip `latest`: there it writes nothing and says
so (`upgrade-message` during a hop), until v2.4.0 pins kube-vip. `--version
<tag>` gives it a version by hand; a new bootstrap node of v2.2.4 or v2.3.0
looks up the newest kube-vip release at install, as before, and passes it
that way. The
kubeconfig it mounts must exist: `super-admin.conf` on the bootstrap node,
else `admin.conf`; `admin.conf` on the other control planes. Without them,
or without a valid version, it writes nothing, says why and exits with 2
(`--before-init`, for the bootstrap node before `kubeadm init`, mounts the
`super-admin.conf` that init is about to write). It runs:

- on the bootstrap node at install (`setup-k8s-ph3.sh`, with
  `--before-init`: a failure stops the install), and on a control plane
  right after a join that worked (`join_cluster.sh`; `kubeadm join` wants
  the manifest directory empty);
- after the reboot of each hop, before the health checks that go through the
  VIP, and once more after them (a control plane that joined has
  `ha.type: none` in its own `/etc/k4all-config.yaml`).

What it writes:

- a manifest with the image alone is replaced, a missing one written;
- an existing k4all manifest keeps its settings and gets `cp_enable`,
  `svc_enable` and `lb_class_only`, the kube-vip version of the release
  (never an older one), the kubeconfig of the node (`super-admin.conf` on the
  bootstrap node, `admin.conf` on the others), and with `interface: auto` the
  device of today's default route;
- a `kube-vip.yaml` that cannot be read is left as it is: the hop goes on and
  says so in `upgrade-message`;
- the old file goes to `/var/lib/k4all/upgrade/backup/`.

kube-vip holds the API VIP and the LoadBalancer Services of class
`kube-vip.io/kube-vip-class` (`lb_class_only`); MetalLB takes the Services
without a class, so no address has two announcers.

### The API address fixed on the bootstrap node's bridge

On a cluster with kube-vip whose bootstrap node has a static address, that
node also holds the API address as a fixed address of its bridge
(`features.ovsBridge`). While the node is up and its API server is not (a
restart, an upgrade, a fault), the API address answers only part of the time,
even though the other control planes work. In one measure on v2.7.8 the API
server of that node was stopped for 60 seconds, and the API address did not
answer for 35 of them. After the hop to v2.8.0 this is limited to some seconds
at each boot of that node. From k4all-operator v0.8.0 a new install does not
get this fixed address. An upgrade does not remove it.

Nodes that got their address by DHCP do not have it. To see it, on the
bootstrap node:

```bash
nmcli -g ipv4.addresses con show ovs-bridge-if
```

Two addresses, the node's and the API address: the node has it. The policy
`ovs-bridge-<bootstrap node>` then has the API address in its list too.

To remove it, on a control plane, best before the upgrade to v2.8.0. Put in the
name of the bootstrap node (once) and the API address (twice):

```bash
P=ovs-bridge-<bootstrap node>
i=$(kubectl get nncp $P -o json | jq '[.spec.desiredState.interfaces|to_entries[]|select(.value.name=="ovs-bridge" and .value.type=="ovs-interface")|.key][0]')
j=$(kubectl get nncp $P -o json | jq --arg v <API address> --argjson i "$i" '[.spec.desiredState.interfaces[$i].ipv4.address|to_entries[]|select(.value.ip==$v)|.key][0]')
kubectl patch nncp $P --type=json -p '[{"op":"test","path":"/spec/desiredState/interfaces/'$i'/ipv4/address/'$j'/ip","value":"<API address>"},{"op":"remove","path":"/spec/desiredState/interfaces/'$i'/ipv4/address/'$j'"}]'
```

The patch first tests that the item it removes is the API address. If it is
not, the patch fails and changes nothing. Then look with `nmcli` again: one
address. If the bootstrap node holds the API address at that moment, the
address is away for a few seconds (1 to 3 in lab runs). The change stays after a restart of the
operator and after a reboot.

### keepalived: not supported from v2.8.0

From v2.8.0 k4all has no keepalived: `spec.cluster.ha.type` is `none` or
`kubevip`. A cluster whose API address keepalived holds moves it to kube-vip
before its hop into v2.8.0:
<https://github.com/gpillon/k4all/wiki/Keepalived-to-kube-vip> has the steps.
They can be done on any 2.7 release.

From v2.7.8 the preflight of a hop into v2.8.0 or a later release looks for
keepalived, and the hop does not start while the node finds it:

| Where | Read by |
|---|---|
| `spec.cluster.ha.type: keepalived` in the ClusterConfig | the bootstrap node and the control planes (it needs `admin.conf`) |
| the same key in the node's own `/etc/k4all-config.yaml` | every node |
| the `keepalived` unit, enabled or active (`systemctl is-enabled keepalived`, `systemctl is-active keepalived`) | every node |

`/etc/keepalived/keepalived.conf` is not read: the package ships one on every
node. Hops inside 2.7 are never stopped.

This is not a HOLD, and it needs no `clear-hold`. Nothing is downloaded and
nothing on the node changes. The reason, with what was found and the link, is
in `k4all-upgrade status` (`Waiting:`) and in the Node's `upgrade-message`
(`waiting: …`), next to `upgrade-phase: PREFLIGHT`. The node looks again at
every try, as for a hop that waits for another node (see
[Hops from the command line](#hops-from-the-command-line)): `k4all-upgrade run`
says why and exits with 3, the timer tries again inside the window, the agent
every minute. Once the ClusterConfig and the node's file no longer say
`keepalived` and the unit is disabled and stopped, the hop starts by itself.

- In a ClusterUpgrade the bootstrap node goes first, and the operator has
  cordoned and drained it before its agent looks. It waits in PREFLIGHT, still
  cordoned, and no other node starts. The Upgrades page says that the node is
  upgrading (`PREFLIGHT`); the reason is on the Node, and on its page in
  Headlamp. Once the API address is on kube-vip the upgrade goes on.
- A worker cannot read the ClusterConfig, and keepalived never ran on it: a
  worker whose own file does not say `keepalived` is not stopped by itself.
  The bootstrap node and the control planes are, and they go first: a
  ClusterUpgrade stops at the bootstrap node, and by hand you move them
  before the workers, as always.

What v2.8.0 does with what is left of keepalived:

- **The package is not in the image.** `/etc/keepalived/keepalived.conf` stays
  on a node where the install changed it (bootc keeps the changed files of
  `/etc`), and goes with the package where nobody did. Nothing reads it: you
  can delete it. A `keepalived.service` still enabled in `/etc/systemd/system`
  points at a unit that is gone: systemd skips it, and nothing holds the API
  address on that node but kube-vip.
- **A new install refuses it.** The installer does not offer keepalived, a
  kickstart with `--ha=keepalived` or `cluster.ha.type: keepalived` stops with
  a kickstart error, and a node whose `/etc/k4all-config.yaml` says it stops
  at its first boot, before `kubeadm init`, and says why at the login prompt
  (the log: `journalctl -u fck8s-k8s-setup-ph3`). A file that gets it after
  that step is refused by the one that creates the ClusterConfig
  (`fck8s-operator-deploy`).
- **A backup of a cluster with keepalived is not restored.** When the node
  config in the backup says `ha.type: keepalived`, the installer does not
  offer its restore, and the first boot restores nothing, makes no new
  cluster and says why at the login prompt. If the backup on this node is the
  only copy, first copy it to another place. Then restore it with the
  k4all v2.7.8 ISO, move the API address to kube-vip there and make a new
  backup. A `keepalived.conf` in the backup does not count: a cluster moved to
  kube-vip restores as usual, without that file. To install a new cluster
  instead, delete the archive in `/var/opt/k4all/restore` and reboot.

### The backup during the installation (from v2.8.3)

The installer copies the backups of all disks into its memory, the newest first,
because their disk may be formatted. Its page offers a restore only for a
backup that it could copy whole. For another one it says why not, for example
that there is not enough free memory. When the chosen backup cannot be copied to
the new system at the end, the installer says so and asks whether to go on. The
copy in memory may then be the only one, and it is gone when the machine
restarts: the message says where it is, so that you can save it before you
answer. The node has to be installed again to restore it.

Before v2.8.3 the installer said nothing in these cases, and the node was set up
as a new one ([#427](https://github.com/gpillon/k4all/issues/427)). Keep a copy
of the backup on another machine or on a USB stick before you install a node
again.

### A restore that fails (from v2.8.0)

A restore that fails for any reason stops the first boot: the bootstrap node
does not make a new cluster, and a control plane or a worker does not join by
itself. The reason and what to do are at the console's login prompt, at SSH
logins and in `k4all-upgrade status` (`Install:   STOPPED: …`); the log is
`journalctl -u fck8s-restore`.

- If the backup on this node is the only copy, first copy it to another place: a
  new installation clears the disk. The message names the file.
- The restore runs again at every boot until it succeeds. Fix the cause and
  reboot, or install the node again.
- Delete the archive and reboot only when the message says "Nothing was
  restored", as for a refused backup. The node then restores the next backup
  that it finds, and is a new install when there is none. After a
  restore that stopped halfway the node has the backup's config, hostname and
  certificates. Before v2.8.3 it would make a new cluster with them when the
  archive is gone.
- From v2.8.3 the node waits after a stop: it takes no role, no proxy and no
  firewall settings from the installer, and the setup does not reboot it. Fix the
  cause, or put a good copy in the place of the file, and reboot: the restore
  then starts from the beginning. Before v2.8.3 the firewall, proxy and role
  settings of the installer could stay on the node
  ([#431](https://github.com/gpillon/k4all/issues/431)): there, install the node
  again with a good copy of the backup.
- From v2.8.3 a node with a part of a backup on it does not become a new node when
  the archive is gone: the first boot stops again and says so. A node that is
  already set up goes on as it is.
- Automatic updates do not know that the first boot is stopped. A node that waits
  longer can take one, and reboot, in the upgrade window
  ([#451](https://github.com/gpillon/k4all/issues/451)).
- A backup of k4all 1.x does not bring back the settings of
  `/etc/k4all-config.json`, such as the firewall, the proxy and the features.
  Choose them in the installer as they were
  ([#452](https://github.com/gpillon/k4all/issues/452)).
- From v2.8.3 a restored node keeps the `/etc/k8s-config.yaml` of its backup, with
  the cluster's networks and the names in `certSANs`. Before v2.8.3 it got the
  template of a new node
  ([#432](https://github.com/gpillon/k4all/issues/432)). To repair such a node,
  take the file from the backup:
  `tar -xzf BACKUP -O ./config/k8s-config.yaml`. Compare it with the one on the
  node first, and keep a copy of that one. A file in the format `v1beta3` (k4all
  up to 1.7) is converted: the old one stays as `/etc/k8s-config.yaml.v1beta3.bak`.
- From v2.8.3, a file with a backup's name (`k4all-backup-*.tar.gz`) that is
  cut, damaged or no k4all backup stops the first boot too. Before v2.8.3 the
  node was set up as a new one, and the only sign was the line "No backup
  archive found" in the log. That could happen with a good backup too
  ([#423](https://github.com/gpillon/k4all/issues/423)).
- The node looks for a backup in `/var/opt/k4all/restore`, where the installer
  puts the one you chose, and then in `/var/opt/k4all/backups`. The first
  folder with such a file decides, and in it the last path by name: of one
  node's backups next to each other the newest. When that file is not good, the
  node takes no other one by itself, also not from the next folder. It does not
  look on USB drives and data partitions: choose a backup that is there in the
  installer, under **K4All Storage & Backup**. `k4all-backup.sh` still names both
  as places where the node finds it by itself; do not count on that
  ([#429](https://github.com/gpillon/k4all/issues/429)).

**Before the hop into v2.8.0**, look for a node that was set up although its
restore failed, which releases before v2.8.0 allowed. Its restore still runs,
and fails, at every boot:

```bash
systemctl is-failed fck8s-restore
```

Where a node in the cluster says `failed`, tell it that there is nothing to
restore:

```bash
touch /opt/k4all/restore.done
```

Otherwise, from v2.8.0, the units that need the restore fail with it at every
boot; on the bootstrap node the one that refreshes the dashboard's routes is
among them. From v2.8.3 the role dispatcher is too: the node then keeps the
scripts of the older image. Do not only move the archive out of `/var/opt/k4all/restore`: the
next boot would then restore the newest of the node's own backups in
`/var/opt/k4all/backups`, over the running node.

### The operator is not set up (from v2.8.0)

The last step of the bootstrap node's first boot, `fck8s-operator-deploy`,
installs the k4all-operator and creates the ClusterConfig and the
ReleaseManifest from the node's files. When it fails, for example because the
API server refuses a value of `/etc/k4all-config.yaml`, the node has a cluster
in which nothing is installed. The reason, in the API server's words, is at
the login prompt, at SSH logins and in `k4all-upgrade status`. Fix the cause
and run `systemctl restart fck8s-operator-deploy`; a reboot tries again too.

The steps before it say the same way that they do not go on:

- `kubeadm init` (`fck8s-k8s-setup-init`) failed. It is tried again every 30
  seconds, at most ten times in ten minutes, and at every boot. A try that stopped halfway leaves
  files that the next one refuses; the message has the command to start over.
- No node is Ready and schedulable after 10 minutes
  (`fck8s-node-ready-and-schedulable`). The step waits on, and the first boot
  goes on by itself.
- The automatic join of a worker or a control plane failed
  (`fck8s-auto-join`). It is tried again by itself, except on a control plane
  whose join stopped halfway (below). This join exists only where
  `/etc/k4all-config.json` carries `autoJoin` (k4all 1.x installs). On a 2.x
  install the join is run with `join_cluster.sh`, by hand or by the tool that
  installs the node.

A message goes away when its step succeeds.

#### A join that fails before it changes anything

`join_cluster.sh` says so, with what to do, on a control plane and on a
worker. A usual cause is a join command that has expired: a control plane's
after 2 hours, a worker's after a day. With an expired token kubeadm waits
five minutes without a word after `[preflight] Running pre-flight checks`,
then fails. Make a new command on a control plane, with
`sudo /var/opt/k4all/bin/generate_join.sh control` (or `worker`), and use it on
the node as below. That join changed nothing on the node, so it does not need to
be installed again.

#### The join code is a secret

It has the join token (valid for a day) and, for a control plane, the key to the
cluster's certificates (valid for 2 hours). `sudo` writes each command line to the
journal of the node, and a journal can end in a log server or in a bug report.

- From v2.8.3, run `sudo /var/opt/k4all/bin/join_cluster.sh` without an argument
  and paste the code, on one line, when it asks. A program gives it on standard
  input. `sudo` then writes nothing of the code to the journal.
- Before v2.8.3, and when the code is an argument, the journal of the new node has
  it. When others can read that journal and no join is under way, delete the
  tokens on a control plane: `sudo kubeadm token list`, then for each one
  `sudo kubeadm token delete <its first six characters>`. The key of the
  certificates stops working after 2 hours by itself; to end it at once, delete the
  Secret: `kubectl -n kube-system delete secret kubeadm-certs`.
- The automatic join of a k4all 1.x install (`autoJoin`) still leaves the code in
  the journal, also in v2.8.3: not in the text of the lines, but in their field
  `_CMDLINE`, which `journalctl -o json` shows.

#### A control plane whose join stopped halfway

`kubeadm join` of a control plane first checks, then writes certificates and
manifests on the node, then adds the node to the cluster's etcd. A join that
fails in the checks (the endpoint, an expired token) changed nothing and is
tried again. One that fails later is not: kubeadm refuses to start on what is
left, and the node may have an etcd member that does not run. While such a
member votes, a cluster that went from one control plane to two has no quorum
without it. The node says so at the login prompt, also after a reboot.

**First look whether the node is joined after all.** On a control plane that
works, run `kubectl get nodes`. If the node is `Ready` with the role
`control-plane`, do not reset it. k4all checks the same at each boot, on the
node's own API server, and then takes the message away; it cannot while that
API server does not answer. On the node:

```bash
sudo rm -f /opt/k4all/control-join.state
sudo k4all-upgrade kube-vip-manifest --write --save-ha
sudo reboot
```

The second command is what a plain `kubeadm join` leaves out and
`join_cluster.sh` does: in a cluster with kube-vip this node then holds the
API address too. It changes nothing in a cluster without kube-vip. A plain
`kubeadm join` also leaves the node's control-plane taint, which k4all removes
(`kubectl taint nodes <name> node-role.kubernetes.io/control-plane:NoSchedule-`),
and no kubeconfig for `root` and `core`.

If it is not joined, clean up in this order: `kubeadm reset` removes the etcd member only when it
can read the node's data from the cluster, and it wipes the node's etcd data
in any case.

**1. Remove the etcd member**, from a control plane that works:

```bash
kubectl -n kube-system get pods -l component=etcd -o wide
kubectl -n kube-system exec <etcd-pod> -- etcdctl \
  --cacert /etc/kubernetes/pki/etcd/ca.crt --cert /etc/kubernetes/pki/etcd/peer.crt \
  --key /etc/kubernetes/pki/etcd/peer.key member list
kubectl -n kube-system exec <etcd-pod> -- etcdctl \
  --cacert /etc/kubernetes/pki/etcd/ca.crt --cert /etc/kubernetes/pki/etcd/peer.crt \
  --key /etc/kubernetes/pki/etcd/peer.key member remove <member-id>
```

`<etcd-pod>` is the etcd pod of a control plane that works. The member of the
node that failed is the line with that node's address; it may have no name
(`unstarted`). No such line: there is nothing to remove. When the API does not
answer, etcd has lost its quorum: start the failed node again, with its kubelet
and its etcd, before anything else, and do not reset it.

**2. Clean the node that failed:** `sudo kubeadm reset --force`.

**3. Join again.** On the control plane that works, `kubectl delete node
<name>` if the node is listed. It can print `deleted` and then wait for about
5 minutes: the Node has the finalizer `topolvm.io/node`, and TopoLVM's
controller has to run to take it off. When it ran on the node that failed, it
has to start on another node first. Do not interrupt the command. Go on only
when `kubectl get nodes` no longer lists the node: a join while the old Node is
still being deleted was never tried. Then make a new join command, with
`sudo /var/opt/k4all/bin/generate_join.sh control`. Without `sudo` it shows an
error and still prints a code: do not use that one. On the node, run
`sudo /var/opt/k4all/bin/join_cluster.sh` and paste the code (before v2.8.3 the
code is its argument).

## Operator-driven upgrades (from v2.4.0)

From v2.4.0 the k4all-operator can upgrade the whole cluster: set the target
release on the `ClusterUpgrade` named `k4all` (or in the Headlamp plugin). The
operator walks the hops one at a time, and for each hop one node at a time:
the bootstrap node, then the other control planes, then the workers. For each
node it cordons and drains it, then asks it for the hop through annotations on
the Node. Set `mode: managed` on these nodes, so that they never start a hop on
their own.

On each node `k4all-upgrade-agent.timer` runs `k4all-upgrade agent` every
minute and after boot (from v2.2.4; until an operator writes
`upgrade-target`, it only publishes `release` and `node-type`, and from
v2.7.2 `x86-64-level` on x86_64 nodes). The agent reads the node's own Node object, with
`/etc/kubernetes/admin.conf` on control planes and
`/etc/kubernetes/kubelet.conf` on workers. The Node name is the kubelet's
(the `system:node:<name>` client certificate).

| Annotation (`k4all.magesgate.com/…`) | Written by | Meaning |
|---|---|---|
| `upgrade-target` | operator | release of the hop this node must run now |
| `upgrade-cordoned` | operator | the operator cordoned the node; it uncordons it once the node is past the reboot (SYNC or COMMIT), or after the hop |
| `draining` (a label, from v2.6.6) | operator, node | `true` from the cordon to the uncordon (or the end of the hop): the operator's own pod prefers the other nodes |
| `release` | node | release the node runs: the last committed hop |
| `node-type` | node | `bootstrap`, `control` or `worker` (from `/etc/node-type`) |
| `upgrade-phase` | node | phase of the hop in progress (`PREFLIGHT` … `COMMIT`), `HOLD` or `ABANDONED`; absent when idle |
| `upgrade-message` | node | the reason for `HOLD` or `ABANDONED` |
| `upgrade-reason` | node | next to `HOLD`: `TargetRejected` (the target is not a legal hop) or `RollbackRebooted` (the node rolled back); absent for any other HOLD |
| `upgrade-done` | node | the target, once its hop is committed; removed when the operator removes `upgrade-target` |
| `upgrade-in-progress` | node | the pause gate, as before |
| `drain-readiness` (from v2.7.2) | operator | the operator's readiness verdict for this node: JSON, at most 2 KiB, `{"v":1,"at":…,"release":…,"blocks":N,"disrupts":N,"first":[…]}`, with up to 3 findings, those that block first. A check writes it when the verdict changes or the value is more than 10 minutes old, and checks run at most 30 minutes apart while a release is available or an upgrade runs. `k4all-upgrade` reads it (see [Drains that never end](#drains-that-never-end)) and never writes it |
| `x86-64-level` (from v2.7.2) | node | x86_64 nodes only: the CPU's x86-64 level, `v1` to `v4`: the highest one glibc's loader reports supported (`/lib64/ld-linux-x86-64.so.2 --help`), else what the flags of `/proc/cpuinfo` add up to; found once per boot (`/run/k4all/x86-64-level`). The operator picks the cephcsi build for CPUs below x86-64-v3 from it (#121). Absent on aarch64, on nodes that run an older release, and when the node cannot tell |

When `upgrade-target` names a newer release, the agent runs that hop in any
mode, outside the window, and also when it is a minor. The node is not drained
again, and on workers the admin kubeconfig is not needed. The k4all-operator
is not scaled down either: it knows the pause gate. On the bootstrap node the
component sync and its wait happen before the commit, so before
`upgrade-done`. When the target is the release the node already runs,
`upgrade-done` is written at once.

The agent accepts only one legal hop: the release that `k4all-upgrade plan`
would visit next. A target that is older, skips a minor or the latest patch of
the stream, is blocked, or is not in the graph puts the node in `HOLD` with the
reason in `upgrade-message` and `upgrade-reason: TargetRejected`, and nothing
starts. A corrected target is picked up at the next minute.

A HOLD during the hop works as described above: after `clear-hold` and
`resume`, the operator goes on by itself. `clear-hold --abandon` also removes
`upgrade-target` and writes `upgrade-phase: ABANDONED`. The node then does not
retry on its own: retry from the operator. After a hop abandoned in SYNC on
the bootstrap node, the retry is refused (`TargetRejected`) until
`sync-manifest` has run on that node (see the HOLD section).

To see what a node reports:

```bash
kubectl get node <name> -o jsonpath='{.metadata.annotations}'
sudo journalctl -u k4all-upgrade-agent -u k4all-upgrade-resume
```

### Cilium with one control plane: before the hop into v2.7.2

On a cluster with Cilium, one control plane and one or more workers, give
Cilium the API server's endpoint before the hop into v2.7.2, whether a
ClusterUpgrade or `k4all-upgrade run` drives it. With kube-proxy
replacement on (k4all's default with Cilium) and no endpoint of their own,
the workers' Cilium agents lose the `kubernetes` Service whenever the only
API server restarts, and never find it again. Before the bootstrap node's
reboot the hop runs v2.7.1's tool and k4all-operator v0.6.1 (ADR-0004), so
nothing in v2.7.2 can heal it there. The hop can then hold in PRE_REBOOT:
`kubeadm upgrade apply` fails its preflight (`Job upgrade-health-check-…
did not complete in 1m0s`), because the Job's pod runs on a worker that
cannot reach the API server.

On the bootstrap node, as root, before the hop:

```bash
# The API server's endpoint: kubeadm's controlPlaneEndpoint, else the server in admin.conf
EP=$(kubectl -n kube-system get configmap kubeadm-config -o jsonpath='{.data.ClusterConfiguration}' \
     | sed -n 's/^controlPlaneEndpoint: *//p' | tr -d "\"'")
[ -n "$EP" ] || EP=$(sed -n 's#^ *server: *https://##p' /etc/kubernetes/admin.conf | head -n 1)
HOST=${EP%:*}; PORT=${EP##*:}; [ "$HOST" != "$EP" ] || PORT=6443
HOST=${HOST#[}; HOST=${HOST%]}
echo "API server: $HOST, port $PORT"
for w in ds/cilium ds/cilium-envoy deploy/cilium-operator; do
  kubectl -n kube-system get "$w" >/dev/null 2>&1 || continue   # cilium-envoy only where it runs
  kubectl -n kube-system set env "$w" KUBERNETES_SERVICE_HOST="$HOST" KUBERNETES_SERVICE_PORT="$PORT"
  kubectl -n kube-system rollout status "$w" --timeout=10m
done
```

- `kubectl set env` changes every container of the pod template, the init
  containers too, and the Cilium pods roll once. Where the values are set
  already, it changes nothing.
- The values stay right through the hop: k4all-operator v0.7.0 sets the
  same through the chart (`k8sServiceHost` and `k8sServicePort`,
  k4all-operator#91), and after the bootstrap node's reboot `k4all-upgrade`
  sets them where they are missing (#172). Nothing to undo. At the sync the
  Cilium agents roll twice (the chart takes the values over, then Cilium
  1.20.5), cilium-envoy and cilium-operator once.
- **If the hop already holds** there (the workers' agents log `Kubernetes
  service is not ready`, their pods crash-loop): run the same commands, then
  `sudo k4all-upgrade clear-hold && sudo k4all-upgrade resume` on the
  bootstrap node. They work while the Service is down, because the kubelet
  does not use it. Rebooting the workers also brings the Service back.
- A single node, and a cluster with more than one control plane, do not
  need it.

### kubelet's CRI endpoint: the hop into v2.7.2

kubeadm 1.36 keeps the node's CRI socket in
`/var/lib/kubelet/instance-config.yaml`, and patches it into
`/var/lib/kubelet/config.yaml` each time it writes that file: `kubeadm
upgrade apply`, `kubeadm upgrade node`, and the node-settings rollout's
`kubeadm upgrade node phase kubelet-config`. On a node without the file, a
node restored from 1.x for example, kubeadm makes it from
`--container-runtime-endpoint` in `/var/lib/kubelet/kubeadm-flags.env`.
Where that names none, it writes `containerRuntimeEndpoint: ""` into both
files. At its next start kubelet then looks for containerd's socket
(`validate CRI v1 runtime API for endpoint
"unix:///run/containerd/containerd.sock"`) and fails in a loop, while CRI-O
runs: no static pod starts, and on a single node the API server is down.
The first v2.7.2 build had this bug on such nodes, and was withdrawn
([#185](https://github.com/gpillon/k4all/issues/185)). Nodes installed or
joined from a v2.6.0 or later ISO have the file.

- **After the reboot.** From v2.7.2, `k4all-upgrade resume --boot` checks
  the endpoint first, at every boot of every node that has taken a hop
  (`k4all-upgrade-resume.service` runs wherever
  `/var/lib/k4all/upgrade/state.json` exists), whatever state the hop is in.
  When kubelet has none (neither in `config.yaml` nor as
  `--container-runtime-endpoint` in `kubeadm-flags.env`,
  `/etc/sysconfig/kubelet` or a drop-in of `kubelet.service`) and CRI-O's
  socket `/run/crio/crio.sock` exists, it writes
  `unix:///var/run/crio/crio.sock` into `config.yaml`, and into
  `instance-config.yaml` when that has no endpoint, then restarts kubelet.
  It copies each file it changes next to it first, as
  `<file>.before-cri-fix-<time>`. The journal of `k4all-upgrade-resume`
  says `kubelet CRI endpoint repaired: …`, or a `WARNING: kubelet CRI
  endpoint …` line when it could not; the boot's resume goes on either way.
  kubelet's own journal shows one failed start at that boot, just before the
  repair: that is the failure it repairs.
  This runs after the reboot, so the hop into v2.7.2 already has it
  (ADR-0004).
- **Before kubeadm.** From the tool of v2.7.2 (the hops that start from
  v2.7.2, and the node-settings rollout), `k4all-upgrade` writes
  `instance-config.yaml` where kubeadm would write an empty one: the file is
  missing and `kubeadm-flags.env` names no endpoint (where it names one,
  kubeadm moves it into the file itself), or the file's endpoint is empty.
  It writes the endpoint kubelet runs with, else CRI-O's socket, and logs
  `kubelet CRI endpoint: wrote /var/lib/kubelet/instance-config.yaml with …
  before kubeadm (…)`.
- **On v2.7.0 and v2.7.1.** Their tool has neither step, and cannot
  change. A node-settings rollout there runs `kubeadm upgrade node phase
  kubelet-config` and restarts kubelet, so on a node without the file it
  leaves kubelet without its runtime until someone repairs it. Before a hop
  or a change of `spec.nodes`, write the file on each node, as root (it
  changes nothing where the file names the socket, and needs no restart):

  ```bash
  f=/var/lib/kubelet/instance-config.yaml
  grep -qs '^containerRuntimeEndpoint: *"\?unix://' "$f" \
    || printf 'containerRuntimeEndpoint: "unix:///var/run/crio/crio.sock"\n' > "$f"
  ```

- **By hand,** on a node that hit it with the first v2.7.2 build, with a node-settings
  rollout on v2.7.0 or v2.7.1, or after a kubeadm run of your own: as root on the node,

  ```bash
  cp -p /var/lib/kubelet/config.yaml /var/lib/kubelet/config.yaml.before-cri-fix
  cp -p /var/lib/kubelet/instance-config.yaml /var/lib/kubelet/instance-config.yaml.before-cri-fix
  sed -i 's#^containerRuntimeEndpoint: ""$#containerRuntimeEndpoint: unix:///var/run/crio/crio.sock#' /var/lib/kubelet/config.yaml
  printf 'containerRuntimeEndpoint: "unix:///var/run/crio/crio.sock"\n' > /var/lib/kubelet/instance-config.yaml
  systemctl restart kubelet
  ```

  The API server comes back within a minute, and a hop waiting after its
  reboot goes on by itself. A node left like this for
  `postBootTimeoutMinutes` was rolled back, with its old kubelet config, and
  holds (`rolled back to … after a failed reboot`); its
  `instance-config.yaml` keeps the empty endpoint, so write it with the
  `printf` line before the node hops again.

### The node that runs the operator (from v2.7.0)

From k4all-operator v0.6.0 (k4all v2.7.0) the node that runs the operator's
pod goes last among the nodes of its type. The bootstrap node still goes
first, and the workers still go after the control planes. Its drain never
counts the operator's own pod. Once every other pod has left the node, the
operator evicts its own pod, and only then asks for the hop (#97). The next
pod of its Deployment, the next leader, starts on another node: the
`draining` label keeps it off this one. It waits for the old pod to go, then
asks for the hop and drives the rest of the upgrade. Before v0.6.0 the leader
went down with that node's reboot, and nothing drove the upgrade until the
node was back.

The operator evicts itself once per drain. It does so only when another node
is Ready and schedulable, and never a pod put back on the node after the
drain started. A single node is not drained, so nothing changes there.

The node-settings rollout (see [Node settings](#node-settings-from-v270)) and a ClusterUpgrade never change two
nodes at once. A ClusterUpgrade cordons no node while a node is in its
node-settings step, and a node-settings step does not start during a
ClusterUpgrade.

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
node-settings rollout (below). A hop that `k4all-upgrade` drives itself
reads the operator's verdict but applies no fix (see
[Drains that never end](#drains-that-never-end)).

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
[Node settings](#node-settings-from-v270)).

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
`podStopMaxSeconds` (see [VMs on a single node](#vms-on-a-single-node)); a
clean stop first stays the safe way for a VM that needs longer. A
single-instance CloudNativePG on a single node needs nothing.

### The node-settings rollout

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
| `DrainBlocked` | a budget that allows no disruption, or a pod that declares no controller, keeps a node's drain from ending (the message names them; see [Drains that never end](#drains-that-never-end) and [Pods that declare no controller](#pods-that-declare-no-controller)) |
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

## Things to know

- The ReleaseManifest sync keeps `custom` and `management: Unmanaged` from the
  cluster. Any other change you made to the ReleaseManifest by hand is
  overwritten by the release.
- Every k4all release pins its k4all-operator version. A cluster gets a new
  operator only through the ReleaseManifest sync of a k4all release, never
  because a newer operator was published.
- `update-node.sh` still exists and now calls `k4all-upgrade`.
- `bootc status` waits for bootc's lock, and a download holds it for
  minutes: a hop's STAGE, or a `bootc switch` or `bootc upgrade` run by hand.
  From v2.7.2 `k4all-upgrade` never waits on it for long:
  - the agent, `k4all-upgrade status` and the preflight give it 30 seconds,
    then say `bootc busy (download in progress)`. The preflight waits (not
    yet, no HOLD) and the agent tries again at its next pass;
  - the hop's own steps give it 300 seconds. When it does not answer in
    PRE_REBOOT, kubeadm comes from dl.k8s.io and kubeadm pulls the
    control-plane images;
  - `k4all-bridge.sh` gives it 300 seconds (`K4ALL_BOOTC_STATUS_TIMEOUT`) and
    stops without changing anything.
- From v2.6.4 every node pins the kubelet's `--node-ip` in
  `/etc/sysconfig/kubelet` (`KUBELET_EXTRA_ARGS`), from
  `k4all-node-ip.service` at every boot. A `--node-ip` you or a restore set
  (in that file or in `/var/lib/kubelet/kubeadm-flags.env`) stays; the one
  k4all wrote (`/var/lib/k4all/kubelet-node-ip`) follows the node when its
  address changes.
- From v2.6.4 (k4all-operator v0.5.3) Cilium gets, from the ClusterConfig:
  `devices: [ovs-bridge, ...]` with `forceDeviceDetection: true` when the OVS
  bridge is on (Cilium 1.20 skips the OVS bridge in its device detection, and
  without it an agent that starts on such a node stops with "unable to
  determine direct routing device"), `socketLB.hostNamespaceOnly: true` with
  KubeVirt (VMs on the pod network reach ClusterIPs, DNS included), and
  `cni.exclusive: false` with Multus (`features.ovsCni`). The operator does not
  restart the agents: during the v2.6.4 hop the bootstrap names ovs-bridge in
  `cilium-config` after its reboot, restarts its own agent, and after the sync
  restarts its agent and Multus again; the other nodes read the configuration
  when they reboot into the release.
- A cluster whose Cilium is `Unmanaged` (one restored from 1.x) gets none of
  this. Cilium 1.19 still detects ovs-bridge by itself; for VMs on the pod
  network it needs `socketLB.hostNamespaceOnly`, and with Multus
  `cni.exclusive=false`. Set them by hand, then restart the agents once:

  ```bash
  helm -n kube-system upgrade cilium oci://quay.io/cilium/charts/cilium \
    --version "$(helm -n kube-system get metadata cilium | awk '/^VERSION:/ {print $2}')" \
    --reuse-values --set socketLB.hostNamespaceOnly=true --set cni.exclusive=false
  kubectl -n kube-system rollout restart ds/cilium
  ```

  (`cni.exclusive=false` only where Multus runs; on Cilium 1.20 with the OVS
  bridge add `--set devices='{ovs-bridge}' --set forceDeviceDetection=true`.)
- From v2.7.1 (k4all-operator v0.6.1) such a cluster can hand Cilium to k4all
  with `spec.components.cilium.management: Managed`, without losing the
  values set by hand (#114):
  - First set what k4all has a setting for in the ClusterConfig
    (`networking.cni.cilium.l2announcements: true` for L2 announcements).
    Carry every other value of `helm get values cilium -n kube-system` you
    keep under `spec.componentOverrides.cilium.values`. Leave out
    `k8sServiceHost` and `k8sServicePort`. Without kube-proxy, k4all sets them
    from kubeadm's `controlPlaneEndpoint`, otherwise from the API server's
    advertise address. If it finds neither, Cilium is not applied and the
    message says so.
  - While k4all's values would drop or change any of the release's values,
    the release keeps running untouched. The component is Failed with `not
    taking over: revision N of the Helm release cilium was written by Helm,
    not by k4all-operator, …` and the list of those values, and the
    ReleaseManifest has the condition `ValuesDropRefused`.
  - Carry the listed values, or accept the drop of exactly revision N with
    `kubectl annotate releasemanifest k4all
    k4all.magesgate.com/allow-values-drop=cilium=N`. The chart defaults
    `routingMode: tunnel`, `tunnelProtocol: vxlan` and `k8sClientRateLimit`
    10/20 can be dropped. Never drop `l2announcements.enabled` while
    Services use L2-announced IPs: the agents stop announcing them at their
    next restart.
  - The agents read the new `cilium-config` when they start. Restart
    cilium-operator and then the agents once, with the command of the next
    point, so a missing value shows now and not at the next reboot.
  - The same hold applies to every Helm component whose release was last
    written outside k4all-operator.
  - From v2.7.2 (k4all-operator v0.7.0) the message names the ClusterConfig
    field of each value that has one, for example `l2announcements.enabled
    (the ClusterConfig's networking.cni.cilium.l2announcements)`.
- From v2.7.2 (k4all-operator v0.7.0) a Cilium value that changes through
  k4all says when the agents still run the configuration from before. k4all
  rewrites `cilium-config` and restarts no agent; each agent reads it when
  it starts. Until every agent has restarted, the component stays Installed,
  with the message `waiting: N of M Cilium agents run the configuration from
  before <time>; …` and the command that restarts them, and `cilium-config`
  gets the Event `CiliumConfigChanged`. The command restarts cilium-operator
  first, waits for one pod of it, then the agents (k4all-operator#97). Use this form,
  also where an operator before v0.8.0 prints another one:

  ```bash
  kubectl -n kube-system delete pods -l io.cilium/app=operator --timeout=2m && \
    kubectl -n kube-system wait --for=condition=Available deploy/cilium-operator --timeout=5m && \
    kubectl -n kube-system rollout restart ds/cilium && \
    kubectl -n kube-system rollout status ds/cilium --timeout=30m
  ```

  The second command waits for at least one pod of cilium-operator, not for
  all: on a cluster of one node, one of its two pods is always Pending.

  The older form restarts cilium-operator with `rollout restart` and waits
  with `rollout status`. On a cluster of one node that rollout never ends,
  because the old pod is never stopped. After ten minutes the command stops
  with `error: deployment "cilium-operator" exceeded its progress deadline`,
  and nothing has restarted: not cilium-operator, not the agents, not Multus.
  If you ran it, run the command above: it is also the repair, and it clears
  the Pending pods that the older form left.
  Where `features.ovsCni` was turned on since the agents started, restart
  Multus after them:

  ```bash
  kubectl -n kube-system rollout restart ds/kube-multus-ds && \
    kubectl -n kube-system rollout status ds/kube-multus-ds --timeout=10m
  ```

  Restarting only the agents is not enough after a setting cilium-operator
  reads too (`gatewayAPI`, for one): they wait for CRDs the old operator
  never registered (`Unable to find all Cilium CRDs necessary`) and
  crash-loop until it restarts. The message goes once the agents run the new
  configuration. It does not hold a hop.
  When all that changed is the bridges of the Network page among Cilium's
  devices, there is no message and nothing to run: k4all restarts the agent
  of a node itself, before a bridge takes the node's address.
- A cluster restored from 1.x keeps its 1.x Headlamp, `Unmanaged` like the
  other components found at the restore, so Headlamp has no k4all section.
  Headlamp keeps no state of its own, so handing it to k4all is safe:

  ```bash
  kubectl patch releasemanifest k4all --type merge \
    -p '{"spec":{"components":{"headlamp":{"management":"Managed"}}}}'
  ```

  The operator upgrades the same Helm release in place, with the k4all
  plugin. NodePort 32323 and the 1.x Secret `headlamp/admin-user` stay, and
  it adds the Secret `headlamp/headlamp-admin-token`. If the component turns
  Failed with `not taking over: …` (`ValuesDropRefused`), carry or accept
  the listed values as for Cilium above.
- From v2.7.2 the login message of a control plane comes from
  `k4all-login-info`. `k4all-login-info.service` rewrites the `K4ALL HELPER`
  block of `/root/.bash_profile` into a call of that script at every boot,
  and the block is written only when it differs. It shows the token of
  `headlamp/headlamp-admin-token`, else of the 1.x `headlamp/admin-user`,
  else how to get one (`kubectl -n headlamp create token headlamp-admin`).
- From v2.6.4 KubeVirt's operator and infra (virt-api, virt-controller,
  virt-exportproxy) prefer control planes instead of requiring them. Before,
  the drain of a cluster's only control plane never ended with KubeVirt on:
  their PodDisruptionBudgets (minAvailable 1) let nothing move. The hop that
  brings v2.6.4 drains with the old placement, so on such a cluster apply it
  first, on the control plane:

  ```bash
  kubectl -n kubevirt patch deployment virt-operator --type strategic -p \
    '{"spec":{"template":{"spec":{"affinity":{"nodeAffinity":{"requiredDuringSchedulingIgnoredDuringExecution":null,"preferredDuringSchedulingIgnoredDuringExecution":[{"weight":100,"preference":{"matchExpressions":[{"key":"node-role.kubernetes.io/control-plane","operator":"Exists"}]}}]}}}}}}'
  kubectl -n kubevirt patch kubevirt kubevirt --type merge -p \
    '{"spec":{"infra":{"nodePlacement":{"affinity":{"nodeAffinity":{"preferredDuringSchedulingIgnoredDuringExecution":[{"weight":100,"preference":{"matchExpressions":[{"key":"node-role.kubernetes.io/control-plane","operator":"Exists"}]}}]}}}}}}'
  ```

- A v2.6.x cluster with Cilium (Managed) and the OVS bridge whose agents
  already stop after a reboot (nodes NotReady) cannot start the hop (the
  preflight wants every node Ready). Name ovs-bridge first, on a control
  plane:

  ```bash
  kubectl -n kube-system patch configmap cilium-config --type merge \
    -p '{"data":{"devices":"ovs-bridge","force-device-detection":"true"}}'
  kubectl -n kube-system delete pod -l k8s-app=cilium
  ```
- From v2.6.5 (k4all-operator v0.5.4) the KubeVirt CR's `useEmulation`
  follows `features.virt.emulation`. `auto` (the default) decides from the
  nodes where virt-handler runs: `false` once a node offers KVM
  (`devices.kubevirt.io/kvm` allocatable) for 30 seconds, `true` once no node
  has offered KVM for 10 minutes. `"true"` and `"false"` apply at once. A
  manual edit of `useEmulation` in the KubeVirt CR is reverted at the next
  reconcile: change `features.virt.emulation` in the ClusterConfig instead.
  Up to v2.6.4 `auto` always turned emulation on, because the operator looked
  for `/dev/kvm` in its own pod. Running VMs keep running as they are; VMs
  started or restarted after the change use KVM, so they run only on nodes
  with KVM. To run VMs on the nodes without KVM too (software emulation), set
  `features.virt.emulation: "true"`.
- On a cluster with no KVM node, emulation turns on 10 minutes after
  virt-handler starts. A VM started in those minutes stays Pending on
  `devices.kubevirt.io/kvm` until it is restarted.
- From v2.6.5 TopoLVM's `topolvm-node` waits for lvmd's socket (init
  container `wait-for-lvmd`) instead of crash-looping on a node that joins or
  boots. The v2.6.5 manifest sync re-applies TopoLVM with the same chart:
  `topolvm-node` restarts once on every node, one node at a time; lvmd does
  not restart. A `componentOverrides.topolvm` that sets
  `node.lvmdEmbedded: true` must also set `node.initContainers: []`.
- From v2.6.5 `k4all-cni-firewalld.path` watches `/etc/cni/net.d`. When
  firewalld runs, it opens the missing ports of the CNI that runs on the node
  (Cilium, Calico or Flannel), runtime and permanent; it never closes a port
  and never reloads firewalld. Without firewalld it only logs. Existing nodes
  get their CNI's missing ports when the CNI rewrites its configuration, at
  the hop's reboot (for example 8472/udp on a Cilium node installed before
  v2.6.4).
- From v2.7.4 `k4all-cni-firewalld` also puts the CNI's interfaces in
  firewalld's default zone, runtime and permanent: Calico's `cali+`,
  `vxlan.calico`, `vxlan-v6.calico`, `tunl0`, `wireguard.cali` and
  `wg-v6.cali`, Cilium's `lxc+` and `cilium_+`, Flannel's `cni0` and
  `flannel+`. Up to v2.7.3, with firewalld on, firewalld rejected every new
  connection to a pod that was not DNATed on the pod's node (#224). On a
  cluster of several nodes, pods on different nodes could not talk, by pod
  IP or through a Service; the pods of a node without coredns had no DNS;
  Rook stayed at "Configuring Ceph Mons". A single node was not hit. This
  was seen with Calico, k4all's default CNI, and not confirmed with Cilium.
  The default zone is where firewalld already put these interfaces, so what pods
  may reach on the host does not change. The zone's forwarding
  (`forward: yes`, firewalld's default) now accepts the traffic between the
  pods, the CNI's tunnels and the node's NIC, so the node's NIC must be in
  that zone, as it is after an install. An interface you put in another zone
  stays there. A default zone without forwarding is reported in the unit's
  log, not changed. Existing nodes get the interfaces at the hop's reboot. To
  fix a Calico node of an earlier release by hand:

  ```bash
  zone=$(sudo firewall-cmd --get-default-zone)
  for i in cali+ vxlan.calico; do
    sudo firewall-cmd --permanent --zone="$zone" --add-interface="$i"
    sudo firewall-cmd --zone="$zone" --add-interface="$i"
  done
  ```
- Clusters installed from v2.6.5 accept 250 pods per node (`maxPods` in
  `kube-system/kubelet-config`; the kubelet's default is 110). Existing
  clusters keep their `kubelet-config`. To raise the limit on one, add
  `maxPods: 250` to the `kubelet-config` ConfigMap, then on every node run
  `sudo kubeadm upgrade node phase kubelet-config` and
  `sudo systemctl restart kubelet`.
- From v2.6.6 (k4all-operator v0.5.5 and later) an apply of KubeVirt or CDI
  keeps the feature gates set on the cluster
  (`spec.configuration.developerConfiguration.featureGates` of the KubeVirt
  CR, `spec.config.featureGates` of the CDI CR): the operator applies the
  cluster's gates plus the ones upstream's CR requires. Before, every apply
  (an upgrade step, a new spec, a hop with a component change) replaced them
  with upstream's list, empty for KubeVirt. After the first apply by v0.5.5
  the operator owns the list (`managedFields`): a gate removed by hand stays
  removed, unless upstream requires it (CDI's `HonorWaitForFirstConsumer`).
  A gate lost to an apply of v0.5.4 or earlier does not come back: set it
  again. Fields upstream's CR does not set, such as `permittedHostDevices`,
  were never touched.
- From v2.6.6 (k4all-operator v0.5.6), when the operator recreates the
  `topolvm-provisioner` StorageClass for a new `volumeBindingMode` (a
  `componentOverrides.topolvm`, or TopoLVM switched from Unmanaged to
  Managed), it saves the spec of the class's CDI StorageProfile
  (`cloneStrategy`, `claimPropertySets`, ...) in the ConfigMap
  `topolvm-system/topolvm-storageprofile-saved` and puts it back on the
  profile CDI creates for the new class. Recreations done by older
  operators are not covered: see the next item.
- A cluster installed before v2.4.0 (v2.3.x or earlier) with
  Virtualization on loses the settings of its CDI StorageProfile at the hop
  to v2.4.0. Its `topolvm-provisioner` class is Immediate. v2.4.0 is a
  mandatory stop, and its manifest sync installs k4all-operator v0.5.0,
  which recreates the class as WaitForFirstConsumer without saving the
  profile: CDI creates an empty one and goes back to its defaults (for
  TopoLVM, `copy` clones instead of a `cloneStrategy` set by hand). If you
  changed the profile's spec, save it before the hop to v2.4.0 and put it
  back once the v2.4.0 sync is done (`topolvm` Installed, the class
  WaitForFirstConsumer). Only the spec goes back: the new profile has a new
  uid, so the saved object as a whole cannot be applied.
  ```sh
  # before the hop to v2.4.0
  kubectl get storageprofile topolvm-provisioner -o json | jq '{spec}' > storageprofile-spec.json
  # after the v2.4.0 sync
  kubectl patch storageprofile topolvm-provisioner --type merge --patch-file storageprofile-spec.json
  ```
  The clone strategy alone can also live on the class, where no
  recreation loses it: CDI uses the class's annotation
  `cdi.kubevirt.io/clone-strategy` (`copy`, `snapshot` or `csi-clone`)
  when the profile's spec sets no `cloneStrategy`. Set it through
  `componentOverrides.topolvm` after the v2.4.0 sync. The override's
  `storageClasses` replaces the manifest's whole list, so build it from the
  ReleaseManifest the cluster runs: a list copied from v2.3.0 would keep
  the class Immediate. An annotation is changed in place, the class is not
  recreated. The override then pins the list: compare it with the
  ReleaseManifest's after a release that changes TopoLVM's
  `storageClasses`.
  ```sh
  kubectl get releasemanifest k4all -o json | jq '{spec:{componentOverrides:{topolvm:{values:{storageClasses:
    (.spec.components.topolvm.values.storageClasses
     | map(if .name == "topolvm-provisioner"
           then .storageClass.annotations["cdi.kubevirt.io/clone-strategy"] = "csi-clone" else . end))}}}}}' > topolvm-override.json
  kubectl patch clusterconfig k4all-cluster-config --type merge --patch-file topolvm-override.json
  ```
- From v2.6.6 a fresh KubeVirt or CDI shows `Pending` ("reports no version
  yet; waiting for it") while its operator starts, instead of `Failed` until
  the next 5-minute reconcile.
- From v2.6.6 (k4all-operator v0.5.7) a Helm release left `pending-install`,
  `pending-upgrade` or `pending-rollback` by an operator that stopped in the
  middle of the operation (on a fresh install k4all moves the operator pod
  off CRI-O's bridge; an OOM kill or a node reboot does the same) is
  recovered after a minute instead of failing its component for good with
  "another operation (install/upgrade/rollback) is in progress": a first
  install's stuck record is deleted and the install adopts what it created,
  an upgrade is rolled back to the last deployed revision and done again.
  Nothing is uninstalled.
- From v2.6.6 (k4all-operator v0.5.7) turning Virtualization off
  (`features.virt.enabled: false`) is refused while VMs, VMIs, DataVolumes or
  PVCs made by CDI exist: KubeVirt, CDI and kubevirt-manager stay
  `Installed`, with "uninstall refused: <reason>" in their status and in the
  k4all addon. Without them, the operator deletes the KubeVirt and CDI CRs
  first (both carry `uninstallStrategy: BlockUninstallIfWorkloadsExist`),
  waits up to 15 minutes for their operators to remove their webhooks,
  APIServices and CRDs, and only then deletes the operators. Up to v2.6.5
  it deleted the operators first, from under running VMs; the webhooks and
  APIServices left behind blocked VM changes, the eviction of VMs during a
  drain and every namespace deletion, and the ReleaseManifest still said
  Ready. A cluster already hit: see issue #94 for the recovery, which keeps
  the VM disks.
- From v2.7.0 (k4all-operator v0.6.0) the operator never moves a component
  below the version it has installed. A release that pins a component
  lower leaves it as it runs: the component is `Failed` with "not
  downgrading: the release pins <version>, older than the installed
  <version> (...)", and the ReleaseManifest has the condition
  `DowngradeRefused`, which names the components. To allow one downgrade,
  annotate the ReleaseManifest with
  `k4all.magesgate.com/allow-downgrade: "<component>=<version>"` (entries
  separated by commas); an entry allows exactly that version, so a stale
  annotation allows nothing else. A pin that is not a version (`latest`)
  is never refused (#77).
- From v2.7.0 (k4all-operator v0.6.0) an operator that finds more
  migrations recorded on the ClusterConfig than it knows (an older
  operator after a newer one) reconciles no component. The ClusterConfig
  and the ReleaseManifest get the condition `MigrationsAhead`, the
  ReleaseManifest is not Ready, and the operator does not update itself
  either: put the newer operator back by hand (#77). The k4all-operator
  component is refused like any other, so a manifest sync that pins an
  older operator does not get Ready, and the hop stops in HOLD on the
  bootstrap node.
- From v2.7.0, a Ceph cluster that `features.rook.smallCluster: Allow`
  creates on 2 nodes, with one disk each, stays in HEALTH_WARN
  `TOO_FEW_OSDS` for good. Ceph warns while it has fewer OSDs than its
  `osd_pool_default_size`, 3 by default, although k4all's pool `vm-pool` has
  size 2 and is clean. The pool works, and `RookReady` stays True
  (`CephHealthWarn`, with the check in its message). To clear the warning,
  give the default the pool's size in the CephCluster, which k4all leaves to
  you once it is created. Pools created later then default to 2 copies too:

  ```bash
  kubectl -n rook-ceph patch cephcluster rook-ceph --type merge \
    -p '{"spec":{"cephConfig":{"global":{"osd_pool_default_size":"2"}}}}'
  ```

## Names and ports the components take

A manifest sync creates objects with fixed names, and a few fixed ports.
An object of yours in the way stops that component. Helm refuses to install
over an object of the same name that it did not create (`… exists and
cannot be imported into the current release`), and the API server refuses a
port that is already allocated. The sync then waits for the component until
`componentsTimeoutMinutes`; from v2.7.2 `k4all-upgrade status` shows it at
once, as `Failed:` with the operator's message. Delete or rename your
object, and the operator tries again.

| Port | Taken by | From |
|---|---|---|
| NodePort 32323 | Headlamp's Service `headlamp/headlamp`. A Service of yours on that NodePort, left from 1.x for example, stops Headlamp's Helm step: `provided port is already allocated` | v2.4.0 |
| host ports 80 and 443 of the control planes | Traefik, when it is the default IngressClass and has no dedicated IP | v2.4.0 |
| the ingress's dedicated IP (`spec.ingress.traefik.dedicatedIP`) | Traefik's Service, from MetalLB's pool `metallb-system/k4all-ingress-pool`. From v2.7.2 the pool does not auto-assign: only a Service that asks for the address by name gets it | v2.4.0 |

| Kind | Names |
|---|---|
| Namespace | the namespace of each component, as the ReleaseManifest lists it: `traefik`, `headlamp`, `hangar-system`, `rook-ceph`, `csi-nfs` (v2.7.2) and the others |
| StorageClass | `topolvm-provisioner`; with Rook `ceph-rbd`, and `ceph-cephfs` (v2.7.2); one per NFS entry, named after it (v2.7.2) |
| VolumeSnapshotClass | `ceph-rbd-snapshot`, `ceph-cephfs-snapshot` (v2.7.2), `nfs` (v2.7.2) |
| IngressClass | `traefik`, and `nginx` for your Ingresses still on that class |
| Ingress | `headlamp/headlamp`, the dashboard route |
| ClusterRoleBinding | `k4all-headlamp-admin` (v2.7.2), for the login token's ServiceAccount `headlamp/headlamp-admin` |
| APIService | `v1alpha1.subresources.hangar.magesgate.com` (v2.7.2, Hangar's guest bridge) |
| Ceph objects, created once | CephCluster `rook-ceph/rook-ceph`, CephBlockPools `vm-pool` and `builtin-mgr` (v2.7.2), CephFilesystem `cephfs` (v2.7.2), PrometheusRule `k4all-ceph-alerts` (v2.7.2), and the ConfigMaps `k4all-rook-seeds` and `k4all-cephcsi-*` (v2.7.2), all in `rook-ceph` |

Some components look before they take a name, and leave yours alone. A
CephCluster that existed before k4all turned Rook on keeps its settings and
its own Ceph image. An NFS entry whose StorageClass name
belongs to a class k4all did not make is skipped, and the component's
message says so.

## Ingress: Traefik (v2.4.0)

v2.4.0 replaces ingress-nginx with Traefik. During the manifest sync of that
hop the operator uninstalls ingress-nginx, then installs Traefik on the same
LoadBalancer IP (or the same host ports). The routes are down in between.
The operator (v0.5.0) removes ingress-nginx first, then goes through the
components in dependency order, one upgrade step each: Traefik comes after
the first step of the CNI and of cert-manager, and after MetalLB,
metrics-server, nmstate and TopoLVM. Plan for some minutes without routes.
The Traefik image ships with the node image, so Traefik does not wait on a
pull.

- k4all's own routes, the Headlamp dashboard and Argo CD, use the `traefik`
  class. Where ingress-nginx had `force-ssl-redirect`, they name the
  Middleware `traefik/redirect-https` that comes with Traefik
  (`traefik.ingress.kubernetes.io/router.middlewares:
  traefik-redirect-https@kubernetescrd`). The dashboard route has a rule for
  `dashboard.<FQDN>` and one for `dashboard.<IP>.nip.io`: the IP is Traefik's
  dedicated IP, or the node's address when there is none.
- Your own Ingresses with `ingressClassName: nginx` and
  `nginx.ingress.kubernetes.io/*` annotations keep working: Traefik serves
  them through its Ingress-NGINX provider, ssl-passthrough included. The
  `nginx` IngressClass stays for them, never as the default class. Move them
  to the `traefik` class (the Headlamp plugin will have a button for that):

  | ingress-nginx | Traefik |
  |---|---|
  | `ingressClassName: nginx` | `ingressClassName: traefik` |
  | `nginx.ingress.kubernetes.io/force-ssl-redirect: "true"` | `traefik.ingress.kubernetes.io/router.middlewares: traefik-redirect-https@kubernetescrd` |
  | `nginx.ingress.kubernetes.io/backend-protocol: HTTPS` | `traefik.ingress.kubernetes.io/service.serversscheme: https` on the backend Service; Traefik verifies the backend certificate, so a self-signed one also needs a `ServersTransport` with `insecureSkipVerify` |
  | `nginx.ingress.kubernetes.io/ssl-passthrough: "true"` | an `IngressRouteTCP` with `tls.passthrough: true` |

- Settings: `spec.ingress.traefik` (`dedicatedIP`, `isDefault`) in the
  ClusterConfig. Clusters installed before v2.4.0 have `spec.ingress.nginx`
  instead, which moves to `spec.ingress.traefik` with the same values: on
  each node `k4all-migrate-config.sh` moves it in `/etc/k4all-config.yaml` at
  the first boot of v2.4.0 (the file as it was stays in
  `/etc/k4all-config.yaml.ingress-nginx.migrated`), and the k4all-operator
  moves it in the ClusterConfig during the v2.4.0 sync. Until then Traefik
  follows `spec.ingress.nginx`.
- Kickstart: `--ingress-traefik-ip`, `--no-ingress-traefik` and
  `--ingress-default=traefik|cilium`. From v2.8.0 the old
  `--ingress-nginx*` options and `--ingress-default=nginx` are refused, with
  the option to use instead.
- From v2.6.0 the release manifest no longer lists `ingress-nginx`. Every
  cluster has passed v2.4.0, a mandatory stop, which uninstalled it; the
  cluster's ReleaseManifest keeps its `management: Removed` entry.
- **With Cilium and MetalLB, a Service without a class is MetalLB's** (#176,
  from v2.8.0). While k4all runs MetalLB (the ingress has a dedicated IP),
  Cilium's LB IPAM serves only the LoadBalancer Services with one of its
  classes, such as `io.cilium/l2-announcer`. This also holds on kube-vip
  clusters, where Traefik's address is kube-vip's but MetalLB is installed all
  the same. Without a dedicated IP nothing changes.
  - Before, any CiliumLoadBalancerIPPool made MetalLB and Cilium rewrite the
    address of the same Services more than a hundred times a second, and
    requests to them failed: your Services without a class, and Traefik's on a
    cluster without kube-vip. Now such a pool does no harm.
  - **Before the upgrade, look for Services without a class that use a
    CiliumLoadBalancerIPPool.** They end with no address
    (`EXTERNAL-IP <pending>`). If the first command shows no pool, there is
    nothing to do. The second lists the Services without a class:

    ```bash
    kubectl get ciliumloadbalancerippools
    kubectl get svc -A -o json | jq -r '.items[] | select(.spec.type == "LoadBalancer" and .spec.loadBalancerClass == null) | "\(.metadata.namespace)/\(.metadata.name)"'
    ```

  - Give such a Service a MetalLB IPAddressPool, with an L2Advertisement for
    it. `k4all-ingress-pool` does not do: it serves only Services that ask for
    its address. Or delete the Service and create it again with
    `loadBalancerClass: io.cilium/l2-announcer`, which needs
    `networking.cni.cilium.l2announcements: true` and works on the old release
    too. The class cannot be added to an existing LoadBalancer Service.
  - If you missed one: it stays `<pending>` after the upgrade until you do one
    of the two. While MetalLB has no pool at all, no Event says why.
  - Do not set `defaultLBServiceIPAM: lbipam` in `componentOverrides.cilium`
    to get the old way back: the two then rewrite the Services again.
  - The pods of cilium-operator are replaced once.
  - Where Cilium is `Unmanaged`, set `defaultLBServiceIPAM: none` yourself and
    restart cilium-operator
    (`kubectl -n kube-system delete pods -l io.cilium/app=operator`).
