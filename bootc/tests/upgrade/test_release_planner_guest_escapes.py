"""release-planner.py watch: the holes that cross a security border, in the kernel
of the image and in the QEMU of KubeVirt's launcher.

The answers of OSV, Red Hat, Fedora and CentOS Stream are real ones of 2026-12-26,
trimmed. The release v0.0.1, its kernel 7.2.10, which no image of k4all has, and the
versions of KubeVirt (v9.x) are made up: the tests say nothing of a real release.
"""

import argparse
import datetime
import json
import os
import re
import shutil

import pytest

import test_release_planner_advisories as advisories_tests
from conftest import REPO
from planner import DATA
from test_release_planner_advisories import ACKNOWLEDGEMENTS, about, as_yaml, new_red

REAL = os.path.join(DATA, "guest-escapes")
FEDORA_HAS = "7.3.11-300.fc45"
ESCAPE = "CVE-2026-99999"           # IPv4 in the kernel, fixed in 7.2.11
VHOST = "CVE-2026-137688"           # vhost-net in QEMU
SVM = "CVE-2026-99346"              # KVM on processors of AMD
COUNTED = "hole%s of %s the limit %s open, and there is no repair yet"
OF_QEMU = "1 " + COUNTED % ("", "the QEMU of KubeVirt that reaches", "is")
QEMU = "the QEMU of KubeVirt v9.1.0 (10.1.0-20.el9, v0.0.1)"


@pytest.fixture
def world(tmp_path):
    shutil.copytree(advisories_tests.FIXTURES, tmp_path / "facts")
    found = advisories_tests.World(tmp_path / "facts", tmp_path / "repo")
    for name in ("shipped", "manifest"):
        found.edit(name, lambda doc: doc.update(release="v0.0.1"))
    return found


def real(name):
    with open(os.path.join(REAL, name + ".json"), encoding="utf-8") as fh:
        return json.load(fh)


def ship_kernel(world, version, fedora=FEDORA_HAS, base=FEDORA_HAS):
    """The image has the kernel ``version``, with OSV's real answer about it."""
    world.ship("kernel-core", version + "-300.fc45")
    write(world, "osv-kernel", real("osv-" + version))
    world.edit("bodhi-stable", lambda doc: doc.update(updates=[
        {"builds": [{"nvr": "kernel-" + fedora}]}]))
    write(world, "kernel-files", real("kernel-files"))
    write(world, "base-kernel", {"image": "quay.io/fedora/fedora-bootc:45", "kernel": base + ".x86_64"})


def write(world, name, doc):
    (world.path / ("advisories-%s.json" % name)).write_text(
        doc if isinstance(doc, str) else json.dumps(doc))


def red_hat_lists(world, *names, **changes):
    """Red Hat's list has these holes too, with what it says of each. changes: of
    the page of the last one."""
    def add(doc):
        for name in names:
            known = real("red-hat")[name]
            doc["list"].append(known["entry"])
            doc["details"][name] = dict(known["detail"])
        doc["details"][names[-1]].update(changes)
    world.edit("qemu", add)


def kubevirt_has(world, builds, stream="9"):
    world.edit("launcher", lambda doc: doc.update(builds))
    if stream != "9":
        world.edit("qemu-changelog", lambda doc: doc.update({stream: doc["9"]}))


def repaired_in(world, build, day, said):
    """A newer build in the changelog of CentOS Stream."""
    world.edit("qemu-changelog", lambda doc: doc.update({
        "9": "* Fri %s A Packager <packager@example.com> - %s\n- x.patch\n  (%s)\n\n%s"
             % (day, build, said, doc["9"])}))


def open_holes(world, monkeypatch, capsys, **env):
    """(exit code, what the command for a maintainer prints)"""
    from release_planner.commands import open_holes as command
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)     # the tests run there too
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    code = command.run(argparse.Namespace(facts=str(world.path)))
    out = capsys.readouterr()
    return code, out.out, out.err


def names_none(red, lines):
    """No name and no address of a hole that only counts, whatever else is there."""
    said = [text for text in red + lines if "no repair yet" in text or "in doubt" in text]
    return said and not re.search(r"CVE-|https?://|`|[0-9]+[.][0-9]+", " ".join(said))


def only_escape(world, *lines):
    """OSV knows only this hole, in these lines of kernels: (first, end)."""
    def change(doc):
        doc["holes"] = [hole for hole in doc["holes"] if hole["id"] == ESCAPE]
        doc["holes"][0]["affected"] = [{"ranges": [
            {"events": [{"introduced": first}, {"fixed": end}]} for first, end in lines]}]
    world.edit("osv-kernel", change)


def kernel_red(world):
    return about(world.check()[0], "the kernel", "crosses a security border")


# The kernel


