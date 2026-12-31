"""What the build of a tag says about the published files (#254):
release-planner.py published-assets, same-files, check-results and
release-text. The jobs that use them are tested in test_published_checks.py."""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys

import pytest

from conftest import REPO, release as entry
from planner import SCRIPT, run
from release_planner import lab_gate, promotion, release_notes, restore_test, results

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


def test_a_red_check_can_say_why(tmp_path):
    # for a download that was refused (k4all#398): the called workflow gives it
    doc = needs(published_kind_e2e="failure")
    why = "ecr-public.aws.com answered 429\nfor the image of Redis"
    doc["published-kind-e2e"]["outputs"] = {"reason": why}
    doc["published-vm-sync"]["outputs"] = {"reason": "a try before was refused"}
    proc, files = check_results(tmp_path, doc)
    assert proc.returncode == 0, proc.stderr
    kind = files["kind-e2e.json"]
    assert (kind["result"], kind["reason"]) == ("failure", " ".join(why.split()))
    assert promotion.why_not_green("kind-e2e", VERSION, kind, ASSETS) == (
        "the check kind-e2e is not green: failure: `%s` (%s)" % (kind["reason"], RUN_URL))
    assert "`%s`" % kind["reason"] in proc.stdout
    # green is green
    assert "reason" not in files["vm-sync.json"]


@pytest.mark.parametrize("outputs", [{}, None, {"reason": ""}, {"reason": None}, {"other": "x"}])
def test_a_red_check_without_a_reason_is_as_before(tmp_path, outputs):
    doc = needs(published_kind_e2e="failure")
    doc["published-kind-e2e"]["outputs"] = outputs
    proc, files = check_results(tmp_path, doc)
    assert proc.returncode == 0, proc.stderr
    assert "reason" not in files["kind-e2e.json"]
    assert promotion.why_not_green("kind-e2e", VERSION, files["kind-e2e.json"], ASSETS) == (
        "the check kind-e2e is not green: failure (%s)" % RUN_URL)


def test_a_reason_is_text_and_no_markdown(tmp_path):
    doc = needs(published_kind_e2e="failure")
    doc["published-kind-e2e"]["outputs"] = {"reason": "a`b` | [c](https://d) `@somebody"}
    proc, files = check_results(tmp_path, doc)
    row = [line for line in proc.stdout.splitlines() if line.startswith("| kind-e2e |")]
    assert row == ["| kind-e2e | [failure](%s) `a'b' / [c](https://d) '@somebody` |" % RUN_URL]
    assert "`a'b' | [c](https://d) '@somebody`" in promotion.why_not_green(
        "kind-e2e", VERSION, files["kind-e2e.json"], ASSETS)


def test_a_reason_is_never_a_whole_log(tmp_path):
    doc = needs(published_kind_e2e="failure")
    doc["published-kind-e2e"]["outputs"] = {"reason": "x" * 5000}
    assert len(check_results(tmp_path, doc)[1]["kind-e2e.json"]["reason"]) <= 300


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
    # `gh ... --jq .body` ends the text with one more line end
    proc = run("release-text", stage, *args, stdin=body + "\n" * (stage != "candidate"))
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
    # the text of k4all#258, which also says what was not tested
    assert tested == "<!-- k4all:tested -->\n" + release_notes.tests_section([
        {"level": "kind", "result": "passed", "link": RUN_URL},
        {"level": "vm", "name": results.LEVELS["vm-sync"][1], "result": "passed",
         "link": RUN_URL}])
    assert "| Several nodes in a lab | not tested |" in tested and "arm64" in tested
    # once more, as after a promotion that stopped halfway: the same text
    assert release_text(tmp_path, "promoted", text, DECISION).stdout == text


def test_by_hand_only_the_mark_goes_away(tmp_path):
    candidate = release_text(tmp_path, "candidate", BODY).stdout + CHANGED
    proc = release_text(tmp_path, "promoted", candidate)
    assert proc.returncode == 0
    assert IN_TEST not in proc.stdout and "What was tested" not in proc.stdout
    assert "<!-- k4all:tested -->\n<!-- /k4all:tested -->\n" in proc.stdout


# --- the restore test (k4all#572) ------------------------------------------------------
def restore_result(tmp_path, doc):
    proc = run("restore-result", "--needs", "-", "--run", RUN_URL, "--dir", tmp_path / "out", stdin=doc)
    file = tmp_path / "out" / "restore.json"
    return proc, json.loads(file.read_text()) if file.exists() else None


