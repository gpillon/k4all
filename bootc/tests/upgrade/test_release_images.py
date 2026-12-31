"""Which image a build pushes, and which one the upgrade graph names (k4all#526).

Only the run of a tag writes the image of that release. A rehearsal has a name of its own, and
a graph with another image than the one that was pushed, or that nodes were given, is refused.

The scripts are the ones of the workflows, run job by job. The registry, docker and podman are
stand-ins: STAND_IN below."""

import copy
import hashlib
import json
import os
import re
import subprocess
import sys

import pytest
import yaml

from conftest import REPO
from test_release_path import needs, step, workflow

IMAGE = "ghcr.io/gpillon/k4all-bootc"
UPGRADE = os.path.join(REPO, "bootc", "upgrade")
MANIFEST = os.path.join(REPO, "bootc", "overlay", "usr", "local", "share", "k4all-release.yaml")
with open(os.path.join(UPGRADE, "releases.yaml"), encoding="utf-8") as _fh:
    # Not what a person says about one of them: a blocked one, another image that is meant.
    LISTED = [{key: value for key, value in row.items() if key != "indexDigest"}
              for row in yaml.safe_load(_fh)["releases"] if not row.get("blocked")]
LAST = LISTED[-1]["version"]                            # the newest release that is out
NEW = LAST.rsplit(".", 1)[0] + ".99"                    # the one that is built
PATCH = LAST.rsplit(".", 1)[0] + ".100"                 # a cluster patch on it
ARCHES = ("amd64", "arm64")

# docker, podman, sudo and the other programs that the scripts call. $WORLD has the registry,
# {reference: {"digest", "of"}}, the storage of podman, and the releases on GitHub.
STAND_IN = r'''
import hashlib, json, os, shutil, sys
world, name, argv = os.environ["WORLD"], os.path.basename(sys.argv[0]), sys.argv[1:]
def read(what):
    try:
        with open(os.path.join(world, what)) as fh: return json.load(fh)
    except FileNotFoundError: return {}
def write(what, doc):
    with open(os.path.join(world, what), "w") as fh: json.dump(doc, fh)
def stop(message): sys.exit(message)
registry = read("registry")
if name == "sudo": os.execvp(argv[0], argv)
elif name == "python3":
    if argv[:2] == ["-m", "pip"]: sys.exit(0)
    os.execv(%(python)r, [%(python)r, *argv])
elif name == "git" and argv[0] == "ls-remote":
    if read("git-fails"): stop("fatal: unable to access 'https://github.com/': Connection timed out")
    print("".join("0\trefs/tags/%%s\n" %% tag for tag in read("tags")), end="")
elif name == "sleep": pass
elif name == "gh":
    if argv[:2] != ["release", "list"] or os.environ.get("GH_TOKEN") != "the job's": stop("gh: %%s" %% argv)
    fails = read("gh-fails") or 0
    if fails: write("gh-fails", fails - 1); stop("HTTP 502: Bad Gateway")
    found = read("releases")
    limit = int(argv[argv.index("--limit") + 1]) if "--limit" in argv else 30
    print(json.dumps(found[:limit] if isinstance(found, list) else found))
elif name == "curl":        # GitHub has the graph of the Latest release, and no other file
    if not argv[-1].endswith("/releases/latest/download/upgrade-graph.json"): stop("curl: (22) error: 404")
    shutil.copy(os.path.join(world, "latest"), argv[argv.index("-o") + 1])
elif name == "zstd": os.rename(argv[-1], argv[-1] + ".zst")
elif name == "docker" and argv[:2] == ["manifest", "create"]:
    for ref in argv[3:]:
        if ref not in registry: stop("no such manifest: " + ref)
    write("list", {argv[2]: [registry[ref]["digest"] for ref in argv[3:]]})
elif name == "docker" and argv[:2] == ["manifest", "push"]:
    of = read("list")[argv[2]]
    digest = "sha256:" + hashlib.sha256(json.dumps(of).encode()).hexdigest()
    write("registry", dict(registry, **{argv[2]: {"digest": digest, "of": of}}))
elif name == "docker" and argv[:3] == ["buildx", "imagetools", "inspect"]:
    if argv[3] in read("refused"): stop("ERROR: unexpected status from HEAD request: 503 Service Unavailable")
    if argv[3] not in registry: stop("ERROR: %%s: not found" %% argv[3])
    found = registry[argv[3]]
    print(json.dumps({"mediaType": "application/vnd.oci.image.%%s.v1+json" %% (
        "index" if found["of"] else "manifest"), "digest": found["digest"]}))
elif name == "podman" and argv[0] == "pull":
    if argv[1] not in registry: stop("manifest unknown")
    write("storage", dict(read("storage"), **{argv[1]: registry[argv[1]]["digest"]}))
elif name == "podman" and argv[0] == "tag":
    storage = read("storage")
    write("storage", dict(storage, **{argv[2]: storage[argv[1]]}))
elif name == "podman" and argv[0] == "run":     # bootc-image-builder
    [output] = [part[:-len(":/output")] for part in argv if part.endswith(":/output")]
    os.makedirs(output + "/bootiso")
    with open(output + "/bootiso/install.iso", "w") as fh:
        json.dump({"image": argv[-1], "digest": read("storage")[argv[-1]]}, fh)
else: stop("the stand-in knows no %%s %%s" %% (name, argv))
''' % {"python": sys.executable}


