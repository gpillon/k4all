# Security advisories in the watch

Every week the watch (`.github/workflows/release-watch.yaml`) compares
what the Latest release ships with the public security advisories about it.
These turn the watch red and go to its `ready-for-human` issue, with the fixed
version and a link:

- a **critical** advisory that affects a shipped version;
- for **crun, runc and CRI-O**, a **high** one too. A container escape is
  usually rated high (CVE-2024-21626, "Leaky Vessels", was 8.6), and on
  2026-12-22 neither runc nor crun had ever published a critical advisory;
- for the **kernel** and for the **QEMU of KubeVirt**, one that
  [crosses a security border](#what-crosses-a-security-border), as soon as k4all
  can take its repair.

The others that affect a shipped version are only listed in the run's summary,
and so is one that has an [acknowledgement](#acknowledgements). Of the holes that cross a
security border and have no repair, the summary only says
[how many there are](#holes-without-a-repair).

The watch reports, and for a red advisory of the nodes it can start the node track:
["A critical advisory starts the node track"](releasing.md#a-critical-advisory-starts-the-node-track).
That is off unless `criticalAdvisories` is on. For the others, someone decides whether to cut a
release. A red watch never holds a release that is on its way: a patch is not worse because the
kernel that users have has a hole, and the repair is a release itself. The cluster
track only asks whether the watch ran, and the merge, the cut and the promotion do
not look at it.

## What is shipped

Fedora decides the versions of the kernel, crun, runc and CRI-O when the image
is built, so no file of the repository has them. The watch pulls the image of
the Latest release and asks its RPM database. When Latest is a cluster patch,
which has no image, that is the image of its image release, the one the nodes
run, and an advisory names that release. A fix that is on main but not in
the Latest release does not count: the nodes do not have it.

crun is checked next to runc because it is the one CRI-O runs containers with.
runc is in the image too, but CRI-O uses it only if an admin configures it.

The node image has no QEMU for virtual machines. KubeVirt starts each one with the
QEMU in its own image, `virt-launcher`, on the kernel of the node. That image has no
list of its packages, so the watch starts its `qemu-kvm --version`, for the KubeVirt
that the release manifest of the Latest release names.

## The feeds, and what is red

| What | Feed | Red |
|---|---|---|
| Kernel | [CISA's known exploited vulnerabilities](https://www.cisa.gov/known-exploited-vulnerabilities-catalog) of Linux, from CISA's [mirror on GitHub](https://github.com/cisagov/kev-data). The [CVE record](https://www.cve.org/) has the fixed version of each kernel line | every one that affects the shipped kernel |
| Kernel | [Bodhi](https://bodhi.fedoraproject.org/), Fedora's security updates of the kernel for the image's Fedora major | severity `urgent`, the highest of Bodhi, and a build newer than the shipped one |
| Kernel | [OSV](https://osv.dev/), asked for exactly the shipped version. It has the ranges and the scores of the kernel's own CVE team | crosses a security border, with a score of 8.8 or more, and has a repair |
| QEMU of KubeVirt | [Red Hat's list](https://access.redhat.com/security/security-updates/cve) for `qemu-kvm`, which KubeVirt takes from CentOS Stream. The [changelog of that package](https://gitlab.com/redhat/centos-stream/rpms/qemu-kvm) says which build has which repair | crosses a security border, with a score of 8.2 or more, and has a repair |
| crun, runc, CRI-O | The security advisories of [containers/crun](https://github.com/containers/crun/security/advisories), [opencontainers/runc](https://github.com/opencontainers/runc/security/advisories) and [cri-o/cri-o](https://github.com/cri-o/cri-o/security/advisories) on GitHub | rated critical or high, or a CVSS score of 7.0 or more, or known to be exploited |
| Kubernetes | The [official CVE feed](https://kubernetes.io/docs/reference/issues-security/official-cve-feed/). The CVE record has the product, the versions and the score | a CVSS score of 9.0 or more, or known to be exploited |

"Known to be exploited" means that the CVE is in CISA's catalog.

What is not red is listed in the summary: of Fedora's kernel updates the newest of
each severity, so a "high" one does not disappear behind a newer "medium" one.

An entry of the Kubernetes feed without versions in a CVE record can be about
another project (CVE-2025-14269 is about Headlamp), so its own text is compared
with the release manifest of the Latest release: when that says for certain that
k4all's version has the fix, or that it is about a CSI driver that k4all does not
ship, the entry is only a line of the summary, and when k4all's version is affected,
it is an advisory about that component. In any doubt the entry is listed with its
title, and a person has to look.

What cannot be told counts as critical: an advisory with no rating, or one
that is critical and does not say which versions it affects. Only the holes of the
kernel and of QEMU without a score do not: most holes of the kernel never get one,
so the summary says how many there are. A feed, or a CVE record, that cannot be
fetched or read is red with "could not check", and the other feeds are still
checked. The same goes for an answer that looks complete and is not:

- OSV knows nothing about a very old kernel, or has a score for none of its holes;
- OSV has a hundred holes or more of the shipped kernel that are older than three days, and
  no score. The kernel's team gives a score a day or more after it publishes a hole;
- Red Hat's list lacks a hole that is always in it, or most of its scores;
- Fedora names no kernel as new as the shipped one.

A source that hangs costs its own answer and not the others. Each script with facts has a
limit of 15 minutes and all of them together one of 25, inside the 30 of the job: what is
fetched by then counts, and the report and the issue always come.

## What crosses a security border

A hole that leads from a virtual machine or a container to the node does more harm
than its rating says: root in one virtual machine is then no longer kept inside it.
CVSS has a field for it, the scope: "changed" means that the attack ends behind another
border than the one where it starts.

| | Kernel | QEMU of KubeVirt |
|---|---|---|
| Counts from a score of | 8.8 | 8.2 |
| A repair exists when | the newest stable kernel of the image's Fedora does not have the hole | the QEMU of a newer KubeVirt has it: the newest one of the same minor, or the newest of all |
| What brings it | a node patch | a cluster patch that moves the pins `kubevirt` and `virtctl`. A new minor of KubeVirt is a decision first |
| Is a rebuild of the image enough | yes, once the base image `fedora-bootc` has that kernel. The watch says whether it does | no |
| On the cluster | each node reboots once | no reboot. A virtual machine that can migrate moves to the new QEMU by itself. Another one keeps the old QEMU until it is stopped and started |

The limits differ because the two teams count differently. An attack from inside a
virtual machine needs root in there. Red Hat usually counts that as "high privileges",
and 8.2 is then the highest possible score. The kernel's team does not count it.
Below the limits stay the holes that are hard to use, also when they lead to the node, and
for the kernel those that give less than full control of the node or need root where the
attack starts.

A hole of the kernel does not count when its CVE record says that it is only in the code
of a processor that no image of k4all is for, or in the drivers of Xen or Hyper-V. The
other side of those drivers is another hypervisor, and nothing in the cluster. The summary
says how many are left out. What KVM itself offers its guests under those two names counts,
and so does a hole whose record does not name its files.

**With a repair the hole is red.** The reason names the hole, its title, the version
with the fix, the class of release that brings it, and whether a rebuild is enough.

### Holes without a repair

A run of the watch is public. So of a hole that nobody can repair yet it says neither the
name nor the address, only that there is one: "2 holes of the QEMU of KubeVirt that reach
the limit are open, and there is no repair yet". The log and the files of the run do not
name it either. A hole of the kernel that is known to be exploited is the exception: it is
red with its name, also without a repair, because then people must act. Any other one is
not red, because nobody can do anything about it, and the status page does not show it. The
watch asks the same sources each week, so the hole turns red by itself, with its name, in
the first run after the repair is there.

A maintainer sees the names on their own computer, in a clone with the tags of k4all:

```bash
facts="$(mktemp -d)"
GH_TOKEN="$(gh auth token)" bash bootc/upgrade/watch-facts/advisories.sh "$facts"
python3 bootc/upgrade/release-planner.py open-holes --facts "$facts"
rm -rf "$facts"
```

This takes some minutes and needs Docker, `skopeo`, `jq` and `gh`. It downloads the node image
(1.6 GB) and up to three launchers of KubeVirt (0.5 GB each), one at a time, and removes each
one again. `open-holes` refuses to run in GitHub Actions. What it prints, and the folder with
the facts, do not belong in a public issue or pull request, nor in the clone.

## Faults inside the images of the components

A second job of the watch, `images of the components`, looks into the images of the components in the release
manifest on `main`. Its table is in the summary of the run of the watch. It names the **updates that take known faults away**:

| Component | Update | Kind | Critical | High | The worst |
|---|---|---|---|---|---|
| one | one v1.2.0 → v1.3.0 (on hold until 2027-03-31) | a person decides | 2 | 9 | CVE-2026-00001 in `openssl`, **exploited**; ... |

- A row is there only when a newer version of the component is out and no longer has at least one fault that is rated
  critical or high, or that is known to be used in attacks. The kinds are the ones of the watch's list of updates: `a small
  update` is one of the same line, `a person decides` is a new line, also one with a hold, and `waits` is a version that is
  younger than 7 days or that moves together with another one.
- Of the critical faults that no update takes away there is only a number for each component. Nobody here can repair them, and
  [a run is public](#holes-without-a-repair).
- What could not be read is listed as "Not looked at".

**It only tells.** It opens no issue, it never makes the watch red, it holds no release, and the status page does not show it.
Use it to decide on an update that waits for you, or on a hold: a hold that keeps an exploited fault in the clusters deserves
another look.

The images are the ones that the charts and manifests name with k4all's settings, and the ones that `moreImages` in
`bump-policy.yaml` lists for an operator that starts them by itself. The scanner is [Grype](https://github.com/anchore/grype)
with its own free list of known faults. It reads the images out of their registries and runs none. It gets no token, and its
job has no right to write. It compares versions: whether a fault can be reached in a k4all cluster, it does not know. It sees
neither a program that an image does not list as a package, nor the arm64 build.

The rules are in `bootc/upgrade/release_planner/component_faults.py`, the way there is `bootc/upgrade/component-faults.sh`.

## Acknowledgements

An advisory that a human judged not relevant for k4all gets an entry in
`bootc/upgrade/acknowledgements.yaml`, through a pull request:

```yaml
acknowledgements:
  - advisory: CVE-2024-21626
    reason: why it does not matter for k4all
    decidedBy: "#123"
```

`advisory` is the identifier the watch prints, or the `GHSA-...` of its link.
`decidedBy` is a person or a pull request. All three fields are required: the
tests of a pull request refuse a file with an entry that lacks one, and
`release-planner.py acknowledgements` checks it by hand. If such a file gets
to main anyway, the watch is red and no entry counts.

An acknowledged advisory is listed in the summary with its reason, does not
turn the watch red, and never starts the node track or a release. "Could not check" cannot be
acknowledged. The file is public, so a hole that the watch only counts gets no entry
before it is red.

An entry that matches no advisory affecting the Latest release is reported in
the summary as stale, and does not turn the watch red: usually a release has
the fix, and the entry can go. When a feed could not be read, no entry is
called stale.

## Limits

- **Few kernel vulnerabilities get a rating.** Fedora rated no kernel update
  of Fedora 43 and 44 `urgent`, and the NVD has no critical score for recent
  kernels. The catalog of exploited vulnerabilities comes after the first attacks.
  The scores in OSV come earlier, but only some of the holes have one, and a number
  comes only after the repair. "Nothing" does not mean that a kernel has no holes.
- A hole of the kernel that crosses a security border can still be in a part that the
  nodes do not use. Its title helps to tell, and it gets an acknowledgement.
- The changelog of `qemu-kvm` names some of its CVEs and not all. When only a repair
  for Red Hat Enterprise Linux is known, the first build of CentOS Stream since that
  day counts as the one with the fix, and the watch says that only the dates say so.
  A hole of a shipped QEMU that is that new is then counted as "in doubt".
- Of the launcher of KubeVirt only the QEMU is looked at, and not libvirt: that image has no list of
  its packages, so the job for the images sees only the programs of KubeVirt itself in it.
- Next to that QEMU only the node image's own programs can make the watch red: for Kubernetes
  the control plane, kubelet, kubeadm and kubectl. The components of the release manifest
  cannot, but for the entries of the Kubernetes feed without versions in a CVE
  record: one with a record counts as another project, also when k4all ships it
  (csi-driver-nfs). The Kubernetes feed also names other projects (ingress-nginx,
  cluster-api providers): the summary lists their critical advisories in one
  line, so that a new name for a part of Kubernetes is noticed.
- CVE numbers from before 2024 are not looked at. Those still open have no fix
  by design, or a record whose versions cannot be compared.
- An advisory on GitHub that affects only a minor line newer than the shipped
  one counts as affecting it: its ranges are free text, so only the fixed
  versions are read.
- An acknowledgement counts until it is removed, also when the advisory later
  gets a worse rating or becomes known to be exploited. The summary shows the
  current rating next to the reason.
- Versions are compared, not patches. When Fedora adds a fix to its package
  without moving to the fixed version, the advisory stays.
- GitHub's reviewed advisory database and the NVD are not used: on 2026-12-22
  the first had none of the CRI-O advisories of 2026.

The rules are in `bootc/upgrade/release_planner/watch_checks/advisories.py`, the
ones for a security border in `bootc/upgrade/release_planner/guest_escapes.py`, and
the fetches in `bootc/upgrade/watch-facts/advisories.sh`. Each address there
can be replaced through an environment variable, to see what an unreachable
feed does.
