"""The node track merges its pull request and tags the merge (#263): release-planner.py node-track
judge, confirm, gone and tag, and whole runs of node-track.yaml with the real scripts on the fake
GitHub. What is in the pull request is in test_release_planner_node_track.py."""

import json
import re
import shutil

import pytest
import yaml

import test_release_planner_bot_owned
from release_planner import bumps, cut, entry, fragments, node_track
from release_planner.policy import MANIFEST, POLICY, load_node_patches, load_node_track
from test_cluster_track_cut import happens_at, log
from test_lab_workflow import WORKFLOWS
from test_release_planner_bot_owned import Run
from test_release_planner_candidates import RELEASES
from test_release_planner_classify import BOT, change
from test_release_planner_cut import HEAD, LATER, MERGE, NOW, SHA, Judged, digest
from test_release_planner_node_track import CONTAINERFILE, HOLDS, HOST, NOTES, Node, Writing

OWN = fragments.path_of(300)
BUILD = "https://github.com/gpillon/k4all/actions/runs/88"
TESTS = ["vm-test / test graph", "vm-test / fresh", "vm-test / hop from v2.8.0", "build-iso (amd64, attended)"]


def switched(text, value):
    return re.sub("(?m)^nodeTrack: .*$", "nodeTrack: " + value, text)


class Owned(Judged, Node):
    """main with nothing in the way, and the bot's pull request with a node patch: green, built and
    tested in VMs. The switch is `node-patch`. No job here has the packages of the images."""

    def __init__(self, path):
        super().__init__(path)
        self.files[POLICY] = switched(self.files[POLICY], "node-patch")
        gone = fragments.path_of(440)
        self.merge[OWN] = node_track.FRAGMENT
        self.raw += [(":100644 100644 %s %s M" % (SHA, HEAD), CONTAINERFILE),
                     (":100644 000000 %s %s D" % (SHA, "0" * 40), gone),
                     (":000000 100644 %s %s A" % ("0" * 40, HEAD), OWN)]
        self.doc["pull"]["headRef"] = "bot/node-track"
        self.doc["build"] = [self.build()]
        self.missing.add("packages.json")
        (self.facts / "packages.json").unlink()

    def write(self):
        super().write()
        if hasattr(self, "doc") and self.doc["pull"]:
            self.json("pull/main/" + POLICY, self.switch or self.files[POLICY])

    switch = None       # the policy of main, when somebody changed it after the checkout

    @staticmethod
    def build(status="completed", conclusion="success", jobs=TESTS):
        return {"id": 88, "status": status, "conclusion": conclusion, "url": BUILD,
                "jobs": [{"name": name, "conclusion": "success"} for name in jobs]
                + [{"name": "release", "conclusion": "skipped"}]}

    def run(self, command, *args, **kwargs):
        return super().run(command.replace("cut ", "node-track "), *args, **kwargs)


@pytest.fixture
def owned(tmp_path):
    return Owned(tmp_path)


def refuses(owned, why):
    """Neither the job without the key nor the one with it lets the bot merge; the words of both."""
    decision, red, said = owned.judge()
    assert decision["merge"] is False and why in said, said
    # the job before was taken over, and says yes
    decision, more, said = owned.confirm(merge=True, version="v2.8.2", notes=digest(owned.merge[NOTES]))
    assert decision["merge"] is False and why in said, said
    return red, more


# --- the switch ----------------------------------------------------------------------------------------
@pytest.mark.parametrize("value, opens, merges", [
    ("report-only", False, False), ("pull-request", True, False), ("node-patch", True, True)])
def test_the_switch_has_three_values(owned, value, opens, merges):
    path = owned.path / "policy.yaml"
    path.write_text(switched(owned.files[POLICY], value))
    assert (load_node_track(path), load_node_patches(path)) == (opens, merges)
    owned.files[POLICY] = path.read_text()
    owned.missing.clear()
    decision, said, red = owned.plan()
    assert red == [] and (decision["go"], decision["merges"]) == ("write" if opens else "", merges)
    assert ("merges the pull request and tags the merge" in said) is merges
    assert ("**The bot merges this itself**" in decision["body"]) is merges
    assert ("**A person merges this**" in decision["body"]) is not merges


@pytest.mark.parametrize("value", ["pull-request", "report-only"])
def test_without_the_third_value_nothing_is_merged_and_that_is_not_red(owned, value):
    owned.files[POLICY] = switched(owned.files[POLICY], value)
    assert refuses(owned, "`nodeTrack`") == ([], [])


