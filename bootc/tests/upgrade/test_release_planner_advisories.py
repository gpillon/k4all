"""release-planner.py watch: the security advisories of what a release ships.

The fixtures are real answers of the feeds of 2026-12-22, trimmed, and the
packages of v2.7.6: kernel 7.3.9, crun 1.31, runc 1.5.3, CRI-O 1.36.9 and
Kubernetes 1.36.7. The KubeVirt of the fixtures, v9.1.0, is made up, and
so is what OSV says of their kernel: test_release_planner_guest_escapes.py has the rule
for what crosses a security border.
"""

import datetime
import json
import os
import shutil
import sys

import pytest

from conftest import REPO
from planner import DATA, UPGRADE, run

FIXTURES = os.path.join(DATA, "advisories")
ACKNOWLEDGEMENTS = "bootc/upgrade/acknowledgements.yaml"
POLICY = "bootc/upgrade/bump-policy.yaml"

CRIO = "https://github.com/cri-o/cri-o/security/advisories/"


class World:
    """The facts of a watch, which a test may change, and a repository that
    has the real bump policy and no acknowledgements yet."""

    def __init__(self, path, repo):
        self.path = path
        self.repo = repo
        (repo / ACKNOWLEDGEMENTS).parent.mkdir(parents=True)
        shutil.copy(os.path.join(REPO, POLICY), repo / POLICY)

    def acknowledge(self, text):
        (self.repo / ACKNOWLEDGEMENTS).write_text(text)

    def edit(self, name, change):
        path = self.path / ("advisories-%s.json" % name)
        doc = json.loads(path.read_text())
        change(doc)
        path.write_text(json.dumps(doc))

    def ship(self, package, version):
        self.edit("shipped", lambda doc: doc["packages"].update({package: version}))
        if package == "kernel-core":        # the script asks OSV about the shipped one
            self.edit("osv-kernel", lambda doc: doc.update(version=version.split("-")[0]))

    def score(self, cve, score):
        def change(doc):
            doc[cve]["containers"]["cna"]["metrics"] = [{"cvssV3_1": {"baseScore": score}}]
        self.edit("records", change)

    def check(self, today=datetime.date(2026, 12, 22)):
        if UPGRADE not in sys.path:
            sys.path.insert(0, UPGRADE)
        from release_planner.facts import Facts
        from release_planner.watch_checks import advisories
        return advisories.check(Facts(str(self.path), today, str(self.repo)))


@pytest.fixture
def world(tmp_path):
    shutil.copytree(FIXTURES, tmp_path / "facts")
    return World(tmp_path / "facts", tmp_path / "repo")


def about(texts, *words):
    return [text for text in texts if all(word in text for word in words)]


def new_red(world):
    """The red reasons, without the two that v2.7.6 has in the fixtures."""
    return [reason for reason in world.check()[0]
            if "CVE-2026-151720" not in reason and "CVE-2026-133553" not in reason]


def test_the_high_advisories_of_the_container_runtime_v2_7_6_ships_are_red(world):
    runc, crun = sorted(world.check()[0], reverse=True)
    for word in ("runc 1.5.3", "v2.7.6", "high", "CVE-2026-151720", "fixed in 1.5.4",
                 "https://github.com/opencontainers/runc/security/advisories/GHSA-xvf6-j2xc-68w3"):
        assert word in runc
    for word in ("crun 1.31", "high", "CVE-2026-133553", "fixed in 1.32"):
        assert word in crun


def test_a_high_advisory_of_cri_o_is_red(world):
    world.ship("cri-o1.36", "1.36.8-1.fc45")
    [reason] = about(world.check()[0], "CRI-O 1.36.8")
    assert "CVE-2026-106096" in reason and "high" in reason and "fixed in 1.36.9" in reason


def test_a_score_of_seven_is_high_whatever_the_rating(world):
    def change(doc):
        for advisory in doc:
            advisory["severity"] = "medium"
            advisory["cvss_severities"] = {"cvss_v3": {"score": 7.0}}
    world.edit("runc", change)
    [reason] = about(world.check()[0], "CVE-2026-151720")
    assert "(high)" in reason


def test_a_medium_advisory_of_the_container_runtime_is_listed_and_not_red(world):
    world.ship("cri-o1.36", "1.36.5-1.fc45")
    red, lines = world.check()
    assert about(red, "CVE-2026-76061") == []
    assert len(about(lines, "CRI-O 1.36.5", "CVE-2026-76061", "medium", "fixed in 1.36.6")) == 1


