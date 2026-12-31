"""Only a rehearsal may pin a test build (k4all#514): bootc/upgrade/test-pins.yaml, which
`release-planner.py rehearsal-pins` allows or refuses, and the checks of the pins, which
take the test builds that it names."""

import os
import re
import shutil
import subprocess
import sys

import pytest
import yaml

from conftest import REPO
from planner import run
from release_planner import manifest_edit, rehearsal_pins
from release_planner.entries import EntryError
from release_planner.policy import load_components, load_policy, read_pin
from test_release_path import step, workflow

MANIFEST = "bootc/overlay/usr/local/share/k4all-release.yaml"
POLICY = "bootc/upgrade/bump-policy.yaml"
RELEASES = "bootc/upgrade/releases.yaml"
FILE = "bootc/upgrade/test-pins.yaml"
BRANCH = ("workflow_dispatch", "refs/heads/test/v2.8.3")
PULL_REQUEST = ("pull_request", "refs/pull/7/merge")
OPERATOR = {"component": "k4all-operator", "version": "v0.8.3-alpha.1", "reason": "the lab tries #241"}
PLUGIN = {"component": "k4all-addon", "version": "0.7.3-rc.2", "reason": "the new wizard"}

COMPONENTS = """\
spec:
  components:
    calico:
      version: "v3.33.1"
    headlamp:
      version: "0.47.0"
      values:
        initContainers:
          - image: ghcr.io/gpillon/k4all-headlamp-plugin:0.7.3-rc.2
    k4all-metadata:
      version: "v0.8.3-alpha.1"   # same tag as k4all-operator
    k4all-operator:
      # v0.8.3-alpha.1 waits for Rook
      version: "v0.8.3-alpha.1"
"""
KNOWN = {"components": {
    "kubernetes": {"source": "github:kubernetes/kubernetes", "pins": ["ARG KUBERNETES_VERSION"]},
    "calico": {"source": "github:projectcalico/calico", "pins": ["calico.version"]},
    "gone": {"source": "github:x/gone", "pins": ["gone.version"]},
    "k4all-operator": {"source": "github:gpillon/k4all-operator",
                       "pins": ["k4all-operator.version", "k4all-metadata.version"]},
    "k4all-addon": {"source": "oci:ghcr.io/gpillon/k4all-headlamp-plugin", "notes": "https://x/{version}",
                    "pins": ["ghcr.io/gpillon/k4all-headlamp-plugin"]}}}


class Tree:
    """A checkout that pins two test builds."""

    def __init__(self, path):
        self.path = path
        self.write(MANIFEST, COMPONENTS)
        self.write(POLICY, yaml.safe_dump(KNOWN))

    def write(self, name, text):
        (self.path / name).parent.mkdir(parents=True, exist_ok=True)
        (self.path / name).write_text(text)
        return self

    def names(self, *pins):
        return self.write(FILE, yaml.safe_dump({"test-pins": list(pins)}))

    def edit(self, old, new):
        text = (self.path / MANIFEST).read_text()
        assert old in text
        return self.write(MANIFEST, text.replace(old, new))

    def asks(self, event, ref):
        proc = run("rehearsal-pins", "--event", event, "--ref", ref, "--repo", self.path)
        assert "Traceback" not in proc.stderr, proc.stderr
        return proc


@pytest.fixture
def tree(tmp_path):
    return Tree(tmp_path / "tree")


# --- where the file may be -------------------------------------------------------
@pytest.mark.parametrize("event, ref", [
    BRANCH, PULL_REQUEST, ("push", "refs/heads/main"), ("push", "refs/tags/v2.8.3"),
    ("schedule", "refs/heads/main")])
def test_without_the_file_every_run_goes_on(tree, event, ref):
    proc = tree.asks(event, ref)
    assert (proc.returncode, proc.stderr) == (0, "")


@pytest.mark.parametrize("event", ["push", "workflow_dispatch"])
def test_the_run_of_a_rehearsal_goes_on_and_names_the_test_builds(tree, event):
    proc = tree.names(OPERATOR, PLUGIN).asks(event, "refs/heads/test/v2.8.3")
    assert (proc.returncode, proc.stderr) == (0, "")
    assert proc.stdout.splitlines() == [
        "This rehearsal pins the test build k4all-operator v0.8.3-alpha.1: the lab tries #241",
        "This rehearsal pins the test build k4all-addon 0.7.3-rc.2: the new wizard"]