def test_the_switch_of_the_merge_is_the_one_of_main_now(owned):
    owned.judge()
    owned.switch = switched(owned.files[POLICY], "pull-request")
    decision, red, said = owned.confirm()
    assert (decision["merge"], decision["comment"], red) == (False, None, []) and "`nodeTrack`" in said


def test_the_dry_run_shows_the_version_the_entry_and_the_notes(owned):
    owned.missing.clear()
    decision, said, red = owned.plan(dry=True)
    assert red == [] and (decision["action"], decision["go"]) == ("write", "")
    for text in ("this is a dry run", "tags the merge", "The next node patch: v2.8.2", "- version: v2.8.2",
                 "minFrom: v2.8.0", "> v2.8.2 is a node patch", "| Kubernetes |", "| CRI-O |", "| Fedora |"):
        assert text in said


# --- the merge -------------------------------------------------------------------------------------------
@pytest.mark.parametrize("branch", ["bot/node-track", "bot/node-track.2"])
def test_the_pull_request_of_a_node_patch_is_merged(owned, branch):
    owned.doc["pull"]["headRef"] = branch
    decision, red, _ = owned.judge()
    assert red == [] and decision["merge"] is True
    assert (decision["number"], decision["head"], decision["version"], decision["notes"]) == (
        300, HEAD, "v2.8.2", digest(owned.merge[NOTES]))
    decision, red, _ = owned.confirm()
    assert red == [] and decision["merge"] is True and decision["head"] == HEAD
    assert decision["subject"] == "Merge pull request #300 from gpillon/" + branch
    # what was tested is said for ever
    assert "v2.8.2" in decision["message"] and "Build: " + BUILD in decision["message"]


@pytest.mark.parametrize("builds, why", [
    ([], "did not start"),
    ([Owned.build("in_progress", None)], "did not end in time"),
    ([Owned.build("completed", "failure")], "is red (failure)"),
    ([Owned.build("completed", "cancelled"), Owned.build()], "is red (cancelled)"),     # the newest counts
    ([Owned.build(jobs=[])], "did not test a fresh install in a VM"),       # without the ISOs it is green
    ([Owned.build(jobs=TESTS[:2])], "did not test a hop in a VM"),
    ([Owned.build(jobs=TESTS[2:])], "did not test a fresh install in a VM"),
    (None, "could not check")])
def test_without_a_green_build_and_its_vm_tests_nothing_is_merged(owned, builds, why):
    owned.doc["build"] = builds
    if builds is None:
        del owned.doc["build"]
    red, more = refuses(owned, why)
    assert red and more


def ships(owned, number=441, early=False):
    owned.changes.append(change(number, HOST, fragments.path_of(number)))
    owned.fragment(number, "node", early)


def another_pin(owned):
    owned.files[MANIFEST] += "# moved\n"
    owned.files[MANIFEST] = re.sub(r'(?m)^(    metallb:\n(?:.*\n)*?      version: ")[^"]+', r"\g<1>v0.99.9",
                                   owned.files[MANIFEST], count=1)
    owned.changes.append(change(443, MANIFEST, author=BOT))


@pytest.mark.parametrize("moves", [
    lambda o: ships(o),
    lambda o: o.early.update({"v2.8.1": True}) or o.files.update({RELEASES: o.files[RELEASES]}) or ships(o, early=True),
    lambda o: o.files.update({CONTAINERFILE: o.files[CONTAINERFILE] + "# x\n"}),
    lambda o: setattr(o, "same", True)])        # it needs no sync then
def test_when_main_moved_in_a_way_that_counts_nothing_is_merged(owned, moves):
    moves(owned)
    red, more = refuses(owned, "is not what the bot writes today")
    assert red and more


def test_what_ships_nothing_and_a_newer_image_of_main_do_not_stop_it(owned):
    owned.changes.append(change(442, "docs/x.md"))
    owned.files["docs/x.md"] = "x"
    assert owned.judge()[0]["merge"] is True and owned.confirm()[0]["merge"] is True


@pytest.mark.parametrize("path, old, new", [
    (NOTES, "| bash | 5.3-1.fc45 | 5.3-2.fc45 |", "| bash | [read this](https://x) | 5.3-2.fc45 |"),
    (NOTES, "| CRI-O | 1.36.2-1.fc45 |", "| CRI-O | 1.36.2-1.fc45, see x |"),
    # only the characters of a name and a version, and GitHub makes a link of it
    (NOTES, "| bash | 5.3-1.fc45 |", "| www.example.org | 5.3-1.fc45 |"),
    (NOTES, "| bash | 5.3-1.fc45 |", "| bash | GH-1 |"),
    (NOTES, "</details>\n", "</details>\n\nAnd more.\n"),
    (NOTES, "is a node patch", "is a good node patch"),
    (RELEASES, "minFrom: v2.8.0\n    kubernetes: \"1.36.9\"", "minFrom: v2.7.0\n    kubernetes: \"1.36.9\""),
    (CONTAINERFILE, "KUBERNETES_VERSION=1.36.9", "KUBERNETES_VERSION=1.36.8"),
    (OWN, "preReboot: false", "preReboot: true")])
