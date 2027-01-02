"""The versions that a person asks the cluster track for before they are 7 days old: the input
`take_now` of cluster-track.yaml (release_planner/take_now.py). Two whole runs beside each
other are at the end."""

import json
import os
import re
import subprocess

import pytest
import yaml

from conftest import REPO
from planner import UPGRADE, run
from release_planner import bot_owned, take_now
from release_planner.policy import load_policy
from test_cluster_track_cut import Cutting, everything, log, results
from test_lab_workflow import WORKFLOWS
from test_ready_workflows import evaluate
from test_release_planner_bot_owned import BOT, HEAD, Pull
from test_release_planner_bump import MANIFEST, OLD, POLICY, TODAY, YOUNG
from test_release_planner_cluster_track import CRD, GitHub, Track
from test_release_planner_cut import World

WORKFLOW = yaml.safe_load(WORKFLOWS["cluster-track.yaml"])
HOLDS = "bootc/upgrade/holds.yaml"
AGAIN = "gh workflow run cluster-track.yaml --ref main -f dry_run=false"


# --- the names ---------------------------------------------------------------------------------
def names(text, repo=REPO):
    """(the exit code, all that it prints)"""
    proc = run("cluster-bump", "names", "--take-now", text, "--repo", repo)
    assert "Traceback" not in proc.stderr
    return proc.returncode, proc.stdout + proc.stderr


@pytest.mark.parametrize("text, said", [
    ("hangar", "hangar"), ("hangar, cellar", "hangar, cellar"), ("hangar,cellar", "hangar, cellar"),
    ("hangar , cellar, hangar", "hangar, cellar"), ("kube-vip", "kube-vip")])
def test_the_components_of_the_policy_can_be_named(text, said):
    assert names(text) == (0, "A person asked for %s.\n" % said)


@pytest.mark.parametrize("text", [
    " ", ",", "hangar,", ",hangar", "hangar cellar", " hangar", "hangar ", "hangar\n", "hangar\ncellar",
    "Hangar", "hangar;id", "$(id)", "`id`", "hangar, $X", "../hangar", "--repo", "hangar\u00a0", "x" * 9 + "|"])
def test_what_is_no_list_is_red_and_is_not_repeated(text):
    code, said = names("=" + text if text.startswith("--") else text)
    assert code == 1 and "is no list of components, as `hangar, cellar`" in said
    for part in ("$", ";", "id`", "Hangar", "../", "--repo", "xxx"):
        assert part not in said


def test_a_name_that_the_policy_does_not_have_is_red():
    code, said = names("hangar, hangr, cellr")
    assert code == 1 and "`take_now` names hangr, cellr, and `%s` has no component" % POLICY in said


def test_what_comes_with_the_system_image_is_of_the_node_track():
    of_the_image = [entry.name for entry in load_policy(os.path.join(REPO, POLICY)) if entry.track == "node"]
    assert of_the_image
    code, said = names("hangar, " + of_the_image[0])
    assert code == 1 and "`take_now` names %s: that comes with a new system image" % of_the_image[0] in said


# --- what moves --------------------------------------------------------------------------------
class Asked(Track):
    """The facts of a run, and what its input names."""
    take_now = ""

    def command(self, mode, *args):
        return super().command(mode, "--take-now", self.take_now, *args)

    def take(self, text, only=False):
        """decide() of a run for these components."""
        self.take_now = text
        try:
            return self.decide_only() if only else self.decide()
        finally:
            self.take_now = ""

    def open(self, *versions, number=7, author=BOT, branch="bot/take-now"):
        """A person's request is open: a pull request with these versions in the manifest."""
        text = (self.repo / MANIFEST).read_text()
        for old, new in versions:
            assert old in text
            text = text.replace(old, new)
        (self.path / "take-now").mkdir(exist_ok=True)
        (self.path / "take-now" / ("%d.yaml" % number)).write_text(text)
        (self.path / "take-now.json").write_text(json.dumps([
            {"number": number, "author": author, "branch": branch, "title": "x", "body": "x"}]))

    def hold(self, component, version, expires):
        (self.repo / HOLDS).write_text(yaml.safe_dump({"holds": [{
            "component": component, "version": version, "reason": "a | reason @x",
            "expires": expires}]}))