def sha(text):
    return "sha256:" + hashlib.sha256(text.encode()).hexdigest()


class World:
    """The registry, the tags of the repository, and the graph that nodes read."""

    def __init__(self, path):
        self.path, self.count = path, 0
        (path / "bin").mkdir(parents=True)
        tool = path / "bin" / "stand-in"
        tool.write_text("#!%s\n%s" % (sys.executable, STAND_IN))
        tool.chmod(0o755)
        for name in ("docker", "podman", "sudo", "python3", "git", "zstd", "curl", "gh", "sleep"):
            (path / "bin" / name).symlink_to("stand-in")
        self.releases = copy.deepcopy(LISTED) + [dict(
            LISTED[-1], version=NEW, kind="patch", minFrom=LAST, syncManifest=True)]
        self.patches = []
        self.write("registry", {"%s:%s" % (IMAGE, row["version"]): {
            "digest": sha(row["version"]), "of": ["a", "b"]} for row in LISTED})
        self.write("tags", [row["version"] for row in LISTED])
        self.published(*(row["version"] for row in LISTED))
        self.latest = {"schema": 1, "image": IMAGE, "clusterPatches": [], "releases": [
            dict(row, indexDigest=sha(row["version"])) for row in LISTED]}

    def write(self, name, doc):
        (self.path / name).write_text(json.dumps(doc))

    def published(self, *versions, draft=()):
        self.write("releases", [{"tagName": name, "isDraft": name in draft} for name in (*versions, *draft)])

    def registry(self, name="registry"):
        """{tag: digest}"""
        return {ref.split(":", 1)[1]: found["digest"]
                for ref, found in json.loads((self.path / name).read_text()).items()}

    def push(self, tag, what):
        """Somebody pushes another image under ``tag``."""
        doc = json.loads((self.path / "registry").read_text())
        doc["%s:%s" % (IMAGE, tag)] = {"digest": sha(what), "of": ["a", "b"]}
        self.write("registry", doc)

    def without(self, version):
        """Before the release ``version``."""
        doc = json.loads((self.path / "registry").read_text())
        del doc["%s:%s" % (IMAGE, version)]
        self.write("registry", doc)
        self.latest["releases"] = [row for row in self.latest["releases"] if row["version"] != version]
        self.write("latest", self.latest)
        others = [row["version"] for row in LISTED if row["version"] != version]
        self.published(*others)
        self.write("tags", others)

    def delete_tag(self, version):
        """After its build failed."""
        self.write("tags", [name for name in json.loads((self.path / "tags").read_text()) if name != version])

    def run(self, event, ref, **inputs):
        self.count += 1
        return Run(self, self.count, event, ref, inputs)