@pytest.mark.parametrize("event, ref, says", [
    (*PULL_REQUEST, "this is a pull request"),
    # whoever opens it chooses the names of its branches: they are not asked
    ("pull_request", "refs/heads/test/v2.8.3", "this is a pull request"),
    ("push", "refs/tags/v2.8.3", "this is the build of the tag v2.8.3"),
    ("push", "refs/tags/v2.8.3-rc.1", "this is the build of the tag v2.8.3-rc.1"),
    ("workflow_dispatch", "refs/tags/v2.8.3", "this is the build of the tag v2.8.3"),
    ("push", "refs/tags/test/v2.8.3", "this is the build of the tag test/v2.8.3"),
    ("push", "refs/heads/main", "this is a run of refs/heads/main (push)"),
    ("workflow_dispatch", "refs/heads/main", "this is a run of refs/heads/main (workflow_dispatch)"),
    ("schedule", "refs/heads/main", "this is a run of refs/heads/main (schedule)"),
    ("push", "refs/heads/tests", "refs/heads/tests"),
    ("push", "refs/heads/dev/test/v2.8.3", "refs/heads/dev/test/v2.8.3"),
    # these run for a pull request too, or for one that is merged
    ("pull_request_target", "refs/heads/test/v2.8.3", "(pull_request_target)"),
    ("merge_group", "refs/heads/test/v2.8.3", "(merge_group)"),
    ("workflow_run", "refs/heads/test/v2.8.3", "(workflow_run)"),
    ("", "", "this is a run of"),
])
def test_nothing_else_may_have_the_file(tree, event, ref, says):
    proc = tree.names(OPERATOR).asks(event, ref)
    assert proc.returncode == 1
    [line] = proc.stderr.splitlines()
    assert line.startswith("error: %s is here, and %s" % (FILE, says) if says.startswith("this")
                           else "error: %s is here" % FILE) and says in line
    assert "k4all-operator v0.8.3-alpha.1" in line      # what has to go
    assert "docs/releasing.md" in line


def test_a_file_that_nobody_can_use_is_refused_too(tree):
    """That it is there decides, not what it says."""
    for text in ("", "test-pins: []\n", "{", "a: [1]\n"):
        proc = tree.write(FILE, text).asks(*PULL_REQUEST)
        assert proc.returncode == 1
        refused, wrong = proc.stderr.splitlines()
        assert "this is a pull request" in refused and "test-pins.yaml" in wrong
    (tree.path / FILE).unlink()
    (tree.path / FILE).symlink_to("nowhere")
    proc = tree.asks(*PULL_REQUEST)
    assert proc.returncode == 1 and "this is a pull request" in proc.stderr


# --- what the file says ----------------------------------------------------------
@pytest.mark.parametrize("text, says", [
    ("", "test-pins is not a list"),
    ("test-pins:\n", "test-pins is not a list"),
    ("test-pins: []\n", "names no test build"),
    ("test-pins: {\n", "cannot read test-pins.yaml"),
    ("- component: k4all-operator\n", "test-pins is not a list"),
    ("test-pins: [k4all-operator]\n", "test-pin 1: not a mapping"),
    (yaml.safe_dump({"test-pins": [OPERATOR], "pins": [PLUGIN]}), "unknown field pins"),
])
def test_a_file_that_cannot_be_read_is_an_error(tree, text, says):
    wrong(tree.write(FILE, text), says)