def test_what_the_bot_would_not_write_is_not_merged(owned, path, old, new):
    assert owned.merge[path].count(old) >= 1, owned.merge[path]
    owned.merge[path] = owned.merge[path].replace(old, new)
    red, more = refuses(owned, "")
    assert red and more


def test_a_fragment_that_stays_or_another_file_is_not_merged(owned):
    raw = list(owned.raw)
    owned.raw = [each for each in raw if each[1] != fragments.path_of(440)]
    assert refuses(owned, "changes/440.yaml` is not what the bot writes today")[0]
    owned.raw = raw + [(":100644 100644 %s %s M" % (SHA, HEAD), "bootc/upgrade/cut-release.sh")]
    assert refuses(owned, "cut-release.sh` changes too")[0]


THEIRS = {
    "a rehearsal": lambda o: o.tag("v2.9.0-rc.1", NOW),
    "a draft": lambda o: o.releases.update({"v2.8.3": (True, False)}),
    "a release branch": lambda o: o.branches.append("release/v2.8.2"),
    "a person's pull request": lambda o: o.pull(releases=o.merge[RELEASES]),
    # the other track has the same number
    "the cluster track's pull request": lambda o: o.pull(301, "bot/release", BOT, releases=o.merge[RELEASES]),
    "that version": lambda o: o.tag("v2.8.2", NOW, published=True),
    "a red main": lambda o: o.builds.append(("failure", "2027-01-04T05:00:00Z")),
}


@pytest.mark.parametrize("name", THEIRS)
def test_somebody_elses_release_goes_first(owned, name):
    THEIRS[name](owned)
    red, more = refuses(owned, "waits: ")
    assert red == more == []        # nobody has to act: the next run looks again


def test_on_the_last_monday_what_waits_is_red(owned):
    THEIRS["a rehearsal"](owned)
    late = "2027-01-25T07:00:00Z"
    owned.builds = [("success", "2027-01-25T03:00:00Z")]
    owned.tags["v2.9.0-rc.1"] = "2027-01-24T00:00:00Z"
    assert owned.step("judge", "--written", HEAD, "--event", "workflow_dispatch", now=late)[1] == []
    [red] = owned.step("judge", "--written", HEAD, "--event", "schedule", now=late)[1]
    assert "v2.9.0-rc.1" in red and node_track.START in red


@pytest.mark.parametrize("stop", [
    lambda o: o.doc.update(labels=["hold"]), lambda o: o.doc["pull"].update(draft=True)])
def test_a_person_stops_it_and_that_is_not_red(owned, stop):
    stop(owned)
    assert refuses(owned, "Somebody stopped #300") == ([], [])


def test_a_new_attempt_and_an_old_verdict_merge_nothing(owned):
    owned.judge()
    for options in ({"attempt": 2}, {"now": "2027-01-04T09:30:00Z"}):
        decision, red, _ = owned.confirm(**options)
        assert decision["merge"] is False and node_track.START in red[0]


def test_a_push_that_the_run_did_not_make_is_not_merged(owned):
    decision, red, _ = owned.judge(written="c" * 40)
    assert decision["merge"] is False and "not one that this run made" in red[0]


# --- the tag ---------------------------------------------------------------------------------------------
class Tagging(Owned):
    """Right after the merge. The checkout is main before it; now: files of main as it is."""

    def __init__(self, path):
        super().__init__(path)
        self.told = self.judge()[0]
        self.found = {"commit": MERGE, "onMain": True, "follows": True}
        self.now = {POLICY: self.files[POLICY], RELEASES: self.merge[RELEASES], NOTES: self.merge[NOTES]}
        self.charts = False
        del self.doc["build"], self.doc["checks"]       # nobody asks for them any more
        self.missing.add("node-upstream.json")
        (self.facts / "node-upstream.json").unlink()

    def write(self):
        super().write()
        if hasattr(self, "now"):
            self.json("the-merge.json", self.found)
            shutil.rmtree(self.facts / "now", ignore_errors=True)
            for path, text in self.now.items():
                self.json("now/" + path, text)

    def tagged(self, attempt=1, now=LATER):
        """(the decision, the red reasons)"""
        told = self.path / "told.json"
        told.write_text(json.dumps(self.told))
        decision, red, _ = self.step("tag", "--told", told, "--commit", MERGE, "--attempt", attempt, now=now)
        return decision, red


