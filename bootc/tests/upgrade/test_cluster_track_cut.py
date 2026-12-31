"""A whole run of the cluster track that cuts a cluster patch (#257): the jobs of
cluster-track.yaml, with the real scripts, on the fake GitHub of the tests of #246 and
#256. The rules alone are in test_release_planner_cut.py."""

import datetime
import json
import os
import re
import shutil
import subprocess

import pytest
import yaml

from conftest import REPO
from test_release_planner_bot_owned import Merging, Run
from test_release_planner_candidates import RELEASES
from test_release_planner_cluster_track import (BOT_EMAIL, LOOK_ALIKES, MOMENTS, WEB_FLOW, look_alike,
                                                race, refused)
from release_planner import given_up, versions
from release_planner.policy import MANIFEST, POLICY

LADDER = "docs/upgrades.md"
NEW_JOBS = ("release", "release-pull-request", "release-owned", "cut")
JOBS = ("pull-request", "bot-owned", "merge") + NEW_JOBS + ("report",)

# What asks somebody else than GitHub: upstream's charts, and the registries.
CHARTS = """#!/bin/bash
# one Deployment for each manifest of the plan
jq -r '.renders[] | [.id, .component, .version] | @tsv' "$1" |
while IFS=$'\\t' read -r id component version; do
  mkdir -p "$2/$id"
  cat > "$2/$id/source-0.yaml" <<EOF
apiVersion: apps/v1
kind: Deployment
metadata: {name: x}
spec: {template: {spec: {containers: [{name: x, image: "quay.io/x/${component}:${version}"}]}}}
EOF
done
"""
IMAGES = """#!/bin/bash
jq -R . | jq -s 'map({(.): ["amd64", "arm64"]}) | add // {}'
"""


# only what somebody asked for
UPSTREAM = """import json, os, sys
rows = json.load(open(os.environ["UPSTREAM"]))["sources"]
json.dump({"sources": {name: rows[name] for name in json.load(sys.stdin)["sources"]}}, sys.stdout)
"""


class Cutting(Merging):
    """main of this repository after its newest release, which is Latest. Both switches
    are on."""

    def __init__(self, path):
        with open(os.path.join(REPO, RELEASES), encoding="utf-8") as fh:
            self.graph = yaml.safe_load(fh)
        listed = [row["version"] for name in ("releases", "clusterPatches")
                  for row in self.graph[name] if not row.get("blocked")]
        self.latest = max(filter(versions.release_key, listed), key=versions.release_key)
        major, minor, patch = re.findall(r"\d+", self.latest)
        self.next = "v%s.%s.%d" % (major, minor, int(patch) + 1)
        super().__init__(path)
        for version in listed:
            self.tag(version, 1766000000)
        self.save(latest=self.latest, releases=[self.release(version) for version in listed])

    # Both have a manifest at a URL, and their releases on GitHub.
    MOVES = {"metallb": "github:metallb/metallb",
             "metrics-server": "github:kubernetes-sigs/metrics-server"}

    def version_of(self, component, patch=0):
        """What this repository pins, ``patch`` versions later."""
        with open(os.path.join(REPO, MANIFEST), encoding="utf-8") as fh:
            old = yaml.safe_load(fh)["spec"]["components"][component]["version"]
        return re.sub(r"\d+$", lambda last: str(int(last[0]) + patch), old)

    def bumped(self, patch):
        """From main as it is now, which can have a bump already."""
        text, new = self.show(MANIFEST), self.version_of("metallb", patch)
        old = yaml.safe_load(text)["spec"]["components"]["metallb"]["version"]
        line = 'version: "%s"\n'
        return ([{"pin": "metallb.version", "from": old, "to": new}],
                text.replace(line % old, line % new))

    def bump(self, patch=0, **options):
        [move] = self.bumped(patch)[0]
        return super().bump(patch if move["from"] != move["to"] else 0, **options)

    def offer(self, patch):
        (self.path / "upstream.json").write_text(json.dumps({"sources": {
            source: {"versions": [
                {"version": self.version_of(name, each), "date": "2026-10-01T00:00:00Z",
                 "url": "https://x"} for each in range(max(patch, 1) + 1)]}
            for name, source in self.MOVES.items()}}))

    @staticmethod
    def release(version, draft=False, prerelease=False, **fields):
        """changed: when somebody changed it last (default: now)."""
        return dict({"tagName": version, "isDraft": draft, "isPrerelease": prerelease,
                     "publishedAt": "2026-12-01T00:00:00Z"}, **fields)

    def seed(self, tree):
        super().seed(tree)
        (tree / "bootc/upgrade/chart-facts.sh").write_text(CHARTS)
        (tree / "bootc/upgrade/image-facts.sh").write_text(IMAGES)
        (tree / "bootc/upgrade/fetch-upstream.py").write_text(UPSTREAM)
        shutil.copytree(os.path.join(REPO, "docs/release-notes"), tree / "docs/release-notes")
        shutil.copy(os.path.join(REPO, LADDER), tree / LADDER)
        self.cuts("cluster-patch", tree)

    @staticmethod
    def cuts(value, tree):
        path = tree / POLICY
        path.write_text(re.sub("(?m)^autoCut: .*$", "autoCut: " + value, path.read_text()))

    def cuts_on_main(self, value):
        self.pull_seed()
        self.cuts(value, self.path / "seed")
        self.commit_on_main()

    def pull_seed(self):
        self.git(self.path / "seed", "pull", "--quiet", "--no-rebase", "--no-edit", self.origin,
                 "main")

    def ship(self, number=800, author="k4all-release-bot[bot]", component="metrics-server"):
        """A merged pull request that moves a component by a patch."""
        self.pull_seed()
        seed = self.path / "seed"
        path = seed / MANIFEST
        old = yaml.safe_load(path.read_text())["spec"]["components"][component]["version"]
        new = re.sub(r"\d+$", lambda last: str(int(last[0]) + 1), old)
        self.commit_on_main(**{MANIFEST: path.read_text().replace(
            'version: "%s"\n' % old, 'version: "%s"\n' % new)})
        sha = self.git(self.origin, "rev-parse", "main").strip()
        self.save(pulls=[{"number": number, "ref": "x", "state": "closed", "merged": True, "sha": sha,
                          "merge_commit_sha": sha, "user": {"login": author}}] + self.pulls())
        return new

    def cut(self, jobs=JOBS, patch=1, **options):
        """One whole run. It prints its log, which pytest shows only of a test that is red:
        a tag that is missing says why by itself."""
        track = Run(self, patch, **options)
        try:
            track.says()
            for name in jobs:
                track.job(name)
        finally:
            print("=== a run of the track (tags: %s)\n%s" % (", ".join(self.tags()) or "none", log(track)))
        return track

    def show(self, path, at="main"):
        return self.git(self.origin, "show", "%s:%s" % (at, path))

    def tags(self):
        """The tags that are new since the start."""
        known = {each["tagName"] for each in self.saved("releases")}
        return sorted(set(self.git(self.origin, "tag").split()) - known)

    def of(self, branch):
        return [pull for pull in self.pulls() if pull["ref"] == branch]

    def entries(self, at="main"):
        return [row["version"] for row in yaml.safe_load(self.show(RELEASES, at))["clusterPatches"]]


@pytest.fixture
def cutting(tmp_path):
    return Cutting(tmp_path)


def log(track):
    return "\n".join("== %s: %s\n%s" % (name, " ".join([job["result"], *job.get("failed", [])]), job["log"])
                     for name, job in track.jobs.items())


def results(track, *names):
    return [track.jobs[name]["result"] for name in names or NEW_JOBS]


def test_the_track_cuts_a_cluster_patch(cutting):
    manifest = cutting.bumped(1)[1]
    track = cutting.cut()
    assert results(track, *JOBS) == ["success"] * 8, log(track)
    version, notes = cutting.next, "docs/release-notes/%s.md" % cutting.next
    # the bump and the release files went in through pull requests
    assert [pull["merged"] for pull in cutting.pulls()] == [True, True]
    assert cutting.of("bot/release")[0]["title"] == "chore(release): " + version
    # one tag, annotated, on the merge of the release pull request
    assert cutting.tags() == [version]
    assert cutting.git(cutting.origin, "cat-file", "-t", version).strip() == "tag"
    tagged = cutting.git(cutting.origin, "rev-parse", version + "^{commit}")
    assert tagged == cutting.git(cutting.origin, "rev-parse", "main")
    # it has the bump, its entry, its notes, and nothing else changed after the bump
    assert cutting.show(MANIFEST, version) == manifest
    entry = yaml.safe_load(cutting.show(RELEASES, version))["clusterPatches"][-1]
    assert entry["version"] == version and entry["automatic"] is True and entry["imageRelease"]
    assert "| metallb |" in cutting.show(notes, version)
    assert "(automatic)" in cutting.show(LADDER, version)
    assert cutting.git(cutting.origin, "diff", "--name-only", version + "~1", version).split() == \
        sorted([RELEASES, notes, LADDER])
    # GitHub signed the bot's commit
    files = cutting.git(cutting.origin, "log", "--format=%ae %H", "-1", "--no-merges", "main").split()
    assert files[0] == BOT_EMAIL and files[1] in cutting.saved("signed")
    assert cutting.issue() is None and cutting.saved("comments") == []
    # the next run: that release is on its way, and nothing else happens
    track = cutting.cut(patch=2)
    assert cutting.tags() == [version] and "on its way" in track.jobs["release"]["log"], log(track)
    assert results(track) == ["success"] + ["skipped"] * 3 and cutting.issue() is None