class Run:
    """One run of build.yaml. Each method is a job, or what it does with the image."""

    def __init__(self, world, number, event, ref, inputs):
        self.world, self.number, self.said = world, number, None
        self.path = world.path / ("run-%d" % number)
        self.jobs = workflow()["jobs"]
        kind, name = re.fullmatch(r"refs/(heads|tags)/(.*)", ref).groups()
        self.env = dict(
            {key: value for key, value in os.environ.items()
             if not key.startswith("GITHUB_") and key not in ("VERSION", "PREVIOUS_GRAPH")},
            PATH="%s:%s" % (world.path / "bin", os.environ["PATH"]), WORLD=str(world.path),
            GITHUB_EVENT_NAME=event, GITHUB_REF=ref, GITHUB_REF_NAME=name,
            GITHUB_REF_TYPE={"heads": "branch", "tags": "tag"}[kind],
            GITHUB_REPOSITORY="gpillon/k4all", RUNNER_TEMP=str(self.path / "temp"),
            IMAGE_NAME=IMAGE, LATEST_PIN=workflow()["env"]["LATEST_PIN"])
        self.known = {"env.IMAGE_NAME": IMAGE, "github.token": "the job's", "github.event.inputs.version": inputs.get("version", "")}
        (self.path / "temp").mkdir(parents=True)
        self.version = self.extract()

    def expand(self, text, **more):
        """``text`` as GitHub gives it to the shell."""
        known = dict(self.known, **more)
        return re.sub(r"\$\{\{\s*(.*?)\s*\}\}", lambda found: known[found[1]], str(text))

    def step(self, job, name, cwd=None, check=True, **more):
        """Runs a step. Its outputs, or with check=False the process."""
        part, output = step(self.jobs[job], name), self.path / "output"
        env = {key: self.expand(value, **more) for key, value in dict(
            self.jobs[job].get("env", {}), **part.get("env", {})).items()}
        more.update({"env." + key: value for key, value in env.items()})
        output.write_text("")
        proc = subprocess.run(
            ["bash", "-e", "-c", self.expand(part["run"], **more)], cwd=cwd or self.checkout(),
            env=dict(self.env, **env, GITHUB_OUTPUT=str(output)), stdin=subprocess.DEVNULL,
            capture_output=True, text=True, check=False)
        if not check:
            return proc
        assert proc.returncode == 0, proc.stdout + proc.stderr
        return dict(line.split("=", 1) for line in output.read_text().splitlines())

    def checkout(self):
        """The repository, with room for what a job writes."""
        path = self.path / "checkout"
        if not path.exists():
            path.mkdir()
            for name in ("bootc", "docs", ".github"):
                (path / name).symlink_to(os.path.join(REPO, name))
        return path

    def extract(self):
        found = self.step("version", "Extract version")
        outputs = self.jobs["version"]["outputs"]
        for name, value in outputs.items():
            asked = re.fullmatch(r"\$\{\{ steps\.version\.outputs\.(\w+) \}\}", value)
            if asked:
                self.known["needs.version.outputs." + name] = found[asked[1]]
        return found["version"]

    def refused(self):
        """What the first job says when it stops a build by hand."""
        proc = self.step("version", "Refuse to rebuild a released version", check=False, **{
            "steps.version.outputs.version": self.version})
        return proc.stderr if proc.returncode else ""

    def may_push(self, job, push):
        """Whether the steps of ``job`` before ``push`` let it push; what the last one said is in
        self.said."""
        steps = self.jobs[job]["steps"]
        for ask in steps[:steps.index(push)]:
            if "not-released.sh" in ask.get("run", ""):
                assert set(ask) == {"name", "env", "run"}, "it is asked each time, and a no is a no"
                assert "actions/checkout@" in steps[0]["uses"]
                self.said = self.step(job, ask["name"], check=False)
                return self.said.returncode == 0
        return True

    def build_image(self, arch):
        [build] = [part for part in self.jobs["build-image"]["steps"]
                   if part.get("uses", "").startswith("docker/build-push-action@")]
        if not self.may_push("build-image", build):
            return
        doc = json.loads((self.world.path / "registry").read_text())
        for ref in self.expand(build["with"]["tags"], **{"matrix.arch": arch}).split():
            doc[ref] = {"digest": sha("%s of run %d" % (arch, self.number)), "of": []}
        self.world.write("registry", doc)

    def push_manifest(self):
        if not self.may_push("push-manifest", step(self.jobs["push-manifest"], "Create multi-arch manifest")):
            return None
        found = self.step("push-manifest", "Create multi-arch manifest")
        self.known["needs.push-manifest.outputs.digest"] = found["digest"]
        return found["digest"]

    def push(self):
        for arch in ARCHES:
            self.build_image(arch)
        return self.push_manifest()

    def iso(self, arch="amd64"):
        """(the name of the ISO, the image that it installs)"""
        path = self.path / "iso"
        (path / "bootc" / "scripts").mkdir(parents=True)
        remaster = path / "bootc" / "scripts" / "remaster-iso.sh"
        remaster.write_text("#!/bin/bash\n")
        remaster.chmod(0o755)
        more = {"matrix.arch": arch, "matrix.mode": "attended", "matrix.suffix": "attended",
                "matrix.bib_arch": "x86_64"}
        [build] = [part["name"] for part in self.jobs["build-iso"]["steps"]
                   if part.get("name", "").startswith("Build ISO")]
        self.step("build-iso", "Pull bootc image for BIB", cwd=path, **more)
        self.step("build-iso", build, cwd=path, **more)
        [iso] = (path / "output").glob("k4all-*")
        return iso.name, json.loads(iso.read_text())

    def graph(self, job="release", **more):
        """The steps that make the graph of the release and check it: (the process that ended
        them, the graph)."""
        checkout = self.checkout()
        self.env.update(
            PREVIOUS_GRAPH=str(self.path / "latest.json"), RELEASES_YAML=str(self.path / "releases.yaml"))
        (self.path / "latest.json").write_text(json.dumps(self.world.latest))
        (self.path / "releases.yaml").write_text(yaml.safe_dump(
            {"clusterPatches": self.world.patches, "releases": self.world.releases}))
        folder = checkout / {"release": "isos", "cluster-patch": "out"}[job]
        folder.mkdir(exist_ok=True)
        for name in GRAPH_STEPS[job]:
            proc = self.step(job, name, check=False, **more)
            if proc.returncode:
                break
        return proc, json.loads((folder / "upgrade-graph.json").read_text()) if (
            folder / "upgrade-graph.json").exists() else None


GRAPH_STEPS = {
    "release": ["Build upgrade graph and bridge script", "Check the upgrade graph against the registry"],
    "cluster-patch": ["Build upgrade graph and bridge script",
                      "Check the upgrade graph against the registry and the manifests"]}


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


def rehearsal(world, version=NEW):
    return world.run("workflow_dispatch", "refs/heads/test/" + version, version=version)


def tag(world, version=NEW):
    world.write("tags", [*json.loads((world.path / "tags").read_text()), version])
    return world.run("push", "refs/tags/" + version)


def digest_in(graph, version):
    [row] = [row for row in graph["releases"] if row["version"] == version]
    return row["indexDigest"]


