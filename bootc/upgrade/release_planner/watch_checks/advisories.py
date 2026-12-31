# SPDX-License-Identifier: GPL-3.0-or-later
"""The security advisories of the kernel, the container runtimes, CRI-O and
Kubernetes against the versions the Latest release ships. The Kubernetes feed can
be about a component of the release manifest too (release_planner/feed_text.py).

Red for a critical advisory that affects one of them, for a high one of crun,
runc or CRI-O, and for a hole of the kernel, or of the QEMU in KubeVirt's
launcher, that crosses a security border and has a repair
(release_planner/guest_escapes.py); the others that affect one are only listed, and
without a repair only the number of those holes: a run is public.
docs/security-advisories.md says which feeds these are and what "critical"
and "high" mean for each. An acknowledged one (release_planner/acknowledgements.py)
is never red. Facts: the advisories-*.json files of
watch-facts/advisories.sh. What cannot be told counts as affected, so that a
gap in a feed never looks like "nothing to report".
"""

import functools
import re

from release_planner import feed_text, guest_escapes, one_line
from release_planner.acknowledgements import ACKNOWLEDGEMENTS, load_acknowledgements
from release_planner.entries import EntryError
from release_planner.facts import FactError

TITLE = "Security advisories"
FEED_ISSUE = re.compile(r"https://github\.com/kubernetes/kubernetes/issues/\d+")
TITLE_LIMIT = 120

# worst first, with the lowest CVSS score of each
RATINGS = (("critical", 9.0), ("high", 7.0), ("medium", 4.0), ("low", 0.0))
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
    """One advisory that affects a shipped version. red: its rating needs a
    human. note: why it is not sure that it affects it, if it is not. ids:
    its identifiers, the first one for an acknowledgement (default: name).
    component: (name, version, release) of a component of the release manifest,
    when it affects that one and not what was asked for. how: what brings the
    fix. title: what feed_title() makes of it. counted: "" or why only the number
    of these is shown, one of the texts of COUNTED."""

    def __init__(self, name, rating, link, red=False, fixed=None, note=None, ids=None,
                 component=None, how=None, title="", counted=""):
        self.name = name
        self.ids = ids or (name,)
        self.rating = rating
        self.link = link
        self.red = red
        self.fixed = fixed
        self.note = note
        self.component = component
        self.how = how
        self.title = title
        self.counted = counted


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


def rate(cve, severity, scores, exploited, red=("critical",)):
    """(rating, is it red): the worse of the severity and the highest score.
    ``red``: the ratings that are. An advisory with no rating may be critical,
    and one that is being exploited is, whatever its rating."""
    severity = str(severity or "").lower()
    rating = next((name for name, lowest in RATINGS
                   if name == severity or any(score >= lowest for score in scores)), None)
    if cve in exploited:
        return "%s, known to be exploited" % (rating or "not rated"), True
    return rating or "not rated", rating is None or rating in red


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
        # a container escape is usually rated high
        rating, red = rate(name, advisory["severity"], scores, exploited, ("critical", "high"))
        found.append(Advisory(
            name, rating, "https://github.com/%s/security/advisories/%s" % (repository, ghsa),
            red, fixed, None if fixed else "the advisory names no fixed version", (name, ghsa)))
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


def names_versions(record):
    """Whether a CVE record has a version of anything, which can be compared."""
    return bool(record) and any(
        version_key(str(entry.get(key) or ""))
        for product in record["containers"]["cna"].get("affected") or []
        for entry in product.get("versions") or [] if entry.get("versionType") != "git"
        for key in ("version", "lessThan", "lessThanOrEqual"))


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


def feed_title(text):
    """", its title is `...`", in backticks, where GitHub reads nothing in it; or
    "". An entry that names no version can be about another project."""
    title = one_line(str(text or "")).replace("`", "'").strip()
    title = "".join(letter for letter in title if letter.isprintable())
    if len(title) > TITLE_LIMIT:
        title = title[:TITLE_LIMIT - 1].rstrip() + "…"
    return ", its title is `%s`" % title if title else ""


def feed_link(item, cve):
    """The issue of an entry: the page of a CVE without a record is empty."""
    link = str(item.get("url"))
    return link if FEED_ISSUE.fullmatch(link) else record_link(cve)