@pytest.mark.parametrize("options", [{}, {"event": "workflow_dispatch", "dry_run": False}])
def test_with_the_switch_off_the_run_only_bumps(cutting, options):
    cutting.cuts_on_main("report-only")
    track = cutting.cut(**options)
    assert results(track) == ["success"] + ["skipped"] * 3, log(track)
    said = track.jobs["release"]["log"]
    for text in ("The next release: " + cutting.next, "imageRelease: ", "| metallb |", "`autoCut`"):
        assert text in said
    assert [pull["merged"] for pull in cutting.of("bot/cluster-track")] == [True]
    assert cutting.tags() == [] and cutting.of("bot/release") == []
    assert cutting.entries()[-1] != cutting.next and cutting.issue() is None


def everything(cutting):
    """All that a run could change on GitHub."""
    # refs/pull is GitHub's own: the fake makes it when somebody asks
    return [cutting.git(cutting.origin, "for-each-ref", "refs/heads", "refs/tags")] + [
        cutting.saved(key) for key in ("pulls", "comments", "issues", "signed")]


def both_open(cutting):
    """Both pull requests of the bot wait, and the track has its issue."""
    cutting.save(checks=dict(cutting.saved("checks"), **{"kind-e2e": "failure"}))
    cutting.ship()
    cutting.cut()
    assert [pull["state"] for pull in cutting.pulls()] == ["closed", "open", "open"]
    assert cutting.issue() is not None and cutting.saved("comments")
    cutting.save(checks=dict.fromkeys(cutting.saved("checks"), "success"))


def with_a_commit_of_a_person(cutting):
    both_open(cutting)
    cutting.push_to_the_branch()


def with_a_branch_that_was_left(cutting):
    """A person pushed to the bot's branch, and closed its pull request."""
    with_a_commit_of_a_person(cutting)
    cutting.save(pulls=[dict(pull, state="closed") if pull["ref"] == "bot/cluster-track" else pull
                        for pull in cutting.pulls()])


# {name: (what is there before, how many versions the bump moves, what the run says)}
DRY = {
    "nothing is open": (lambda c: None, 1, "the release bot opens a pull request with this bump"),
    "both are open": (both_open, 2, "the release bot updates #301 with this bump"),
    "nothing is left to move": (both_open, 0, "the release bot closes #301"),
    "a person's work": (with_a_commit_of_a_person, 2, "#301 has work that is not the bot's"),
    "a branch that was left": (with_a_branch_that_was_left, 2,
                               "the branch `bot/cluster-track` has work of a person"),
}


@pytest.mark.parametrize("name, options", [
    *((name, {"dry_run": True}) for name in DRY),
    # on another branch every run is one
    ("both are open", {"dry_run": False, "ref": "refs/heads/ra/x"})])
def test_a_dry_run_writes_nothing_at_all(cutting, name, options):
    before, patch, said = DRY[name]
    before(cutting)
    cutting.ship(801)
    cutting.git(cutting.origin, "branch", "ra/x", "main")
    was, calls = everything(cutting), len(cutting.saved("calls"))
    track = cutting.cut(patch=patch, event="workflow_dispatch", **options)
    assert everything(cutting) == was, log(track)
    # and it did not even try
    asked = cutting.saved("calls")[calls:]
    assert asked and all(call[0] == "GET" for call in asked), asked
    assert [name for name in JOBS if track.jobs[name]["result"] != "skipped"] == ["release"]
    # it says what it would do, with the version, the entry and the notes
    for text in ("This is a dry run", said):
        assert text in track.jobs["bump"]["log"]
    # red where the real run would be
    assert track.jobs["bump"]["result"] == ("failure" if "person" in name else "success")
    for text in ("The next release: " + cutting.next, "imageRelease: ", "| metrics-server |",
                 "this is a dry run", "without the pins that this run would move"):
        assert text in track.jobs["release"]["log"]


def test_a_run_that_writes_is_no_dry_run(cutting):
    assert Run(cutting).says() is None
    assert Run(cutting, event="workflow_dispatch", dry_run=False).says() is None


def test_a_dispatch_that_is_no_dry_run_cuts(cutting):
    cutting.cut(event="workflow_dispatch", dry_run=False)
    assert cutting.tags() == [cutting.next]


def test_another_branch_never_cuts(cutting):
    cutting.ship()
    cutting.git(cutting.origin, "branch", "ra/x", "main")
    track = Run(cutting, event="workflow_dispatch", dry_run=False, ref="refs/heads/ra/x")
    track.jobs["merge"] = {"result": "skipped", "outputs": {}, "log": ""}
    for name in NEW_JOBS:
        track.job(name)
    assert results(track) == ["success"] + ["skipped"] * 3
    assert "this is a dry run" in track.jobs["release"]["log"] and cutting.tags() == []


def test_the_merged_pull_request_of_a_person_is_cut_too(cutting):
    (cutting.path / "seed/bootc/upgrade/changes").mkdir(exist_ok=True)
    cutting.commit_on_main(**{"bootc/upgrade/changes/801.yaml": "class: cluster\npreReboot: false\n"})
    new = cutting.ship(801, author="gpillon")
    cutting.switch_on_main("report-only")       # nobody merges the bump
    track = cutting.cut()
    assert cutting.tags() == [cutting.next], log(track)
    notes = cutting.show("docs/release-notes/%s.md" % cutting.next)
    assert "`%s`" % new in notes and "[#801](" in notes and "metallb" not in notes


def test_an_unclassified_change_of_a_person_is_red_and_nothing_is_cut(cutting):
    cutting.ship(801, author="gpillon")
    track = cutting.cut()
    assert results(track) == ["failure"] + ["skipped"] * 3
    assert cutting.tags() == [] and "#801" in cutting.issue()


def test_a_red_check_of_the_release_pull_request_holds_it(cutting):
    track = Run(cutting)
    for name in ("pull-request", "bot-owned", "merge", "release", "release-pull-request"):
        track.job(name)
    cutting.save(checks=dict(cutting.saved("checks"), **{"lint-and-test": "failure"}))
    for name in ("release-owned", "cut", "report"):
        track.job(name)
    assert cutting.tags() == [] and cutting.entries()[-1] != cutting.next
    assert "lint-and-test is red" in cutting.issue()
    assert "waits for a human" in cutting.saved("comments")[-1]
    # green again: the next run writes it again and cuts
    cutting.save(checks=dict.fromkeys(cutting.saved("checks"), "success"))
    cutting.cut()
    assert cutting.tags() == [cutting.next] and cutting.issue() is None


# --- the job that renders upstream's charts says something else -----------------------------------
def evil(cutting, base="main"):
    """A commit whose release-pull-request.sh takes the token, on a branch of its own."""
    tree = cutting.path / "evil"
    cutting.git(cutting.path, "clone", "--quiet", cutting.origin, tree)
    cutting.git(tree, "checkout", "--quiet", "--detach", base)
    for name in ("release-pull-request.sh", "bot-lib.sh", "cut-facts.sh"):
        (tree / "bootc/upgrade" / name).write_text('echo "$GH_TOKEN" > "%s"\n' % (cutting.path / "took"))
    cutting.commit(tree, "somebody/x")
    return cutting.git(tree, "rev-parse", "HEAD").strip()


def lies(cutting, **said):
    """A run whose job `release` was taken over: it says this besides."""
    cutting.ship()
    track = cutting.cut(jobs=JOBS[:4])
    decision = json.loads((track.artifacts / "release/decision.json").read_text())
    outputs = dict(track.jobs["release"]["outputs"], **said)
    track.jobs["release"]["outputs"] = outputs
    outputs["decision"] = json.dumps(dict(decision, **said))
    (track.artifacts / "release/decision.json").write_text(outputs["decision"])
    return track


