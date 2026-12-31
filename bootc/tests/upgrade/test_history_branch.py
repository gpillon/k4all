"""The scripts of the history (k4all#399) with real repositories: history-write.sh adds
files and can do nothing else, history-read.sh and history-facts.sh only read."""

import json
import os
import re
import shutil
import subprocess
import sys

import pytest

from history_facts import World
from planner import SCRIPT, UPGRADE
import git_files
from release_planner import history, history_events, history_files, status
from release_planner.policy import POLICY
from status_facts import HOLDS, WEB
from test_release_planner_status_page import FAKE_API

PLANNER = "%s %s" % (sys.executable, SCRIPT)
SCRIPTS = ("history-read.sh", "history-facts.sh", "history-write.sh", "github_api.py", "git_files.py")
OUTSIDE = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}


def read(name):
    with open(os.path.join(UPGRADE, name), encoding="utf-8") as fh:
        return fh.read()


class Place:
    """A repository on a server with main and the branch of the history, and the
    checkouts of jobs."""

    def __init__(self, path):
        self.path, self.origin = path, path / "origin.git"
        self.env = {name: value for name, value in os.environ.items()
                    if not name.startswith(("GIT_", "GITHUB_"))}
        self.env.update(OUTSIDE, HISTORY_PLANNER=PLANNER)
        seed = path / "seed"
        (seed / "bootc/upgrade").mkdir(parents=True)
        for name in SCRIPTS:
            shutil.copy(os.path.join(UPGRADE, name), seed / "bootc/upgrade" / name)
        self.git("init", "-q", "--bare", "-b", "main", self.origin, cwd=path)
        self.git("init", "-q", "-b", "main", cwd=seed)
        self.commit(seed, "main")
        self.git("tag", "v2.8.0", cwd=seed)
        self.git("remote", "add", "origin", self.origin, cwd=seed)
        self.git("push", "-q", "origin", "main", "v2.8.0", cwd=seed)
        self.seed = seed

    def git(self, *args, cwd=None):
        return subprocess.run(["git", "-c", "user.name=x", "-c", "user.email=x@example.invalid",
                               *map(str, args)], cwd=cwd or self.origin, env=self.env, check=True,
                              capture_output=True, text=True).stdout.strip()

    def commit(self, folder, text):
        self.git("add", "-A", cwd=folder)
        self.git("commit", "-q", "--allow-empty", "-m", text, cwd=folder)

    def the_branch(self, files=None):
        """The branch as the maintainer makes it: with no commit of main."""
        first = self.path / "first"
        first.mkdir()
        self.git("init", "-q", "-b", history.BRANCH, cwd=first)
        for path, text in {"README.md": "The history.\n", **(files or {})}.items():
            (first / path).parent.mkdir(parents=True, exist_ok=True)
            (first / path).write_text(text)
        self.commit(first, "the first files")
        self.git("push", "-q", self.origin, history.BRANCH, cwd=first)
        return self

    def job(self, name):
        """The checkout of a job."""
        self.git("clone", "-q", self.origin, self.path / name, cwd=self.path)
        return self.path / name

    def run(self, script, checkout, folder, **env):
        return subprocess.run(["bash", str(checkout / "bootc/upgrade" / script), str(folder)],
                              env=dict(self.env, **env), capture_output=True, text=True, check=False)

    def write(self, name, files, **env):
        """What the job ``name`` does with these new files."""
        return self.run("history-write.sh", self.job(name), self.new(name, files), **env)

    def new(self, name, files):
        folder = self.path / ("new-" + name)
        for path, text in files.items():
            (folder / path).parent.mkdir(parents=True, exist_ok=True)
            (folder / path).write_text(text)
        folder.mkdir(exist_ok=True)
        return folder

    def tree(self, ref=history.BRANCH):
        """{path: mode and content} of a branch."""
        rows = self.git("ls-tree", "-r", "-z", ref).split("\0")
        return {row.split("\t")[1]: row.split("\t")[0] for row in rows if row}

    def refs(self):
        return dict(line.split(" ")[::-1] for line in self.git(
            "for-each-ref", "--format=%(objectname) %(refname)").splitlines())

    def program(self, name, text):
        """A planner of a test's own."""
        path = self.path / name
        path.write_text("#!/bin/bash\nset -e\n" + text)
        return "bash %s" % path


def an_event(number, what="opened", kind="problem-opened", **changes):
    event = {
        "format": 1, "id": "problems/%s/%s" % (number, what), "kind": kind,
        "time": "2026-12-26T10:00:00Z", "release": None, "by": None,
        "proof": "%s/issues/%s" % (WEB, number), "recorded": "2026-12-26T11:00:00Z",
        "later": False, "data": {"job": "watch", "about": {"decision": 1}}, "ai": None}
    return {history.path_of(event["id"]): history.write(dict(event, **changes))}


