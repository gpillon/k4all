# Security advisories in the watch

Every week the watch (`.github/workflows/release-watch.yaml`) compares
what the Latest release ships with the public security advisories about it.
These turn the watch red and go to its `ready-for-human` issue, with the fixed
version and a link:

- a **critical** advisory that affects a shipped version;
- for **crun, runc and CRI-O**, a **high** one too. A container escape is
  usually rated high (CVE-2024-21626, "Leaky Vessels", was 8.6), and on
  2026-12-22 neither runc nor crun had ever published a critical advisory.

The others that affect a shipped version are only listed in the run's summary,
and so is one that has an [acknowledgement](#acknowledgements).

The watch only reports. Someone decides whether to cut a node patch.

## What is shipped

Fedora decides the versions of the kernel, crun, runc and CRI-O when the image
is built, so no file of the repository has them. The watch pulls the image of
the Latest release and asks its RPM database. When Latest is a cluster patch,
which has no image, that is the image of its image release, the one the nodes
run, and an advisory names that release. A fix that is on main but not in
the Latest release does not count: the nodes do not have it.

crun is checked next to runc because it is the one CRI-O runs containers with.
runc is in the image too, but CRI-O uses it only if an admin configures it.

## The feeds, and what is red

| What | Feed | Red |
|---|---|---|
| Kernel | [CISA's known exploited vulnerabilities](https://www.cisa.gov/known-exploited-vulnerabilities-catalog) of Linux, from CISA's [mirror on GitHub](https://github.com/cisagov/kev-data). The [CVE record](https://www.cve.org/) has the fixed version of each kernel line | every one that affects the shipped kernel |
| Kernel | [Bodhi](https://bodhi.fedoraproject.org/), Fedora's security updates of the kernel for the image's Fedora major | severity `urgent`, the highest of Bodhi, and a build newer than the shipped one |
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
that is critical and does not say which versions it affects. A feed, or a CVE
record, that cannot be fetched or read is red with "could not check", and the
other feeds are still checked.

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
turn the watch red, and never starts a release. "Could not check" cannot be
acknowledged.

An entry that matches no advisory affecting the Latest release is reported in
the summary as stale, and does not turn the watch red: usually a release has
the fix, and the entry can go. When a feed could not be read, no entry is
called stale.

## Limits

- **Few kernel vulnerabilities get a rating.** Fedora rated no kernel update
  of Fedora 43 and 44 `urgent`, and the NVD has no critical score for recent
  kernels. The catalog of exploited vulnerabilities is the signal that works,
  but it comes after the first attacks.
- Only the node image's own programs are checked: for Kubernetes the control
  plane, kubelet, kubeadm and kubectl. The components of the release manifest
  are not, but for the entries of the Kubernetes feed without versions in a CVE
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

The rules are in `bootc/upgrade/release_planner/watch_checks/advisories.py`,
the fetches in `bootc/upgrade/watch-facts/advisories.sh`. Each address there
can be replaced through an environment variable, to see what an unreachable
feed does.
