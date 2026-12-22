# SPDX-License-Identifier: GPL-3.0-or-later
"""The security advisories of the kernel, the container runtimes, CRI-O and
Kubernetes against the versions the Latest release ships.

Red for a critical advisory that affects one of them; the others that affect
one are only listed. docs/security-advisories.md says which feeds these are
and what "critical" means for each. Facts: the advisories-*.json files of
watch-facts/advisories.sh. What cannot be told counts as affected, so that a
gap in a feed never looks like "nothing to report".
"""

import re

from release_planner.facts import FactError

TITLE = "Security advisories"

CRITICAL_SCORE = 9.0        # CVSS: 9.0 to 10 is "critical"
INFINITE = float("inf")

# (name, its advisories on GitHub, its package in the image)
GITHUB = (
    ("crun", "containers/crun", r"crun"),
    ("runc", "opencontainers/runc", r"runc"),
    ("CRI-O", "cri-o/cri-o", r"cri-o[0-9.]*"),
)

# What Kubernetes' CVE records call the programs of a node and of the control
# plane. The feed is also about projects k4all's image does not carry
# (ingress-nginx, cluster-api providers, CSI drivers).
KUBERNETES = {"kubernetes", "kubelet", "kubeadm", "kubectl", "kube-apiserver",
              "kube-controller-manager", "kube-scheduler", "kube-proxy"}

KERNEL = {"linux", "kernel", "linux kernel"}
NOT_NAMED = {"", "n/a"}

# Older CVE numbers are not looked at. Every version k4all still ships is from
# 2026 or later: what is left of them has no fix by design (CVE-2020-8554), or
# a record from before the versions had a format that can be compared.
FIRST_YEAR = 2024

VERSION = re.compile(r"(\d+)(?:\.(\d+|\*))?(?:\.(\d+|\*))?(?:[-~]?(?:alpha|beta|rc)[-.]?(\d+))?")
CVE = re.compile(r"CVE-\d{4}-\d+")


class Advisory:
    """One advisory that affects a shipped version. note: why that is not
    sure, if it is not."""

    def __init__(self, name, rating, link, critical=False, fixed=None, note=None):
        self.name = name
        self.rating = rating
        self.link = link
        self.critical = critical
        self.fixed = fixed
        self.note = note


def version_key(text):
    """A version as a tuple to compare, or None. A pre-release is before its
    release; ``6.12.*`` is after every 6.12."""
    if text == "*":
        return (INFINITE,) * 5
    found = VERSION.search(text or "")
    if not found:
        return None
    major, minor, patch, pre = found.groups()
    numbers = [INFINITE if part == "*" else int(part or 0) for part in (major, minor, patch)]
    if minor == "*":
        numbers[2] = INFINITE
    return tuple(numbers) + ((0, int(pre)) if pre else (1, 0))


def version_text(key):
    major, minor, patch, final, pre = key
    return "%d.%d%s%s" % (major, minor, ".%d" % patch if patch else "",
                          "" if final else "-rc.%d" % pre)


def next_fix(fixes, shipped):
    """The first of the fixed versions after the shipped one, as text."""
    later = [key for key in fixes if key > shipped and INFINITE not in key]
    return version_text(min(later)) if later else None


def too_old(cve):
    return int(cve.split("-")[1]) < FIRST_YEAR


def rate(cve, severity, scores, exploited):
    """(rating, is it critical). An advisory with no rating may be critical,
    and one that is being exploited is, whatever its rating."""
    severity = str(severity or "").lower()
    if severity not in ("low", "medium", "high", "critical"):
        score = max(scores, default=None)
        severity = "not rated" if score is None else (
            "critical" if score >= CRITICAL_SCORE else
            "high" if score >= 7 else "medium" if score >= 4 else "low")
    if any(score >= CRITICAL_SCORE for score in scores):
        severity = "critical"
    if cve in exploited:
        return "%s, known to be exploited" % severity, True
    return severity, severity in ("critical", "not rated")


# Advisories of a GitHub repository


def github_fix(advisory, project, shipped):
    """(is ``shipped`` affected, the version with the fix or None). The
    ranges are free text ("<= 1.36.5, <= 1.35.8" is one per minor line,
    ">= 1.5.0, <= 1.5.3" is one range), so the patched versions decide."""
    entries = advisory["vulnerabilities"] or []
    ours = [entry for entry in entries if project in (entry["package"]["name"] or "").lower()]
    ours = ours or [entry for entry in entries if not entry["package"]["name"]] or entries
    fixes = [version_key(match.group(0)) for entry in ours
             for match in re.finditer(r"\d+\.\d+(\.\d+)?(-rc\.?\d+)?", entry["patched_versions"] or "")]
    same_line = [key for key in fixes if key[:2] == shipped[:2]]
    if fixes:
        return shipped < max(same_line or fixes), next_fix(same_line or fixes, shipped)
    last = [version_key(text) for entry in ours
            for text in re.findall(r"<=?\s*v?(\d[\w.-]*)", entry["vulnerable_version_range"] or "")]
    return not last or shipped <= max(last), None