def test_a_kernel_with_an_escape_that_fedora_repaired_is_red(world):
    ship_kernel(world, "7.2.10")
    red = kernel_red(world)
    # 14 of the entries of the fixture reach the limit, worst first, and 6 of them are
    # in the code of others
    assert [re.search(r"\d\.\d(?=, crosses)", reason).group(0) for reason in red] == (
        ["9.3"] * 2 + ["8.8"] * 6)
    [reason] = about(red, ESCAPE)
    for word in ("the kernel 7.2.10 (v0.0.1) is affected by " + ESCAPE, "(critical, 9.3, crosses",
                 "its title is `ipv4: validate checksum_start before completing checksum`",
                 "fixed in 7.2.11", "https://www.cve.org/CVERecord?id=" + ESCAPE,
                 "a node patch brings it", "a rebuild of the image is enough",
                 ". Ship the fix, or, if it does not matter", "advisory: %s, reason:" % ESCAPE):
        assert word in reason
    assert "\n" not in reason


@pytest.mark.parametrize("cve", [
    "CVE-2026-100081",      # crosses a border, and is hard to use: 7.8
    "CVE-2026-100051",      # 9.8 over the network, and stays in the kernel's own border
    "CVE-2026-100002"])     # no score yet
def test_a_hole_that_does_not_reach_the_rule_is_not_reported(world, cve):
    ship_kernel(world, "7.2.10")
    assert cve in [hole["id"] for hole in real("osv-7.2.10")["holes"]]
    red, lines = world.check()
    assert about(red + lines, cve) == []


def test_the_limit_of_the_kernel_is_the_one_of_its_own_team(world):
    # 8.2, which is enough in Red Hat's list for QEMU
    ship_kernel(world, "7.2.10")
    world.edit("osv-kernel", lambda doc: [hole.update(severity=[
        {"type": "CVSS_V3", "score": "CVSS:3.1/AV:L/AC:L/PR:H/UI:N/S:C/C:H/I:H/A:H"}]) for hole in doc["holes"]])
    assert kernel_red(world) == []


def test_the_summary_says_how_many_holes_nobody_can_judge(world):
    ship_kernel(world, "7.2.10")
    [line] = about(world.check()[1], "without a score")
    assert line.startswith("Vulnerabilities in OSV for the kernel 7.2.10: 20, of them without a score: 2. ")


@pytest.mark.parametrize("version, known", [("7.3.10", 1), ("7.3.11", 0)])
def test_a_kernel_with_every_repair_is_not_red(world, version, known):
    assert len(real("osv-" + version)["holes"]) == known
    ship_kernel(world, version)
    red, lines = world.check()
    assert about(red, "kernel") == []
    assert about(lines, "the kernel %s (v0.0.1): nothing in the vulnerabilities in OSV" % version)


def test_a_hole_of_the_kernel_is_red_from_the_day_that_fedora_has_the_repair(world):
    ship_kernel(world, "7.2.10", fedora="7.2.10-300.fc45", base="7.2.10-300.fc45")
    red, lines = world.check()
    assert about(red, "kernel") == [] and names_none(red, lines)
    assert about(lines, "8 " + COUNTED % ("s", "the kernel that reach", "are"), "docs/security-advisories.md")
    assert about(red + lines, ESCAPE) == [] and about(lines, "kernel", "nothing in the vuln") == []
    # nothing but Fedora's own answer changes, and only what this kernel repairs is red
    world.edit("bodhi-stable", lambda doc: doc["updates"].insert(
        0, {"builds": [{"nvr": "kernel-7.2.11-300.fc45"}]}))
    red = kernel_red(world)
    assert about(red, ESCAPE, "fixed in 7.2.11") and all("fixed in 7.2.11" in each for each in red)
    red, lines = world.check()
    assert about(lines, "%d hole" % (8 - len(kernel_red(world)))) and names_none(red, lines)


def test_a_rebuild_is_not_enough_before_the_base_image_has_the_kernel(world):
    ship_kernel(world, "7.2.10", base="7.2.10-300.fc45")
    [reason] = about(kernel_red(world), ESCAPE)
    assert "a rebuild of the image is not enough before its base image has the fix too" in reason
    ship_kernel(world, "7.2.10", base="7.2.11-300.fc45")        # the first one with the fix
    assert "a rebuild of the image is enough" in about(kernel_red(world), ESCAPE)[0]
    # nobody has to know it to see that the hole is there
    (world.path / "advisories-base-kernel.json").unlink()
    [reason] = about(kernel_red(world), ESCAPE)
    assert "could not see whether a rebuild of the image is enough" in reason


def test_a_hole_that_no_kernel_repairs_is_open(world):
    def change(doc):
        doc["holes"] = [hole for hole in doc["holes"] if hole["id"] == ESCAPE]
        doc["holes"][0]["affected"] = [{"ranges": [{"events": [{"introduced": "6.19.0"}]}]}]
    ship_kernel(world, "7.2.10")
    world.edit("osv-kernel", change)
    red, lines = world.check()
    assert kernel_red(world) == [] and names_none(red, lines)
    assert about(lines, "1 " + COUNTED % ("", "the kernel that reaches", "is"))


