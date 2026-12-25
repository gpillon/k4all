"""The published files of a release are tested again, and each check leaves its
result for the promotion (#254): the jobs of build.yaml behind the two release
jobs, and what kind-e2e.yaml and vm-test.yaml do when that build calls them.

The planner's commands are tested in test_release_planner_results.py."""

import copy
import hashlib
import json
import os
import re
import stat
import subprocess

import pytest
import yaml

from conftest import HANG, REPO
from planner import UPGRADE         # which also makes release_planner importable
from release_planner import promotion, results
from test_release_path import BY_HAND, needs, step, workflow
from test_vm_test import IMAGE_RELEASE, PATCH as SYNCED, patch_manifest_bytes, sync_graph_doc

VM_TEST = "./.github/workflows/vm-test.yaml"
KIND_E2E = "./.github/workflows/kind-e2e.yaml"
RELEASING = {"release", "release-cluster-patch"}
CHECKING = {"published-kind-e2e", "published-vm-sync", "published-vm-test"}
# The required checks of main (the ruleset). A job that is skipped makes a check
# run with its own name, and a skipped check counts as a green one.
REQUIRED = {"lint-and-test", "chart-pins", "coupled-pins", "kind-e2e", "change-fragment"}
ASSETS = "${{ needs.published.outputs.assets }}"


def digest(data):
    return "sha256:" + hashlib.sha256(data if isinstance(data, bytes) else data.encode()).hexdigest()


# --- which jobs run ---------------------------------------------------------------
def truth(condition, jobs, inputs, known, cancelled):
    """The value of a job's `if`, as GitHub evaluates it. ``known``: {job:
    (result, outputs)} of the jobs that it needs."""
    text = re.sub(r"^\s*\$\{\{(.*)\}\}\s*$", r"\1", str(condition), flags=re.S)
    assert "${{" not in text, condition

    def value(match):
        path = match.group(0).split(".")
        if path[0] == "needs":
            result, outputs = known[path[1]]            # KeyError: a job that it does not need
            if path[2] == "result":
                return repr(result)
            assert path[3] in jobs[path[1]]["outputs"], match.group(0)
            return repr(outputs.get(path[3], ""))
        return repr(inputs[".".join(path)])
    parts = re.split(r"('[^']*')", text)
    for i in range(0, len(parts), 2):
        part = re.sub(r"\b(?:needs|github)\.[\w.-]+", value, parts[i])
        part = part.replace("&&", " and ").replace("||", " or ")
        parts[i] = re.sub(r"!(?!=)", " not ", part)
    names = {"always": lambda: True, "cancelled": lambda: cancelled,
             "startsWith": lambda text, start: text.startswith(start)}
    return bool(eval(" ".join("".join(parts).split()), {"__builtins__": {}}, names))


def build(outcome=(), again=None, jobs=None, **version):
    """{job: its result} of a build. ``version``: the outputs of the version job.
    ``outcome``: {job: the result it has when it runs}; "cancelled" cancels the
    build there. ``again``: the results of the attempt before, for "Re-run failed
    jobs"."""
    jobs = jobs or workflow()["jobs"]
    assert {other for job in jobs.values() for other in needs(job)} <= set(jobs)
    outputs = {"version": dict({"version": "v2.8.1", "is_tag": "true", "prerelease": "false",
                                "path": "image", "released": ""}, **version)}
    outcome, found, order, stopped = dict(outcome), {}, [], set()
    while len(order) < len(jobs):
        order += [name for name in jobs if name not in order and set(needs(jobs[name])) <= set(order)]

    def above(name):
        direct = set(needs(jobs[name]))
        return direct.union(*map(above, direct))
    # GitHub runs the failed ones again, and every job that needs one of them
    if again:
        bad = {name for name, result in again.items() if result in ("failure", "cancelled")}
        kept = {name for name in jobs if name not in bad and not above(name) & bad}
    for name in order:
        if again and name in kept:
            found[name] = again[name]
            continue
        condition = str(jobs[name].get("if", ""))
        # what does not wait for the job that was cancelled ran beside it
        cancelled = bool(above(name) & stopped)
        green = all(found[other] == "success" for other in above(name))
        if not re.search(r"\b(always|cancelled|success|failure)\(\)", condition) and (
                not green or cancelled):
            found[name] = "skipped"
            continue
        known = {other: (found[other], outputs.get(other, {})) for other in needs(jobs[name])}
        runs = not condition or truth(condition, jobs, {"github.event.inputs.build_iso": version.get(
            "build_iso", "false")}, known, cancelled)
        found[name] = outcome.get(name, "success") if runs else "skipped"
        if runs and (found[name] == "cancelled" or stopped and not cancelled):
            found[name] = "cancelled"
            stopped.add(name)
    return found


def ran(found):
    return {name for name, result in found.items() if result != "skipped"}


