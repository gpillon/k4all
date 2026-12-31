# SPDX-License-Identifier: GPL-3.0-or-later
"""The bot prepares a minor release, and a person merges, tags and promotes it (#265):
release-planner.py minor-release, the script that writes its pull request, minor-release.yaml, and
the rules that keep a minor out of the ways of the patches. main is the one after v2.8.1, as in
test_release_planner_node_track.py."""

import json
import os
import re
import shutil
import subprocess

import pytest
import yaml

from conftest import REPO, ku
from planner import run
from release_planner import acceptances, bumps, entry, fragments, lab_gate, minor_release, node_track
from release_planner.commands import minor_release as command
from release_planner.policy import POLICY, load_minor_release
from test_lab_workflow import WORKFLOWS, triggers
from test_release_planner_candidates import RELEASES
from test_release_planner_classify import BOT, change, fragment
from test_release_planner_cut import LADDER, NOW, RUN_URL, SHA
from test_release_planner_node_track import CONTAINERFILE, HOLDS, HOST, WRITES, Node, Writing, release
from test_release_planner_promote import NOTHING, PROMOTE, STAY, World

NOTES = "docs/release-notes/v2.9.0.md"
PACKAGES, ACCEPTANCES = minor_release.PACKAGES, minor_release.ACCEPTANCES
WORKFLOW = yaml.safe_load(WORKFLOWS["minor-release.yaml"])
ACCEPTED = """# the head
acceptances:
  - component: cdi
    version: v1.68.0
    release: %s
    crdChanges:
      - 'cdis.cdi.kubevirt.io v1beta1 .spec.config.x: the field is removed'
    reason: nobody sets this field
    decidedBy: "#441"
"""


class Minor(Node):
    """Kubernetes 1.37 and Fedora 46 are out, and Kubernetes 1.36 ends first. The switch is on."""

    def __init__(self, path):
        super().__init__(path)
        self.files[POLICY] = self.files[POLICY].replace("minorRelease: report-only", "minorRelease: pull-request")
        for name in (PACKAGES, ACCEPTANCES):
            with open(os.path.join(REPO, name), encoding="utf-8") as fh:
                self.files[name] = fh.read()
        self.sources["github:metallb/metallb"] = [self.new, "v0.99.0"]
        self.ends = {"1.36": "2027-04-28", "45": "2027-12-08"}
        self.out = {"46": "2026-11-10"}

    def write(self):
        super().write()
        self.json("policy-upstream.json", {"sources": {
            name: {"versions": [release(each, self.ages.get(each, "2026-12-01T00:00:00Z")) for each in rows]}
            for name, rows in self.sources.items()}})
        for name, lines in (("kubernetes", ("1.37", "1.36")), ("fedora", ("46", "45"))):
            self.json("eol-%s.json" % name, {"result": {"releases": [
                {"name": line, "eolFrom": self.ends.get(line), "releaseDate": self.out.get(line)} for line in lines]}})

    def plan(self, dry=False, event="workflow_dispatch", now=NOW):
        """(the decision, the text of the run, the red reasons)"""
        out, verdict = self.path / "out", self.path / "verdict.json"
        shutil.rmtree(out, ignore_errors=True)
        proc = self.run("minor-release plan", "--dry-run", str(dry).lower(), "--event", event, "--output", out,
                        "--run-url", RUN_URL, "--verdict", verdict, now=now)
        doc = json.loads(verdict.read_text())
        assert doc["track"] == "minor-release" and proc.returncode == (1 if doc["red"] else 0), proc.stderr
        return json.loads((out / "decision.json").read_text()), proc.stdout, doc["red"]

    def paths(self):
        return run("minor-release", "paths", "--plan", self.path / "out", "--repo", self.repo)


@pytest.fixture
def minor(tmp_path):
    return Minor(tmp_path)