HANGAR = (('"v0.3.0"', '"v0.3.1"'), ("plugin:0.3.0", "plugin:0.3.1"))


@pytest.fixture
def track(tmp_path):
    return Asked(tmp_path)


def moved(bump):
    """The components and the images of its moves."""
    return sorted({pin.rpartition("/")[2] if "/" in pin else pin.partition(".")[0]
                   for pin in (move["pin"] for move in bump["moves"])})


def refused(report):
    return [line.partition("not taken: ")[2] for line in report.splitlines()
            if line.startswith("- Asked for, and not taken: ")]


def test_a_young_version_moves_when_a_person_asks(track):
    track.release("kalik1/hangar", "v0.3.1", YOUNG)
    assert track.decide()[0]["title"] is None
    bump, manifest, red, text = track.take("hangar")
    assert red == [] and '"v0.3.1"' in manifest and "hangar-headlamp-plugin:0.3.1" in manifest
    assert len(bump["moves"]) == 3 and refused(text) == []
    # who reads it sees at once that a person asked, and how old each one is
    assert bump["title"] == "chore(pins): hangar v0.3.1, asked for by a person"
    first, ages, rule, *_ = bump["body"].split("\n\n")
    assert first.startswith("**A person asked for these versions now.**") and "7 days old" in first
    assert ages == "- hangar v0.3.0 → v0.3.1 is 2 days old"     # full days, as the rule counts
    assert rule.startswith("**The release bot never merges this**, whatever `autoMerge` says.")
    assert "- hangar v0.3.0 → v0.3.1 is 2 days old" in text
    # nothing of the other pull request, which would not be true here
    for other in ("at least 7 days old, and pins", "The next run updates it", "To stop the bot"):
        assert other not in bump["body"]


@pytest.mark.parametrize("published, age", [
    (TODAY + "T05:00:00Z", "less than a day old"), ("2026-12-21T12:00:00Z", "less than a day old"),
    ("2026-12-20T23:00:00Z", "1 day old"), (OLD, "7 days old"), ("2026-11-22T00:00:00Z", "30 days old")])
def test_the_age_is_said(track, published, age):
    track.release("kalik1/hangar", "v0.3.1", published)
    assert "- hangar v0.3.0 → v0.3.1 is %s\n" % age in track.take("hangar")[0]["body"]


def test_an_image_that_was_pushed_again_has_the_age_of_the_push(track):
    track.add("oci:quay.io/cilium/charts/cilium", "1.20.6", YOUNG)
    track.release("cilium/cilium", "v1.20.6", OLD)
    assert "cilium 1.20.5 → 1.20.6 is 2 days old" in track.take("cilium")[0]["body"]


def test_only_the_named_ones_move(track):
    track.release("kalik1/hangar", "v0.3.1", YOUNG)
    track.argocd("10.20.12", "v3.6.6", OLD)
    track.release("kube-vip/kube-vip", "v1.3.2", OLD)
    bump, manifest, red, text = track.take("hangar")
    assert red == [] and moved(bump) == ["hangar", "hangar-headlamp-plugin", "hangar-node-agent"]
    assert '"10.19.1"' in manifest and "argocd" not in text + bump["body"] and "kube-vip" not in text
    assert moved(track.take("hangar, argocd")[0]) == [
        "argocd", "hangar", "hangar-headlamp-plugin", "hangar-node-agent"]
    # an old one that nobody asks the age of is taken too
    assert moved(track.take("argocd")[0]) == ["argocd"]


def test_without_the_input_it_is_as_before(track):
    track.release("kalik1/hangar", "v0.3.1", YOUNG)
    track.argocd("10.20.12", "v3.6.6", OLD)
    track.cilium("1.21.0", OLD)
    said = track.decide()
    assert said[0]["title"] == "chore(pins): argocd 10.20.12"
    assert set(said[0]) == {"title", "body", "moves", "red"}
    assert "hangar v0.3.0 → v0.3.1, not yet: younger than 7 days" in said[0]["body"]
    for text in (said[0]["body"], said[3]):
        assert "person" not in text.replace("waits for a human", "")
    # what the planner prints for everybody has nothing new in it
    [group] = track.bump()["inLine"]
    assert "age" not in group["updates"][0] and "versions" not in group["updates"][0]
    # and the option alone changes nothing
    assert run("cluster-bump", "decide", "--today", TODAY, "--facts", track.path, "--repo", track.repo,
               "--output", track.path / "output", "--run-url", "https://github.com/gpillon/k4all/actions/runs/1"
               ).stdout == said[3]