@pytest.mark.parametrize("job, result", [
    ({"result": "success", "outputs": {}}, {"result": "passed"}),
    ({"result": "failure", "outputs": {}}, {"result": "failure"}),
    ({"result": "cancelled"}, {"result": "cancelled"}),
    ({"result": "failure", "outputs": {"reason": "refused download: github.com (HTTP 429)"}},
     {"result": "failure", "reason": "refused download: github.com (HTTP 429)"})])
def test_the_restore_test_leaves_a_result_in_the_form_of_the_others(tmp_path, job, result):
    proc, found = restore_result(tmp_path, json.dumps({
        "look": {"result": "success", "outputs": {"version": "v2.8.5", "assets": json.dumps(ASSETS)}},
        "restore": job}))
    assert proc.returncode == 0, proc.stderr
    assert found == dict({"check": "restore", "version": "v2.8.5", "assets": ASSETS, "run": RUN_URL}, **result)
    green = promotion.why_not_green("restore", "v2.8.5", found, ASSETS)
    assert (green is None) is (result["result"] == "passed")
    assert "| restore | [%s](%s)" % (result["result"], RUN_URL) in proc.stdout


@pytest.mark.parametrize("doc", ["", "[]", '{"look": {"outputs": {}}, "restore": {"result": "success"}}',
                                 '{"look": {"outputs": {"version": "v2.8.5", "assets": "{}"}}}'])
def test_jobs_that_are_not_the_ones_of_the_restore_test_write_nothing(tmp_path, doc):
    proc, found = restore_result(tmp_path, doc)
    assert (proc.returncode, found) == (1, None) and "error: cannot read" in proc.stderr


def test_without_the_published_digests_a_restore_test_is_not_green(tmp_path):
    _, found = restore_result(tmp_path, json.dumps({
        "look": {"outputs": {"version": "v2.8.5", "assets": "{}"}}, "restore": {"result": "success"}}))
    assert found["result"] == "the assets of the release could not be read"


@pytest.mark.parametrize("version, kind, needed", [
    ("v2.8.2", "node", False), ("v2.8.3", "node", False), ("v2.8.4", "node", False), ("v2.8.5", "node", True),
    ("v2.8.5", "cluster", False), ("v2.8.12", "node", True), ("v2.9.0", "node", True), ("v2.8.5-rc.1", "node", False)])
def test_which_release_needs_the_restore_test(version, kind, needed):
    assert restore_test.needed(version, kind) is needed


def test_the_workflow_asks_for_the_files_of_a_release_that_needs_the_test(tmp_path):
    releases = tmp_path / "bootc" / "upgrade" / "releases.yaml"
    releases.parent.mkdir(parents=True)
    releases.write_text(json.dumps({"releases": [
        entry(tag, "patch", "v2.7.0", "1.36.8", "1.36", 45, syncManifest=True) for tag in ("v2.8.4", "v2.8.5")],
        "clusterPatches": []}))

    def due(version, *more):
        proc = run("restore-due", version, "--repo", tmp_path, *more, stdin=json.dumps(release(tag_name=version)))
        assert proc.returncode == 0, proc.stderr
        return proc.stdout
    assert json.loads(due("v2.8.5")) == ASSETS and due("v2.8.5", "--needed") == "yes\n"
    for version in ("v2.8.4", "v2.8.5-rc.1", "v2.8.9"):
        assert due(version) == due(version, "--needed") == ""
    # another release, or a draft, is no answer
    assert run("restore-due", "v2.8.5", "--repo", tmp_path, stdin=json.dumps(
        release(tag_name="v2.8.4"))).returncode == 1


def test_every_check_has_its_place_in_what_was_tested():
    checks = {results.LINT, restore_test.CHECK, *lab_gate.CHECK.values()}.union(*promotion.CHECKS.values())
    assert set(results.LEVELS) == checks
    assert {level for level, _ in results.LEVELS.values()} == set(release_notes.LEVELS)
    text = results.tested([{"check": check, "result": "passed", "run": RUN_URL}
                           for check in sorted(checks)])
    assert text.count("[passed](%s)" % RUN_URL) == len(checks)