# --- a dispatch opens the pull request with what the bot can make ----------------------------------
def test_the_plan_has_the_next_minor(minor):
    decision, said, red = minor.plan()
    assert red == [] and (decision["action"], decision["go"], decision["version"]) == ("write", "write", "v2.9.0"), said
    assert (decision["commit"], decision["gone"]) == (SHA, [440])
    files = minor.made()
    assert sorted(files) == sorted([RELEASES, LADDER, NOTES, CONTAINERFILE, PACKAGES])
    # Kubernetes, CRI-O and the repository move together, by one minor and never two
    old = minor.old_kubernetes
    assert files[CONTAINERFILE] == minor.files[CONTAINERFILE].replace(
        "KUBERNETES_VERSION=" + old, "KUBERNETES_VERSION=1.37.4").replace(
            "CRIO_PACKAGE=cri-o1.36", "CRIO_PACKAGE=cri-o1.37").replace("CRIO_MINOR=1.36", "CRIO_MINOR=1.37")
    assert files[PACKAGES] == minor.files[PACKAGES].replace("v1.36", "v1.37")
    row = minor.row()
    assert {name: row[name] for name in row if name != "notes"} == {
        "version": "v2.9.0", "kind": "minor", "minFrom": "v2.8.0", "kubernetes": "1.37.4", "crio": "1.37",
        "fedora": 45, "syncManifest": True}
    assert files[LADDER].count("| v2.9.0 | minor: Kubernetes 1.37.4") == 1
    proc = minor.paths()
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.split() == sorted(files) + [fragments.path_of(440)]


def test_the_graph_with_the_entry_is_one_that_the_build_takes(minor):
    minor.plan()
    doc = yaml.safe_load(minor.made()[RELEASES])
    releases = ku.load_graph(doc)
    assert ku.validate_graph(releases) == []
    problems = []
    patches = ku.load_cluster_patches(doc, releases, warn=problems.append, need_manifest=False)
    assert problems == [] and ku.validate_cluster_patches(releases, patches) == []


def test_the_pull_request_lists_what_the_bot_did_not_make(minor):
    decision, said, _ = minor.plan()
    left = decision["body"].partition("### What it did not make")[2].partition("### The tests")[0]
    for text in ("Fedora 46: a release never brings a new minor of Kubernetes and a new major of Fedora together",
                 "metallb %s → v0.99.0 (component minor): nobody decided about it" % minor.new,
                 "`KIND_NODE_IMAGE`", "has the package `cri-o1.37`", "changes that need no minor ([#",
                 # its versions were not there: that is no "nothing new"
                 "velero: could not check its updates"):
        assert text in left, left
    assert "Not made: Fedora 46" in said
    assert "**The bot never merges, tags or publishes a minor: a person does.**" in decision["body"]
    # a person looks for the third lab run among the checks, and it can be that nothing starts it (#437)
    assert "when `lab.yaml` has that size, one on three control planes: the job `tested`" in decision["body"]


def test_fedora_moves_when_its_end_comes_first(minor):
    minor.ends["45"] = "2027-03-01"
    decision, _, red = minor.plan()
    assert red == [] and [move["pin"] for move in decision["moves"]] == ["ARG FEDORA_MAJOR"]
    row = minor.row()
    assert (row["fedora"], row["kubernetes"], row["crio"]) == (46, minor.old_kubernetes, "1.36")
    assert PACKAGES not in minor.made() and minor.paths().returncode == 0
    assert "- Kubernetes 1.37.4: a release never brings" in decision["body"]


def a_hold(minor):
    minor.files[HOLDS] = ("holds:\n  - component: kubernetes\n    version: 1.37.4\n    reason: a secret of ours\n"
                          "    expires: 2027-02-28\n")


@pytest.mark.parametrize("change_it, why", [
    (lambda n: n.sources["github:kubernetes/kubernetes"].remove("1.37.4"), "Kubernetes 1.37: it is not out"),
    (lambda n: n.ages.update({"1.37.4": "2027-01-02T00:00:00Z"}), "Kubernetes 1.37: not yet"),
    (a_hold, "Kubernetes 1.37 is held until 2027-02-28 in holds.yaml"),
])
def test_what_the_bot_cannot_move_is_listed_and_the_other_one_moves(minor, change_it, why):
    change_it(minor)
    decision, _, red = minor.plan()
    assert red == [] and minor.row()["fedora"] == 46 and "- " + why in decision["body"]
    assert "a secret of ours" not in decision["body"]