IMAGE = {"build-image", "push-manifest", "build-iso", "vm-test", "release"}
PATCH = {"cluster-patch", "vm-sync", "release-cluster-patch"}
ALWAYS = {"test", "version", "release-pins"}
AFTER_IMAGE = {"published", "published-kind-e2e", "published-vm-test", "check-results"}
AFTER_PATCH = {"published", "published-kind-e2e", "published-vm-sync", "check-results"}
# A node patch that took the cluster patch v2.8.2 over (#255).
TOOK_OVER = {"version": "v2.8.3", "sync_of": "v2.8.2", "sync_image": "v2.8.0"}


@pytest.mark.parametrize("prerelease", ["false", "true"])       # true: a rehearsal, vX.Y.Z-rc.N
def test_the_build_of_a_tag_tests_what_it_published(prerelease):
    found = build(prerelease=prerelease)
    assert ran(found) == ALWAYS | IMAGE | AFTER_IMAGE | {"vm-summary"}
    found = build(prerelease=prerelease, path="cluster-patch")
    assert ran(found) == ALWAYS | PATCH | AFTER_PATCH | {"vm-summary"}
    assert set(found.values()) == {"success", "skipped"}


def test_a_takeover_of_another_class_is_tested_as_both():
    found = build(**TOOK_OVER)
    assert ran(found) == ALWAYS | IMAGE | AFTER_IMAGE | {"published-vm-sync", "vm-summary"}
    # also when only its published files are tested again
    found = build(released="true", **TOOK_OVER)
    assert ran(found) - {"test", "version", "release-pins"} == AFTER_IMAGE | {"published-vm-sync"}


def test_nothing_is_built_when_the_first_job_says_no():
    # its step "One candidate at a time" (test_release_planner_candidates.py)
    for path in ("image", "cluster-patch"):
        assert ran(build({"version": "failure"}, path=path)) == {"test", "version"}
    # and the same run goes on when it is started again
    again = build({"version": "failure"})
    assert ran(build(again=again)) == ALWAYS | IMAGE | AFTER_IMAGE | {"vm-summary"}


def test_a_build_without_a_tag_is_the_one_it_was():
    branch = dict(version="main", is_tag="false")               # a push, and the nightly
    assert ran(build(**branch)) == ALWAYS | {"build-image", "push-manifest"}
    dispatch = dict(version="v2.9.0", is_tag="false", build_iso="true")
    assert ran(build(**dispatch)) == ALWAYS | IMAGE - {"release"} | {"vm-summary"}
    assert ran(build(path="cluster-patch", is_tag="false")) == \
        ALWAYS | PATCH - {"release-cluster-patch"} | {"vm-summary"}


@pytest.mark.parametrize("path, bad", [
    ("image", "test"), ("image", "release-pins"), ("image", "build-iso"), ("image", "vm-test"),
    ("cluster-patch", "test"), ("cluster-patch", "release-pins"),
    ("cluster-patch", "cluster-patch"), ("cluster-patch", "vm-sync")])
def test_a_build_that_publishes_nothing_leaves_no_result(path, bad):
    found = build({bad: "failure"}, path=path)
    assert not ran(found) & (RELEASING | CHECKING | {"published", "check-results"})


@pytest.mark.parametrize("path, release, checks", [
    ("image", "release", AFTER_IMAGE), ("cluster-patch", "release-cluster-patch", AFTER_PATCH)])
def test_a_release_job_that_fails_leaves_red_results_and_is_run_again(path, release, checks):
    # it can fail after it published: the results say that nobody tested the files
    first = build({release: "failure"}, path=path)
    assert ran(first) & (checks | CHECKING) == {"check-results"}
    second = build(again=first, path=path)
    assert checks <= ran(second)
    assert all(second[name] == "success" for name in checks)


@pytest.mark.parametrize("path, checks", [("image", AFTER_IMAGE), ("cluster-patch", AFTER_PATCH)])
def test_a_red_check_leaves_its_result_and_can_run_again(path, checks):
    for bad in checks - {"check-results"}:
        for word in ("failure", "cancelled"):
            first = build({bad: word}, path=path)
            assert first["check-results"] == "success", (bad, word)
            second = build(again=first, path=path)
            assert {second[name] for name in checks} == {"success"}, (bad, word)
        # one red check stops no other
        assert build({"published-kind-e2e": "failure"}, path=path)[
            "published-vm-sync" if path == "cluster-patch" else "published-vm-test"] == "success"


def test_all_jobs_again_never_build_the_image_of_a_published_release():
    # "Re-run all jobs": the image under the tag is the one that nodes follow,
    # and the graph has its digest. Only the tests of the published files run.
    found = build(released="true")
    assert ran(found) == ALWAYS | AFTER_IMAGE
    assert {found[name] for name in AFTER_IMAGE} == {"success"}
    # a cluster patch has no image: its jobs run, and write nothing to the release
    assert ran(build(released="true", path="cluster-patch")) == \
        ALWAYS | PATCH | AFTER_PATCH | {"vm-summary"}
    # and its published files are tested also when main moved on since the cut
    found = build({"cluster-patch": "failure"}, released="true", path="cluster-patch")
    assert AFTER_PATCH <= ran(found)