# What people do to the text of a release while it waits.
TEXTS = {
    "none of the marks": BODY,
    "no line end": BODY.rstrip("\n"),
    "many line ends": BODY + "\n\n\n",
    "spaces and tabs": "## T  \n\n  a\t\n\n\n\nb   ",
    "CRLF": (BODY + CHANGED).replace("\n", "\r\n"),
    "other letters": "## T\n\n\u00e8 \u2013 \U0001f680 \\1 \\g<0> `$(id)` <!-- a comment -->\n",
    "what was tested, by hand": BODY + "### What was tested\n\nBy me.\n",
}


def promoted_bytes(tmp_path, body, decision, stage="promoted"):
    """`release-text promoted`, in bytes: text mode would hide the line ends. The
    text comes from `gh ... --jq .body`, which ends it with one more line end."""
    (tmp_path / "decision.json").write_text(json.dumps(decision))
    proc = subprocess.run(
        [sys.executable, SCRIPT, "release-text", stage,
         *(["--decision", tmp_path / "decision.json"] if decision else [])],
        input=body.encode() + b"\n", capture_output=True, check=True)
    return proc.stdout.decode(), proc.stderr.decode()


@pytest.mark.parametrize("name", TEXTS)
def test_a_text_without_the_marks_gets_what_was_tested_at_its_end(tmp_path, name):
    # a candidate from before this, as v2.8.1, or a text that somebody wrote again
    body = TEXTS[name]
    assert promoted_bytes(tmp_path, body, None) == (body, "")
    text, said = promoted_bytes(tmp_path, body, DECISION)
    assert text.startswith(body) and said == ""
    added = text[len(body):]
    assert added.lstrip("\r\n") == "<!-- k4all:tested -->\n%s<!-- /k4all:tested -->\n" \
        % results.tested(DECISION["results"])
    # behind one empty line, or Markdown takes it for a part of the last one
    ends = len(re.search(r"(?:\r?\n)*\Z", body).group().replace("\r", ""))
    assert len(added) - len(added.lstrip("\n")) == max(0, 2 - ends)
    # a promotion that is done again finds its place, and adds no second one
    assert promoted_bytes(tmp_path, text, DECISION)[0] == text


@pytest.mark.parametrize("name", TEXTS)
@pytest.mark.parametrize("decision", [None, DECISION])
def test_only_the_two_places_change(tmp_path, name, decision):
    # byte for byte, in front of, between and behind them
    parts = TEXTS[name], TEXTS[name] + "\n\n## More\n\n\n", TEXTS[name]
    notice = "<!-- k4all:in-test -->\nwhat somebody made of it\n<!-- /k4all:in-test -->\n"
    place = "<!-- k4all:tested -->%s<!-- /k4all:tested -->"
    before = parts[0] + notice + parts[1] + place % "\nold\n" + parts[2]
    text, said = promoted_bytes(tmp_path, before, decision)
    assert said == ""
    assert text == parts[0] + parts[1] + (
        place % ("\n" + results.tested(DECISION["results"])) if decision else place % "\nold\n"
    ) + parts[2]


def test_only_the_empty_line_after_the_notice_goes_with_it(tmp_path):
    body = "## T\n\n<!-- k4all:in-test -->\nx\n<!-- /k4all:in-test -->\n\n\n\nMore\n"
    assert promoted_bytes(tmp_path, body, None)[0] == "## T\n\n\n\nMore\n"


def test_what_was_tested_is_text_and_no_pattern(tmp_path):
    link = "https://example.org/\\1\\g<0>"
    decision = {"results": [{"check": "vm-sync", "result": "passed", "run": link}]}
    candidate = release_text(tmp_path, "candidate", BODY).stdout
    assert "[passed](%s)" % link in promoted_bytes(tmp_path, candidate, decision)[0]


@pytest.mark.parametrize("change", [
    # somebody wrote other words, and lost a mark
    lambda text: text.replace("<!-- k4all:in-test -->\n", "").replace(
        "In test: clusters do not take it yet", "Clusters do not take it yet"),
    lambda text: text.replace("<!-- k4all:in-test -->\n", ""),
    lambda text: text.replace("<!-- /k4all:in-test -->\n", ""),
    # both marks are gone, and the words are there
    lambda text: text.replace("<!-- k4all:in-test -->\n", "").replace(
        "<!-- /k4all:in-test -->\n", "")])
@pytest.mark.parametrize("decision", [None, DECISION])
def test_a_notice_that_stays_is_said(tmp_path, change, decision):
    # Latest, and "clusters do not take it yet": somebody has to take it out
    candidate = release_text(tmp_path, "candidate", BODY).stdout
    lost = change(candidate)
    assert lost != candidate
    text, said = promoted_bytes(tmp_path, lost, decision)
    assert "lusters do not take it yet" in text and "Do this." in text
    assert "warning" in said and "In test" in said and "by hand" in said
    assert promoted_bytes(tmp_path, candidate, decision)[1] == ""