# --- the name that each build pushes ------------------------------------------------
@pytest.mark.parametrize("event, ref, version, pushes", [
    ("push", "refs/tags/" + NEW, "", NEW),
    ("push", "refs/tags/%s-rc.1" % NEW, "", NEW + "-rc.1"),
    ("workflow_dispatch", "refs/tags/" + NEW, NEW, NEW),            # refused in the first job
    # the daily build, a push to main, a branch of the build, any branch by hand
    ("schedule", "refs/heads/main", "", "main"),
    ("push", "refs/heads/main", "", "main"),
    ("push", "refs/heads/dev/bootc-x", "", "dev-bootc-x"),
    ("workflow_dispatch", "refs/heads/ra/x", "", "ra-x"),
    ("workflow_dispatch", "refs/heads/test/" + NEW, "", "test-" + NEW),
    # a rehearsal, and everything else that has the version of a release and is no tag
    ("workflow_dispatch", "refs/heads/test/" + NEW, NEW, "rehearsal-" + NEW),
    ("workflow_dispatch", "refs/heads/main", NEW, "rehearsal-" + NEW),
    ("workflow_dispatch", "refs/heads/main", NEW + "-rc.1", "rehearsal-%s-rc.1" % NEW),
    ("workflow_dispatch", "refs/heads/main", "latest", "rehearsal-latest"),
    ("workflow_dispatch", "refs/heads/" + NEW, "", "rehearsal-" + NEW),
    ("workflow_dispatch", "refs/heads/latest", "", "rehearsal-latest"),
    ("workflow_dispatch", "refs/tags/" + LAST, NEW, "rehearsal-" + NEW),
])
def test_only_the_run_of_a_tag_writes_the_image_of_a_release(world, event, ref, version, pushes):
    before = world.registry()
    run = world.run(event, ref, version=version)
    digest = run.push()
    after = world.registry()
    assert {name for name in after if after[name] != before.get(name)} == {
        pushes, pushes + "-amd64", pushes + "-arm64"}
    assert after[pushes] == digest
    # the version of the build is what it was: what the image and its ISOs call themselves
    assert run.version == (version or ref.split("/", 2)[2].replace("/", "-"))


def test_a_pull_request_builds_no_image():
    on = workflow()
    assert set(on.get("on", on.get(True))) == {"schedule", "push", "workflow_dispatch"}


def test_every_step_that_pushes_or_pulls_the_image_takes_its_name():
    jobs = workflow()["jobs"]
    for name in ("build-image", "push-manifest", "build-iso"):
        assert "needs.version.outputs.image_tag" in json.dumps(jobs[name]), name
        assert "version" in needs(jobs[name])
    # nothing else of the build writes an image
    assert [name for name, job in jobs.items()
            if (job.get("permissions") or {}).get("packages") == "write"] == ["build-image", "push-manifest"]


def test_the_bridge_release_still_moves_latest(world):
    world.published()
    run = tag(world, "v2.2.4")
    digest = run.push()
    assert world.registry()["latest"] == digest == world.registry()["v2.2.4"]
    world.run("workflow_dispatch", "refs/tags/" + LAST, version="v2.2.4").push()     # and nobody else does
    assert world.registry()["latest"] == digest


def test_a_build_by_hand_with_the_version_of_a_tag_is_refused(world):
    assert rehearsal(world).refused() == ""
    world.write("tags", [NEW])
    assert "%s is already a tag" % NEW in rehearsal(world).refused()


# --- a rehearsal and the release ----------------------------------------------------
def test_a_rehearsal_that_is_started_again_leaves_the_release_alone(world):
    old = rehearsal(world)
    old.push()
    release = tag(world)
    digest = release.push()
    world.published(NEW)
    out = {name: found for name, found in world.registry().items() if name.startswith(NEW)}
    # "Re-run failed jobs": the first job is not asked again
    assert old.push() == world.registry()["rehearsal-" + NEW]
    assert {name: found for name, found in world.registry().items() if name.startswith(NEW)} == out
    proc, graph = release.graph()
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert digest_in(graph, NEW) == digest


def test_a_rehearsal_that_still_runs_gives_the_release_none_of_its_images(world):
    old, release = rehearsal(world), tag(world)
    release.build_image("amd64")
    old.build_image("amd64")            # between the two jobs of the release
    release.build_image("arm64")
    release.push_manifest()
    old.build_image("arm64")
    old.push_manifest()
    doc = json.loads((world.path / "registry").read_text())
    for name, run in ((NEW, release), ("rehearsal-" + NEW, old)):
        assert doc["%s:%s" % (IMAGE, name)]["of"] == [
            sha("%s of run %d" % (arch, run.number)) for arch in ARCHES]


# --- the run of a release itself, when one of its jobs is started again ----------------
@pytest.mark.parametrize("version", [NEW, NEW + "-rc.1"])
@pytest.mark.parametrize("again", [
    lambda run: run.build_image("amd64"), lambda run: run.build_image("arm64"), lambda run: run.push_manifest()])
def test_a_job_of_a_release_that_is_out_pushes_nothing(world, version, again):
    run = tag(world, version)
    run.push()
    world.published(*("v99.0.%d" % number for number in range(400)), version)
    before = (world.path / "registry").read_text()
    run.number += 100       # the same source gives another image: packages have moved on
    assert not again(run) and run.said.returncode != 0
    assert (world.path / "registry").read_text() == before
    for word in ("the release %s is out" % version, "nothing was pushed", '"Re-run all jobs"'):
        assert word in run.said.stdout