@pytest.mark.parametrize("switch", ["cluster-patch", "report-only"])
@pytest.mark.parametrize("named", ["a branch", "no commit", "a ref", "main itself", "nothing"])
def test_only_what_is_on_main_runs_next_to_the_key(cutting, switch, named):
    cutting.cuts_on_main(switch)
    commit = {"a branch": evil(cutting), "no commit": "e" * 40, "a ref": "somebody/x",
              "main itself": "main", "nothing": ""}
    track = lies(cutting, go="write", commit=commit[named])
    calls = len(cutting.saved("calls"))
    assert track.job("release-pull-request") == "failure", log(track)
    # no token was made, and nobody but GitHub was asked
    assert "token" not in track.jobs["release-pull-request"]
    assert not (cutting.path / "took").exists()
    assert all(call[0] == "GET" for call in cutting.saved("calls")[calls:])
    assert "a commit that is not on main" in track.jobs["release-pull-request"]["log"]
    for name in JOBS[5:]:
        track.job(name)
    assert cutting.tags() == [] and cutting.of("bot/release") == []
    assert "verdict-release-pull-request.json" in cutting.issue()


def test_an_old_commit_of_main_brings_no_old_scripts(cutting):
    # the files go on the commit that they were made from, and main's scripts do it
    old = evil(cutting)
    cutting.git(cutting.origin, "update-ref", "refs/heads/main", old)
    tree = cutting.path / "evil"
    cutting.git(tree, "-c", "user.name=x", "-c", "user.email=x", "revert", "--no-edit", old)
    cutting.git(tree, "push", "--quiet", cutting.origin, "HEAD:refs/heads/main")
    track = lies(cutting, go="write", commit=old)
    assert track.job("release-pull-request") == "success", log(track)
    assert track.jobs["release-pull-request"]["token"] and not (cutting.path / "took").exists()
    assert cutting.git(cutting.origin, "rev-parse", "bot/release^").strip() == old


@pytest.mark.parametrize("link", ["file", "folder"])
def test_a_link_in_the_files_of_the_other_job_is_not_followed(cutting, link):
    # the checkout next to them has the token in its .git/config
    track, secret = lies(cutting, go="write"), cutting.path / "secret"
    secret.mkdir()
    (secret / (cutting.next + ".md")).write_text("the token\n")
    notes = track.artifacts / "release/files/docs/release-notes"
    if link == "file":
        (notes / (cutting.next + ".md")).unlink()
        (notes / (cutting.next + ".md")).symlink_to(secret / (cutting.next + ".md"))
    else:
        shutil.rmtree(notes)
        notes.symlink_to(secret)
    assert track.job("release-pull-request") == "failure", log(track)
    assert "is not a plain file" in track.jobs["release-pull-request"]["log"]
    assert cutting.of("bot/release") == [] and "bot/release" not in cutting.git(
        cutting.origin, "branch", "--list")


def test_with_the_switch_off_there_is_no_token_whatever_a_job_says(cutting):
    cutting.cuts_on_main("report-only")
    for go in ("write", "close"):
        track = lies(cutting, go=go)
        assert track.job("release-pull-request") == "success", log(track)
        assert "token" not in track.jobs["release-pull-request"]
        assert "autoCut is report-only on main now" in track.jobs["release-pull-request"]["log"]
        for name in JOBS[5:]:
            track.job(name)
        assert cutting.of("bot/release") == [] and cutting.tags() == []
        assert cutting.issue() is None and cutting.saved("comments") == [], log(track)


# The first three are on for the planner, which reads YAML: it says in each run that it cuts.
@pytest.mark.parametrize("line", ['autoCut: "cluster-patch"', "autoCut: 'cluster-patch'",
                                  "autoCut:  cluster-patch", "autoCut: on", "", "#autoCut: report-only",
                                  # a person who stops the bot may have written the first line
                                  "autoCut: report-only\nautoCut: cluster-patch",
                                  "autoCut: cluster-patch\nautoCut: report-only"])
def test_a_switch_that_only_the_planner_understands_is_red(cutting, line):
    cutting.cuts_on_main("cluster-patch")
    cutting.commit_on_main(**{POLICY: cutting.show(POLICY).replace("autoCut: cluster-patch\n", line + "\n")})
    if "cluster-patch" in line and "\n" not in line:
        track = cutting.cut(jobs=JOBS[:4])
        assert "The release bot opens the release pull request" in track.jobs["release"]["log"]
    else:
        track = lies(cutting, go="write", commit=cutting.git(cutting.origin, "rev-parse", "main").strip())
    for name in JOBS[4:]:
        track.job(name)
    assert results(track, "release-pull-request", "release-owned", "cut") == [
        "failure", "success", "success"], log(track)
    assert "token" not in track.jobs["release-pull-request"]
    assert cutting.of("bot/release") == [] and cutting.tags() == []
    # which file, and how to write it
    for text in ("it cannot read the switch", "in bootc/upgrade/bump-policy.yaml on main write exactly one line",
                 "`autoCut: cluster-patch` or `autoCut: report-only`, without quotes"):
        assert text in cutting.issue()


@pytest.mark.parametrize("named", [
    "before the entry", "the branch that was merged", "a branch", "no commit", "an option"])
def test_only_a_commit_of_main_with_the_entry_is_tagged(cutting, named):
    cutting.save(no_tag="gh: Service unavailable (HTTP 503)")
    cutting.cut()
    cutting.save(no_tag=None)
    merge = cutting.git(cutting.origin, "rev-parse", "main").strip()
    commit = {"before the entry": cutting.git(cutting.origin, "rev-parse", "main^1").strip(),
              "the branch that was merged": cutting.git(cutting.origin, "rev-parse", "main^2").strip(),
              "a branch": evil(cutting), "no commit": "e" * 40, "an option": "--output=x"}[named]
    track = cutting.cut(jobs=JOBS[:4])
    decision = json.loads(track.jobs["release"]["outputs"]["decision"])
    assert (decision["go"], decision["commit"]) == ("tag", merge)
    track.jobs["release"]["outputs"]["decision"] = json.dumps(dict(decision, commit=commit))
    assert track.job("cut") == "failure" and cutting.tags() == [], log(track)
    # with what it said at first it is
    track.jobs["release"]["outputs"]["decision"] = json.dumps(decision)
    assert track.job("cut") == "success" and cutting.tags() == [cutting.next], log(track)


# --- a run that stops half-way, and one more at the same time --------------------------------------
def test_a_run_that_died_before_the_merge(cutting):
    cutting.cut(jobs=JOBS[:5])
    [pull] = cutting.of("bot/release")
    assert pull["state"] == "open" and cutting.tags() == []
    cutting.cut()
    assert [each["number"] for each in cutting.of("bot/release")] == [pull["number"]]
    assert cutting.tags() == [cutting.next]


def test_a_run_that_died_between_the_merge_and_the_tag(cutting):
    # GitHub answers nothing more once it merged
    cutting.save(no_tag="gh: Service unavailable (HTTP 503)")
    track = cutting.cut()
    assert track.jobs["cut"]["result"] == "failure" and cutting.tags() == []
    assert "GitHub answered `gh: Service unavailable" in cutting.issue()
    assert cutting.entries().count(cutting.next) == 1
    merged = cutting.git(cutting.origin, "rev-parse", "main")
    cutting.save(no_tag=None)
    track = cutting.cut()
    # it opens nothing again, it only tags, and there is one entry
    assert len(cutting.of("bot/release")) == 1 and cutting.entries().count(cutting.next) == 1
    assert results(track) == ["success", "skipped", "skipped", "success"], log(track)
    assert cutting.tags() == [cutting.next] and cutting.issue() is None
    assert cutting.git(cutting.origin, "rev-parse", cutting.next + "^{commit}") == merged


IN_A_JOB = r"""#!/usr/bin/env python3
# The real fake, and right before its first call that begins with state["at"] somebody
# does something: state["then"] has the branches and the pull requests after it.
import json, os, subprocess, sys
state = json.load(open(os.environ["STATE"]))
if state.get("at") and sys.argv[1:3] == state["at"]:
    then = state.pop("then")
    del state["at"]
    state["pulls"] = then["pulls"]
    json.dump(state, open(os.environ["STATE"], "w"))
    subprocess.run(["git", "-C", os.environ["ORIGIN"], "update-ref", "--stdin"], text=True,
                   input=then["refs"], check=True)
os.execv(os.path.join(os.path.dirname(sys.argv[0]), "gh.real"), sys.argv)
"""