def github_advisories(facts, repository, shipped, exploited):
    project = repository.split("/")[1]
    doc = facts.json("advisories-%s.json" % project)
    if not doc:
        raise FactError("the feed is empty")
    found = []
    for advisory in doc:
        if advisory.get("withdrawn_at"):
            continue
        affected, fixed = github_fix(advisory, project, shipped)
        if not affected:
            continue
        ghsa = re.fullmatch(r"GHSA(-[0-9a-z]{4}){3}", advisory["ghsa_id"]).group(0)
        cve = CVE.fullmatch(advisory["cve_id"] or "")
        if cve and too_old(cve.group(0)):
            continue
        name = cve.group(0) if cve else ghsa
        scores = [entry["score"] for entry in (advisory.get("cvss_severities") or {}).values()
                  if entry and entry["score"]]
        rating, critical = rate(name, advisory["severity"], scores, exploited)
        found.append(Advisory(
            name, rating, "https://github.com/%s/security/advisories/%s" % (repository, ghsa),
            critical, fixed, None if fixed else "the advisory names no fixed version"))
    return found


# CVE records


def in_range(entry, shipped):
    """Whether ``shipped`` is in one entry of a record's versions; None when
    its text cannot be read."""
    first = version_key(entry.get("version"))
    if "lessThan" in entry:
        end = version_key(entry["lessThan"])
        return None if end is None else (first or (0,)) <= shipped < end
    if "lessThanOrEqual" in entry:
        end = version_key(entry["lessThanOrEqual"])
        return None if end is None else (first or (0,)) <= shipped <= end
    if first is None:
        return None
    text = entry["version"].strip()
    if text.startswith("<"):
        return shipped <= first
    bounds = [version_key(part) for part in text.split(" - ")]
    return bounds[0] <= shipped <= bounds[-1] if None not in bounds else None


def record_fix(record, products, shipped):
    """What a CVE record says about ``shipped``: (affected, the version with
    the fix or None). affected is None when the record names no version that
    can be read."""
    affected, unreadable, seen, fixes = False, False, False, []
    for product in record["containers"]["cna"].get("affected") or []:
        if (product.get("product") or "").lower() not in products:
            continue
        versions = [entry for entry in product.get("versions") or []
                    if entry.get("versionType") != "git"]
        if not versions:
            continue        # the same product again, by commit
        seen = True
        status = {}
        for entry in versions:
            status.setdefault(in_range(entry, shipped), set()).add(entry["status"])
            fixes.append(version_key(entry.get("lessThan") if entry["status"] == "affected"
                                     else entry.get("version")))
        inside = status.get(True, set())
        if inside - {"unaffected"} or (not inside and product.get("defaultStatus") == "affected"):
            affected = True
        elif not inside and None in status:
            unreadable = True
    if affected or (seen and not unreadable):
        return affected, next_fix([key for key in fixes if key], shipped)
    return None, None


def record_scores(record):
    return [metric["baseScore"] for entry in record["containers"]["cna"].get("metrics") or []
            for metric in entry.values() if isinstance(metric, dict) and "baseScore" in metric]


def record_of(records, cve):
    """The CVE record, or None when the CVE programme has none (yet)."""
    if cve not in records:
        raise FactError("no answer about %s, see the log of the run" % cve)
    record = records[cve]
    return None if record["cveMetadata"]["state"] == "NO RECORD" else record


def record_link(cve):
    return "https://www.cve.org/CVERecord?id=" + cve


def feed_rating(text):
    """The rating in the text of a Kubernetes advisory, which has no field for
    it: the first one near the CVSS score."""
    at = text.find("CVSS")
    near = re.search(r"\b(critical|high|medium|low)\b", text[max(0, at - 120):at + 420], re.I)
    return near.group(1) if at >= 0 and near else None


def kubernetes_advisories(facts, shipped, exploited):
    """(advisories, other lines of the report)"""
    items = facts.json("advisories-kubernetes.json")["items"]
    if not items:
        raise FactError("the feed is empty")
    records = facts.json("advisories-records.json")
    found, elsewhere = [], []
    for item in items:
        cve = CVE.fullmatch(item["id"]).group(0)
        if too_old(cve):
            continue
        record = record_of(records, cve)
        if record is None:
            rating, critical = rate(cve, feed_rating(item["content_text"]), [], exploited)
            found.append(Advisory(cve, rating, record_link(cve), critical,
                                  note="no CVE record says which versions"))
            continue
        if record["cveMetadata"]["state"] == "REJECTED":
            continue
        rating, critical = rate(cve, None, record_scores(record), exploited)
        products = {(entry.get("product") or "").lower()
                    for entry in record["containers"]["cna"].get("affected") or []} - NOT_NAMED
        if products and not KUBERNETES & products:
            if critical:
                elsewhere.append("%s (%s)" % (cve, ", ".join(sorted(products))))
            continue
        affected, fixed = record_fix(record, KUBERNETES, shipped)
        if affected is not False:
            found.append(Advisory(cve, rating, record_link(cve), critical, fixed,
                                  "its record names no version" if affected is None else None))
    lines = ["critical or not rated in the Kubernetes CVE feed, but about projects that are not in the image: "
             + "; ".join(elsewhere)] if elsewhere else []
    return found, lines