def kubernetes_advisories(facts, shipped, packages, exploited):
    """(advisories, other lines of the report)"""
    items = facts.json("advisories-kubernetes.json")["items"]
    if not items:
        raise FactError("the feed is empty")
    records = facts.json("advisories-records.json")
    found, elsewhere, not_ours, lines = [], [], [], []

    @functools.lru_cache(maxsize=None)
    def manifest():
        """What k4all ships besides the image, or None and a line that says why."""
        try:
            return feed_text.Shipped(facts, KUBERNETES, packages)
        except FactError as exc:
            lines.append("could not compare the entries of the Kubernetes CVE feed that have no "
                         "CVE record with the release manifest: %s" % exc)
            return None

    def by_its_text(item, cve, rating, red, products):
        """Whether the entry's own text says enough about a component of the
        manifest, or about a project that k4all does not ship."""
        title = item.get("summary")
        answer = manifest() and manifest().answer(
            title if isinstance(title, str) else "", item["content_text"], products)
        if not answer:
            return False
        if answer.version is None:
            not_ours.append("%s (%s, %s)" % (cve, answer.name, rating))
        elif answer.affected:
            found.append(Advisory(cve, rating, feed_link(item, cve), red, answer.fixed,
                                  component=(answer.name, answer.version, answer.release)))
        else:
            lines.append("%s %s (%s) is not affected by %s (%s), fixed in %s by the text of the "
                         "Kubernetes CVE feed: %s" % (
                             answer.name, answer.version, answer.release, cve, rating, answer.fixed,
                             feed_link(item, cve)))
        return True

    for item in items:
        cve = CVE.fullmatch(item["id"]).group(0)
        if too_old(cve):
            continue
        record = record_of(records, cve)
        if record is None:
            rating, red = rate(cve, feed_rating(item["content_text"]), [], exploited)
            if by_its_text(item, cve, rating, red, ()):
                continue
            found.append(Advisory(cve, rating, feed_link(item, cve), red,
                                  note="no CVE record says which versions" + feed_title(item.get("summary"))))
            continue
        if record["cveMetadata"]["state"] == "REJECTED":
            continue
        rating, red = rate(cve, None, record_scores(record), exploited)
        products = {(entry.get("product") or "").lower()
                    for entry in record["containers"]["cna"].get("affected") or []} - NOT_NAMED
        if not names_versions(record) and by_its_text(item, cve, rating, red, products):
            continue
        if products and not KUBERNETES & products:
            if red:
                elsewhere.append("%s (%s)" % (cve, ", ".join(sorted(products))))
            continue
        affected, fixed = record_fix(record, KUBERNETES, shipped)
        if affected is not False:
            found.append(Advisory(cve, rating, record_link(cve), red, fixed,
                                  "its record names no version" + feed_title(item.get("summary"))
                                  if affected is None else None))
    # only its text says so, so it is listed with any rating
    for what, which in (("without versions in a CVE record", not_ours),
                        ("critical or not rated", elsewhere)):
        if which:
            lines.insert(0, "%s in the Kubernetes CVE feed, but about projects that are not in the "
                            "image: %s" % (what, "; ".join(which)))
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
    newest of each other rating: a newer update has the fixes of the older ones,
    and a lower rating."""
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
                            severity == "urgent", build, ids=(alias,))
        if advisory.red:
            urgent.append(advisory)
        else:
            others.setdefault(severity, {})[build_key(build)] = advisory
    newest = [max(updates.items(), key=lambda each: each[0]) for updates in others.values()]
    return urgent + [advisory for _, advisory in sorted(newest, key=lambda each: each[0])]


# What crosses a security border


# Without a repair, and when nobody can tell whether the shipped version has it.
COUNTED = OPEN, MAYBE = (
    "open, and there is no repair yet",
    "in doubt: only the dates say that the shipped version has the repair")


def border_advisories(holes, link):
    """The Hole tuples of guest_escapes.py as advisories. Red once k4all can take
    the repair: before that a red reason would ask for what nobody can do, and a name
    would only help who wants to use the hole."""
    return [Advisory(
        hole.cve, "%s, %.1f, crosses a security border" % (
            next(name for name, lowest in RATINGS if hole.score >= lowest), hole.score),
        link(hole.cve), hole.repaired, hole.fixed, hole.note, title=feed_title(hole.title),
        how=hole.how, counted="" if hole.repaired else OPEN if hole.how else MAYBE)
        for hole in holes]


def counted_lines(name, advisories, acknowledged):
    """How many advisories without a repair there are, and none of their names."""
    lines = []
    for why in COUNTED:
        those = [advisory for advisory in advisories if advisory.counted == why]
        known = sum(1 for advisory in those if set(advisory.ids) & set(acknowledged))
        if those:
            one = len(those) == 1
            lines.append("%d hole%s of %s that reach%s the limit %s %s%s. A run is public, so it does not say which: "
                         "docs/security-advisories.md says how a maintainer sees them" % (
                             len(those), "" if one else "s", name, "es" if one else "",
                             "is" if one else "are", why,
                             " (acknowledged: %d)" % known if known else ""))
    return lines


def red_hat_link(cve):
    return "https://access.redhat.com/security/cve/" + cve


# The check


KERNEL_PACKAGE = r"kernel-core"


def package(packages, pattern):
    """The version-release of the one package that matches."""
    found = [version for name, version in packages.items() if re.fullmatch(pattern, name)]
    if len(found) != 1 or version_key(found[0]) is None:
        raise FactError("the image has no version of it")
    return found[0]


def check(facts):
    red, lines, _, _ = look(facts)
    return red, lines


def look(facts):
    """(red reasons, other lines, the red advisories of what a node patch brings, as {identifier:
    what it affects}, the names of what could not be checked). FactError."""
    shipped = facts.json("advisories-shipped.json")
    release, packages = shipped["release"], shipped["packages"]
    red, lines = [], []
    acknowledged, used = {}, set()
    try:
        acknowledged = {entry.advisory: entry for entry in
                        load_acknowledgements(facts.repo_path(ACKNOWLEDGEMENTS))}
    except EntryError as exc:
        red.append("could not check the acknowledgements: %s" % exc)
    unread = []     # what could not be checked
    nodes = {}
    told = set()    # (what, advisory) of the red reasons: two feeds can have one

    def in_image(pattern):
        """What ``report`` asks for a package of the image: (the version to show,
        the release that has it, what the advisories are asked about)."""
        def shipped_build():
            build = package(packages, pattern)
            return build.split("-")[0], release, build
        return shipped_build

    def report(name, shipped_build, feed, advisories, verb="is affected by", in_nodes=True):
        """Adds what ``advisories`` finds, or that it could not look. in_nodes: whether it is
        of the system image."""
        try:
            version, ships_it, build = shipped_build()
            found = advisories(build)
        except FactError as exc:
            unread.append(name)
            red.append("could not check %s against %s: %s" % (name, feed, exc))
            return
        except (AttributeError, KeyError, TypeError, ValueError, IndexError):
            unread.append(name)
            red.append("could not check %s against %s: it is not in the known format"
                       % (name, feed))
            return
        asked = (name, version, ships_it)
        lines.extend(counted_lines(name, found, acknowledged))
        for advisory in found:
            if advisory.counted:
                used.update(key for key in advisory.ids if key in acknowledged)
                continue
            text = "%s %s (%s) " % (advisory.component or asked)
            text += "%s %s (%s)" % ("may be affected by" if advisory.note else verb,
                                    advisory.name, advisory.rating)
            text += advisory.title
            if advisory.note:
                text += ", " + advisory.note
            if advisory.fixed:
                text += ", fixed in " + advisory.fixed
            text += ": " + advisory.link
            if advisory.how:
                text += ". " + advisory.how
            matches = [acknowledged[key] for key in advisory.ids if key in acknowledged]
            used.update(entry.advisory for entry in matches)
            if matches:
                lines.append("%s. Acknowledged by %s: %s" % (
                    text, matches[0].decided_by, matches[0].reason))
            elif advisory.red and (name, advisory.name) not in told:
                told.add((name, advisory.name))
                if in_nodes and not advisory.component:
                    nodes[advisory.ids[0]] = name
                # the issue shows it alone, so it says what to do too
                red.append("%s. Ship the fix, or, if it does not matter for k4all, acknowledge "
                           "it in `%s`: `{advisory: %s, reason: ..., decidedBy: ...}`" % (
                               text, ACKNOWLEDGEMENTS, advisory.ids[0]))
            elif not advisory.red:
                lines.append(text)
        if all(advisory.component for advisory in found):
            lines.append("%s %s (%s): nothing in %s" % (*asked, feed))

    try:
        exploited = {entry["cveID"] for entry in facts.json("advisories-kev.json")["vulnerabilities"]}
    except (FactError, KeyError, TypeError):
        exploited = set()       # red already: the kernel is checked against it

    report("the kernel", in_image(KERNEL_PACKAGE), "the known exploited vulnerabilities",
           lambda build: exploited_kernel(facts, version_key(build.split("-")[0])))
    report("the kernel", in_image(KERNEL_PACKAGE), "Fedora's security updates",
           lambda build: fedora_kernel(facts, build), verb="is older than")

    def kernel(build):
        found, others = guest_escapes.kernel(facts, build, FIRST_YEAR)
        lines.extend(others)
        return border_advisories(found, record_link)
    report("the kernel", in_image(KERNEL_PACKAGE),
           "the vulnerabilities in OSV that cross a security border", kernel)

    def launcher():
        version, build, ships_it = guest_escapes.launcher(facts, feed_text.MANIFEST)
        return version, "%s, %s" % (build, ships_it), version

    def qemu(version):
        found, others = guest_escapes.qemu(facts, version, FIRST_YEAR)
        lines.extend(others)
        return border_advisories(found, red_hat_link)
    report("the QEMU of KubeVirt", launcher,
           "the vulnerabilities in Red Hat's list that cross a security border", qemu, in_nodes=False)
    for name, repository, pattern in GITHUB:
        report(name, in_image(pattern), "the advisories of " + repository,
               lambda build, repository=repository: github_advisories(
                   facts, repository, version_key(build.split("-")[0]), exploited))

    def kubernetes(build):
        found, others = kubernetes_advisories(
            facts, version_key(build.split("-")[0]), packages, exploited)
        lines.extend(others)
        return found
    report("Kubernetes", in_image(r"kubelet"), "the Kubernetes CVE feed", kubernetes)

    if not unread:      # else its advisory may be in what was not read
        lines += ["The acknowledgement of %s is stale: no such advisory affects %s. Remove it from `%s`"
                  % (advisory, release, ACKNOWLEDGEMENTS)
                  for advisory in acknowledged if advisory not in used]
    return red, lines, nodes, unread