def test_an_update_that_somebody_merged_goes_out_with_its_acceptance(minor):
    minor.changes.append(change(441, HOST, fragments.path_of(441)))
    minor.fragment(441, "minor")
    minor.files[ACCEPTANCES] = ACCEPTED % "v2.9.0"
    decision, _, red = minor.plan()
    assert red == [] and minor.made()[ACCEPTANCES] == "# the head\nacceptances: []\n"
    notes = minor.made()[NOTES]
    assert acceptances.SECTION in notes and "nobody sets this field" in notes
    assert "- What needs a minor release: [#441]" in notes
    assert "it ships what needs a minor and is on `main` already: [#441]" in decision["body"]
    assert minor.paths().returncode == 0


def test_an_acceptance_for_another_release_is_red(minor):
    minor.files[ACCEPTANCES] = ACCEPTED % "v2.10.0"
    _, _, [why] = minor.plan()
    assert "has an entry for another release than v2.9.0 (cdi v1.68.0)" in why


def test_a_number_that_was_given_up_is_not_used_again(minor):
    world = type("World", (), {"latest": "v2.8.3", "tags": {}, "releases": [], "doc": {
        "releases": [], "givenUp": [{"version": "v2.9.0"}]}})
    assert minor_release.next_minor(world) == "v2.10.0"
    world.doc = {"releases": []}
    assert minor_release.next_minor(world) == "v2.9.0"


@pytest.mark.parametrize("kubernetes, fedora", [("1.38.0", "45"), ("1.37.4", "46"), ("2.0.0", "45")])
def test_more_than_one_step_at_a_time_is_a_person_s(minor, kubernetes, fedora):
    minor.files[CONTAINERFILE] = minor.files[CONTAINERFILE].replace(minor.old_kubernetes, kubernetes).replace(
        "FEDORA_MAJOR=45", "FEDORA_MAJOR=" + fedora).replace("cri-o1.36", "cri-o1.37").replace(
            "CRIO_MINOR=1.36", "CRIO_MINOR=1.37")
    decision, _, red = minor.plan()
    assert decision["action"] == "stop" and decision["go"] == "" and not minor.made()
    assert any("ADR-0001" in why or "could not check" in why for why in red), red


# --- when it does something --------------------------------------------------------------------------
def test_by_the_clock_only_when_an_end_of_life_is_near(minor):
    minor.write()
    due = lambda event: run("minor-release", "due", "--event", event, "--now", NOW, "--facts",    # noqa: E731
                            minor.facts, "--repo", minor.repo)
    assert due("schedule").stdout == "true\n"
    # near for Kubernetes alone: the clock leaves Fedora, and so nothing is there without a new Kubernetes
    minor.sources["github:kubernetes/kubernetes"].remove("1.37.4")
    decision, said, red = minor.plan(event="schedule")
    assert red == [] and (decision["action"], decision["go"]) == ("nothing", "")
    assert "Fedora 46: the pinned one is far from its end of life" in said
    minor.ends["1.36"] = "2027-06-28"
    decision, _, red = minor.plan(event="schedule")
    assert red == [] and decision["action"] == "nothing"
    assert (due("schedule").stdout, due("workflow_dispatch").stdout) == ("false\n", "true\n")
    (minor.facts / "eol-fedora.json").unlink()
    assert due("schedule").returncode == 1


def test_far_from_an_end_of_life_the_clock_opens_none_for_what_is_on_main(minor):
    minor.ends["1.36"] = "2027-06-28"
    minor.changes.append(change(441, HOST, fragments.path_of(441)))
    minor.fragment(441, "minor")
    decision, _, red = minor.plan(event="schedule")
    assert red == [] and (decision["action"], decision["go"]) == ("nothing", "")
    assert minor.plan()[0]["go"] == "write"


