# k4all

k4all builds Kubernetes clusters from a bootable OS image and keeps them
upgraded, from each node's OS to the components in the cluster. These are
the words for its releases, for how nodes and clusters move between them,
and for the cluster objects the operator reconciles.

## Releases

**Release**:
A published k4all version, `vX.Y.Z`: an OS image together with the component versions it pins. Unqualified, "release", "minor" and "patch" are k4all's, never Kubernetes' or the operator's.
_Avoid_: version, build, image (for the release as a whole)

**Stream**:
All the releases that share `vX.Y`, from the minor release that opens it to its latest patch.
_Avoid_: release line, series

**Minor release**:
The `vX.Y.0` release that opens a stream. It carries a change that no node may skip, such as a change to a contract that hops rely on.
_Avoid_: major, feature release

**Patch release**:
A later release inside a stream: a cluster patch or a node patch. A patch never crosses a minor, and can be skipped unless the release after it accepts no older release.
_Avoid_: hotfix, point release

**Cluster patch**:
A patch release that keeps the OS image of its image release and changes only the ReleaseManifest. The cluster reaches it with a manifest sync alone, with no hop.
_Avoid_: operator-only release, no-reboot release

**Rehearsal cluster patch**:
A cluster patch made only to prove the mechanism before a release: a prerelease with a real component move, which test clusters read from its own upgrade graph. It is never the Latest release, and it is removed before the release it rehearses for is tagged.
_Avoid_: test patch, dry run

**Node patch**:
A patch release with a new OS image, which each node reaches with a hop.
_Avoid_: OS patch, image patch

**Node release**:
A release with an OS image, which nodes reach with a hop: a node patch or a minor release. In a ClusterUpgrade, `status.nodeRelease` is the oldest one among the nodes.
_Avoid_: image release (that is a node release as a cluster patch names it), OS release

**Image release**:
The node release whose OS image a cluster patch keeps: the newest one before it that is not blocked. Every node must run it before the cluster patch is synced.
_Avoid_: base release, parent release

**Cluster's release**:
The release whose ReleaseManifest the cluster last synced: a node release or a cluster patch. It can be newer than the committed release of every node.
_Avoid_: cluster version, current release

**Frozen stream**:
A stream whose next minor release has shipped. It gets no more releases, except an exit patch.
_Avoid_: old stream, maintenance branch, end-of-life stream

**Exit patch**:
A patch of a frozen stream that fixes only the hop out of it, and keeps the release manifest of the patch before it.
_Avoid_: bridge patch (the bridge release is v2.2.4), backport

**Mandatory stop**:
A release that no path may skip. Every minor release is one.
_Avoid_: checkpoint, milestone