@pytest.fixture
def tagging(tmp_path):
    return Tagging(tmp_path)


def test_the_merge_is_tagged(tagging):
    decision, red = tagging.tagged()
    assert red == [] and (decision["tag"], decision["version"], decision["commit"]) == (True, "v2.8.2", MERGE)
    assert decision["message"].startswith("K4All v2.8.2\n") and "node track" in decision["message"]


def with_text(tagging, path, old, new):
    assert old in tagging.now[path]
    tagging.now[path] = tagging.now[path].replace(old, new)


def with_a_link(tagging):
    """A person merged it like this, so main has it and the job before read it there."""
    text = tagging.merge[NOTES].replace("| bash | 5.3-1.fc45 |", "| www.example.org | 5.3-1.fc45 |")
    tagging.merge[NOTES] = tagging.now[NOTES] = text
    tagging.told["notes"] = digest(text)


def without_the_entry(tagging):
    tagging.now[RELEASES] = tagging.files[RELEASES]


@pytest.mark.parametrize("change_it, why", [
    # somebody merged one in the second before the merge
    (ships, "the merge is not what the bot makes of main before it"),
    (lambda t: setattr(t, "same", True), "releases.yaml` is not what the bot writes today"),
    (lambda t: with_text(t, NOTES, "is a node patch", "is mine"), "changed the entry or the notes on main"),
    (lambda t: with_text(t, RELEASES, "minFrom: v2.8.0\n    kubernetes: \"1.36.9\"",
                         "minFrom: v2.8.1\n    kubernetes: \"1.36.9\""), "changed the entry or the notes on main"),
    (without_the_entry, "changed the entry or the notes on main"),
    (with_a_link, "something else where the packages of the images are"),
    (lambda t: t.now.update({RELEASES: t.now[RELEASES] + t.now[RELEASES][
        t.now[RELEASES].rindex("\n  - version: v2.8.2"):].replace("v2.8.2", "v2.8.3")}), "main lists `v2.8.3` too"),
    (lambda t: t.found.update(onMain=False, follows=False), "is not the merge into main"),
    (lambda t: t.found.update(follows=False), "is not the merge into main"),
    (lambda t: t.found.update(commit="f" * 40), "is not the merge into main"),
    (lambda t: t.told.update(notes="0" * 64), "are not the ones that were made again"),
    (lambda t: t.told.update(version="v2.8.3"), "does not give `v2.8.3`"),
    (lambda t: t.missing.add("the-merge.json") or t.facts.joinpath("the-merge.json").unlink(missing_ok=True),
     "could not check"),
    (lambda t: t.missing.add("pre-reboot-releases.json") or (t.facts / "pre-reboot-releases.json").unlink(),
     "could not check"),
])
def test_a_reason_against_the_tag_is_red(tagging, change_it, why):
    change_it(tagging)
    decision, red = tagging.tagged()
    assert decision["tag"] is False and any(why in each for each in red), red


@pytest.mark.parametrize("name", [name for name in THEIRS if name != "a person's pull request"])
def test_what_came_after_the_merge_holds_the_tag_and_is_red(tagging, name):
    THEIRS[name](tagging)
    decision, red = tagging.tagged()
    assert decision["tag"] is False
    if name == "that version":      # then there is a tag
        assert red == []
    else:
        assert "has the entry and the notes of v2.8.2, and no tag" in red[0] and node_track.START in red[0]


@pytest.mark.parametrize("value", ["pull-request", "report-only"])
def test_the_switch_is_the_one_of_main_now(tagging, value):
    # the checkout, which is main before the merge, still says node-patch
    tagging.now[POLICY] = switched(tagging.now[POLICY], value)
    decision, red = tagging.tagged()
    assert decision["tag"] is False and "no tag: `nodeTrack`" in red[0]


def test_an_old_run_never_tags(tagging):
    for options in ({"attempt": 2}, {"now": "2027-01-04T09:30:00Z"}):
        decision, red = tagging.tagged(**options)
        assert decision["tag"] is False and node_track.START in red[0]


# --- a run that died between the two ----------------------------------------------------------------------
def merged(owned):
    """main after the merge, and nobody tagged it. A person merged one more since."""
    owned.files.update({path: text for path, text in owned.merge.items()})
    del owned.files[fragments.path_of(440)]
    owned.written_by["v2.8.2"] = ["369203270+k4all-release-bot[bot]@users.noreply.github.com"]
    owned.changes = [change(431, MANIFEST, author=BOT), change(440, HOST), change(450, HOST)]
    return owned