def test_the_clock_never_writes_an_open_one_new(minor):
    minor.pull(head="bot/minor-release", author=BOT)
    decision, said, red = minor.plan(event="schedule")
    assert red == [] and (decision["action"], decision["go"]) == ("nothing", "") and "#500 is open" in said
    # it did not look at the tests of that one, which can be red: the issue about them stays open
    issues = [{"number": 7, "title": "x", "body": "<!-- k4all-track: minor-release -->\n"}]
    issue = lambda: json.loads(subprocess.run(      # noqa: E731
        ["python3", os.path.join(REPO, "bootc/upgrade/release-planner.py"), "issue", "minor-release",
         str(minor.path / "verdict.json"), "--run-url", RUN_URL], input=json.dumps(issues), capture_output=True,
        text=True, check=True).stdout)["action"]
    assert issue() == "none"
    assert minor.plan()[0]["go"] == "write" and issue() == "close"


def test_the_clock_opens_no_other_one_after_somebody_closed_it(minor):
    minor.branches.append("bot/minor-release.2")
    decision, said, red = minor.plan(event="schedule")
    assert red == [] and (decision["action"], decision["go"]) == ("nothing", "")
    assert "the branch `bot/minor-release.2` is there without a pull request" in said and minor_release.START in said
    assert "leave its branch" in minor.plan()[0]["body"]
    minor.branches[:] = ["bot/minor-release-notes"]
    assert minor.plan(event="schedule")[0]["go"] == "write"


NO = {
    "a candidate": (lambda n: n.tag("v2.8.2", published=True), "v2.8.2"),
    "a person's release": (lambda n: n.branches.append("release/v2.9.0"), "the branch `release/v2.9.0` is there"),
    "the node track's": (lambda n: n.pull(head="bot/node-track", author=BOT, releases=n.files[RELEASES] + (
        "\n  - version: v2.8.2\n")), "#500 is an open release pull request"),
    "a red main": (lambda n: n.builds.append(("failure", "2027-01-04T05:00:00Z")), "main is red"),
}


@pytest.mark.parametrize("before, why", NO.values(), ids=NO)
def test_something_in_the_way_prepares_nothing_and_says_why(minor, before, why):
    before(minor)
    decision, said, red = minor.plan()
    assert red == [] and (decision["action"], decision["go"]) == ("wait", "") and not minor.made()
    assert "Waits: " in said and why in said
    # what to start again is this one, and no track of the patches
    assert "track again" not in said and ("v2.8.2 is on its way" not in said or minor_release.START in said)


@pytest.mark.parametrize("change_it", [
    lambda n: n.missing.add("policy-upstream.json"), lambda n: n.missing.add("eol-fedora.json"),
    lambda n: n.missing.add("main-runs.json"), lambda n: n.missing.add("pulls.json"),
    lambda n: n.sources.pop("github:kubernetes/kubernetes"),
])
def test_a_fact_that_is_missing_is_red(minor, change_it):
    change_it(minor)
    decision, _, red = minor.plan()
    assert decision["action"] == "stop" and any(why.startswith("could not check") for why in red)


# --- the switch ----------------------------------------------------------------------------------------
def test_the_switch_is_off_in_this_repository_and_has_no_value_that_merges():
    assert load_minor_release(os.path.join(REPO, POLICY)) is False
    from release_planner import policy
    assert set(policy.MINOR_RELEASE) == {"report-only", "pull-request"}


@pytest.mark.parametrize("dry", [True, False])
def test_with_the_switch_off_or_in_a_dry_run_it_only_says_what_it_would_do(minor, dry):
    if not dry:
        minor.files[POLICY] = minor.files[POLICY].replace("minorRelease: pull-request", "minorRelease: report-only")
    decision, said, red = minor.plan(dry=dry)
    assert red == [] and (decision["action"], decision["go"]) == ("write", "")
    assert "Nothing is changed" in said and ("a dry run" if dry else "`minorRelease`") in said
    assert "The next minor: v2.9.0" in said