def test_the_version_job_asks_whether_the_tag_is_published(tmp_path):
    job = workflow()["jobs"]["version"]
    assert job["outputs"]["released"] == "${{ steps.released.outputs.released }}"
    asks = [part for part in job["steps"] if part.get("id") == "released"]
    assert len(asks) == 1 and asks[0]["if"] == "steps.version.outputs.is_tag == 'true'"
    for draft, want in (("true", "false"), ("false", "true")):
        proc, found = shell(tmp_path, asks[0], VERSION="v2.8.1", GH_LIST=json.dumps(
            [{"tagName": "v2.8.1", "isDraft": draft == "true"}]))
        assert proc.returncode == 0, proc.stderr
        assert found == {"released": want}
    proc, found = shell(tmp_path, asks[0], VERSION="v2.8.1", GH_LIST="")
    assert proc.returncode != 0 and found == {}         # no answer is no "false"


# --- the jobs ---------------------------------------------------------------------
def test_no_job_of_the_build_has_the_name_of_a_required_check():
    for name, job in workflow()["jobs"].items():
        assert not {name, job.get("name")} & REQUIRED, name


def test_the_checks_get_the_files_of_the_release_and_their_digests():
    jobs = workflow()["jobs"]
    kind, sync, vm = (jobs["published-" + name] for name in ("kind-e2e", "vm-sync", "vm-test"))
    version = "${{ needs.version.outputs.version }}"
    assert (kind["uses"], kind["with"]) == (KIND_E2E, {"candidate_version": version, "assets": ASSETS})
    # A rehearsal can come before the release of its image: the ISO is then an artifact.
    # A release that took a cluster patch over tests that one: its files, its image.
    assert (sync["uses"], sync["with"]) == (VM_TEST, {
        "candidate_version": "${{ needs.version.outputs.sync_of || needs.version.outputs.version }}",
        "assets": "${{ needs.published.outputs.sync_assets || needs.published.outputs.assets }}",
        "sync_assets": "release",
        "sync_from": "${{ needs.version.outputs.sync_image || needs.version.outputs.image_release }}",
        "iso_source": "${{ needs.cluster-patch.outputs.iso_source || 'release' }}",
        "iso_release": "${{ needs.cluster-patch.outputs.iso_release }}",
        "iso_run_id": "${{ needs.cluster-patch.outputs.iso_run_id }}",
        "evidence_name": "published-vm-sync", "graph_artifact": "published-vm-sync-graph"})
    assert (vm["uses"], vm["with"]) == (VM_TEST, {
        "candidate_version": version, "assets": ASSETS, "iso_source": "release",
        "graph_source": "release",
        "evidence_name": "published-vm-test", "graph_artifact": "published-vm-test-graph"})


def test_what_follows_the_publishing_only_reads():
    jobs = workflow()["jobs"]
    for name in CHECKING | {"published", "check-results"}:
        assert set(jobs[name].get("permissions", {"none": "write"}).values()) == {"read"}, name
        assert "secrets" not in jobs[name], name
        # a hosted runner: a lab must not be able to write these results
        assert jobs[name].get("runs-on", "ubuntu-latest") == "ubuntu-latest", name
        # without it a red check would be a green one
        assert "continue-on-error" not in json.dumps(jobs[name]), name
    # nothing waits for the tests of the published files but the results
    for name, job in jobs.items():
        if set(needs(job)) & CHECKING:
            assert name == "check-results"


def test_nothing_in_the_build_makes_a_release_latest():
    with open(os.path.join(REPO, ".github", "workflows", "build.yaml"), encoding="utf-8") as fh:
        text = fh.read()
    assert set(re.findall(r"make_latest: *(\S+)", text)) == {"false"}
    assert not re.findall(r"--latest(?!=false)", text)
    assert "--prerelease=false" not in text
    assert "id: latest" not in text


def test_a_release_job_ends_before_the_tests_begin():
    # a person who follows the steps by hand reads them in the summary
    for name in RELEASING:
        assert workflow()["jobs"][name]["steps"][-1]["name"] == BY_HAND


# --- the steps --------------------------------------------------------------------
# gh, curl and sleep: `gh release list` prints $GH_LIST, `gh api` the file
# $GH_API, or $GH_API.<tag>, once it was asked $GH_FAILS times, curl gives $SERVED/<the end of the URL>.
FAKES = {"gh": """
echo "gh $*" >> "$LOG"
case "$1 $2" in
    "release list") [ -n "$GH_LIST" ] && echo "$GH_LIST" ;;
    api*) [ "$(grep -c '^gh api' "$LOG")" -gt "${GH_FAILS:-0}" ] &&
        { cat "$GH_API.${2##*/}" 2>/dev/null || cat "$GH_API"; } ;;
    *) exit 2 ;;
esac
""", "curl": """
echo "curl $*" >> "$LOG"
while [ $# -gt 0 ]; do
    case "$1" in -o) out=$2; shift ;; https://*) url=$1 ;; esac
    shift
done
cp "$SERVED/${url##*/releases/}" "$out" || exit 22
""", "sleep": "", "docker": """
[ -n "$TAGGED" ] && echo "{\\"digest\\": \\"$TAGGED\\"}"
"""}