@pytest.mark.parametrize("name, left_out", [
    ("arch/m68k/68000/entry.S", True), ("arch/powerpc/kvm/book3s_hv_nested.c", True),
    ("drivers/xen/events/events_base.c", True), ("drivers/net/xen-netback/netback.c", True),
    ("drivers/block/xen-blkback/xenbus.c", True), ("drivers/hv/ring_buffer.c", True),
    ("arch/x86/xen/mmu_pv.c", True), ("arch/x86/hyperv/ivm.c", True),
    ("drivers/net/hyperv/netvsc.c", True),
    # an image for aarch64 has the second
    ("arch/x86/kvm/x86.c", False), ("arch/arm64/kvm/mmu.c", False),
    # what KVM offers its guests under the name of the others
    ("arch/x86/kvm/xen.c", False), ("arch/x86/kvm/hyperv.c", False),
    ("fs/namespace.c", False), ("tools/arch/m68k/x.c", False)])
def test_a_hole_in_the_code_of_another_machine_does_not_count(world, name, left_out):
    ship_kernel(world, "7.2.10")
    before = len(kernel_red(world))
    assert about(world.check()[1], "Left out for the kernel 7.2.10, because", "of Xen or of Hyper-V: 6")
    world.edit("kernel-files", lambda doc: doc.update({ESCAPE: [name]}))
    red, lines = world.check()
    assert about(red, ESCAPE) == [] if left_out else len(about(red, ESCAPE)) == 1
    assert len(kernel_red(world)) == before - left_out
    assert about(lines, "of Xen or of Hyper-V: %d" % (6 + left_out)) and about(lines, ESCAPE) == []
    # one file of the others is not enough
    world.edit("kernel-files", lambda doc: doc[ESCAPE].append("net/ipv4/ip_output.c"))
    assert len(about(world.check()[0], ESCAPE)) == 1


@pytest.mark.parametrize("files", [None, {}, {"CVE-2026-138839": []}, {"CVE-2026-138839": None}])
def test_a_hole_counts_when_nobody_knows_its_files(world, files):
    ship_kernel(world, "7.2.10")
    if files is None:
        (world.path / "advisories-kernel-files.json").unlink()
    else:
        write(world, "kernel-files", files)
    assert len(kernel_red(world)) == 14 and about(kernel_red(world), "CVE-2026-138839", "m68k")
    assert about(world.check()[1], "Left out") == []


@pytest.mark.parametrize("fedora, red", [("7.2.15", 0), ("7.3.3", 0), ("7.3.4", 1), ("7.4.1", 1)])
def test_a_newer_line_of_kernels_that_has_the_hole_too_is_no_repair(world, monkeypatch, capsys, fedora, red):
    # as in OSV's CVE-2026-100005: 7.2 ends without a fix, and 7.3.0 has the hole
    ship_kernel(world, "7.2.10", fedora=fedora + "-300.fc45", base=fedora + "-300.fc45")
    only_escape(world, ("7.2.8", "7.3"), ("7.3.0", "7.3.4"))
    found = kernel_red(world)
    assert len(found) == red and all(
        "fixed in 7.3.4:" in reason and "rebuild of the image is enough" in reason for reason in found)
    assert bool(about(world.check()[1], "1 hole of the kernel")) == (not red)
    assert red or "fixed in 7.3.4:" in open_holes(world, monkeypatch, capsys)[1]


def test_the_repair_of_the_shipped_line_is_none_in_a_newer_line_without_it(world):
    # Fedora went from 7.2 to 7.3 before 7.3 got the repair
    for fedora, red in (("7.2.11", 1), ("7.3.2", 0), ("7.3.4", 1)):
        ship_kernel(world, "7.2.10", fedora=fedora + "-300.fc45")
        only_escape(world, ("7.2.0", "7.2.11"), ("7.3.0", "7.3.4"))
        assert len(about(kernel_red(world), "fixed in 7.2.11:")) == len(kernel_red(world)) == red
        assert bool(about(world.check()[1], "1 hole of the kernel")) == (not red)


def test_a_base_image_with_a_newer_line_that_has_the_hole_too_is_not_enough(world):
    ship_kernel(world, "7.2.10", fedora="7.3.4-300.fc45", base="7.3.3-300.fc45")
    only_escape(world, ("7.2.8", "7.3"), ("7.3.0", "7.3.4"))
    [reason] = kernel_red(world)
    assert "a rebuild of the image is not enough" in reason


def test_a_withdrawn_hole_does_not_count(world):
    ship_kernel(world, "7.2.10")
    world.edit("osv-kernel", lambda doc: [hole.update(withdrawn="2026-12-01T00:00:00Z")
                                          for hole in doc["holes"] if hole["id"] == ESCAPE])
    assert len(kernel_red(world)) == 7 and about(kernel_red(world), ESCAPE) == []


def test_the_reason_stays_the_same_while_fedora_has_newer_kernels(world):
    # another text would be another comment on the issue, each week
    ship_kernel(world, "7.2.10")
    before = kernel_red(world)
    ship_kernel(world, "7.2.10", fedora="7.4.2-300.fc45", base="7.4.2-300.fc45")
    assert kernel_red(world) == before


def test_a_hole_in_two_feeds_is_one_reason(world):
    ship_kernel(world, "7.2.10")
    world.edit("kev", lambda doc: doc["vulnerabilities"].append(
        {"cveID": ESCAPE, "vendorProject": "Linux", "product": "Kernel"}))
    world.edit("records", lambda doc: doc.update({ESCAPE: {
        "cveMetadata": {"cveId": ESCAPE, "state": "PUBLISHED"}, "containers": {"cna": {"affected": [
            {"product": "Linux", "defaultStatus": "affected", "versions": [
                {"version": "7.2.11", "lessThanOrEqual": "7.2.*", "status": "unaffected",
                 "versionType": "semver"}]}]}}}}))
    [reason] = about(world.check()[0], ESCAPE)
    assert "known to be exploited" in reason


