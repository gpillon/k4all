# Lending a lab: the lab runner

Some tests of a k4all release need several nodes, more than GitHub's own
runners can hold. They run on a **lab runner**: one VM in your lab, which
takes jobs of this repository. The k4all nodes are VMs inside that VM.
Whichever lab is on takes the next job.

There are two ways to lend one: a plain VM, which most of this page is about,
or a Kubernetes cluster with KubeVirt, which makes a new VM for each job: see
[On Kubernetes](#on-kubernetes).

This page is for lab owners. The recipe is in
[`bootc/tests/lab/runner`](../bootc/tests/lab/runner). What the tests do, and how to read a result:
[lab-tests.md](lab-tests.md).

## Minimum size

| Label | Nodes | vCPU | RAM | Disk |
|---|---|---|---|---|
| `lab-3node` | 3 | about 12 | about 48 GiB | about 400 GB |
| `lab-3node`, for a cluster of [three control planes](lab-tests.md#three-control-planes) | 3 | the same | the same | the same |
| `lab-2node` | 2 | about 8 | about 32 GiB, or less with [smaller nodes](#smaller-nodes) | about 80 GB |
| `lab-3small` | 3 | about 8 | about 24 GiB | about 80 GB |

The label says which jobs your lab takes. Each nested node of a cluster gets 4
vCPU, 12 GiB and a thin disk of 100 GB; the rest is for the VM itself, which
keeps the nodes' disks in its cache. Two nodes never have Ceph, and fill little
of their disks: a fresh install and a hop wrote 26 GB. The three nodes of `lab-3small`
have 5.5 GiB each and never have Ceph. That size is for the scenario `install` only. The smoke job asks for
no size: every lab takes it. A test with three control planes (`size` = `lab-3control`)
asks for the label `lab-3node`: its nodes are as large, so your lab has no other label to
offer. Each of them runs an API server and etcd in its own memory, and all three
write etcd to the same disk of your machine. A job that asks for a size no lab offers waits,
and ends after 24 hours as [no-lab](lab-tests.md#the-result-of-a-run).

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
16 GiB for nodes of 4608. The smaller of the two is not tested. Less than 4096,
what k4all itself needs, is refused. A job that finds too little memory ends
red at its first check, which says how much is needed.

Do not set it for `lab-3node`: its nodes run Ceph and need 13312, and the check
refuses any other value. The smoke job and `lab-3small` do not use it.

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

The second barrier is a part of the template: after a change of these two scripts,
build the template again.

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
([without a version](lab-tests.md#without-a-version) says what that is).
Try it first. The scenarios `install`, `hop` and `sync` make a cluster: see
[The install scenario](lab-tests.md#the-install-scenario),
[The hop scenario](lab-tests.md#the-hop-scenario) and
[The sync scenario](lab-tests.md#the-sync-scenario).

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
`lab-3node`, `lab-2node` and `lab-3small`, for the VM of `vm.yaml` as it is. If you made
the VM smaller, leave `lab-3node` out, else jobs for three nodes with Ceph come and fail
at the check of the size:

- with Argo CD, in your copy of `argocd-runners.yaml`, next to `maxRunners`:
  `scaleSetLabels: [self-hosted, k4all-lab, lab-2node, lab-3small]`;
- with `helm`, add
  `--set-json 'scaleSetLabels=["self-hosted","k4all-lab","lab-2node","lab-3small"]'` to
  every install and upgrade.

The cluster needs memory of its own next to the VM. One node with 78 GiB, 20 threads
and one rotating disk is enough for `lab-3node`: 26 GiB stay free. The disk is the
slow part: while the nodes are installed, etcd on that disk waits 34 ms for a flush
in place of 1 ms, and keeps its leader.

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
size and workloads. One that finds none installs the release, and says so. A cluster with three control
planes is always installed. A set is a
cluster and knows nothing of scenarios: the same one serves a hop and a sync.

You make them, not the jobs. A job's VM is thrown away with its disks, and what
one job writes must not decide the result of another. Name all the sets your lab
shall have, each as RELEASE/SIZE/WORKLOADS:

```bash
kubectl apply -k kubevirt       # before the first time: the launcher that hands them out, and its rights
kubevirt/build-golden.sh v2.7.7/lab-3node/ceph-vm v2.7.2/lab-3node/ceph-vm
```

A cluster with [Cilium](lab-tests.md#a-cluster-with-cilium) has sets of its own, with `-cilium` at the end:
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
a day, at 09:41 UTC. A release that becomes Latest later on that day is found on the next
morning. It reads the upgrade graph of the Latest release, and wants the sets of the
newest release with an image and of its `minFrom`, each as `/lab-3node/ceph-vm` and as `/lab-3node/ceph-vm-cilium`. When one is
missing it runs `build-golden.sh`, first for the sets with Calico, which every release needs,
and then for those with Cilium.

- It works only while the lab is idle: no VM in the namespace, no job, not
  [paused](#keep-it-going). It waits up to 11 hours for that, for both builds together.
- A set holds about 40 GiB of the thin disk, so the four hold about 160. While a build works, the old
  snapshot is there too, so keep room for twice as much.
- To make a set takes 70 to 90 minutes, and to copy one that is still good about 20.
- A job that comes during a build goes first: the build is stopped, its VM and its disks go,
  and it begins again when the lab is idle. The sets of a build that ended stay.
- It is a thing of the lab: GitHub does not know of it and gives it no credential, and it
  turns nothing red there. When it fails, the next test installs its cluster and takes
  longer. `kubectl -n k4all-lab logs job/NAME` says why. It tries again the next day.
- It knows which sets there are from an annotation that `build-golden.sh` writes on the
  snapshot. For golden disks without it the first run makes new ones, and copies what is
  still good.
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