def test_nothing_newer_is_said_and_is_not_red(track):
    bump, manifest, red, text = track.take("hangar")
    assert (bump["title"], manifest, red) == (None, None, [])
    assert refused(text) == ["hangar: nothing is newer than v0.3.0, which main has"]
    track.argocd("10.20.12", "v3.6.6", YOUNG)
    bump = track.take("hangar, argocd")[0]
    assert moved(bump) == ["argocd"]
    assert "- hangar: nothing is newer than v0.3.0, which main has" in bump["body"]


def test_the_line_of_a_pin_still_counts(track):
    track.cilium("1.21.0", YOUNG)
    track.release("kube-vip/kube-vip", "v1.3.2", YOUNG)
    track.release("kalik1/hangar", "v0.3.1-rc.1", YOUNG, prerelease=True)
    bump, manifest, red, text = track.take("cilium, kube-vip, hangar")
    assert (bump["title"], manifest, red) == (None, None, [])
    cilium, vip, hangar = sorted(refused(text), key=lambda line: ["c", "k", "h"].index(line[0]))
    assert cilium.startswith("cilium 1.20.5 → 1.21.0, out of line: component minor")
    assert vip.startswith("kube-vip v1.3.1 → v1.3.2, out of line: the policy leaves every update to a human")
    assert hangar == "hangar: nothing is newer than v0.3.0, which main has"


def test_a_group_moves_whole_or_not_at_all(track):
    track.cilium("1.20.6", YOUNG)
    track.release("cilium/cilium-cli", "v0.20.4", YOUNG)
    for together in (YOUNG, OLD):
        track.sources["github:cilium/cilium-cli"]["versions"][-1]["date"] = together + "T12:00:00Z"
        bump, manifest, red, text = track.take("cilium")
        assert (bump["title"], manifest, red) == (None, None, [])
        assert refused(text) == ["cilium 1.20.5 → 1.20.6: it moves only together with cilium-cli, so "
                                 "`take_now` has to name that too"]
    assert moved(track.take("cilium, cilium-cli")[0]) == ["cilium", "cilium-cli"]


def test_who_cannot_move_with_it_is_not_to_be_named(track):
    track.cilium("1.20.6", YOUNG)
    track.release("cilium/cilium-cli", "v0.21.0", OLD)      # out of its line
    [line] = refused(track.take("cilium")[3])
    assert line == "cilium 1.20.5 → 1.20.6, not yet: moves with cilium-cli"


# --- the holds ----------------------------------------------------------------------------------
def test_a_component_on_hold_is_not_taken_and_the_run_says_which_hold(track):
    track.release("kalik1/hangar", "v0.3.1", YOUNG)
    track.release("kalik1/hangar", "v0.3.2", YOUNG)
    track.hold("hangar", "0.3.1", "2027-02-01")
    bump, manifest, red, text = track.take("hangar")
    assert (bump["title"], manifest, red) == (None, None, [])
    assert refused(text) == ["hangar v0.3.0 → v0.3.2, on hold until 2027-02-01: `%s` has the hold of "
                             "hangar 0.3.1 (`a reason @x`)" % HOLDS]
    # the run of the clock does not ask for holds of what is in line
    track.sources["github:kalik1/hangar"]["versions"][-1]["date"] = OLD + "T12:00:00Z"
    assert track.decide()[0]["title"] == "chore(pins): hangar v0.3.2"
    # one that ended, and one of another line
    for version, expires in (("0.3.1", TODAY), ("0.4.0", "2027-02-01")):
        track.hold("hangar", version, expires)
        assert track.take("hangar")[0]["title"].startswith("chore(pins): hangar v0.3.2")