def test_a_critical_advisory_of_the_shipped_version_is_red_with_a_link(world):
    world.ship("cri-o1.36", "1.36.5-1.fc45")
    [reason] = about(new_red(world), "CVE-2026-92574")
    for word in ("CRI-O 1.36.5", "v2.7.6", "critical", "CVE-2026-92574", "fixed in 1.36.6",
                 CRIO + "GHSA-pgj4-7h26-2r47"):
        assert word in reason
    assert "\n" not in reason


def test_an_advisory_fixed_in_the_shipped_version_is_not_reported(world):
    world.ship("cri-o1.36", "1.36.6-1.fc45")
    red, lines = world.check()
    assert about(red + lines, "CVE-2026-92574") == []


def test_the_fix_of_another_minor_line_does_not_count(world):
    # fixed in 1.35.9 and 1.36.6: 1.36.0 is above the first and still affected
    world.ship("cri-o1.36", "1.36.0-1.fc45")
    assert len(about(world.check()[0], "CVE-2026-92574")) == 1
    # a line the advisory does not name, below the newest fix
    world.ship("cri-o1.36", "1.33.9-1.fc45")
    assert len(about(world.check()[0], "CVE-2026-92574")) == 1
    # and one above every fix
    world.ship("cri-o1.36", "1.38.0-1.fc45")
    assert new_red(world) == []


def test_the_fix_of_another_package_in_the_advisory_does_not_count(world):
    # GHSA-cgrx-mc8f-2prm also names opencontainers/selinux, fixed in 1.13.0
    assert about(world.check()[0], "CVE-2025-52881") == []
    world.ship("runc", "1.3.2-1.fc45")
    assert len(about(world.check()[0], "CVE-2025-52881", "fixed in 1.3.3")) == 1


def test_an_advisory_without_a_fix(world):
    # GHSA-5j66-q287-fhqw: up to 1.29.1, and no patched version
    assert about(world.check()[1], "CVE-2026-88265") == []
    world.ship("crun", "1.29-1.fc45")
    assert len(about(world.check()[1], "CVE-2026-88265", "names no fixed version")) == 1


def test_a_critical_advisory_whose_versions_cannot_be_read_is_red(world):
    def change(doc):
        for vulnerability in doc[0]["vulnerabilities"]:
            vulnerability.update(vulnerable_version_range="all", patched_versions="")
        doc[0]["severity"] = "critical"
    world.edit("cri-o", change)
    assert len(about(new_red(world), "names no fixed version")) == 1


def test_a_score_of_nine_is_critical_whatever_the_rating(world):
    def change(doc):
        for advisory in doc:
            advisory["cvss_severities"] = {"cvss_v3": {"score": 9.0}}
    world.edit("runc", change)
    assert len(about(world.check()[0], "CVE-2026-151720", "(critical)")) == 1


def test_a_known_exploited_vulnerability_is_critical_whatever_the_rating(world):
    world.edit("kev", lambda doc: doc["vulnerabilities"].append(
        {"cveID": "CVE-2026-124275", "vendorProject": "Kubernetes", "product": "Kubernetes"}))
    [reason] = new_red(world)
    assert "CVE-2026-124275" in reason and "known to be exploited" in reason


def test_a_withdrawn_advisory_is_not_reported(world):
    def change(doc):
        for advisory in doc:
            advisory["withdrawn_at"] = "2026-12-20T00:00:00Z"
    world.edit("runc", change)
    red, lines = world.check()
    assert about(red + lines, "CVE-2026-151720") == []


def test_old_cve_numbers_are_not_looked_at(world):
    # CVE-2023-2728 is in the feed: with a record that names no version, it
    # would be red for ever
    def change(doc):
        doc["CVE-2023-2728"]["containers"]["cna"] = {"affected": [], "metrics": []}
    world.edit("records", change)
    red, lines = world.check()
    assert about(red + lines, "CVE-2023-2728") == []


# Kubernetes


def test_a_recent_critical_advisory_whose_record_names_no_product_is_red(world):
    def change(doc):
        cna = doc["CVE-2026-153060"]["containers"]["cna"]
        cna["affected"] = [{"vendor": "n/a", "product": "n/a", "versions": []}]
    world.edit("records", change)
    [reason] = new_red(world)
    assert "CVE-2026-153060" in reason and "names no version" in reason