def shell(tmp_path, part, cwd=None, **env):
    """Run the script of a step in a checkout. (process, {output: value})"""
    tools = tmp_path / "bin"
    tools.mkdir(exist_ok=True)
    for name, text in FAKES.items():
        (tools / name).write_text("#!/bin/bash\n" + text)
        (tools / name).chmod((tools / name).stat().st_mode | stat.S_IXUSR)
    for name in ("output", "summary", "log"):
        (tmp_path / name).write_text("")
    if cwd is None:
        cwd = tmp_path / "checkout"
        cwd.mkdir(exist_ok=True)
        if not (cwd / "bootc").exists():
            (cwd / "bootc").symlink_to(os.path.join(REPO, "bootc"))
    clean = {name: value for name, value in os.environ.items() if not name.startswith("GITHUB_")}
    proc = subprocess.run(
        ["bash", "-e", "-c", part["run"]], cwd=cwd, capture_output=True, text=True, check=False,
        timeout=HANG, env=dict(
            clean, PATH="%s:%s" % (tools, os.environ["PATH"]), LOG=str(tmp_path / "log"),
            SERVED=str(tmp_path / "served"), GITHUB_OUTPUT=str(tmp_path / "output"),
            GITHUB_STEP_SUMMARY=str(tmp_path / "summary"), RUNNER_TEMP=str(tmp_path),
            GITHUB_REPOSITORY="o/r", GITHUB_SERVER_URL="https://github.com", GITHUB_RUN_ID="7",
            GITHUB_SHA="abc",
            **env))
    lines = (tmp_path / "output").read_text().splitlines()
    return proc, dict(line.split("=", 1) for line in lines)


FILES = {"k4all-bridge.sh": "bridge", "k4all-release.yaml": "manifest", "upgrade-graph.json": "graph"}


def published(**fields):
    return dict({"tag_name": "v2.8.1", "draft": False, "prerelease": True, "assets": [
        {"name": name, "state": "uploaded", "digest": digest(text), "created_at": "x"}
        for name, text in FILES.items()]}, **fields)


def test_the_digests_are_read_before_a_check_downloads_anything(tmp_path):
    job = workflow()["jobs"]["published"]
    assert job["outputs"] == {name: "${{ steps.assets.outputs.%s }}" % name
                              for name in ("assets", "sync_assets")}
    [read] = [part for part in job["steps"] if part.get("id") == "assets"]
    for name in CHECKING:
        assert "published" in needs(workflow()["jobs"][name])
    (tmp_path / "api").write_text(json.dumps(published()))
    # GitHub can need a moment until it gives a release that was just published
    for fails, code in ((0, 0), (3, 0), (99, 1)):
        proc, found = shell(tmp_path, read, VERSION="v2.8.1", GH_API=str(tmp_path / "api"),
                            GH_FAILS=str(fails), SYNC_OF="")
        assert proc.returncode == code, proc.stderr
        assert (tmp_path / "log").read_text().startswith("gh api repos/o/r/releases/tags/v2.8.1\n")
        if code == 0:
            assert json.loads(found["assets"]) == {name: digest(text) for name, text in FILES.items()}
        else:
            assert found == {}


def test_the_digests_of_what_it_took_over_are_read_too(tmp_path):
    [read] = [part for part in workflow()["jobs"]["published"]["steps"] if part.get("id") == "assets"]
    assert read["env"]["SYNC_OF"] == "${{ needs.version.outputs.sync_of }}"
    (tmp_path / "api").write_text(json.dumps(published(tag_name="v2.8.3")))
    other = published(tag_name="v2.8.2")
    other["assets"][0]["digest"] = digest("another")
    for doc, code in ((other, 0), (published(tag_name="v2.8.1"), 1), ({"message": "Not Found"}, 1)):
        (tmp_path / "api.v2.8.2").write_text(json.dumps(doc))
        proc, found = shell(tmp_path, read, VERSION="v2.8.3", GH_API=str(tmp_path / "api"),
                            SYNC_OF="v2.8.2")
        assert proc.returncode == code, proc.stderr
        if code == 0:
            assert json.loads(found["assets"])["k4all-bridge.sh"] == digest("bridge")
            assert json.loads(found["sync_assets"])["k4all-bridge.sh"] == digest("another")