@pytest.mark.parametrize("releases", [
    {}, {"draft": [NEW]},                               # the first run, and one that stopped at its upload
    {"versions": [LAST, NEW + "-rc.1", NEW + "0"]},     # others that are out
])
@pytest.mark.parametrize("version", [NEW, NEW + "-rc.2"])
def test_the_run_of_a_release_that_is_not_out_pushes_its_image(world, releases, version):
    world.published(*releases.get("versions", ()), draft=releases.get("draft", ()))
    digest = tag(world, version).push()
    assert digest and world.registry()[version] == digest


def test_without_an_answer_of_github_nothing_is_pushed(world):
    run = tag(world)
    before = (world.path / "registry").read_text()
    for answer in (("gh-fails", 99), ("releases", {"message": "Not Found"})):
        world.write(*answer)
        for push in (lambda: run.build_image("amd64"), run.push_manifest):
            assert not push() and run.said.returncode != 0
            for word in ("does not say whether the release %s is out" % NEW, "was not pushed", '"Re-run failed jobs"'):
                assert word in run.said.stdout
        world.write("gh-fails", 0)
    assert (world.path / "registry").read_text() == before
    world.published()
    world.write("gh-fails", 2)      # it is asked again before it is an error
    assert run.push() == world.registry()[NEW]


@pytest.mark.parametrize("build", [rehearsal, tag])
def test_the_iso_of_a_rehearsal_is_the_one_that_the_release_will_have(world, build):
    # The node that it installs names its image as a node of the release does.
    run = build(world)
    run.push()
    if build is rehearsal:
        assert NEW + "-amd64" not in world.registry()
    assert run.iso() == ("k4all-attended-%s-x86_64.iso.zst" % NEW, {
        "image": "%s:%s-amd64" % (IMAGE, NEW), "digest": sha("amd64 of run %d" % run.number)})


def test_the_iso_of_a_branch_has_the_image_of_the_branch(world):
    run = world.run("workflow_dispatch", "refs/heads/main")
    run.push()
    assert run.iso() == ("k4all-attended-main-x86_64.iso.zst", {
        "image": IMAGE + ":main-amd64", "digest": sha("amd64 of run 1")})


# --- which image the VM tests and the lab take ----------------------------------------
def vm_plan(world, run, digest="", version=LAST):
    """The plan of the VM test of ``version``: (the process, the image that it tests). It reads the
    releases.yaml of the branch, here the one of this checkout."""
    plan = step(workflow("vm-test.yaml")["jobs"]["plan"], "The test graph and the start releases")
    folder = run.path / ("plan-" + (digest[-9:] or "by-hand"))
    folder.mkdir()
    (folder / "bootc").symlink_to(os.path.join(REPO, "bootc"))
    proc = subprocess.run(
        ["bash", "-e", "-c", plan["run"]], cwd=folder, capture_output=True, text=True, check=False,
        stdin=subprocess.DEVNULL, env=dict(
            run.env, CANDIDATE=version, DIGEST=digest, IMAGE=IMAGE, HOP_FROM="", LINEAGE_FROM="[]",
            ISO_SOURCE="artifact", ISO_RUN_ID="", GRAPH_SOURCE="latest", WORKFLOW_REF="x", ASSETS="",
            RUNNER_TEMP=str(run.path / "temp"), GITHUB_OUTPUT=str(folder / "output"),
            GH_TOKEN=run.expand(plan["env"].get("GH_TOKEN", ""))))
    graph = folder / "vm-test" / "upgrade-graph.json"
    return proc, digest_in(json.loads(graph.read_text()), version) if graph.exists() else None


def lab(world, run, version=LAST):
    """The same of a hop in the lab."""
    [part] = [part for part in workflow("lab.yaml")["jobs"]["release"]["steps"] if part.get("id") == "graph"]
    proc = subprocess.run(
        ["bash", "-e", "-c", part["run"]], cwd=run.checkout(), capture_output=True, text=True, check=False,
        stdin=subprocess.DEVNULL, env=dict(
            run.env, SCENARIO="hop", VERSION=version, START="", GRAPH_URL="", FAULT="none", IMAGE=IMAGE,
            RELEASES="https://github.com/gpillon/k4all/releases", GITHUB_OUTPUT=str(run.path / "output"),
            GH_TOKEN=run.expand(part["env"].get("GH_TOKEN", ""))))
    graph = run.checkout() / "graph" / "upgrade-graph.json"
    return proc, digest_in(json.loads(graph.read_text()), version) if graph.exists() else None


def patch_on(world, run, version=NEW):
    """The same of the rehearsal of a cluster patch on ``version``. Its last job asks again."""
    run, proc, graph = cluster_patch(world, "true", version=PATCH + "-rc.1")
    if proc.returncode == 0:
        proc = still_the_same(run)
    return proc, digest_in(graph, version) if graph else None


BY_HAND = pytest.mark.parametrize("ask, version", [(vm_plan, LAST), (lab, LAST), (patch_on, NEW)])