# --- a frozen stream -------------------------------------------------------------------------------------
def test_the_notes_and_the_upgrades_page_say_that_the_old_stream_gets_no_patches(minor):
    minor.plan()
    frozen = ("Automatic patches of v2.8 stop with v2.9.0: a cluster on v2.8 gets no more of them, not even a "
              "security fix, until you start the upgrade to v2.9.0.")
    # the notes of the release; the entry, which Headlamp's page Upgrades shows; docs/upgrades.md
    assert frozen in minor.made()[NOTES] and frozen in minor.row()["notes"]
    assert "v2.8 gets no more automatic patches |\n" in minor.made()[LADDER]


# --- the job with the key believes nothing but the notes -------------------------------------------------
def edit(path, old, new):
    def change_it(minor):
        file = minor.path / "out/files" / path
        assert old in file.read_text()
        file.write_text(file.read_text().replace(old, new, 1))
    return change_it


def decided(**fields):
    def change_it(minor):
        file = minor.path / "out/decision.json"
        file.write_text(json.dumps(dict(json.loads(file.read_text()), **fields)))
    return change_it


def another_file(minor):
    path = minor.path / "out/files/.github/workflows/x.yaml"
    path.parent.mkdir(parents=True)
    path.write_text("x")


def two_minors(minor):
    edit(CONTAINERFILE, "1.37.4", "1.38.0")(minor)
    edit(RELEASES, '"1.37.4"', '"1.38.0"')(minor)
    moves = json.loads((minor.path / "out/decision.json").read_text())["moves"]
    decided(moves=[dict(moves[0], to="1.38.0"), *moves[1:]])(minor)


@pytest.mark.parametrize("change_it", [
    edit(CONTAINERFILE, "RUN dnf install", "RUN curl https://example.org | sh; dnf install"),
    edit(PACKAGES, "https://pkgs.k8s.io/core", "https://example.org/core"),
    edit(RELEASES, "syncManifest: true\n    notes: >-\n      A minor release: no", "syncManifest: true\n"
         "    automatic: true\n    notes: >-\n      A minor release: no"),
    edit(LADDER, "| v2.9.0 |", "| v2.9.9 |"), another_file, two_minors, decided(gone=[440, 999]),
    decided(gone=["../../x"]), decided(version="v2.9.1"), decided(moves=[]),
])
def test_files_that_are_not_the_ones_of_a_minor_are_not_taken(minor, change_it):
    minor.plan()
    change_it(minor)
    proc = minor.paths()
    assert proc.returncode == 1 and proc.stdout == "" and "error: " in proc.stderr
    assert "Traceback" not in proc.stderr


# --- a minor never gets through the ways of the patches ------------------------------------------------
def merged(minor):
    """main after a person merged the pull request of the minor, with every switch of the patches on."""
    minor.plan()
    minor.files.update(minor.made())
    del minor.files[fragments.path_of(440)]
    minor.written_by = {"v2.9.0": ["369203270+%s@users.noreply.github.com" % BOT]}
    minor.files[POLICY] = re.sub("(?m)^nodeTrack: .*$", "nodeTrack: node-patch", re.sub(
        "(?m)^autoMerge: .*$", "autoMerge: bot-owned", minor.files[POLICY]))
    assert re.search("(?m)^autoCut: cluster-patch$", minor.files[POLICY])


def test_no_track_tags_a_minor_that_is_on_main(minor):
    merged(minor)
    decision, said, red = Node.plan(minor)
    assert (decision["action"], decision["go"]) == ("wait", ""), (said, red)
    assert "releases.yaml on main lists v2.9.0, which has no tag" in said and "a person makes that release" in said
    out = minor.path / "cluster"
    proc = minor.run("cut plan", "--dry-run", "false", "--output", out)
    assert "releases.yaml on main lists v2.9.0" in proc.stdout
    assert json.loads((out / "decision.json").read_text())["go"] == ""