def test_the_result_of_the_sync_is_one_of_the_release_that_took_over(tmp_path):
    for outcome, word in (({}, "passed"), ({"published-vm-sync": "failure"}, "failure")):
        found = run_check_results(tmp_path, build(outcome, **TOOK_OVER), **TOOK_OVER)
        assert set(found) == {name + ".json" for name in
                              ("lint-and-test", "kind-e2e", "vm-test", "vm-sync")}
        sync = found["vm-sync.json"]
        # the promotion of v2.8.3 reads it with the digests of v2.8.3
        assert (sync["version"], sync["result"]) == ("v2.8.3", word)
        assert sync["assets"] == found["vm-test.json"]["assets"]


def run_check_results(tmp_path, found, **version):
    """The scripts of the job check-results after the build ``found``."""
    job = workflow()["jobs"]["check-results"]
    listed = {name: {"result": found[name], "outputs": {}} for name in needs(job)}
    listed["version"]["outputs"] = dict({"version": "v2.8.1", "path": "image"}, **version)
    if found["published"] == "success":
        listed["published"]["outputs"]["assets"] = json.dumps(
            {name: digest(text) for name, text in FILES.items()})
    for old in (tmp_path / "checkout" / "results").glob("*"):
        old.unlink()
    [write] = [part for part in job["steps"] if "check-results" in part.get("run", "")]
    assert write["env"]["NEEDS"] == "${{ toJSON(needs) }}"
    proc, _ = shell(tmp_path, write, NEEDS=json.dumps(listed))
    assert proc.returncode == 0, proc.stderr
    return {path.name: json.loads(path.read_text())
            for path in (tmp_path / "checkout" / "results").iterdir()}


@pytest.mark.parametrize("path, checks", [
    ("image", promotion.CHECKS["node"]), ("cluster-patch", promotion.CHECKS["cluster"])])
def test_the_build_leaves_the_results_that_the_promotion_reads(tmp_path, path, checks):
    found = run_check_results(tmp_path, build(path=path), path=path)
    assert set(found) == {name + ".json" for name in [results.LINT, *checks]}
    assert {one["result"] for one in found.values()} == {"passed"}
    assert {one["run"] for one in found.values()} == {"https://github.com/o/r/actions/runs/7"}
    # each is an artifact of its own, with the file at its root
    kept = {part["with"]["name"]: part for part in workflow()["jobs"]["check-results"]["steps"]
            if part.get("uses", "").startswith("actions/upload-artifact@")}
    assert set(kept) == {"check-result-" + check for check in results.JOBS}
    for check in results.JOBS:
        part = kept["check-result-" + check]
        assert part["with"] == {
            "name": "check-result-" + check, "path": "results/%s.json" % check,
            "if-no-files-found": "error", "overwrite": True, "retention-days": 90}
        # the results of the other class are not there, and one upload that fails
        # keeps no other result back
        assert part["if"] == "${{ !cancelled() && hashFiles('results/%s.json') != '' }}" % check \
            or part["if"] == "${{ always() && hashFiles('results/%s.json') != '' }}" % check


@pytest.mark.parametrize("outcome", [
    {"published": "failure"}, {"published-kind-e2e": "failure"}, {"published-vm-test": "cancelled"},
    {"release": "failure"}, {"published-kind-e2e": "failure", "published-vm-test": "failure"}])
def test_a_check_that_is_not_green_leaves_a_result_that_says_so(tmp_path, outcome):
    found = build(outcome)
    assert found["check-results"] == "success"
    written = run_check_results(tmp_path, found)
    for check, job in results.JOBS.items():
        if check + ".json" in written and check != results.LINT:
            result = written[check + ".json"]["result"]
            assert (result == "passed") == (found[job] == "success"), check
            assert result == "passed" or result == found[job]


def test_the_results_know_every_job_they_speak_of():
    assert set(results.JOBS.values()) <= set(needs(workflow()["jobs"]["check-results"]))
    # `always()`, so that a build that somebody cancels has its results too
    assert "always()" in workflow()["jobs"]["check-results"]["if"]


# --- kind-e2e.yaml, called by the build -------------------------------------------
def kind(name="kind-e2e.yaml"):
    data = workflow(name)
    data["on"] = data.pop(True, data.get("on"))
    return data


def test_the_kind_e2e_takes_the_published_manifest_only_from_a_caller():
    on = kind()["on"]
    assert set(on) == {"pull_request", "workflow_dispatch", "workflow_call"}
    assert on["pull_request"] is None
    assert set(on["workflow_dispatch"]["inputs"]) == {"candidate_version"}
    assert set(on["workflow_call"]["inputs"]) == {"candidate_version", "assets"}
    assert all(one["required"] and one["type"] == "string"
               for one in on["workflow_call"]["inputs"].values())


def test_a_build_and_a_dispatch_do_not_cancel_each_other():
    # on the same tag, for the same version: without the run's id they share a group
    assert kind()["concurrency"]["group"] == (
        "kind-e2e-${{ inputs.assets && github.run_id || github.ref }}"
        "-${{ inputs.candidate_version }}")