@BY_HAND
def test_the_image_of_a_rehearsal_is_taken_until_the_release_is_out(world, ask, version):
    if version == LAST:
        world.without(LAST)
    run = rehearsal(world, version)
    digest = run.push()
    proc, found = ask(world, run)
    assert (proc.returncode, found) == (0, digest), proc.stdout + proc.stderr
    release = tag(world, version)
    digest = release.push()
    world.published(version)
    proc, found = ask(world, release)
    assert (proc.returncode, found) == (0, digest), proc.stdout + proc.stderr


@BY_HAND
def test_what_a_failed_build_left_is_not_taken_for_the_rehearsal_of_its_repair(world, ask, version):
    if version == LAST:
        world.without(LAST)
    failed = tag(world, version).push()
    world.delete_tag(version)
    run = rehearsal(world, version)
    digest = run.push()
    proc, found = ask(world, run)
    assert (proc.returncode, found) == (0, digest), proc.stdout + proc.stderr
    assert digest != failed == world.registry()[version]


@BY_HAND
@pytest.mark.parametrize("draft", [False, True])
def test_nobody_guesses_between_a_rehearsal_and_a_tag_whose_release_is_not_out(world, ask, version, draft):
    if version == LAST:
        world.without(LAST)
    rehearsed = rehearsal(world, version).push()
    run = tag(world, version)
    digest = run.push()
    world.published(LISTED[0]["version"], draft=[version] if draft else [])
    proc, found = ask(world, run)
    assert proc.returncode != 0 and found is None
    for word in (rehearsed, digest, "tag %s is there" % version, "When the build of a tag failed"):
        assert word in proc.stderr
    assert "once more in" not in proc.stderr        # download.sh: another try has the same answer


@BY_HAND
@pytest.mark.parametrize("fails", ["git-fails", "gh-fails"])
def test_without_an_answer_of_github_no_image_is_taken(world, ask, version, fails):
    if version == LAST:
        world.without(LAST)
    rehearsal(world, version).push()
    run = tag(world, version)
    run.push()
    world.published(version)
    world.write(fails, 99)
    proc, found = ask(world, run)
    assert proc.returncode != 0 and found is None
    assert {"git-fails": "Connection timed out", "gh-fails": "502"}[fails] in proc.stderr


def test_the_vm_test_of_a_build_takes_the_image_that_the_build_pushed(world):
    # Its digest comes with the call: nothing has to be decided, whatever other image is there.
    world.without(LAST)
    for build in (rehearsal, tag, rehearsal, tag):      # the first, the release, and both again
        run = build(world, LAST)
        digest = run.push()
        proc, found = vm_plan(world, run, digest)
        assert (proc.returncode, found) == (0, digest), proc.stdout + proc.stderr
        assert "::" not in proc.stdout + proc.stderr
    # another build of the same kind has pushed since
    tag(world, LAST).push()
    proc, found = vm_plan(world, tag(world, LAST), digest)
    assert (proc.returncode, found) == (0, digest)
    assert "::warning::" in proc.stdout and digest in proc.stdout


# --- the graph of a release has the image that its run pushed ------------------------
def test_the_graph_of_a_release_has_the_image_of_its_run(world):
    release = tag(world)
    digest = release.push()
    proc, graph = release.graph()
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert digest_in(graph, NEW) == digest and digest_in(graph, LAST) == sha(LAST)


@pytest.mark.parametrize("listed", [False, True])
def test_a_prerelease_goes_through_and_is_in_the_graph_when_it_is_listed(world, listed):
    row = world.releases.pop()
    if listed:
        world.releases.append(dict(row, version=NEW + "-rc.1"))
    release = tag(world, NEW + "-rc.1")
    digest = release.push()
    proc, graph = release.graph()
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert (graph["releases"][-1]["version"], graph["releases"][-1]["indexDigest"]) == (
        (NEW + "-rc.1", digest) if listed else (LAST, sha(LAST)))


def test_an_image_that_was_replaced_after_the_push_makes_the_release_red(world):
    release = tag(world)
    digest = release.push()
    world.push(NEW, "another one")
    proc, _ = release.graph()
    assert proc.returncode != 0
    for word in (NEW, digest, sha("another one")):
        assert word in proc.stderr
    # that is before anything of the release is on GitHub
    names = [part.get("name") for part in workflow()["jobs"]["release"]["steps"]]
    assert names.index(GRAPH_STEPS["release"][-1]) < names.index("Clear what a stalled upload left in the draft")


@pytest.mark.parametrize("given", ["", "null", "latest"])
def test_a_release_without_the_digest_of_its_push_is_red(world, given):
    release = tag(world)
    release.push()
    release.known["needs.push-manifest.outputs.digest"] = given
    proc, graph = release.graph()
    assert proc.returncode != 0 and graph is None
    assert "--digest" in proc.stderr


def test_the_release_waits_for_the_push_that_it_takes_the_digest_from():
    assert "push-manifest" in needs(workflow()["jobs"]["release"])


# --- the image of an older release stays what nodes were given -----------------------
def changed(world, version=LAST):
    world.push(version, "pushed over it")
    release = tag(world)
    release.push()
    return release


