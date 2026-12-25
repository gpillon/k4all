"""What the build of a tag says about the published files (#254):
release-planner.py published-assets, same-files, check-results and
release-text. The jobs that use them are tested in test_published_checks.py."""

import hashlib
import json
import subprocess
import sys

import pytest

from planner import SCRIPT, run
from release_planner import lab_gate, promotion, results

VERSION = "v2.8.1"
RUN_URL = "https://github.com/gpillon/k4all/actions/runs/7"
FILES = {"k4all-bridge.sh": "bridge", "k4all-release.yaml": "manifest",
         "upgrade-graph.json": "graph"}


def digest(text):
    return "sha256:" + hashlib.sha256(text.encode()).hexdigest()


ASSETS = {name: digest(text) for name, text in FILES.items()}


def asset(name, **fields):
    return dict({"name": name, "state": "uploaded", "digest": ASSETS.get(name, digest(name)),
                 "created_at": "2026-12-25T17:20:49Z"}, **fields)


def release(*others, **fields):
    """A release, as GitHub's API gives it."""
    return dict({"tag_name": VERSION, "draft": False, "prerelease": True,
                 "assets": [asset(name) for name in FILES] + list(others)}, **fields)


# --- published-assets -------------------------------------------------------------
def test_the_assets_are_the_ones_that_a_result_names():
    proc = run("published-assets", VERSION, stdin=json.dumps(release(asset("promotion.json"))))
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.count("\n") == 1                 # one line: a job output
    # a record of a promotion can come later, and is no file to test
    assert json.loads(proc.stdout) == ASSETS


@pytest.mark.parametrize("doc, why", [
    (release(tag_name="v2.8.0"), "v2.8.0"),
    (release(draft=True), "draft"),
    (release(assets=[]), "no asset"),
    (release(asset("k4all.iso", state="starter")), "k4all.iso is not uploaded"),
    (release(asset("k4all.iso", digest=None)), "no sha256"),
    ({"message": "Not Found"}, "not a release"), ([], "not a release"), ("", "cannot read"),
])
def test_a_release_that_cannot_be_tested_has_no_assets(doc, why):
    proc = run("published-assets", VERSION, stdin=json.dumps(doc) if doc != "" else "")
    assert (proc.returncode, proc.stdout) == (1, ""), proc.stdout
    assert why in proc.stderr and "Traceback" not in proc.stderr


# --- same-files -------------------------------------------------------------------
ISO = "k4all-bootstrap-v2.9.0-x86_64.iso.zst"
PARTS = {ISO + ".part-aa": "one", ISO + ".part-ab": "two"}


def same_files(tmp_path, found, *patterns, assets=None):
    for name, text in found.items():
        (tmp_path / name).write_text(text)
    published = dict(ASSETS, **{name: digest(text) for name, text in PARTS.items()})
    return run("same-files", "--assets", json.dumps(published if assets is None else assets),
               "--dir", tmp_path, *patterns)


@pytest.mark.parametrize("found, patterns", [
    (FILES, ["upgrade-graph.json", "k4all-release.yaml"]),
    (PARTS, [ISO + "*"]),
    (dict(FILES, other="x"), ["upgrade-graph.json"]),       # nobody asked for the other one
])
def test_the_files_that_are_the_published_ones_pass(tmp_path, found, patterns):
    proc = same_files(tmp_path, found, *patterns)
    assert proc.returncode == 0, proc.stderr


@pytest.mark.parametrize("found, patterns, why", [
    (dict(FILES, **{"upgrade-graph.json": "another"}), ["upgrade-graph.json"],
     "upgrade-graph.json"),
    ({}, ["upgrade-graph.json"], "upgrade-graph.json"),
    # a part that was not downloaded, and one that the release does not have
    ({ISO + ".part-aa": "one"}, [ISO + "*"], ".part-ab"),
    (dict(PARTS, **{ISO + ".part-ac": "x"}), [ISO + "*"], ".part-ac"),
    (FILES, ["k4all-control-*"], "k4all-control-*"),        # no such file, no such asset
    # each pattern counts
    (FILES, ["upgrade-graph.json", "k4all-control-*"], "k4all-control-*"),
])
def test_a_file_that_is_not_the_published_one_fails(tmp_path, found, patterns, why):
    proc = same_files(tmp_path, found, *patterns)
    assert proc.returncode == 1
    assert why in proc.stderr and "Traceback" not in proc.stderr


@pytest.mark.parametrize("assets", ["", "null", "[]", '"x"', "{}", '{"upgrade-graph.json": null}'])
def test_without_the_published_digests_nothing_is_the_same(tmp_path, assets):
    (tmp_path / "upgrade-graph.json").write_text("graph")
    proc = run("same-files", "--assets", assets, "--dir", tmp_path, "upgrade-graph.json")
    assert proc.returncode == 1 and "Traceback" not in proc.stderr