def test_a_mark_that_is_there_twice_takes_no_text_away(tmp_path):
    # the first one has no end: what is between them is somebody's text
    text = "## T\n\n<!-- k4all:tested -->\n\nkept\n\n" \
        "<!-- k4all:tested -->\n<!-- /k4all:tested -->\n"
    assert "\nkept\n" in promoted_bytes(tmp_path, text, DECISION)[0]


@pytest.mark.parametrize("decision", [None, DECISION])
def test_a_text_that_was_edited_in_the_browser_is_understood(tmp_path, decision):
    # GitHub's form sends CRLF
    candidate = release_text(tmp_path, "candidate", BODY).stdout
    text, said = promoted_bytes(tmp_path, candidate.replace("\n", "\r\n"), decision)
    assert text.startswith("## K4All v2.8.1\r\n\r\nA cluster patch") and said == ""
    assert ("What was tested" in text) is (decision is not None)


def test_one_mark_that_is_lost_takes_no_text_away(tmp_path):
    candidate = release_text(tmp_path, "candidate", BODY).stdout
    lost = candidate.replace("<!-- /k4all:in-test -->\n", "")
    assert lost != candidate
    text = release_text(tmp_path, "promoted", lost, DECISION).stdout
    assert "A cluster patch" in text and "Do this." in text


# --- the text of a release that failed ----------------------------------------------
FAILED = "**It failed its tests. Do not install it.**"


def test_a_release_that_failed_says_so_in_the_place_of_the_notice(tmp_path):
    candidate = release_text(tmp_path, "candidate", BODY).stdout + CHANGED
    proc = release_text(tmp_path, "failed", candidate)
    assert (proc.returncode, proc.stderr) == (0, "")
    text = proc.stdout
    assert text.count(FAILED) == 1 and IN_TEST not in text
    assert text.index("## K4All v2.8.1") < text.index(FAILED) < text.index("A cluster patch")
    # all else is as it was
    end = "<!-- /k4all:in-test -->\n"
    assert text.partition(end)[2] == candidate.partition(end)[2]
    assert release_text(tmp_path, "failed", text).stdout == text
    # a repeat of the test passed, and the release is promoted after all
    assert release_text(tmp_path, "promoted", text, DECISION).stdout == \
        release_text(tmp_path, "promoted", candidate, DECISION).stdout


MARKED = "<!-- k4all:in-test -->\n> [!CAUTION]\n> %s\n<!-- /k4all:in-test -->" % FAILED


@pytest.mark.parametrize("name", TEXTS)
def test_a_text_without_the_marks_gets_the_warning_after_its_title(tmp_path, name):
    # byte for byte, also the line ends
    title, rest = re.fullmatch(r"([^\r\n]*)(.*)", TEXTS[name], re.S).groups()
    text = title + "\n\n" + MARKED + "\n" + rest
    assert promoted_bytes(tmp_path, TEXTS[name], None, "failed") == (text, "")
    assert promoted_bytes(tmp_path, text, None, "failed") == (text, "")


@pytest.mark.parametrize("name", TEXTS)
def test_the_warning_changes_nothing_but_the_place_of_the_notice(tmp_path, name):
    notice = "<!-- k4all:in-test -->\r\nwhat somebody made of it\r\n<!-- /k4all:in-test -->"
    text = TEXTS[name] + "%s" + "\r\n\n" + TEXTS[name]
    text = text.replace("%s", MARKED), text.replace("%s", notice)
    assert promoted_bytes(tmp_path, text[1], None, "failed") == (text[0], "")


@pytest.mark.parametrize("change", [
    lambda text: text.replace("<!-- k4all:in-test -->\n", ""),
    lambda text: text.replace("<!-- /k4all:in-test -->\n", ""),
    lambda text: re.sub("<!-- /?k4all:in-test -->\n", "", text),
    lambda text: re.sub("<!-- /?k4all:in-test -->\n", "", text).replace("\n", "\r\n")])
@pytest.mark.parametrize("decision", [None, DECISION])
def test_a_promoted_release_that_still_says_do_not_install_it_is_said(tmp_path, change, decision):
    marked = release_text(tmp_path, "failed", BODY).stdout
    text, said = promoted_bytes(tmp_path, change(marked), decision)
    assert FAILED in text
    assert "warning" in said and "failed" in said and "by hand" in said
    assert promoted_bytes(tmp_path, marked, decision)[1] == ""