def test_a_graph_with_another_image_for_an_older_release_is_refused(world):
    proc, graph = changed(world).graph()
    assert proc.returncode != 0 and graph is None
    [line] = [line for line in proc.stderr.splitlines() if line.startswith("graph error:")]
    for word in (LAST, sha(LAST), sha("pushed over it")):
        assert word in line


def test_each_older_release_with_another_image_is_named(world):
    other = LISTED[-3]["version"]
    world.push(other, "that one too")
    [row] = [row for row in world.releases if row["version"] == other]
    row["blocked"] = True
    proc, _ = changed(world).graph()
    said = [line for line in proc.stderr.splitlines() if line.startswith("graph error:")]
    assert len(said) == 2 and other in said[0] and LAST in said[1]      # also one that is blocked


def test_a_person_can_say_that_the_new_image_is_meant(world):
    release = changed(world)
    [row] = [row for row in world.releases if row["version"] == LAST]
    row["indexDigest"] = sha("pushed over it")
    proc, graph = release.graph()
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert digest_in(graph, LAST) == sha("pushed over it")


def test_what_a_person_says_has_to_be_what_the_registry_has(world):
    release = tag(world)
    release.push()
    [row] = [row for row in world.releases if row["version"] == LAST]
    row["indexDigest"] = sha("no such image")
    proc, _ = release.graph()
    assert proc.returncode != 0
    assert sha("no such image") in proc.stderr and sha(LAST) in proc.stderr


def test_a_person_says_it_of_one_image_not_of_any(world):
    # The rehearsal of a cluster patch gives the digest that the registry has.
    world.latest["releases"].append(dict(world.releases[-1], indexDigest=sha("what nodes were given")))
    digest = tag(world).push()
    world.releases[-1]["indexDigest"] = sha("another one")
    _, proc, graph = cluster_patch(world, "true", version=PATCH + "-rc.1")
    assert proc.returncode != 0 and graph is None
    assert digest in proc.stderr and sha("what nodes were given") in proc.stderr
    world.releases[-1]["indexDigest"] = digest
    _, proc, graph = cluster_patch(world, "true", version=PATCH + "-rc.1")
    assert proc.returncode == 0 and digest_in(graph, NEW) == digest


def test_the_check_before_the_isos_compares_no_image(world):
    # It asks no registry: the graph has no digest there.
    run = changed(world)
    run.graph()
    proc = run.step("release-pins", "Check the upgrade graph before the ISOs", check=False)
    assert proc.returncode == 0, proc.stderr


# --- a cluster patch, and its rehearsal on a release that is not out -------------------
def cluster_patch(world, rehearsed, ref=None, version=PATCH):
    world.patches = [{"version": version, "imageRelease": NEW, "notes": "x"}]
    run = world.run("workflow_dispatch" if ref is None else "push", ref or "refs/heads/test/" + PATCH,
                    **({"version": version} if ref is None else {}))
    out = run.checkout() / "out"
    out.mkdir()
    with open(MANIFEST, encoding="utf-8") as fh:
        text = fh.read()
    for path, stamp in ((out / "k4all-release.yaml", version), (run.path / "temp" / "image-release.yaml", NEW)):
        path.write_text(re.sub(r"(imageTag:).*", r"\1 " + stamp, text, count=1))
    run.known["needs.version.outputs.image_release"] = NEW
    more = {"steps.cut.outputs.rehearsal": rehearsed}
    proc, graph = run.graph("cluster-patch", **more)
    run.known["needs.cluster-patch.outputs.rehearsal"] = rehearsed
    return run, proc, graph


def still_the_same(run):
    """The release job of a cluster patch asks again before it publishes."""
    checkout = run.checkout()
    if not (checkout / "assets").exists():
        (checkout / "assets").symlink_to("out")
    return run.step("release-cluster-patch", "The graph is still the one to publish", check=False)


@pytest.mark.parametrize("version, ref", [
    (PATCH + "-rc.1", None), (PATCH + "-rc.1", "refs/tags/%s-rc.1" % PATCH)])
def test_the_rehearsal_of_a_cluster_patch_takes_the_image_of_a_rehearsal(world, version, ref):
    digest = rehearsal(world).push()
    run, proc, graph = cluster_patch(world, "true", ref, version)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert digest_in(graph, NEW) == digest
    assert still_the_same(run).returncode == 0
    # and once its image release is out, the image of that one: this graph is not published
    out = tag(world).push()
    world.published(NEW)
    assert still_the_same(run).returncode != 0
    _, proc, graph = cluster_patch(world, "true", ref, version)
    assert proc.returncode == 0 and digest_in(graph, NEW) == out != digest


def test_a_cluster_patch_never_takes_the_image_of_a_rehearsal(world):
    rehearsal(world).push()
    _, proc, graph = cluster_patch(world, "false", "refs/tags/" + PATCH)
    assert proc.returncode != 0 and graph is None
    assert "no digest for %s" % NEW in proc.stderr
    digest = tag(world).push()
    run, proc, graph = cluster_patch(world, "false", "refs/tags/" + PATCH)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert digest_in(graph, NEW) == digest
    assert still_the_same(run).returncode == 0
    # a tag that names another image since the graph was made
    world.push(NEW, "another one")
    assert still_the_same(run).returncode != 0