def test_a_kubernetes_advisory_follows_its_cve_record(world):
    [line] = about(world.check()[1], "CVE-2026-124275")
    assert "Kubernetes 1.36.7" in line and "high" in line and "fixed in 1.36.8" in line
    assert "https://www.cve.org/CVERecord?id=CVE-2026-124275" in line
    world.score("CVE-2026-124275", 9.8)
    assert len(about(world.check()[0], "CVE-2026-124275")) == 1
    world.ship("kubelet", "1.36.8-150500.1.1")
    red, lines = world.check()
    assert about(red + lines, "CVE-2026-124275") == []


def test_a_range_up_to_and_including_a_version(world):
    # v1.36.0 to v1.36.4 included
    assert about(world.check()[1], "CVE-2026-76654") == []
    world.ship("kubelet", "1.36.4-150500.1.1")
    assert len(about(world.check()[1], "CVE-2026-76654")) == 1


def test_a_critical_advisory_about_another_kubernetes_project_is_not_red(world):
    red, lines = world.check()
    assert about(red, "Kubernetes") == []
    # but the summary names it: a new name of a core component would show here
    assert len(about(lines, "CVE-2026-153060", "cluster-api-provider-azure")) == 1


def test_an_advisory_without_a_cve_record_goes_by_the_rating_of_the_feed(world):
    assert len(about(world.check()[1], "CVE-2026-3865", "medium", "no CVE record")) == 1

    def critical(doc):
        for item in doc["items"]:
            item["content_text"] = item["content_text"].replace("Medium (6.5)", "Critical (9.8)")
    world.edit("kubernetes", critical)
    [reason] = new_red(world)
    assert "CVE-2026-3865" in reason and "no CVE record" in reason

    def unrated(doc):
        for item in doc["items"]:
            if item["id"] == "CVE-2026-3865":
                item["content_text"] = "Details will follow."
    world.edit("kubernetes", unrated)
    assert len(about(world.check()[0], "CVE-2026-3865")) == 1


ISSUE = "https://github.com/kubernetes/kubernetes/issues/135798"


@pytest.mark.parametrize("url, link", [
    (ISSUE, ISSUE), (None, "https://www.cve.org/CVERecord?id=CVE-2026-3865"),
    ("https://example.com/x", "https://www.cve.org/CVERecord?id=CVE-2026-3865"),
    (ISSUE + "#x y", "https://www.cve.org/CVERecord?id=CVE-2026-3865")])
def test_an_advisory_that_names_no_version_says_its_title(world, url, link):
    # CVE-2025-14269 is about Headlamp up to 0.38.0, and no CVE record says it
    def titled(doc):
        [item] = [item for item in doc["items"] if item["id"] == "CVE-2026-3865"]
        item.update(summary="Credential caching in Headlamp\nwith `Helm` " + "enabled " * 40, url=url)
    world.edit("kubernetes", titled)
    [line] = about(world.check()[1], "CVE-2026-3865")
    title = line.split("its title is `")[1].split("`")[0]
    assert title.startswith("Credential caching in Headlamp with 'Helm' enabled")
    assert len(title) <= 120 and title.endswith("…")
    # the page of a CVE without a record is empty
    assert line.endswith("`: " + link)


def test_an_advisory_without_a_title_has_none(world):
    [line] = about(world.check()[1], "CVE-2026-3865")
    assert "its title" not in line


def test_a_record_that_was_not_fetched_is_red(world):
    world.edit("records", lambda doc: doc.pop("CVE-2025-5187"))
    [reason] = new_red(world)
    assert reason.startswith("could not check") and "CVE-2025-5187" in reason


# The kernel


def test_an_exploited_kernel_vulnerability_is_red_until_the_shipped_kernel_has_the_fix(world):
    # CVE-2026-53362 is fixed in 7.1.3 of the 7.1 line, and in every kernel from 7.2 on
    world.ship("kernel-core", "7.1.2-300.fc45")
    [reason] = new_red(world)
    for word in ("kernel 7.1.2", "CVE-2026-53362", "known to be exploited", "fixed in 7.1.3",
                 "https://www.cve.org/CVERecord?id=CVE-2026-53362"):
        assert word in reason
    world.ship("kernel-core", "7.1.3-300.fc45")
    assert new_red(world) == []