MANIFEST = "bootc/overlay/usr/local/share/k4all-release.yaml"


def manifest_text(version):
    with open(os.path.join(REPO, MANIFEST), encoding="utf-8") as fh:
        return re.sub(r"(imageTag:).*", r"\1 " + version, fh.read(), count=1)


def choose_manifests(tmp_path, served=None, **env):
    """The step that chooses the manifests, in a repository with the tags v2.8.0,
    v2.8.1 and v2.8.2 (a node patch). Returns (process, from.yaml, to.yaml)."""
    repo = tmp_path / "repo"
    if not repo.exists():
        repo.mkdir()
        subprocess.run(["bash", "-ec", """
            git init -q . && git config user.email t@example.com && git config user.name t
            for path in upgrade tests overlay/usr/local/bin; do
              mkdir -p "$(dirname "bootc/$path")" && ln -s "$REPO/bootc/$path" "bootc/$path"; done
            mkdir -p "$(dirname "$MANIFEST")"
            for version in v2.8.0 v2.8.1 v2.8.2; do
              cp "$TEXTS/$version" "$MANIFEST" && git add "$MANIFEST" && git commit -qm "$version"
              git tag "$version"; done"""], cwd=repo, check=True, env=dict(
                  os.environ, REPO=REPO, MANIFEST=MANIFEST, TEXTS=str(texts(tmp_path))))
    if served is not None:
        path = tmp_path / "served" / "download" / "v2.8.1" / "k4all-release.yaml"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(served)
    for name in ("from.yaml", "to.yaml"):
        (tmp_path / name).unlink(missing_ok=True)
    [part] = [part for part in kind()["jobs"]["kind-e2e"]["steps"] if part.get("id") == "manifests"]
    proc, _ = shell(tmp_path, part, cwd=repo, MANIFEST=MANIFEST, GH_LIST=json.dumps(
        [{"tagName": "v2.8.0", "isDraft": False, "isPrerelease": False},
         {"tagName": "v2.8.1", "isDraft": False, "isPrerelease": True}]), **env)
    read = [(tmp_path / name).read_text() if (tmp_path / name).exists() else None
            for name in ("from.yaml", "to.yaml")]
    return (proc, *read)


def texts(tmp_path):
    path = tmp_path / "texts"
    path.mkdir()
    for version in ("v2.8.0", "v2.8.1", "v2.8.2"):
        (path / version).write_text(manifest_text("of-the-tag-" + version))
    return path


def test_the_kind_e2e_of_a_build_goes_to_the_published_manifest(tmp_path):
    text = manifest_text("v2.8.1")
    given = json.dumps({"k4all-release.yaml": digest(text), "upgrade-graph.json": digest("x")})
    proc, old, new = choose_manifests(tmp_path, text, CANDIDATE="v2.8.1", ASSETS=given)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert old == manifest_text("of-the-tag-v2.8.0") and new == text
    assert "published" in (tmp_path / "summary").read_text()
    # another file than the one with the digests is not tested
    proc, _, _ = choose_manifests(tmp_path, text + "\n", CANDIDATE="v2.8.1", ASSETS=given)
    assert proc.returncode != 0 and "k4all-release.yaml has sha256:" in proc.stderr
    # one that cannot be downloaded is not replaced by the tag's
    (tmp_path / "served" / "download" / "v2.8.1" / "k4all-release.yaml").unlink()
    proc, _, _ = choose_manifests(tmp_path, CANDIDATE="v2.8.1", ASSETS=given)
    assert proc.returncode != 0


def test_a_node_release_has_its_manifest_in_the_image_so_the_tag_s_is_taken(tmp_path):
    given = json.dumps({"upgrade-graph.json": digest("x"), "k4all-bridge.sh": digest("y")})
    proc, _, new = choose_manifests(tmp_path, CANDIDATE="v2.8.2", ASSETS=given)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert new == manifest_text("of-the-tag-v2.8.2")
    assert "curl" not in (tmp_path / "log").read_text()


def test_the_other_runs_of_the_kind_e2e_take_what_they_took(tmp_path):
    # a pull request: from the release that is no prerelease to the checkout
    proc, old, new = choose_manifests(tmp_path, CANDIDATE="", ASSETS="")
    assert proc.returncode == 0, proc.stderr
    assert old == manifest_text("of-the-tag-v2.8.0") and new == manifest_text("of-the-tag-v2.8.2")
    # a dispatch: the tag's manifest
    proc, _, new = choose_manifests(tmp_path, CANDIDATE="v2.8.1", ASSETS="")
    assert proc.returncode == 0 and new == manifest_text("of-the-tag-v2.8.1")
    assert "curl" not in (tmp_path / "log").read_text()


@pytest.mark.parametrize("assets", ["null", "[]", "not JSON"])
def test_digests_that_cannot_be_read_stop_the_kind_e2e(tmp_path, assets):
    proc, _, _ = choose_manifests(tmp_path, CANDIDATE="v2.8.1", ASSETS=assets)
    assert proc.returncode != 0