@pytest.mark.parametrize("change, says", [
    ({"until": "Friday"}, "unknown field until"),
    ({"public": "It is tried."}, "unknown field public"),       # the page shows no rehearsal
    ({"reason": None}, "no reason"), ({"reason": " "}, "no reason"),
    ({"version": None}, "no version"), ({"component": None}, "no component"),
    ({"component": "k4all-operater"}, "component k4all-operater is not in bump-policy.yaml"),
    # it is in the policy, and nothing of it is in the release manifest
    ({"component": "gone"}, "no pin gone.version in the release manifest"),
    ({"component": "kubernetes"}, "component kubernetes is not in the release manifest"),
    ({"version": "v0.8.3"}, "version v0.8.3 is final"),
    ({"version": "v0.8.3-alpha.2"}, "k4all-operator.version is v0.8.3-alpha.1"),
    ({"version": "v0.8.4-alpha.1"}, "k4all-operator.version is v0.8.3-alpha.1"),
    ({"version": "latest"}, "version latest is no test build"),
    ({"version": "v0.8.3-alpha"}, "version v0.8.3-alpha is no test build"),     # a tag that can move
    ({"version": "v0.8.3-alpha.1.dirty"}, "is no test build"),
    ({"version": "v0.8.3-alpha.217."}, "is no test build"),
    ({"version": "v0.8.3-main.1"}, "is no test build"),
    ({"version": "v0.8-alpha.1"}, "is no test build"),
])
def test_an_entry_that_is_wrong_is_an_error(tree, change, says):
    entry = {name: value for name, value in dict(OPERATOR, **change).items() if value is not None}
    # behind a right one, so the number of the entry says which one it is
    wrong(tree.names(PLUGIN, entry), "test-pin 2: ", says)


def test_a_component_is_there_once(tree):
    wrong(tree.names(OPERATOR, PLUGIN, OPERATOR), "test-pin 3: component k4all-operator is there twice")


@pytest.mark.parametrize("gone", [MANIFEST, POLICY])
def test_without_what_the_file_speaks_of_it_is_an_error(tree, gone):
    (tree.names(OPERATOR).path / gone).unlink()
    proc = tree.asks(*BRANCH)
    assert proc.returncode == 1 and "cannot read %s" % (tree.path / gone) in proc.stderr


def wrong(tree, *says):
    """The planner and the checks refuse the file, with the same sentence."""
    proc = tree.asks(*BRANCH)
    assert (proc.returncode, proc.stdout) == (1, "")
    [line] = proc.stderr.splitlines()
    assert line.startswith("error: ") and "test-pins.yaml" in line
    for text in says:
        assert text in line
    for ask in (lambda: rehearsal_pins.final_version(tree.path, "calico", "v3.33.1"),
                lambda: rehearsal_pins.released_manifest(tree.path)):
        with pytest.raises(EntryError) as raised:
            ask()
        assert line == "error: %s" % raised.value


@pytest.mark.parametrize("old, new, says", [
    # the rehearsal is over: the pin is the published version, and the file is still there
    ("v0.8.3-alpha.1", "v0.8.3", "k4all-operator.version is v0.8.3"),
    # one of two pins that belong together
    ('version: "v0.8.3-alpha.1"   # same', 'version: "v0.8.2"   # same', "k4all-metadata.version is v0.8.2"),
])
def test_the_file_names_what_every_pin_of_the_component_has(tree, old, new, says):
    wrong(tree.names(OPERATOR).edit(old, new), says)


def test_an_image_has_the_same_test_build_in_every_place(tree):
    image = "          - image: ghcr.io/gpillon/k4all-headlamp-plugin:0.7.3-rc.2\n"
    wrong(tree.names(PLUGIN).edit(image, image + image.replace("rc.2", "rc.1")), "more than one tag")


def test_the_file_of_this_checkout_is_right():
    # Without one it has nothing to say. On the branch of a rehearsal it does.
    rehearsal_pins.load(REPO)


# --- what a test build counts as --------------------------------------------------
def test_a_test_build_counts_as_the_version_that_it_tests(tree):
    def final(component, version):
        return rehearsal_pins.final_version(tree.path, component, version)
    tree.names(OPERATOR)
    assert final("k4all-operator", "v0.8.3-alpha.1") == "v0.8.3"
    assert final("k4all-operator", "v0.8.2") == "v0.8.2"
    for component, version in (("k4all-operator", "v0.8.3-alpha.2"), ("k4all-operator", "v0.8.3-alpha.10"),
                               ("k4all-operator", "latest"), ("k4all-addon", "0.7.3-rc.2"),
                               ("k4all-addon", "v0.8.3-alpha.1")):
        with pytest.raises(ValueError, match="%s %s is not a final version, and %s does not name it" % (
                component, re.escape(version), re.escape(FILE))):
            final(component, version)