# QEMU


def test_of_a_hole_without_a_repair_only_the_number_is_public(world):
    red_hat_lists(world, VHOST)
    red, lines = world.check()
    assert about(red, "QEMU") == [] and new_red(world) == [] and names_none(red, lines)
    assert about(lines, OF_QEMU, "docs/security-advisories.md")
    assert about(red + lines, VHOST) == [] and about(lines, "QEMU", "nothing in the vuln") == []


def test_nothing_that_a_run_leaves_names_it(world, tmp_path, capsys):
    # the summary, the log and the artifact of the watch, from the command that it runs
    from release_planner.commands import watch
    red_hat_lists(world, VHOST)
    watch.run(argparse.Namespace(facts=str(world.path), today=datetime.date(2026, 12, 22),
                                 repo=str(world.repo), verdict=str(tmp_path / "verdict.json")))
    out = capsys.readouterr()
    left = out.out + out.err + (tmp_path / "verdict.json").read_text()
    assert left.count(OF_QEMU) == 2
    assert VHOST not in left and "137688" not in left and "vhost" not in left


def test_a_maintainer_can_see_which_ones(world, monkeypatch, capsys):
    ship_kernel(world, "7.2.10", fedora="7.2.10-300.fc45")
    red_hat_lists(world, VHOST)
    code, out, _ = open_holes(world, monkeypatch, capsys)
    assert code == 0
    for word in ("the kernel (7.2.10-300.fc45, v0.0.1): 8 without a repair", "- %s (critical, 9.3" % ESCAPE,
                 "fixed in 7.2.11: https://www.cve.org/CVERecord?id=" + ESCAPE,
                 "Open, no repair yet: Fedora has no kernel with a fix",
                 "the QEMU of KubeVirt (v9.1.0: 10.1.0-20.el9, v0.0.1): 1 without a repair",
                 "- %s (high, 8.2, crosses a security border), its title is `qemu-kvm: vhost-net" % VHOST,
                 "https://access.redhat.com/security/cve/" + VHOST, "CentOS Stream has no package"):
        assert word in out
    # the ones with a repair are in the summary of the watch
    ship_kernel(world, "7.2.10")
    assert "v0.0.1): 0 without a repair" in open_holes(world, monkeypatch, capsys)[1]
    (world.path / "advisories-qemu.json").unlink()
    code, out, err = open_holes(world, monkeypatch, capsys)
    assert code == 1 and "could not check the QEMU of KubeVirt" in err and "the kernel (7.2.10" in out


def test_no_run_names_them(world, monkeypatch, capsys):
    red_hat_lists(world, VHOST)
    code, out, err = open_holes(world, monkeypatch, capsys, GITHUB_ACTIONS="true")
    assert code == 1 and out == "" and "a run is public" in err
    for top in ("bootc/upgrade", ".github"):
        for folder, _, names in os.walk(os.path.join(REPO, top)):
            for name in names:
                if name.endswith((".sh", ".yaml", ".yml")):
                    with open(os.path.join(folder, name), encoding="utf-8") as fh:
                        assert "open-holes" not in fh.read(), name


def test_it_is_red_from_the_day_that_a_kubevirt_has_the_repair(world, monkeypatch, capsys):
    red_hat_lists(world, VHOST)
    repaired_in(world, "10.1.0-30", "Jan 08 2027", VHOST + " qemu-kvm: vhost-net [rhel-9.9]")
    # in the package, and in no KubeVirt
    kubevirt_has(world, {"v9.1.1": "10.1.0-26.el9"})
    red, lines = world.check()
    assert about(red, "QEMU") == [] and names_none(red, lines)
    _, out, _ = open_holes(world, monkeypatch, capsys)
    assert "fixed in qemu-kvm 10.1.0-30" in out and "Open, no repair yet: CentOS Stream has a" in out
    kubevirt_has(world, {"v9.1.2": "10.1.0-30.el9"})
    [reason] = about(world.check()[0], "QEMU")
    for word in (QEMU, VHOST, "fixed in qemu-kvm 10.1.0-30", "KubeVirt v9.1.2 has a QEMU with the fix",
                 "a cluster patch brings it.", "A rebuild of the image does not help",
                 "keeps the old QEMU until it is stopped and started",
                 ". Ship the fix, or, if it does not matter", "advisory: %s, reason:" % VHOST):
        assert word in reason


def test_a_new_minor_of_kubevirt_waits_for_a_person(world):
    red_hat_lists(world, VHOST)
    repaired_in(world, "10.1.0-30", "Jan 08 2027", VHOST)
    kubevirt_has(world, {"v9.1.1": "10.1.0-26.el9", "v9.2.0": "10.1.0-31.el9"})
    repaired_in(world, "10.1.0-31", "Jan 15 2027", "x")
    [reason] = about(world.check()[0], "QEMU")
    assert "KubeVirt v9.2.0" in reason and "after a person decided on this new minor" in reason