def test_the_next_run_finds_its_own_entry_and_tags_it(owned):
    decision, said, red = merged(owned).plan()
    assert red == [] and (decision["action"], decision["go"], decision["version"]) == ("tag", "tag", "v2.8.2")
    assert decision["notes"] == digest(owned.merge[NOTES]) and decision["judged"] == NOW
    assert "tags the merge of the pull request of v2.8.2" in said and "> v2.8.2 is a node patch" in said
    # a dry run only says so
    decision, said, red = owned.plan(dry=True)
    assert red == [] and decision["go"] == "" and "this is a dry run" in said


def test_with_a_person_who_merges_the_entry_is_the_persons_to_tag(owned):
    merged(owned).files[POLICY] = switched(owned.files[POLICY], "pull-request")
    decision, said, red = owned.plan()
    assert red == [] and decision["go"] == "" and "a person tags the merge" in said


@pytest.mark.parametrize("change_it, why", [
    (lambda o: o.written_by.update({"v2.8.2": ["me@example.org"]}), "somebody changed the entry or the notes"),
    (lambda o: o.cluster("v2.8.3", automatic=True), "v2.8.2, which has no tag"),
    (THEIRS["a rehearsal"], "and no tag: the rehearsal"), (THEIRS["a red main"], "and no tag: main is red")])
def test_an_entry_that_the_track_does_not_tag_is_red(owned, change_it, why):
    change_it(merged(owned))
    decision, _, red = owned.plan()
    assert decision["go"] == "" and any(why in each for each in red), red


def test_a_persons_merge_while_the_run_looks_is_red_and_says_what_to_do(owned):
    merged(owned).doc = {"pull": None}
    decision, red, _ = owned.judge()
    assert decision["merge"] is False and "this run did not merge it" in red[0] and node_track.START in red[0]


def test_the_cluster_track_waits_for_it(owned):
    assert "nodeTrack` is `node-patch`" in merged(owned).in_flight()[1]


def test_more_than_one_part_of_a_text_can_be_unknown():
    made = "a %s b %s c" % (cut.NOT_KNOWN, cut.NOT_KNOWN)
    assert cut.not_known("a 1 b 2 c", made) == ["1", "2"]
    for text in ("a 1 b 2 d", "a 1 2 c", "1 b 2 c", None, ""):
        assert cut.not_known(text, made) is None
    assert cut.not_known(None, None) == [] and cut.not_known("x", None) is None


# --- whole runs of node-track.yaml, on a fake GitHub ----------------------------------------------------------
TRACK = yaml.safe_load(WORKFLOWS["node-track.yaml"])
TRACK["jobs"]["plan"]["needs"] = []
JOBS = ("plan", "pull-request", "candidate", "node-owned", "cut", "report")

# The builds that somebody started: state["builds"]. How they end: state["build"].
ACTIONS = r'''
if args[:2] == ["workflow", "run"]:
    assert args[2:5] == ["build.yaml", "--repo", "gpillon/k4all"] and args[5] == "--ref", args
    state["calls"].append(args)
    how = state.get("build", {"status": "completed", "conclusion": "success", "jobs": TESTS})
    state.setdefault("builds", []).append(dict(how, event="workflow_dispatch", given=args[7:], branch=args[6],
        head_sha=git("rev-parse", "refs/heads/" + args[6]).strip(), id=900 + len(state.get("builds", [])),
        created_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())))
    save()
    sys.exit()
'''
RUNS = r'''
elif method == "GET" and parts[:2] == ["actions", "workflows"]:
    repo = {"full_name": "gpillon/k4all"}
    if parts[2] != "build.yaml":
        sys.exit("gh: Not Found (HTTP 404)")
    rows = [dict(each, html_url="https://github.com/gpillon/k4all/actions/runs/%d" % each["id"])
            for each in state.get("builds", [])]
    if asked.get("branch") == ["main"]:
        rows = [{"id": 1, "event": "push", "conclusion": state.get("main", "success"), "status": "completed",
                 "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}]
    else:
        assert asked["event"] == ["workflow_dispatch"]
        rows = [each for each in rows if [each["head_sha"]] == asked["head_sha"]]
    out = {"workflow_runs": [dict(each, head_repository=repo, repository=repo) for each in rows]}
elif method == "GET" and parts[:2] == ["actions", "runs"] and parts[3:] == ["jobs"]:
    [mine] = [each for each in state["builds"] if str(each["id"]) == parts[2]]
    out = {"jobs": [{"name": name, "conclusion": "success"} for name in mine["jobs"]]}
'''
PODMAN = r'''#!/bin/bash
case "$1 $2" in
  "image exists") exit 1 ;;
  "image inspect") date -u +'[{"Created": "%Y-%m-%dT%H:%M:%S.1Z"}]' ;;
  "run --rm")
    case "$*" in *:main*) n=2 ;; *) n=1 ;; esac
    printf 'bash\t5.%s-1\nkernel-core\t7.0.%s-1\ncri-o1.36\t1.36.%s-1\ncri-o\t1.36.%s-1\n' $n $n $n $n ;;
  "rmi "*) ;;
  *) echo "podman: $*" >&2; exit 1 ;;
esac
'''