# --- vm-test.yaml, called by the build ----------------------------------------------
def test_the_other_callers_of_the_vm_test_change_nothing():
    data = kind("vm-test.yaml")
    inputs = data["on"]["workflow_call"]["inputs"]
    assert {name: inputs[name]["default"] for name in ("assets", "graph_source", "evidence_name")} \
        == {"assets": "", "graph_source": "latest", "evidence_name": "vm-test"}
    # a dispatch has none of them
    assert not {"assets", "graph_source", "evidence_name"} & set(
        data["on"]["workflow_dispatch"]["inputs"])
    build_jobs = workflow()["jobs"]
    for name in ("vm-test", "vm-sync"):
        assert not {"assets", "graph_source", "evidence_name"} & set(build_jobs[name]["with"])


def plan_step(name):
    return step(workflow("vm-test.yaml")["jobs"]["plan"], name)


def real_graph(version="v2.8.2", index="sha256:" + "a" * 64):
    """The graph that the release job of the node patch ``version`` publishes."""
    with open(os.path.join(UPGRADE, "releases.yaml"), encoding="utf-8") as fh:
        rows = yaml.safe_load(fh)["releases"]
    rows = [dict(row) for row in rows if row["version"].split(".")[1] in ("7", "8")]
    rows.append(dict(rows[-1], version=version, kind="patch", minFrom="v2.8.0"))
    for row in rows:
        row["indexDigest"] = index
    return {"schema": 1, "image": "ghcr.io/o/k4all-bootc", "releases": rows, "clusterPatches": []}


def plan(tmp_path, graph, given=None, **env):
    served = tmp_path / "served" / "download" / "v2.8.2"
    served.mkdir(parents=True, exist_ok=True)
    text = json.dumps(graph)
    (served / "upgrade-graph.json").write_text(text)
    env = dict({"CANDIDATE": "v2.8.2", "DIGEST": "", "HOP_FROM": "", "LINEAGE_FROM": "[]",
                "ISO_SOURCE": "release", "ISO_RUN_ID": "", "GRAPH_SOURCE": "release",
                "WORKFLOW_REF": "o/r/.github/workflows/build.yaml@refs/tags/v2.8.2",
                "IMAGE": "ghcr.io/o/k4all-bootc", "TAGGED": "sha256:" + "a" * 64,
                "ASSETS": json.dumps(given or {"upgrade-graph.json": digest(text)})}, **env)
    proc, found = shell(tmp_path, plan_step("The test graph and the start releases"), **env)
    return proc, found, tmp_path / "checkout" / "vm-test" / "upgrade-graph.json", text


def test_a_node_release_is_tested_with_the_graph_that_it_publishes(tmp_path):
    proc, found, path, text = plan(tmp_path, real_graph())
    assert proc.returncode == 0, proc.stdout + proc.stderr
    # as it is: nodes get these bytes once it is Latest
    assert path.read_text() == text
    assert found["digest"] == "sha256:" + "a" * 64
    assert [(job["id"], job["start"]) for job in json.loads(found["matrix"])] == [
        ("fresh", ""), ("hop-v2.8.0", "v2.8.0")]
    # not the graph of the Latest release
    log = (tmp_path / "log").read_text()
    assert "releases/download/v2.8.2/upgrade-graph.json" in log and "latest" not in log


@pytest.mark.parametrize("change, why", [
    ({"given": {"upgrade-graph.json": "sha256:" + "b" * 64}}, "upgrade-graph.json has"),
    ({"TAGGED": "sha256:" + "c" * 64}, "names"),        # the tag has another image by now
    ({"TAGGED": ""}, "names"),
    ({"GRAPH_SOURCE": "mine"}, "graph_source"),
    ({"HOP_FROM": '["v2.9.0"]'}, "v2.9.0"),             # no way from there to the candidate
])
def test_a_published_graph_that_nodes_could_not_use_is_red(tmp_path, change, why):
    change = dict(change)
    proc, found, _, _ = plan(tmp_path, real_graph(), change.pop("given", None), **change)
    assert proc.returncode != 0 and "matrix" not in found
    assert why in proc.stdout + proc.stderr


def test_a_graph_without_the_candidate_is_red(tmp_path):
    graph = real_graph()
    graph["releases"].pop()
    proc, found, _, _ = plan(tmp_path, graph)
    assert proc.returncode != 0 and "matrix" not in found