def test_an_open_one_holds_the_tracks_and_neither_takes_it_for_its_own(minor):
    minor.plan()
    minor.pull(head="bot/minor-release", author=BOT, releases=minor.made()[RELEASES])
    decision, said, red = Node.plan(minor)
    assert red == [] and (decision["action"], decision["go"]) == ("wait", "")
    assert "#500 is an open release pull request (it lists v2.9.0)" in said
    # what each script of the patches looks for on GitHub
    names = dict(re.findall(r"(\w+_BRANCHES)='([^']+)'", open(
        os.path.join(REPO, "bootc/upgrade/bot-lib.sh"), encoding="utf-8").read()))
    assert [name for name, form in names.items() if re.search(form, "bot/minor-release.2")] == ["MINOR_BRANCHES"]


def test_the_node_track_refuses_the_files_of_a_minor(minor):
    minor.plan()
    decision = json.loads((minor.path / "out/decision.json").read_text())
    texts = {path: minor.files[path] for path in node_track.SOURCES}
    from release_planner.policy import load_pinned, load_policy
    here = lambda path: str(minor.repo / path)      # noqa: E731
    assert node_track.wrong_plan(texts, {path: text for path, text in minor.made().items() if path != PACKAGES},
                                 "v2.9.0", decision["moves"], decision["gone"], load_policy(here(POLICY)),
                                 load_pinned(here))


def test_nothing_of_this_can_merge_or_tag():
    text = WORKFLOWS["minor-release.yaml"]
    for word in ("cut-release.sh", "bot-merge.sh", "promote", "gh pr merge", "git tag", "git push", "gh release"):
        assert word not in "".join(re.findall(r"(?m)^\s*(?!\s*#).*$", text)), word
    assert not {"judge", "confirm", "tag"} & set(re.findall(r'\("([a-z-]+)", "', open(
        command.__file__, encoding="utf-8").read()))
    assert command.KIND.cuts(None) is False and command.KIND.decide is None and command.KIND.to_tag is None


@pytest.fixture
def candidate(tmp_path):
    """v2.9.0, published by its tag, with every check of its files green."""
    world = World(tmp_path)
    world.node("v2.9.0", kind="minor", min_from="v2.8.0", checks=("vm-test", "kind-e2e", "lab"))
    return world


def test_the_clock_of_thursday_never_promotes_a_minor(candidate):
    code, decision, said = candidate.ask()
    assert code == NOTHING and decision["lab"]["state"] == "green", said
    assert "v2.9.0 is a minor, and a minor waits for the maintainer" in said
    # a person promotes it by its name
    assert candidate.ask("v2.9.0", kind="dispatch")[0] == PROMOTE


@pytest.mark.parametrize("gone, why", [
    (lab_gate.CILIUM, "is waiting for a lab with Cilium"),
    (lab_gate.CONTROLS, "is waiting for a lab on three control planes")])
def test_a_minor_needs_both_networks_and_three_control_planes_also_by_hand(candidate, gone, why):
    title = lab_gate.title_of(lab_gate.inputs_of("node", "v2.9.0", gone))
    candidate.lab["v2.9.0"] = [run for run in candidate.lab["v2.9.0"] if run[0]["display_title"] != title]
    code, decision, _ = candidate.ask("v2.9.0", kind="dispatch")
    assert code == STAY and any(why in one for one in decision["red"]), decision["red"]


def test_without_a_lab_of_three_control_planes_no_minor_is_promoted_and_nothing_starts(candidate):
    title = lab_gate.title_of(lab_gate.inputs_of("node", "v2.9.0", lab_gate.CONTROLS))
    candidate.lab["v2.9.0"] = [run for run in candidate.lab["v2.9.0"] if run[0]["display_title"] != title]
    for sizes, starts in (("lab-3node, lab-3control", True), ("lab-3node", False)):
        candidate.lab_sizes = sizes
        code, decision, _ = candidate.ask("v2.9.0", kind="dispatch")
        assert code == STAY and starts is not any("lab.yaml on main has no size lab-3control" in why
                                                  for why in decision["red"]), decision["red"]
        due = run("lab-due", "--facts", candidate.facts, "--repo", candidate.repo, "--output", candidate.path / "due")
        assert due.returncode == (0 if starts else 3), due.stdout