**Release ladder**:
The mandatory stops of the 2.x line in order, which every existing cluster climbs, from the bridge release to the newest release.
_Avoid_: upgrade path (a path is one node's)

**Bridge release**:
The release that nodes too old for the upgrade tool reach with a one-off script. In 2.x it is v2.2.4, for nodes on v2.0 to v2.2.3.
_Avoid_: "bridge" alone (also the OVS bridge, and CRI-O's bridge network)

**Upgrade graph**:
The published list of every release with what reaching it takes: for a node release, the oldest release that can hop to it, its kind, and whether it is blocked; for a cluster patch, its image release, its manifest, and whether it is blocked. The nodes and the operator plan from the same graph.
_Avoid_: release graph, release list

**Blocked release**:
A release withdrawn from the upgrade graph: no path picks it.
_Avoid_: withdrawn, yanked, deprecated release

**Given-up release**:
A release that a person took out of the upgrade graph for good: a minor with the patches of its stream, or a node patch that was never Latest. It was bad, or it was in the way of an urgent fix for the stream before it. Its number is never used again, and the next number of its kind takes its place. A blocked release is still listed in the graph; a given-up one is not.
_Avoid_: cancelled, revoked, replaced release

**Sync release**:
A release whose manifest sync applies its own ReleaseManifest to the cluster: at the end of its hop, or alone for a cluster patch.
_Avoid_: syncing release, "sync" alone

**Latest release**:
The one release that GitHub marks as Latest. Nodes and operators read its upgrade graph, so a cluster takes nothing newer by itself. It need not be the newest one published: a candidate is newer, and so is a taken-back release.
_Avoid_: current release (a node has its committed release, and a cluster the cluster's release), newest release, stable release

**Cut**:
Making a release from `main`: its entry in `releases.yaml` and its notes, then its tag. The build of the tag publishes it as a candidate. No cluster takes a release because it was cut.
_Avoid_: publishing (the build does that), promotion, releasing

**Candidate**:
A published release that waits for its promotion: it has its final name, and GitHub shows it as a prerelease. No node and no operator reads its upgrade graph by itself. Only one waits at a time. One that fails its tests is never promoted: the next release has the fix, and blocks it. A version with a suffix (`v2.8.1-rc.1`) is a rehearsal, never a candidate. In the inputs of the test workflows (`candidate_version`) and in the lab's docs it is any release under test.
_Avoid_: release candidate, rc (a rehearsal), dark release, staged release

**Takeover**:
An urgent release that does not wait for the candidate: the candidate never becomes Latest, and its content goes out in the new release. The entry of the candidate in `releases.yaml` says so, with `blocked: true` and `takenOverBy`, in the pull request that adds the new release. The new release passes the tests of its own class, which cover the content of both. A release that was Latest is never taken over.
_Avoid_: superseding, replacing, skipping a candidate

**Promotion**:
Making a candidate the Latest release: it stops being a prerelease, and from then on every node and every operator reads its upgrade graph. It happens on Thursday, when every check of the published files is green, or when the maintainer starts it for one release: the checks are the same. A minor waits for the maintainer: an approval request, or a start by hand. A patch that does not come from `main` waits for a start by hand, and so does the first release after one that was taken back. A release that was taken back is promoted only by hand. It leaves a record on the release, an asset `promotion-TIME.json`, or `promotion.json` when a person did it by hand. It has its own `ready-for-human` issue, as each track has.
_Avoid_: publishing (a candidate is already published), release (as a verb), go-live

**Approval request**:
A run of `approval.yaml` that shows a green minor and waits for one of its reviewers to approve or reject it, with GitHub's review of a deployment. Approve stands for the maintainer's yes to what the page shows and makes no check green. One waits at a time. A trial is a request for the Latest release, to see one that can change nothing.
_Avoid_: approval alone (also an approval of a fix, on a cluster), deployment, sign-off

**Lab test of a candidate**:
The run of `lab.yaml` that tests the published files of a candidate on several nodes in a lab: a sync for a cluster patch, hops for a release with an image. It starts by itself and is one of the checks that the promotion waits for. A release that may change something about Cilium needs two, first with Calico and then with Cilium. A minor always needs both, and a hop on three control planes. Another run in the lab, by hand with other inputs, is a lab run and not this.
_Avoid_: lab round (the test by hand before it), lab gate

**Check result**:
What one check of a candidate's published files says: the check, the release, the run, the sha256 of the files that it tested, and one word. Only `passed`, for the files that the release has at that moment, is green. A check without a result is not green.
_Avoid_: verdict (that is the release planner's), test report

**Release gate**:
A condition without which a release goes no further. The gates of a cut are the class of each change and the required checks; those of a promotion are the check results, and for a minor the maintainer's yes too. The age and the day hold only the schedule. A person can start a promotion sooner, but cannot make a gate green.
_Avoid_: "gate" alone where a **Pause gate**, KubeVirt's feature gates or a gate among the remediations can be meant

**Taken-back release**:
A release that was Latest until a person made the one before it Latest again. Clusters that have it keep it. The schedule never promotes it again.
_Avoid_: rolled back (a node's rollback is something else), withdrawn, demoted

**Rehearsal**:
A run of a release's build and tests before the release, which no cluster takes by itself: a dispatch on the branch `test/vX.Y.Z` for a release with an image, or a prerelease with a suffix for a **Rehearsal cluster patch**. Its image has a name of its own, `rehearsal-vX.Y.Z`. It is never a candidate and never promoted.
_Avoid_: release candidate, dry run (a workflow that decides and changes nothing), trial (of an approval request)

**Test build**:
A version of a component that is published only to be tried, for example k4all-operator `v0.8.3-alpha.1`. Only a rehearsal pins one, and its branch names it in `test-pins.yaml`. A release pins final versions.
_Avoid_: release candidate, prerelease (that is how GitHub shows a candidate of k4all), test pin

## Moving a node

**Host**:
What a node runs outside the cluster's control: the OS image, its scripts and the upgrade tool. Its counterpart in the cluster is the operator.
_Avoid_: node OS, machine

**Upgrade tool**:
The program on each node that plans that node's hops and runs them.
_Avoid_: updater, update script

**Upgrade agent**:
The part of the upgrade tool that keeps the node's reports to the cluster current and takes the operator's hop requests.
_Avoid_: "agent" alone

**Hop**:
One node moving from its committed release to the next release on its path, with one image switch and one reboot.
_Avoid_: step, jump, "upgrade" for a single hop

**Path**:
The hops, in order, from a release to a target release, as the planner draws them from the upgrade graph. When the target is a cluster patch, a cluster step ends it.
_Avoid_: route, ladder (the ladder is the whole line)

**Target release**:
The release where a plan or a ClusterUpgrade ends.
_Avoid_: "target" for a hop request, which names only the next hop

**Plan**:
The path a node has set out on, kept on the node until its last hop commits or it is abandoned. The node starts it itself in auto mode, or a person does, or a hop request does.
_Avoid_: job, schedule, "mode" for who started it

**Committed release**:
The release a node last finished a hop to, or was installed with. During a hop it stays the release the hop started from, even after the reboot. It is never a cluster patch: that is the cluster's release.
_Avoid_: current release, running release

**Upgrade mode**:
A node's policy for starting hops on its own: manual (only on command, the default), auto (inside the maintenance window) or managed (the operator drives the upgrades). Hop requests are followed in every mode.
_Avoid_: update policy, "mode" for a plan's origin

**Maintenance window**:
The weekly span in which a node in auto mode starts hops on its own: patches only, unless minors are allowed too.
_Avoid_: schedule, update window

**Waiting**:
A hop that cannot start yet, because a node that goes first is behind or the node is not drained yet, and that starts by itself once it can. The sync of a cluster patch waits in the same way, while a node is behind or another large change is in work. It is not a HOLD.
_Avoid_: blocked (a blocked release is something else), stuck

**HOLD**:
A hop stopped for a person: nothing more happens until someone clears it, then resumes or abandons the plan. The sync of a cluster patch can be in HOLD too, but a newer cluster patch or a hop takes over from it by itself. It is not a **Hold**, which is a decision about a component update.
_Avoid_: failed, stuck, paused

**Abandon**:
Giving up the rest of a plan from a HOLD: the node stays on its committed release and does not retry on its own.
_Avoid_: cancel, abort

**Rollback**:
Returning a node to the image it ran before a hop. The upgrade tool does it once on its own, when the new image is not healthy after the reboot, and then holds. It never undoes what a hop did to the cluster.
_Avoid_: downgrade (no path goes to an older release)

## The cluster

**Operator**:
The k4all-operator: the controller in the cluster that installs and upgrades the components of the ReleaseManifest, applies the ClusterConfig and runs ClusterUpgrades. Its counterpart on each node is the host.
_Avoid_: controller (alone)

**Component**:
One piece of cluster software listed in the ReleaseManifest, such as the CNI, the ingress controller, or the operator itself.
_Avoid_: addon, app, package

**ReleaseManifest**:
The cluster's list of components, with each one's pinned version, source and management policy. Each release's image carries the release's own, which the manifest sync merges into the cluster's.
_Avoid_: release file, BOM, component list

**Management policy**:
How the operator treats a component: **Managed** (it installs and upgrades it), **Unmanaged** (it leaves it alone, because someone else owns it) or **Removed** (it uninstalls it). A component that a newer release no longer lists is left as it is, not Removed.
_Avoid_: ignored, disabled, deleted

**Component upgrade path**:
The intermediate versions a component must pass through, one per reconcile, on its way to its pinned version.
_Avoid_: "path" alone (a path goes through releases), stepping

**Manifest sync**:
Applying a release's ReleaseManifest to the cluster: the operator alone first, then the whole manifest. For a node patch or a minor, the first control plane that finds the cluster on an older release does it before its hop to that release commits, which is the bootstrap node where there is one; for a cluster patch, the sync node does it, with no hop.
_Avoid_: "sync" alone, resync (the operator re-applying a component)

**Operator migration**:
A one-time, forward-only change the operator makes to the ClusterConfig or to cluster objects, once the ReleaseManifest reaches the release that needs it. Migrations are numbered and run in order.
_Avoid_: "migration" for moving a cluster to a newer release (that is an upgrade)

**ClusterConfig**:
The cluster's settings: features, networking, ingress, HA, and overrides of component values. First written at install; the operator applies it.
_Avoid_: cluster spec, k4all config

**ClusterUpgrade**:
The one cluster-wide request to bring every node to a target release. The operator walks the path one hop at a time, and each hop one node at a time; a cluster step, if there is one, comes last.
_Avoid_: rolling upgrade, cluster update

**Hop request**:
The operator asking one node for one hop, by naming that hop's release. The node accepts only the hop its own planner would take next. A cluster patch is asked for with the same annotation, on the sync node only, and is not a hop.
_Avoid_: "target" (the target release is where the whole upgrade ends)

**Cluster step**:
The last part of a ClusterUpgrade whose target release is a cluster patch: once every node runs the image release, the operator asks the sync node for the manifest sync. No node is cordoned, drained or rebooted.
_Avoid_: cluster hop, "step" alone (a rollout step is one node's)

**Operator-driven hop**:
A hop a node runs because of a hop request: in any upgrade mode, outside the maintenance window, minors included, with the drain done by the operator.
_Avoid_: managed hop

**Pause gate**:
The mark a node carries during its hop, which keeps the operator from reconciling components while any node has it.
_Avoid_: "pause" alone (pausing a ClusterUpgrade only keeps new nodes from starting), lock

**Node type**:
A node's k4all role, fixed at install: bootstrap (the control plane that created the cluster), control (any other control plane) or worker.
_Avoid_: role (Kubernetes' control-plane role covers both bootstrap and control), node kind

**Bootstrap node**:
The control plane that created the cluster. It goes first in every hop, runs the manifest sync of a hop, and is the sync node while its Node exists.
_Avoid_: master, first node, primary

**Sync node**:
The one node that syncs a cluster patch: the bootstrap node or, when no Node is annotated as one, the first Ready control plane by name. A bootstrap node that is not Ready is not passed by: the sync waits.
_Avoid_: bootstrap node (for the part it plays in a cluster patch), leader (nothing is elected)

**Cold CNI switch**:
Changing the CNI of a running cluster, in either direction, with a stop of the whole cluster: the old CNI is removed, every node is cleaned and rebooted, then the new CNI is installed. The two never run together. It is "in work" from the first change until its end.
_Avoid_: CNI migration, live or hot switch (that would keep the cluster running, and k4all has none)

**Ingress IP**:
The address the ingress controller answers on: its dedicated IP, or else the own address of one control-plane node, the bootstrap node first.
_Avoid_: ingress address, cluster IP

**Ingress domain**:
The DNS domain under which k4all and its consoles name their routes, as `<name>.<ingress domain>`. By default it is `<ingress IP>.nip.io`.
_Avoid_: base domain, apps domain, nip.io host

**Join data**:
What a new node needs to join by itself: the address of the cluster, a token, the hash of its CA and, for a control plane, the key to its certificates. It opens the cluster while the join is open.
_Avoid_: auto-join, join profile (that is the form of the request)

**Join volume**:
A small filesystem with the label `K4ALLNODE` that has the join data and the other answers of the installer. With it, a k4all ISO installs one node and asks nothing. The same join data can stand in a kickstart.
_Avoid_: config drive, answer file

## Node settings

**Node settings**:
The kubelet settings, hugepages and IOMMU that the ClusterConfig sets for every node. k4all owns only the ones it sets.
_Avoid_: node performance, tuning, node config (a NodeConfig reports a node's network interfaces)

**Settings hash**:
The name of one set of node settings. A node reports the hash of the settings it has.
_Avoid_: settings version, generation

**Action class**:
What a node does to take a change of its node settings: a kubelet restart, a drain and a kubelet restart, or a drain and a reboot. A change takes the heaviest class of what it changes.
_Avoid_: impact, mode, disruption level

**Node-settings rollout**:
Giving every node the cluster's node settings, one node at a time. It never runs during a ClusterUpgrade.
_Avoid_: node update, rolling restart, upgrade

**Rollout step**:
One node's turn in the node-settings rollout, from its cordon to its uncordon (or, for a restart, from the request to the answer).
_Avoid_: hop (a hop moves a node to another release)

## The node network

**Main interface**:
The interface a node reaches the cluster through: the one its default route and its main address are on. The Network page marks it MGMT. A NodeConfig reports a node's network interfaces, this one among them.
_Avoid_: management NIC, primary interface, uplink (an uplink is a bridge's)

**Main address**:
The address a node reaches the cluster with: Kubernetes' InternalIP, on the main interface. A bridge whose uplink is the main interface holds it then, and the node keeps it; the Network page draws it as "Main address" wherever it is.
_Avoid_: management IP, host IP

**Free NIC**:
A NIC that nothing uses, as its NodeConfig reports it: no address, no bridge or bond, no VLAN on it. A network bridge is best put on free NICs, as it leaves the main interface alone.
_Avoid_: unused port, spare interface

**Network bridge**:
An Open vSwitch bridge that k4all makes on the nodes its node selector picks (every node by default), as a NetworkBridge object. On the Network page "bridge" alone means this.
_Avoid_: vswitch, virtual switch (fine to explain it, not as its name); "bridge" alone outside the Network page (also the bridge release)

**Adopted** (bridge):
An OVS bridge a node had before a network bridge of the same name was made: k4all leaves it as it is, its uplink stays its own, and cluster networks can go on it; the network bridge's phase on that node is Adopted. The Network page also lists as Adopted, read only, the OVS bridges no network bridge describes, such as the main bridge of a default install before its take-over.
_Avoid_: unmanaged (that is a component's management), foreign bridge

**Main bridge**:
The OVS bridge whose uplink is a node's main interface, so that it holds the main address. A default install makes it, with the name `ovs-bridge`. The Network page is its one place of configuration; `features.ovsBridge` says only whether the install starts with it.
_Avoid_: legacy bridge, default bridge, management bridge

**Take-over**:
The one time a cluster's network machinery becomes the owner of a main bridge that `features.ovsBridge` made. The bridge and the main address stay where they are. From then on a network bridge describes it, and it is no longer Adopted.
_Avoid_: takeover (a release takes a candidate over), adoption (an Adopted bridge is left as it is), migration, import

**Uplink**:
What connects a network bridge to the physical network on a node: one free NIC, a bond of two or more, or the node's main interface. The same NICs on every node unless the bridge sets them per node; a bridge without one is internal to each node.
_Avoid_: trunk, port (for the uplink as a whole)

**Cluster network**:
A network on a network bridge, with or without a VLAN, that the nodes, VMs or pods attach to, as a ClusterNetwork object. Its roles say what it is for. The pod network of the CNI is not one.
_Avoid_: port group, VLAN (for the whole network), "network" for the pod network

**Workload network**:
A cluster network that VMs and pods attach to, with the `workload` role. The nodes need no address on it.
_Avoid_: VM network (pods attach too), pod network (that is the CNI's)

**Node address**:
An address the node itself holds, as opposed to the VMs and pods on it: its main address, or one a cluster network gives it with node access, for storage or live migration.
_Avoid_: host IP, node IP (Kubernetes' InternalIP is the main address only)

**Network test**:
A run that has the chosen nodes ping each other, and any extra targets, as a NetworkTest object: on a cluster network, or as a probe. It reports who reached whom, ARP answers and the MTU that passes.
_Avoid_: connectivity check

**Probe**:
A network test of a VLAN that nothing configures yet, on a network bridge or on a NIC or bond that is in no bridge (the NetworkTest's `spec.probe`): the nodes get temporary interfaces for it, and nothing stays. It shows that the switch passes the VLAN before a cluster network is built on it.
_Avoid_: probe for one ping of a test (that is a ping)

**Firewall rule**:
Ports that firewalld opens on the nodes a rule picks, from anywhere, from a cluster network's subnet or from given subnets, as a FirewallRule object.
_Avoid_: network policy (Kubernetes' NetworkPolicy is between pods), security group

## Upgrade readiness

**Readiness report**:
What each node's drain and reboot would do now, per node in upgrade order, as findings.
_Avoid_: preflight (k4all-upgrade's PREFLIGHT is a hop phase), health check

**Finding**:
One thing the report found, with a severity: **Blocks** (the drain cannot end without a change), **Disrupts** (a workload is down for the whole reboot, shuts down, or loses data), **Info** (it moves with at most a restart, or is worth knowing).
_Avoid_: issue, warning, problem

**Drain blocker** (blocker):
A finding that holds a node of a ClusterUpgrade before its cordon, now.
_Avoid_: stuck pod

**Remediation**:
A catalog entry that removes or softens a finding for one drain: a detector, an action, and an undo. **Mode** (per remediation): auto, ask, off.
_Avoid_: fix (in the API; "fix" is fine in the UI), workaround, hook (a component hook is something else)

**Approval**:
A person's answer to one remediation of one object for one upgrade: apply it, or accept going on without it.
_Avoid_: consent, override

**Remediation record**:
What k4all changed on an object for a drain and must put back, kept on that object and shown in the ClusterUpgrade status. **Restore**: putting it back.
_Avoid_: rollback (a node's rollback is something else), revert

## Release automation

**Release planner**:
The program with all the rules of the release automation. It reads facts from files, never from the network, and answers each question with a **verdict**: green, or red with the reasons. A fact that is missing is red. The workflows fetch the facts and do what the verdict says.
_Avoid_: "planner" alone (also the part of the upgrade tool that draws a path), rules engine

**Release bot**:
The GitHub App that writes for the release automation: it opens the bump pull request and, when that is switched on, merges it. Its key is used only in runs on GitHub's own machines, never in a lab.
_Avoid_: automation user, `github-actions` (what the token of any workflow writes as)

**Track**:
One of the scheduled jobs that keep the releases coming without a person: the **cluster track** (every two weeks, ships cluster patches), the **node track** (every three months, or at once for a critical security advisory, prepares the pull request of a node patch, which it or a person merges and tags) and the **watch** (every week, ships nothing, turns red when something needs a human, and can start the node track). Each has at most one open `ready-for-human` issue.
_Avoid_: weekly watch, release watch (it is the **watch**), pipeline, channel, stream (a stream is the releases that share `vX.Y`)

**Automatic patch**:
A cluster patch or a node patch that the release automation prepares from in-line updates. With its switches on it cuts both with no person involved. The automatic patches of a stream share one row in the table of releases (docs/upgrades.md).
_Avoid_: bot release, unattended release, nightly

**Release pull request**:
The pull request that prepares a release: it adds the release's entry to `releases.yaml`, and its notes. The release bot has one of its own for an automatic patch: from the branch `bot/release` for a cluster patch, with three files and no other change, and from `bot/node-track` for a node patch, which also moves the image's versions and takes out the change fragments that it ships. After its merge the tag is made on that merge.
_Avoid_: release commit (of the release bot's), bump pull request (that one moves the pins)

**Change fragment**:
A small file in a pull request that says which class of release the change needs (a cluster patch, a node patch or a minor release) and whether it touches the work before the reboot. A pull request that touches the release manifest or the host has one, named after its number.
_Avoid_: changelog entry, changeset, news fragment

**Bot-owned**:
Said of a pull request of the release bot in which the bot wrote every changed line and would write the same today. Only such a pull request merges without a person, once the required checks are green and unless somebody stopped it. It says nothing about the quality of the new versions.
_Avoid_: safe, trusted, automatic pull request

**In-line update**:
A new upstream version of a pinned component that stays inside the pinned line: a patch of the same minor, or a chart whose major and application minor stay the same. It may ship by itself in a cluster patch, once the version is 7 days old: its release, its chart, and its images that are pinned by digest.
_Avoid_: automatic update, safe update, minor bump

**Out-of-line update**:
A new upstream version outside the pinned line: a component minor or major, a chart major, a new component upgrade path step, or any new kube-vip. It never ships by itself: a human decides it.
_Avoid_: breaking update, major update, blocked update (a blocked release is something else)

**Hold**:
A recorded "not now" for an out-of-line update: the component, the version, a reason and an expiry date, reviewed in a pull request or written by the release bot from the maintainer's answer. While it lasts, the update and the later patches of its line do not turn the watch red. From its expiry date on, the update counts again. It is not a **HOLD**, which stops a hop.
_Avoid_: ignore, skip, snooze, blocked update

**Ready update**:
An out-of-line update that the release bot prepared as a pull request for the maintainer, from a branch `bot/update/...`. The bot never merges it. The maintainer gives one of three answers: accept (merge it), later (a **Hold** until a day) or no (a **Hold** of one year for that line, or of 90 days for a component of which the policy leaves every update to a person).
_Avoid_: bump pull request (that one has the in-line updates), proposal, suggestion

**Acknowledgement**:
A recorded "this does not matter for k4all" for a security advisory that affects the Latest release: the advisory, a reason and who decided, reviewed in a pull request. The watch still lists the advisory, but it does not turn the watch red and never starts a release. It has no expiry date; it is **stale** once no such advisory affects the Latest release. It is not a **Hold**, which is about a component update and only says "not now".
_Avoid_: ignore, waiver, exception, suppression, dismissal

**Acceptance**:
A recorded "this may ship in the next minor release" for the CRD changes of one component update that are not additive: the component, the version, the minor release, each change, a reason and who decided, reviewed in the pull request that moves the version. It never counts in a patch, and the release commit of its minor removes it, or the next pull request when the release moves the version itself. It is not an **Acknowledgement**, which is about a security advisory, nor a **Hold**, which keeps an update out.
_Avoid_: waiver, exception, override, allowlist

**History**:
The record, kept in git on a branch of its own, of what happened to the releases, the component updates and the decisions about them: one file for each **event**, only ever added. An event that was put together afterwards says so. The tags and the releases on GitHub are the truth, and the history is not.
_Avoid_: log, changelog, audit trail, timeline

**Status page**:
The public page that says how the releases are doing and what waits for a person. A program makes it from facts, and it changes nothing itself: its links lead to GitHub. A short text of an AI can stand beside a fact, never in the place of one, and is named as that. It is for readers who do not know this glossary, so it has words of its own: "current release" for the **Latest release**, "upcoming release" for a **Candidate**, "withdrawn" for a **Blocked release**, "exception" for an **Acknowledgement**.
_Avoid_: dashboard, release page (the page of one release)

**Lab runner**:
A VM that a lab owner lends to the release automation: a self-hosted GitHub runner with the label `k4all-lab`, which runs k4all nodes as VMs inside it, takes one job and is then reset from its template, or made anew for each job on a Kubernetes lab. It holds no credential that can publish.
_Avoid_: lab (the place it runs in), self-hosted runner, lab node (a node is a k4all node)

**Nested node**:
A k4all node that runs as a VM inside a lab runner, for one job.
_Avoid_: lab node, test VM, guest (a guest is a KubeVirt VM on such a node)

**Lab run**:
One run of `lab.yaml`, with one **scenario**: `smoke` (one node), `install` (a cluster), `hop` (a cluster goes to a node release) or `sync` (a cluster takes a cluster patch). The one that starts by itself for a candidate, and counts for its promotion, is a **Lab test of a candidate**.
_Avoid_: lab job (a lab run can have several), lab round

**Lab round**:
A test of a release by hand on several nodes, for what no lab run tests. It is a decision for each release, and no release gate.
_Avoid_: VM round, lab run

**Golden disks**:
The disks of a whole cluster that a lab keeps, installed, settled and shut down, so that a lab run need not install it. One cluster is one **set**, named by its release, size, workloads and network. They save time and decide nothing: a lab run without them installs the cluster.
_Avoid_: golden image, template (that one is the lab runner's own disk), snapshot