def test_a_hold_keeps_the_group_together(track):
    track.cilium("1.20.6", YOUNG)
    track.release("cilium/cilium-cli", "v0.20.4", YOUNG)
    track.hold("cilium", "1.20.6", "2027-02-01")
    bump, _, _, text = track.take("cilium, cilium-cli")
    assert bump["moves"] == [] and len(refused(text)) == 2
    assert "cilium-cli v0.20.3 → v0.20.4, not yet: moves with cilium, which is on hold" in text


def test_without_the_holds_nothing_is_taken(track):
    track.release("kalik1/hangar", "v0.3.1", YOUNG)
    track.decide()
    (track.repo / HOLDS).write_text("holds: [{}]")
    bump, manifest, [why], _ = track.take("hangar", only=True)
    assert bump is None and manifest is None and "could not make the bump" in why


# --- what is red -------------------------------------------------------------------------------
def test_a_wrong_name_is_red_before_anything_is_written(track):
    track.release("kalik1/hangar", "v0.3.1", OLD)
    track.decide()
    for text in ("hangar, hangr", "hangar; id"):
        bump, manifest, red, _ = track.take(text, only=True)
        assert bump is None and manifest is None and len(red) == 1 and "`take_now`" in red[0]
    # and it is the first thing that the run asks: no step before it writes or fetches
    steps = WORKFLOW["jobs"]["bump"]["steps"]
    [at] = [i for i, step in enumerate(steps) if "cluster-bump names" in step.get("run", "")]
    assert [step.get("uses", "").partition("@")[0] for step in steps[:at]] == ["actions/checkout"]
    assert steps[at]["if"] == "${{ inputs.take_now }}" and "continue-on-error" not in steps[at]


def test_what_a_human_has_to_do_is_red(track):
    track.policy("hangar", byHand="a line in a test")
    track.release("kalik1/hangar", "v0.3.1", YOUNG)
    bump, _, red, _ = track.take("hangar")
    assert bump["moves"] == []
    assert red == ["hangar v0.3.0 → v0.3.1 is left to a human: a line in a test"]
    # of one that nobody named it is the matter of the next Monday
    track.argocd("10.20.12", "v3.6.6", YOUNG)
    assert track.take("argocd")[2] == []


def test_a_chart_that_needs_a_human_is_red(track):
    track.argocd("10.20.12", "v3.6.6", YOUNG)
    assert moved(track.take("argocd")[0]) == ["argocd"]
    (track.path / "charts" / "argocd-old-10.19.1" / "manifests.yaml").write_text(CRD)
    bump, manifest, [why], _ = track.take("argocd")
    assert bump["moves"] == [] and manifest is None and "apps.example.org" in why


def test_what_cannot_be_checked_is_red_for_the_named_ones_alone(track):
    track.argocd("10.20.12", "v3.6.6", YOUNG)
    track.sources["github:kalik1/hangar"] = {"versions": [], "error": "HTTP 500"}
    assert track.take("argocd")[2] == []
    bump, _, [why], _ = track.take("argocd, hangar")
    assert moved(bump) == ["argocd"] and why.startswith("could not check the updates of hangar: ")
    assert "Could not be checked, so not here either: hangar." in bump["body"]


def test_a_version_without_a_date_or_a_release_is_still_an_error(track):
    # the age does not count, and that the version is really there does
    track.add("oci:quay.io/cilium/charts/cilium", "1.20.6", YOUNG)
    bump, _, red, _ = track.take("cilium")
    assert bump["moves"] == [] and red and "cilium" in red[0]


# --- beside the pull request of the track -----------------------------------------------------------
def test_the_track_leaves_out_what_an_open_request_has(track):
    track.release("kalik1/hangar", "v0.3.1", OLD)
    track.argocd("10.20.12", "v3.6.6", OLD)
    track.open(*HANGAR)
    bump, manifest, red, text = track.decide()
    assert red == [] and moved(bump) == ["argocd"] and '"v0.3.0"' in manifest
    line = "hangar v0.3.0 → v0.3.1, not here: #7 has it, because a person asked for it"
    assert "- " + line in bump["body"] and "Does not move: " + line in text
    assert "closing" not in bump
    # an even newer one is still of that pull request
    track.release("kalik1/hangar", "v0.3.2", OLD)
    assert moved(track.decide()[0]) == ["argocd"]