def test_a_failed_release_that_still_says_in_test_is_said(tmp_path):
    lost = release_text(tmp_path, "candidate", BODY).stdout.replace("<!-- k4all:in-test -->\n", "")
    proc = release_text(tmp_path, "failed", lost)
    assert FAILED in proc.stdout and "Do this." in proc.stdout
    assert "warning" in proc.stderr and "by hand" in proc.stderr


# The last argument is the expression of --jq, or the file with the text.
FAKE_GH = """#!/bin/bash
echo "gh $1 $2 $3" >> calls
[[ " $* " == *" --repo gpillon/k4all "* ]] || exit 1
case "$1 $2" in
  "release view") jq -r "${@: -1}" "$3.json" ;;
  "release edit") jq --rawfile body "${@: -1}" '.body = $body' "$3.json" > new && mv new "$3.json" ;;
esac
"""


def the_docs(stage="failed"):
    with open(os.path.join(REPO, "docs", "releasing.md"), encoding="utf-8") as fh:
        (command,) = [block for block in re.findall(r"^ *```bash\n(.*?)```", fh.read(), re.S | re.M)
                      if "release-text " + stage in block]
    assert command.count("V=vX.Y.Z ") == 1
    return command.replace("V=vX.Y.Z ", "V=v2.8.2 ")


def docs_command(tmp_path, body, stage="failed", command=None, **release):
    """(exit code, text of v2.8.2 after it, calls of gh) of the command in the docs."""
    folder = tmp_path / "docs"
    (folder / "bin").mkdir(parents=True)
    os.symlink(os.path.join(REPO, "bootc"), folder / "bootc")
    (folder / "bin" / "gh").write_text(FAKE_GH)
    (folder / "bin" / "gh").chmod(0o755)
    if body is not None:
        (folder / "v2.8.2.json").write_text(json.dumps({"isPrerelease": True, "body": body, **release}))
    proc = subprocess.run(
        ["bash", "-c", command or the_docs().replace("text failed", "text " + stage)], cwd=folder,
        env=dict(os.environ, PATH="%s:%s" % (folder / "bin", os.environ["PATH"])),
        capture_output=True, text=True)
    calls = (folder / "calls").read_text().splitlines()
    text = json.loads((folder / "v2.8.2.json").read_text())["body"] if body is not None else None
    shutil.rmtree(folder)
    return proc.returncode, text, calls


def test_the_command_of_the_docs_marks_a_release_that_failed(tmp_path):
    candidate = release_text(tmp_path, "candidate", BODY).stdout + CHANGED
    marked = release_text(tmp_path, "failed", candidate).stdout
    assert FAILED in marked
    calls = ["gh release view v2.8.2", "gh release edit v2.8.2"]
    assert docs_command(tmp_path, candidate) == (0, marked, calls)
    assert docs_command(tmp_path, marked) == (0, marked, calls)     # a second time
    # the other way, as the docs say
    code, text, _ = docs_command(tmp_path, marked, "promoted")
    assert code == 0 and FAILED not in text and "k4all:in-test" not in text


@pytest.mark.parametrize("body, release", [
    (BODY, {"isPrerelease": False}),        # Latest, or it was
    ("", {}), (None, {})])                  # no text, and no such release
def test_the_command_of_the_docs_writes_only_into_a_prerelease_with_a_text(tmp_path, body, release):
    code, text, calls = docs_command(tmp_path, body, **release)
    assert code != 0 and text == body and calls == ["gh release view v2.8.2"]


def test_the_command_of_the_docs_names_the_release_once():
    # with two versions, one release would lose its text
    assert re.findall(r"v\d+\.\d+\.\d+", the_docs()) == ["v2.8.2"]


def test_no_command_of_the_docs_names_a_release():
    # Every number is a real release one day, and a copied command would change that one.
    with open(os.path.join(REPO, "docs", "releasing.md"), encoding="utf-8") as fh:
        blocks = re.findall(r"^ *```bash\n(.*?)```", fh.read(), re.S | re.M)
    commands = [line.partition("  #")[0] for block in blocks for line in block.splitlines()]
    assert len(blocks) > 30 and [line for line in commands if re.search(r"v\d+\.\d+\.\d+", line)] == []