def test_the_oldest_kubevirt_with_the_repair_is_named(world):
    red_hat_lists(world, VHOST)
    repaired_in(world, "10.1.0-30", "Jan 08 2027", VHOST)
    kubevirt_has(world, {"v9.10.0": "10.1.0-30.el9", "v9.1.10": "10.1.0-30.el9"})
    assert "KubeVirt v9.1.10 has" in about(world.check()[0], "QEMU")[0]


def test_a_repair_in_the_shipped_qemu_ends_it(world):
    red_hat_lists(world, VHOST)
    repaired_in(world, "10.1.0-30", "Jan 08 2027", VHOST)
    write(world, "launcher", {"v9.1.0": "10.1.0-30.el9"})
    red, lines = world.check()
    assert about(red + lines, VHOST) == []
    assert about(lines, "the QEMU of KubeVirt v9.1.0 (10.1.0-30.el9, v0.0.1): nothing in")


def test_another_major_of_centos_stream_has_its_own_changelog(world):
    red_hat_lists(world, VHOST)
    write(world, "launcher", {"v9.1.0": "10.1.0-20.el9", "v9.2.0": "11.1.0-9.el10"})
    assert about(world.check()[0], "could not check the QEMU")      # it has no changelog
    world.edit("qemu-changelog", lambda doc: doc.update({
        "10": "* Fri Jan 08 2027 A Packager <packager@example.com> - 11.1.0-9\n  (%s)\n" % VHOST}))
    [reason] = about(world.check()[0], "QEMU")
    assert "KubeVirt v9.2.0" in reason and "fixed in" not in reason


REPAIR_OF_RHEL = [{"product_name": "Red Hat Enterprise Linux 9", "release_date": "2026-10-22T00:00:00Z",
                   "package": "qemu-kvm-17:10.1.0-17.el9_8.9"}]


def test_a_repair_that_only_red_hat_enterprise_linux_names(world, monkeypatch, capsys):
    # its number, 17.el9_8.9, says nothing about CentOS Stream: 20 is older, and higher
    red_hat_lists(world, VHOST, affected_release=REPAIR_OF_RHEL, package_state=None)
    red, lines = world.check()
    assert about(red, "QEMU") == [] and about(lines, OF_QEMU)
    assert "fixed in qemu-kvm 10.1.0-28" in open_holes(world, monkeypatch, capsys)[1]
    kubevirt_has(world, {"v9.1.1": "10.1.0-28.el9"})
    [reason] = about(world.check()[0], "QEMU")
    assert "may be affected by" in reason and "only the dates say" in reason
    # and when the shipped one is that new, nobody can say that it has the repair
    write(world, "launcher", {"v9.1.0": "10.1.0-28.el9"})
    red, lines = world.check()
    assert about(red, "QEMU") == [] and about(lines, "is open") == [] and names_none(red, lines)
    assert about(lines, "1 hole of the QEMU of KubeVirt that reaches the limit is in doubt: only the dates say")
    assert VHOST in open_holes(world, monkeypatch, capsys)[1]


def test_a_repair_by_date_may_be_in_a_newer_kubevirt(world):
    red_hat_lists(world, VHOST, affected_release=REPAIR_OF_RHEL, package_state=None)
    kubevirt_has(world, {"v9.1.1": "10.1.0-28.el9"})
    assert "KubeVirt v9.1.1 may have a QEMU with the fix" in about(world.check()[0], "QEMU")[0]


def test_a_repair_in_two_builds_is_there_with_the_second(world):
    # as CVE-2024-7409, in the builds 8 and 10 of 9.0.0
    red_hat_lists(world, VHOST)
    repaired_in(world, "10.1.0-30", "Jan 08 2027", VHOST)
    repaired_in(world, "10.1.0-31", "Jan 15 2027", VHOST)
    write(world, "launcher", {"v9.1.0": "10.1.0-30.el9"})
    assert about(world.check()[1], OF_QEMU)
    kubevirt_has(world, {"v9.1.1": "10.1.0-31.el9"})
    assert about(world.check()[0], "QEMU", "fixed in qemu-kvm 10.1.0-31")


def test_a_repair_of_another_major_is_none(world):
    # el10, and the QEMU of KubeVirt is from el9
    red_hat_lists(world, VHOST, package_state=None, affected_release=[
        {"product_name": "Red Hat Enterprise Linux 10", "release_date": "2026-10-22T00:00:00Z",
         "package": package} for package in ("qemu-kvm-18:10.1.0-5.el10", "qemu-kvm-18:10.1.0-17.el10_2.9")])
    assert about(world.check()[1], OF_QEMU)


def test_a_build_that_is_certain_comes_before_one_by_date(world):
    red_hat_lists(world, VHOST, package_state=None, affected_release=REPAIR_OF_RHEL + [
        {"product_name": "Red Hat Enterprise Linux 9", "release_date": "2027-05-01T00:00:00Z",
         "package": "qemu-kvm-17:10.1.0-29.el9_9"}])
    # by date it would be in 28, and only in doubt
    write(world, "launcher", {"v9.1.0": "10.1.0-28.el9"})
    assert about(world.check()[1], OF_QEMU)
    write(world, "launcher", {"v9.1.0": "10.1.0-29.el9"})
    assert about(world.check()[1], "the QEMU of KubeVirt v9.1.0 (10.1.0-29.el9, v0.0.1): nothing in")