@pytest.mark.parametrize("version", ["v0.8.3-alpha.217.2", "v0.8.3-beta.1", "v0.8.3-rc.2"])
def test_a_test_build_can_have_the_number_of_its_ticket_in_front(tree, version):
    """As most of the operator's have."""
    tree.edit("v0.8.3-alpha.1", version).names(dict(OPERATOR, version=version))
    assert "k4all-operator %s: " % version in tree.asks(*BRANCH).stdout
    assert rehearsal_pins.final_version(tree.path, "k4all-operator", version) == "v0.8.3"


def test_without_the_file_a_test_build_counts_as_nothing(tree):
    with pytest.raises(ValueError, match="does not name it"):
        rehearsal_pins.final_version(tree.path, "k4all-operator", "v0.8.3-alpha.1")
    assert rehearsal_pins.final_version(tree.path, "k4all-operator", "v0.8.3") == "v0.8.3"
    assert rehearsal_pins.released_manifest(tree.path) == COMPONENTS


def test_the_manifest_of_the_checks_has_the_final_version_of_what_the_file_names(tree):
    tree.names(OPERATOR)
    want = COMPONENTS.replace('version: "v0.8.3-alpha.1"', 'version: "v0.8.3"')
    assert rehearsal_pins.released_manifest(tree.path) == want and ":0.7.3-rc.2" in want
    tree.names(OPERATOR, PLUGIN)
    assert rehearsal_pins.released_manifest(tree.path) == want.replace(":0.7.3-rc.2", ":0.7.3")


def test_an_image_keeps_its_digest(tree):
    digest = "@sha256:" + "a" * 64
    tree.names(PLUGIN).edit(":0.7.3-rc.2", ":0.7.3-rc.2" + digest)
    assert ":0.7.3" + digest in rehearsal_pins.released_manifest(tree.path)


# --- the checks of this repository, on the branch of a rehearsal --------------------
SUITE, ADDON = "bootc/tests/upgrade/", "k4all-anaconda-addon/"
CHECKS = {      # those that refuse a pin that is not final
    SUITE + "test_image_contract.py": ["test_operator_version_is_a_release_tag",
                                       "test_the_pinned_operator_comes_with_a_sync"],
    SUITE + "test_release_planner_release_notes.py": [
        "test_every_pinned_version_has_its_text_in_more_images",
        "test_the_real_policy_has_a_link_for_every_component"],
    SUITE + "test_release_planner_cluster_track.py": [
        "test_every_pin_of_the_real_manifest_can_move",
        "test_the_check_takes_every_move_the_track_can_make",
        "test_a_new_calico_waits_and_keeps_nothing_else_back"],
    ADDON + "tests/test_clusterconfig_crd.py": ["test_the_crd_is_the_one_of_the_operator_k4all_ships"]}
CRD = ADDON + "tests/fixtures/k4all.magesgate.com_clusterconfigs.yaml"
ALL = {test for tests in CHECKS.values() for test in tests}
REFUSED = {
    "k4all-operator": ALL - {"test_the_real_policy_has_a_link_for_every_component"},
    "k4all-addon": {"test_the_real_policy_has_a_link_for_every_component",
                    *CHECKS[SUITE + "test_release_planner_cluster_track.py"]}}