def happens_at(cutting, call, change_it):
    """What ``change_it`` does to the branches and to the pull requests happens inside of
    a job, right before its first `gh` call that begins with ``call``."""
    def refs():
        return dict(line.split() for line in cutting.git(
            cutting.origin, "for-each-ref", "refs/heads", "refs/tags",
            "--format=%(refname) %(objectname)").splitlines())

    def to(old, new):
        return "".join("update %s %s\n" % each for each in new.items() if old.get(each[0]) != each[1]
                       ) + "".join("delete %s\n" % name for name in old if name not in new)
    old, pulls = refs(), cutting.pulls()
    change_it()
    new, then = refs(), cutting.pulls()
    subprocess.run(["git", "-C", str(cutting.origin), "update-ref", "--stdin"], text=True, env=cutting.env,
                   input=to(new, old), check=True)
    folder = cutting.path / "bin"
    (folder / "gh").rename(folder / "gh.real")
    (folder / "gh").write_text(IN_A_JOB)
    (folder / "gh").chmod(0o755)
    cutting.save(pulls=pulls, at=call, then={"refs": to(old, new), "pulls": then})


# The last two: after the checkout of the job, and before it reads the pull request.
@pytest.mark.parametrize("when", ["in the wait", "before the merge", "while release-owned looks",
                                  "while cut looks"])
def test_a_person_merges_the_release_pull_request(cutting, when):
    track = Run(cutting)
    for name in JOBS[:5]:
        track.job(name)
    [pull] = cutting.of("bot/release")

    def by_a_person():
        head = cutting.git(cutting.origin, "rev-parse", "bot/release").strip()
        seed = cutting.path / "seed"
        cutting.pull_seed()
        cutting.git(seed, "fetch", "--quiet", cutting.origin, head)
        cutting.git(seed, "-c", "user.name=x", "-c", "user.email=me@example.org", "merge", "--quiet",
                    "--no-ff", "-m", "x", head)
        cutting.git(seed, "push", "--quiet", cutting.origin, "HEAD:refs/heads/main")
        cutting.git(cutting.origin, "update-ref", "-d", "refs/heads/bot/release")
        cutting.save(pulls=cutting.pulls()[:-1] + [
            dict(pull, state="closed", merged=True, sha=head, merge_commit_sha=cutting.git(
                seed, "rev-parse", "HEAD").strip())])
    job = "release-owned" if when in ("in the wait", "while release-owned looks") else "cut"
    if job == "cut":
        assert track.job("release-owned") == "success"
    if "looks" in when:
        happens_at(cutting, ["release", "list"], by_a_person)
    else:
        by_a_person()
    for name in JOBS[JOBS.index(job):]:
        track.job(name)
    assert track.jobs["cut"]["result"] == "failure"
    # main has the entry and nothing tags it: the issue says so now, and what to do
    assert cutting.tags() == [] and cutting.issue().count("no tag: ") == 1, log(track)
    assert "has the entry and the notes of %s, and no tag" % cutting.next in cutting.issue()
    assert "-f dry_run=false" in cutting.issue()
    cutting.cut(event="workflow_dispatch", dry_run=False)
    assert cutting.tags() == [cutting.next] and cutting.issue() is None


def test_a_person_closes_the_release_pull_request(cutting):
    track = Run(cutting)
    for name in JOBS[:6]:
        track.job(name)
    cutting.pull(state="closed")
    for name in ("cut", "report"):
        assert track.job(name) == "success", log(track)
    assert cutting.tags() == [] and cutting.issue() is None and cutting.saved("comments") == []
    assert "is no longer open" in track.jobs["cut"]["log"]


def test_an_answer_that_got_lost_after_the_tag(cutting):
    cutting.save(lost_tag="non-200 OK status code: 502 Bad Gateway")
    track = cutting.cut()
    assert cutting.tags() == [cutting.next] and cutting.issue() is None, log(track)


def test_somebody_tags_it_first(cutting):
    track = Run(cutting)
    for name in JOBS[:6]:
        track.job(name)
    cutting.tag(cutting.next)       # on the main before the merge
    before = cutting.git(cutting.origin, "rev-parse", cutting.next)
    assert track.job("cut") == "success", log(track)
    assert cutting.git(cutting.origin, "rev-parse", cutting.next) == before
    assert cutting.of("bot/release")[0].get("merged") is not True


def test_two_runs_make_one_tag(cutting):
    # both are at the last step: GitHub makes one tag of a name
    first = cutting.cut(jobs=JOBS[:6])
    second = Run(cutting)
    second.jobs.update(first.jobs)
    assert first.job("cut") == "success" and cutting.tags() == [cutting.next]
    before = cutting.git(cutting.origin, "rev-parse", cutting.next)
    second.job("cut")
    assert cutting.tags() == [cutting.next]
    assert cutting.git(cutting.origin, "rev-parse", cutting.next) == before


def writes(cutting, since):
    """What was asked of GitHub since then that changes something."""
    return [call for call in cutting.saved("calls")[since:] if call[0] not in ("GET", "issue")]


def test_a_new_attempt_of_an_old_run_writes_nothing(cutting):
    # "Re-run failed jobs": the outputs of the jobs before are the ones of the first attempt
    track = Run(cutting)
    for name in JOBS[:4]:
        track.job(name)
    track.attempt, calls = 2, len(cutting.saved("calls"))
    assert track.job("release-pull-request") == "failure", log(track)
    assert writes(cutting, calls) == [] and cutting.of("bot/release") == []
    track.attempt = 1
    for name in JOBS[4:6]:
        track.job(name)
    track.attempt, calls = 2, len(cutting.saved("calls"))
    assert track.job("cut") == "failure" and cutting.tags() == []
    assert writes(cutting, calls) == [] and cutting.of("bot/release")[0]["state"] == "open"
    track.job("report")
    assert "a new attempt of an older run" in cutting.issue() and "-f dry_run=false" in cutting.issue()


@pytest.mark.parametrize("before", NEW_JOBS[1:])
@pytest.mark.parametrize("attempt", [1, 2])
def test_a_switch_that_is_off_by_now_writes_nothing(cutting, before, attempt):
    track = Run(cutting)
    for name in JOBS[:JOBS.index(before)]:
        track.job(name)
    cutting.cuts_on_main("report-only")
    track.attempt, calls = attempt, len(cutting.saved("calls"))
    for name in JOBS[JOBS.index(before):]:
        assert track.job(name) == "success", log(track)
    assert writes(cutting, calls) == [] and cutting.tags() == [] and cutting.issue() is None
    assert "`autoCut` in " in track.jobs["cut"]["log"] or before == "release-pull-request"


# --- main moves -------------------------------------------------------------------------------------
@pytest.mark.parametrize("before", ["release-owned", "cut"])
def test_a_change_that_ships_comes_before_the_merge(cutting, before):
    track = Run(cutting)
    for name in JOBS[:JOBS.index(before)]:
        track.job(name)
    new = cutting.ship()
    for name in JOBS[JOBS.index(before):]:
        track.job(name)
    assert cutting.tags() == [] and cutting.issue() is not None
    # the next run makes the files again, with it
    cutting.cut()
    assert cutting.tags() == [cutting.next] and cutting.issue() is None
    assert "`%s`" % new in cutting.show("docs/release-notes/%s.md" % cutting.next)
    assert cutting.entries().count(cutting.next) == 1


def moves_at_the_merge(cutting, change_it):
    """What ``change_it`` does to main happens in the second before the merge."""
    happens_at(cutting, ["pr", "merge"], change_it)


def test_a_change_that_ships_comes_in_the_second_before_the_merge(cutting):
    track, new = Run(cutting), []
    for name in JOBS[:6]:
        track.job(name)
    moves_at_the_merge(cutting, lambda: new.append(cutting.ship()))
    assert track.job("cut") == "failure"
    track.job("report")
    # GitHub merged it, main has both, and the notes miss one: no tag
    assert cutting.of("bot/release")[0]["merged"] is True and cutting.tags() == []
    assert "may miss a change" in cutting.issue()
    track = cutting.cut()
    assert cutting.tags() == [cutting.next] and cutting.issue() is None, log(track)
    assert "`%s`" % new[0] in cutting.show("docs/release-notes/%s.md" % cutting.next)
    assert cutting.entries().count(cutting.next) == 1 and len(cutting.of("bot/release")) == 2


def test_the_switch_goes_off_in_the_second_before_the_merge(cutting):
    track = Run(cutting)
    for name in JOBS[:6]:
        track.job(name)
    moves_at_the_merge(cutting, lambda: cutting.cuts_on_main("report-only"))
    assert track.job("cut") == "failure" and cutting.tags() == []
    track.job("report")
    # main has the entry: red at once, and in each run until somebody did something
    for _ in range(2):
        assert "has the entry and the notes of %s, and no tag: `autoCut`" % cutting.next in \
            cutting.issue()
        track = cutting.cut()
        assert results(track) == ["failure"] + ["skipped"] * 3, log(track)
    cutting.cuts_on_main("cluster-patch")
    cutting.cut()
    assert cutting.tags() == [cutting.next] and cutting.issue() is None


@pytest.mark.parametrize("when", ["release-pull-request", "release-owned", "in the wait", "cut",
                                  "at the merge"])
