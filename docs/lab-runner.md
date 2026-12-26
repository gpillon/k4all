# Lending a lab: the lab runner

Some tests of a k4all release need several nodes, more than GitHub's own
runners can hold. They run on a **lab runner**: one VM in your lab, which
takes jobs of this repository. The k4all nodes are VMs inside that VM.
Whichever lab is on takes the next job.

There are two ways to lend one: a plain VM, which most of this page is about,
or a Kubernetes cluster with KubeVirt, which makes a new VM for each job: see
[On Kubernetes](#on-kubernetes).

This page is for lab owners. The recipe is in
[`bootc/tests/lab/runner`](../bootc/tests/lab/runner).

## Minimum size

| Label | Nodes | vCPU | RAM | Disk |
|---|---|---|---|---|
| `lab-3node` | 3 | about 12 | about 48 GiB | about 400 GB |
| `lab-2node` | 2 | about 8 | about 32 GiB, or less with [smaller nodes](#smaller-nodes) | about 80 GB |

The label says which jobs your lab takes. Each nested node of a cluster gets 4
vCPU, 12 GiB and a thin disk of 100 GB; the rest is for the VM itself, which
keeps the nodes' disks in its cache. Two nodes never have Ceph, and fill little
of their disks: a fresh install and a hop wrote 26 GB. The smoke job asks for
no size: every lab takes it. A job that asks for a size no lab offers waits,
and ends after 24 hours as [no-lab](#the-result-of-a-run).

The VM needs nested virtualization: turn it on in the hypervisor and give
the VM the host's CPU type. It also needs direct HTTPS access to the internet
(no proxy). Nothing has to reach the VM from the internet.

### Smaller nodes

A lab that offers `lab-2node` only can give its nodes less memory. Run the
installer below with `NODE_MEM_MB`, the MiB of one node:

```bash
sudo NODE_MEM_MB=8192 bootc/tests/lab/runner/install.sh ~/settings.env
```

The VM's system must then see twice that and 6 GiB more. Give the VM a bit more
than this sum, because its kernel takes a part: 24 GiB for nodes of 8192,
16 GiB for nodes of 4608. The smaller of the two is not proven. Less than 4096,
what k4all itself needs, is refused. A job that finds too little memory ends
red at its first check, which says how much is needed.

Do not set it for `lab-3node`: its nodes run Ceph and need 13312, and the check
refuses any other value. The smoke job does not use it.

## What the lab gives away, and what it does not

- The VM is thrown away after each job: it takes one job, powers itself off,
  and your side puts it back to its template.
- It has no access to your hypervisor and holds no credential of the k4all
  release automation. It can never publish or push. It has no access to the cache of
  GitHub Actions (`cache-mode: none` in `lab.yaml`), so no other run reads anything that a
  lab left there.
- Jobs start by dispatch or on a schedule, never for a pull request: see
  [Pull requests stay out](#pull-requests-stay-out).
- A job is root inside the VM, and the VM is a machine on your network. Put
  it on a network that reaches the internet only. The nested nodes cannot
  reach private addresses, but the VM can.
- The logs and artifacts are public. Your settings are redacted from them:
  see [What is redacted](#what-is-redacted).

## Pull requests stay out

A pull request of a fork can bring a workflow of its own that names the label
of the lab runners. Three things keep its code out of your lab. The first two
are both needed:

1. **A setting of the repository**: Settings > Actions > General > "Require
   approval for all external contributors". No workflow of an outside pull
   request starts before a maintainer approves it. If this setting is weaker,
   anybody can send jobs to your lab. Maintainers: keep it on, and read the
   workflow files of a pull request before you approve its run.
2. **The runner itself** checks the event before the first step
   ([`job-started.sh`](../bootc/tests/lab/runner/job-started.sh)). For any
   other event than a dispatch or a schedule it switches the VM off at once
   ([`end-machine.sh`](../bootc/tests/lab/runner/end-machine.sh)). To fail the
   job is not enough: GitHub's runner still runs the steps that have
   `if: always()`. The refused job ends as a lost runner on GitHub, and your
   reset loop puts the VM back to its template as after any other job.
3. **A test of the repository** checks that no workflow on `main` brings a
   pull request to a lab runner.

A template made before `end-machine.sh` existed does not have the second
barrier: build it again.

## Set it up

You need a VM with Ubuntu 24.04 (amd64) and a user with passwordless sudo and
your SSH key. On that VM:

```bash
git clone https://github.com/gpillon/k4all && cd k4all
cp bootc/tests/lab/runner/settings.env.example ~/settings.env
editor ~/settings.env
sudo bootc/tests/lab/runner/install.sh ~/settings.env
rm ~/settings.env
sudo poweroff
```

`install.sh` checks the size, installs the packages and GitHub's runner, and
names the machine `k4all-lab-runner`, because GitHub prints a runner's
machine name in every log. It copies the settings to
`/etc/k4all-lab/settings.env`, their only place.

With the VM off, take a snapshot named `template`. Don't boot the VM between
`install.sh` and the snapshot, and turn off its autostart: only the reset
loop starts it.

The reset loop runs in your lab, outside the VM, where your hypervisor's
commands work:

```bash
cp bootc/tests/lab/runner/reset-loop.conf.example ~/k4all-lab.conf
editor ~/k4all-lab.conf       # examples for libvirt and Proxmox VE
bootc/tests/lab/runner/reset-loop.sh ~/k4all-lab.conf
```

Whenever the VM is off, the loop resets it and starts it. To take your lab
away, stop the loop and shut the VM down.

Then a maintainer starts the **Lab** workflow (Actions > Lab > Run workflow).
Its scenario `smoke` installs one node from the Latest release and checks it
([without a version](#without-a-version) says what that is).
Try it first. The scenarios `install`, `hop` and `sync` make a cluster: see
[The install scenario](#the-install-scenario),
[The hop scenario](#the-hop-scenario) and
[The sync scenario](#the-sync-scenario).

Build the template again when GitHub's runner is too old to connect, or when
the recipe changes.

### Keep a red run

A lab can keep the nodes of a run that was not green, to look into them. In the
VM, before you take the template:

```bash
sudo install -d -m 700 -o runner -g runner /var/lib/k4all-lab/red
```

It must be on the same disk as the runner's folder.

After such a run the nodes' disks are in `work` there and the results in `out`.
After a green one the directory is empty. The nodes were switched off, not shut
down, so they start as after a power cut. Nodes from golden disks need the same
golden disk again.

The reset of the VM deletes all of it: make a snapshot or a copy of the VM's
disk first. With `reset-loop.sh` this must be a part of `VM_RESET`, before the
reset itself, because the loop resets the VM some seconds after it is off. On
Kubernetes the disk goes with the VM, so nothing is kept there.

A job was root on that disk. Start it only in a VM that is cut off from your
network like the runner itself, and never mount it on your hypervisor.

## Registration

`LAB_REGISTRATION` in the settings file says how the lab stays registered
with GitHub. It is the only line to change; then make a new template.

| | `ephemeral` (default) | `persistent` |
|---|---|---|
| Registered | again for each job | once, kept in the template |
| Jobs per registration | one, GitHub sees to it | one by our scripts. GitHub can hand over a second job while the VM stops, and that job fails |
| Needs | an administrator's credential on the lab's side, for a new token each time (a token lasts one hour) | one token, while `install.sh` runs (it reads it from stdin) |
| Lab off | GitHub removes the runner after 1 day; the loop registers it again | GitHub removes it after 14 days; then make a new template |
| A job could steal | nothing that lasts | the runner's own credentials, which can take later jobs |

A lab owner who does not administer the repository cannot use `ephemeral`
without a token from a maintainer for every job.

The third value, `jit`, is for a lab [on Kubernetes](#on-kubernetes) only.

## On Kubernetes

For a cluster with KubeVirt, TopoLVM snapshots and nested virtualization.
GitHub's Actions Runner Controller (ARC) registers a runner for each job. Its
pod is only a [launcher](../bootc/tests/lab/runner/kubevirt/launcher.sh): it
makes a disk from the template's snapshot and a VM on it, hands the VM the
config for this one job, waits until the VM is off, and deletes both. Between
jobs nothing runs but ARC. The recipe inside the VM is the same as above.

**Only an administrator of the repository can lend a lab this way.** ARC keeps
a GitHub credential on the cluster that may *administer* the repository. It
cannot push or publish itself, but whoever steals it can add a deploy key or a
collaborator, change the rulesets, or delete the repository. So:

- it is a GitHub App of its own, installed on this repository only. Never use
  the App of the release automation;
- keep nothing else of value on the cluster, and give nobody else access to
  it. A job is behind a VM, but one that breaks out of it reaches everything;
- never give the credential to another lab owner. Without it, lend a plain VM
  with `persistent`.

### Set up the cluster

You need `kubectl` as an administrator of the cluster, `helm`, and a checkout
of this repository. The VMs are for `lab-3node`: 12 vCPU, 48 GiB and a thin
disk of 400 GiB. For another size or storage class, change both
[`vm.yaml`](../bootc/tests/lab/runner/kubevirt/vm.yaml) and
[`template-vm.yaml`](../bootc/tests/lab/runner/kubevirt/template-vm.yaml).

```bash
cd bootc/tests/lab/runner
kubectl apply -k kubevirt

cp settings.env.example ~/settings.env
editor ~/settings.env         # LAB_REGISTRATION=jit
kubevirt/build-template.sh ~/settings.env
rm ~/settings.env
```

`LAB_WORDS` can stay empty here: the VMs see no name and no address of your
lab. `build-template.sh` takes about 10 minutes: a VM installs Ubuntu and the
recipe, then its disk becomes the VolumeSnapshot `k4all-lab-template`.

### Set up ARC

1. Create the App: your account's Settings > Developer settings > GitHub Apps
   > New GitHub App. No webhook. One repository permission, **Administration:
   read and write** (GitHub adds *Metadata: read-only*). "Only on this
   account". Install it on `gpillon/k4all` only. Note the App ID and, from the
   address of the installation's page, the installation ID. Generate a private
   key.
2. Put the key on the cluster, then delete the downloaded file:

   ```bash
   kubectl -n k4all-lab create secret generic k4all-lab-arc-app \
     --from-literal=github_app_id=APP_ID \
     --from-literal=github_app_installation_id=INSTALLATION_ID \
     --from-file=github_app_private_key=KEY.pem
   ```
3. Decide [what your lab offers](#what-your-lab-offers), then install ARC with
   Argo CD or with `helm`, see below.

**With Argo CD** (k4all can install it). Two Applications,
[`argocd-controller.yaml`](../bootc/tests/lab/runner/kubevirt/argocd-controller.yaml)
and [`argocd-runners.yaml`](../bootc/tests/lab/runner/kubevirt/argocd-runners.yaml):

```bash
kubectl apply -f kubevirt/argocd-controller.yaml
# Argo CD: Sync k4all-lab-arc, wait until it is Synced and Healthy
kubectl apply -f kubevirt/argocd-runners.yaml
# Argo CD: Sync k4all-lab-runners
```

- The order matters: the first brings the CRDs of the second. To remove ARC,
  go the other way, and wait until the scale set is gone: its finalizers need
  the controller.
- Nothing syncs by itself, on purpose: the scale set's values come from
  `arc-runners.yaml` on `main`, and a push to the repository must not start
  something next to the App's key. Look at the difference, then sync.
  A sync takes what is on `main` at that moment: refresh first.
- The Secret, the namespace `k4all-lab` and the launcher are not in Argo CD.
  After a change of `launcher.sh` or `vm.yaml`, run `kubectl apply -k` again.

**With helm**, for a cluster without Argo CD:

```bash
CHARTS=oci://ghcr.io/actions/actions-runner-controller-charts
helm install arc $CHARTS/gha-runner-scale-set-controller --version 0.15.1 \
  --namespace k4all-lab-arc --create-namespace
helm install k4all-lab $CHARTS/gha-runner-scale-set --version 0.15.1 \
  --namespace k4all-lab -f kubevirt/arc-runners.yaml
```

A pod with `listener` in its name now runs in `k4all-lab-arc`: the lab is on.

### What your lab offers

The labels of the scale set say which sizes your lab takes.
[`arc-runners.yaml`](../bootc/tests/lab/runner/kubevirt/arc-runners.yaml) offers
both, `lab-3node` and `lab-2node`, for the VM of `vm.yaml` as it is. If you made
the VM smaller, offer `lab-2node` only, else jobs for three nodes come and fail
at the check of the size:

- with Argo CD, in your copy of `argocd-runners.yaml`, next to `maxRunners`:
  `scaleSetLabels: [self-hosted, k4all-lab, lab-2node]`;
- with `helm`, add
  `--set-json 'scaleSetLabels=["self-hosted","k4all-lab","lab-2node"]'` to
  every install and upgrade.

The cluster needs memory of its own next to the VM. Measured on a node with 78
GiB, 20 threads and one rotating volume, which used 7 GiB without a job: while
three nodes were installed, at least 26 GiB stayed free, etcd waited 34 ms for
a flush on average (1 ms when idle, 36 ms with two nodes), and it kept its
leader.

ARC does not send a later change of the labels to GitHub. While no job runs,
delete the scale set and install it again:

```bash
kubectl -n k4all-lab delete autoscalingrunnerset k4all-lab
# Argo CD: refresh and Sync k4all-lab-runners. Or helm uninstall and install
```

### Golden disks

A hop starts with a cluster of an older release, and a sync with one of its image
release or an older one. To download and install it takes
about 25 minutes of each job, and Ceph and KubeVirt take more. **Golden disks**
save that: the disks of such a cluster, installed, joined, settled and shut down
cleanly. They are optional. `hop` and `sync` look for the set of their start release,
size and workloads. One that finds none installs the release, and says so. A set is a
cluster and knows nothing of scenarios: the same one serves a hop and a sync.

You make them, not the jobs. A job's VM is thrown away with its disks, and what
one job writes must not decide the result of another. Name all the sets your lab
shall have, each as RELEASE/SIZE/WORKLOADS:

```bash
kubectl apply -k kubevirt       # before the first time: the launcher that hands them out, and its rights
kubevirt/build-golden.sh v2.7.7/lab-3node/ceph-vm v2.7.2/lab-3node/ceph-vm
```

A cluster with [Cilium](#a-cluster-with-cilium) has sets of its own, with `-cilium` at the end:
`v2.7.7/lab-3node/ceph-vm-cilium`. A job never takes the set of the other network.

- Useful are the newest release and the `minFrom` of the next one. For the syncs of
  a cluster patch it is its image release: `v2.8.0/lab-3node/ceph-vm` for v2.8.1.
  [The lab makes these by itself](#the-refresh-after-a-promotion). By hand you make other
  ones: it copies the sets that are still good, installs the others, and drops those you do
  not name.
- [Pause the lab](#keep-it-going) before: it starts a VM of the size of a job.
- They become a VolumeSnapshot `k4all-lab-golden-TIME`. The newest one that is ready
  and not being deleted counts. Each job gets a thin copy of it as a second disk,
  and its nodes write to copies of those.
- **Every** job gets that disk, also `smoke`, `install` and a job with `fresh=true`:
  the launcher makes the VM before it can know the job. The copy takes no space
  until something writes to it, and nothing does. But its 500 GiB count in full
  against what TopoLVM hands out (the pool times its `overprovision-ratio`).
- No job depends on it. When the VM does not run within 180 s (`GOLDEN_TIMEOUT` in
  [`launcher.sh`](../bootc/tests/lab/runner/kubevirt/launcher.sh); it takes about
  11), the launcher deletes it, waits until it and its disks are gone, and makes
  one without golden disks. A hop or a sync then installs, with a
  [WARN](#when-a-job-installs-all-the-same). Each job loses these 3 minutes until you
  repair or delete the snapshot: look for `WARNING` in the launcher's log.
- When the first VM or a disk of it is not gone after 120 s, the launcher's log has
  one `FAIL` line with the names of what is still there. The launcher waits on, and
  no other job starts: it holds the lab's only place. Look at those objects
  (`kubectl -n k4all-lab describe`) and repair what holds them. When they are gone,
  the job goes on by itself. Or cancel the job: ARC then removes the launcher, but
  not while another job waits for the lab. In that case [pause the
  lab](#keep-it-going) too. Nothing else ends the wait before 10 hours
  (`RUN_TIMEOUT` in `launcher.sh`; the pod has no limit of its own). After that the
  launcher fails, and ARC may start it again.
- A VM with golden disks in the phase `Unknown` (`kubectl -n k4all-lab get vmi`) may
  hold a job, so nothing replaces it. It holds the lab until KubeVirt knows its
  phase again, for 10 hours at most. Look at the node and at the `virt-handler` pod
  on it. If the VM is lost, delete it: `kubectl -n k4all-lab delete vm NAME`. The
  launcher then ends, and you start the job again.
- To take golden disks out of use without deleting them:
  `kubectl -n k4all-lab label volumesnapshot NAME app.kubernetes.io/name-`.
- `build-golden.sh` deletes the snapshots before it only when the new one is
  ready. Stop it at any time, and either the old one or the new one is there for
  the jobs.
- Stopped with Ctrl-C it removes its VM and disks. After a `kill -9`, or when the
  node goes down, they stay, and the VM keeps the memory of a job. Remove them:

  ```bash
  kubectl -n k4all-lab get vm,pvc,secret,volumesnapshot | grep k4all-lab-golden
  BUILD=k4all-lab-golden-TIME     # the name of the VM or the disks above
  kubectl -n k4all-lab delete vm,datavolume,pvc,secret "$BUILD" "$BUILD-golden" "$BUILD-old" --ignore-not-found
  ```

  A snapshot that is not ready, or an older one next to a newer one that is, can
  go too: `kubectl -n k4all-lab delete volumesnapshot NAME`. Jobs do not use it,
  and the next build that ends well removes it.
- A set is refused, and the job installs, when it is half-written, when a file has
  another size, when the release's ISOs have other digests, when it was made by an
  older format of the scripts (`FORMAT` in
  [`lab-golden.py`](../bootc/tests/lab/lab-golden.py)), or when it is more than
  180 days old: the certificates of a cluster last a year.
- A set is a whole cluster, not a node: its nodes keep their names, certificates
  and addresses, which are the same in every lab. Two copies never meet, because
  each is alone on the private bridge of its VM.

#### The refresh after a promotion

The next test starts from the release that is Latest, so a promotion makes other golden
disks useful. The CronJob `k4all-lab-golden`
([`golden-refresh.yaml`](../bootc/tests/lab/runner/kubevirt/golden-refresh.yaml)) looks once
a day, at 09:41 UTC, two hours after the hour of the promotion. It reads the upgrade graph
of the Latest release, and wants the sets of the newest release with an image and of its
`minFrom`, each as `/lab-3node/ceph-vm` and as `/lab-3node/ceph-vm-cilium`. When one is
missing it runs `build-golden.sh`, first for the sets with Calico, which every release needs,
and then for those with Cilium.

- It works only while the lab is idle: no VM in the namespace, no job, not
  [paused](#keep-it-going). It waits up to 11 hours for that, for both builds together.
- The four sets of v2.7.8 and v2.8.0 hold about 160 GiB of the thin disk, 40 GiB a set. The two
  with Calico alone had 84. While a build works, the old snapshot is there too, so keep room for
  twice as much.
- To add the two with Cilium took 3 hours and 22 minutes, on 26 December 2026: 36 minutes to copy
  the two with Calico, then 70 and 89 minutes to make one each. Of these about 27 are the packing of
  the disks, and 42 to 60 the install with Ceph and KubeVirt.
- A job that comes during a build goes first: the build is stopped, its VM and its disks go,
  and it begins again when the lab is idle. The sets of a build that ended stay.
- It is a thing of the lab: GitHub does not know of it and gives it no credential, and it
  turns nothing red there. When it fails, the next test installs its cluster and takes
  longer. `kubectl -n k4all-lab logs job/NAME` says why. It tries again the next day.
- It knows which sets there are from an annotation that `build-golden.sh` writes on the
  snapshot. Golden disks from before that have none: the first run makes new ones, and
  copies what is still good.
- It does not look at the age of a set: after 180 days a job refuses it, and says so. Then
  run `build-golden.sh` by hand.
- `kubectl apply -k kubevirt` installs it, and brings a new version of it. To switch it off:
  `kubectl -n k4all-lab patch cronjob k4all-lab-golden -p '{"spec": {"suspend": true}}'`.
  Do that before you build a template or golden disks by hand.

A lab with a plain VM has no such refresh: its golden disks are in the template.

#### Golden disks of a plain VM

With a plain VM, make them inside the VM before you take the template from it,
as root, from the checkout. They are then a part of the template, whose disk needs
the room:

```bash
sudo bootc/tests/lab/lab-network.sh up
sudo CLUSTER_DIR=/root/golden-work bootc/tests/lab/lab-golden.sh make v2.7.7/lab-3node/ceph-vm
sudo bootc/tests/lab/lab-network.sh down
```

#### When a job installs all the same

The job stays green: golden disks say nothing about a release. But a set that is no good
costs each job about 40 minutes, so a hop or a sync that should have had one says it: the line
`a fresh install: REASON` in the job's log has `WARN` in front, `golden.warn` in
`result.json` is true, and the run's report has "WARN, the golden disks should have
worked and did not".

| Reason | |
|---|---|
| the golden disks of the lab are not ready, or being deleted | WARN |
| the lab could not give this VM a copy of its golden disks (and: what it had begun to make went away late) | WARN |
| the disk with the golden disks cannot be mounted | WARN |
| the set cannot be read, is half-written, is damaged (a file is missing or has another size), is stale (other `format` or `isos`), or is too old | WARN |
| cannot tell which ISOs the release has, and the set is there | WARN |
| no copy of them could be made (`qemu-img`, in the VM) | WARN |
| they did not start: and what did not come up | WARN |
| there are no golden disks of the set: no snapshot in this lab, or none of this start release, size and workloads | no WARN |
| cannot tell which ISOs the release has, and there is no such set | no WARN |

The first two come from the launcher, which cannot know the job: they are a WARN also when
the snapshot has no set for it. A job that looks for none says nothing, and its
`golden` is null: `smoke`, `install`, `fresh=true` and `fault` = `no-join`.

### Keep it going

- **Build the template again at least every 55 days**, and when the recipe
  changes: run `build-template.sh` again. ARC turns off the runner's own
  updates, and GitHub refuses a runner 63 days after a newer version is out.
  The launcher's log warns from day 55.
- **Pause the lab** before you rebuild the template or upgrade the node, and
  wait for a running job, or for golden disks that are being made: a VM cannot
  move to another node. `kubectl -n k4all-lab get vm` is empty then. With Argo CD:

  ```bash
  kubectl -n argocd patch application k4all-lab-runners --type json -p \
    '[{"op": "replace", "path": "/spec/sources/0/helm/valuesObject/maxRunners", "value": 0}]'
  ```

  and sync. To turn it on again:

  ```bash
  kubectl -n argocd patch application k4all-lab-runners --type json -p \
    '[{"op": "replace", "path": "/spec/sources/0/helm/valuesObject/maxRunners", "value": 1}]'
  ```

  and sync. With helm:

  ```bash
  helm upgrade k4all-lab $CHARTS/gha-runner-scale-set --version 0.15.1 \
    --namespace k4all-lab -f kubevirt/arc-runners.yaml --set-json maxRunners=0
  ```

  The same command without `--set-json` turns it on again.
- **One job at a time.** The next one waits.
- **Watch it in Hangar**: the job's VM and its console are in the folder
  `k4all-lab`, empty between jobs. If you stop the VM there, the job is lost
  and the launcher cleans up; nothing starts the VM again.
- **A lab that is broken looks like no lab** on GitHub when its VM does not
  start. While the job waits, look at the launcher and at the VM's console:

  ```bash
  kubectl -n k4all-lab logs -l actions-ephemeral-runner=True
  kubectl -n k4all-lab logs -l app.kubernetes.io/name=k4all-lab-runner -c guest-console-log
  ```
- **If the launcher's pod is killed** during a job, its VM and disk go away and
  the job is lost. ARC may start one or two VMs that find no job. They
  switch themselves off. GitHub shows the lost job as running for a while:
  cancel the run and start it again.
- **The network**: [`networkpolicy.yaml`](../bootc/tests/lab/runner/kubevirt/networkpolicy.yaml)
  lets the VMs reach the internet and no private address. The network plugin
  must enforce NetworkPolicies. If your router sends its public address back
  inside, add that address to the list.

## What is redacted

[`lab-redact.py`](../bootc/tests/lab/lab-redact.py) replaces with `***`, in
the log and in every file before the upload:

- every value of the settings file, whole and in its parts, except the size
  and the registration mode;
- the VLAN number, where the text says it is one (`vlan 7`, `eth0.7`);
- the VM's own addresses, MACs, gateways, DNS servers and domain, found at
  run time.

A job whose settings cannot be redacted, for example a value shorter than 4
characters, uploads nothing. The size of the machine and its CPU model stay
visible. An encoded value (base64, for example) is not found: keep the
credentials of your lab out of the VM.

## The private network

The nested nodes are on a bridge inside the VM, behind NAT, with the same
addresses in every lab: `10.213.77.0/24`
([`network.env`](../bootc/tests/lab/network.env)). A job stops when your
network uses that range.

## The install scenario

`install` with a size installs one control plane and two workers (`lab-3node`)
or one (`lab-2node`) from the ISOs of a release, the Latest or the one in
`version`, and nobody touches them:

1. it downloads the bootstrap and the worker ISO, as they are published;
2. it installs all nodes at the same time and waits until the control plane is
   healthy and the workers have finished their first boot;
3. it joins the workers one after the other, as the README says:
   `generate_join.sh` on the control plane, `join_cluster.sh` on the worker;
4. when all nodes are Ready, it runs the node checks of the VM test on each.

Some installers stand still for ever where their console says `Starting
initrd-switch-root.service - Switch Root...` (2 of 116 installs until 2026-12-24;
the cause is not known). When a node's console ends there for 5 minutes, the lab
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
last 20 MB, the newest file first, in a hop also from before the reboot. A node that
does not answer has its consoles only, and the control plane an empty `etcd.log`. The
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

With `start=both` one dispatch tests two hops: from the newest release before the
candidate, and from the candidate's `minFrom` in the graph. Each is a job of its
own, with the artifact `lab-hop-from-VERSION`; with one lab the second waits for
the first, and runs also when the first is red. When both are the same release,
there is one hop, as without `both`.

1. a GitHub runner finds the upgrade graph, cuts off what is newer than the
   candidate, and checks that the start release reaches it;
2. the lab starts the cluster from its [golden disks](#golden-disks) of the start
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
reboot: with three nodes 10 to 14 minutes on the first worker and 20 to 26 on the second. Nothing
waits for them: the operator may cordon the next node two seconds after the sync, and does not ask
whether every pod runs. So during the whole hop
[`lab-old-image.sh`](../bootc/tests/lab/lab-old-image.sh) asks the API server every 15 seconds for
the nodes, the pods and the release manifest, and writes down each look, also one without an
answer. It only reads, and nothing waits for it: the hop is the one that a user has. After the hop
[`lab-old-image-checks.py`](../bootc/tests/lab/lab-old-image-checks.py) judges the looks at each node
between the sync and its reboot. Every pod counts, but for the lab's own and those of Jobs:

- `old-image` judges what a DaemonSet or a Deployment has on a node as one, also when its pod is made
  again and again. It runs when it was Ready for 60 seconds without a break. In real hops a good new
  pod had 103 seconds at least before the reboot, and healthy programs that lost their lease ran for
  53 to 62 seconds before they started again.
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

**A candidate that is not a release yet** needs its image, under its version as
the tag, and a graph with the image's digest:

- `graph` empty: the published graph, plus the candidate's entry in
  `releases.yaml` of the branch you start the workflow from, plus the digest
  that the tag has now. Start it from the candidate's branch (`--ref`). A
  download of the release's own graph that fails is treated as "no release" too:
  the log of the job Release says which graph it took;
- `graph` = the https URL of a graph that has the candidate, for example the
  asset `upgrade-graph.json` of a prerelease. Never put a token in the URL: the
  public log prints it.

**With `workloads=ceph-vm`** (`lab-3node` only) the cluster also has what is
hardest to upgrade:

- Rook/Ceph, turned on in the ClusterConfig, on a blank second disk of each node.
  When the hop ends, Rook may still have daemons of the old Ceph to replace, one at a
  time, and a node check would find one that is not ready. So the node checks start only
  when every daemon has the versions of the release (`ceph-rollout`, 30 minutes at most)
  and Ceph is healthy after that (10 more). `ceph-settled` says how long that was after the
  end of the hop, at most. Both are a WARN when it did not get there, never red, and all
  checks run as always. The 10 minutes count from the last daemon's move, or from the
  end of the 30: a Ceph that is not healthy when they are over makes `ceph` red, also
  when it recovers during the node checks. One that was healthy is looked at again after
  them. When the wait is cut, because the scenario has no more time for it,
  `ceph-settled` is a WARN that says so, and Ceph has its 10 minutes after the node
  checks. A hop that did not end has no such wait.
  After the hop Ceph must be healthy, by a look of Rook's that is newer than the
  last reboot, with an OSD on every node (the check `ceph`). During the hop its
  status is read every 10 to 15 seconds from the mons on the nodes, also while the
  API server is away (`ceph-hop`). It may be in HEALTH_WARN for what the reboot of
  one node does, and for nothing else: `EXPECTED` in
  [`lab-workload-checks.py`](../bootc/tests/lab/lab-workload-checks.py) is the
  list. Never HEALTH_ERR, but for the seconds in which CephFS has no MDS because a drain
  stopped it; never a quorum of fewer than two mons, never fewer than two OSDs, no
  placement group down, none inactive for more than 60 seconds, and no minute that
  nobody saw. Mons that elect a leader have no quorum: that passes for 60 seconds, and
  the line says when it was. For a whole hop there is a limit too: 60 seconds without
  a quorum for each node, and 60 of what passes else. That is 180 seconds for a hop of
  three nodes, and twice that for a path of two hops. How often the mons elected has
  no limit: the good hop to v2.8.0 had 11 elections, 54 seconds in all, because Rook
  replaced a mon. A good hop on slow nodes, where Rook replaces every mon, has about
  100 seconds. In a simulation at the pace of real runs the samples of such a hop say
  more than 120 seconds in 19 % of the cases, and more than 180 in 0.04 %. Rook
  replaces a mon when a node is away for more than about 10 minutes; it is a WARN, and
  the line names both mons and how long each was away. CephFS may be degraded
  (`FS_DEGRADED`) while another MDS takes over: a WARN after more than 60 seconds at a
  time, red after more than 180. Good hops had 45 seconds at most. Each time counts by
  itself, whatever the number of nodes or hops. It counts from the first look that saw it
  to the last one, so it may have been up to two looks longer; the line has both numbers,
  as in "for 28 to 54 s", or "for 20 s or more" when the first look already saw it.
  `ceph-hop` is also red when the list of the nodes is empty ("the nodes could not be
  read"), because its limits count them. The list is the lab's own file `nodes`, written
  when the cluster is created. A look is 12 to 15 seconds
  after the last one, so a shorter state may not be seen: a green `ceph-hop` does not
  say that there was none. Each mon is asked for its own state too, so one that is
  outside the quorum is not taken for a lost quorum. The line names the looks in which a
  mon was electing or joining, or the mons did not agree on their quorum; they have no
  limit. Slow operations or a clock skew
  that pass are a WARN: they tell of the lab, not of the release.
  Whether a daemon of Ceph crashed has a line of its own, `ceph-crash`, also when it is back
  and all is well. Ceph says it (`RECENT_CRASH`), but up to ten minutes later. So the lab
  also reads the names of the crash dumps on each node, which have the time;
- KubeVirt in software emulation, with a small guest whose data disk is on Ceph.
  It prefers the bootstrap node, which the operator drains first. KubeVirt's own update
  starts only once that node has the new release, so a drain has to move the guest at
  least once. When the scheduler puts it elsewhere, the update may move it before its
  node is drained: `guest` is then a WARN, "no drain had to move it". After the hop
  KubeVirt and CDI get 20 minutes to finish an update of their own (`kubevirt`), which
  migrates every guest once more. Then the guest must have been
  migrated live, and its last migration must be a good one; `guest` lists them with
  their causes, a drain or KubeVirt's update. One that failed before is a WARN,
  unless a node [refused](#what-a-warn-means-for-a-release) it, and that at most as often
  as there are nodes. KubeVirt keeps only the five newest migrations that ended: with five
  in the list an older one may have failed, so that is a WARN too. It must be the same
  VirtualMachineInstance, with the same boot id, which the guest writes on its
  console every 10 seconds, and never silent for more than 45 seconds from its start
  to the end of the test. It writes new bytes to its disk each time, and must read
  them back from Ceph, twice. A guest that was shut down and started again is red.

  The node's log can get the lines of the console late, while the guest runs. So each line
  has the guest's uptime too, and a silence counts only when both know of it: the times of
  the log and the uptime. When lines came late the check `guest` says how many, by how many seconds
  and when, and it stays a PASS. What else can happen to the two clocks:

  | What | `guest` in a hop |
  |---|---|
  | the guest is paused, or its disk hangs, for more than 45 s | red, whether the uptime stops meanwhile, goes on, or makes up for it later in one jump |
  | one after the other, for more than 45 s together | red, when the uptime stops or goes on. When it makes up for it later, it can be a PASS that tells of late lines |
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

Every hop also tells the least free memory of the machine that runs the nodes
(`memory`; a warning under 2 GiB). `evidence/cluster/samples.jsonl` has every
sample, also of the free disk and of that `cpu.stat` (`log_cpu`), and `console.log` all that the guest wrote. `ceph-logs/` has the logs of the
mons, the MDS and Rook's operator of each node, also of the pods that a drain deleted.
`rook-logs-before.txt` and `rook-logs-after.txt` list the log files that Ceph's tools leave
on each node, in `/var/lib/rook/rook-ceph/log`: before the hop or the sync, and at the end of
the checks of Ceph after it. A hop that a sync makes first from golden disks has its own
two, in `hop/evidence/cluster`. They have names, sizes and times only, because such a log
can hold keys. No check reads these lists, nor etcd's log.

In the job's log, `waiting: ceph: ...` is a try that is made again, and no verdict.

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

The artifact `lab-hop` has what `lab-install` has, and `evidence/cluster` with
the ClusterUpgrade, the readiness reports and the budgets. `graph-server.log`
says which node read the graph, and when.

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

The control plane fetches the manifest from that URL itself, and the lab's firewall lets it:
four runs of 2026-12-25 did so, for example
[51773221795](https://github.com/gpillon/k4all/actions/runs/51773221795).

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
2. the lab starts the cluster from its [golden disks](#golden-disks) of `start`, or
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

With `workloads` = `ceph-vm` (and `lab-3node`) the cluster gets Rook/Ceph and the guest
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
| `ceph-rollout` | never | a daemon without the Rook and Ceph versions of the cluster patch after 30 minutes. `component` is then red for its image |
| `ceph-settled` | never | `ceph-rollout` or `ceph` did not get there. Else it says how long after the end of the sync, at most, every daemon had its version and Ceph was healthy: the sync may be over before Rook is done with the daemons. The time includes the wait for Rook's next look at Ceph |
| `kubevirt` | never | KubeVirt or CDI has not finished its own update after 20 minutes |
| `ceph-sync` | what `ceph-hop` makes red, but for `FS_DEGRADED` | Ceph was slow for a while; a mon or an OSD away for more than 300 s at a time; any warning of Ceph when the cluster patch does not change Rook or Ceph |

The first three good syncs, all of v2.8.1, were far inside the limits of a hop, so a sync that
breaks one is red. The other two limits of `ceph-sync` are proposals: in those runs a mon was
away for 96 s at a time and an OSD for 13 s, and there is no run yet of a cluster patch that
leaves Ceph alone.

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
  as a pod that was replaced, which is only a WARN. A pod may restart by itself, and a new
  operator may roll the pods of others. After three clean lab runs (a proposal) have shown
  what is normal, a pod that the cluster patch does not change can turn it red.
  Beside a component that changed, in the same namespace, a replaced pod is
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
run is red and installs nothing. Without the input a run is what it was before. The run's name has
", with Cilium", and `cni` is in its `result.json`.

Such a cluster runs Cilium's agent and Cilium's own Envoy on every node. The agent does the work
of kube-proxy, which still runs beside it. An address of a Service or of the ingress is Cilium's
work too, and MetalLB is not there. When an agent restarts, traffic that is not Envoy's goes on:
the kernel has it. A new pod on that node waits.

cilium-operator has two pods that never share a node. In v2.8.0 and before, one of them is Pending
while the first node is alone, and the test of the install lets that one go by. From k4all-operator
v0.8.1 on there is only one until a second node joins. After that, both must run.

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

The times have limits too (`LIMITS` and `HOP_LIMIT` in `lab-cni-checks.py`), and a longer one is
red. In a hop a node that reboots takes its own traffic and its probe with it. So the limit there
is 300 s for each of the four probes, and the time in which nobody looked on that node does not
count. Without it, the first two hops had 28 to 58 s. That time may be 600 s at most. It is not the
reboot alone: before the node's Cilium agent is back no pod starts there, and so no probe. In the
first two hops it was 147 to 209 s. How long a new pod waited is only told there.

The first three good syncs, v2.8.0 to v2.8.1 with Cilium 1.20.5 to 1.20.6, had these times on the
control plane, the first worker and the second one. The third one started from golden disks. The
limits were set after the second:

| | [First run](https://github.com/gpillon/k4all/actions/runs/51877290798) | [Second run](https://github.com/gpillon/k4all/actions/runs/51884264761) | [Third run](https://github.com/gpillon/k4all/actions/runs/51958997066) | Limit |
|---|---|---|---|---|
| `cni-policy`, through Envoy | 37, 103, 55 s | 28, 136, 48 s | 34, 62, 104 s | 300 s |
| `cni-new-pod` | 106, 107, 97 s | 114, 140, 88 s | 102, 113, 117 s | 300 s |
| `cni-service` | 0, 0, 0 s | 2, 1, 1 s | 0, 0, 0 s | 30 s |
| `cni-ingress`, control plane only | 0 s | 3 s | 0 s | 30 s |
| `cni-guest` | 0, 0, 0 s | 0, 3, 3 s | 0, 1, 0 s | 30 s |

Nearly all of the long times is the download of the new images. An Envoy is stopped before the
image of the next one is there, and a node downloads one image after the other: the 103, the 136 and
the 104 seconds are Envoy's image behind the agent's, and in the last two behind the operator's too.
So these limits are about the line of the lab as much as about Cilium. A run that is red for them
alone says in the journal of the node (`evidence/NAME`, `Pulling image`) which of the two it was.

Traefik is replaced in the same way: the old pod goes first. A k4all release with an image brings
Traefik's with it, a cluster patch does not. So when a sync changes Traefik's image, the ingress may
stand still for up to 300 s, and for more than 30 s there is a WARN of its own, `cni-traefik`, with
the number and both images. No run has shown this yet. In two hops from v2.7.8 to v2.8.0, where
nothing had to be downloaded, the change of Traefik took 15 and 19 s, and the image alone took about
8 s in the installs.

What a cluster with Cilium does not have in these tests:

- Calico and MetalLB. A component that the release changes and this cluster does not have is a
  WARN of `component`, "NOT TESTED", as everywhere. The run with Calico has them;
- a Service of type LoadBalancer: no lab cluster has a pool of addresses, with either network. So
  neither Cilium's announcements (L2, BGP) nor its pools are tested;
- Cilium's encryption, Hubble and ClusterMesh, which k4all does not switch on by itself;
- the switch of a cluster from one network to the other
  ([networking.md](networking.md#the-cni-on-a-node-k4all-cni-switch-from-v280)): every lab cluster
  keeps the one that it was installed with.

How long a run with Cilium takes, on three nodes. From golden disks the three nodes ran after
2 minutes and 25 seconds. All the other runs here are from before there were golden disks with
Cilium: each downloaded the ISOs (10 minutes) and installed its cluster (12 to 15 minutes), and with
Ceph and a guest it waited 17 minutes more until both ran.

| Run | Time |
|---|---|
| [Install](https://github.com/gpillon/k4all/actions/runs/51920644154) of v2.8.0, without Ceph and a guest | 28 minutes |
| [Sync](https://github.com/gpillon/k4all/actions/runs/51958997066) from v2.8.0 to v2.8.1, with Ceph and a guest, from golden disks | 28 minutes, of which the sync 6 |
| The same sync, without golden disks | [61](https://github.com/gpillon/k4all/actions/runs/51877290798) and [63](https://github.com/gpillon/k4all/actions/runs/51884264761) minutes, of which the sync 8 and 9 |
| [The same sync](https://github.com/gpillon/k4all/actions/runs/51909320564), without golden disks, broken with `cilium-agent` | 106 minutes: the operator gives up after 48 |
| [Hop](https://github.com/gpillon/k4all/actions/runs/51924805907) from v2.7.8 to v2.8.0, with Ceph and a guest | 82 minutes, of which the hop 32 |

When an agent does not run, `evidence/cluster/cilium-agents.log` has its last 200 lines.

To see it red, use `scenario` = `sync` and `fault` = `cilium-agent`: before the sync, the last
worker gets a setting for its agent that Cilium refuses (a `CiliumNodeConfig`). The agent that runs
goes on, and the next one cannot start. So a sync that moves Cilium leaves that node without an
agent, and `cni` must be red. With a cluster patch that does not restart the agents nothing breaks,
and the run says so: "the fault cilium-agent broke nothing".

## Without a version

With `version` empty, a run takes the release that GitHub marks as Latest. That may be a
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

## The lab test of a candidate

A release that waits as a [candidate](upgrades.md#promoting-a-candidate) is promoted only
after a lab has tested its published files. Nobody has to start that test, and nobody has to
copy its result ([ADR-0012](adr/0012-patches-are-cluster-or-node-patches.md)).

1. [`lab-candidate.yaml`](../.github/workflows/lab-candidate.yaml) looks when the build of a tag
   has ended, and every three hours, on a hosted runner, with the code of main. For the one
   candidate it starts `lab.yaml` on main:

   | The candidate | The run |
   |---|---|
   | a cluster patch | `sync`, `lab-3node`, `ceph-vm`, `via` = `operator`, from its image release |
   | a node patch or a minor | `hop`, `lab-3node`, `ceph-vm`, `start` = `both`: from the newest release before it, and from its `minFrom` when that is another one |

   When that run is green, a release that
   [changes something about Cilium](#a-release-that-moves-cilium-is-tested-twice) gets a second
   one, the same with `cni` = `cilium`.

2. A lab takes the job when one is on. The job waits up to 24 hours. After that GitHub drops
   it, and the next look starts another one, for as long as the release waits.
3. The job `report` of that run, on a hosted runner, compares what the lab says with what was
   asked for, and leaves the artifact `check-result-lab`: the version, the sha256 of the
   published files that the lab used, and the inputs of the run. The second run leaves its own.
4. `promotion.yaml` reads it on Thursday. Until then the release "is waiting for a lab since"
   the day of its publication. A lab that is off is no fault of the release. For a program, such
   as the status page, the decision of `release-planner.py promote` says it in its field `lab`:
   `waiting`, `running`, `red` or `green`, with the run, and in `tests` the same for each network.

The rules and the table are in one place,
[`lab_gate.py`](../bootc/upgrade/release_planner/lab_gate.py).

**Which run counts.** A dispatch on main, with the inputs of the table and no other ones:

- GitHub makes the name of the run from the scenario, the version, Cilium, a graph and a fault:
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
| no clear answer: the lab was switched off, somebody cancelled the run, a check was missing, or the older release that the test starts from did not come up | once more, and then only by hand |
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
result after it. It cannot give the result of another check: the promotion takes only `lab` and
`lab-cilium` from a lab run, and these two from nowhere else. It cannot start another run, publish or push: its
job has a token that only reads the repository.

**The lab for some cluster patches only.** The rule can let a cluster patch go without the lab
that changes nothing but cert-manager, MetalLB or Traefik, also for a cluster that skips the
[releases before it](#since-which-release). It is built and switched off: today every release
needs the lab. To switch it on, change one word of this
line in `lab_gate.py`, `ALWAYS` of `cluster` to `BY_COMPONENT` (its test and this line go with
it):

```python
NEEDS_LAB = {"cluster": ALWAYS, "node": ALWAYS}
```

Which components they are is `lab: false` in
[`bump-policy.yaml`](../bootc/upgrade/bump-policy.yaml). A component without the field needs the
lab, and so does every other change of the manifest. A release with an image always needs it.

### What a WARN means for a release

A test can be green with a WARN in it. Until the lab started by itself, a person read those
lines before a release went out. Now nobody does. So for each line that can be a WARN the
question is: did a person have to read it? Where the answer is yes, the run is no lab test of the
release (`MUST_PASS` in `lab_gate.py`): it is red, it says why, and one more run starts by itself.

| WARN | Stops a release | Why |
|---|---|---|
| `ceph-rollout`: a daemon without the new Rook or Ceph after 30 minutes | yes | the update did not finish, and Ceph can be healthy all the same |
| `kubevirt`, after a sync: KubeVirt or CDI has not finished its own update | yes | the same. After a hop it is red anyway |
| `guest`: it stood still, or a migration failed, did not end, or had an unknown cause | yes | the guest is what the test is for. In a hop, a migration for a drain that a node refused is not one of these: see `pods` below |
| `guest`: nodes refused more migrations than there are nodes, or five migrations ended | yes | the first is more than the known race explains. With the second KubeVirt has deleted the older ones, with the pods of those that failed: nobody can say that all went well. The hops so far had two to four |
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
| `ceph-settled` | no | it says how long Ceph took. `ceph-rollout` and `ceph` have the verdict |
| `ceph-crash`: a daemon of Ceph crashed after the guest was ready, or a node could not be asked | yes | the lab's cluster is hours old, so most likely the release has a part in it. In a hop it can also be the older release, whose daemons run until their node is drained, or a disk of the lab that was too slow: look at the time of the crash and at which daemon it was. If it does no harm and comes with every hop from that release, take `ceph-crash` out of `MUST_PASS` in `lab_gate.py`. One from before that is a PASS |
| `ceph`: a crash or a slow operation in its history | no | the operator lets an upgrade go with the same ones. The crash has its own line, `ceph-crash`. The slow operation says that a disk of the lab was slow |
| `ceph-hop`: Ceph was slow, CephFS was degraded for more than 60 s, or Rook replaced a mon | no | each has a limit after which it is red, or heals by itself, and `ceph` looks at the end |
| `ceph-sync`: slow, or one of its two proposed limits | no | what a hop may not do either is red. The rest is told until more runs show what is normal |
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

### A release that moves Cilium is tested twice

A cluster has one network, so one lab test says nothing about the other. A release needs two green
ones, first with Calico and then with Cilium, when, for a cluster on one of
[two older releases](#since-which-release),

- the release manifest changes `cilium` or `cilium-cli`; or
- it has another k4all-operator, and GitHub's comparison of the two operators says "cilium"
  somewhere, in the name of a file or in its change. The operator sets Cilium's values, so a new
  one can restart every agent with other settings, as in v2.6.4 and v2.7.1. Tests, `docs/` and
  Markdown files do not count. A comparison that cannot be read, has 300 files (GitHub lists no
  more) or does not show the change of a file does count; or
- it has an image, and k4all's own files for it (`bootc/overlay`, `bootc/systemd` and
  `bootc/Containerfile`) changed something about Cilium: its name, or `lxc+`, the interfaces of its
  pods. The scripts there open the firewall for Cilium and restart its agents: v2.7.4 let `lxc+`
  through, and v2.6.5 changed the list of ports. The image is compared with the one that the nodes
  have on the older release. The rules are those of the operator. The release manifest is left out,
  because its entries are the first point.

Nobody has to do anything for it. `lab-candidate.yaml` starts the second run at its first look
after the first one is green, so three hours later at most: one lab does one job at a time. The
promotion says why there are two, with the names of the files, five at most, waits for both, and
names both in "What was tested" of the release. A release that has no change
about Cilium needs the first test only. If somebody tests it with Cilium all the same and that test
is red, it is not promoted.

The rule is `OF_CILIUM`, `OPERATOR` and `IN_THE_IMAGE` in `lab_gate.py`, next to `NEEDS_LAB`. It asks
often: of the 15 releases until v2.8.1 it finds fourteen. The word in a comment, or in a line beside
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

The size, the workloads and `start` depend only on the class of the release, and the lab starts from
the first of the two: a sync from the image release, and of the hops one from the oldest release with
one hop, blocked or not. No lab starts from a cluster patch, which has no ISO. So when Latest is one,
a cluster on Latest takes a way that no run takes. What moves on it moves in the lab too, except what
the release takes back.

## The result of a run

Each artifact has a `result.json`, which a job on a GitHub runner can read:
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

The **report** job of the workflow runs on a GitHub runner and tells apart:

- **passed** and **failed**: a lab ran the test. A test with a `fault` never passes;
- **no-lab**: no lab took the job, or none that offers its size. GitHub drops a job after 24 hours in the
  queue. It says nothing about the release;
- **error**: a lab took the job and left no clear answer, for example because
  it was switched off, or `result.json` is not of the scenario, version, start and
  fault that were asked for, or of another graph or manifest than the lab was given. The lab
  test of a candidate is an error too when it is green without a check that a release needs.