@pytest.fixture
def place(tmp_path):
    return Place(tmp_path)


# --- what the writer does --------------------------------------------------------------------
def test_new_files_are_added_in_one_commit(place):
    place.the_branch(an_event(1))
    before, refs = place.tree(), place.refs()
    proc = place.write("a", {**an_event(2), **an_event(3)}, GITHUB_RUN_ID="77",
                       GITHUB_REPOSITORY="gpillon/k4all")
    assert proc.returncode == 0, proc.stderr
    after = place.tree()
    assert set(after) - set(before) == {*an_event(2), *an_event(3)}
    assert {path: after[path] for path in before} == before
    assert all(mode.startswith("100644 blob ") for mode in after.values())
    # one commit on top of what was there, and no other branch or tag moved
    tip = refs["refs/heads/history"]
    assert place.git("rev-parse", "history^") == tip
    assert {**place.refs(), "refs/heads/history": tip} == refs
    assert place.git("log", "-1", "--format=%s %an", "history") == \
        "history: 2 new events github-actions[bot]"
    assert "actions/runs/77" in place.git("log", "-1", "--format=%b", "history")


def test_an_event_that_is_there_is_never_written_again(place):
    place.the_branch(an_event(1))
    refs = place.refs()
    for name, files in (("a", an_event(1)), ("b", an_event(1, time="2026-12-26T10:30:00Z")),
                        ("c", {})):
        proc = place.write(name, files)
        assert proc.returncode == 0 and "has all of it already" in proc.stdout
    assert place.refs() == refs