class NodeRun(Run):
    """One run of the node track."""

    def __init__(self, github, attempt=1, event="workflow_dispatch", dry_run=False, ref="refs/heads/main",
                 advisories="", one_more=False):
        self.github, self.attempt, self.wait = github, attempt, None
        self.given = {"github.event_name": event, "inputs.dry_run": dry_run, "github.ref": ref,
                      "inputs.advisories": advisories, "inputs.one_more": one_more}
        self.sha = github.git(github.origin, "rev-parse", "main").strip()
        self.artifacts, self.jobs = github.path / "artifacts", {}
        shutil.rmtree(self.artifacts, ignore_errors=True)
        self.artifacts.mkdir()
        github.env["GITHUB_EVENT_NAME"] = event
        github.offer(1)

    def expression(self, text, steps, needs=()):
        return super().expression(text.replace("${{", "").replace("}}", ""), steps, needs)

    def value(self, expression, steps):
        kind, _, rest = expression.partition(".")
        if kind == "needs" and rest.endswith(".result"):
            return self.jobs[rest.removesuffix(".result")]["result"]
        return super().value(expression, steps)


class Publishing(Writing):
    """main of this repository, where a person changed the host, and the switch on `node-patch`."""

    def __init__(self, path):
        super().__init__(path)
        fake = path / "bin" / "gh"
        text = fake.read_text().replace(
            'if args[:2] == ["pr", "merge"]:', "TESTS = %r\n%s\nif args[:2] == [\"pr\", \"merge\"]:"
            % (TESTS, ACTIONS), 1).replace('elif method == "GET" and parts[0] == "contents":', RUNS.strip("\n")
                                          + '\nelif method == "GET" and parts[0] == "contents":', 1)
        fake.write_text(text)
        (path / "bin" / "podman").write_text(PODMAN)
        (path / "bin" / "podman").chmod(0o755)
        self.person(801)

    def seed(self, tree):
        super().seed(tree)
        for number in (440, 450):
            (tree / fragments.path_of(number)).unlink()
        (tree / HOST).parent.mkdir(parents=True, exist_ok=True)
        (tree / HOST).write_text("# of the host\n")
        (tree / HOLDS).write_text("holds: []\n")
        path = tree / POLICY
        path.write_text(switched(path.read_text(), "node-patch"))

    def offer(self, patch):
        super().offer(patch)
        path = self.path / "upstream.json"
        doc, args = json.loads(path.read_text()), dict(re.findall(
            r"(?m)^ARG (\w+)=(\S+)$", self.show(CONTAINERFILE)))
        old = args["KUBERNETES_VERSION"]
        self.kubernetes = getattr(self, "kubernetes", bumps.restyle(old, bumps.parse(old)[:2] + (99,)))
        for source, rows in (("kubernetes/kubernetes", [old, self.kubernetes]), ("helm/helm", [args["HELM_VERSION"]]),
                             ("mikefarah/yq", [args["YQ_VERSION"]])):
            doc["sources"]["github:" + source] = {"versions": [
                {"version": each, "date": "2026-10-01T00:00:00Z", "url": "https://x"} for each in rows]}
        path.write_text(json.dumps(doc))

    def person(self, number, path=HOST):
        """A person's pull request that changes the nodes was merged."""
        self.pull_seed()
        old = (self.path / "seed" / path).read_text()
        self.commit_on_main(**{path: old + "# %d\n" % number,
                               fragments.path_of(number): "class: node\npreReboot: false\n"})
        sha = self.head()
        self.save(pulls=[{"number": number, "ref": "x", "state": "closed", "merged": True, "sha": sha,
                          "merge_commit_sha": sha, "user": {"login": "gpillon"}}] + self.pulls())

    def image_of_this_quarter(self):
        """The last release with an image was tagged a moment ago. Its version."""
        version = yaml.safe_load(self.show(RELEASES))["releases"][-1]["version"]
        self.git(self.origin, "-c", "user.name=x", "-c", "user.email=me@example.org", "tag", "--force", "-m", "x",
                 version, version + "^{commit}")
        return version

    def switch_to(self, value):
        self.pull_seed()
        path = self.path / "seed" / POLICY
        self.commit_on_main(**{POLICY: switched(path.read_text(), value)})

    def head(self, name="main"):
        return self.git(self.origin, "rev-parse", name + "^{commit}").strip()

    def go(self, jobs=JOBS, **options):
        track = NodeRun(self, **options)
        for name in jobs:
            track.job(name)
        print("=== a run of the node track (tags: %s)\n%s" % (", ".join(self.tags()) or "none", log(track)))
        return track


