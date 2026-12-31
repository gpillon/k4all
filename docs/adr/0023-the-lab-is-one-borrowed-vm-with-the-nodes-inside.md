# The lab is one borrowed VM with the nodes inside it, and its word counts for the lab tests only

A cluster of several nodes, with Ceph and a guest that must move, finds what one node in a
VM does not ([ADR-0012](0012-patches-are-cluster-or-node-patches.md)). It needs about 48 GiB
of memory, and a hosted runner of GitHub has 16. So the machine is somebody's: a lab.

A lab lends one VM, the **lab runner**, and nothing else:

- The k4all nodes are VMs **inside** that VM, on a private network that has the same
  addresses in every lab. So any lab that is on and large enough can take a job, and no test
  depends on whose lab it is.
- The VM takes one job and is thrown away.
- The job has no access to the lab's hypervisor or cluster, and no credential that can
  publish or push. It does not use the cache of GitHub Actions, which other runs read.
- It starts by hand or by the clock, and never for a pull request. The logs are public, so the
  lab's own settings are redacted from them.

**Why its word counts for no more.** The machine belongs to somebody else, and a job can
upload a result under any name. So the promotion takes the result of a lab test only from a
run of the lab's own workflow on `main`, as a job on a hosted runner wrote it down, and only
when GitHub too says that the run was green. A lab that lies can pass a release in the lab
test, or hold it up. It cannot speak for another check, and it cannot change a file or
publish one.

## What it cannot prove

- Real hardware: virtual functions of a GPU, old CPUs, RAID controllers, real NICs.
- KubeVirt guests at native speed: inside a nested node they run in emulation.
- arm64.
- What the tests do not build: more than three control planes, Multus, Argo CD.

The report of a lab test names the components that it did not test. A test by hand of what is
in this list is a decision for each release, and no gate. arm64 relies on the reports of its
users.

## Considered options

- The nodes as VMs of the lab's own hypervisor or cluster. It is faster and could reach real
  hardware. Rejected: the job would hold a credential of the lab, and each kind of lab would
  need its own driver.
- The tests in the pod of a runner on Kubernetes. Rejected: they need root and the network of
  the machine, so a job would own the lab's node.
- Larger hosted runners. Rejected: GitHub offers them to organizations with a paid plan only,
  bills them by the minute, and does not support nested virtualization officially
  ([the comparison](https://github.com/gpillon/k4all/issues/230#issuecomment-7977688853)).
- Promote a cluster patch without the lab when none was on for some days, with a note.
  Rejected: no release is to skip the lab test without the maintainer's knowing.

## Consequences

- With no lab on, releases wait. More than one lab can be on, and any of them takes the job.
- Tests are slow, because the nodes are nested. Disks of a cluster that is installed already
  (golden disks) save time, and no more than that: a test without them installs the cluster,
  and gives the same verdict.
- A lab on Kubernetes starts a VM for each job, but keeps a GitHub credential that
  administers the repository. So only an administrator of the repository can lend one
  ([lab-runner.md](../lab-runner.md)).