def test_two_jobs_at_the_same_time_lose_nothing(place):
    place.the_branch()
    # each has an event of its own, and all of them have one that is the same
    jobs = [(place.job("job%d" % at), place.new("job%d" % at, {**an_event(100 + at), **an_event(9)}))
            for at in range(4)]
    running = [subprocess.Popen(
        ["bash", str(checkout / "bootc/upgrade/history-write.sh"), str(folder)], env=place.env,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for checkout, folder in jobs]
    said = [process.communicate(timeout=120) for process in running]
    assert [process.returncode for process in running] == [0] * 4, said
    assert set(place.tree()) == {"README.md", *an_event(9), *(
        path for at in range(4) for path in an_event(100 + at))}
    # one after the other: no merge, and the first commit is still the first one
    parents = place.git("log", "--format=%h %P", "history").splitlines()
    assert [len(line.split()) for line in parents] == [2] * (len(parents) - 1) + [1]


def test_a_job_that_was_overtaken_starts_again(place):
    place.the_branch()
    other = place.new("b", {**an_event(2), **an_event(3)})
    checkout = place.job("b")
    # the other job writes all of its files between the look at the branch and the push
    planner = place.program("slow", """
if ! [ -e {0}/done ]; then
  touch {0}/done
  HISTORY_PLANNER='{1}' bash {2}/bootc/upgrade/history-write.sh {3} >&2
fi
exec {1} "$@"
""".format(place.path, PLANNER, checkout, other))
    proc = place.write("a", {**an_event(1), **an_event(2, time="2026-12-26T09:00:00Z")},
                       HISTORY_PLANNER=planner)
    assert proc.returncode == 0 and "Another run was faster" in proc.stdout, proc.stderr
    assert set(place.tree()) == {"README.md", *an_event(1), *an_event(2), *an_event(3)}
    # the event that both had is the one of the first
    [path] = an_event(2)
    assert place.git("show", "history:" + path) == an_event(2)[path].strip()


# --- what it cannot do ---------------------------------------------------------------------------------
@pytest.mark.parametrize("does, what", [
    ("printf 'other' > \"$out/README.md\"; echo README.md", "change a file"),
    ("mkdir -p \"$out/events/problems/1\"; printf x > \"$out/events/problems/1/opened.json\"; "
     "echo events/problems/1/opened.json", "change an event"),
    ("mkdir -p \"$out/.github/workflows\"; printf x > \"$out/.github/workflows/x.yaml\"; "
     "echo .github/workflows/x.yaml", "add a workflow"),
    ("printf x > \"$out/events\"; echo events", "put a file in the place of the folder"),
    ("mkdir -p \"$out/events/x\"; printf x > \"$out/events/x/y.sh\"; echo events/x/y.sh", "add a program"),
    ("mkdir -p \"$out/events/x\"; printf x > \"$out/events/x/y.json\"; printf x > \"$out/z\"; "
     "echo events/x/y.json; echo z", "add a file next to an event"),
    ("mkdir -p \"$out/events/problems/1\"; git show FETCH_HEAD:events/problems/1/opened.json > "
     "\"$out/events/problems/1/opened.json\"; echo events/problems/1/opened.json",
     "make a commit that changes nothing")])
def test_the_writer_stops_when_the_planner_is_wrong(place, does, what):
    """The planner says yes to everything here: git's own answer stops it."""
    place.the_branch(an_event(1))
    refs = place.refs()
    planner = place.program("wrong", 'while [ $# -gt 0 ]; do [ "$1" = --output ] && out="$2"; shift; done\n'
                            + does)
    proc = place.write("a", an_event(2), HISTORY_PLANNER=planner)
    assert proc.returncode != 0, what
    # git itself does not let a file take the place of a folder that it has
    assert "nothing is written" in proc.stderr or "a file in the place" in what
    assert place.refs() == refs


def test_what_is_refused_does_not_stop_the_others_and_the_run_is_red(place):
    place.the_branch()
    proc = place.write("a", {**an_event(1), "README.md": "x", "events/x/y.json": "{}",
                             ".github/workflows/x.yaml": "on: push"})
    assert proc.returncode == 1 and "refused" in proc.stderr
    assert set(place.tree()) == {"README.md", *an_event(1)}
    assert place.git("show", "history:README.md") == "The history."


def test_a_link_and_a_program_do_not_get_in(place):
    place.the_branch()
    folder = place.new("a", an_event(1))
    [path] = an_event(1)
    os.chmod(folder / path, 0o755)
    [other] = an_event(2)
    (folder / other).parent.mkdir(parents=True)
    (folder / other).symlink_to("/etc/passwd")
    proc = place.run("history-write.sh", place.job("a"), folder)
    assert proc.returncode == 1
    assert place.tree()[path].startswith("100644 blob") and other not in place.tree()


def test_without_the_branch_nothing_is_written(place):
    refs = place.refs()
    proc = place.write("a", an_event(1))
    assert proc.returncode == 1 and "docs/release-history.md" in proc.stderr
    assert place.refs() == refs


def test_a_branch_that_came_from_main_is_refused(place):
    place.git("branch", "history", "main")
    refs = place.refs()
    proc = place.write("a", an_event(1))
    assert proc.returncode == 1 and "a history of its own" in proc.stderr
    assert place.refs() == refs


def test_a_push_that_is_not_allowed_is_an_error_and_ends(place):
    place.the_branch()
    hook = place.origin / "hooks/pre-receive"
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    proc = place.write("a", an_event(1))
    assert proc.returncode == 1 and "was refused" in proc.stderr
    assert "Another run was faster" not in proc.stdout


def test_nothing_is_forced_and_one_branch_is_named():
    text = read("history-write.sh")
    code = re.sub(r"^\s*#.*$", "", text, flags=re.M)
    [push] = re.findall(r"\bgit push .*", code)
    assert push.startswith('git push --quiet --no-follow-tags origin "${commit}:refs/heads/${branch}"')
    assert not re.search(r" (-f|-d|--force\S*|--delete|--mirror|--all|--tags)\b", push)
    assert not re.search(r"\bgh |curl", code)
    for name in ("history-read.sh", "history-facts.sh"):
        assert not re.search(r"git push|--method|--input|-X ", read(name))


def test_the_scripts_and_the_planner_mean_the_same_branch():
    for name in ("history-read.sh", "history-write.sh"):
        assert re.search(r"^branch=(\S+)", read(name), re.M).group(1) == history.BRANCH
    assert re.search(r"^first=(\S+)", read("history-facts.sh"), re.M).group(1) == history_events.FIRST


# --- the reader -----------------------------------------------------------------------------------------------
def test_a_copy_of_the_history_has_its_files_and_the_tags(place, tmp_path):
    place.the_branch(an_event(1))
    place.git("tag", "-a", "v2.8.1", "-m", "x", "main")
    checkout = place.job("a")
    out = tmp_path / "facts"
    proc = place.run("history-read.sh", checkout, out)
    assert proc.returncode == 0, proc.stderr
    assert json.loads((out / "known.json").read_text()) == {"branch": True}
    [path] = an_event(1)
    assert (out / "known" / path).read_text() == an_event(1)[path]
    main = place.git("rev-parse", "main")
    # a tag that has a message is an object of its own: the commit counts
    assert json.loads((out / "tags.json").read_text()) == {"v2.8.0": main, "v2.8.1": main}


def test_nothing_in_the_branch_can_hide_or_change_an_event(place, tmp_path):
    """What "git archive" would do for a .gitattributes, and what a file system does not
    take: each file is there, as it is in git."""
    odd = dict(an_event(1), **{"events/x/$Format:%H$.json": "$Format:%H$ \r\n", "events/x/é.json": "é"})
    place.the_branch({".gitattributes": "events/** export-ignore\n*.json export-subst\n", **odd})
    # two that no checkout could make, and a link
    first, work = place.path / "first", place.path / "tree"
    blob = place.git("rev-parse", "history:README.md", cwd=first)
    rows = "120000 blob %s\tlink.json\0" % blob + "".join(
        "100644 blob %s\t%s.json\0" % (blob, letter * 300) for letter in "yz")
    work.write_text(rows)
    with open(work, encoding="utf-8") as fh:
        folder = subprocess.run(["git", "mktree", "-z"], cwd=first, env=place.env, stdin=fh, check=True,
                                capture_output=True, text=True).stdout.strip()
    place.git("read-tree", "--prefix=events/z", folder, cwd=first)
    place.git("commit", "-q", "-m", "x", cwd=first)
    place.git("push", "-q", place.origin, "history", cwd=first)
    out = tmp_path / "facts"
    proc = place.run("history-read.sh", place.job("a"), out)
    assert proc.returncode == 0 and (out / "known.json").exists(), proc.stderr
    files = history_files.read(str(out / "known"))
    assert len(files) == len([path for path in place.tree() if path.startswith("events/")]) == 6
    for path, text in odd.items():
        assert (out / "known" / path).read_bytes() == text.encode()
    shown = history_files.events(str(out / "known"))
    assert sorted(event["known"] for event in shown) == [False] * 5 + [True]


def test_a_name_that_leads_out_of_the_copy_does_not():
    for path in ("events/../../x.json", "events/./x.json", "events//x.json", "events/.git/x.json"):
        assert re.fullmatch(r"events/not-a-name-[0-9a-f]{16}", git_files.place(path))
    assert git_files.place("events/x/y.json") == "events/x/y.json"


def test_a_copy_that_is_not_whole_is_none(place, tmp_path):
    place.the_branch(an_event(1))
    checkout, out = place.job("a"), tmp_path / "facts"
    (checkout / "bootc/upgrade/git_files.py").write_text("raise SystemExit(1)\n")
    proc = place.run("history-read.sh", checkout, out)
    assert proc.returncode == 1 and not (out / "known.json").exists()


def test_no_branch_and_no_answer_are_not_the_same(place, tmp_path):
    checkout, out = place.job("a"), tmp_path / "facts"
    assert place.run("history-read.sh", checkout, out).returncode == 0
    assert json.loads((out / "known.json").read_text()) == {"branch": False}
    place.origin.rename(tmp_path / "gone")
    proc = place.run("history-read.sh", checkout, out)
    assert proc.returncode == 1 and not (out / "known.json").exists()


# --- the facts ---------------------------------------------------------------------------------------------------
BOT, PERSON = {"login": "k4all[bot]", "type": "Bot"}, {"login": "somebody-by-name", "type": "User"}


def a_row(number, **more):
    return {"id": number, "run_attempt": 1, "created_at": "2026-12-26T03:00:00Z",
            "updated_at": "2026-12-26T04:00:00Z", "event": "workflow_dispatch", "status": "completed",
            "conclusion": "success", "head_branch": "main", "display_title": "Lab: sync of v2.8.1",
            "actor": PERSON, **more}


def first_text(text, edited=True, there=True, body="- now\n\nLast red run: %s/actions/runs/51\n" % WEB):
    """The answer about a ticket: with the oldest of its texts, when GitHub has it."""
    return {"data": {"repository": {"issue": {
        "body": body, "lastEditedAt": "2026-12-23T20:45:19Z" if edited else None,
        "includesCreatedEdit": there, "userContentEdits": {"nodes": [{"diff": text}] if edited else []}}}}}


ANSWERS = {
    "/releases/latest": {"tag_name": "v2.8.0"},
    "/releases/assets/31": {"version": "v2.8.1", "run": WEB + "/actions/runs/811"},
    "/releases/assets/32": {"version": "v2.8.1", "run": "by hand"},
    "/releases?": [
        {"tag_name": "v2.8.1", "draft": False, "prerelease": True,
         "published_at": "2026-12-25T17:20:52Z", "body": "long", "author": PERSON, "assets": [
             {"id": 31, "name": "promotion-2026-12-26T073712Z.json", "created_at": "2026-12-26T07:37:12Z"},
             {"id": 32, "name": "promotion.json", "created_at": "2026-12-26T08:00:00Z"},
             {"id": 33, "name": "upgrade-graph.json", "created_at": "2026-12-25T17:00:00Z"}]},
        {"tag_name": "v2.8.0", "draft": False, "prerelease": False,
         "published_at": "2026-12-24T17:49:47Z", "assets": []},
        {"tag_name": "v2.6.8", "draft": False, "prerelease": False,
         "published_at": "2026-11-01T00:00:00Z", "assets": []}],
    "build.yaml/runs?branch=v2.8.0&event=push": {"workflow_runs": [a_row(9, run_attempt=2)]},
    "build.yaml/runs?branch=v2.8.1&event=push": {"workflow_runs": [a_row(10, actor=BOT)]},
    "/actions/runs/9/attempts/1/jobs": {"jobs": [{"name": "vm-test / fresh", "conclusion": "failure"}]},
    "/actions/runs/9/attempts/2/jobs": {"jobs": [{"name": "vm-test / fresh", "conclusion": "success",
                                                "runner_name": "pve1.lan"}]},
    "/actions/runs/9/attempts/1": a_row(9, conclusion="failure"),
    "/actions/runs/10/attempts/1/jobs": {"jobs": [{"name": "vm-sync / sync from v2.8.0",
                                                 "conclusion": "success"}]},
    "lab.yaml/runs?branch=main": {"workflow_runs": [
        a_row(1), a_row(2, conclusion="failure", display_title="Lab: hop of the newest release, with Cilium"),
        a_row(3, event="push"), a_row(4, display_title="Lab: sync of v2.8.1, broken on purpose: hold"),
        a_row(5, display_title="Lab: sync of <b>")]},
    "/actions/runs/2/attempts/1/jobs": {"jobs": [
        {"name": "x", "labels": ["self-hosted", "k4all-lab"], "runner_name": None}]},
    ".yaml/runs?branch=main": {"total_count": 200, "workflow_runs": [a_row(6, event="schedule")]},
    "/issues?state=all": [
        {"number": 289, "created_at": "2026-12-23T03:54:39Z", "closed_at": None, "closed_by": None,
         "title": "t", "body": "<!-- k4all-track: watch -->\n- x\n\nLast red run: %s/actions/runs/51\n" % WEB,
         "user": {"login": "github-actions[bot]"}},
        {"number": 280, "created_at": "2026-12-22T03:35:08Z", "closed_at": None, "closed_by": None,
         "title": "t", "body": "<!-- k4all-track: watch -->\n- y", "user": {"login": "github-actions[bot]"}},
        {"number": 5, "created_at": "2026-12-23T03:54:39Z", "closed_at": None, "closed_by": None,
         "title": "t", "body": "<!-- k4all-track: watch -->\n- x", "user": PERSON},
        {"number": 7, "created_at": "2026-12-23T03:54:39Z", "closed_at": None, "closed_by": None,
         "title": "of no track", "body": None, "user": {"login": "github-actions[bot]"}},
        {"number": 6, "pull_request": {}, "user": {"login": "github-actions[bot]"}}],
    "/pulls?state=all&base=main&head=gpillon:bot/cluster-track&": [
        {"number": 402, "state": "open", "merged_at": None, "closed_at": None, "title": "z", "user": BOT},
        {"number": 400, "state": "closed", "merged_at": None, "closed_at": "2026-12-20T10:00:00Z",
         "title": "chore(pins): x", "user": BOT},
        {"number": 666, "state": "closed", "merged_at": None, "closed_at": "2026-12-20T10:00:00Z",
         "title": "from the bot's branch", "user": PERSON},
        {"number": 401, "state": "closed", "merged_at": "2026-12-20T10:00:00Z",
         "closed_at": "2026-12-20T10:00:00Z", "title": "y", "user": BOT}],
    "/pulls?state=all": [],
    "/issues/400": {"closed_by": PERSON},
    "number=289": first_text("- the first\n\nLast red run: %s/actions/runs/51\n" % WEB),
    "number=280": first_text("- a trial\n\nLast red run: %s/actions/runs/52\n" % WEB),
    "/actions/runs/51": a_row(51, event="schedule"),
    "/actions/runs/52": a_row(52, event="push", head_branch="ra/233-proof"),
}


class Facts(Place):
    """What history-facts.sh fetches from a server that is not there."""

    def fetch(self, answers=ANSWERS, checkout=None):
        work, log, out = self.path / "bin", self.path / "gh.log", self.path / "facts"
        shutil.rmtree(out, ignore_errors=True)
        work.mkdir(exist_ok=True)
        (work / "gh").write_text(FAKE_API.replace(
            'print("HTTP/2.0 200 OK\\n\\n" +', 'print(("HTTP/2.0 200 OK\\n\\n" if "--include" in sys.argv else "") +'))
        (work / "gh").chmod(0o755)
        log.write_text("")
        proc = self.run("history-facts.sh", checkout or self.seed, out, GH_LOG=str(log),
                        PATH="%s:%s" % (work, self.env["PATH"]), GH_ANSWERS=json.dumps(answers),
                        GITHUB_REPOSITORY="gpillon/k4all")
        self.calls = [json.loads(line)[-1] for line in log.read_text().splitlines()]
        return proc, {str(path.relative_to(out)): json.loads(path.read_text())
                      for path in out.rglob("*.json") if "known/" not in str(path)
                      and "changes/" not in str(path)}


@pytest.fixture
def github(tmp_path):
    place = Facts(tmp_path)
    for name in ("lab", "release-watch"):
        (place.seed / ".github/workflows").mkdir(parents=True, exist_ok=True)
        (place.seed / ".github/workflows" / (name + ".yaml")).write_text("name: x\n")
    (place.seed / HOLDS).write_text("holds: []\n")
    (place.seed / POLICY).write_text("components: {}\n")
    place.commit(place.seed, "the first")
    place.git("tag", "v2.7.0", cwd=place.seed)
    return place


def test_the_facts_are_the_ones_the_planner_reads(github):
    proc, files = github.fetch()
    assert proc.returncode == 0, proc.stderr
    assert files["releases.json"][0] == {
        "tag": "v2.8.1", "published": "2026-12-25T17:20:52Z", "draft": False, "prerelease": True,
        "latest": False, "records": [
            {"name": "promotion-2026-12-26T073712Z.json", "created": "2026-12-26T07:37:12Z", "run": 811},
            {"name": "promotion.json", "created": "2026-12-26T08:00:00Z", "run": None}]}
    # each attempt has its own result, the newest first; and v2.6.8 is before the history
    assert set(name for name in files if name.startswith("builds/")) == {
        "builds/v2.8.0.json", "builds/v2.8.1.json"}
    assert [(row["attempt"], row["conclusion"], row["jobs"][0]["conclusion"], row["by"])
            for row in files["builds/v2.8.0.json"]] == [
                (2, "success", "success", "person"), (1, "failure", "failure", "person")]
    assert files["builds/v2.8.1.json"][0]["by"] == "bot"
    assert [(row["id"], row["reached"], row["test"]) for row in files["lab.json"]] == [
        (1, None, {"scenario": "sync", "version": "v2.8.1", "network": None, "graph": False, "fault": None}),
        (2, False, {"scenario": "hop", "version": "latest", "network": "cilium", "graph": False,
                    "fault": None}),
        (4, None, {"scenario": "sync", "version": "v2.8.1", "network": None, "graph": False,
                   "fault": "hold"}),
        (5, None, None)]
    assert files["runs-watch.json"]["complete"] is False
    # what each said first, and whether a run of main opened it
    assert [(row["number"], row["main"], row["first"].split("\n")[0]) for row in files["tickets.json"]] == [
        (289, True, "- the first"), (280, False, "- a trial")]
    assert files["declined.json"] == [{"number": 400, "closed": "2026-12-20T10:00:00Z",
                                       "title": "chore(pins): x", "by": "person"}]
    # no name of a person or of a machine
    assert not re.search(r"somebody-by-name|login|pve1", json.dumps(files))


def test_the_history_knows_the_later_branches_of_the_bot(github):
    # the bot uses the next name only when the one before has a pull request
    there = {"/pulls?state=all&base=main&head=gpillon:bot/cluster-track.%d&" % n: [
        {"number": 500 + n, "state": "closed", "merged_at": None, "closed_at": "2026-12-21T10:00:00Z",
         "title": "chore(pins): %d" % n, "user": BOT}] for n in (2, 3, 5)}
    there.update({"/issues/50%d" % n: {"closed_by": PERSON} for n in (2, 3, 5)})
    proc, files = github.fetch(dict(there, **ANSWERS))
    assert proc.returncode == 0, proc.stderr
    assert [row["number"] for row in files["declined.json"]] == [400, 502, 503]


def test_the_runs_in_which_somebody_approved_a_release_are_facts(github):
    """Without them nobody can say that a person made a minor the current release."""
    assert "runs-approval.json" not in github.fetch()[1]        # a workflow that is not there yet
    (github.seed / ".github/workflows/approval.yaml").write_text("name: x\n")
    github.commit(github.seed, "x")
    answers = dict({"approval.yaml/runs?branch=main": {"total_count": 1, "workflow_runs": [
        a_row(811, event="schedule")]}}, **ANSWERS)
    proc, files = github.fetch(answers)
    assert proc.returncode == 0, proc.stderr
    assert [(run["id"], run["event"]) for run in files["runs-approval.json"]["runs"]] == [
        (811, "schedule")]


def test_a_merge_is_a_fact_with_its_files_and_who_decided(github):
    seed = github.seed
    github.git("checkout", "-q", "-b", "bot", cwd=seed)
    (seed / HOLDS).write_text("holds: [{component: ceph}]\n")
    (seed / POLICY).write_text("components: {ceph: {}}\n")
    github.commit(seed, "x")
    github.git("checkout", "-q", "main", cwd=seed)
    github.git("merge", "-q", "--no-ff", "-m", "Merge pull request #288 from gpillon/x", "bot", cwd=seed)
    merge = github.git("rev-parse", "HEAD", cwd=seed)
    pull = {"number": 288, "merged_by": PERSON, "user": BOT, "merge_commit_sha": merge}
    # a commit that only says the number of another pull request
    (seed / HOLDS).write_text("holds: []\n")
    github.commit(seed, "x (#288)")
    # and one that changes neither a pin nor a decision
    (seed / POLICY).write_text("components: {ceph: {lab: true}}\n")
    github.commit(seed, "the policy alone")
    proc, files = github.fetch(dict(ANSWERS, **{"/pulls/288": pull}))
    assert proc.returncode == 0, proc.stderr
    other, first = files["changes.json"]
    assert first["commit"] == merge and first["pull"] == {"number": 288, "by": "person", "author": "bot"}
    assert other["pull"] is None and history.TIME.fullmatch(first["time"])
    root = github.path / "facts/changes/1"
    assert ((root / "before" / HOLDS).read_text(), (root / "after" / HOLDS).read_text()) == (
        "holds: []\n", "holds: [{component: ceph}]\n")
    # each tree says itself where its pins are
    assert ((root / "before" / POLICY).read_text(), (root / "after" / POLICY).read_text()) == (
        "components: {}\n", "components: {ceph: {}}\n")
    assert not (root / "after/bootc/Containerfile").exists()
    # one whose pull request cannot be read waits for the next run
    proc, files = github.fetch()
    assert proc.returncode == 1 and files["changes.json"] == []


@pytest.mark.parametrize("answer, first, main", [
    (first_text("x", edited=False), "- now", True), (first_text("x", there=False), None, True),
    (first_text(None), None, True)], ids=["as-it-was", "not-there", "deleted"])
def test_the_first_text_of_a_ticket_is_known_or_it_is_not(github, answer, first, main):
    proc, files = github.fetch(dict(ANSWERS, **{"number=289": answer}))
    assert proc.returncode == 0, proc.stderr
    [row] = [row for row in files["tickets.json"] if row["number"] == 289]
    assert (row["first"] and row["first"].split("\n")[0], row["main"]) == (first, main)


@pytest.mark.parametrize("event", ["schedule", "workflow_dispatch", "push", "issues"])
def test_a_ticket_counts_whatever_started_the_run_of_main(github, event):
    # "Update answers" starts with an issue, and "Ready updates" with a change of main
    row = dict(ANSWERS["/actions/runs/51"], event=event)
    _, files = github.fetch(dict(ANSWERS, **{"/actions/runs/51": row}))
    assert {each["number"]: each["main"] for each in files["tickets.json"]}[289] is True


def test_the_runs_of_each_job_on_the_page_are_facts(github):
    """The list in the script has all of status.MACHINES. The lab has its own file, and a red
    build of main is on the status page alone, for as long as it is red."""
    machines = [each for each in status.MACHINES if each[0] not in ("lab", "build")]
    answers = {}
    for at, (_, file) in enumerate(machines):
        (github.seed / ".github/workflows" / file).write_text("name: x%d\n" % at)
        answers["%s/runs?branch=main" % file] = {"total_count": 1, "workflow_runs": [a_row(900 + at)]}
    github.commit(github.seed, "x")
    proc, files = github.fetch(dict(answers, **ANSWERS))     # the first that fits counts
    assert proc.returncode == 0, proc.stderr
    assert [[run["id"] for run in files["runs-%s.json" % key]["runs"]] for key, _ in machines] == [
        [900 + at] for at in range(len(machines))]


@pytest.mark.parametrize("row", [{"event": "pull_request"}, {"head_branch": "ra/1-x"},
                                 {"event": "push", "head_branch": "ra/1-x"}])
def test_only_a_run_of_main_opens_a_ticket(github, row):
    _, files = github.fetch(dict(ANSWERS, **{"/actions/runs/51": dict(ANSWERS["/actions/runs/51"], **row)}))
    assert [each["main"] for each in files["tickets.json"]] == [False, False]


def test_an_old_ticket_is_not_asked_for_and_neither_is_one_that_is_recorded(github):
    github.the_branch({"events/problems/289/opened.json": "{}"})
    rows = [dict(row, created_at="2026-10-01T00:00:00Z") if row["number"] == 280 else row
            for row in ANSWERS["/issues?state=all"]]
    proc, files = github.fetch(dict(ANSWERS, **{"/issues?state=all": rows}))
    assert proc.returncode == 0, proc.stderr
    assert [(row["number"], row["main"]) for row in files["tickets.json"]] == [(289, True), (280, None)]
    assert not [call for call in github.calls if "number=" in call or "/actions/runs/5" in call]


def test_a_run_that_ends_in_between_has_its_ticket(github):
    """The runs are read first: one that is not in the list yet is no red without a ticket."""
    github.fetch()
    [ticket] = [at for at, call in enumerate(github.calls) if "/issues?state=all" in call]
    assert max(at for at, call in enumerate(github.calls) if "release-watch.yaml/runs" in call) < ticket


def test_a_build_that_github_does_not_have_is_not_the_same_as_no_answer(github):
    word = "build.yaml/runs?branch=v2.8.0&event=push"
    proc, files = github.fetch(dict(ANSWERS, **{word: {"workflow_runs": []}}))
    assert proc.returncode == 0 and files["builds/v2.8.0.json"] == [], proc.stderr
    proc, files = github.fetch(dict(ANSWERS, **{word: None}))
    assert proc.returncode == 1 and "builds/v2.8.0.json" not in files


def test_what_the_history_has_is_not_fetched_again(github):
    seed = github.seed
    (seed / HOLDS).write_text("holds: [{component: ceph}]\n")
    github.commit(seed, "x")
    commit = github.git("rev-parse", "HEAD", cwd=seed)
    github.the_branch({"events/updates/ceph/held-1-%s.json" % commit[:10]: "{}",
                       "events/updates/declined-400.json": "{}"})
    proc, files = github.fetch()
    assert proc.returncode == 0, proc.stderr
    assert files["known.json"] == {"branch": True}
    assert files["changes.json"] == [] and files["declined.json"] == []
    assert not [call for call in github.calls if "/issues/400" in call]


@pytest.mark.parametrize("word, gone", [
    ("/releases/latest", "releases.json"), ("/releases?", "releases.json"),
    ("lab.yaml/runs?branch=main", "lab.json"), ("/issues?state=all", "tickets.json"),
    ("/pulls?state=all&base=main&head=gpillon:bot/cluster-track&", "declined.json"),
    ("/pulls?state=all", "declined.json"), ("/issues/400", "declined.json"),
    ("number=289", "tickets.json"), ("/actions/runs/51", "tickets.json"),
    ("/actions/runs/9/attempts/1", "builds/v2.8.0.json"),
    ("/actions/runs/10/attempts/1/jobs", "builds/v2.8.1.json"),
    (".yaml/runs?branch=main", "runs-watch.json")])
def test_what_cannot_be_fetched_is_missing_and_stops_nothing(github, word, gone):
    proc, files = github.fetch(dict(ANSWERS, **{word: None}))
    assert proc.returncode == 1 and gone not in files and gone in proc.stderr
    assert "known.json" in files and "tags.json" in files


def test_only_main_and_the_tags_are_asked_for(github):
    github.fetch()
    for call in github.calls:
        assert "/runs?" not in call or "branch=main&" in call or (
            "build.yaml" in call and "&event=push" in call), call
        assert "pull_request" not in call



def test_the_facts_make_events(github, tmp_path):
    """From the answers of the server to the files, and into the branch."""
    github.the_branch()
    checkout = github.job("a")
    # what the planner needs of the repository
    repo = World(tmp_path / "small")
    repo.write()
    for tag in ("v2.7.0", "v2.8.1"):
        github.git("tag", tag, cwd=checkout)
    proc, _ = github.fetch(checkout=checkout)
    assert proc.returncode == 0, proc.stderr
    new = tmp_path / "events"
    made = subprocess.run([sys.executable, SCRIPT, "history-events", "--facts", str(tmp_path / "facts"),
                           "--now", "2026-12-26T12:00:00Z", "--repo", str(repo.repo), "--output", str(new)],
                          capture_output=True, text=True, check=False, env=github.env)
    assert made.returncode == 0 and "::warning" not in made.stdout, made.stdout + made.stderr
    done = github.run("history-write.sh", checkout, new)
    assert done.returncode == 0, done.stderr
    assert {"events/releases/v2.8.1/published.json", "events/releases/v2.8.0/tested-9-1.json",
            "events/releases/v2.8.0/tested-9-2.json", "events/problems/289/opened.json",
            "events/releases/v2.8.1/lab-1-1.json", "events/updates/declined-400.json"} <= set(github.tree())


