# SPDX-License-Identifier: GPL-3.0-or-later
"""The published holes that cross a security border: from a virtual machine or a
container to the node. For the kernel of the image, and for the QEMU that
KubeVirt starts virtual machines with (watch_checks/advisories.py).

A hole counts when its CVSS vector says that it crosses a border (scope changed)
and its score reaches a limit. It is ``repaired`` when k4all can take the fix
today: Fedora has a kernel with it, or a newer KubeVirt has a QEMU with it.

A run of the watch is public. So no message here names a hole: nobody could do
anything about one without a repair but use it. `release-planner.py open-holes` names
them on the computer of a maintainer.

Facts, of watch-facts/advisories.sh: advisories-osv-kernel.json (OSV's answer about
this kernel), -kernel-files.json (which files each hole is in), -bodhi-stable.json (Fedora's kernels), -base-kernel.json (the kernel
of the base image), -launcher.json (the QEMU of KubeVirt's releases), -qemu.json
(Red Hat's list for qemu-kvm) and -qemu-changelog.json (what CentOS Stream
repaired in which build).
"""

import collections
import datetime
import math
import re

from release_planner.facts import FactError

# The kernel's CVE team says "no privilege needed", or few, for an attack that
# starts in a virtual machine. Red Hat says "high": it takes root in there. 8.2 is
# then the highest score, for full control with no luck needed.
KERNEL_LIMIT = 8.8
QEMU_LIMIT = 8.2

# Red Hat's list has no page two in this fact, so one this long is not whole.
LIST_LIMIT = 1000

# A source that lost its scores, or part of its list, has no good news. Red Hat's list
# always has this hole, which was repaired in 2024, and a score for nearly each one. The
# kernel's team gives about one hole in ten a score, a day or more after it is
# published, and publishes hundreds on one day: so many older ones have one among them.
KNOWN_QEMU = "CVE-2024-3446"
UNRATED_LIMIT = 100
UNRATED_DAYS = 3

WEIGHTS = {
    "AV": {"N": 0.85, "A": 0.62, "L": 0.55, "P": 0.2},
    "AC": {"L": 0.77, "H": 0.44},
    "UI": {"N": 0.85, "R": 0.62},
    "C": {"H": 0.56, "L": 0.22, "N": 0},
}
PRIVILEGES = {"U": {"N": 0.85, "L": 0.62, "H": 0.27}, "C": {"N": 0.85, "L": 0.68, "H": 0.5}}

# The code of a processor that no image of k4all is for, and the drivers of Xen and
# Hyper-V: the other side of those is another hypervisor, and nothing in the cluster.
# What KVM offers its guests under those two names is in arch/x86/kvm/, and counts.
NOT_OURS = re.compile(r"arch/(?!(?:x86|arm64|arm)/)[\w-]+/|arch/x86/(xen|hyperv)/|drivers/(xen|hv)/"
                      r"|drivers/net/(xen-netback|hyperv)/|drivers/block/xen-blkback/")

CVE = re.compile(r"CVE-(\d{4})-\d+")
# 10.1.0-20.el9, 10.1.0-17.el9_8.9 (a repair of RHEL 9.8), 9.0.0-10.el9_5 (RHEL 9.5
# as it came out, which is build 10 of CentOS Stream)
BUILD = re.compile(r"(\d+)\.(\d+)\.(\d+)-(\d+)\.el(?P<stream>\d+)(?P<point>_\d+)?(?P<repair>\.\d+)?")
KUBEVIRT = re.compile(r"v(\d+)\.(\d+)\.(\d+)")
ENTRY = re.compile(r"^\* \w{3} (\w{3} \d{1,2} \d{4}) .*? - (?:\d+:)?(\d+\.\d+\.\d+-\d+)\S*$", re.M)

# title: a text from outside, or None. fixed: the version with the fix, or None.
# repaired: k4all can take it today. how: what brings it, or that nothing does yet.
# note: why it is not sure that the shipped version has the hole.
Hole = collections.namedtuple("Hole", ("cve", "title", "score", "fixed", "repaired", "how", "note"))
# key: the first build of CentOS Stream with the fix. sure: False when only the
# dates say so.
Fix = collections.namedtuple("Fix", ("key", "sure"))
NOT_AFFECTED = object()
OPEN = "Open, no repair yet: %s"