def test_an_exploited_kernel_vulnerability_with_an_unreadable_record_is_red(world):
    def change(doc):
        doc["CVE-2026-53362"]["containers"]["cna"]["affected"] = [
            {"vendor": "n/a", "product": "n/a", "versions": [{"version": "n/a", "status": "affected"}]}]
    world.edit("records", change)
    [reason] = new_red(world)
    assert "CVE-2026-53362" in reason and "names no version" in reason


def test_fedora_rates_a_newer_kernel_urgent(world):
    assert len(about(world.check()[1], "FEDORA-2026-90a71a0b18", "medium", "7.3.10-300.fc45")) == 1

    def urgent(doc):
        for update in doc["updates"]:
            update["severity"] = "urgent"
    world.edit("bodhi-kernel", urgent)
    [reason] = new_red(world)     # not for 7.3.9 and older, which v2.7.6 has
    assert "7.3.10-300.fc45" in reason and "urgent" in reason
    assert "https://bodhi.fedoraproject.org/updates/FEDORA-2026-90a71a0b18" in reason
    world.ship("kernel-core", "7.3.10-300.fc45")
    assert new_red(world) == []


def test_a_high_update_of_the_kernel_stays_behind_a_newer_medium_one(world):
    # as in Fedora 45: 7.2.13 (high) on a Monday, 7.2.14 (medium) on the Friday
    def two(doc):
        medium = [update for update in doc["updates"] if "7.3.10" in str(update["builds"])][0]
        for number, severity in (("9.0.1", "high"), ("9.0.2", "medium"), ("9.0.0", "high")):
            update = json.loads(json.dumps(medium).replace("7.3.10", number))
            update.update(severity=severity, alias="FEDORA-2026-00000000" + number[-1] * 2)
            doc["updates"].insert(0, update)
    world.edit("bodhi-kernel", two)
    lines = about(world.check()[1], "Fedora's security update")
    # the newest of each rating, and not every one
    assert [line.split("fixed in ")[1].split("-")[0] for line in lines] == ["9.0.1", "9.0.2"]
    assert "(high)" in lines[0] and "(medium)" in lines[1]


# What cannot be checked


@pytest.mark.parametrize("name, what", [
    ("cri-o", "CRI-O"), ("runc", "runc"), ("crun", "crun"), ("kubernetes", "Kubernetes"),
    ("bodhi-kernel", "kernel"), ("kev", "kernel"), ("records", "Kubernetes"),
])
@pytest.mark.parametrize("content", [None, "", "<html>502</html>", "null", "[]", "{}", '[{}]',
                                     '{"items": [{}]}', '{"message": "Not Found"}'])
def test_a_feed_that_cannot_be_read_is_red_and_the_others_still_report(world, name, what, content):
    path = world.path / ("advisories-%s.json" % name)
    if content is None:
        path.unlink()
    else:
        path.write_text(content)
    assert about(new_red(world), "could not check", what)
    assert all(reason.startswith("could not check") for reason in new_red(world))
    other = "CVE-2026-133553" if name != "crun" else "CVE-2026-151720"
    assert about(world.check()[0], other)


def test_the_shipped_packages_cannot_be_read(world):
    world.edit("shipped", lambda doc: doc["packages"].pop("runc"))
    [reason] = new_red(world)
    assert reason.startswith("could not check") and "runc" in reason
    world.ship("runc", "unknown")
    assert len(about(world.check()[0], "could not check", "runc")) == 1


def test_the_watch_without_the_facts_is_red(tmp_path):
    proc = run("watch", "--today", "2026-12-22", "--facts", tmp_path)
    assert proc.returncode == 1
    assert "## Security advisories" in proc.stdout
    assert "no advisories-shipped.json" in proc.stdout


def test_text_of_the_feeds_cannot_notify_people_through_the_issue(world):
    def change(doc):
        for advisory in doc:
            advisory["severity"] = "critical"
            advisory["cve_id"] = "@someone"
    world.edit("runc", change)
    red = world.check()[0]
    assert red and "@" not in "".join(red)


# Acknowledgements


VALID = {"advisory": "CVE-2026-151720", "reason": "CRI-O does not run runc here",
         "decidedBy": "gpillon"}


def as_yaml(**fields):
    rows = ["%s: %s" % (key, value) for key, value in dict(VALID, **fields).items()
            if value is not None]
    return "acknowledgements:\n  - " + "\n    ".join(rows) + "\n"