@pytest.fixture
def publishing(tmp_path, monkeypatch):
    monkeypatch.setattr(test_release_planner_bot_owned, "TRACK", TRACK)
    return Publishing(tmp_path)


def ended(track):
    return [track.jobs[name]["result"] for name in JOBS]


def test_the_track_makes_a_node_patch(publishing):
    track = publishing.go()
    assert ended(track) == ["success"] * 6, log(track)
    version = publishing.next
    [pull] = publishing.of("bot/node-track")
    assert pull["merged"] is True and publishing.tags() == [version]
    # one annotated tag, on the merge
    assert publishing.git(publishing.origin, "cat-file", "-t", version).strip() == "tag"
    assert publishing.head(version) == publishing.head() == pull["merge_commit_sha"]
    [build] = publishing.saved("builds")
    assert build["head_sha"] == pull["sha"] and build["given"] == ["-f", "version=" + version, "-f", "build_iso=true"]
    row = yaml.safe_load(publishing.show(RELEASES, version))["releases"][-1]
    assert (row["version"], row["kubernetes"]) == (version, publishing.kubernetes)
    notes = publishing.show(entry.NOTES % version, version)
    for text in ("| Kubernetes |", "| Fedora |", "| CRI-O | 1.36.1-1 | 1.36.2-1 |",
                 "| bash | 5.1-1 | 5.2-1 |", "[#801]("):
        assert text in notes
    assert "runs/%d" % build["id"] in publishing.git(publishing.origin, "log", "-1", "--format=%B", "main")
    assert publishing.issue() is None and publishing.saved("comments") == []
    # the next run: that release is on its way
    track = publishing.go()
    assert ended(track) == ["success"] + ["skipped"] * 4 + ["success"], log(track)
    assert publishing.tags() == [version] and len(publishing.of("bot/node-track")) == 1


def test_a_dry_run_stops_before_all_of_it(publishing):
    before = publishing.git(publishing.origin, "for-each-ref"), publishing.pulls()
    track = publishing.go(dry_run=True)
    assert ended(track) == ["success"] + ["skipped"] * 5
    said = track.jobs["plan"]["log"]
    for text in ("this is a dry run", "The next node patch: " + publishing.next, "minFrom: ", "| CRI-O |"):
        assert text in said
    assert (publishing.git(publishing.origin, "for-each-ref"), publishing.pulls()) == before
    assert "builds" not in json.loads(publishing.state.read_text())


def test_with_pull_request_a_person_merges_and_tags(publishing):
    publishing.switch_to("pull-request")
    track = publishing.go()
    assert ended(track) == ["success"] * 3 + ["skipped"] * 2 + ["success"], log(track)
    assert publishing.of("bot/node-track")[0]["state"] == "open" and publishing.tags() == []


def test_one_more_in_a_quarter_goes_the_whole_way(publishing):
    image = publishing.image_of_this_quarter()
    track = publishing.go()
    assert ended(track) == ["success"] + ["skipped"] * 4 + ["success"], log(track)
    assert "This quarter has a new OS image already: " + image in track.jobs["plan"]["log"]
    assert publishing.pulls() == publishing.of("x") and publishing.tags() == []
    # a person asks for one more. The jobs that merge and tag ask again, and nobody tells them of it
    track = publishing.go(one_more=True)
    assert ended(track) == ["success"] * 6, log(track)
    [pull] = publishing.of("bot/node-track")
    assert pull["merged"] is True and publishing.tags() == [publishing.next] and publishing.issue() is None
    assert "one more node patch in this quarter" in pull["body"]


@pytest.mark.parametrize("value, merges", [("pull-request", False), ("node-patch", True)])
def test_the_next_run_goes_on_with_the_pull_request_of_one_more(publishing, value, merges):
    publishing.switch_to(value)
    publishing.image_of_this_quarter()
    publishing.go(jobs=JOBS[:3], one_more=True)
    [pull] = publishing.of("bot/node-track")
    assert pull["state"] == "open" and publishing.tags() == []
    publishing.person(802)
    track = publishing.go()
    assert ended(track) == ["success"] * 3 + ["success" if merges else "skipped"] * 2 + ["success"], log(track)
    [now] = publishing.of("bot/node-track")
    assert now["number"] == pull["number"] and bool(now.get("merged")) is merges
    assert publishing.tags() == ([publishing.next] if merges else [])
    assert "[#802](" in publishing.show(entry.NOTES % publishing.next, "main" if merges else "bot/node-track")