def test_a_group_stays_together_there_too(track):
    track.cilium("1.20.6", OLD)
    track.release("cilium/cilium-cli", "v0.20.4", OLD)
    track.open(('version: "1.20.5"', 'version: "1.20.6"'))
    bump, _, _, text = track.decide()
    assert bump["moves"] == []
    assert "cilium-cli v0.20.3 → v0.20.4, not here: #7 has what it moves with" in text


def test_a_request_that_main_went_past_keeps_nothing_back(track):
    track.open()                                    # main has those versions since
    track.edit(MANIFEST, '"v0.3.0"', '"v0.3.1"')
    track.edit(MANIFEST, "plugin:0.3.0", "plugin:0.3.1")
    track.release("kalik1/hangar", "v0.3.1", OLD)
    track.release("kalik1/hangar", "v0.3.2", OLD)
    assert track.decide()[0]["title"] == "chore(pins): hangar v0.3.2"


def test_an_older_branch_without_a_component_of_main_is_read(track):
    # main took a component in, or an image, after that branch was made
    track.release("kalik1/hangar", "v0.3.1", OLD)
    track.argocd("10.20.12", "v3.6.6", OLD)
    track.open(('version: "10.19.1"', 'version: "10.20.12"'), ("hangar-headlamp-plugin:0.3.0", "gone:1"),
               ("hangar-node-agent:", "gone:"))
    bump, _, red, _ = track.decide()
    assert red == [] and moved(bump) == ["hangar", "hangar-headlamp-plugin", "hangar-node-agent"]


def test_what_somebody_else_opened_from_that_branch_keeps_nothing_back(track):
    track.release("kalik1/hangar", "v0.3.1", OLD)
    track.open(*HANGAR, author="somebody")
    assert track.decide()[0]["title"] == "chore(pins): hangar v0.3.1"


@pytest.mark.parametrize("break_it", [
    lambda path: (path / "take-now.json").unlink(), lambda path: (path / "take-now.json").write_text("{"),
    lambda path: (path / "take-now.json").write_text("[{}]"),
    lambda path: (path / "take-now" / "7.yaml").unlink(),
    lambda path: (path / "take-now" / "7.yaml").write_text("spec: 1\n")])
def test_when_nobody_knows_what_is_open_nothing_is_written(track, break_it):
    track.release("kalik1/hangar", "v0.3.1", OLD)
    track.open(*HANGAR)
    break_it(track.path)
    for text in ("", "hangar"):
        bump, manifest, [why], _ = track.take(text)
        assert bump is None and manifest is None and "could not make the bump" in why


def test_when_the_request_has_all_of_it_the_old_pull_request_says_where_it_went(track, tmp_path):
    track.release("kalik1/hangar", "v0.3.1", OLD)
    track.open(*HANGAR)
    bump = track.decide()[0]
    assert bump["title"] is None and "#7, which a person asked for" in bump["closing"]


def test_a_second_request_does_not_forget_the_first(track):
    track.release("kalik1/hangar", "v0.3.1", YOUNG)
    track.argocd("10.20.12", "v3.6.6", YOUNG)
    track.open(*HANGAR)
    bump, manifest, red, _ = track.take("argocd")
    assert bump is None and manifest is None
    assert red == ["#7 is open and has hangar, which a person asked for before: name that in `take_now` "
                   "too, or close #7 first"]
    assert moved(track.take("argocd, hangar")[0])[0] == "argocd"


# --- its own branch ------------------------------------------------------------------------------
@pytest.fixture
def github(tmp_path):
    return GitHub(tmp_path)


def shown(github):
    return [(pull["number"], pull["ref"], pull["state"], pull["title"]) for pull in github.pulls()]


