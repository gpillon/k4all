"""release-planner.py kind-due and kind-manifests: when the kind e2e runs, and
from which release manifest to which."""

import json

import pytest
import yaml

from conftest import REPO
from planner import run

MANIFEST = "bootc/overlay/usr/local/share/k4all-release.yaml"


# --- kind-due -----------------------------------------------------------------
THIS = "bootc/tests/kind/kind-e2e.py"


def due(event, *changed, repo=REPO):
    proc = run("kind-due", "--event", event, "--repo", repo, stdin="\0".join(changed))
    assert proc.returncode == 0, proc.stderr
    return proc.stdout.strip()


@pytest.mark.parametrize("changed, expected", [
    ([MANIFEST], "true"),
    (["README.md", MANIFEST], "true"),
    ([THIS], "true"),
    (["bootc/tests/download.sh"], "true"),
    (["bootc/tests/refused.py"], "true"),
    ([".github/workflows/kind-e2e.yaml"], "true"),
    (["bootc/upgrade/release_planner/commands/kind_manifests.py"], "true"),
    (["README.md", "bootc/Containerfile"], "false"),
    (["bootc/overlay/usr/local/share/k4all-release.yaml.md"], "false"),
    ([], "false"),
])
def test_a_pull_request_runs_it_when_the_manifest_or_the_test_changes(changed, expected):
    assert due("pull_request", *changed) == expected


@pytest.mark.parametrize("event", ["workflow_dispatch", "push", "schedule"])
def test_a_run_that_somebody_asked_for_always_runs(event):
    assert due(event, "README.md") == "true"


def test_the_paths_are_the_ones_of_change_areas(tmp_path):
    path = tmp_path / "bootc" / "upgrade" / "change-areas.yaml"
    path.parent.mkdir(parents=True)
    path.write_text("manifest: [a.yaml]\nhost: [b/]\nkindE2e: [c/]\n")
    assert [due("pull_request", changed, repo=tmp_path)
            for changed in ("a.yaml", "b/x", "c/x", MANIFEST)] == ["true", "false", "true", "false"]


# --- kind-manifests -------------------------------------------------------------------
RELEASES = [
    {"tagName": "v2.8.0-rc.1", "isDraft": False, "isPrerelease": True},
    # nobody ticked the box: its version says that it is a prerelease
    {"tagName": "v2.7.9-rc.1", "isDraft": False, "isPrerelease": False},
    {"tagName": "v2.7.7", "isDraft": True, "isPrerelease": False},
    {"tagName": "headlamp-plugin-v0.5.0", "isDraft": False, "isPrerelease": False},
    {"tagName": "v2.7.6", "isDraft": False, "isPrerelease": False},
    {"tagName": "v2.7.10", "isDraft": False, "isPrerelease": True},
    {"tagName": "v2.7.5", "isDraft": False, "isPrerelease": False},
]
TAGS = "v2.7.5\nv2.7.6\nv2.7.7-rc.1\nv2.7.10\n"


def select(tmp_path, candidate=None, tags=TAGS, listed=("v2.7.6", "v2.7.7"),
           published=None, patches=()):
    releases = tmp_path / "releases.json"
    releases.write_text(json.dumps(published or RELEASES))
    graph = tmp_path / "releases.yaml"
    graph.write_text(yaml.safe_dump({"releases": [{"version": v} for v in listed],
                                     "clusterPatches": list(patches)}))
    args = ["kind-manifests", "--releases", releases, "--graph", graph]
    if candidate is not None:
        args += ["--candidate", candidate]
    return run(*args, stdin=tags)


@pytest.mark.parametrize("candidate, expected", [
    # a pull request: the checked-out manifest, after the latest release's
    (None, "from=v2.7.6\nto=\n"),
    ("", "from=v2.7.6\nto=\n"),
    # a candidate with a tag: the manifest it was built from
    ("v2.7.7-rc.1", "from=v2.7.6\nto=v2.7.7-rc.1\n"),
    ("2.7.7-rc.1", "from=v2.7.6\nto=v2.7.7-rc.1\n"),
    # published dark, as a prerelease (#254): not its own previous release
    ("v2.7.10", "from=v2.7.6\nto=v2.7.10\n"),
    # not tagged yet, but an entry of releases.yaml: the checked-out manifest
    ("v2.7.7", "from=v2.7.6\nto=\n"),
    # the latest release itself: after the one before it
    ("v2.7.6", "from=v2.7.5\nto=v2.7.6\n"),
])
def test_the_new_manifest_follows_the_latest_release(tmp_path, candidate, expected):
    proc = select(tmp_path, candidate)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == expected


@pytest.mark.parametrize("candidate, why", [
    ("v2.7.8", "neither a tag nor an entry of releases.yaml"),
    ("main", "not a release version"),
    ("v2.7.5", "no published release before v2.7.5"),
])
def test_a_candidate_it_cannot_test_is_refused(tmp_path, candidate, why):
    proc = select(tmp_path, candidate)
    assert proc.returncode == 1
    assert why in proc.stderr
    assert proc.stdout == ""


# --- kind-manifests, with cluster patches (k4all#300) ----------------------------
WITH_PATCHES = {
    "tags": "v2.8.0\nv2.8.1\nv2.8.2\n",
    "listed": ("v2.8.0", "v2.8.5"),
    "published": [{"tagName": tag, "isDraft": False, "isPrerelease": dark}
                  for tag, dark in (("v2.8.2", True), ("v2.8.1", False), ("v2.8.0", False))],
    "patches": [
        {"version": "v2.8.1", "imageRelease": "v2.8.0", "notes": "n", "gates": {"lab": "passed"}},
        {"version": "v2.8.2", "imageRelease": "v2.8.0", "notes": "n", "blocked": True},
        {"version": "v2.8.3", "imageRelease": "v2.8.0", "notes": "n"},
        {"version": "v2.8.4", "imageRelease": "v2.8.0", "notes": "n", "blocked": True},
        {"version": "v2.8.6", "notes": "no imageRelease"}],
}


@pytest.mark.parametrize("candidate, expected", [
    # Latest is a cluster patch: its tag has the manifest that clusters run
    ("", "from=v2.8.1\nto=\n"),
    # a cluster patch that is not tagged yet, and a node patch after them. A
    # failed candidate stays a prerelease, so v2.8.2 is no start
    ("v2.8.3", "from=v2.8.1\nto=\n"),
    ("v2.8.5", "from=v2.8.1\nto=\n"),
    ("v2.8.1", "from=v2.8.0\nto=v2.8.1\n"),
])
def test_a_cluster_patch_is_a_release_with_a_manifest(tmp_path, candidate, expected):
    proc = select(tmp_path, candidate, **WITH_PATCHES)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == expected


@pytest.mark.parametrize("candidate, why", [
    ("v2.8.4", "cluster patch v2.8.4 is blocked"),
    ("v2.8.6", "neither a tag nor an entry of releases.yaml"),     # no reader can use it
])
def test_a_cluster_patch_that_nobody_would_get_is_no_candidate(tmp_path, candidate, why):
    proc = select(tmp_path, candidate, **WITH_PATCHES)
    assert proc.returncode == 1 and proc.stdout == ""
    assert why in proc.stderr