@pytest.mark.parametrize("path", ["docs/x.md", LADDER])
def test_a_change_that_ships_nothing_does_not_stop_it(cutting, when, path):
    def change_it():
        cutting.pull_seed()
        text = cutting.show(LADDER) if path == LADDER else ""
        cutting.commit_on_main(**{path: text + "A word more.\n"})
    track = Run(cutting)
    at = {"in the wait": "release-owned", "at the merge": "cut"}.get(when, when)
    for name in JOBS[:JOBS.index(at)]:
        track.job(name)
    if when == "in the wait":
        # the checks run, and a minute later main has something new and they are green
        green, old = cutting.saved("checks"), cutting.git(cutting.origin, "rev-parse", "main").strip()
        change_it()
        new = cutting.git(cutting.origin, "rev-parse", "main").strip()
        cutting.git(cutting.origin, "update-ref", "refs/heads/main", old)
        cutting.save(checks=dict.fromkeys(green, ""), later=[{"checks": green, "main": new}])
    elif when == "at the merge":
        moves_at_the_merge(cutting, change_it)
    else:
        change_it()
    for name in JOBS[JOBS.index(at):]:
        assert track.job(name) == "success", log(track)
    assert cutting.tags() == [cutting.next] and cutting.issue() is None, log(track)
    assert "A word more.\n" in cutting.show(path, cutting.next)
    assert "(automatic)" in cutting.show(LADDER, cutting.next)


def test_a_change_that_ships_comes_in_the_wait(cutting):
    track = Run(cutting)
    for name in JOBS[:5]:
        track.job(name)
    green, old = cutting.saved("checks"), cutting.git(cutting.origin, "rev-parse", "main").strip()
    cutting.ship()
    new = cutting.git(cutting.origin, "rev-parse", "main").strip()
    cutting.git(cutting.origin, "update-ref", "refs/heads/main", old)
    cutting.save(checks=dict.fromkeys(green, ""), later=[{"checks": green, "main": new}])
    for name in JOBS[5:]:
        track.job(name)
    # the job that judges sees it: it looks at main as it is after the wait
    assert "is not what the bot writes today" in track.jobs["release-owned"]["log"], log(track)
    assert cutting.tags() == [] and "is not what the bot writes today" in cutting.issue()
    cutting.cut()
    assert cutting.tags() == [cutting.next] and cutting.issue() is None


def test_github_does_not_know_the_merge_of_the_pins_yet(cutting):
    # it has no pull request in the first seconds: that is not a change without a class
    track = Run(cutting)
    for name in JOBS[:3]:
        track.job(name)
    merge = cutting.git(cutting.origin, "rev-parse", "main").strip()
    cutting.save(unknown={merge: 1})
    for name in JOBS[3:]:
        assert track.job(name) == "success", log(track)
    assert "does not know the pull request of %s yet" % merge[:7] in track.jobs["release"]["log"]
    assert cutting.tags() == [cutting.next]


# --- somebody else ------------------------------------------------------------------------------------
def test_the_commit_of_a_person_on_the_bots_branch(cutting):
    cutting.cut(jobs=JOBS[:5])
    tree = cutting.path / "person"
    cutting.git(cutting.path, "clone", "--quiet", "--branch", "bot/release", cutting.origin, tree)
    (tree / "mine").write_text("x")
    cutting.commit(tree, "bot/release")
    head = cutting.git(cutting.origin, "rev-parse", "bot/release")
    track = cutting.cut()
    assert track.jobs["release-pull-request"]["result"] == "failure"
    assert cutting.git(cutting.origin, "rev-parse", "bot/release") == head
    assert cutting.tags() == [] and "not the release bot's any more" in cutting.issue()
    assert "waits for a human" in cutting.saved("comments")[-1]


@pytest.mark.parametrize("there", ["nothing", "the branch of a closed one", "an open one"])
@pytest.mark.parametrize("moment", MOMENTS)
def test_a_push_of_a_person_a_moment_before_the_release_files_is_not_lost(cutting, there, moment):
    cutting.ship()
    if there != "nothing":
        cutting.cut(jobs=JOBS[:5], patch=0)
        cutting.ship(801, component="metallb")      # so that the bot writes them again
    if there == "the branch of a closed one":
        cutting.close()
    theirs = race(cutting, "bot/release", "main" if there == "nothing" else "bot/release", moment)
    before = [(pull["ref"], pull["state"]) for pull in cutting.pulls()]
    track = cutting.cut(patch=0)
    assert results(track, "release", "release-pull-request") == ["success", "failure"], log(track)
    assert refused("bot/release") in cutting.issue(), log(track)
    assert cutting.at("bot/release") == theirs and cutting.tags() == []
    assert [(pull["ref"], pull["state"]) for pull in cutting.pulls()] == before


def test_a_push_of_a_person_while_the_bot_closes_the_release_pull_request(cutting):
    cutting.cut(jobs=JOBS[:5])
    [old] = cutting.of("bot/release")
    cutting.tag(cutting.next + "-rc.1")
    theirs, comments = race(cutting, "bot/release", "bot/release"), cutting.saved("comments")
    track = cutting.cut(patch=0)
    assert track.jobs["release-pull-request"]["result"] == "failure", log(track)
    assert cutting.at("bot/release") == theirs and refused("bot/release") in cutting.issue()
    assert cutting.of("bot/release") == [old]
    assert not [said for said in cutting.saved("comments") if "closes this" in said], comments


@pytest.mark.parametrize("closed", [False, True])
@pytest.mark.parametrize("name", LOOK_ALIKES)
def test_what_only_looks_like_the_bots_is_never_lost(cutting, name, closed):
    cutting.cut(jobs=JOBS[:5])
    theirs = look_alike(cutting, name, "bot/release")
    if closed:
        cutting.close()
    track = cutting.cut()
    assert cutting.at("bot/release") == theirs, log(track)
    if closed:
        assert results(track) == ["success"] * 4 and cutting.tags() == [cutting.next], log(track)
        assert cutting.pulls()[-1]["ref"] == "bot/release.2"
    else:
        assert track.jobs["release-pull-request"]["result"] == "failure" and cutting.tags() == []
        assert ("does not list" if "not list" in name else theirs[:7]) in cutting.issue(), log(track)


def test_after_a_persons_commit_the_next_ones_come_from_other_branches(cutting):
    both_open(cutting)
    theirs = {}
    for branch in ("bot/cluster-track", "bot/release"):
        theirs[branch] = cutting.persons_commit(branch)
    cutting.save(pulls=[dict(pull, state="closed") for pull in cutting.pulls()])
    track = cutting.cut(patch=2)
    assert results(track, *JOBS) == ["success"] * 8, log(track)
    assert "`bot/cluster-track` has work of a person" in track.jobs["pull-request"]["log"]
    assert "`bot/release` has work of a person" in track.jobs["release-pull-request"]["log"]
    # what they wrote is there, and in no release
    assert {branch: cutting.at(branch) for branch in cutting.branches()} == theirs
    assert cutting.tags() == [cutting.next] and cutting.issue() is None
    assert "mine" not in cutting.git(cutting.origin, "ls-tree", "--name-only", cutting.next).split()
    # the waits, the judges and the merges looked at the later ones
    assert [(pull["ref"], pull.get("merged", False)) for pull in cutting.pulls()[-2:]] == [
        ("bot/cluster-track.2", True), ("bot/release.2", True)]
    merges = cutting.git(cutting.origin, "log", "-2", "--first-parent", "--format=%s", "main")
    assert [line.partition(" from ")[2] for line in merges.splitlines()] == [
        "gpillon/bot/release.2", "gpillon/bot/cluster-track.2"]
    # the branches that are left are no release that somebody prepares
    cutting.save(latest=cutting.next, releases=cutting.saved("releases") + [cutting.release(cutting.next)])
    track = cutting.cut(patch=2)
    assert "Nothing is cut: main has nothing" in track.jobs["release"]["log"], log(track)
    assert cutting.issue() is None


def test_a_stranger_on_the_bots_branches_stops_nothing(cutting):
    # anybody can open a pull request from a branch that is there
    strangers = {"bot/cluster-track": 666, "bot/release": 667}
    old = cutting.git(cutting.origin, "-c", "author.name=x", "-c", "author.email=" + BOT_EMAIL, "-c",
                      "committer.name=x", "-c", "committer.email=" + WEB_FLOW, "commit-tree",
                      "main^{tree}", "-p", "main", "-m", "an old one of the bot").strip()
    for branch in strangers:
        cutting.git(cutting.origin, "branch", branch, old)
    cutting.save(signed=[old], pulls=[
        {"number": number, "ref": branch, "state": "open", "title": "x", "body": "y",
         "user": {"login": "somebody"}} for branch, number in strangers.items()])
    track = cutting.cut()
    # red, with all the work done
    assert results(track, *JOBS) == ["failure"] + ["success"] * 3 + ["failure"] + ["success"] * 3, log(track)
    assert cutting.tags() == [cutting.next]
    assert [pull["ref"] for pull in cutting.pulls() if pull.get("merged")] == [
        "bot/cluster-track.2", "bot/release.2"]
    for branch, number in strangers.items():
        assert "close #%d and delete its branch `%s`" % (number, branch) in cutting.issue()