def test_the_two_pull_requests_live_beside_each_other(github):
    assert github.run(1, title="the track")[1] == []
    track = github.at("bot/cluster-track")
    proc, red = github.run(2, title="a person's", take_now="metallb")
    assert (proc.returncode, red) == (0, []), proc.stderr
    both = [(300, "bot/cluster-track", "open", "the track"), (301, "bot/take-now", "open", "a person's")]
    assert shown(github) == both and github.at("bot/cluster-track") == track
    # a run without the input neither updates nor closes it
    asked = github.at("bot/take-now")
    github.run(1, title="the track again")
    github.run(0)
    assert shown(github) == [(300, "bot/cluster-track", "closed", "the track again"), both[1]]
    assert github.at("bot/take-now") == asked
    # nor one that was asked for and has nothing to move
    proc, red = github.run(0, take_now="metallb")
    assert (proc.returncode, red) == (0, []) and "#301 stays as it is" in proc.stdout
    assert shown(github)[1] == both[1] and github.at("bot/take-now") == asked
    # only the same request updates it
    github.run(3, title="newer", take_now="metallb")
    assert shown(github)[1] == (301, "bot/take-now", "open", "newer") and github.at("bot/take-now") != asked


def test_the_work_of_a_person_on_it_is_never_dropped(github):
    github.run(1, take_now="metallb")
    github.persons_commit("bot/take-now")
    there = github.at("bot/take-now")
    proc, [why] = github.run(2, take_now="metallb")
    assert proc.returncode == 1 and "#300" in why and github.at("bot/take-now") == there


def test_a_pin_that_nobody_named_is_never_pushed(github):
    proc, [why] = github.run(1, take_now="hangar")
    assert proc.returncode == 1 and "metallb.version is no pin that the cluster track moves" in why
    assert github.pulls() == [] and github.branches() == []


def test_the_facts_of_an_open_request(github, tmp_path):
    github.run(1, title="the track")
    github.run(2, take_now="metallb")
    checkout, facts = tmp_path / "checkout", tmp_path / "facts"
    (checkout / "bootc/upgrade").mkdir(parents=True, exist_ok=True)
    for name in ("bot-lib.sh", "take-now-facts.sh"):
        (checkout / "bootc/upgrade" / name).write_text(
            open(os.path.join(UPGRADE, name), encoding="utf-8").read())
    facts.mkdir()
    subprocess.run(["bash", checkout / "bootc/upgrade/take-now-facts.sh", facts], env=github.env, check=True,
                   capture_output=True, text=True)
    [found] = json.loads((facts / "take-now.json").read_text())
    assert (found["number"], found["branch"], found["author"]) == (301, "bot/take-now", BOT)
    assert (facts / "take-now" / "301.yaml").read_text() == github.bumped(2)[1]
    # without an answer there is no list, and the planner says that
    (github.path / "bin" / "gh").write_text("#!/bin/bash\nexit 1\n")
    (facts / "take-now.json").unlink()
    assert subprocess.run(["bash", checkout / "bootc/upgrade/take-now-facts.sh", facts], env=github.env,
                          check=False, capture_output=True).returncode != 0
    assert not (facts / "take-now.json").exists()


# --- a person merges it --------------------------------------------------------------------------
class Request(Pull):
    """That pull request as the job bot-owned finds it: Hangar is 2 days old, and all is green."""

    def __init__(self, path):
        super().__init__(path)
        self.sources["github:kalik1/hangar"]["versions"][-1]["date"] = YOUNG + "T12:00:00Z"
        self.pull["headRef"] = "bot/take-now"
        self.head = self.bumped(argocd=False)

    def ask(self, text="hangar"):
        return self.command("judge", "--now", TODAY + "T10:00:00Z", "--written", HEAD, "--take-now", text)


@pytest.fixture
def request_(tmp_path):
    return Request(tmp_path)


def test_the_bot_never_merges_it_and_says_why(request_):
    decision, red, text = request_.ask()
    assert (decision["owned"], decision["merge"], red) == (True, False, [])
    for words in ("#300 waits for a person: a person asked for hangar without the wait of 7 days.",
                  "the release bot never merges this, whatever `autoMerge` says"):
        assert words in text
    # nor when somebody tells the job with the key that it may
    decision, red, _ = request_.confirm()
    assert decision["merge"] is False and "its branch is `bot/take-now`, not the bot's" in red[0]


def test_what_has_to_be_repaired_first_is_red(request_):
    request_.checks[-1] = request_.check(3, "kind-e2e", "failure")
    decision, [why], _ = request_.ask()
    assert decision["merge"] is False and why == "#300: the required check kind-e2e is red (failure)"