# --- check-results ----------------------------------------------------------------
def needs(path="cluster-patch", assets=ASSETS, **found):
    """toJSON(needs) of the job. ``found``: {job: another result}."""
    ran = {"cluster-patch": ("published-kind-e2e", "published-vm-sync"),
           "image": ("published-kind-e2e", "published-vm-test")}[path]
    doc = {name: {"result": "success" if name in ran + ("test", "published", "version")
                  else "skipped", "outputs": {}}
           for name in ("version", "test", "published", "published-kind-e2e", "published-vm-sync",
                        "published-vm-test")}
    doc["version"]["outputs"] = {"version": VERSION, "path": path, "is_tag": "true"}
    doc["published"]["outputs"] = {"assets": json.dumps(assets)} if assets else {}
    for name, result in found.items():
        doc[name.replace("_", "-")]["result"] = result
    return doc


def check_results(tmp_path, doc):
    out = tmp_path / "results"
    proc = run("check-results", "--needs", "-", "--run", RUN_URL, "--dir", out,
               stdin=json.dumps(doc))
    assert "Traceback" not in proc.stderr, proc.stderr
    files = {path.name: json.loads(path.read_text()) for path in out.iterdir()} \
        if out.exists() else {}
    return proc, files


@pytest.mark.parametrize("path, checks", [
    ("cluster-patch", {"kind-e2e", "vm-sync", "lint-and-test"}),
    ("image", {"kind-e2e", "vm-test", "lint-and-test"})])
def test_each_check_of_the_class_leaves_a_result_that_the_promotion_takes(tmp_path, path, checks):
    proc, files = check_results(tmp_path, needs(path))
    assert proc.returncode == 0, proc.stderr
    assert set(files) == {check + ".json" for check in checks}
    for check in checks:
        found = files[check + ".json"]
        assert found == {"check": check, "version": VERSION, "result": "passed",
                         "assets": ASSETS, "run": RUN_URL}
        assert promotion.why_not_green(check, VERSION, found, ASSETS) is None
        assert "| %s | [passed](%s) |" % (check, RUN_URL) in proc.stdout


def test_every_check_of_a_class_has_its_job():
    # the lab's result is not the build's: it is in the lab's own run
    for kind, checks in promotion.CHECKS.items():
        assert set(checks) <= set(results.JOBS), kind
    assert lab_gate.LAB not in results.JOBS


@pytest.mark.parametrize("word", ["failure", "cancelled", "skipped"])
def test_a_check_that_did_not_pass_leaves_a_result_too(tmp_path, word):
    proc, files = check_results(tmp_path, needs(published_vm_sync=word))
    assert proc.returncode == 0                 # the check is red, not the writer
    assert files["vm-sync.json"]["result"] == word
    assert word in promotion.why_not_green("vm-sync", VERSION, files["vm-sync.json"], ASSETS)
    assert files["kind-e2e.json"]["result"] == "passed"


def test_a_release_that_nobody_read_has_no_green_result(tmp_path):
    doc = needs(assets=None, published="failure", published_kind_e2e="skipped",
                published_vm_sync="skipped")
    proc, files = check_results(tmp_path, doc)
    assert proc.returncode == 0 and len(files) == 3
    for name, found in files.items():
        assert found["result"] != "passed" and found["assets"] == {}
        assert promotion.why_not_green(name[:-5], VERSION, found, ASSETS)
    # lint and tests passed, but nobody can tell for which files
    assert "assets" in files["lint-and-test.json"]["result"]


def test_a_job_that_is_not_in_the_list_is_not_green(tmp_path):
    doc = needs()
    del doc["published-vm-sync"]
    proc, files = check_results(tmp_path, doc)
    assert proc.returncode == 0
    assert "published-vm-sync" in files["vm-sync.json"]["result"]


@pytest.mark.parametrize("change", [
    lambda doc: doc.pop("version"),
    lambda doc: doc["version"]["outputs"].update(path=""),
    lambda doc: doc["version"]["outputs"].update(version=""),
    lambda doc: doc["published"]["outputs"].update(assets="not JSON"),
    lambda doc: doc["published"]["outputs"].update(assets="[]"),
])
def test_a_list_of_jobs_that_cannot_be_read_writes_nothing(tmp_path, change):
    doc = needs()
    change(doc)
    proc, files = check_results(tmp_path, doc)
    assert proc.returncode == 1 and files == {}
    assert "cannot read" in proc.stderr


# --- release-text -----------------------------------------------------------------
BODY = """## K4All v2.8.1

A cluster patch: `a|b` and $(c).

### Update existing systems

Do this.
"""
CHANGED = "\n\n## What's Changed\n* a change by @somebody\n"
IN_TEST = "In test"


def release_text(tmp_path, stage, body, decision=None):
    args = []
    if decision is not None:
        (tmp_path / "decision.json").write_text(json.dumps(decision))
        args = ["--decision", tmp_path / "decision.json"]
    proc = run("release-text", stage, *args, stdin=body)
    assert "Traceback" not in proc.stderr, proc.stderr
    return proc