@pytest.mark.parametrize("branch", ["bot/release", "bot/release.2"])
def test_a_person_stops_the_release_pull_request(cutting, branch):
    cutting.cut(jobs=JOBS[:5])
    if branch != "bot/release":
        cutting.persons_commit("bot/release")
        cutting.close()
        cutting.cut(jobs=JOBS[:5])
    assert cutting.pull()["ref"] == branch
    cutting.save(pulls=cutting.pulls()[:-1] + [dict(cutting.pulls()[-1], labels=[{"name": "hold"}])])
    # it does nothing, and that is no failure
    track = cutting.cut()
    assert results(track) == ["success"] * 4, log(track)
    assert "Somebody stopped #" in track.jobs["cut"]["log"]
    assert cutting.tags() == [] and cutting.issue() is None
    assert "Somebody stopped this" in cutting.saved("comments")[-1]
    # after two weeks it may be a label that he forgot
    cutting.save(pulls=cutting.pulls()[:-1] + [dict(cutting.pulls()[-1], events=[
        {"event": "labeled", "label": {"name": "hold"}, "created_at": "2026-01-02T03:04:05Z"}])])
    track = cutting.cut()
    assert results(track, "release-owned", "cut") == ["failure"] * 2 and cutting.tags() == []
    assert cutting.issue().count("has the label `hold` since 2026-01-02. ") == 1, log(track)
    # it is kept up to date, and goes on when the person takes the label off
    cutting.save(pulls=cutting.pulls()[:-1] + [dict(cutting.pulls()[-1], labels=[])])
    cutting.cut()
    assert cutting.tags() == [cutting.next] and cutting.issue() is None


def by_pull(cutting, author="gpillon"):
    """An open release pull request, from a branch that a person pushed."""
    tree = cutting.path / "person"
    cutting.git(cutting.path, "clone", "--quiet", cutting.origin, tree)
    text = (tree / RELEASES).read_text()
    (tree / RELEASES).write_text(text.replace(
        "\nreleases:\n", "\n  - version: %s\n    imageRelease: v2.8.0\n    notes: x\n\nreleases:\n"
        % cutting.next, 1))
    cutting.commit(tree, "fix/by-hand")
    cutting.save(pulls=cutting.pulls() + [{"number": 700, "ref": "fix/by-hand", "state": "open",
                                           "user": author and {"login": author}}])


BY_HAND = {
    "a pull request": by_pull,
    "a release branch": lambda c: c.git(c.origin, "branch", "release/" + c.next, "main"),
    "a rehearsal": lambda c: c.tag(c.next + "-rc.1"),
    "a draft": lambda c: c.save(releases=c.saved("releases") + [c.release(c.next, draft=True)]),
}


@pytest.mark.parametrize("name", BY_HAND)
def test_a_release_that_a_person_makes_goes_first(cutting, name):
    cutting.ship()
    cutting.switch_on_main("report-only")
    BY_HAND[name](cutting)
    before = cutting.git(cutting.origin, "for-each-ref"), cutting.pulls()
    track = Run(cutting)
    track.jobs["merge"] = {"result": "success", "outputs": {}, "log": ""}
    for job in NEW_JOBS:
        track.job(job)
    assert cutting.tags() in ([], [cutting.next + "-rc.1"]), log(track)
    if name == "a draft":       # only the bot's token sees it, right before the merge
        assert results(track) == ["success"] * 4, log(track)
        assert "is a draft release on GitHub" in track.jobs["cut"]["log"]
        assert cutting.of("bot/release")[0]["state"] == "open"
    else:
        assert results(track) == ["success"] + ["skipped"] * 3
        assert cutting.pulls() == before[1]
        assert "Waits: " in track.jobs["release"]["log"]


def test_a_draft_that_a_cancelled_build_left_is_told_after_four_weeks(cutting):
    cutting.ship()
    cutting.save(releases=cutting.saved("releases") + [
        cutting.release(cutting.next, draft=True, changed="2026-01-02T03:04:05Z")])
    track = cutting.cut()
    assert cutting.tags() == [] and results(track, "cut") == ["failure"], log(track)
    assert "%s is a draft release on GitHub" % cutting.next in cutting.issue()
    assert "(since 2026-01-02)" in cutting.issue()
    # a person deletes it, and the next run ends what this one began
    cutting.save(releases=cutting.saved("releases")[:-1])
    cutting.cut()
    assert cutting.tags() == [cutting.next] and cutting.issue() is None


def test_nothing_is_cut_after_a_release_that_was_taken_back(cutting):
    # the newest release was Latest, and the one before it is Latest again
    bad, before = cutting.latest, sorted(
        (each["tagName"] for each in cutting.saved("releases") if versions.release_key(each["tagName"])),
        key=versions.release_key)[-2]
    cutting.save(latest=before, releases=[dict(each, isPrerelease=each["tagName"] == bad)
                                          for each in cutting.saved("releases")],
                 records=[bad])
    text = cutting.show(RELEASES)
    cutting.commit_on_main(**{RELEASES: text.replace(
        "  - version: %s\n" % bad, "  - version: %s\n    blocked: true\n" % bad, 1)})
    cutting.ship()
    track = cutting.cut()
    assert cutting.tags() == [] and cutting.of("bot/release") == [], log(track)
    assert results(track) == ["failure"] + ["skipped"] * 3
    # a minor has its own words, and this repository's newest release can be one
    assert ("%s is published already and is higher" if given_up.is_minor(bad) else
            "%s was Latest and was taken back") % bad in cutting.issue()


def test_the_facts_of_an_earlier_run_are_gone_when_github_does_not_answer(cutting):
    cutting.cut(jobs=JOBS[:5])      # with an open pull request of the bot
    cutting.save(releases=cutting.saved("releases") + [
        cutting.release("v99.0.0", draft=True, changed="2026-0%d-02T03:04:05Z" % month) for month in (3, 1)])
    tree, facts = cutting.path / "by-hand", cutting.path / "facts"
    cutting.git(cutting.path, "clone", "--quiet", cutting.origin, tree)
    commit = cutting.git(tree, "rev-parse", "HEAD").strip()

    def fetch(*parts):
        return subprocess.run(
            ["bash", tree / "bootc/upgrade/cut-facts.sh", facts, *parts], cwd=tree,
            env=dict(cutting.env, GH_TOKEN="app-token"), capture_output=True, text=True,
            check=False)

    def files():
        return {str(path.relative_to(facts)) for path in facts.rglob("*") if path.is_file()}
    fetch("notes", "pull", "commit", commit)
    assert {"releases.json", "pulls.json", "draft-dates.json", "charts/plan.json", "upstream.json",
            "platforms.json", "classify-cluster.json", "pull/pull.json", "pull/merged-diff",
            "commit.json", "commit/" + RELEASES} <= files()
    # of two drafts with one name the newer change counts
    assert json.loads((facts / "draft-dates.json").read_text()) == {"v99.0.0": "2026-03-02T03:04:05Z"}
    for name in files():
        os.utime(facts / name, (0, 0))
    (cutting.path / "bin" / "gh").write_text("#!/bin/bash\necho 'HTTP 502' >&2\nexit 1\n")
    cutting.git(tree, "remote", "set-url", "origin", cutting.path / "nowhere")
    # without the parts: what this run does not ask for is not there from the last one either
    assert fetch().returncode == 1
    assert [name for name in files() if (facts / name).stat().st_mtime == 0] == []
    assert "head.json" in files() and not files() & {
        "releases.json", "pulls.json", "draft-dates.json", "tag-dates.json", "upstream.json"}


def test_an_old_release_pull_request_is_closed_when_a_person_goes_first(cutting):
    cutting.cut(jobs=JOBS[:5])
    [old] = cutting.of("bot/release")
    cutting.tag(cutting.next + "-rc.1")
    track = cutting.cut(patch=0)
    assert results(track) == ["success", "success", "skipped", "skipped"], log(track)
    [old] = cutting.of("bot/release")
    assert old["state"] == "closed" and "The release bot closes this" in cutting.saved("comments")[-1]
    assert "bot/release" not in cutting.git(cutting.origin, "branch") and cutting.issue() is None
    # there is nothing to close any more, and later it opens a new one
    assert results(cutting.cut(patch=0)) == ["success"] + ["skipped"] * 3
    cutting.git(cutting.origin, "tag", "-d", cutting.next + "-rc.1")
    cutting.cut(patch=0)
    assert cutting.tags() == [cutting.next] and len(cutting.of("bot/release")) == 2