@pytest.mark.parametrize("states, affected", [
    (["Not affected"], False), (["Not affected", "Affected"], True), ([], True)])
def test_not_affected_must_be_all_that_red_hat_says(world, states, affected):
    red_hat_lists(world, VHOST, affected_release=None, package_state=[
        {"product_name": "Red Hat Enterprise Linux 9", "package_name": "qemu-kvm", "fix_state": state}
        for state in states] + [
        {"product_name": "Red Hat Enterprise Linux 8", "package_name": "qemu-kvm", "fix_state": "Not affected"}])
    assert bool(about(world.check()[1], OF_QEMU)) == affected


def test_a_repair_that_came_with_a_minor_of_red_hat_enterprise_linux(world):
    # 9.0.0-10.el9_5 is build 10 of CentOS Stream
    red, lines = world.check()
    assert about(red + lines, "CVE-2024-3446") == []
    write(world, "launcher", {"v9.1.0": "9.0.0-6.el9", "v9.1.1": "9.0.0-10.el9"})
    assert about(world.check()[0], "CVE-2024-3446", "KubeVirt v9.1.1", "fixed in qemu-kvm 9.0.0-10")


@pytest.mark.parametrize("cve", [
    "CVE-2024-6519",        # 8.2, and Red Hat builds its QEMU without that device
    "CVE-2026-9000001",     # 7.8: hard to use
    "CVE-2024-4467"])       # stays in one border
def test_what_is_no_escape_from_this_qemu(world, cve):
    if cve == "CVE-2026-9000001":
        red_hat_lists(world, cve)
    assert cve in [entry["CVE"] for entry in json.loads(
        (world.path / "advisories-qemu.json").read_text())["list"]]
    red, lines = world.check()
    assert about(red + lines, cve) == []


def test_a_hole_of_qemu_without_a_score_is_counted(world):
    red_hat_lists(world, VHOST)
    world.edit("qemu", lambda doc: doc["list"][-1].update(cvss3_scoring_vector=None))
    red, lines = world.check()
    assert about(red, "QEMU") == [] and about(red + lines, VHOST) == []
    assert about(lines, "Vulnerabilities in Red Hat's list for qemu-kvm that have no score yet: 1.")


# The acknowledgements


def test_a_hole_that_does_not_matter_is_acknowledged_like_any_other(world):
    ship_kernel(world, "7.2.10")
    assert about(kernel_red(world), SVM)
    world.acknowledge(as_yaml(advisory=SVM, reason="nobody has such a processor"))
    red, lines = world.check()
    assert about(red, SVM) == [] and len(kernel_red(world)) == 7
    assert about(lines, SVM, "nobody has such a processor", "Acknowledged by gpillon")
    ship_kernel(world, "7.3.11")
    assert about(world.check()[1], "The acknowledgement of %s is stale" % SVM, ACKNOWLEDGEMENTS)


def test_an_acknowledged_hole_does_not_turn_red_with_its_repair(world):
    red_hat_lists(world, VHOST)
    world.acknowledge(as_yaml(advisory=VHOST, reason="nobody uses it"))
    # the entry is public already, and the watch adds nothing to it
    red, lines = world.check()
    assert about(red + lines, VHOST) == [] and names_none(red, lines)
    assert about(lines, OF_QEMU + " (acknowledged: 1)")
    assert about(lines, "is stale") == []
    repaired_in(world, "10.1.0-30", "Jan 08 2027", VHOST)
    kubevirt_has(world, {"v9.1.1": "10.1.0-30.el9"})
    red, lines = world.check()
    assert about(red, "QEMU") == [] and about(lines, VHOST, "nobody uses it")


# What cannot be checked


@pytest.mark.parametrize("name, what", [
    ("osv-kernel", "the kernel"), ("bodhi-stable", "the kernel"), ("launcher", "the QEMU"),
    ("qemu", "the QEMU"), ("qemu-changelog", "the QEMU")])
@pytest.mark.parametrize("content", [None, "", "<html>502</html>", "null", "[]", "{}", "[{}]",
                                     '{"message": "Not Found"}', '{"holes": [{}]}', '{"list": [{}]}',
                                     '{"updates": [{}]}', '{"v9.1.0": "unknown"}', '{"9": ""}'])
def test_an_answer_that_cannot_be_used_is_never_green(world, name, what, content):
    path = world.path / ("advisories-%s.json" % name)
    if content is None:
        path.unlink()
    else:
        path.write_text(content)
    red, lines = world.check()
    [reason] = about(red, "could not check", "cross a security border")
    assert reason.startswith("could not check " + what)
    assert about(lines, what, "nothing in the vulnerabilities") == []
    assert about(red, "CVE-2026-133553")        # the other feeds are still read


