# Security advisories in the release watch

The weekly release watch (`.github/workflows/release-watch.yaml`) compares
what the Latest release ships with the public security advisories about it.
A critical advisory that affects a shipped version turns the watch red and
goes to its `ready-for-human` issue, with the fixed version and a link. The
others that affect a shipped version are only listed in the run's summary.

The watch only reports. Someone decides whether to cut a node patch.

## What is shipped

Fedora decides the versions of the kernel, crun, runc and CRI-O when the image
is built, so no file of the repository has them. The watch pulls the image of
the Latest release and asks its RPM database. A fix that is on main but not in
the Latest release does not count: the nodes do not have it.

crun is checked next to runc because it is the one CRI-O runs containers with.
runc is in the image too, but CRI-O uses it only if an admin configures it.

## The feeds, and what "critical" means

| What | Feed | Critical |
|---|---|---|
| Kernel | [CISA's known exploited vulnerabilities](https://www.cisa.gov/known-exploited-vulnerabilities-catalog) of Linux, from CISA's [mirror on GitHub](https://github.com/cisagov/kev-data). The [CVE record](https://www.cve.org/) has the fixed version of each kernel line | every one that affects the shipped kernel |
| Kernel | [Bodhi](https://bodhi.fedoraproject.org/), Fedora's security updates of the kernel for the image's Fedora major | severity `urgent`, the highest of Bodhi, and a build newer than the shipped one |
| crun, runc, CRI-O | The security advisories of [containers/crun](https://github.com/containers/crun/security/advisories), [opencontainers/runc](https://github.com/opencontainers/runc/security/advisories) and [cri-o/cri-o](https://github.com/cri-o/cri-o/security/advisories) on GitHub | rated critical, or a CVSS score of 9.0 or more, or known to be exploited |
| Kubernetes | The [official CVE feed](https://kubernetes.io/docs/reference/issues-security/official-cve-feed/). The CVE record has the product, the versions and the score | a CVSS score of 9.0 or more, or known to be exploited |

"Known to be exploited" means that the CVE is in CISA's catalog.

What cannot be told counts as critical: an advisory with no rating, or one
that is critical and does not say which versions it affects. A feed, or a CVE
record, that cannot be fetched or read is red with "could not check", and the
other feeds are still checked.

## Limits

- **A container escape in runc or crun is usually rated `high`** and so is
  listed, not red. CVE-2024-21626 ("Leaky Vessels", 8.6) was one. On
  2026-12-22 neither project had ever published an advisory rated critical.
- **Few kernel vulnerabilities get a rating.** Fedora rated no kernel update
  of Fedora 43 and 44 `urgent`, and the NVD has no critical score for recent
  kernels. The catalog of exploited vulnerabilities is the signal that works,
  but it comes after the first attacks.
- Only the node image's own programs are checked: for Kubernetes the control
  plane, kubelet, kubeadm and kubectl. The components of the release manifest
  are not. The Kubernetes feed also names other projects (ingress-nginx,
  cluster-api providers): the summary lists their critical advisories in one
  line, so that a new name for a part of Kubernetes is noticed.
- CVE numbers from before 2024 are not looked at. Those still open have no fix
  by design, or a record whose versions cannot be compared.
- An advisory on GitHub that affects only a minor line newer than the shipped
  one counts as affecting it: its ranges are free text, so only the fixed
  versions are read.
- A critical advisory that someone judged harmless for k4all cannot be
  acknowledged: it stays red until a release has the fix.
- Versions are compared, not patches. When Fedora adds a fix to its package
  without moving to the fixed version, the advisory stays.
- GitHub's reviewed advisory database and the NVD are not used: on 2026-12-22
  the first had none of the CRI-O advisories of 2026.

The rules are in `bootc/upgrade/release_planner/watch_checks/advisories.py`,
the fetches in `bootc/upgrade/watch-facts/advisories.sh`. Each address there
can be replaced through an environment variable, to see what an unreachable
feed does.