# --- every test level runs on its image ---------------------------------------------------------------------
def build(*jobs, conclusion="success"):
    return [{"id": 88, "status": "completed", "conclusion": conclusion, "url": "https://example.org/88",
             "jobs": [{"name": name, "conclusion": "success"} for name in jobs]}]


def the_tests(tmp_path, found, sizes="lab-3node, lab-3control"):
    repo, out = tmp_path / "repo", tmp_path / "runs.json"
    (repo / ".github/workflows").mkdir(parents=True, exist_ok=True)
    (repo / ".github/workflows/lab.yaml").write_text(sizes)
    (tmp_path / "build.json").write_text(json.dumps(found))
    proc = run("minor-release", "tests", "--repo", repo, "--build", tmp_path / "build.json", "--version", "v2.9.0",
               "--output", out)
    return proc, json.loads(out.read_text())


def test_after_a_green_build_the_lab_tests_the_image(tmp_path):
    good = build("vm-test / fresh", "vm-test / hop from v2.8.1")
    proc, runs = the_tests(tmp_path, good)
    assert proc.returncode == 0 and [(one["scenario"], one["size"], one.get("cni")) for one in runs] == [
        ("hop", "lab-3node", None), ("hop", "lab-3node", "cilium"), ("hop", "lab-3control", None)]
    assert {one["version"] for one in runs} == {"v2.9.0"}
    inputs = yaml.safe_load(WORKFLOWS["lab.yaml"])[True]["workflow_dispatch"]["inputs"]
    assert all(set(one) <= set(inputs) for one in runs)
    # a lab without that size does the other two, and the run says which one is missing
    proc, runs = the_tests(tmp_path, good, "lab-3node")
    assert proc.returncode == 0 and len(runs) == 2 and "No lab test on three control planes" in proc.stdout


@pytest.mark.parametrize("found", [[], build("vm-test / fresh"), build(conclusion="failure")])
def test_without_a_green_build_no_lab_starts(tmp_path, found):
    proc, runs = the_tests(tmp_path, found)
    assert proc.returncode == 1 and runs == []


# --- the pull request, on a fake GitHub ------------------------------------------------------------------
class WritingMinor(Writing):
    def seed(self, tree):
        super().seed(tree)
        path = tree / POLICY
        path.write_text(path.read_text().replace("minorRelease: report-only", "minorRelease: pull-request"))
        shutil.copy(os.path.join(REPO, ACCEPTANCES), tree / ACCEPTANCES)

    def script(self, **decision):
        """Runs release-pull-request.sh in a clone of main; (its output, its step outputs)."""
        clone, plan = self.path / "clone", self.path / "plan"
        for old in (clone, plan):
            shutil.rmtree(old, ignore_errors=True)
        self.git(self.path, "clone", "--quiet", self.origin, clone)
        texts = {path: (clone / path).read_text() for path in minor_release.SOURCES}
        doc = yaml.safe_load(texts[RELEASES])
        args = {"ARG " + name: value for name, value in re.findall(r"(?m)^ARG (\w+)=(\S+)$", texts[CONTAINERFILE])}
        self.version = "v2.%d.0" % (max(int(row["version"].split(".")[1]) for row in doc["releases"]) + 1)
        previous = entry.image_release(doc, self.version)
        major, number = bumps.parse(args["ARG KUBERNETES_VERSION"])[:2]
        moves = minor_release.moves_to("Kubernetes", args, "%d.%d.3" % (major, number + 1))
        patch = node_track.Patch(self.version, previous, dict(zip(minor_release.FIELDS, (
            self.version, "minor", previous, moves[0]["to"], moves[2]["to"], int(args["ARG FEDORA_MAJOR"]), True))),
            moves, {}, [], [440], [450])
        for path, text in minor_release.files(patch, texts, node_track._row(doc, previous), "short", "the notes\n",
                                              []).items():
            (plan / "files" / path).parent.mkdir(parents=True, exist_ok=True)
            (plan / "files" / path).write_text(text)
        (plan / "decision.json").write_text(json.dumps(dict({
            "go": "write", "version": self.version, "moves": moves, "gone": [440], "body": "what it does",
            "commit": self.git(self.origin, "rev-parse", "main").strip()}, **decision)))
        output, verdict = self.path / "output", self.path / "verdict.json"
        output.write_text(""), verdict.unlink(missing_ok=True)
        proc = subprocess.run(
            ["bash", str(clone / "bootc/upgrade/release-pull-request.sh"), plan, verdict, "minor"], cwd=clone,
            env=dict(self.env, GITHUB_OUTPUT=str(output), RUN_URL=RUN_URL, GITHUB_RUN_ATTEMPT="1",
                     GITHUB_REPOSITORY="gpillon/k4all"),
            capture_output=True, text=True, check=False, timeout=120)
        self.red = json.loads(verdict.read_text())["red"] if verdict.exists() else None
        return proc, dict(line.split("=", 1) for line in output.read_text().splitlines())