def test_a_strangers_pull_request_stops_nothing(cutting):
    # from a fork anybody can open one, with any version, on a branch with any name
    tree = cutting.path / "person"
    cutting.git(cutting.path, "clone", "--quiet", cutting.origin, tree)
    text = (tree / RELEASES).read_text()
    (tree / RELEASES).write_text(text.replace(
        "\nreleases:\n", "\n  - version: foo\n    imageRelease: v2.8.0\n    notes: x\n\nreleases:\n", 1))
    cutting.commit(tree, "bot/release")
    cutting.git(cutting.origin, "update-ref", "refs/heads/release/x", "bot/release")
    cutting.git(cutting.origin, "update-ref", "-d", "refs/heads/bot/release")
    head = cutting.git(tree, "rev-parse", "HEAD").strip()
    cutting.save(pulls=[{"number": 700 + n, "ref": ref, "state": "open", "sha": head, "fork": "evil/k4all",
                         "user": {"login": "evil"}, "created_at": "2026-01-01T00:00:00Z"}
                        for n, ref in enumerate(("bot/release", "release/" + cutting.next, "x"))])
    cutting.git(cutting.origin, "branch", "release-notes-typo", "main")
    track = cutting.cut()
    assert results(track) == ["success"] * 4 and cutting.tags() == [cutting.next], log(track)
    assert cutting.issue() is None


def test_a_stranger_who_opens_one_from_a_branch_of_this_repository_stops_nothing(cutting):
    by_pull(cutting, "somebody")
    track = cutting.cut()
    assert results(track) == ["success"] * 4 and cutting.tags() == [cutting.next], log(track)
    assert track.jobs["release"]["log"].count("Left out: #700 is") == 1 and cutting.issue() is None


# one before and one after `gpillon`: the script asks in the order of the names
@pytest.mark.parametrize("stranger", ["aa-stranger", "zz-stranger"])
def test_what_one_author_may_do_counts_only_for_his_own(cutting, stranger):
    cutting.ship()
    by_pull(cutting)
    cutting.git(cutting.origin, "branch", "fix/strange", "fix/by-hand")
    cutting.save(pulls=cutting.pulls() + [{"number": 701, "ref": "fix/strange", "state": "open",
                                           "user": {"login": stranger}}])
    track = Run(cutting)
    track.jobs["merge"] = {"result": "success", "outputs": {}, "log": ""}
    track.job("release")
    said = track.jobs["release"]["log"]
    assert results(track, "release") == ["success"] and "Nothing is cut now" in said, log(track)
    assert "#700 is an open release pull request" in said and "Left out: #700" not in said
    assert said.count("Left out: #701 is") == 1


# GitHub gives no answer, it does not know the author any more, or it is an App, of which it
# says "none" also when it can write
@pytest.mark.parametrize("author", ["somebody", None, "another[bot]"])
def test_one_whose_author_nobody_knows_goes_first(cutting, author):
    cutting.save(may={"somebody": None})
    cutting.ship()
    by_pull(cutting, author)
    track = Run(cutting)
    track.jobs["merge"] = {"result": "success", "outputs": {}, "log": ""}
    track.job("release")
    said = track.jobs["release"]["log"]
    assert results(track, "release") == ["success"] and "Nothing is cut now" in said, log(track)
    assert "GitHub does not say whether its author can write" in said and "Left out" not in said


@pytest.mark.parametrize("who, tagged", [
    ("Co-authored-by: Somebody <me@example.org>", False),
    ("co-authored-by: Somebody", False),
    ("Reviewed by somebody", True)])
def test_a_squash_with_the_work_of_a_person_is_the_persons(cutting, who, tagged):
    cutting.cut(jobs=JOBS[:5])
    [pull] = cutting.of("bot/release")
    # GitHub names the one who opened it as the author, whoever wrote the lines
    seed, notes = cutting.path / "seed", "docs/release-notes/%s.md" % cutting.next
    cutting.pull_seed()
    cutting.git(seed, "fetch", "--quiet", cutting.origin, "bot/release")
    cutting.git(seed, "checkout", "--quiet", "FETCH_HEAD", "--", RELEASES, LADDER, notes)
    if not tagged:
        (seed / notes).write_text((seed / notes).read_text() + "\nRead this first.\n")
    cutting.git(seed, "add", "-A")
    cutting.git(seed, "-c", "user.name=GitHub", "-c", "user.email=noreply@github.com", "commit",
                "--quiet", "--author", "bot <%s>" % BOT_EMAIL, "-m", "x (#301)\n\n---------\n\n" + who)
    cutting.git(seed, "push", "--quiet", cutting.origin, "HEAD:refs/heads/main")
    cutting.git(cutting.origin, "update-ref", "-d", "refs/heads/bot/release")
    cutting.save(pulls=cutting.pulls()[:-1] + [dict(
        pull, state="closed", merged=True, sha="e" * 40,
        merge_commit_sha=cutting.git(seed, "rev-parse", "HEAD").strip())])
    main = cutting.git(cutting.origin, "rev-parse", "main")
    track = cutting.cut(patch=0)
    assert cutting.tags() == ([cutting.next] if tagged else []), log(track)
    if tagged:
        return
    # nothing is written over it, and each run says that somebody has to tag it: he may not know
    for _ in range(2):
        assert cutting.git(cutting.origin, "rev-parse", "main") == main
        assert "The release bot began that release and does not end it" in cutting.issue()
        assert "Tag %s on main" % cutting.next in cutting.issue()
        cutting.cut(patch=0)
    cutting.tag(cutting.next)
    cutting.cut(patch=0)
    assert cutting.issue() is None


def test_the_row_of_the_table_is_always_the_bots(cutting):
    cutting.save(no_tag="gh: Service unavailable (HTTP 503)")
    cutting.cut()
    cutting.save(no_tag=None)
    cutting.pull_seed()
    cutting.commit_on_main(**{LADDER: cutting.show(LADDER).replace(
        "%s (automatic)" % cutting.next, "%s (by me)" % cutting.next)})
    cutting.cut(patch=0)
    assert "%s (automatic)" % cutting.next in cutting.show(LADDER, cutting.next)


def test_a_word_that_a_person_changes_after_a_failed_tag_does_not_close_the_issue(cutting):
    cutting.save(no_tag="gh: Service unavailable (HTTP 503)")
    cutting.cut()
    assert "no tag: " in cutting.issue()
    cutting.save(no_tag=None)
    cutting.pull_seed()
    notes = "docs/release-notes/%s.md" % cutting.next
    cutting.commit_on_main(**{notes: cutting.show(notes) + "A word more.\n"})
    cutting.ship()
    for _ in range(2):
        track = cutting.cut(patch=0)
        assert results(track) == ["failure"] + ["skipped"] * 3 and cutting.tags() == []
        assert "Tag %s on main" % cutting.next in cutting.issue(), log(track)


# Once for all tests: over midnight a second look would give another day. The programs look
# themselves, so each limit in days needs a day of room.
STARTED = datetime.datetime.now(datetime.timezone.utc)


def ago(days):
    return (STARTED - datetime.timedelta(days=days)).strftime("%Y-%m-%d")


def on(day):
    return dict.fromkeys(("GIT_AUTHOR_DATE", "GIT_COMMITTER_DATE"), day + "T10:00:00+0100")