# --- a release that was given up ------------------------------------------------------------
def give_up(tmp_path, body=None, version="v2.9.0", listed="v2.9.0", **fields):
    """The process of `release-text given-up` with an entry of ``listed``."""
    folder = tmp_path / "given" / "bootc" / "upgrade"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "releases.yaml").write_text(json.dumps({"releases": [], "givenUp": [dict(
        {"version": listed, "date": "2027-01-08", "reason": "It loses\n  the routes.",
         "wasLatest": False}, **fields)]}))
    if body is None:
        body = release_text(tmp_path, "candidate", BODY).stdout + CHANGED
    return run("release-text", "given-up", "--version", version, "--repo", tmp_path / "given", stdin=body + "\n")


def said_first(text):
    """What the warning says, as one line."""
    return " ".join(text[:text.index("A cluster patch")].replace("> ", "").replace(">", "").split())


def test_a_given_up_release_says_so_first(tmp_path):
    proc = give_up(tmp_path)
    assert (proc.returncode, proc.stderr) == (0, "")
    said = said_first(proc.stdout)
    for words in ("**v2.9.0 was given up. Do not install it.** It loses the routes. No cluster is offered it.",
                  "A cluster on it stays as it is and gets no fixes.",
                  "The next minor release takes its place, and a cluster on v2.9.0 can go there when that is "
                  "the Latest release."):
        assert words in said
    assert IN_TEST not in proc.stdout and proc.stdout.endswith(CHANGED)
    # it takes the place of the warning that the release failed, and of its own first text
    failed = release_text(tmp_path, "failed", release_text(tmp_path, "candidate", BODY).stdout + CHANGED)
    assert give_up(tmp_path, failed.stdout).stdout == proc.stdout
    later = give_up(tmp_path, proc.stdout, replacedBy="v2.10.0")
    assert "v2.10.0 takes its place, and" in said_first(later.stdout)
    assert later.stdout.count("CAUTION") == 1


def test_the_command_of_the_docs_marks_a_given_up_release(tmp_path):
    marked = give_up(tmp_path, version="v2.8.2", listed="v2.8.2").stdout
    candidate = release_text(tmp_path, "candidate", BODY).stdout + CHANGED
    command = the_docs("given-up")
    assert re.findall(r"v\d+\.\d+\.\d+", command) == ["v2.8.2"]     # named once
    command = command.replace(
        "given-up", "given-up --repo %s" % (tmp_path / "given"))
    calls = ["gh release view v2.8.2", "gh release edit v2.8.2"]
    assert docs_command(tmp_path, candidate, command=command) == (0, marked, calls)
    # Latest, or nobody gave it up
    assert docs_command(tmp_path, candidate, command=command, isPrerelease=False)[:2] != (0, marked)
    give_up(tmp_path)
    assert docs_command(tmp_path, candidate, command=command) == (1, candidate, calls[:1])


def test_it_says_when_kubernetes_goes_back(tmp_path):
    said = said_first(give_up(tmp_path, replacedBy="v2.10.0", kubernetesGoesBack=True).stdout)
    assert ("v2.10.0 takes its place, with an older Kubernetes version, and Kubernetes does not go back. A "
            "cluster that was installed from v2.9.0 cannot go there: the upgrade does not start, and the "
            "cluster has to be installed again.") in said
    assert "can go there" not in said


def test_the_text_of_a_given_up_node_patch_names_no_minor(tmp_path):
    said = said_first(give_up(tmp_path, version="v2.8.4", listed="v2.8.4").stdout)
    assert "The next release takes its place" in said and "minor" not in said


@pytest.mark.parametrize("args, why", [
    ({"version": "v2.8.0"}, "`givenUp` of releases.yaml has no v2.8.0"),
    ({"date": "soon"}, "has no `date`"), ({"body": ""}, "the text of the release is empty")])
def test_without_an_entry_or_a_text_nothing_is_printed(tmp_path, args, why):
    proc = give_up(tmp_path, **args)
    assert (proc.returncode, proc.stdout) == (1, "") and why in proc.stderr and "Traceback" not in proc.stderr


@pytest.mark.parametrize("stage", ["candidate", "promoted", "failed"])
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


def test_a_check_without_a_place_is_named(tmp_path):
    decision = {"results": [{"check": "new", "result": "passed", "run": RUN_URL}]}
    proc = release_text(tmp_path, "promoted", BODY, decision)
    assert (proc.returncode, proc.stdout) == (1, "")
    assert "no level for the check new" in proc.stderr