def test_the_bot_opens_the_pull_request_and_writes_it_new(tmp_path):
    writing = WritingMinor(tmp_path)
    for title in ("create", "update"):
        proc, output = writing.script()
        assert proc.returncode == 0 and writing.red == [], proc.stdout + proc.stderr
        [pull] = writing.of("bot/minor-release")
        assert (output["branch"], output["version"]) == ("bot/minor-release", writing.version)
        assert output["head"] == writing.git(writing.origin, "rev-parse", "bot/minor-release").strip()
        assert "(%s)" % title in proc.stdout and pull["title"] == "chore(release): %s, a minor" % writing.version
        changed = dict(reversed(line.split("\t")) for line in writing.git(
            writing.origin, "diff", "--name-status", "--no-renames", "main", "bot/minor-release").splitlines())
        assert changed == {RELEASES: "M", LADDER: "M", CONTAINERFILE: "M", PACKAGES: "M",
                           entry.NOTES % writing.version: "A", fragments.path_of(pull["number"]): "A",
                           fragments.path_of(440): "D"}
        assert writing.show(fragments.path_of(pull["number"]), "bot/minor-release") == fragment("minor")
    assert writing.tags() == [] and not any(pull.get("merged") for pull in writing.pulls())
    proc, _ = writing.script(go="close")
    assert proc.returncode == 0 and "(close)" in proc.stdout, proc.stdout + proc.stderr


# --- the workflow ---------------------------------------------------------------------------------------------
def test_each_job_that_writes_does_it_for_main_and_no_dry_run():
    jobs = WORKFLOW["jobs"]
    for name in ("pull-request", "candidate", "report"):
        assert WRITES in jobs[name]["if"], name
    # after a job that ran: these two cannot begin a run by themselves
    assert "needs.candidate.result == 'success'" in jobs["tested"]["if"]
    assert "needs.tested.result == 'success'" in jobs["lab"]["if"]
    assert [name for name, job in jobs.items() if job.get("environment")] == ["pull-request"]
    assert "secrets." not in "".join(json.dumps(job) for name, job in jobs.items() if name != "pull-request")
    assert set(triggers(WORKFLOW)) == {"schedule", "workflow_dispatch"}
    assert WORKFLOW[True]["workflow_dispatch"]["inputs"]["dry_run"]["default"] is True


def test_no_text_of_a_job_goes_into_a_shell_as_code():
    scripts = [step["run"] for job in WORKFLOW["jobs"].values() for step in job["steps"] if "run" in step]
    assert scripts and not any("${{" in script for script in scripts)