class Rehearsal(Tree):
    """A checkout, as if it had no test build yet and every release of its list was out."""

    def __init__(self, path, repo=REPO):
        for name in ("bootc", "k4all-anaconda-addon", ".github"):
            shutil.copytree(os.path.join(repo, name), path / name, symlinks=True,
                            ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))
        self.path = path
        self.write(MANIFEST, rehearsal_pins.released_manifest(repo))
        operator = load_components(path / MANIFEST)["k4all-operator"]["version"]
        policy = yaml.safe_load((path / POLICY).read_text())
        # An operator that names all its images has no moreImages. Here it always has them.
        policy["components"]["k4all-operator"].setdefault("moreImages", {})[operator.removeprefix("v")] = "x"
        for build in rehearsal_pins.load(repo):     # its release brings the text that this one can wait for
            if "moreImages" in policy["components"][build.component]:
                version = build.moves[0]["to"].removeprefix("v")
                policy["components"][build.component]["moreImages"][version] = "x"
        self.write(POLICY, yaml.safe_dump(policy, sort_keys=False))
        self.installer_of(operator)
        (path / FILE).unlink(missing_ok=True)
        doc = yaml.safe_load((path / RELEASES).read_text())
        doc.pop("givenUp", None)
        self.write(RELEASES, yaml.safe_dump(doc))
        for args in (["init", "-q"], ["-c", "user.name=x", "-c", "user.email=x@example.invalid",
                                      "commit", "-q", "--allow-empty", "-m", "x"],
                     *(["tag", release["version"]] for release in
                       doc["releases"] + (doc.get("clusterPatches") or []))):
            subprocess.run(["git", "-C", str(path), *args], check=True)

    def pins(self, component):
        """A test build of the component's next patch, in each of its pins. Its entry for the file."""
        components, moves = load_components(self.path / MANIFEST), []
        [known] = [entry for entry in load_policy(self.path / POLICY) if entry.name == component]
        for pin in known.pins:
            old, digest = read_pin(components, pin)
            line, patch = re.fullmatch(r"(v?\d+\.\d+\.)(\d+)", old).groups()
            moves.append({"pin": pin, "from": old, "to": "%s%d-alpha.1" % (line, int(patch) + 1)})
            if digest:
                moves[-1]["digest"] = {"from": digest, "to": digest}
        self.write(MANIFEST, manifest_edit.apply((self.path / MANIFEST).read_text(), moves))
        version = moves[0]["to"]
        if component == "k4all-operator":
            self.installer_of(version)
        return {"component": component, "version": version, "reason": "a test"}

    def installer_of(self, version):
        """The CRD that the installer is checked against is the one of this operator."""
        crd = (self.path / CRD).read_text()
        self.write(CRD, re.sub(r"(?m)^(# k4all-operator: ).*$", lambda line: line[1] + version, crd))

    def red(self):
        """The checks that are red."""
        env = {name: value for name, value in os.environ.items() if not name.startswith("PYTEST_")}
        found, self.said = {}, ""
        for file, tests in CHECKS.items():
            top = self.path / (ADDON if file.startswith(ADDON) else "")     # as checks.yaml does
            proc = subprocess.run(
                [sys.executable, "-m", "pytest", "-rA", "--tb=short", "-p", "no:cacheprovider",
                 "--basetemp", str(self.path / "tmp"),
                 *("%s::%s" % (self.path / file, test) for test in tests)],
                cwd=top, env=env, capture_output=True, text=True, check=False)
            self.said += proc.stdout + proc.stderr
            found.update((test, word) for word, test in re.findall(
                r"^(PASSED|FAILED) \S+::(\w+)", proc.stdout, re.M))
        assert set(found) == ALL, self.said
        return {test for test, word in found.items() if word == "FAILED"}


@pytest.fixture
def rehearsal(tmp_path):
    return Rehearsal(tmp_path / "k4all")


def test_every_check_takes_the_test_builds_that_the_file_names(rehearsal):
    rehearsal.names(*map(rehearsal.pins, REFUSED))
    assert rehearsal.red() == set(), rehearsal.said


@pytest.mark.parametrize("component", REFUSED)
def test_a_test_build_without_the_file_is_refused(rehearsal, component):
    rehearsal.pins(component)
    assert rehearsal.red() == REFUSED[component], rehearsal.said


@pytest.mark.parametrize("component", REFUSED)
def test_these_tests_hold_on_the_branch_of_a_rehearsal(rehearsal, tmp_path, component):
    """There the checkout has test builds and the file already."""
    rehearsal.names(*map(rehearsal.pins, REFUSED))
    another = Rehearsal(tmp_path / "another", rehearsal.path)
    another.pins(component)
    assert another.red() == REFUSED[component], another.said


def plugin_has_a_digest(tree):
    text, moved = re.subn(r"(ghcr\.io/gpillon/k4all-headlamp-plugin:[\w.-]+)(@sha256:\w+)?",
                          r"\1@sha256:" + "a" * 64, (tree.path / MANIFEST).read_text())
    assert moved
    tree.write(MANIFEST, text)


def operator_names_its_images(tree):
    policy = yaml.safe_load((tree.path / POLICY).read_text())
    del policy["components"]["k4all-operator"]["moreImages"]
    tree.write(POLICY, yaml.safe_dump(policy, sort_keys=False))


@pytest.mark.parametrize("change", [plugin_has_a_digest, operator_names_its_images])
def test_these_tests_hold_when_the_real_files_change(rehearsal, tmp_path, change):
    change(rehearsal)
    for component, red in REFUSED.items():
        another = Rehearsal(tmp_path / component, rehearsal.path)
        named = another.pins(component)
        assert another.red() == red, another.said
        another.names(named)
        assert another.red() == set(), another.said