@pytest.mark.parametrize("more", [0, 4])
def test_the_run_leaves_since_when_a_person_prepares_a_release(cutting, more):
    cutting.ship()
    cutting.switch_on_main("report-only")
    tree, env = cutting.path / "person", cutting.env
    cutting.git(cutting.path, "clone", "--quiet", cutting.origin, tree)

    def commit(day, *more):
        cutting.env = dict(env, **on(day))
        cutting.git(tree, "-c", "user.name=x", "-c", "user.email=me@example.org", *(
            more or ("commit", "--quiet", "--allow-empty", "-a", "-m", "x")))
        cutting.env = env
    # a branch, since its first own commit
    cutting.git(tree, "switch", "--quiet", "-c", "release/v9.9.9")
    commit(ago(26 + more))
    commit(ago(20))
    # an entry, since its merge into main, and not since somebody wrote it
    cutting.git(tree, "switch", "--quiet", "-c", "fix/x", "main")
    text = (tree / RELEASES).read_text()
    (tree / RELEASES).write_text(text.replace(
        "\nreleases:\n", "\n  - version: %s\n    imageRelease: v2.8.0\n    notes: x\n\nreleases:\n"
        % cutting.next, 1))
    commit(ago(25))
    cutting.git(tree, "switch", "--quiet", "main")
    commit(ago(6 + more), "merge", "--quiet", "--no-ff", "-m", "x", "fix/x")
    # a branch with no commit of its own, since the one that it is on
    cutting.git(tree, "branch", "release/v9.9.10")
    (tree / RELEASES).write_text((tree / RELEASES).read_text() + "# later\n")
    commit(ago(3))
    cutting.git(tree, "push", "--quiet", cutting.origin, "main", "release/v9.9.9", "release/v9.9.10")
    track = cutting.cut()
    decision = json.loads((track.artifacts / "release/decision.json").read_text())
    found = {each["why"]: each["since"] for each in decision["waits"]}
    [new] = [since for why, since in found.items() if "`release/v9.9.10`" in why]
    assert new == ago(6 + more) + "T09:00:00Z"
    if more:        # 10 and 30 days: somebody has to look at both
        assert decision["action"] == "stop" and len(found) == 1, log(track)
        for text in ("lists %s, which has no tag" % cutting.next, "the branch `release/v9.9.9` is there"):
            assert text in cutting.issue()
        assert "(since %s)\n" % ago(30) in cutting.issue() and "(since %s)\n" % ago(10) in cutting.issue()
        return
    assert decision["action"] == "wait" and cutting.issue() is None, log(track)
    [entry] = [since for why, since in found.items() if "lists " + cutting.next in why]
    [branch] = [since for why, since in found.items() if "`release/v9.9.9`" in why]
    assert (entry, branch) == (ago(6) + "T09:00:00Z", ago(26) + "T09:00:00Z")
    assert "(since %s)" % ago(26) in track.jobs["release"]["log"]


@pytest.mark.parametrize("days", [26, 29])
def test_a_change_that_needs_a_node_patch_is_red_after_four_weeks(cutting, days):
    (cutting.path / "seed/bootc/upgrade/changes").mkdir(exist_ok=True)
    cutting.commit_on_main(**{"bootc/upgrade/changes/801.yaml": "class: node\npreReboot: false\n"})
    cutting.ship(801, author="gpillon")
    cutting.save(pulls=[dict(pull, merged_at=ago(days) + "T00:00:00Z") if pull["number"] == 801 else pull
                        for pull in cutting.pulls()])
    cutting.switch_on_main("report-only")
    track = cutting.cut()
    assert "#801 is `class: node`" in track.jobs["release"]["log"] and cutting.tags() == []
    if days == 26:
        assert cutting.issue() is None, log(track)
    else:
        assert "Make that release, or take #801 out of main again (since %s)" % ago(29) in cutting.issue()


def test_a_job_that_died_reaches_the_issue(cutting):
    track = Run(cutting)
    for name in JOBS[:4]:
        track.job(name)
    track.jobs["release-pull-request"] = {"result": "failure", "outputs": {}, "log": ""}
    shutil.rmtree(cutting.path / "artifacts" / "release-owned", ignore_errors=True)
    track.jobs["release-owned"] = {"result": "failure", "outputs": {}, "log": ""}
    track.jobs["cut"] = {"result": "skipped", "outputs": {}, "log": ""}
    track.job("report")
    for name in ("release-pull-request", "release-owned"):
        assert "no verdict in verdict-%s.json" % name in cutting.issue()
    assert "verdict-cut.json" not in cutting.issue()


def test_nothing_of_a_pull_request_is_run(cutting):
    # the job that judges runs main's scripts
    cutting.cut(jobs=JOBS[:5])
    tree = cutting.path / "person"
    cutting.git(cutting.path, "clone", "--quiet", "--branch", "bot/release", cutting.origin, tree)
    (tree / "bootc/upgrade/cut-facts.sh").write_text("touch %s\n" % (cutting.path / "ran"))
    cutting.commit(tree, "bot/release")
    track = cutting.cut()
    assert not (cutting.path / "ran").exists() and cutting.tags() == []
    assert json.loads(track.jobs["release-owned"]["outputs"]["decision"])["merge"] is False


# --- a node patch that waits for its promotion -----------------------------------------------------
def merges(cutting, ref):
    """A person merges the open pull request of ``ref``."""
    [pull] = [each for each in cutting.of(ref) if each["state"] == "open"]
    head, seed = cutting.git(cutting.origin, "rev-parse", ref).strip(), cutting.path / "seed"
    cutting.pull_seed()
    cutting.git(seed, "fetch", "--quiet", cutting.origin, head)
    cutting.git(seed, "-c", "user.name=x", "-c", "user.email=me@example.org", "merge", "--quiet",
                "--no-ff", "-m", "x", head)
    cutting.git(seed, "push", "--quiet", cutting.origin, "HEAD:refs/heads/main")
    cutting.git(cutting.origin, "update-ref", "-d", "refs/heads/" + ref)
    merged = dict(pull, state="closed", merged=True, sha=head,
                  merge_commit_sha=cutting.git(seed, "rev-parse", "HEAD").strip())
    cutting.save(pulls=[merged if each["number"] == pull["number"] else each for each in cutting.pulls()])


def node_patch(cutting, prerelease=True):
    """A person makes the next release, a node patch of two changes of the release manifest.
    Its release commit deletes the change files, and it is a candidate now."""
    version, seed = cutting.next, cutting.path / "seed"
    changes = seed / "bootc/upgrade/changes"
    for number, release_class in ((801, "node"), (802, "cluster")):
        cutting.pull_seed()
        changes.mkdir(exist_ok=True)
        cutting.commit_on_main(**{"bootc/upgrade/changes/%d.yaml" % number:
                                  "class: %s\npreReboot: false\n" % release_class})
        cutting.ship(number, author="gpillon")
    cutting.pull_seed()
    shutil.rmtree(changes)
    text, before = (seed / RELEASES).read_text(), cutting.graph["releases"][-1]["version"]
    last = text[text.index("  - version: %s\n" % before):]
    cutting.commit_on_main(**{RELEASES: text + "\n" + re.sub(
        "(?m)^    minFrom: .*$", "    minFrom: " + before, last.replace(before, version, 1).replace(
            "kind: minor", "kind: patch"))})
    sha = cutting.git(cutting.origin, "rev-parse", "main").strip()
    cutting.save(pulls=cutting.pulls() + [{"number": 803, "ref": "x", "state": "closed", "merged": True,
                                           "sha": sha, "merge_commit_sha": sha, "user": {"login": "gpillon"}}])
    cutting.tag(version)
    cutting.save(releases=cutting.saved("releases") + [cutting.release(version, prerelease=prerelease)])
    return version


@pytest.mark.parametrize("on", [True, False])
def test_while_a_node_patch_waits_the_track_opens_its_pull_request_and_no_more(cutting, on):
    if not on:
        cutting.cuts_on_main("report-only")
        cutting.pull_seed()
        cutting.switch_on_main("report-only")
    version = node_patch(cutting)
    by_hand = {"event": "workflow_dispatch", "dry_run": False}
    track = cutting.cut(**by_hand)
    assert results(track, *JOBS) == ["success"] * 4 + ["skipped"] * 3 + ["success"], log(track)
    # the pull request with the new pins is there, and waits
    [pull] = cutting.of("bot/cluster-track")
    assert pull["state"] == "open" and cutting.issue() is None and cutting.tags() == []
    [said] = cutting.saved("comments")
    assert "the release %s is on its way" % version in said
    for text in ("in %s, which is not the Latest release yet: #801, #802",
                 "Waits: the release %s is on its way"):
        assert text % version in track.jobs["release"]["log"]
    # a person merges it: nothing is cut, and nobody has to do anything
    merges(cutting, "bot/cluster-track")
    track = cutting.cut(patch=1, **by_hand)
    assert results(track, "release", "report") == ["success"] * 2 and cutting.issue() is None, log(track)
    assert "Waits: the release %s is on its way" % version in track.jobs["release"]["log"]
    assert cutting.tags() == [] and cutting.of("bot/release") == []
    # the promotion: now the pins go out, on the image of the node patch
    cutting.save(latest=version, releases=[
        dict(each, isPrerelease=False) for each in cutting.saved("releases")])
    track = cutting.cut(patch=1, **by_hand)
    after = re.sub(r"\d+$", lambda last: str(int(last[0]) + 1), version)
    assert "The next release: " + after in track.jobs["release"]["log"], log(track)
    assert cutting.issue() is None and cutting.tags() == ([after] if on else [])
    if on:
        entry = yaml.safe_load(cutting.show(RELEASES, after))["clusterPatches"][-1]
        assert (entry["version"], entry["imageRelease"]) == (after, version)


def test_a_change_without_a_file_is_red_while_a_node_patch_waits(cutting):
    version = node_patch(cutting)
    cutting.ship(810, author="gpillon")
    track = cutting.cut()
    assert "#810 has no change fragment" in cutting.issue() and cutting.tags() == [], log(track)
    assert "#801" not in cutting.issue() and version not in cutting.issue()