def test_a_red_vm_test_keeps_it_open_and_reaches_the_issue(publishing):
    publishing.save(build={"status": "completed", "conclusion": "failure", "jobs": TESTS[:1]})
    track = publishing.go()
    assert (track.jobs["node-owned"]["result"], publishing.tags()) == ("failure", []), log(track)
    assert publishing.of("bot/node-track")[0]["state"] == "open"
    assert "is red (failure)" in publishing.issue() and "waits for a human" in publishing.saved("comments")[-1]
    # green the next time: a new commit, a new build, and the release
    publishing.save(build={"status": "completed", "conclusion": "success", "jobs": TESTS})
    publishing.go()
    assert publishing.tags() == [publishing.next] and publishing.issue() is None
    assert len(publishing.saved("builds")) == 2 and len(publishing.of("bot/node-track")) == 1


def test_a_run_that_died_between_the_merge_and_the_tag_is_ended_by_the_next(publishing):
    publishing.save(no_tag="gh: Service unavailable (HTTP 503)")
    track = publishing.go()
    assert track.jobs["cut"]["result"] == "failure" and publishing.tags() == []
    assert "GitHub answered `gh: Service unavailable" in publishing.issue()
    merge = publishing.head()
    publishing.save(no_tag=None)
    # main goes on, also with a change of the nodes, and upstream has one more patch
    publishing.person(802)
    publishing.kubernetes = publishing.kubernetes.replace("99", "100")
    # a new attempt of the old run writes nothing
    track.attempt = 2
    assert track.job("cut") == "failure" and publishing.tags() == []
    track = publishing.go()
    assert ended(track) == ["success"] + ["skipped"] * 3 + ["success"] * 2, log(track)
    # the tag is on that merge, and not on main as it is
    assert publishing.head(publishing.next) == merge != publishing.head() and publishing.issue() is None
    assert len(publishing.of("bot/node-track")) == 1


def test_a_change_of_the_nodes_comes_in_the_second_before_the_merge(publishing):
    track = publishing.go(jobs=JOBS[:4])
    happens_at(publishing, ["pr", "merge"], lambda: publishing.person(802))
    assert track.job("cut") == "failure", log(track)
    track.job("report")
    assert publishing.of("bot/node-track")[0]["merged"] is True and publishing.tags() == []
    assert "is not what the bot makes of main before it" in publishing.issue()


def test_a_change_of_the_nodes_comes_in_the_wait(publishing):
    track = publishing.go(jobs=JOBS[:3])
    publishing.person(802)
    for name in JOBS[3:]:
        track.job(name)
    assert track.jobs["node-owned"]["result"] == "failure" and publishing.tags() == []
    assert publishing.of("bot/node-track")[0]["state"] == "open"
    assert "is not what the bot writes today" in publishing.issue()
    publishing.go()
    assert "[#802](" in publishing.show(entry.NOTES % publishing.next, publishing.next)


def test_two_runs_at_the_last_step_make_one_tag(publishing):
    first = publishing.go(jobs=JOBS[:4])
    second = NodeRun(publishing)
    second.jobs.update(first.jobs)
    assert first.job("cut") == "success" and publishing.tags() == [publishing.next]
    before = publishing.git(publishing.origin, "rev-parse", publishing.next)
    second.job("cut")
    assert publishing.git(publishing.origin, "rev-parse", publishing.next) == before
    assert publishing.tags() == [publishing.next]


# --- the workflow ---------------------------------------------------------------------------------------------
def test_the_two_tracks_never_merge_or_tag_at_once():
    groups = [yaml.safe_load(WORKFLOWS[name])["jobs"]["cut"]["concurrency"] for name in (
        "node-track.yaml", "cluster-track.yaml")]
    assert groups == [{"group": "cut-a-release", "cancel-in-progress": False}] * 2


def test_the_jobs_after_the_pull_request_have_no_more_rights_than_they_need():
    reads = {"contents": "read", "pull-requests": "read", "checks": "read", "actions": "read"}
    owned, last = (TRACK["jobs"][name] for name in ("node-owned", "cut"))
    assert owned["permissions"] == last["permissions"] == reads
    assert "environment" not in owned and last["environment"] == "release-bot"
    # nothing of another job is in a script: it comes through the environment
    for job in TRACK["jobs"].values():
        assert not any("${{" in step.get("run", "") for step in job["steps"])