def test_the_sync_takes_the_published_files_and_compares_them(tmp_path):
    synced = patch_manifest_bytes()
    graph = json.dumps(sync_graph_doc(synced))
    served = tmp_path / "served" / "download" / SYNCED
    served.mkdir(parents=True)
    (served / "upgrade-graph.json").write_text(graph)
    (served / "k4all-release.yaml").write_bytes(synced)
    given = {"upgrade-graph.json": digest(graph), "k4all-release.yaml": digest(synced),
             "k4all-bridge.sh": digest("x")}
    env = {"CANDIDATE": SYNCED, "SYNC_FROM": IMAGE_RELEASE, "SYNC_ASSETS": "release", "ISO_SOURCE": "release"}
    part = plan_step("The graph and the manifest of the sync")
    for assets in (json.dumps(given), ""):      # empty: the weekly test, and a dispatch
        proc, found = shell(tmp_path, part, ASSETS=assets, **env)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert "sync" in found["matrix"]
    for name in ("upgrade-graph.json", "k4all-release.yaml"):
        proc, found = shell(tmp_path, part, **env, ASSETS=json.dumps(
            dict(given, **{name: "sha256:" + "b" * 64})))
        assert proc.returncode != 0 and found == {}
        assert name + " has" in proc.stderr


# --- the ISO of the candidate ---------------------------------------------------------
ISO = "k4all-bootstrap-v2.8.2-x86_64.iso.zst"


def fetch_iso(tmp_path, given, **env):
    """fetch-iso.sh for a release with an ISO in two parts."""
    src = tmp_path / "src"
    src.mkdir()
    (src / (ISO + ".part-aa")).write_text("an ")
    (src / (ISO + ".part-ab")).write_text("ISO")
    (tmp_path / "zstd").write_text('#!/bin/bash\ncat >"${@: -1}"\n')
    (tmp_path / "zstd").chmod(0o755)
    parts = {path.name: digest(path.read_bytes()) for path in src.iterdir()}
    if given is not None:
        env["ISO_ASSETS"] = json.dumps(dict({"upgrade-graph.json": digest("x")}, **given(parts)))
    proc = subprocess.run(
        [os.path.join(REPO, "bootc", "tests", "vm", "fetch-iso.sh"), "dir", str(src),
         str(tmp_path / "out")], capture_output=True, text=True, check=False, timeout=HANG,
        env=dict(os.environ, PATH="%s:%s" % (tmp_path, os.environ["PATH"]), **env))
    return proc, tmp_path / "out" / ISO[:-len(".zst")]


@pytest.mark.parametrize("given", [None, dict])        # None: the lab, a hop, an artifact
def test_the_parts_of_the_published_iso_are_compared(tmp_path, given):
    proc, iso = fetch_iso(tmp_path, given)
    assert proc.returncode == 0, proc.stderr
    assert iso.read_text() == "an ISO" and proc.stdout.splitlines()[-1] == str(iso)


@pytest.mark.parametrize("given", [
    lambda parts: dict(parts, **{ISO + ".part-ab": digest("another")}),
    lambda parts: dict(parts, **{ISO + ".part-ac": digest("one more")}),
    lambda parts: {ISO + ".part-aa": parts[ISO + ".part-aa"]},
    lambda parts: {}])
def test_an_iso_that_is_not_the_published_one_is_not_installed(tmp_path, given):
    proc, iso = fetch_iso(tmp_path, given)
    assert proc.returncode != 0 and not iso.exists()


def test_only_the_iso_of_the_candidate_is_compared():
    # the start of a hop, and the image release of a cluster patch, are others
    iso = step(workflow("vm-test.yaml")["jobs"]["vm"], "The ISO to install")
    assert iso["env"]["ISO_ASSETS"] == "${{ matrix.job == 'fresh' && inputs.assets || '' }}"


# --- two VM tests of one run -----------------------------------------------------------
def test_the_tests_before_and_after_the_publishing_keep_their_own_evidence():
    vm = workflow("vm-test.yaml")["jobs"]["vm"]
    assert step(vm, "Upload the evidence")["with"]["name"] == \
        "${{ inputs.evidence_name || 'vm-test' }}-${{ matrix.id }}"
    names = {}
    for name, job in workflow()["jobs"].items():
        if job.get("uses") == VM_TEST:
            given = job["with"]
            names[name] = (given.get("evidence_name", "vm-test"),
                           given.get("graph_artifact", "vm-test-graph"))
    # of one build: of an image, of a cluster patch, or of an image that took one over
    assert set(names) == {"vm-test", "vm-sync", "published-vm-test", "published-vm-sync"}
    for one, other in (("vm-test", "published-vm-test"), ("vm-sync", "published-vm-sync"),
                       ("vm-test", "published-vm-sync"), ("published-vm-test", "published-vm-sync")):
        assert not set(names[one]) & set(names[other])


def test_the_model_of_the_conditions_finds_a_missing_status_function():
    # the trap that this file is for: a skipped job far above skips everything
    jobs = copy.deepcopy(workflow()["jobs"])
    condition = jobs["published-kind-e2e"]["if"]
    assert "!cancelled() && " in condition
    jobs["published-kind-e2e"]["if"] = condition.replace("!cancelled() && ", "")
    assert build(jobs=jobs)["published-kind-e2e"] == "skipped"