DECISION = {"version": VERSION, "results": [
    {"check": "kind-e2e", "result": "passed", "run": RUN_URL},
    {"check": "vm-sync", "result": "passed", "run": RUN_URL}]}


def test_a_candidate_says_that_no_cluster_takes_it_yet(tmp_path):
    proc = release_text(tmp_path, "candidate", BODY)
    assert proc.returncode == 0, proc.stderr
    text = proc.stdout
    title, rest = text.split("\n", 1)
    assert title == "## K4All v2.8.1"
    assert text.index(IN_TEST) < text.index("A cluster patch")      # before anything else
    said = " ".join(text[:text.index("A cluster patch")].replace("> ", "").split())
    assert "clusters do not take it yet" in said
    # it stays true when somebody promotes it by hand and forgets the text
    assert "As long as GitHub shows this release as a pre-release" in said
    # nothing of the text is lost, and all else is a comment or empty
    assert rest.endswith(BODY.split("\n", 1)[1] + "\n<!-- k4all:tested -->\n"
                         "<!-- /k4all:tested -->\n")


def test_the_promotion_takes_the_mark_away_and_says_what_was_tested(tmp_path):
    candidate = release_text(tmp_path, "candidate", BODY).stdout + CHANGED
    # what a person changed on the release in between stays
    candidate = candidate.replace("Do this.", "Do this, by hand.")
    text = release_text(tmp_path, "promoted", candidate, DECISION).stdout
    assert IN_TEST not in text and "k4all:in-test" not in text
    assert text.startswith("## K4All v2.8.1\n\nA cluster patch: `a|b` and $(c).\n")
    assert "Do this, by hand.\n" in text and text.endswith(CHANGED)
    tested = text[text.index("<!-- k4all:tested -->"):text.index("<!-- /k4all:tested -->")]
    assert "### What was tested" in tested
    assert "| kind-e2e | [passed](%s) |" % RUN_URL in tested
    assert "| vm-sync | [passed](%s) |" % RUN_URL in tested
    # once more, as after a promotion that stopped halfway: the same text
    assert release_text(tmp_path, "promoted", text, DECISION).stdout == text


def test_by_hand_only_the_mark_goes_away(tmp_path):
    candidate = release_text(tmp_path, "candidate", BODY).stdout + CHANGED
    proc = release_text(tmp_path, "promoted", candidate)
    assert proc.returncode == 0
    assert IN_TEST not in proc.stdout and "What was tested" not in proc.stdout
    assert "<!-- k4all:tested -->\n<!-- /k4all:tested -->\n" in proc.stdout


@pytest.mark.parametrize("decision", [None, DECISION])
def test_a_text_without_the_marks_stays_as_it_is(tmp_path, decision):
    # a candidate from before this, or a text that somebody wrote again
    proc = release_text(tmp_path, "promoted", BODY + CHANGED, decision)
    assert (proc.returncode, proc.stdout) == (0, BODY + CHANGED)


@pytest.mark.parametrize("decision", [None, DECISION])
def test_a_text_that_was_edited_in_the_browser_is_understood(tmp_path, decision):
    # GitHub's form sends CRLF. In bytes: text mode would hide the line ends
    candidate = release_text(tmp_path, "candidate", BODY).stdout
    (tmp_path / "decision.json").write_text(json.dumps(decision))
    text = subprocess.run(
        [sys.executable, SCRIPT, "release-text", "promoted",
         *(["--decision", tmp_path / "decision.json"] if decision else [])],
        input=candidate.replace("\n", "\r\n").encode(), stdout=subprocess.PIPE, check=True).stdout
    assert text.startswith(b"## K4All v2.8.1\r\n\r\nA cluster patch")
    assert (b"What was tested" in text) is (decision is not None)


def test_one_mark_that_is_lost_takes_no_text_away(tmp_path):
    candidate = release_text(tmp_path, "candidate", BODY).stdout
    lost = candidate.replace("<!-- /k4all:in-test -->\n", "")
    assert lost != candidate
    text = release_text(tmp_path, "promoted", lost, DECISION).stdout
    assert "A cluster patch" in text and "Do this." in text


@pytest.mark.parametrize("stage", ["candidate", "promoted"])
@pytest.mark.parametrize("body", ["", "\n"])
def test_an_empty_text_is_an_error(tmp_path, stage, body):
    # `gh release view` failed in a pipe: the release must not lose its text
    proc = release_text(tmp_path, stage, body)
    assert (proc.returncode, proc.stdout) == (1, "")


@pytest.mark.parametrize("decision", [
    {}, {"results": []}, {"results": [{}]}, {"results": "x"}])
def test_a_decision_without_results_changes_no_text(tmp_path, decision):
    candidate = release_text(tmp_path, "candidate", BODY).stdout
    proc = release_text(tmp_path, "promoted", candidate, decision)
    assert (proc.returncode, proc.stdout) == (1, "")