@pytest.mark.parametrize("change, said", [
    (lambda pull: setattr(pull, "head", pull.bumped()), "of the release manifest"),     # argocd too
    (lambda pull: setattr(pull, "fragment", "class: node\n"), "change fragment"),
    (lambda pull: pull.pull.update(headRef="bot/cluster-track"), "its branch is `bot/cluster-track`")])
def test_what_the_bot_did_not_write_is_said(request_, change, said):
    change(request_)
    decision, _, text = request_.ask()
    assert (decision["owned"], decision["merge"]) == (False, False) and said in text


# --- no release without it -------------------------------------------------------------------------
@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


def test_no_cluster_patch_is_cut_while_one_is_open(world):
    assert world.plan()[0]["action"] == "write"
    world.pull(head="bot/take-now", author=BOT)
    decision, text, red = world.plan()
    assert (decision["action"], decision["go"], red) == ("wait", "", [])
    assert ("Waits: #500 has versions that a person asked for, and a release now would come without "
            "them: merge it, or close it") in text
    assert world.in_flight()[0] == 3
    # the page says it in the words that it has for it
    from release_planner.status import WAITS
    from release_planner import status_texts
    [why] = [each["why"] for each in decision["waits"]]
    [kind] = [kind for kind, words in WAITS if re.match(words, why)]
    with open(status_texts.__file__, encoding="utf-8") as fh:
        assert kind == "asked-for" and '"%s": "A component update that is not approved yet."' % kind in fh.read()


def test_one_that_somebody_forgot_is_red(world):
    world.pull(head="bot/take-now.2", author=BOT, created="2026-12-20T00:00:00Z")
    decision, _, [why] = world.plan()
    assert decision["action"] != "write" and why.startswith("#500 has versions that a person asked for")


@pytest.mark.parametrize("options", [
    {"author": "somebody"}, {"author": BOT, "same": False}, {"author": BOT, "head": "bot/take-nowx"}])
def test_what_only_looks_like_it_holds_nothing(world, options):
    world.pull(**dict({"head": "bot/take-now"}, **options))
    assert world.plan()[0]["action"] == "write"


def test_a_release_that_began_gets_its_tag(world):
    version = world.merged()
    world.pull(head="bot/take-now", author=BOT)
    decision, _, red = world.plan()
    assert red == [] and decision["version"] == version and decision["action"] == "tag"


def test_an_old_release_pull_request_is_closed_with_a_reason_that_is_true():
    from release_planner import cut
    assert "an update that a person asked for, goes first" in cut.closing("x")


# --- the workflow -----------------------------------------------------------------------------------
def started(take_now=None, dry=False, event="workflow_dispatch"):
    return {"github__ref": "refs/heads/main", "github__event_name": event, "inputs__take_now": take_now,
            "inputs__dry_run": None if event == "schedule" else dry}


@pytest.mark.parametrize("given, name, group", [
    (started(event="schedule"), "Cluster track", "cluster-track"),
    (started(""), "Cluster track", "cluster-track"),
    (started("", dry=True), "Cluster track, dry run", "cluster-track-dry-run"),
    (started("hangar, cellar"), "Cluster track, a person asked for hangar, cellar", "cluster-track-take-now"),
    (started("hangar", dry=True), "Cluster track, a person asked for hangar, dry run", "cluster-track-dry-run")])
def test_the_name_of_the_run_says_it_and_no_run_cancels_another(given, name, group):
    assert evaluate(WORKFLOW["run-name"], **given) == name
    assert evaluate(WORKFLOW["concurrency"]["group"], **given) == group


def test_the_input_is_empty_by_default_and_reaches_the_scripts_through_env_alone():
    given = WORKFLOW.get("on", WORKFLOW.get(True))["workflow_dispatch"]["inputs"]["take_now"]
    assert (given["type"], given["default"]) == ("string", "") and given.get("required") is not True
    assert WORKFLOW["env"]["TAKE_NOW"] == "${{ inputs.take_now }}"
    for job in WORKFLOW["jobs"].values():
        for step in job["steps"]:
            assert "${{" not in step.get("run", "") or "take_now" not in step["run"]
            assert "TAKE_NOW" not in step.get("run", "").replace('"$TAKE_NOW"', "")


