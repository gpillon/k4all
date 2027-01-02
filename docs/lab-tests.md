# The lab tests

What a k4all release is tested on, how to start a lab test, and how to read its result. For who
makes releases. Who lends a lab reads [lab-runner.md](lab-runner.md).

The lab test of a release runs on a cluster of three nodes, with Ceph and a guest. GitHub's own runners
are too small for that, so it runs on a machine that somebody lends
([ADR-0023](adr/0023-the-lab-is-one-borrowed-vm-with-the-nodes-inside.md)).

## What each class of release is tested on

| When | Cluster patch | Node patch and minor |
|---|---|---|
| on every pull request | linters and unit tests; the operator's end-to-end test in kind, when the pull request changes the release manifest or that test | the same |
| after the tag, before the release is published | one node in a VM: the sync from the image release | one node in a VM: a fresh install from the ISO, a hop from the newest release before it, and one from its `minFrom` when that is another one |
| after that, with the published files | kind again, and the sync in a VM again | kind again, and the VM tests again |
| next to the lab, with the published files | nothing: it has no image | one node in a VM: [a backup, restored on a new installation](#the-restore-test), from v2.8.5 on |
| the lab: three nodes, with Ceph and a guest | [the sync](#the-sync-scenario) from the image release | [the hop](#the-hop-scenario) from the newest release before it, which can be [a cluster patch](#a-hop-from-a-cluster-patch), and one from its `minFrom` when that is another one |
| the lab, on a cluster with Cilium | the same sync, [when it changes something about Cilium](#a-release-that-moves-cilium-is-tested-twice) | the same hops, by the same rule; for a minor always |
| the lab, on three control planes | no | the hop from the newest release with an image before it: [for a minor](#what-a-minor-needs) |

The promotion makes no release Latest before all that applies to it is green. Nobody has to start any
of it: see [The lab test of a candidate](#the-lab-test-of-a-candidate). Every Sunday a VM test looks
at the Latest release again, with a node of an old release that climbs the whole ladder to it. When Latest is a
cluster patch, the ladder ends at its image release, and one more VM syncs the cluster patch.

**Multus, OVS CNI, Argo CD, Cloister and the NFS driver are tested in kind only**: they are installed and
updated there. So no test shows that a pod gets a second network, or what a hop does to them.

**What no program tests:**

- arm64. Its images are built, and never started;
- the hop of a cluster on an older cluster patch than the newest one before the release;
- the sync of a cluster patch on a cluster that is on an older one: every sync starts from the image release;
- the sync of a cluster patch on a cluster of one node, by the timer or through the operator: the VM test starts it with
  `k4all-upgrade run`;
- what comes after a sync on HOLD: `resume`, `clear-hold --abandon`, or a newer release that takes its place. The fault
  [`cilium-agent`](#a-cluster-with-cilium) ends in such a HOLD when the cluster patch moves Cilium, and goes no further;
- a fresh install of several nodes from the ISOs of the release. When the installer or the join changed, start the
  scenario [`install`](#the-install-scenario) by hand;
- the attended ISO, with the questions of the installer;
- more than one control-plane node, kube-vip, and the ISO for more control planes, for a patch. Only
  [a minor](#what-a-minor-needs) waits for a test of them. Start one [with three control planes](#three-control-planes) by hand when a release moves Kubernetes, etcd or
  kube-vip, or changes how a node reboots;
- Velero and Cellar;
- a Service of type LoadBalancer;
- real hardware: GPUs, RAID controllers, network cards, old CPUs;
- a KubeVirt guest at native speed: in the lab it runs in emulation;
- the switch of a cluster from one network to the other
  ([networking.md](networking.md#the-cni-on-a-node-k4all-cni-switch-from-v280)).

The report of a lab run names the components that the release changes and the lab does not have, as
"NOT TESTED".

## Start a test

Actions > Lab > Run workflow, or `gh`. The run is on a lab when one is on, and waits up to 24 hours
for it.

| Scenario | It tests | Inputs |
|---|---|---|
| `smoke` | the install of one node | `version`, or nothing. Any lab takes it |
| [`install`](#the-install-scenario) | the install of a cluster, and the joins | `version`, `size`, `cni` |
| [`hop`](#the-hop-scenario) | the upgrade of a cluster to a node patch or a minor | `version`, `start`, `size`, `workloads`, `cni` |
| [`sync`](#the-sync-scenario) | a cluster patch | `version`, `start`, `size`, `workloads`, `via`, `cni` |

`size` is `lab-3node`, `lab-2node` or `lab-3control`: one control plane with two workers or one, or
[three control planes](#three-control-planes). `lab-3small`, for `install` only, is `lab-3node` with less memory in each node. `workloads` = `ceph-vm` adds Rook/Ceph and a KubeVirt guest, and
needs three nodes. Without the two a run has two nodes and no workloads, and does not count for a release.
`cni` = `cilium` makes [a cluster with Cilium](#a-cluster-with-cilium). `fault`
breaks something on purpose, to see the test red. `fresh=true` installs the start release also when the
lab has [golden disks](lab-runner.md#golden-disks) of it. `graph` gives a hop or a sync another upgrade graph: with it
a release can be tested before it is published.

For example, the test that a node patch needs before it can become Latest:

```bash
gh workflow run lab.yaml --ref main -f scenario=hop -f size=lab-3node -f workloads=ceph-vm \
  -f start=both -f version=v2.8.3
```

### Without a version

With `version` empty, a test takes the release that GitHub marks as Latest. That may be a
cluster patch, which has no ISO. Then:

| Scenario | What it tests |
|---|---|
| `smoke`, `install` | the image release of the cluster patch: v2.8.0 when Latest is v2.8.1 |
| `hop` | the hop to that image release, from the newest release before it |
| `sync` | nothing: it always needs `version` |

The run is the same as with that image release in `version`. Its report begins with "NOT
TESTED: v2.8.1, the Latest release", also when the run is green: `passed` is then about the
image release only. To test the cluster patch, start `sync` with its version.

A `version` that is a cluster patch is not replaced: `smoke`, `install` and `hop` are red
before a lab is used.

## The result of a run

The **report** job of the workflow runs on a GitHub runner and says what happened:

- **passed** and **failed**: a lab ran the test. A test with a `fault` never passes;
- **no-lab**: no lab took the job, or none that offers its size. GitHub drops a job after 24 hours in the
  queue. It says nothing about the release;
- **error**: no clear answer. A job before the lab was red, for example because the inputs do not fit
  together: then no lab was asked. Or a lab took the job and left no clear answer, for example because
  it was switched off, or `result.json` is not of the scenario, version, start and
  fault that were asked for, or of another graph or manifest than the lab was given. The lab
  test of a candidate is an error too when it is green without a check that a release needs.

When a run is red, read the report first: it has the red checks, each with its reason. Then the
artifact. For each node it has two directories: `nodes/NAME` with the consoles and the log of the install, and
`evidence/NAME` with the journal and what the checks read.

Each artifact has a `result.json`, which a program can read:
`passed` is the verdict, `version` the release under test. For a cluster it also
has every check of every node and the times, and for a hop the start release, the
candidate's digest, the path, the golden disks it used or why not, the least free
memory, and the guest's migrations. A sync has its golden disks too. All fields:
[`lab-result.py`](../bootc/tests/lab/lab-result.py), and those of a sync
[`lab-sync.sh`](../bootc/tests/lab/lab-sync.sh).

While a cluster is tested, the log of its job is all there is to see: open the job in the browser,
because `gh run view --log` has nothing before the job's end. Each step says there when it begins,
how long it may take and how it ended:

```
22:55:24 == cluster up: begins, at most 9000 s
```

A run that is cancelled uploads nothing.

A test waits until every pod is ready, and a pod that is only slow gets the whole time. The wait
ends early when all that is left are pods that failed for good. The log then says `not waiting any
longer`, with the pod, since when and why. After an install, a hop or a sync the run is red with the
check `pods`, and before a hop or a sync with `can-start`. While Ceph and the guest are set up there
is no check yet: the run says `Ceph or KubeVirt is not ready`. A pod has failed for good when its
phase is `Failed`, that is five minutes old, and

- nothing owns the pod, or
- it belongs to a virtual machine that runs in another pod, which is not being deleted, and it was
  not evicted.

A failed pod of a Deployment, a DaemonSet, a StatefulSet or a Job may still be replaced, so for it
the test waits as long as ever. So it does for a virtual machine that runs nowhere: KubeVirt may
start it again. A pod that a node refused during a live migration, while the guest runs on, is only
a WARN, and nobody waits for it (k4all-operator #205).

The evidence of a node is collected after that wait. A pod that is made in between, for example
by KubeVirt when it moves a guest, may not run yet when the pods are read. When only such pods are
not ready, the pods are read again for up to 60 seconds, into `pods-again.json` beside
`pods.json`. `pods` goes by the last look. When it is a PASS it names the pods that did not run at
the first look, and says which of them are gone at the last one. A pod that was there when the wait
ended, that has failed, or whose container has ended and started again gets no second look.

## The lab test of a candidate

A release that waits as a [candidate](releasing.md#promoting-a-candidate) is promoted only
after a lab has tested its published files. Nobody has to start that test, and nobody has to
copy its result ([ADR-0012](adr/0012-patches-are-cluster-or-node-patches.md)).

1. [`lab-candidate.yaml`](../.github/workflows/lab-candidate.yaml) looks when the build of a tag
   has ended, and every three hours, on a hosted runner, with the code of main. For the one
   candidate it starts `lab.yaml` on main:

   | The candidate | The run |
   |---|---|
   | a cluster patch | `sync`, `lab-3node`, `ceph-vm`, `via` = `operator`, from its image release |
   | a node patch or a minor | `hop`, `lab-3node`, `ceph-vm`, `start` = `both`: from the newest release or cluster patch before it, and from its `minFrom` when that is another one |

   When that run is green, a release that
   [changes something about Cilium](#a-release-that-moves-cilium-is-tested-twice) gets a second
   one, the same with `cni` = `cilium`. The workflow waits for the end of the run that it started, for
   5 hours and 40 minutes at most, and looks again as soon as that run is green. After any other end,
   and after a longer run, the next look by the clock does it. The end of a run that somebody started by
   hand starts nothing.

2. A lab takes the job when one is on. The job waits up to 24 hours. After that GitHub drops
   it, and the next look starts another one, for as long as the release waits. The two hops of
   a run are two jobs, and each has its own 24 hours.
3. The job `report` of that run, on a hosted runner, waits for all its hops. It compares what
   the lab says with what was asked for, and leaves the artifact `check-result-lab`: the version, the sha256 of the
   published files that the lab used, and the inputs of the run. The second run leaves its own.
4. `promotion.yaml` reads it on Thursday. Until then the release "is waiting for a lab since"
   the day of its publication. A lab that is off is no fault of the release. For a program, such
   as the status page, the decision of `release-planner.py promote` says it in its field `lab`:
   `waiting`, `running`, `red` or `green`, with the run, and in `tests` the same for each network.

The rules and the table are in one place,
[`lab_gate.py`](../bootc/upgrade/release_planner/lab_gate.py).

**Which run counts.** A dispatch on main, with the inputs of the table and no other ones:

- GitHub makes the name of the run from the scenario, the version, three control planes, Cilium, a graph and a fault:
  `Lab: sync of v2.8.1`, or `Lab: sync of v2.8.1, broken on purpose: hold`. Only the first one
  can count, and `Lab: sync of v2.8.1, with Cilium` for the second test.
- The name does not say the size, the workloads, `start` and `via`. The job `report` knows them
  from GitHub, and writes them into the result.

So a run on a branch, with a fault, with a graph of its own, on two nodes or without Ceph does
not count, and is still good for everything else. You can start one that counts by hand, with the
inputs of the table. A run counts only for the files that are published now, and the newest answer
counts: that of the run that began last, also when an older one ends after it. While a newer run of
the same test waits or runs, a green one does not count: somebody started it because of a doubt.
The name does not say the size, so a run on two nodes holds the promotion too. Cancel it when
nobody needs it.

For a hop the lab reads in the release's own graph where it starts. The result names the releases, and has
the sha256 of that graph. So a green run counts with the hops that it made, also when another rule would
make other ones today.

**What is no result.** A run that is green without a check that a release needs is red: a
sync that compared no component, a sync without the check of the operator before it, a hop in
which no drain moved the guest, an update of Ceph or KubeVirt that did not finish
([the list](#what-a-warn-means-for-a-release)), or any check of `CHECKS` in `lab_gate.py` that is
not there. What is only not installed in the lab (Multus, for example) does not stop a release: the
promotion lists it as "NOT TESTED in the lab". A sync and a hop both write these lines
(`component`). With two tests it lists what neither of them had. A test with Cilium also needs the
checks of [such a cluster](#a-cluster-with-cilium), and is no test when the new Cilium was not
compared.

**When it starts again.**

| The last run | Then |
|---|---|
| no lab took it in 24 hours | again, without a limit |
| no clear answer: the lab was switched off, somebody cancelled the run, a check was missing, or the older release that the test starts from did not come up, or its cluster patch | once more, and then only by hand |
| the test failed: the candidate had a part in what is red | never by itself. Read the run. Ship the fix as the next release or, when it was the lab's fault, start it by hand |

Each of the two tests has its own row here: the one with Cilium starts again without the other.

The line between the last two is the check `start`: the lab writes it when the cluster of the
older release, with Ceph and the guest, is ready, right before the candidate comes in. While a
lab run for the release waits or runs, whoever started it, no other one starts.

**What a lab could do that lies.** The lab is somebody's machine, and its word is the test. It
can say that a test passed that it never ran, and then this release goes out when its other
checks are green: those run on GitHub's runners. It can say that a good release failed, or give
no answer, and hold that release. It can write any artifact of its own run while its job runs, and
perhaps for a while after that: GitHub does not say when the job's token for artifacts ends.
Nothing here depends on it.

It cannot speak for another version, another scenario, or a run with a fault: the name of the
run is GitHub's. It cannot make a red run green: the job `report` ends the run and writes the
result after it. It cannot give the result of another check: the promotion takes only `lab`,
`lab-cilium` and `lab-three-control` from a lab run, and these from nowhere else. It cannot start another run, publish or push: its
job has a token that only reads the repository.

**The lab for some cluster patches only.** The rule can let a cluster patch go without the lab
that changes nothing but cert-manager, MetalLB or Traefik, also for a cluster that skips the
[releases before it](#since-which-release). It is built and switched off: every release
needs the lab. To switch it on, change one word of this
line in `lab_gate.py`, `ALWAYS` of `cluster` to `BY_COMPONENT` (its test and this line go with
it):

```python
NEEDS_LAB = {"cluster": ALWAYS, "node": ALWAYS}
```

Which components they are is `lab: false` in
[`bump-policy.yaml`](../bootc/upgrade/bump-policy.yaml). A component without the field needs the
lab, and so does every other change of the manifest. A release with an image always needs it.

**One more test for a release with an image.** The rule can ask for a hop
[on three control planes](#three-control-planes) too, as the last test of a release. [A minor](#what-a-minor-needs)
always needs it. For a node patch it is built and
switched off: nothing starts that test, no patch waits for it, and a red one holds nothing, while the
promotion says that it failed. A green one that somebody started by hand, with the inputs of
[the example](#three-control-planes) and on main, is in "What was tested" of the release. To switch it on, change
this line in `lab_gate.py` to `("node",)`:

```python
CONTROLS_FOR = ()
```

### What a WARN means for a release

A test can be green with a WARN in it, and no person reads the run before the release goes out. So for
each line that can be a WARN the question is: would a person have to read it? Where the answer is yes, the
run is no lab test of the release (`MUST_PASS` in `lab_gate.py`): it is red, it says why, and one more run
starts by itself.

| WARN | Stops a release | Why |
|---|---|---|
| `ceph-rollout`, in the hop that a sync makes first | no | that hop is not what is tested, and the sync looks at every daemon again. Everywhere else the line is red |
| `kubevirt`, after a sync: KubeVirt or CDI has not finished its own update | yes | the same. After a hop it is red anyway |
| `guest`: it stood still, or a migration failed, did not end, or had an unknown cause | yes | the guest is what the test is for. In a hop, a migration for a drain that a node refused is not one of these: see `pods` below |
| `guest`: nodes refused more migrations than there are nodes, or five migrations ended | yes | the first is more than the known race explains. With the second KubeVirt has deleted the older ones, with the pods of those that failed: nobody can say that all went well |
| `guest-log`: the console came late, and nobody read what the CPU limit of its container did then | no | it only says why lines were late. `guest` has the verdict |
| `sync-readiness`: the operator never checked the cluster | yes | the check did not happen |
| `selinux-label`: a label that the policy does not know | yes | something in the release needs a label that its policy lacks. The next run says the same: fix it in the next release. When the label does no harm, or the number of the boot says that it is of the older release, add a line for it to [`avc-allow.txt`](../bootc/tests/vm/avc-allow.txt) on main and start the test again by hand |
| `old-image`: nobody knows whether the new components run on the nodes with the old image | yes | the check did not happen, or not for every node, or a component did not come to run there in the time that it had. The line says which one, and why. A DaemonSet that comes only with the new image is here too: when that is meant, it goes on the list `LATE` |
| `old-image-avc`: a new denial on the old image, or the denials could not be read | yes | the new components do something that the policy of the older release does not allow. It lasts as long as the hop, and what it breaks may show nowhere else. When it does no harm, add a line `before vX.Y.Z:` for it to [`avc-allow.txt`](../bootc/tests/vm/avc-allow.txt) on main, with the candidate's version, and start the test again by hand |
| `old-image-unseen`: new pods of a Deployment that ran on no node with the old image, or too shortly | no | where the only pod of a Deployment runs is chance, so nearly every hop has the line. In a user's hop it may be another node: look there first when something fails on an old node |
| `component`: not on this cluster | no, but for Cilium on a cluster with Cilium | the promotion lists it as NOT TESTED |
| `component`: it is on this cluster, and no pod runs its new image (`k4all-metadata`, in every good sync) | no | the same: listed as NOT TESTED |
| `component`: which ones change could not be read (a hop) | no | the promotion lists it. `components` of each node still compares every version |
| `cni-service`, `cni-policy`, `cni-ingress`, `cni-guest`: not measured | yes | they are what the test with Cilium is for |
| `cni-agents`: an agent was replaced, and nobody saw it go, or nobody saw until when the new pod waited | in a sync | nobody measured how long a new pod waits on that node. It can be the fault of the lab, so the run is not red, and one more starts by itself. In a hop the control plane, from where the lab looks, reboots too, and `cni` says that the new agents run |
| `cni-new-pod`: no agent of Cilium went away | in a sync that moves Cilium's version | every agent must be replaced then. Else a release that restarts no agent is a good one |
| `cni-traefik`: the ingress stood still for more than 30 s and at most 300 s, while Traefik got a new image | no | it is the download of the image, and the ingress came back. The run's report has the number. For longer, or with the same image, `cni-ingress` is red |
| `etcd-members`, on three control planes: a member of etcd went away in a sync | yes, when a release waits for that test | nothing asked it to. The other two go on, and the next fault stops the cluster |
| `etcd-members`, on three control planes: nobody saw a member go away in a hop | yes, when a release waits for that test | every node reboots in a hop, so the check did not see what it is for |
| `etcd-pods`, on three control planes: the API called two members not Ready at the same time, or was not asked | no | `etcd-members` measures the members themselves, and has the verdict |
| `ceph-settled` | no | it says how long Ceph took. `ceph-rollout` and `ceph` have the verdict |
| `ceph-cordon`: a node was cordoned while Rook was at work, or nobody knows it | no | it only says why Ceph or the guest may have stood still. `ceph-hop` and `guest` measure that, and `ceph-rollout` says whether Rook got done |
| `ceph-crash`: a daemon of Ceph crashed after the guest was ready, or a node could not be asked | yes | the lab's cluster is hours old, so most likely the release has a part in it. In a hop it can also be the older release, whose daemons run until their node is drained, or a disk of the lab that was too slow: look at the time of the crash and at which daemon it was. If it does no harm and comes with every hop from that release, take `ceph-crash` out of `MUST_PASS` in `lab_gate.py`. One from before that is a PASS |
| `ceph`: a crash or a slow operation in its history | no | the operator lets an upgrade go with the same ones. The crash has its own line, `ceph-crash`. The slow operation says that a disk of the lab was slow |
| `ceph-hop`: Ceph was slow, CephFS was degraded for more than 60 s, or Rook replaced a mon | no | each has a limit after which it is red, or heals by itself, and `ceph` looks at the end |
| `ceph-sync`: slow, or over one of its other two limits | no | what a hop may not do either is red. For the other two limits nothing proves yet what is normal |
| `no-drain`: a pod that the cluster patch does not change was replaced or restarted | no | every good run has some. What a drain leaves (a cordon, an eviction, a restarted node) is red |
| `components`: not installed and not changed; or nothing changes at all | no | the first is no news; with the second `component` compares nothing, and that is no lab test |
| `images`: no check compared them | no | it is there in every run, and names them |
| `components` of a node: a status that is not in the manifest any more | no | a leftover in a status |
| `node`: it has no release annotation | no | `release` and `image` read the node itself |
| `avc`: denials before the sync, or in a boot of the older release | no | they are not of this release. Those that came to an old node after the sync of a hop are in `old-image-avc` |
| `systemd`: a failed unit from the list of known ones | no | each one has its reason in the list |
| `crio-bridge`: finished pods that ran on it | no | a pod that runs there is red |
| `pods`: a node refused the pod of a live migration (`UnexpectedAdmissionError`), and the guest runs in another one | no | KubeVirt tried again, and leaves the refused pod there. A node refuses it while KubeVirt replaces its `virt-handler`, and the operator drains the next node too early for that (k4all-operator #205). The run's report has the pod's name, and `guest` names the migration, and is a WARN when there are more of them than nodes. That holds only for a pod that the node refused before it ran. Any other failed pod is red, and any other migration that failed is a WARN of `guest` |
| `drain-blocked`, `approval-wait`: still so at the end | no | only in a hop that is red |
| `memory`, the golden disks, a stalled install | no | they tell of the lab |

### What a minor needs

Every node of every cluster goes through a minor, so it needs three green lab tests of its published files, whatever it
changes: the hops with Calico, the same with Cilium, and a hop on a cluster with three control planes (size
`lab-3control`). They run one after the other, and each starts by itself. Without one of them the promotion is red,
also when a person starts it by hand.

### A release that moves Cilium is tested twice

A cluster has one network, so one lab test says nothing about the other. A release needs two green
ones, first with Calico and then with Cilium, when, for a cluster on one of
[two older releases](#since-which-release),

- the release manifest changes `cilium` or `cilium-cli`; or
- it has another k4all-operator, and GitHub's comparison of the two operators says "cilium"
  somewhere, in the name of a file or in its change. The operator sets Cilium's values, so a new
  one can restart every agent with other settings. Tests, `docs/` and
  Markdown files do not count. A comparison that cannot be read, has 300 files (GitHub lists no
  more) or does not show the change of a file does count; or
- it has an image, and k4all's own files for it (`bootc/overlay`, `bootc/systemd` and
  `bootc/Containerfile`) changed something about Cilium: its name, or `lxc+`, the interfaces of its
  pods. The scripts there open the firewall for Cilium and restart its agents. The image is compared with the one that the nodes
  have on the older release. The rules are those of the operator. The release manifest is left out,
  because its entries are the first point.

Nobody has to do anything for it. `lab-candidate.yaml` starts the second run as soon as the first
one is green: one lab does one job at a time. When the first one took longer than 5 hours and 40
minutes, or somebody started it by hand, the next look does it. That comes by
[GitHub's clock](release-automation.md#githubs-clock), so it can be hours later. The
promotion says why there are two, with the names of the files, five at most, waits for both, and
names both in "What was tested" of the release. A release that has no change
about Cilium needs the first test only. If somebody tests it with Cilium all the same and that test
is red, it is not promoted.

The rule is `OF_CILIUM`, `OPERATOR` and `IN_THE_IMAGE` in `lab_gate.py`, next to `NEEDS_LAB`. It asks
often: nearly every release has one of the three. The word in a comment, or in a line beside
the change, is enough, which costs one more run. It does not see a change for Cilium that never says
its name, such as one in the operator's code for all charts, or in the packages of the image.

#### Since which release

A cluster can skip releases, and then gets at once what all of them changed. So a release is compared
with two older ones, and one of them is enough to need the test with Cilium:

- **the oldest release from which a cluster takes it in one step.** For a cluster patch that is its
  image release: v2.8.2 can follow v2.8.0 directly, so it brings the Cilium of v2.8.1 too, whatever
  it changes itself. For a node patch it is the oldest release that has one hop to it, as a rule its
  `minFrom`. For a minor it is the last node patch before it. A blocked release counts like any
  other: a cluster that has it stays on it until it takes the next one;
- **the Latest release.** Most clusters have it, and a release can take back what that one changed:
  the older one never had it.

So when a cluster patch moves Cilium, every later one on the same image needs both tests, and so does
the next node patch when its `minFrom` is that image. A cluster patch on the new image does not.

`steps_to()` in `lab_gate.py` asks `k4all-upgrade` itself which step a cluster takes, with the upgrade
graph that the candidate publishes: it has no rule of its own for that. `lab-candidate.yaml`, the
promotion and the status page all have the answer from there. For a look at one release:

```bash
bootc/upgrade/release-planner.py lab-since --graph upgrade-graph.json --version v2.8.2 --latest v2.8.1
```

The size, the workloads and `start` depend only on the class of the release. A sync starts from the
first of the two, the image release. So when Latest is a cluster patch and the next one is one too, a cluster
on Latest takes a way that no run takes. What moves on it moves in the lab too, except what the release
takes back. The hops start from both: one from the oldest release with one hop, blocked or not, and one from
the newest release or cluster patch, which is Latest.

## The restore test

A node patch or a minor, from v2.8.5 on, is promoted only after a backup of a node was restored with its
published ISO. The test is no lab test: it runs in one VM on a GitHub runner, and nobody has to start it.

1. It installs a node from the bootstrap ISO, and waits until the cluster is at rest: every component is
   Installed, every pod is ready, KubeVirt and CDI say that they are deployed, and two looks one after the
   other find the same workloads.
2. It changes what a user changes: it turns Virtualization on, sets `maxPods`, and makes a ConfigMap. Then it
   waits until the cluster is at rest again.
3. It runs `k4all-backup.sh` on the node, and takes the archive out of the VM.
4. It installs the same ISO on an empty disk, and puts the archive where the installer puts the backup that
   somebody chose there.
5. It compares the restored cluster with the one before the backup, when the first boot is over and once more
   five minutes later: every field of the ClusterConfig and of the ReleaseManifest, the state and the version
   of each component, the workloads and their images, `maxPods` and the kubelet of the node, and the ConfigMap
   with its uid.
6. It brings the restored cluster to a cluster patch that is newer than the ISO, and does steps 3, 4 and 5
   again. The second look comes after two minutes. A candidate has no such cluster patch yet, so the test makes
   one up, `vX.Y.999`: the release manifest of the image with another version.

A red test names each thing that differs, with its value before and after:

```
✗ setting nodes.kubelet.maxPods: 211 before the backup, 250 after the restore
```

A setting, the release and the ConfigMap must be right at the first look. A component, a workload and the node
get 15 minutes, because the operator may still work on them. When the test did not get as far as a restore, it
says that it says nothing about one.

**Its result.** [`restore-test.yaml`](../.github/workflows/restore-test.yaml) starts when the build of a tag has
ended, at the same time as the lab test, and takes 35 to 40 minutes, less than the lab test. The build does
not wait for it. It leaves the artifact `check-result-restore`, in the form of the other results: the check, the
release, the run, and the sha256 of the published files. The promotion takes the one of the newest run on `main`
for that release. Without it the release waits, and the status page says "backup test missing" or "backup test
failed". For a flake, choose "Re-run failed jobs". To start it by hand:

```bash
gh workflow run restore-test.yaml --ref main -f version=vX.Y.Z
```

Which release needs it is in `bootc/upgrade/release_planner/restore_test.py`, and the first one is `SINCE`
there. A cluster patch, an older release and a rehearsal need none. The ISO of any release, also of a rehearsal,
can be tested without a result:

```bash
gh workflow run vm-test.yaml --ref main -f restore=true -f iso_source=release -f candidate_version=vX.Y.Z
```

`-f restore_scripts=<commit>` puts the scripts of the restore of that commit over those of the image, to try a repair
without a build. Such a run says so, and says nothing about the release.

**What it does not test:**

- a cluster of several nodes, and how the other nodes join a restored one;
- the data on the disks of virtual machines. The installation clears the disk of the node, so a backup does not have it;
- the page of the installer where one chooses the backup;
- a cluster patch with other versions of the components than the image: the made-up one has the same;
- a backup of an older release. The unit tests of `deploy-operator.sh` have this case;
- a backup of k4all 1.x.

## The install scenario

`install` with a size installs one control plane and two workers (`lab-3node`, or `lab-3small` on a smaller lab)
or one (`lab-2node`), or [three control planes](#three-control-planes) (`lab-3control`), from the ISOs of a release, the Latest or the one in
`version`, and nobody touches them:

1. it downloads the bootstrap and the worker ISO, as they are published;
2. it installs all nodes at the same time and waits until the control plane is
   healthy and the workers have finished their first boot;
3. it joins the workers one after the other, as the README says:
   `generate_join.sh` on the control plane, `join_cluster.sh` on the worker;
4. when all nodes are Ready, it runs the node checks of the VM test on each.

The installers of the tests run without plymouth, the program of the boot screen. With it, some
installers stood still for ever where their console says `Starting
initrd-switch-root.service - Switch Root...` ([#363](https://github.com/gpillon/k4all/issues/363)).
The lab still looks for it. When a node's console ends there for 5 minutes, the lab
presses one key on the VM's keyboard. If the console does not go on within a minute, the lab
switches that VM off and installs the node again on a new disk, once. If that
install stands still too, the run is red and names it. An install that fails in
another way is never started again. Each step is a `WARN` in the job's log, a line
of `install_stalls` in `result.json`, and "Not a clean install" in the run's
report, also when the run is green; the consoles of the stalled install stay in
`nodes/NAME` as `*-stalled-1.log`. The scenario `smoke` does not do this: there
such an install still takes the whole hour.

From a checkout inside a runner VM, `lab-cluster.sh` does the same by hand and
leaves the nodes on:

```bash
export CLUSTER_DIR=$HOME/cluster GH_TOKEN=...
sudo bootc/tests/lab/lab-network.sh up
bootc/tests/lab/lab-cluster.sh up v2.7.6 lab-2node
bootc/tests/lab/lab-cluster.sh ssh worker1 sudo k4all-upgrade status
bootc/tests/lab/lab-cluster.sh down
```

The artifact `lab-install` has a directory per node, green or red: `nodes/NAME`
with the consoles and the log of the install, and `evidence/NAME` with the
journal and what the checks read. `evidence/control/etcd.log` is etcd's own log, its
last 20 MB, the newest file first, in a hop also from before the reboot. Each control plane has one. A node that
does not answer has its consoles only, and a control plane an empty `etcd.log`. The
scenario stops itself after 4 hours at most, or 5 with [Cilium](#a-cluster-with-cilium), because a
job that GitHub stops uploads nothing. To see it red, start it with `fault` = `no-join`.

## The hop scenario

`hop` tests an upgrade as an administrator does it in Headlamp: through the
operator's ClusterUpgrade, never with `k4all-upgrade run`. `version` is the
candidate, `start` the release to install (empty: the newest one before the
candidate; v2.7.2 or later, the first with a readiness report):

```bash
gh workflow run lab.yaml -f scenario=hop -f size=lab-3node -f version=v2.7.7 -f start=v2.7.6
```

With `start=both` one dispatch tests two hops: from the newest release or cluster
patch before the candidate, and from the candidate's `minFrom` in the graph. A
prerelease of a cluster patch and a blocked one are on no cluster, so they do not
count. Each hop is a job of its own, with the artifact `lab-hop-from-VERSION`;
with one lab the second waits for the first, and runs also when the first is
red. When both are the same release, there is one hop, as without `both`.

1. a GitHub runner finds the upgrade graph, cuts off what is newer than the
   candidate, and checks that the start release reaches it;
2. the lab starts the cluster from its [golden disks](lab-runner.md#golden-disks) of the start
   release, or installs it from the ISOs, as above (`fresh=true`: always).
   The runner VM serves the graph for the whole hop: every node (mode `manual`)
   and the ClusterUpgrade (`spec.graphUrl`) read that one;
3. it checks that every node runs the start release, and asks the operator for a
   readiness report, with a trial eviction of every pod. A finding that blocks
   ends the test here, because the hop would never end;
4. it sets `spec.targetRelease` and waits until the ClusterUpgrade has Succeeded.
   A node that is in HOLD, or that waits 15 minutes for an approval or a blocked
   drain, ends the test. Each time a drain was blocked is a line `drain-blocked` in
   the checks and in the report, with the reason and how long; a hop without one says
   `none seen`. A look without an answer from the API server ends the line and says so,
   and the 15 minutes start again. A short one is
   normal: a budget lets the pods of a node go one by one. A wait for an approval is
   a line `approval-wait`;
5. it runs the node checks on every node: the release, the digest of the image,
   one boot per hop and no other (the check `boots`), and what a fresh install has to pass. Then the
   cluster: a second readiness report, every node Ready and not cordoned, and no
   PodDisruptionBudget that would hold the next drain.

**The new components on the old image.** The bootstrap node hops first, and then syncs the release
manifest. From then on every other node runs the new components on the old image, until its own
reboot: with three nodes for some 10 minutes on the first worker and some 20 on the second. Nothing
waits for them: the operator may cordon the next node two seconds after the sync, and does not ask
whether every pod runs. So during the whole hop
[`lab-old-image.sh`](../bootc/tests/lab/lab-old-image.sh) asks the API server every 15 seconds for
the nodes, the pods and the release manifest, and writes down each look, also one without an
answer. It only reads, and nothing waits for it: the hop is the one that a user has. After the hop
[`lab-old-image-checks.py`](../bootc/tests/lab/lab-old-image-checks.py) judges the looks at each node
between the sync and its reboot. Every pod counts, but for the lab's own and those of Jobs:

- `old-image` judges what a DaemonSet or a Deployment has on a node as one, also when its pod is made
  again and again. It runs when it was Ready for 60 seconds without a break. A good new pod has more
  than that before the reboot. A program that starts and stops again and again mostly has less.
  - Red, with the component, the pod, the node and the reason: it was not Ready there for more than
    10 minutes in all. A DaemonSet that had a pod on the node before is not Ready as long as it has
    none. A node may reboot before that. So what has an error (a container that cannot be made, an
    image that cannot be pulled, a mount that fails, a pod that the kubelet refuses) is red after 2.5
    minutes since it last ran, when it still has the error at the end. A registry that is away at
    that moment is red too. A good pod takes up to 3 minutes, nearly all of it the download of its
    image.
  - A WARN and no PASS, when nobody knows: no look at the node for 2 minutes, because the API server
    gave no answer, the node was not Ready or the one who looks was gone; a node that took more than
    10 minutes to come back, or whose time with the old image is in no look; the cluster's warnings
    could not be read, and only they tell of a mount that fails; something did not come to run in the
    time that it had; a container that started again three times or more, and did not run for the
    last 200 seconds; or a DaemonSet that is new and came to a worker only with the new image, or
    whose new pod came to no worker before that. A user's node has no such component until its
    reboot.
  - Told in the line, and no reason for a WARN: something that did not come to run in less than 5
    minutes, when the same images ran on another node with the old image; a worker that kept the old
    pod of a DaemonSet until its reboot, when another one had the new pod; and a container that
    started again three times or more, and ran for the last 200 seconds. When the control plane is
    slow, healthy programs lose their lease and do that.
  - Not found: a program that runs for more than a minute each time, and starts again fewer than
    three times before the reboot, as it can be on the first worker; one that runs for more than 200
    seconds each time; and what stops for good less than 2.5 minutes before the reboot.
  - A component that may only be ready once the last node has the new image can go on the list
    `LATE`, with its reason, which the line then tells. The list is empty;
- `old-image-unseen`, always a WARN, names the other new pods that ran on no node with the old image,
  or had too little time there. The drain takes the pods of a Deployment away long before the reboot,
  on the first worker 1 to 8 minutes after the sync. So one that started again three times there is
  here too. Where the only pod of a Deployment runs is chance. A DaemonSet is here only when no worker
  has it at the end either: `traefik` runs on the control plane, so in the lab only on the node that
  hops first. With more control-plane nodes a user may have it on the old image;
- `old-image-avc` lists the SELinux denials on the old image since the sync, with the node, the time
  and what was denied. Not those of the old release's allow-list, nor those that the same boot had
  before the sync: they are the old release's own.

A cluster with two nodes has one such node, for about 10 minutes. The hop that a sync makes first has
the same checks, in `hop/`. The looks are in `evidence/cluster/old-image.jsonl`, and the cluster's
warnings at the end in `old-image-events.json`.

**A candidate that is not a release yet** needs its image and a graph with the
image's digest. The image has its version as the tag, or is the one of its rehearsal,
`rehearsal-vX.Y.Z`. When the registry has both,
[releasing.md](releasing.md#when-the-registry-has-both-images) says which one the lab takes:

- `graph` empty: the published graph, plus the candidate's entry in
  `releases.yaml` of the branch you start the workflow from, plus the digest
  that this image has now. Start it from the candidate's branch (`--ref`). A
  download of the release's own graph that fails is treated as "no release" too:
  the log of the job Release says which graph it took;
- `graph` = the https URL of a graph that has the candidate, for example the
  asset `upgrade-graph.json` of a prerelease. Never put a token in the URL: the
  public log prints it.

**With `workloads=ceph-vm`** (three nodes only) the cluster also has what is hardest to upgrade:
Rook/Ceph and a guest.

### A hop from a cluster patch

Most clusters have the newest cluster patch when a node patch comes. It has no ISO, so with `start` = a cluster
patch the job has two steps, on the same cluster:

```bash
gh workflow run lab.yaml --ref main -f scenario=hop -f size=lab-3node -f workloads=ceph-vm \
  -f version=v2.8.3 -f start=v2.8.2
```

1. The lab starts the image release of the cluster patch, from its golden disks when it has them, and syncs the
   cluster patch: [the sync scenario](#the-sync-scenario) with `via` = `operator` and all its checks. With Ceph
   and a guest it waits for both after the sync. The cluster stays on.
2. The hop goes on from what the sync left. Its state "before" is taken there: the versions, the images and the
   budgets that the hop is compared with, the SELinux denials that are not new, and the time from which the
   guest may not be silent. A silence or a migration of the guest during the sync is a matter of the sync.

The report says how long each of the two took. When the first step is red the hop does not begin, and the outcome
is `error`: that says nothing about the candidate. A green hop whose result does not say that the sync was green is
`error` too. The lines of the sync are in `sync/` of the artifact, as a run of `sync` has them. A graph of your
own (the input `graph`) needs the digest of the image release too.

`fault` breaks the hop, never the sync. `no-join`, `lost-vmi` and `old-image` would break the cluster of the
sync too, so they are refused: start the hop from a release for them.

### Ceph in a hop

Rook/Ceph is turned on in the ClusterConfig, on a blank second disk of each node. During the hop its
status is read every 10 to 15 seconds from the mons on the nodes, also while the API server is away.
The same look asks the API server what Rook does, which nodes are cordoned, and what the upgrade waits for.

| Check | Red | WARN |
|---|---|---|
| `ceph-hop` | during the hop Ceph was in a state that the reboot of one node does not explain, or in a passing one for too long: see below | Ceph was slow for a while, CephFS was degraded for more than 60 seconds, or Rook replaced a mon |
| `ceph-rollout` | after 30 minutes Rook is not done: a daemon has not the versions of the release, does not run or, for a mgr, is not there; Ceph counts another version, or its count could not be read; or the CephCluster is not `Ready` in its last change. The line names the daemon, and what Rook's log says of it since Rook began again the last time | never |
| `ceph-settled` | never | Ceph did not get there in time. Else it says how long after the end of the hop, at most, every daemon had its version and Ceph was healthy |
| `ceph-cordon` | never | a node was cordoned while a CephCluster was `Progressing`: which node, what Rook did, and for how long both were so. Or the API server never said it |
| `ceph` | after the hop Ceph is not healthy, by a look of Rook's that is newer than the last reboot, or a node has no OSD | a crash or a slow operation in its history |
| `ceph-crash` | never | a daemon of Ceph crashed after the guest was ready, also when it is back and all is well; or a node did not list its crashes |

**When the hop ends**, Rook may still have daemons of the old Ceph to replace, one at a time, and a
node check would find one that is not ready. So the node checks start only when Rook is done, and Ceph
is healthy after that. Rook has 30 minutes: it needs up to 10 when it replaces every daemon, and waits
up to 10 more for one mon that is away or one OSD that may not stop yet. A daemon that it leaves behind makes
`ceph-rollout` red, and Ceph can be healthy all the same. Ceph has 10 minutes, from the last
daemon's move, or from the end of the 30. One that is not healthy then makes `ceph` red, also when it
recovers during the node checks. One that was healthy is looked at again after them. When the scenario
has no more time for the wait, `ceph-settled` is a WARN that says so, and Ceph has its 10 minutes after
the node checks. A hop that did not end has no such wait.

**`ceph-cordon`** compares two things that the looks saw: a node with a cordon, and a CephCluster that is
`Progressing`. It is a WARN when Rook was at work before the cordon came. When k4all's operator had waited
for Rook before that cordon, the line has for how long, and what the operator said last: so a wait that
came to its end is told from one that was not there. The drain also moves Rook's
operator, which then looks at every daemon once: work that begins after the cordon is in the line, and
the line is a PASS. The phase stays `Progressing` until Rook is done, also while its operator is away in
a drain. A CephCluster that has no phase gives no line.

**What `ceph-hop` lets pass:**

- HEALTH_WARN for what the reboot of one node does, and for nothing else: `EXPECTED` in
  [`lab-workload-checks.py`](../bootc/tests/lab/lab-workload-checks.py) is the list;
- HEALTH_ERR only for the seconds in which CephFS has no MDS, because a drain stopped it;
- mons that elect a leader, and so have no quorum, for 60 seconds at a time. The line says when that
  was. Never a quorum of fewer than two mons;
- an inactive placement group for 60 seconds. Never one that is down, and never fewer than two OSDs;
- CephFS that is degraded while another MDS takes over: a WARN after 60 seconds at a time, red after
  180. Each time counts by itself, whatever the number of nodes or hops;
- no minute that nobody saw.

For a whole hop there is a limit too: 60 seconds without a quorum for each node, and 60 of what passes
else. That is 180 seconds for a hop of three nodes, and twice that for a path of two hops. A good hop in
which slow nodes make Rook replace every mon needs about 100 of them. How often the mons elect has no
limit, because Rook may replace a mon: it does so when a node is away for more than about 10 minutes, and
the line then names both mons and how long each was away.

How exact that is: a look is 12 to 15 seconds after the last one, so a shorter state may not be seen, and
a green `ceph-hop` does not say that there was none. The limit for one time counts from the first look that saw
the state to the last one, so it may have been up to two looks longer. The limit for the whole hop counts until
the next good look. For CephFS the line has both numbers, as in "for 28 to 54 s", or "for 20 s or more" when the
first look already saw it. For a lost quorum it has the longer one, "for 39 s at most". Each mon is asked for its own state too,
so one that is outside the quorum is not taken for a lost quorum. The line names the looks in which a mon
was electing or joining, or the mons did not agree on their quorum; they have no limit. Slow operations or
a clock skew that pass are a WARN: they tell of the lab, not of the release.

`ceph-hop` is also red when the list of the nodes is empty ("the nodes could not be read"), because its
limits count them. The list is the lab's own file `nodes`, written when the cluster is created.

Ceph itself tells of a crash (`RECENT_CRASH`) up to ten minutes later. So the lab also reads the names of
the crash dumps on each node, which have the time.

### The guest in a hop

KubeVirt runs in software emulation, with a small guest whose data disk is on Ceph. After the hop the check
`guest` wants the same VirtualMachineInstance, with the same boot id, and a live migration that went well:

- **It has to move.** The guest prefers the bootstrap node, which the operator drains first, and KubeVirt's
  own update starts only once that node has the new release. So a drain has to move the guest at least once.
  When the scheduler puts it elsewhere, the update may move it before its node is drained: `guest` is then a
  WARN, "no drain had to move it".
- **The migrations.** After the hop KubeVirt and CDI get 20 minutes to finish an update of their own (the
  check `kubevirt`), which migrates every guest once more. `guest` lists the migrations with their causes, a
  drain or KubeVirt's update. The last one must be good. One that failed before is a WARN, unless a node
  [refused](#what-a-warn-means-for-a-release) it, and that at most as often as there are nodes. KubeVirt keeps
  only the five newest migrations that ended: with five in the list an older one may have failed, so that is a
  WARN too.
- **It never stands still.** The guest writes a line on its console every 10 seconds, and may never be silent
  for more than 45, from its start to the end of the test. It writes new bytes to its disk each time, and must
  read them back from Ceph, twice.
- **It never boots again.** A guest that was shut down and started again is red.

The node's log can get the lines of the console late, while the guest runs. So each line
has the guest's uptime too, and a silence counts only when both know of it: the times of
the log and the uptime. When lines came late the check `guest` says how many, by how many seconds
and when, and it stays a PASS. What else can happen to the two clocks:

| What | `guest` in a hop |
|---|---|
| the guest is paused, or its disk hangs, for more than 45 s | red, whether the uptime stops meanwhile, goes on, or makes up for it later in one jump |
| one after the other, for more than 45 s together | red, when the uptime stops or goes on. When it makes up for it later, it can be a PASS that tells of late lines |
| the log comes back, and only the first of the late lines are there yet | no verdict: the lab looks again. A silence counts when the line that ended it is more than 60 seconds old. This holds for a sync too |
| the lines still do not come at the end | red after 400 seconds: nobody knows whether the guest runs |
| from some line on, the log is behind until the end | red: it looks like a pause |
| the uptime jumps ahead, and the log has a line every 10 seconds | PASS, and the line has the seconds |
| the guest boots again, so its uptime starts at 0 | red, by its boot id |

The container that logs the console may use 1.5 % of a CPU. When it has used more, the kernel
stops it until it has waited for that, and the lines wait too. So each look at the node where the
guest runs also reads the container's `cpu.stat`. When lines came late, or the guest was silent
for more than 45 seconds, the result has the line `guest-log` with the longest such time and for
how long the CPU limit held the container then. About as long as the lines were late: it was
the limit. Much shorter: it was something else. The line is a PASS, or a WARN when nobody read
it, and never red. It helps most when `guest` is red, because that can be the log alone.
A guest that booted again has no such line: `guest` says that it did.

A cirros guest that a person makes for a test of their own needs a cloud-init disk (`cloudInitNoCloud`, also
an empty one). Without it the guest looks for its data for about 16 minutes before its SSH server starts.

### The evidence of a hop

Every hop tells the least free memory of the machine that runs the nodes
(`memory`; a warning under 2 GiB). `evidence/cluster/samples.jsonl` has every
sample, also of the free disk, of that `cpu.stat` (`log_cpu`), and of Rook (`rook`: the nodes that are
cordoned, of each CephCluster the phase and how many daemons run which version of Ceph, and what the
ClusterUpgrade says it waits for; `null` when the API server did not answer), and `console.log` all that the guest wrote. `ceph-logs/` has the logs of the
mons, the MDS and Rook's operator of each node, also of the pods that a drain deleted.
`rook-logs-before.txt` and `rook-logs-after.txt` list the log files that Ceph's tools leave
on each node, in `/var/lib/rook/rook-ceph/log`: before the hop or the sync, and at the end of
the checks of Ceph after it. A hop that a sync makes first from golden disks has its own
two, in `hop/evidence/cluster`. They have names, sizes and times only, because such a log
can hold keys. No check reads these lists, nor etcd's log.

The artifact `lab-hop` has what `lab-install` has, and `evidence/cluster` with
the ClusterUpgrade, the readiness reports and the budgets. `graph-server.log`
says which node read the graph, and when.

In the job's log, `waiting: ceph: ...` is a try that is made again, and no verdict.

### A hop that is broken on purpose

To see it red, use `fault`: `stuck-pdb` must end before the hop, `failed-unit`
after it, in the node checks of one worker. A scenario refuses a fault that it
does not have. A run with a fault, of any scenario, is never green. When the check that
the fault is for was good, the job fails with "the fault NAME broke nothing". When that check
gave no verdict, because the run ended before it, the line is "the fault NAME proved
nothing", next to the line with the reason. Why the check is red is not looked at: read its
line. With `ceph-vm` there are three more, and each must turn exactly one check red:

- `ceph-unhealthy`: after all checks of the hop, one OSD stops, and Ceph is
  looked at once more. `ceph` passes the first time and fails the second;
- `lost-vmi`: the hop starts with a guest that a drain shuts down, and that nothing
  starts again. Only `guest` fails. Its volume is `ReadWriteOnce`, so it cannot migrate:
  KubeVirt's update leaves such a guest where it is, whatever the order of the nodes;
- `old-image`: on the worker that hops last, a directory in `/run` that `virt-handler` mounts is
  a link to itself. The `virt-handler` that runs keeps what it has, and the new one cannot start.
  After the reboot `/run` is new, so the hop ends well, and only `old-image` fails. Its line can
  name the other worker too: a DaemonSet replaces one pod at a time, so behind the broken one
  that worker gets its new `virt-handler` only with its own reboot. KubeVirt ends its update some
  minutes after the hop and then moves the guest. The guest may run on every
  node but the broken one, or its drain would have no end. The start release and the candidate
  must have another KubeVirt, else the fault breaks nothing, and the run says so.

## The sync scenario

`sync` tests a cluster patch: a release with a new release manifest and no OS
image, so no node reboots. `version` is the cluster patch, `start`
the release to install (empty: the image release of the cluster patch), and
`graph` the https URL of an upgrade graph that lists the cluster patch (empty:
the `upgrade-graph.json` of the cluster patch's own release):

```bash
gh workflow run lab.yaml -f scenario=sync -f size=lab-3node -f version=v2.8.1 -f start=v2.8.0
```

A cluster patch can be tested before it has a GitHub release: put its manifest and a graph
on a branch, and give the graph's raw.githubusercontent.com URL. No check looks for a
release or an image of that name. Five conditions:

- always pass `graph`: without it the job Release looks for the release's own graph, and
  fails;
- the manifest is the cluster patch's own, stamped with its version
  (`bootc/upgrade/release-path.py stamp`). One that changes no component passes, and says
  little;
- it pins the kube-vip version of the image release (v1.3.3 for v2.8.0), or the node
  refuses it;
- add the entry in `clusterPatches` by hand to the published graph: `version`, `imageRelease`,
  `manifest` (the https URL) and `manifestSha256`, of the stamped file;
- after a new push wait 5 minutes: raw.githubusercontent.com caches, and an old file does not
  have the new sha256.

The control plane fetches the manifest from that URL itself, and the lab's firewall lets it.

The input `via` is who asks for the sync. The control plane's `k4all-upgrade` does it
each time:

| `via` | How it is asked | Started, and done | Red |
|---|---|---|---|
| `command` (default) | what a person does on the control plane: `k4all-upgrade run --yes --to VERSION` | the tool runs in the foreground; done with exit code 0 and `state.json` | a HOLD, a refusal, or not over after 115 minutes |
| `operator` | `spec.targetRelease` of the ClusterUpgrade, as in Headlamp | done when the operator says `Succeeded` with `currentRelease` VERSION and `state.json` says the same | the operator says `Failed`; a refusal; not started after 15 minutes, with what holds it; a HOLD of the tool that the operator does not report within 5 minutes; not over after 115 minutes |
| `timer` | nobody asks: every node gets `mode: auto` and a window that is always open | `k4all-upgrade.timer` starts it: every 15 minutes, up to 2 late. The limit is 35 minutes, two passes; then 115 minutes to end | as above; the timer is not active, or it did not fire after the lab set `mode: auto` |

With `timer` the lab never starts the timer's unit: `systemctl start
k4all-upgrade.service` would do the same work at once, and would not show that the
timer does it. Its time counts from the first look (every 10 seconds) that sees the
sync; the line `sync` says how long the timer took. A prerelease (v2.8.1-rc.1) is
refused with `timer`, before a lab is used: the tool takes one only by its name.

1. a GitHub runner reads the graph and refuses what the lab cannot test: a
   version that is not a cluster patch or is blocked, a start release that does
   not reach the image release, a manifest that does not have the sha256 of the
   graph;
2. the lab starts the cluster from its [golden disks](lab-runner.md#golden-disks) of `start`, or
   installs it from the ISOs, as a hop does (`fresh=true`: always). When `start` is not
   the image release, the steps and all the checks of the hop scenario take the
   cluster there. Then the image release needs no ISO, only its digest in the
   graph. A red check of the hop makes the run red, and the sync still runs; a hop that
   did not end stops the test;
3. it notes the boot, the booted image and the time of every node, asks for the
   sync, and waits for its end. With `command`, while the tool says that it cannot start yet, it
   is run again. A manifest that the tool refuses ends the test. The exit code
   and the tool's `state.json` must agree;
4. it checks every node and the cluster.

| Check | What it wants |
|---|---|
| `boots`, `no-reboot` (each node) | no boot since the sync started; the boots of a hop before it do not count |
| `image` (each node) | the same image and deployment as before the sync, and it is the image release's; nothing staged |
| `release`, `node` | every node still runs the image release |
| `cluster-release` | the ReleaseManifest and `k4all-upgrade status` name the cluster patch |
| `operator-release` | the ClusterUpgrade says `currentRelease` = the cluster patch and `nodeRelease` = the image release |
| `no-drain` | no trace of a drain since the sync started: no cordon and no eviction in the events of the cluster, no node cordoned at the end, no pod that says it was evicted. It says how many pods are unchanged, and how many were replaced, by component. A WARN, with the pod, its component and what happened: a pod of a component that the cluster patch does not change, or of none that is known, was replaced or restarted. With a new k4all-operator in the cluster patch the line says that it can have replaced the pod: the operator's own manifests can change a component that keeps its version. A WARN too: the sync is over an hour old, and its first events are gone |
| `images` | always a WARN: the images that no check compared, by name |
| `cluster-sync` (control plane) | the tool's state: this sync is done and applied |
| `sync-status` (each node) | no sync in progress and no HOLD |
| `sync-asked` | on the control plane, the way of `via` started the sync, and no other: by the `mode` in the tool's state |
| `sync-readiness` (`operator`, `timer`) | the operator checked the cluster for this cluster patch before the sync. A WARN when no such report was seen |
| `sync-timer` (`timer`) | when the timer fired |
| `manifest`, `component`, `components` | the version and the `image` of every component in the cluster's manifest, and the version that the operator installed, are those of the cluster patch's manifest |
| `avc` (each node) | no SELinux denial since the sync started that the allow-list does not have. A label that the policy does not know is a WARN, `selinux-label` |
| `evidence` | every fact that the checks read was read |

`cluster-sync`, `no-reboot`, `boots` and `manifest` are the checks of the VM test's sync job
([`node-checks.py`](../bootc/tests/vm/node-checks.py)). And the checks that a hop ends with too: `readiness-after`, `pods`, `systemd`,
`nodes`, `pdb` and so on.

With `workloads` = `ceph-vm` (and three nodes) the cluster gets Rook/Ceph and the guest
of the hop scenario before the sync, on the image release: after the hop, if there is
one. Golden disks have Ceph and KubeVirt already, so there a hop goes with them: it starts
when both are healthy. As in the hop scenario, its node checks wait until Rook and Ceph are
done with it (`ceph-rollout` and `ceph-settled` in `hop`), and the operator's readiness
report for KubeVirt too (`ceph` and `kubevirt`). Only `ceph` can be red, and the run's
report has the WARNs. The guest comes after it
all the same, and what Ceph does during the hop is for the hop scenario to judge.

In a sync no node goes away. When the cluster patch changes Rook or Ceph, Rook restarts
the mons, mgr, MDS and OSDs one by one; else nothing may touch Ceph. Only what is surely
wrong is red. For a release that is not enough: see
["What a WARN means for a release"](#what-a-warn-means-for-a-release).

| Check | Red | WARN |
|---|---|---|
| `ceph` | not HEALTH_OK, or an OSD missing, 10 minutes after Rook is done | a crash or a slow operation in its history |
| `ceph-crash` | never | a daemon of Ceph crashed after the guest was ready, Ceph counts more crashes than there are dumps from before that, or a node did not list its dumps or is not in the list |
| `guest` | another guest or another boot than before the sync, shut down, a round of its disk that failed, or silent at the end | silent for more than 45 s in between; a migration that failed or is not KubeVirt's own update; five migrations that ended, so an older one may be gone |
| `ceph-rollout` | as in a hop: Rook is not done after 30 minutes. `component` is then red too, for the image of the daemon | never |
| `ceph-settled` | never | `ceph-rollout` or `ceph` did not get there. Else it says how long after the end of the sync, at most, every daemon had its version and Ceph was healthy: the sync may be over before Rook is done with the daemons. The time includes the wait for Rook's next look at Ceph |
| `kubevirt` | never | KubeVirt or CDI has not finished its own update after 20 minutes |
| `ceph-sync` | what `ceph-hop` makes red, but for `FS_DEGRADED` | Ceph was slow for a while; a mon or an OSD away for more than 300 s at a time; any warning of Ceph when the cluster patch does not change Rook or Ceph |

A good sync stays far inside the limits of a hop, so one that breaks them is red. The other two limits
of `ceph-sync`, how long one daemon is away and any warning when Ceph is not changed, are only a WARN:
nothing proves yet what is normal there.

What the checks do not see:

- a component that the cluster does not have is a WARN, and `NOT TESTED` in the
  report of the run, also when it is green: "not installed, not
  compared". A lab cluster has Calico or, with `cni` = `cilium`, Cilium, never both, and Rook
  only with `workloads` = `ceph-vm`. A hop writes the same lines, `component`;
- the images of the pods are compared only for components whose image tag is
  their version (`IMAGES` in
  [`lab-sync-checks.py`](../bootc/tests/lab/lab-sync-checks.py)). The line of any
  other component says so. The Helm values and the digests of the images are not
  compared;
- an eviction that somebody asks the API for leaves no event: `no-drain` sees it mostly
  as a pod that was replaced, which is only a WARN: a pod may restart by itself, and a new
  operator may roll the pods of others. Beside a component that changed, in the same namespace, a replaced pod is
  not even a WARN: Rook, for one, makes the pods of other components;
- nobody watches the nodes during the sync: `no-drain` knows a cordon only by its event, or
  when it is still there at the end. One that ended before the kubelet reported it (every
  10 seconds) is not seen;
- a node installed from an ISO has the tag and the digest of one architecture,
  not the graph's index digest: there the image is known by its tag.

To see it red, use `fault` = `wrong-sha256`: the nodes get a graph with another
sha256 of the manifest, and the test must end with the tool's refusal. Only the
sync itself fetches the manifest: `k4all-upgrade plan` does not see the fault, and
a tool before v2.8.0 knows no cluster patch. So with a hop first the refusal comes
after the start and the hop, about 45 minutes with an install; on the image release
it comes right after the start.

`fault` = `hold` (with `workloads` = `ceph-vm`) tests a real blocker. The operator's check
for a cluster patch looks at the cluster only: a node that is not Ready, and a Ceph that
is not healthy. A PodDisruptionBudget holds a drain and never a sync, and the tool itself
refuses a node that is not Ready before it reads the operator's word. So an OSD stops
after the image release is healthy, and the sync is asked for by `via`. The line `held`
is a PASS when the sync is held for Ceph and the cluster still runs the image release two
minutes later, and `sync` is then red, as with every fault. When `held` is red the blocker
did not hold the sync, or something else did: there is then no verdict of `sync`, and a
second line says that the fault proved nothing.

The fault never starts the OSD again: the cluster stays broken until the job deletes its
VMs. So `hold` is only for a cluster that is thrown away.

`via: operator` is the normal way: `targetRelease` names the cluster patch, and the operator
checks before it asks the node. With `command` and `timer` nobody asks the operator, which
checks for a new release every 30 minutes, and for a prerelease never by itself. There `hold`
uses a workaround, which no user needs: it sets `targetRelease` together with
`paused: true` and asks for a check. A paused operator reports, writes its verdict on the
sync node, and asks no node. Both stay set.

A prerelease cluster patch (v2.8.1-rc.1, the rehearsal of one) is synced only by
its name. With `command` and `operator` the scenario names the cluster patch, so it needs no other input.

The artifact `lab-sync` has what `lab-hop` has. `evidence/cluster/run.txt` has
every answer of the tool, `evidence/NAME/*-before*` the facts from before the
sync, `sync-graph.json` and `k4all-release.yaml` what the nodes were given, and
`hop` the evidence and the `result.json` of the hop.

## A cluster with Cilium

k4all's network is Calico, or Cilium when the admin chooses it in the installer. `install`,
`hop` and `sync` test the second one with the input `cni`:

```bash
gh workflow run lab.yaml -f scenario=sync -f size=lab-3node -f workloads=ceph-vm -f via=operator \
  -f version=v2.8.1 -f cni=cilium
```

The lab chooses as an admin does: it installs the first node with the kickstart of the bootstrap
ISO, in which `--cni=calico` and `"cni": {"type": "calico"}` say `cilium`. The other nodes learn
it when they join. If the kickstart of a release does not have these two words exactly once, the
run is red and installs nothing. Without the input the cluster has Calico. The run's name has
", with Cilium", and `cni` is in its `result.json`.

Such a cluster runs Cilium's agent and Cilium's own Envoy on every node. The agent does the work
of kube-proxy, which still runs beside it. An address of a Service or of the ingress is Cilium's
work too, and MetalLB is not there. When an agent restarts, traffic that is not Envoy's goes on:
the kernel has it. A new pod on that node waits.

cilium-operator has two pods that never share a node. While the first node is alone, k4all-operator
v0.8.1 and newer run only one. An older one (k4all v2.8.0 and before) makes both, and the second is
Pending: the test of the install lets that one go by. When a second node has joined, both must run.

Before the hop or the sync, `cni-probes.yaml` puts one pod on each node, which asks once a second
for as long as the test takes. These checks come from there, and from the cluster at the end
([`lab-cni-checks.py`](../bootc/tests/lab/lab-cni-checks.py)):

| Check | Red | It tells |
|---|---|---|
| `cni-first` | right after the install, before all else, and for 8 minutes: the same as `cni`. The run then ends at once, and does not wait for what needs a network | as `cni` |
| `cni-before` | a probe has no answer on a node before the test, 10 minutes long, or a path that the HTTP rule forbids is not refused | |
| `cni` | 15 minutes after the hop or the sync: an agent or an Envoy does not run on every node with its newest version, one of the two pods of cilium-operator does not run, an agent's own `cilium-dbg status` is not OK, the component `cilium` is not Installed or `calico` not Skipped, or there is a pod or a DaemonSet of Calico | the version of the agents, and whether kube-proxy runs |
| `cni-service` | a Service does not answer on a node at the end | how long it stood still, on each node |
| `cni-policy` | the same for a pod behind an HTTP rule of a CiliumNetworkPolicy: that is the traffic that goes through Envoy. And a path that the rule forbids was answered, once is enough | the same, and how long Envoy did not refuse that path |
| `cni-ingress` | the same for the ingress, asked from outside at the address of each node where Traefik runs. That is the control plane | the same, for these nodes |
| `cni-guest` | the same for the guest | the same; WARN without a guest |
| `cni-new-pod` | a pod that was made on a node when its agent went away never got Ready, or was seen waiting for longer than the limit | how long it waited from then on, on each node; WARN when no agent went away, or when nobody saw one go |
| `cni-agents` | never | whether each agent that was replaced was seen going away, and the pod that was made then until it was Ready; WARN when not, for each node |

For the forbidden path only Envoy's own answer, 403, is good. No answer is no proof that the rule
holds: it counts as a stop. Any other answer comes from the pod behind the rule, so the rule was
open.

Every probe must have looked from the beginning of the test to its end. A log that begins or ends
more than 30 s off, or has a gap of that length, is red: nobody knows what was in that time. In a
hop only a node that is away may leave a gap.

The times have limits too (`LIMITS` and `HOP_LIMIT` in `lab-cni-checks.py`), and a longer one is red:

| Check | In a sync | In a hop |
|---|---|---|
| `cni-service`, `cni-ingress`, `cni-guest` | 30 s | 300 s |
| `cni-policy`, through Envoy | 300 s | 300 s |
| `cni-new-pod` | 300 s | only told |

**In a sync** the short times are some seconds, and the long ones half a minute to two and a half minutes. Nearly all of the long
times is the download of the new images. An Envoy is stopped before the image of the next one is there, and a
node downloads one image after the other. So these limits are about the line of the lab as much as about
Cilium. A run that is red for them alone says in the journal of the node (`evidence/NAME`, `Pulling image`)
which of the two it was.

**In a hop** a node that reboots takes its own traffic and its probe with it. So the time in which nobody
looked on that node does not count, but it may be 600 s at most. It is not the reboot alone: before the node's
Cilium agent is back no pod starts there, and so no probe. In a good hop the traffic stands still for less than
a minute, and a node is away for two to four minutes.

Traefik is replaced like Envoy: the old pod goes first. A k4all release with an image brings Traefik's with
it, a cluster patch does not. So when a sync changes Traefik's image, the ingress may stand still for up to
300 s, and for more than 30 s there is a WARN of its own, `cni-traefik`, with the number and both images.

What a cluster with Cilium does not have in these tests:

- Calico and MetalLB. A component that the release changes and this cluster does not have is a
  WARN of `component`, "NOT TESTED", as everywhere. The run with Calico has them;
- a Service of type LoadBalancer: no lab cluster has a pool of addresses, with either network. So
  neither Cilium's announcements (L2, BGP) nor its pools are tested;
- Cilium's encryption, Hubble and ClusterMesh, which k4all does not switch on by itself;
- the switch of a cluster from one network to the other
  ([networking.md](networking.md#the-cni-on-a-node-k4all-cni-switch-from-v280)): every lab cluster
  keeps the one that it was installed with.

How long a run with Cilium takes, on three nodes:

| Run | About |
|---|---|
| install, without Ceph and a guest | half an hour |
| sync with Ceph and a guest, from golden disks | half an hour, of which the sync 6 to 9 minutes |
| the same, without golden disks | an hour |
| the same, without golden disks, broken with `cilium-agent` | nearly two hours: the operator gives up after 48 minutes |
| hop with Ceph and a guest, without golden disks | 80 minutes, of which the hop half an hour |
| hop from a cluster patch with Ceph and a guest, from golden disks | an hour: half for the start and the sync, half for the hop |

When an agent does not run, `evidence/cluster/cilium-agents.log` has its last 200 lines.

To see it red, use `scenario` = `sync` and `fault` = `cilium-agent`: before the sync, the last
worker gets a setting for its agent that Cilium refuses (a `CiliumNodeConfig`). The agent that runs
goes on, and the next one cannot start. So a sync that moves Cilium leaves that node without an
agent, and `cni` must be red. With a cluster patch that does not restart the agents nothing breaks,
and the run says so: "the fault cilium-agent broke nothing".

## Three control planes

`install`, `hop` and `sync` with `size` = `lab-3control` have a cluster of three control planes and no
worker. The API has an address of its own, 10.213.77.10, which
[kube-vip](networking.md#kube-vip-what-k4all-writes) gives to one of the three. This is the hop that a
release with an image is tested with:

```bash
gh workflow run lab.yaml --ref main -f scenario=hop -f size=lab-3control -f workloads=ceph-vm \
  -f version=v2.8.3
```

It starts from the newest release with an image before the one in `version`. A sync has the same inputs as
with `lab-3node`. `cni` = `cilium` works too. The run's name has ", on three control planes".

The lab installs it as an admin does: the first node with the kickstart of the bootstrap ISO, in which
`--ha=none` says `--ha=kubevip --api-control-endpoint=10.213.77.10 --api-control-endpoint-subnet=24` and
`"ha": {"type": "none"}` says `kubevip`. The other two have the ISO for control planes, as it is published, and join one after the
other with `generate_join.sh control` and `join_cluster.sh`. If the kickstart of a release does not have
these two words exactly once, the run is red and installs nothing.

When an installer gives up, the job's log has the end of Anaconda's log, and `nodes/<name>/installer.log` of
the evidence has all of it. An install that is well leaves none.

k4all lets pods run on its control planes, so Ceph, KubeVirt and the guest are on them. It needs
[the machine of `lab-3node`](lab-runner.md#minimum-size). There are no golden disks of it: they would serve
one run of each release, and the install and the joins are part of what this layout tests.

From before the test until the cluster is whole after it, a program on the machine of the lab asks once a
second ([`lab-control-look.py`](../bootc/tests/lab/lab-control-look.py)):

- the API at its address: does it answer (`/version`), and is it ready (`/readyz`);
- each node at its own address: is it on (a ping), does etcd listen (port 2379), is its own API server ready,
  which reads etcd through that member, and does the ingress answer.

It is on no node, so no reboot takes it away. These checks come from there, and from the cluster
([`lab-control-checks.py`](../bootc/tests/lab/lab-control-checks.py)):

| Check | Red | It tells |
|---|---|---|
| `controls-first` | right after the install, for 8 minutes: the same as `controls`. The run then ends at once | as `controls` |
| `controls-before` | one of the looks has no answer before the test, 10 minutes long | |
| `controls` | 10 minutes after the hop or the sync: there are not three Ready control planes and three healthy voting members of etcd, kube-vip does not run on each with the version of the release, the ClusterConfig does not say kube-vip with this address, or no node has the address. What nobody could be asked for is `not known`, and red too | the version of kube-vip, and which node has the address |
| `api-address` | the API gave no answer at its address, or was not ready there, for more than 40 s at a time, or it is not back at the end | the longest time of both, and how many times it stopped |
| `etcd-members` | two members were away at the same time for more than 3 s. Or one went away while another one was back and not up to date yet: the next node did not wait for etcd. Or at the end one is not back, or runs and the API server of its node is not ready | how long each member was away, how long it ran without a quorum, and how long it was slow; WARN when one went away without a hop, or when nobody saw one go away in a hop, which reboots every node |
| `ingress-nodes` | the ingress at one node stood still for longer than its limit, a node was off for more than 600 s, the ingress of two nodes stood still at the same time for more than 60 s, or it is not back at the end | the longest time at each node |
| `etcd-pods` | never | from when to when the API called the pod of each member not Ready; WARN when two were not Ready at the same time, or when the API was not asked |

A look that nobody made for more than 30 s is red in the three about the address, etcd and the ingress: nobody
knows what was in that time. A shorter pause is accepted, and no check tells it. A stop of the etcd port of up to 3 s is
one look that failed on a busy machine, and no member that went away.

`etcd-pods` comes from the API, which a second program asks every 5 seconds through any node that answers. It
is what the operator can see: the kubelet of a node that reboots says nothing, so its pod stays Ready for a
while longer than its etcd runs. The rows are in `control-ready.txt`. `control-kubelets.txt` says which API
server the kubelet of each node asks.

**Where the limits come from.** kube-vip's lease lasts 15 s and the others try every 2 s to get it, so
another node has the address after 18 s at most, and etcd may need a new leader too. 40 s is twice
that, and less than the 50 s after which Kubernetes calls a node NotReady that cannot reach the API. The
ingress of one node may stand still for 30 s. In a hop, or when Traefik gets a new image, for 300 s, as
[with Cilium](#a-cluster-with-cilium), and the time in which the node is off does not count.

**A member that runs is not away.** With the other two away, it has no quorum: it runs, and it answers nobody.
`etcd-members` says so, and for how long, and not that it is gone or slow.

**A slow etcd is told and is not red.** `etcd-members` says for how long the member of a node ran, with a quorum,
and its API server was not ready. The three members write to disks of the same machine, so this number is about the lab
as much as about the release.

To see it red, use one of three faults. No other scenario and no other size takes them, and a run with one is
never green. Two are for `scenario` = `install`: they come after the checks of the nodes, last for two minutes, and
are taken back for the logs:

- `etcd-away`: etcd goes away on two of the three nodes. `etcd-members` must be red. The API stops with it, so
  `api-address` is red too;
- `address-away`: kube-vip goes away on all three nodes, and nobody gives the address to another one.
  `api-address` must be red.

The third is for `scenario` = `hop` without workloads:

- `etcd-stays-away`: from the reboot of its hop on, etcd does not run on the first node, and nothing in the hop
  repairs it. `etcd-members` must be red. One more check, `etcd-next`, says what the hop did then:

| `etcd-next` | It begins with | It means |
|---|---|---|
| FAIL | `the hop WENT ON` | the next control plane went too, and etcd lost two of its three members |
| PASS | `the hop HELD` | no other control plane went, and the operator gives the finding `EtcdMemberAway` |
| WARN | `the hop stopped` | it stopped for something else, such as a node that is not Ready. This says nothing about etcd |
| WARN | `the fault did not take hold`, or `this says nothing` | etcd came back, or another node went first |

A hop that holds does not end by itself. With this fault the test ends when the operator says the same for 30
minutes, or waits for an answer for 15, and after 90 minutes at the latest.

Use two releases with the same Kubernetes. Without its etcd, the API server of a node does not run either. The
kubelet of the first node asks the shared address until the first update of Kubernetes, so the node gets Ready
all the same. That update points it at the API server of its own node, as on the other control planes. Then the
node is not Ready without its etcd, the hop holds for the node, and `etcd-next` is a WARN.

How long a run takes:

| Run | About |
|---|---|
| install, also with a fault | 45 minutes |
| hop with `etcd-stays-away` | an hour and a half, two hours when it holds |
| sync with Ceph and a guest | an hour and a half |
| hop with Ceph and a guest | two hours |