@pytest.mark.parametrize("change, why", [
    # an empty answer from a source that knows nothing, also not an old kernel
    (lambda doc: doc.update(control=0, holes=[]), "knows no vulnerability of a very old kernel"),
    (lambda doc: doc.update(version="7.3.8"), "about another kernel"),
    # the scores have another name, for each hole or for the new ones
    (lambda doc: doc.update(control_scored=0), "its scores are missing"),
    (lambda doc: doc.update(holes=[dict(hole, severity=None) for hole in doc["holes"]] * 5),
     "its scores are missing"),
    (lambda doc: doc["holes"][0].update(severity=[{"type": "CVSS_V4", "score": "CVSS:4.0/AV:L"}]),
     "a score in a format that is not known (CVSS_V4)"),
    (lambda doc: doc["holes"][0].update(severity=[{"type": "CVSS_V3", "score": "CVSS:3.1/AV:L/S:C"}]),
     "known format"),
    (lambda doc: doc["holes"][0].update(id="@someone"), "known format"),
])
def test_an_answer_of_osv_that_is_not_as_expected(world, change, why):
    ship_kernel(world, "7.2.10")
    world.ship("kernel-core", "7.2.10-300.fc45")
    world.edit("osv-kernel", change)
    [reason] = about(world.check()[0], "the kernel", "OSV")
    assert reason.startswith("could not check") and why in reason and "@" not in reason
    assert "CVE" not in reason


def test_a_hole_whose_versions_osv_does_not_say(world):
    ship_kernel(world, "7.2.10")
    world.edit("osv-kernel", lambda doc: [hole.update(affected=[]) for hole in doc["holes"]])
    [reason] = about(world.check()[0], "the kernel", "OSV")
    assert reason.startswith("could not check") and "does not say which kernels" in reason
    assert "CVE" not in reason


def test_what_red_hat_and_centos_stream_must_say(world):
    red_hat_lists(world, VHOST)
    before = (world.path / "advisories-qemu.json").read_text()
    world.edit("qemu", lambda doc: doc["details"].pop(VHOST))
    [reason] = about(world.check()[0], "QEMU")
    assert reason.startswith("could not check") and "no answer about one of them" in reason
    assert VHOST not in reason
    # one answer has at most 1000: more than that is on a page that nobody read
    write(world, "qemu", before)
    world.edit("qemu", lambda doc: doc.update(list=doc["list"] * 200))
    assert about(world.check()[0], "could not check the QEMU", "longer than one answer")
    write(world, "qemu", before)
    write(world, "launcher", {"v9.1.0": "10.1.0-40.el9"})
    assert about(world.check()[0], "could not check the QEMU", "is older than the QEMU of KubeVirt")
    write(world, "launcher", {"v9.0.0": "10.1.0-20.el9"})
    assert about(world.check()[0], "could not check the QEMU", "nobody asked KubeVirt v9.1.0")


def test_a_few_holes_without_a_score_are_normal(world):
    # the newest kernel of a line has one hole, and it has no score yet
    ship_kernel(world, "7.3.10")
    world.edit("osv-kernel", lambda doc: doc.update(holes=doc["holes"] * 99))
    assert about(world.check()[0], "kernel") == []


@pytest.mark.parametrize("day, scored, missing", [
    (22, 0, False), (25, 0, False), (26, 0, True), (26, 1, False)])
def test_many_new_holes_without_a_score_are_normal_for_three_days(world, day, scored, missing):
    # on 22 December 2026 the kernel's team published 548 that 7.3.9 has, and the first
    # of them had a score on the next day
    ship_kernel(world, "7.3.10")
    unrated = dict(real("osv-7.3.10")["holes"][0], published="2026-12-22T13:44:01Z")
    rated = dict(unrated, severity=[{"type": "CVSS_V3", "score": "CVSS:3.1/AV:L/AC:L/PR:L/UI:N/S:U/C:H/I:H/A:H"}])
    world.edit("osv-kernel", lambda doc: doc.update(holes=[unrated] * (548 - scored) + [rated] * scored))
    red, _ = world.check(datetime.date(2026, 12, day))
    assert bool(about(red, "could not check the kernel", "its scores are missing")) == missing


KNOWN = "CVE-2024-3446"


@pytest.mark.parametrize("change, why", [
    (lambda entries: [each for each in entries if each["CVE"] != KNOWN], "that is always in the list"),
    (lambda entries: [dict(each, cvss3_scoring_vector=None) for each in entries], "its scores are missing"),
    (lambda entries: [dict(each, cvss3_scoring_vector=None) if each["CVE"] == KNOWN else each
                      for each in entries], "its scores are missing"),
    (lambda entries: [each if each["CVE"] == KNOWN else dict(each, cvss3_scoring_vector=None)
                      for each in entries], "its scores are missing")])
def test_a_list_of_red_hat_that_lost_something_is_not_good_news(world, change, why):
    world.edit("qemu", lambda doc: doc.update(list=change(doc["list"])))
    red, lines = world.check()
    assert about(red, "could not check the QEMU", why) and about(lines, "the QEMU", "nothing in") == []


def test_fedora_cannot_be_older_than_the_image(world):
    ship_kernel(world, "7.2.10", fedora="7.2.9-300.fc45")
    red, lines = world.check()
    assert about(red, "could not check the kernel", "is older than the shipped one")
    assert about(lines, "no repair yet") == []


