"""A whole run of the cluster track that cuts a cluster patch (#257): the jobs of
cluster-track.yaml, with the real scripts, on the fake GitHub of the tests of #246 and
#256. The rules alone are in test_release_planner_cut.py."""

import json
import os
import re
import shutil

import pytest
import yaml

from conftest import REPO
from test_release_planner_bot_owned import Merging, Run
from test_release_planner_candidates import RELEASES
from test_release_planner_cluster_track import BOT_EMAIL
from release_planner import versions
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
    def release(version, draft=False, prerelease=False):
        return {"tagName": version, "isDraft": draft, "isPrerelease": prerelease,
                "publishedAt": "2026-12-01T00:00:00Z"}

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
        """One whole run."""
        track = Run(self, patch, **options)
        track.says()
        for name in jobs:
            track.job(name)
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
    return "\n".join("== %s: %s\n%s" % (name, job["result"], job["log"])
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


# {name: (what is there before, how many versions the bump moves, what the run says)}
DRY = {
    "nothing is open": (lambda c: None, 1, "the release bot opens a pull request with this bump"),
    "both are open": (both_open, 2, "the release bot updates #301 with this bump"),
    "nothing is left to move": (both_open, 0, "the release bot closes #301"),
    "a person's work": (with_a_commit_of_a_person, 2, "#301 has work that is not the bot's"),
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


def test_a_person_merges_the_release_pull_request(cutting):
    track = Run(cutting)
    for name in JOBS[:5]:
        track.job(name)
    [pull] = cutting.of("bot/release")
    head = cutting.git(cutting.origin, "rev-parse", "bot/release").strip()
    seed = cutting.path / "seed"
    cutting.pull_seed()
    cutting.git(seed, "fetch", "--quiet", cutting.origin, head)
    cutting.git(seed, "-c", "user.name=x", "-c", "user.email=me@example.org", "merge", "--quiet",
                "--no-ff", "-m", "x", head)
    cutting.git(seed, "push", "--quiet", cutting.origin, "HEAD:refs/heads/main")
    cutting.git(cutting.origin, "update-ref", "-d", "refs/heads/bot/release")
    cutting.save(pulls=cutting.pulls()[:-1] + [dict(pull, state="closed", merged=True, sha=head)])
    track.job("release-owned")
    track.job("cut")
    assert cutting.tags() == []
    cutting.cut()
    assert cutting.tags() == [cutting.next]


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
    track.job("cut")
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


def test_a_new_attempt_of_an_old_run_cuts_nothing(cutting):
    track = Run(cutting)
    for name in JOBS[:6]:
        track.job(name)
    track.attempt = 2
    assert track.job("cut") == "failure" and cutting.tags() == []
    assert cutting.of("bot/release")[0]["state"] == "open"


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


SHIP_AT_THE_MERGE = r"""#!/usr/bin/env python3
# The real fake, and main moves in the second before the merge.
import json, os, subprocess, sys
state = json.load(open(os.environ["STATE"]))
if sys.argv[1:3] == ["pr", "merge"] and "--merge" in sys.argv and state.get("moves"):
    sha = state.pop("moves")
    json.dump(state, open(os.environ["STATE"], "w"))
    subprocess.run(["git", "-C", os.environ["ORIGIN"], "update-ref", "refs/heads/main", sha], check=True)
os.execv(os.path.join(os.path.dirname(sys.argv[0]), "gh.real"), sys.argv)
"""


def test_a_change_that_ships_comes_in_the_second_before_the_merge(cutting):
    track = Run(cutting)
    for name in JOBS[:6]:
        track.job(name)
    old = cutting.git(cutting.origin, "rev-parse", "main").strip()
    new = cutting.ship()
    moved = cutting.git(cutting.origin, "rev-parse", "main").strip()
    cutting.git(cutting.origin, "update-ref", "refs/heads/main", old)
    folder = cutting.path / "bin"
    (folder / "gh").rename(folder / "gh.real")
    (folder / "gh").write_text(SHIP_AT_THE_MERGE)
    (folder / "gh").chmod(0o755)
    cutting.save(moves=moved)
    assert track.job("cut") == "failure"
    track.job("report")
    # GitHub merged it, main has both, and the notes miss one: no tag
    assert cutting.of("bot/release")[0]["merged"] is True and cutting.tags() == []
    assert "may miss a change" in cutting.issue()
    track = cutting.cut()
    assert cutting.tags() == [cutting.next] and cutting.issue() is None, log(track)
    assert "`%s`" % new in cutting.show("docs/release-notes/%s.md" % cutting.next)
    assert cutting.entries().count(cutting.next) == 1 and len(cutting.of("bot/release")) == 2


def test_a_change_that_ships_nothing_does_not_stop_it(cutting):
    track = Run(cutting)
    for name in JOBS[:5]:
        track.job(name)
    cutting.pull_seed()
    cutting.commit_on_main(**{"docs/x.md": "x\n"})
    for name in JOBS[5:]:
        track.job(name)
    assert cutting.tags() == [cutting.next], log(track)
    assert cutting.show("docs/x.md", cutting.next) == "x\n"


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


def test_a_person_stops_the_release_pull_request(cutting):
    cutting.cut(jobs=JOBS[:5])
    cutting.save(pulls=cutting.pulls()[:-1] + [dict(cutting.pulls()[-1], labels=[{"name": "hold"}])])
    cutting.cut()
    assert cutting.tags() == [] and cutting.issue() is None
    assert "Somebody stopped this" in cutting.saved("comments")[-1]
    # it is kept up to date, and goes on when the person takes the label off
    cutting.save(pulls=cutting.pulls()[:-1] + [dict(cutting.pulls()[-1], labels=[])])
    cutting.cut()
    assert cutting.tags() == [cutting.next]


def by_pull(cutting):
    """A person's open release pull request."""
    tree = cutting.path / "person"
    cutting.git(cutting.path, "clone", "--quiet", cutting.origin, tree)
    text = (tree / RELEASES).read_text()
    (tree / RELEASES).write_text(text.replace(
        "\nreleases:\n", "\n  - version: %s\n    imageRelease: v2.8.0\n    notes: x\n\nreleases:\n"
        % cutting.next, 1))
    cutting.commit(tree, "fix/by-hand")
    cutting.save(pulls=cutting.pulls() + [{"number": 700, "ref": "fix/by-hand", "state": "open",
                                           "user": {"login": "gpillon"}}])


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
        assert "is a draft release on GitHub" in track.jobs["cut"]["log"]
        assert cutting.of("bot/release")[0]["state"] == "open"
    else:
        assert results(track) == ["success"] + ["skipped"] * 3
        assert cutting.pulls() == before[1]
        assert "Waits: " in track.jobs["release"]["log"]


def on(day):
    return dict.fromkeys(("GIT_AUTHOR_DATE", "GIT_COMMITTER_DATE"), day + "T10:00:00+0100")


def test_the_run_leaves_since_when_a_person_prepares_a_release(cutting):
    # for whoever shows it: such a release is never red, whatever its age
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
    commit("2026-12-10")
    commit("2026-12-12")
    # an entry, since its merge into main, and not since somebody wrote it
    cutting.git(tree, "switch", "--quiet", "-c", "fix/x", "main")
    text = (tree / RELEASES).read_text()
    (tree / RELEASES).write_text(text.replace(
        "\nreleases:\n", "\n  - version: %s\n    imageRelease: v2.8.0\n    notes: x\n\nreleases:\n"
        % cutting.next, 1))
    commit("2026-12-11")
    cutting.git(tree, "switch", "--quiet", "main")
    commit("2026-12-14", "merge", "--quiet", "--no-ff", "-m", "x", "fix/x")
    (tree / RELEASES).write_text((tree / RELEASES).read_text() + "# later\n")
    commit("2026-12-15")
    cutting.git(tree, "push", "--quiet", cutting.origin, "main", "release/v9.9.9")
    track = cutting.cut()
    decision = json.loads((track.artifacts / "release/decision.json").read_text())
    assert decision["action"] == "wait" and cutting.issue() is None, log(track)
    found = {each["why"]: each["since"] for each in decision["waits"]}
    [entry] = [since for why, since in found.items() if "lists " + cutting.next in why]
    [branch] = [since for why, since in found.items() if "`release/v9.9.9`" in why]
    assert (entry, branch) == ("2026-12-14T09:00:00Z", "2026-12-10T09:00:00Z")
    assert "(since 2026-12-10)" in track.jobs["release"]["log"]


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