def test_a_test_build_is_refused_when_the_file_names_another_component(rehearsal):
    rehearsal.pins("k4all-operator")
    rehearsal.names(rehearsal.pins("k4all-addon"))
    assert rehearsal.asks(*BRANCH).returncode == 0      # the file itself is right
    assert rehearsal.red() == REFUSED["k4all-operator"], rehearsal.said


def test_every_check_is_red_when_the_file_names_another_build(rehearsal):
    named = rehearsal.pins("k4all-operator")
    rehearsal.names(dict(named, version=named["version"].replace("alpha.1", "alpha.2")))
    assert rehearsal.red() == ALL, rehearsal.said


def test_the_installer_is_checked_against_the_crd_of_the_test_build(rehearsal):
    """The file says that the build may be pinned, and not that its CRD may be forgotten."""
    build = rehearsal.pins("k4all-operator")
    rehearsal.names(build)
    rehearsal.installer_of("v0.0.1")
    assert rehearsal.red() == {"test_the_crd_is_the_one_of_the_operator_k4all_ships"}
    assert "copy %s's into" % build["version"] in rehearsal.said


# --- the workflows ----------------------------------------------------------------
ASKS = ('python3 bootc/upgrade/release-planner.py rehearsal-pins --event "$GITHUB_EVENT_NAME" '
        '--ref "$GITHUB_REF"')


def asked_in(job):
    [asks] = [each for each in job["steps"] if "rehearsal-pins" in each.get("run", "")]
    assert ASKS in " ".join(asks["run"].replace("\\\n", " ").split())
    # GitHub says which run it is, and nothing keeps the answer from being heard
    assert not {"if", "env", "continue-on-error", "shell"} & set(asks), asks
    return job["steps"].index(asks)


def test_the_required_check_asks():
    assert asked_in(workflow("checks.yaml")["jobs"]["lint-and-test"]) == 1       # behind the checkout


def test_the_first_job_of_a_build_asks_before_anything_else():
    jobs = workflow()["jobs"]
    assert asked_in(jobs["version"]) == 1
    # nothing that writes starts without this job
    writes = [name for name, job in jobs.items()
              if "write" in (job.get("permissions") or {}).values() or "write" == job.get("cache-mode")]
    assert {"build-image", "push-manifest", "release", "release-cluster-patch"} <= set(writes)

    def above(name):
        needs = jobs[name].get("needs", [])
        needs = [needs] if isinstance(needs, str) else needs
        return set(needs).union(*map(above, needs))
    assert [name for name in writes if "version" not in above(name)] == []


@pytest.mark.parametrize("event, ref, red", [
    ("push", "refs/tags/v2.8.3", True), (*PULL_REQUEST, True), (*BRANCH, False)])
@pytest.mark.parametrize("name, job", [("build.yaml", "version"), ("checks.yaml", "lint-and-test")])
def test_the_step_stops_the_job(tree, name, job, event, ref, red):
    job = workflow(name)["jobs"][job]
    script = job["steps"][asked_in(job)]["run"]
    # the planner of this checkout, with the tree of the test
    tree.names(OPERATOR).write("bootc/upgrade/release-planner.py", (
        "import os, sys\nos.execv(sys.executable, [sys.executable, %r] + sys.argv[1:])\n"
        % os.path.join(REPO, "bootc/upgrade/release-planner.py")))
    proc = subprocess.run(["bash", "-e", "-c", script.replace("rehearsal-pins", "rehearsal-pins --repo .")],
                          cwd=tree.path, env=dict(os.environ, GITHUB_EVENT_NAME=event, GITHUB_REF=ref,
                                                  GITHUB_ACTIONS="true"),
                          capture_output=True, text=True, check=False)
    assert (proc.returncode != 0) is red, proc.stdout + proc.stderr
    assert ("::error::%s is here" % FILE in proc.stderr) is red


def test_the_step_has_the_same_name_in_both():
    names = {job["steps"][asked_in(job)]["name"] for job in (
        workflow()["jobs"]["version"], workflow("checks.yaml")["jobs"]["lint-and-test"])}
    [name] = names
    assert step(workflow()["jobs"]["version"], name)