def test_a_kernel_that_osv_cannot_know(world):
    # OSV answers about any text, with nothing
    ship_kernel(world, "7.3.11")
    world.ship("kernel-core", "7.4-300.fc45")
    assert about(world.check()[0], "could not check the kernel", "no version of a stable kernel")


def test_a_title_cannot_steer_the_terminal(world):
    ship_kernel(world, "7.2.10")
    world.edit("osv-kernel", lambda doc: [hole.update(summary="a\x1b[2Jb\x9b\u202ec") for hole in doc["holes"]])
    assert "its title is `a[2Jbc`" in kernel_red(world)[0]


# The score


@pytest.mark.parametrize("vector, score", [
    # of the kernel's CVE team and of Red Hat, with the score that they publish
    ("AV:L/AC:L/PR:N/UI:N/S:C/C:H/I:H/A:H", 9.3), ("AV:L/AC:L/PR:L/UI:N/S:C/C:H/I:H/A:H", 8.8),
    ("AV:L/AC:L/PR:H/UI:N/S:C/C:H/I:H/A:H", 8.2), ("AV:L/AC:H/PR:L/UI:N/S:C/C:H/I:H/A:H", 7.8),
    ("AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H", 9.8), ("AV:N/AC:L/PR:N/UI:N/S:C/C:H/I:H/A:H", 10.0),
    ("AV:L/AC:L/PR:L/UI:R/S:U/C:H/I:H/A:H", 7.3), ("AV:A/AC:L/PR:N/UI:N/S:U/C:N/I:N/A:L", 4.3),
    ("AV:N/AC:L/PR:N/UI:N/S:C/C:N/I:N/A:L", 5.8), ("AV:L/AC:L/PR:L/UI:N/S:C/C:N/I:N/A:H", 6.5),
    ("AV:P/AC:H/PR:H/UI:R/S:U/C:N/I:N/A:N", 0.0)])
def test_the_score_of_a_vector(world, vector, score):
    from release_planner.guest_escapes import base_score
    assert base_score("CVSS:3.1/" + vector) == base_score("CVSS:3.0/" + vector + "/E:P") == score


# A red watch stops no release


def test_nothing_that_makes_a_release_reads_what_the_watch_found():
    """A patch does not get worse because the kernel that users have has a hole, and
    the repair is a release itself. The result of the watch is in its run, in the
    artifact of the run and in its issue: only the two public pages read them. A new
    reader that is part of a release could stop the repair."""
    found = set()
    for top in ("bootc/upgrade", ".github"):
        for folder, _, names in os.walk(os.path.join(REPO, top)):
            for name in names:
                if not name.endswith((".py", ".sh", ".yaml", ".yml")):
                    continue
                path = os.path.join(folder, name)
                with open(path, encoding="utf-8") as fh:
                    text = fh.read()
                if re.search(r"release-watch\.yaml|watch-verdict|release-planner\.py watch --"
                             r"|label[= ]ready-for-human|labels=ready-for-human"
                             r"|workflows: \[.*\bWatch\b|last_runs\.check\(\"watch\"", text):
                    found.add(os.path.relpath(path, REPO))
    assert found == {
        ".github/workflows/release-watch.yaml", "bootc/upgrade/track-issue.sh",     # writes them
        "bootc/upgrade/status-facts.sh", "bootc/upgrade/release_planner/status.py",
        "bootc/upgrade/history-facts.sh",
        ".github/workflows/status-page.yaml", ".github/workflows/history.yaml",     # run after it
        "bootc/upgrade/release_planner/commands/cluster_bump.py",       # only whether it ran, too
        "bootc/upgrade/watch-facts/last-runs.sh"}       # only whether it ran: the next test


def test_no_step_of_a_release_waits_for_a_check_named_like_the_watch(world):
    # its scheduled run is also a check of the newest commit of main
    import yaml
    from release_planner import bot_owned, promotion, results
    with open(os.path.join(REPO, ".github/workflows/release-watch.yaml"), encoding="utf-8") as fh:
        jobs = yaml.safe_load(fh)["jobs"]
    names = set(jobs) | {job["name"] for job in jobs.values()}
    needed = set(bot_owned.REQUIRED) | set(results.JOBS) | set(results.JOBS.values()) | {
        check for checks in promotion.CHECKS.values() for check in checks}
    assert names == {"watch", "node-patch", "node patch", "images", "images of the components"}
    assert not names & needed


@pytest.mark.parametrize("conclusion", ["success", "failure"])
def test_the_cluster_track_only_wants_to_know_that_the_watch_ran(world, conclusion):
    from release_planner import last_runs
    from release_planner.facts import Facts
    (world.path / "last-runs-watch.json").write_text(json.dumps({
        "since": "2026-06-01T00:00:00Z", "runs": [{"created_at": "2026-12-20T05:43:00Z",
                                                   "event": "schedule", "conclusion": conclusion}]}))
    red, _ = last_runs.check("watch", Facts(str(world.path), datetime.date(2026, 12, 21), REPO))
    assert red == []