def base_score(vector):
    """The base score of a CVSS 3 vector, as its specification computes it."""
    if not re.match(r"CVSS:3\.[01]/", vector):
        raise ValueError("not a CVSS 3 vector: %s" % vector)
    parts = dict(part.split(":") for part in vector.split("/")[1:])
    weight = {name: values[parts[name]] for name, values in WEIGHTS.items()}
    crosses = parts["S"] == "C"
    lost = 1 - math.prod(1 - WEIGHTS["C"][parts[name]] for name in "CIA")
    impact = 7.52 * (lost - 0.029) - 3.25 * (lost - 0.02) ** 15 if crosses else 6.42 * lost
    if impact <= 0:
        return 0.0
    ease = 8.22 * weight["AV"] * weight["AC"] * weight["UI"] * PRIVILEGES[parts["S"]][parts["PR"]]
    tenths = round(min((1.08 if crosses else 1) * (impact + ease), 10) * 100000)
    return (tenths // 10000 + bool(tenths % 10000)) / 10


def crosses_a_border(vector, limit):
    """The score when the hole counts, or None."""
    score = base_score(vector)
    return score if "/S:C" in vector and score >= limit else None


# The kernel


def _kernel(text):
    """7.3.10 as numbers, also from 7.3.10-300.fc45.x86_64, or None."""
    found = re.match(r"(\d+)\.(\d+)(?:\.(\d+))?(?=-|$)", text or "")
    return tuple(int(part or 0) for part in found.groups()) if found else None


def _kernel_text(text):
    return re.match(r"[\d.]+", text).group(0)


def _vector(hole):
    """The CVSS 3 vector of an entry of OSV, or None when it has no score yet."""
    scores = hole.get("severity") or []
    vectors = [each["score"] for each in scores if each["type"] == "CVSS_V3"]
    if scores and not vectors:
        raise FactError("one has a score in a format that is not known (%s)" % ", ".join(
            re.sub(r"\W", "", each["type"]) for each in scores))
    return vectors[0] if vectors else None


def _spans(hole):
    """[(first, end)] of the kernels with the hole. end: the first version after them,
    as text, or None when no version ends it."""
    for package in hole["affected"]:
        for span in package["ranges"]:
            first = None
            for event in span["events"]:
                if "introduced" in event:
                    first = _kernel(event["introduced"]) or (0,)
                elif first is not None and "fixed" in event:
                    yield first, _kernel_text(event["fixed"])
                    first = None
            if first is not None:
                yield first, None


def _has(hole, version):
    """Whether the kernel ``version`` has the hole."""
    return any(first <= version and (end is None or version < _kernel(end))
               for first, end in _spans(hole))


def of_kernel(answer, build):
    """``answer``, what OSV says of a kernel, for the kernel ``build``: without what that one does
    not have. FactError."""
    version = _kernel(build)
    if version is None:
        raise FactError("the image has no version of a stable kernel")
    return dict(answer, version=build.split("-")[0],
                holes=[hole for hole in answer["holes"] if _has(hole, version)])


def _fixed_in(hole, shipped):
    """The first version after the shipped kernel with the fix, as text, or None when
    no version has it. A line of kernels can end without a fix, where the next one
    starts: 7.3 is no fix of a hole that 7.3.0 has too."""
    if not _has(hole, shipped):
        raise FactError("it does not say which kernels have one of them")
    ends = [end for _, end in _spans(hole) if end and shipped < _kernel(end)]
    return min((end for end in ends if not _has(hole, _kernel(end))), key=_kernel, default=None)


def _not_ours(files):
    """Whether a hole is only in code that this kernel does not have, or that says
    nothing about the cluster. Without the files of its CVE record it counts."""
    return bool(files) and all(NOT_OURS.match(name) for name in files)


def _node_patch(facts, hole):
    """What brings a fix that Fedora has: is a rebuild of the image enough? It names
    no kernel of today: a new text is a new comment on the issue of the watch."""
    try:
        base = _kernel(facts.json("advisories-base-kernel.json")["kernel"])
    except (FactError, KeyError, TypeError):
        base = None
    enough = ("could not see whether a rebuild of the image is enough" if base is None
              else "a rebuild of the image is enough, its base image has the fix" if not _has(hole, base)
              else "a rebuild of the image is not enough before its base image has the fix too")
    return "Fedora has a kernel with the fix, so a node patch brings it: " + enough


def kernel(facts, build, first_year):
    """(the holes of the kernel ``build`` that count, other lines of the report)"""
    version = build.split("-")[0]
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise FactError("the image has no version of a stable kernel")
    shipped = _kernel(version)
    answer = facts.json("advisories-osv-kernel.json")
    if answer["version"] != version:
        raise FactError("it was asked about another kernel")
    if not int(answer["control"]):
        # an empty answer is good news only from a source that knows something
        raise FactError("it knows no vulnerability of a very old kernel either")
    # one without a day counts as old
    since = (facts.today - datetime.timedelta(days=UNRATED_DAYS)).isoformat()
    older = sum((hole.get("published") or "")[:10] < since for hole in answer["holes"])
    if not int(answer["control_scored"]) or (
            older >= UNRATED_LIMIT and not any(map(_vector, answer["holes"]))):
        raise FactError("its scores are missing")
    stable = [_kernel(each["nvr"][len("kernel-"):])
              for update in facts.json("advisories-bodhi-stable.json")["updates"]
              for each in update["builds"] if re.match(r"kernel-\d", each["nvr"])]
    if None in stable or not stable:
        raise FactError("Fedora names no kernel to take")
    newest = max(stable)
    if newest < shipped:
        raise FactError("the newest kernel that Fedora names is older than the shipped one")
    try:
        files = facts.json("advisories-kernel-files.json")
    except FactError:
        files = {}      # every one counts
    found, unrated, not_ours = [], 0, 0
    for hole in answer["holes"]:
        cve = CVE.fullmatch(hole["id"])
        if int(cve.group(1)) < first_year or hole.get("withdrawn"):
            continue
        vector = _vector(hole)
        unrated += vector is None
        score = vector and crosses_a_border(vector, KERNEL_LIMIT)
        if not score:
            continue
        if _not_ours(files.get(cve.group(0))):
            not_ours += 1
            continue
        fixed = _fixed_in(hole, shipped)
        repaired = not _has(hole, newest)
        how = _node_patch(facts, hole) if repaired else OPEN % "Fedora has no kernel with a fix"
        found.append(Hole(cve.group(0), hole.get("summary"), score, fixed, repaired, how, None))
    lines = ["Vulnerabilities in OSV for the kernel %s: %d, of them without a score: %d. Nobody "
             "can tell from those whether they cross a security border"
             % (version, len(answer["holes"]), unrated)] if unrated else []
    if not_ours:
        lines.append("Left out for the kernel %s, because they are only in the code of another "
                     "processor, of Xen or of Hyper-V: %d" % (version, not_ours))
    return sorted(found, key=lambda hole: (-hole.score, hole.cve)), lines


# QEMU


def _build(text):
    """(its numbers, the major of CentOS Stream) of a build of qemu-kvm."""
    found = BUILD.fullmatch(text)
    if not found:
        raise FactError("no version of QEMU: %s" % re.sub(r"[^\w.-]", "", str(text))[:40])
    return tuple(int(part) for part in found.groups()[:4]), found["stream"]


def _changelog(facts, stream, builds):
    """[(day, build, text)] of the package in CentOS Stream, oldest first."""
    text = facts.json("advisories-qemu-changelog.json")[stream]
    parts = ENTRY.split(text)[1:]       # day, build, text, day, ...
    entries = [(datetime.datetime.strptime(day, "%b %d %Y").date(),
                tuple(int(part) for part in re.findall(r"\d+", build)), said)
               for day, build, said in zip(parts[::3], parts[1::3], parts[2::3])]
    if not entries or max(build for _, build, _ in entries) < max(builds):
        raise FactError("the changelog of CentOS Stream %s is older than the QEMU of KubeVirt"
                        % stream)
    return sorted(entries, key=lambda entry: entry[1])


def _fix(cve, about, stream, changelog):
    """The Fix in a CentOS Stream, None when there is none yet, or NOT_AFFECTED."""
    named = [build for _, build, said in changelog if re.search(re.escape(cve) + r"\b", said)]
    if named:       # the last one: a repair can come in two parts
        return Fix(max(named), True)
    repairs = []
    for release in about.get("affected_release") or []:
        package = re.fullmatch(r"qemu-kvm-(?:\d+:)?(\S+)", str(release.get("package")))
        build = package and BUILD.fullmatch(package.group(1))
        if not build or build["stream"] != stream:
            continue
        if not build["repair"]:
            repairs.append(Fix(tuple(int(part) for part in build.groups()[:4]), True))
            continue
        # a repair of RHEL has a number of its own: the first build of CentOS Stream
        # since that day may have it too, and its changelog does not say so
        day = datetime.date.fromisoformat(release["release_date"][:10])
        since = [number for made, number, _ in changelog if made >= day]
        repairs += [Fix(min(since), False)] if since else []
    if repairs:
        return min(repairs, key=lambda fix: (not fix.sure, fix.key))
    states = {state["fix_state"] for state in about.get("package_state") or []
              if state["package_name"] == "qemu-kvm"
              and state["product_name"] == "Red Hat Enterprise Linux " + stream}
    return NOT_AFFECTED if states == {"Not affected"} else None


def _cluster_patch(shipped, newer, fix):
    """What brings the QEMU of a newer KubeVirt, which has this Fix."""
    same_line = KUBEVIRT.fullmatch(shipped).groups()[:2] == KUBEVIRT.fullmatch(newer).groups()[:2]
    return ("KubeVirt %s %s a QEMU with the fix, so a cluster patch brings it%s. A rebuild of the "
            "image does not help. A virtual machine that cannot migrate keeps the old QEMU until "
            "it is stopped and started" % (
                newer, "may have" if isinstance(fix, Fix) and not fix.sure else "has",
                "" if same_line else ", after a person decided on this new minor of KubeVirt"))


def launcher(facts, manifest):
    """(the version of KubeVirt, its QEMU, the release) of the Latest release."""
    doc = facts.json(manifest)
    version = doc["components"]["kubevirt"]["version"]
    if not KUBEVIRT.fullmatch(version):
        raise FactError("the release manifest has no version of KubeVirt")
    build = facts.json("advisories-launcher.json").get(version)
    if not build:
        raise FactError("nobody asked KubeVirt %s for its QEMU" % version)
    _build(build)
    return version, build, doc["release"]


def qemu(facts, shipped, first_year):
    """(the holes of the QEMU in KubeVirt ``shipped`` that count, other lines of the
    report)"""
    builds = {version: _build(build)
              for version, build in facts.json("advisories-launcher.json").items()}
    changelogs = {stream: _changelog(facts, stream, [
        build for build, other in builds.values() if other == stream])
        for stream in {stream for _, stream in builds.values()}}
    newer = sorted((version for version in builds
                    if _kubevirt(version) > _kubevirt(shipped)), key=_kubevirt)
    doc = facts.json("advisories-qemu.json")
    if not doc["list"] or len(doc["list"]) >= LIST_LIMIT:
        raise FactError("the list is empty, or longer than one answer")
    vectors = {entry["CVE"]: entry["cvss3_scoring_vector"] for entry in doc["list"]}
    if KNOWN_QEMU not in vectors:
        raise FactError("a hole is missing that is always in the list")
    if not vectors[KNOWN_QEMU] or sum(map(bool, vectors.values())) * 2 < len(vectors):
        raise FactError("its scores are missing")
    found, unrated = [], 0
    for entry in doc["list"]:
        cve = CVE.fullmatch(entry["CVE"])
        if int(cve.group(1)) < first_year:
            continue
        cve, vector = cve.group(0), entry["cvss3_scoring_vector"]
        if not vector:
            unrated += 1
            continue
        score = crosses_a_border(vector, QEMU_LIMIT)
        if not score:
            continue
        if cve not in doc["details"]:
            raise FactError("no answer about one of them")

        def fix_in(version):
            """(the Fix for the line of this KubeVirt's QEMU, whether it has it)"""
            build, stream = builds[version]
            fix = _fix(cve, doc["details"][cve], stream, changelogs[stream])
            return fix, fix is NOT_AFFECTED or (fix is not None and fix.key <= build)

        fix, has_it = fix_in(shipped)
        if has_it and (fix is NOT_AFFECTED or fix.sure):
            continue
        taken = next((version for version in newer if fix_in(version)[1]), None)
        if has_it:
            how, repaired = None, False
        elif taken:
            how, repaired = _cluster_patch(shipped, taken, fix_in(taken)[0]), True
        else:
            how, repaired = OPEN % (
                "CentOS Stream has a package with the fix, and no newer KubeVirt has that one" if fix
                else "CentOS Stream has no package with a fix, and KubeVirt takes its QEMU from there"
            ), False
        found.append(Hole(
            cve, entry.get("bugzilla_description"), score,
            "qemu-kvm %d.%d.%d-%d" % fix.key if fix else None, repaired, how,
            "only the dates say in which build the fix is, the changelog of the package does not"
            if fix and not fix.sure else None))
    lines = ["Vulnerabilities in Red Hat's list for qemu-kvm that have no score yet: %d. Nobody "
             "can tell from it whether they cross a security border" % unrated] if unrated else []
    return sorted(found, key=lambda hole: (-hole.score, hole.cve)), lines


def _kubevirt(version):
    found = KUBEVIRT.fullmatch(version)
    if not found:
        raise FactError("no version of KubeVirt: %s" % re.sub(r"[^\w.-]", "", version)[:40])
    return tuple(int(part) for part in found.groups())