def test_it_starts_no_job_that_merges_or_cuts():
    for name, job in WORKFLOW["jobs"].items():
        if name in ("merge", "release", "report"):
            assert "&& !inputs.take_now &&" in job["if"], name
        elif name in ("bump", "pull-request", "bot-owned"):
            assert "take_now" not in job.get("if", ""), name


@pytest.mark.parametrize("name", ["status-facts.sh", "watch-facts/last-runs.sh"])
def test_such_a_run_is_not_the_one_of_the_week(name):
    with open(os.path.join(UPGRADE, name), encoding="utf-8") as fh:
        [start] = re.findall(r'startswith\("([^"]+)"\) \| not', fh.read())
    title = evaluate(WORKFLOW["run-name"], **started("hangar"))
    assert title.startswith(start) and not evaluate(WORKFLOW["run-name"], **started("")).startswith(start)


# --- whole runs --------------------------------------------------------------------------------------
@pytest.fixture
def cutting(tmp_path):
    return Cutting(tmp_path)


ASKED = {"event": "workflow_dispatch", "dry_run": False, "take_now": "metallb"}


def test_the_bot_opens_it_and_a_person_has_the_release_afterwards(cutting):
    """Both switches are on, and something else is ready to ship."""
    cutting.ship()
    track = cutting.cut(**ASKED)
    assert results(track, "pull-request", "bot-owned") == ["success"] * 2, log(track)
    assert results(track, "merge", "release", "release-pull-request", "release-owned", "cut", "report") == [
        "skipped"] * 6
    [mine] = cutting.of("bot/take-now")
    assert mine["state"] == "open" and cutting.merges() == [] and cutting.saved("comments") == []
    assert "never merges this, whatever `autoMerge` says" in track.jobs["bot-owned"]["log"]
    # the next Monday: no release without it, and it stays as it is
    there = cutting.at("bot/take-now")
    track = cutting.cut(patch=0)
    assert "#%d has versions that a person asked for" % mine["number"] in track.jobs["release"]["log"], log(track)
    assert cutting.tags() == [] and cutting.of("bot/release") == []
    assert cutting.at("bot/take-now") == there and cutting.of("bot/take-now")[0]["state"] == "open"
    # a person merges it, and starts the track: one release has both
    cutting.env["GH_TOKEN"] = "app-token"
    body = cutting.path / "body"
    body.write_text("x")
    subprocess.run(["gh", "pr", "merge", str(mine["number"]), "--merge", "--match-head-commit", there,
                    "--subject", "x", "--body-file", body], env=cutting.env, check=True)
    track = cutting.cut(patch=1, event="workflow_dispatch", dry_run=False)
    assert cutting.tags() == [cutting.next], log(track)
    notes = cutting.show("docs/release-notes/%s.md" % cutting.next, cutting.next)
    assert "| metallb |" in notes and "| metrics-server |" in notes


def test_a_dry_run_of_it_writes_nothing_and_says_all(cutting):
    was = everything(cutting)
    track = cutting.cut(**dict(ASKED, dry_run=True))
    assert everything(cutting) == was, log(track)
    assert all(job["result"] == "skipped" for name, job in track.jobs.items() if name != "bump")
    said = track.jobs["bump"]["log"]
    for text in ("This is a dry run", "the release bot opens a pull request with this bump",
                 "leaves the merge to a person, whatever `autoMerge` says",
                 AGAIN + ' -f take_now="metallb"'):
        assert text in said


def test_the_run_of_the_clock_has_no_such_names(cutting):
    track = cutting.cut()
    assert [pull["ref"] for pull in cutting.pulls()] == ["bot/cluster-track", "bot/release"], log(track)
    assert cutting.tags() == [cutting.next]


def test_the_branch_is_none_of_the_others():
    assert not any(other.startswith(take_now.BRANCH) or take_now.BRANCH.startswith(other) for other in (
        bot_owned.BRANCH, "bot/release", "bot/node-track", "bot/minor-release", "bot/answers", "bot/update/"))