@pytest.mark.parametrize("identifier", ["CVE-2026-151720", "GHSA-xvf6-j2xc-68w3"])
def test_an_acknowledged_advisory_is_listed_with_its_reason_and_not_red(world, identifier):
    world.acknowledge(as_yaml(advisory=identifier))
    red, lines = world.check()
    assert about(red, "CVE-2026-151720") == []
    assert len(about(red, "CVE-2026-133553")) == 1      # the other one still is
    [line] = about(lines, "CVE-2026-151720")
    for word in ("runc 1.5.3", "high", "fixed in 1.5.4", "CRI-O does not run runc here", "gpillon"):
        assert word in line


def test_an_update_of_fedora_is_acknowledged_by_its_alias(world):
    world.edit("bodhi-kernel", lambda doc: [update.update(severity="urgent")
                                            for update in doc["updates"]])
    world.acknowledge(as_yaml(advisory="FEDORA-2026-90a71a0b18"))
    red, lines = world.check()
    assert about(red, "FEDORA-") == []
    assert len(about(lines, "FEDORA-2026-90a71a0b18", "urgent", "Acknowledged by gpillon")) == 1


def test_a_red_advisory_says_how_to_acknowledge_it(world):
    [reason] = about(world.check()[0], "CVE-2026-151720")
    assert ACKNOWLEDGEMENTS in reason and "advisory: CVE-2026-151720, reason:" in reason


def test_an_acknowledgement_that_matches_nothing_is_reported_as_stale(world):
    world.acknowledge(as_yaml())
    assert about(world.check()[1], "stale") == []
    world.ship("runc", "1.5.4-1.fc45")
    red, lines = world.check()
    assert len(about(red, "CVE-2026-133553")) == len(red) == 1
    [line] = about(lines, "stale")
    assert "CVE-2026-151720" in line and "v2.7.6" in line and ACKNOWLEDGEMENTS in line


def test_no_acknowledgement_is_called_stale_when_a_feed_was_not_read(world):
    world.acknowledge(as_yaml())
    (world.path / "advisories-runc.json").unlink()
    red, lines = world.check()
    assert about(red, "could not check runc")
    assert about(red + lines, "stale") == []


def test_acknowledgements_that_cannot_be_read_are_red_and_none_counts(world):
    world.acknowledge(as_yaml() + as_yaml(reason=None).split("\n", 1)[1])
    red, _ = world.check()
    [reason] = about(red, "could not check the acknowledgements")
    assert "acknowledgement 2: no reason" in reason
    assert len(about(red, "CVE-2026-151720")) == 1


def check_file(world, text):
    world.acknowledge(text)
    return run("acknowledgements", "--repo", world.repo)


@pytest.mark.parametrize("text", [
    "acknowledgements: []\n", as_yaml(), as_yaml(decidedBy='"#290"'),
    as_yaml(advisory="GHSA-xvf6-j2xc-68w3"), as_yaml(advisory="FEDORA-2026-90a71a0b18"),
    as_yaml(public="k4all does not use the affected program."),
])
def test_valid_acknowledgements(world, text):
    proc = check_file(world, text)
    assert proc.returncode == 0, proc.stderr
    assert ("CRI-O does not run runc here" in proc.stdout) is ("reason" in text)


@pytest.mark.parametrize("text, message", [
    (as_yaml(reason=None), "no reason"),
    (as_yaml(reason='" "'), "no reason"),
    (as_yaml(decidedBy=None), "no decidedBy"),
    (as_yaml(decidedBy="#290"), "no decidedBy"),        # a comment, for YAML
    (as_yaml(advisory=None), "no advisory"),
    (as_yaml(advisory="CVE-2026"), "CVE-2026"),
    (as_yaml(advisory="runc"), "runc"),
    (as_yaml(expires="2027-02-01"), "unknown field expires"),
    (as_yaml(public="see runc.yaml"), "public"),
    ("acknowledgements:\n  - CVE-2026-151720\n", "mapping"),
    ("acknowledgements:\n", "not a list"),
    ("", "not a list"),
    ("acknowledgements: [\n", "cannot read"),
])
def test_an_acknowledgement_that_is_not_complete_is_refused_and_says_why(world, text, message):
    proc = check_file(world, text)
    assert proc.returncode == 1 and proc.stdout == ""
    assert "acknowledgements.yaml" in proc.stderr and message in proc.stderr
    assert "Traceback" not in proc.stderr


def test_the_acknowledgements_of_the_repository_are_valid():
    assert os.path.exists(os.path.join(REPO, ACKNOWLEDGEMENTS))
    proc = run("acknowledgements")
    assert proc.returncode == 0, proc.stderr