# The kernel


def exploited_kernel(facts, shipped):
    listed = [CVE.fullmatch(entry["cveID"])
              for entry in facts.json("advisories-kev.json")["vulnerabilities"]
              if entry["vendorProject"] == "Linux"]
    if not listed:
        raise FactError("the feed names no vulnerability of Linux")
    records = facts.json("advisories-records.json")
    found = []
    for cve in (match.group(0) for match in listed):
        if too_old(cve):
            continue
        record = record_of(records, cve)
        affected, fixed = record_fix(record, KERNEL, shipped) if record else (None, None)
        if affected is not False:
            found.append(Advisory(cve, "known to be exploited", record_link(cve), True, fixed,
                                  "its record names no version" if affected is None else None))
    return found


def build_key(text):
    """The version-release of an RPM as a tuple: no epoch, no pre-release."""
    return tuple(int(number) for number in re.findall(r"\d+", text))


def fedora_kernel(facts, shipped):
    """The security updates of Fedora with a newer kernel than the shipped
    build: the urgent ones, also those that a newer update replaced, and the
    newest of the others."""
    urgent, others = [], {}
    for update in facts.json("advisories-bodhi-kernel.json")["updates"]:
        builds = [build["nvr"][len("kernel-"):] for build in update["builds"]
                  if re.match(r"kernel-\d", build["nvr"])]
        if update["status"] == "unpushed" or not any(
                build_key(build) > build_key(shipped) for build in builds):
            continue
        alias = re.fullmatch(r"FEDORA-\d{4}-[0-9a-f]+", update["alias"]).group(0)
        severity = re.sub(r"\W", "", update["severity"])
        build = re.sub(r"[^\w.-]", "", builds[0])
        advisory = Advisory("Fedora's security update " + alias, severity,
                            "https://bodhi.fedoraproject.org/updates/" + alias,
                            severity == "urgent", build)
        if advisory.critical:
            urgent.append(advisory)
        else:
            others[build_key(build)] = advisory
    return urgent + [others[key] for key in sorted(others)[-1:]]


# The check


def package(packages, pattern):
    """The version-release of the one package that matches."""
    found = [version for name, version in packages.items() if re.fullmatch(pattern, name)]
    if len(found) != 1 or version_key(found[0]) is None:
        raise FactError("the image has no version of it")
    return found[0]


def check(facts):
    shipped = facts.json("advisories-shipped.json")
    release, packages = shipped["release"], shipped["packages"]
    red, lines = [], []

    def report(name, pattern, feed, advisories, verb="is affected by"):
        """Adds what ``advisories(version-release)`` finds, or that it could
        not look."""
        try:
            build = package(packages, pattern)
            found = advisories(build)
        except FactError as exc:
            red.append("could not check %s against %s: %s" % (name, feed, exc))
            return
        except (AttributeError, KeyError, TypeError, ValueError, IndexError):
            red.append("could not check %s against %s: it is not in the known format"
                       % (name, feed))
            return
        version = build.split("-")[0]
        for advisory in found:
            text = "%s %s (%s) %s %s (%s)" % (
                name, version, release, "may be affected by" if advisory.note else verb,
                advisory.name, advisory.rating)
            if advisory.note:
                text += ", " + advisory.note
            if advisory.fixed:
                text += ", fixed in " + advisory.fixed
            (red if advisory.critical else lines).append("%s: %s" % (text, advisory.link))
        if not found:
            lines.append("%s %s (%s): nothing in %s" % (name, version, release, feed))

    try:
        exploited = {entry["cveID"] for entry in facts.json("advisories-kev.json")["vulnerabilities"]}
    except (FactError, KeyError, TypeError):
        exploited = set()       # red already: the kernel is checked against it

    report("the kernel", r"kernel-core", "the known exploited vulnerabilities",
           lambda build: exploited_kernel(facts, version_key(build.split("-")[0])))
    report("the kernel", r"kernel-core", "Fedora's security updates",
           lambda build: fedora_kernel(facts, build), verb="is older than")
    for name, repository, pattern in GITHUB:
        report(name, pattern, "the advisories of " + repository,
               lambda build, repository=repository: github_advisories(
                   facts, repository, version_key(build.split("-")[0]), exploited))

    def kubernetes(build):
        found, others = kubernetes_advisories(facts, version_key(build.split("-")[0]), exploited)
        lines.extend(others)
        return found
    report("Kubernetes", r"kubelet", "the Kubernetes CVE feed", kubernetes)
    return red, lines