@pytest.mark.parametrize("rehearsed, moved", [("false", NEW), ("true", LAST)])
def test_only_the_image_release_of_a_rehearsal_may_have_the_image_of_one(world, rehearsed, moved):
    tag(world).push()
    run, proc, _ = cluster_patch(world, rehearsed, version=PATCH + "-rc.1" if rehearsed == "true" else PATCH)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    doc = json.loads((world.path / "registry").read_text())     # the same image, by that name only
    doc["%s:rehearsal-%s" % (IMAGE, moved)] = doc.pop("%s:%s" % (IMAGE, moved))
    world.write("registry", doc)
    check = run.step("cluster-patch", GRAPH_STEPS["cluster-patch"][-1], check=False, **{
        "steps.cut.outputs.rehearsal": rehearsed})
    for proc in (check, still_the_same(run)):
        assert proc.returncode != 0 and "%s:%s: not found" % (IMAGE, moved) in proc.stderr


def test_a_cluster_patch_refuses_another_image_of_an_older_release_too(world):
    tag(world).push()
    world.push(LAST, "pushed over it")
    _, proc, graph = cluster_patch(world, "false", "refs/tags/" + PATCH)
    assert proc.returncode != 0 and graph is None
    assert LAST in proc.stderr and sha("pushed over it") in proc.stderr


# --- which image a version that is no release yet has: release-checks.py image ----------
def image_digest(world, version, *more):
    return subprocess.run(
        [sys.executable, os.path.join(UPGRADE, "release-checks.py"), "image", IMAGE, version, *more],
        capture_output=True, text=True, check=False, stdin=subprocess.DEVNULL, env=dict(
            os.environ, PATH="%s:%s" % (world.path / "bin", os.environ["PATH"]), WORLD=str(world.path),
            GH_TOKEN="the job's"))


def test_a_version_has_its_own_image_or_the_one_of_its_rehearsal(world):
    proc = image_digest(world, NEW, "--rehearsal")
    assert proc.returncode != 0 and proc.stdout == ""
    for name in (NEW, "rehearsal-" + NEW):
        assert "%s:%s: not found" % (IMAGE, name) in proc.stderr
    digest = rehearsal(world).push()
    proc = image_digest(world, NEW, "--rehearsal")
    assert (proc.returncode, proc.stdout) == (0, digest + "\n")
    assert "rehearsal-" + NEW in proc.stderr
    proc = image_digest(world, NEW)         # it has to be asked for
    assert proc.returncode != 0 and proc.stdout == "" and "%s:%s: not found" % (IMAGE, NEW) in proc.stderr
    digest = tag(world).push()
    world.published(NEW)
    for more in ((), ("--rehearsal",)):
        proc = image_digest(world, NEW, *more)
        assert (proc.returncode, proc.stdout, proc.stderr) == (0, digest + "\n", "")


def test_it_says_which_image_it_does_not_take(world):
    left = tag(world).push()
    world.delete_tag(NEW)
    digest = rehearsal(world).push()
    proc = image_digest(world, NEW, "--rehearsal")
    assert (proc.returncode, proc.stdout) == (0, digest + "\n")
    assert left in proc.stderr and "rehearsal-" + NEW in proc.stderr
    # another tag, or another release, says nothing about this one
    world.write("tags", [NEW + "0", NEW + "-rc.1"])
    world.published(NEW + "0", NEW + "-rc.1")
    assert image_digest(world, NEW, "--rehearsal").stdout == digest + "\n"


def test_one_image_with_both_names_needs_no_answer_of_github(world):
    tag(world).push()
    doc = json.loads((world.path / "registry").read_text())
    doc["%s:rehearsal-%s" % (IMAGE, NEW)] = doc["%s:%s" % (IMAGE, NEW)]
    world.write("registry", doc)
    world.write("git-fails", 1)
    proc = image_digest(world, NEW, "--rehearsal")
    assert (proc.returncode, proc.stdout) == (0, doc["%s:%s" % (IMAGE, NEW)]["digest"] + "\n")


def test_an_image_without_a_digest_is_an_error(world):
    world.write("registry", {"%s:%s" % (IMAGE, NEW): {"digest": None, "of": []}})
    proc = image_digest(world, NEW)
    assert proc.returncode != 0 and proc.stdout == "" and "no digest" in proc.stderr


def test_a_registry_that_does_not_answer_is_no_reason_to_take_the_rehearsal(world):
    rehearsal(world).push()
    tag(world).push()
    world.write("refused", ["%s:rehearsal-%s" % (IMAGE, PATCH)])
    proc = image_digest(world, PATCH, "--rehearsal")
    # download.sh asks again, but not for what is not there
    assert proc.returncode != 0 and "503" in proc.stderr and "not found" not in proc.stderr
    world.write("refused", ["%s:%s" % (IMAGE, NEW)])
    proc = image_digest(world, NEW, "--rehearsal")
    assert proc.returncode != 0 and proc.stdout == "" and "503" in proc.stderr
    # and the graph of a cluster patch's rehearsal goes no further either
    _, proc, graph = cluster_patch(world, "true", version=PATCH + "-rc.1")
    assert proc.returncode != 0 and graph is None and "503" in proc.stderr
