"""What every workflow says itself: the rights of its token, the exact code that it runs,
when a new run may cancel an old one, and which jobs may use GitHub's Actions cache.

An action runs with the token of its job. A tag like v3 can be moved to other code, a
commit cannot. To check a new pin, its commit is the one of its tag (the line with ^{}
when there is one):
    git ls-remote --tags https://github.com/OWNER/REPOSITORY
"""

import os
import re

import pytest
import yaml

from conftest import REPO
from test_lab_workflow import WORKFLOWS, triggers

DOCS = {name: yaml.safe_load(text) for name, text in WORKFLOWS.items()}
USES = re.compile(r"""^[ \t]*(?:-[ \t]+)?["']?uses["']?[ \t]*:[ \t]*(.*?)[ \t]*$""", re.M)
PINNED = re.compile(r"[\w.-]+/[\w./-]+@[0-9a-f]{40}|docker://\S+@sha256:[0-9a-f]{64}")
VERSION = re.compile(r"  # v\d+(\.\d+)+")


# --- the rights of the token -------------------------------------------------------
def without_rights(texts):
    """[workflow or (workflow, job)] that leaves the rights to a setting of the
    repository, or takes all of them at once (write-all, read-all)."""
    wrong = []
    for name, text in texts.items():
        doc = yaml.safe_load(text)
        if not isinstance(doc.get("permissions"), dict):
            wrong.append(name)
        wrong += [(name, job_name) for job_name, job in doc["jobs"].items()
                  if not isinstance(job.get("permissions", {}), dict)]
    return wrong


def test_every_workflow_says_which_rights_its_token_has():
    assert without_rights(WORKFLOWS) == []


@pytest.mark.parametrize("top, job, wrong", [
    ("", "", ["new.yaml"]),
    ("", "permissions: {contents: read}", ["new.yaml"]),    # the next job would have none
    ("permissions:", "", ["new.yaml"]),
    ("permissions: write-all", "", ["new.yaml"]),
    ("permissions: read-all", "", ["new.yaml"]),
    ("permissions: {}", "permissions: write-all", [("new.yaml", "x")]),
    ("permissions: {}", "", []),
    ("permissions: {contents: read}", "permissions: {contents: write}", []),
])
def test_a_workflow_without_rights_is_found(top, job, wrong):
    text = "%s\njobs:\n  x:\n    runs-on: ubuntu-latest\n    %s\n" % (top, job)
    assert without_rights({"new.yaml": text}) == wrong


LEVELS = {"none": 0, "read": 1, "write": 2}


def refused_calls(texts):
    """[(workflow, job, job of the called workflow, right)] that the called job asks for and
    the job that calls it does not give. GitHub does not start such a run at all."""
    docs = {name: yaml.safe_load(text) for name, text in texts.items()}

    def rights(name, job):
        return job.get("permissions", docs[name].get("permissions")) or {}
    return [(name, job_name, their_name, right)
            for name, doc in docs.items() for job_name, job in doc["jobs"].items()
            if job.get("uses", "").startswith("./")
            for called in [job["uses"].rpartition("/")[2]]
            for their_name, theirs in docs[called]["jobs"].items()
            for right, level in rights(called, theirs).items()
            if LEVELS[level] > LEVELS[rights(name, job).get(right, "none")]]


def test_a_job_gives_the_workflow_that_it_calls_what_that_one_asks_for():
    assert refused_calls(WORKFLOWS) == []


@pytest.mark.parametrize("ours, theirs, wrong", [
    ("{contents: read}", "{contents: read, actions: read}", ["actions"]),
    ("{contents: read}", "{contents: write}", ["contents"]),
    ("{}", "{contents: read}", ["contents"]),
    ("{contents: write, actions: read}", "{contents: read, actions: read}", []),
])
@pytest.mark.parametrize("at_the_job", [True, False])
def test_a_call_with_too_few_rights_is_found(ours, theirs, wrong, at_the_job):
    text = "jobs:\n  x:\n    %s\n    permissions: %s\n" if at_the_job else \
        "jobs:\n  x:\n    %s\npermissions: %s\n"
    texts = {"build.yaml": text % ("uses: ./.github/workflows/tests.yaml", ours),
             "tests.yaml": text % ("runs-on: x", theirs)}
    assert refused_calls(texts) == [("build.yaml", "x", "x", right) for right in wrong]


# --- the actions -------------------------------------------------------------------
def moving_actions(texts):
    """[(workflow, what it uses)] of each action or workflow from elsewhere that is not
    named by its full commit with its version beside it, or an image by its digest."""
    wrong = []
    for name, text in texts.items():
        lines = USES.findall(text)
        for job in yaml.safe_load(text)["jobs"].values():
            for used in [one["uses"] for one in [job, *job.get("steps", ())] if "uses" in one]:
                if used.startswith("./"):
                    continue
                said = [line[len(used):] for line in lines if line.startswith(used)]
                if not PINNED.fullmatch(used) or not said or not all(map(VERSION.fullmatch, said)):
                    wrong.append((name, used))
    return wrong


def test_every_action_is_pinned_by_its_commit():
    # test_artifact_pins.py has more on what unpacks an artifact
    assert moving_actions(WORKFLOWS) == []


COMMIT = "c94ce9fb468520275223c153574b00df6fe4bcc9"


@pytest.mark.parametrize("uses", [
    "docker/login-action@v3", "docker/login-action@v3.7.0", "docker/login-action@main",
    "docker/login-action@" + COMMIT[:12] + "  # v3.7.0",
    "docker/login-action@" + COMMIT, "docker/login-action@" + COMMIT + "  # v3",
    "docker/login-action", "actions/checkout@v4", "docker://alpine:3.22  # v3.22",
])
@pytest.mark.parametrize("job", ["steps: [{uses: %s}]", "steps:\n      - uses: %s",
                                 "steps:\n      - name: x\n        uses: %s"])
def test_an_action_that_can_move_is_found(uses, job):
    if job.endswith("}]"):
        uses = uses.partition("  #")[0]     # no comment inside of the braces
    text = "jobs:\n  x:\n    %s\n" % (job % uses)
    assert moving_actions({"new.yaml": text}) == [("new.yaml", uses.partition("  #")[0])]


def test_a_workflow_of_another_repository_is_found_too():
    text = "jobs:\n  x:\n    uses: %s\n"
    theirs = "somebody/ci/.github/workflows/x.yaml@"
    assert moving_actions({"new.yaml": text % (theirs + "main")}) == [("new.yaml", theirs + "main")]
    assert moving_actions({"new.yaml": text % (theirs + COMMIT + "  # v1.2")}) == []


def test_the_version_is_beside_each_of_them():
    text = "jobs:\n  x:\n    steps:\n      - uses: %s  # v3.7.0\n      - uses: %s\n"
    assert moving_actions({"new.yaml": text % (("docker/login-action@" + COMMIT,) * 2)})


@pytest.mark.parametrize("uses", ["docker/login-action@" + COMMIT + "  # v3.7.0",
                                  "./.github/workflows/checks.yaml",
                                  "docker://alpine@sha256:" + "0" * 64 + "  # v3.22"])
def test_one_that_cannot_move_is_not(uses):
    assert moving_actions({"new.yaml": "jobs:\n  x:\n    steps:\n      - uses: %s\n" % uses}) == []


# --- the programs that are no action ---------------------------------------------------
def named_image(step):
    """The image that an action of docker/ starts with --privileged, as the step names it.
    None: the step runs none. An empty text: the newest one, whatever that is."""
    given = step.get("with", {})
    return {"docker/setup-qemu-action": str(given.get("image", "")),
            "docker/setup-buildx-action": "".join(
                re.findall(r"^image=(.*)$", str(given.get("driver-opts", "")), re.M)),
            }.get(step.get("uses", "").partition("@")[0])


def moving_programs(texts):
    """[(workflow, job, what it is)] of each image of named_image() without its version and
    its digest, and of each download that nothing compares with a sha256. Our own releases
    are not among them: their tests compare the files themselves."""
    wrong = []
    for name, text in texts.items():
        for job_name, job in yaml.safe_load(text)["jobs"].items():
            for step in job.get("steps", ()):
                image = named_image(step)
                if image is not None and not re.fullmatch(r"\S+:[\w.-]+@sha256:[0-9a-f]{64}", image):
                    wrong.append((name, job_name, image))
                script = step.get("run", "").replace("\\\n", " ")
                for line in re.findall(r".*\b(?:curl|wget)\b.*", script):
                    [url] = re.findall(r"https://[^\s\"']+", line) or [""]
                    [file] = re.findall(r" -\w*[oO] *\"?([^\s\"]+)", line) or [""]
                    checked = file and re.search(
                        r"  %s\" \| sha256sum --check$" % re.escape(file), script, re.M)
                    if url and not url.startswith("https://github.com/${GITHUB_REPOSITORY}/") \
                            and ("/latest/" in url or not checked):
                        wrong.append((name, job_name, url))
    return wrong


def test_no_program_has_a_name_that_can_move():
    assert moving_programs(WORKFLOWS) == []


AN_IMAGE = "docker.io/tonistiigi/binfmt:qemu-v10.2.3-68"
A_DIGEST = "@sha256:" + "0" * 64


@pytest.mark.parametrize("step, wrong", [
    ("{uses: docker/setup-qemu-action@v3}", ""),
    ("{uses: docker/setup-qemu-action@v3, with: {image: '%s'}}" % AN_IMAGE, AN_IMAGE),
    ("{uses: docker/setup-qemu-action@v3, with: {image: 'binfmt%s'}}" % A_DIGEST, "binfmt" + A_DIGEST),
    ("{uses: docker/setup-qemu-action@v3, with: {image: '%s'}}" % (AN_IMAGE + A_DIGEST), None),
    ("{uses: docker/setup-buildx-action@v3}", ""),
    ("{uses: docker/setup-buildx-action@v3, with: {driver-opts: network=host}}", ""),
    ("{uses: docker/setup-buildx-action@v3, with: {driver-opts: 'image=%s'}}" % AN_IMAGE, AN_IMAGE),
    ("{uses: docker/setup-buildx-action@v3, with: {driver-opts: 'image=%s'}}" % (AN_IMAGE + A_DIGEST), None),
    ("{uses: docker/login-action@v3}", None),
])
def test_an_image_that_can_move_is_found(step, wrong):
    text = "jobs:\n  x:\n    steps: [%s]\n" % step
    assert moving_programs({"new.yaml": text}) == [("new.yaml", "x", wrong)] * (wrong is not None)


OF_ITS_VERSION = "https://github.com/o/r/releases/download/${V}/tool"
THE_NEWEST = "https://github.com/o/r/releases/latest/download/tool"
CHECK = 'echo "${SUM}  $RUNNER_TEMP/tool" | sha256sum --check'


@pytest.mark.parametrize("lines, wrong", [
    (['sudo wget -qO /usr/local/bin/tool ' + THE_NEWEST], THE_NEWEST),
    (['curl -fsSL -o "$RUNNER_TEMP/tool" "%s"' % OF_ITS_VERSION], OF_ITS_VERSION),
    (['curl -fsSL -o "$RUNNER_TEMP/tool" \\', '  "%s"' % OF_ITS_VERSION], OF_ITS_VERSION),
    (['curl -fsSL -o "$RUNNER_TEMP/tool" "%s"' % OF_ITS_VERSION, CHECK], None),
    # another file, a check that ends nothing, and a sum that no name can keep
    (['curl -fsSL -o "$RUNNER_TEMP/tools" "%s"' % OF_ITS_VERSION, CHECK], OF_ITS_VERSION),
    (['curl -fsSL -o "$RUNNER_TEMP/tool" "%s"' % OF_ITS_VERSION, CHECK + " || true"], OF_ITS_VERSION),
    (['curl -fsSL -o "$RUNNER_TEMP/tool" "%s"' % THE_NEWEST, CHECK], THE_NEWEST),
    (["curl -fsSL %s | sudo bash" % OF_ITS_VERSION], OF_ITS_VERSION),
    (['curl -fsSL -o graph.json "https://github.com/${GITHUB_REPOSITORY}/releases/latest/download/graph.json"'], None),
])
def test_a_download_that_nobody_checks_is_found(lines, wrong):
    text = "jobs:\n  x:\n    steps:\n      - run: |\n" + "".join("          %s\n" % line for line in lines)
    assert moving_programs({"new.yaml": text}) == [("new.yaml", "x", wrong)] * (wrong is not None)


def test_yq_is_the_one_of_the_node_image():
    with open(os.path.join(REPO, "bootc", "Containerfile"), encoding="utf-8") as fh:
        [version] = re.findall(r"^ARG YQ_VERSION=(\S+)", fh.read(), re.M)
    workflows = "".join(WORKFLOWS.values())
    sums = re.findall(r"^ +YQ_SHA256: ([0-9a-f]{64})  # (\S+)$", workflows, re.M)
    assert len(sums) == workflows.count("/yq_linux_amd64") > 0
    assert len(set(sums)) == 1 and sums[0][1] == version, \
        "a new YQ_VERSION needs its own YQ_SHA256 in each workflow: the sha256 of its yq_linux_amd64"


# --- what a new run cancels ---------------------------------------------------------
class Context(dict):
    """A context of GitHub: what is not there is false, and no text."""
    def __getattr__(self, name):
        found = self.get(name, "")
        return Context(found) if found == "" or isinstance(found, dict) else found

    def __str__(self):
        return ""


WORDS = {"__builtins__": {}, "true": True, "false": False, "format": str.format,
         "startsWith": str.startswith, "endsWith": str.endswith}


def value(text, contexts):
    """What GitHub makes of a text with ${{ }}, or of a text that is one."""
    def evaluate(expression):
        expression = re.sub(r"!(?!=)", " not ", expression).replace("&&", " and ").replace("||", " or ")
        return eval(expression.strip(), WORDS, contexts)      # our own files
    if not isinstance(text, str):
        return text
    whole = re.fullmatch(r"\$\{\{(((?!\}\}).)*)\}\}", text)
    if whole:
        return evaluate(whole[1])
    return re.sub(r"\$\{\{(.*?)\}\}", lambda found: str(evaluate(found[1])), text)


MAIN = {"ref": "refs/heads/main", "ref_type": "branch"}
TAG = {"ref": "refs/tags/v2.8.1", "ref_type": "tag"}
# What GitHub says about a run, for each way to start one.
STARTS = {"pull_request": [{"ref": "refs/pull/7/merge", "event": {"pull_request": {"number": 7}}}],
          "push": [MAIN, TAG], "workflow_dispatch": [MAIN, TAG]}


def runs(doc):
    """[(trigger, contexts)] of every kind of run of a workflow. A called one has the
    event of its caller, and inputs."""
    for trigger in sorted(triggers(doc)):
        for event in ["push", "schedule", "workflow_dispatch"] if trigger == "workflow_call" else [trigger]:
            inputs = {}
            if trigger == "workflow_call":
                on = doc.get("on", doc.get(True))
                call = on[trigger] if isinstance(on, dict) else None
                inputs = dict.fromkeys((call or {}).get("inputs") or {}, "x")
            for facts in STARTS.get(event, [MAIN]):
                yield trigger, {"github": Context(facts, event_name=event, run_id=1), "inputs": Context(inputs)}


def blocks(doc):
    """Each concurrency of a workflow, its own and those of its jobs."""
    for one in [doc, *doc["jobs"].values()]:
        if "concurrency" in one:
            block = one["concurrency"]
            yield block if isinstance(block, dict) else {"group": block}


def meets(block, contexts, **changed):
    """Is the next run of the same kind in the group of this one?"""
    after = dict(contexts, github=Context(contexts["github"], **dict({"run_id": 2}, **changed)))
    return value(block["group"], contexts) == value(block["group"], after)


def cancels(block, contexts, **changed):
    """Does the next run of the same kind cancel this one while it runs?"""
    return (value(block.get("cancel-in-progress", False), contexts) is not False
            and meets(block, contexts, **changed))


def cancelled(texts):
    """[(workflow, trigger)] of the runs that a later one cancels, but for pull requests."""
    docs = {name: yaml.safe_load(text) for name, text in texts.items()}
    return sorted({(name, trigger) for name, doc in docs.items() for block in blocks(doc)
                   for trigger, contexts in runs(doc)
                   if trigger != "pull_request" and cancels(block, contexts)})


def test_only_the_checks_of_a_pull_request_are_cancelled():
    # Two that are so on purpose. The build of a branch makes an image that the next push
    # replaces (test_release_path.py), and whoever starts the kind e2e by hand again, for
    # the same version, wants the new one.
    assert cancelled(WORKFLOWS) == [("build.yaml", "push"), ("kind-e2e.yaml", "workflow_dispatch")]


CHECKS = {name: doc for name, doc in DOCS.items() if "pull_request" in triggers(doc)}


def test_a_push_to_a_pull_request_cancels_the_checks_of_the_push_before_it():
    assert {"checks.yaml", "chart-pins.yaml", "coupled-pins.yaml", "kind-e2e.yaml"} <= set(CHECKS)
    groups = set()
    for name, doc in CHECKS.items():
        [block] = blocks(doc)
        contexts = dict(runs(doc))["pull_request"]
        assert cancels(block, contexts), name
        another = {"ref": "refs/pull/8/merge", "event": {"pull_request": {"number": 8}}}
        assert not meets(block, contexts, **another), name
        groups.add(value(block["group"], contexts))
    # none meets another workflow of the same pull request
    assert len(groups) == len(CHECKS)


def test_every_other_run_of_these_workflows_has_a_group_of_its_own():
    # GitHub keeps one waiting run of a group and cancels it for the next one, also
    # when that one cancels nothing that runs
    assert {(name, trigger) for name, doc in CHECKS.items() for block in blocks(doc)
            for trigger, contexts in runs(doc) if trigger != "pull_request" and meets(block, contexts)
            } == {("kind-e2e.yaml", "workflow_dispatch")}


OF_A_PULL_REQUEST = "github.event_name == 'pull_request'"


@pytest.mark.parametrize("on, group, cancel, wrong", [
    ("push", "x", "true", ["push"]),
    ("push", "x-${{ github.ref }}", "true", ["push"]),
    ("push", "x-${{ github.run_id }}", "true", []),
    ("push", "x", "false", []),
    ("schedule", "x", "true", ["schedule"]),
    ("workflow_call", "x-${{ github.workflow }}", "true", ["workflow_call"]),
    ("[pull_request, push]", "x-${{ github.event.pull_request.number }}", "true", ["push"]),
    ("[pull_request, push]", "x-${{ github.event.pull_request.number || github.run_id }}", "true", []),
    ("[pull_request, workflow_call]", "x", "${{ %s }}" % OF_A_PULL_REQUEST, []),
    ("[pull_request, workflow_call]", "x", "${{ github.event_name != 'push' }}", ["workflow_call"]),
    ("pull_request", "x", "true", []),
    ("release", "x", "true", ["release"]),
])
@pytest.mark.parametrize("where", ["top", "job"])
def test_a_run_that_must_not_be_cancelled_is_found(on, group, cancel, wrong, where):
    block = "concurrency: {group: \"%s\", cancel-in-progress: %s}" % (
        group, '"%s"' % cancel if "$" in cancel else cancel)
    top, job = (block, "runs-on: x") if where == "top" else ("", block)
    text = "on: %s\n%s\njobs:\n  x:\n    %s\n" % (on, top, job)
    assert cancelled({"new.yaml": text}) == [("new.yaml", one) for one in wrong]


# --- what a published image is made of ------------------------------------------------
def cached_images(texts, is_tag="true"):
    """[(workflow, job, what it is set to)] of the jobs that build an image and take
    something from GitHub's Actions cache, or leave something there."""
    contexts = {"needs": Context(version={"outputs": {"is_tag": is_tag}}), "matrix": Context(arch="amd64")}
    found = []
    for name, text in texts.items():
        for job_name, job in yaml.safe_load(text)["jobs"].items():
            steps = {step.get("uses", "").partition("@")[0]: step.get("with", {}) for step in job.get("steps", ())}
            if "docker/build-push-action" not in steps:
                continue
            build = steps["docker/build-push-action"]
            used = [value(build.get(way, ""), contexts) for way in ("cache-from", "cache-to")]
            if steps.get("docker/setup-qemu-action", {"cache-image": False}).get("cache-image") is not False:
                used.append("cache-image")
            found += [(name, job_name, one) for one in used if one]
    return found


def test_no_image_of_a_release_has_a_layer_from_the_cache():
    # The build of a tag could read what a job on main left there, also one with contents:
    # read. Neither GitHub nor buildkit checks who wrote a layer, and the graph names
    # whatever image came out.
    assert cached_images(WORKFLOWS) == []
    # a build of main or of a branch, which nobody installs, is minutes faster with it
    assert cached_images(WORKFLOWS, is_tag="false") == [
        ("build.yaml", "build-image", "type=gha,scope=amd64"),
        ("build.yaml", "build-image", "type=gha,mode=max,scope=amd64")]


@pytest.mark.parametrize("qemu, build, found", [
    ("", "", ["cache-image"]),      # it is on when nobody says no
    ("with: {cache-image: false}", "", []),
    ("with: {cache-image: false}", "with: {cache-from: 'type=gha'}", ["type=gha"]),
    ("with: {cache-image: false}", "with: {cache-to: 'type=gha'}", ["type=gha"]),
])
def test_an_image_from_the_cache_is_found(qemu, build, found):
    text = ("jobs:\n  x:\n    steps:\n      - uses: docker/setup-qemu-action@v3\n        %s\n"
            "      - uses: docker/build-push-action@v6\n        %s\n" % (qemu, build))
    assert cached_images({"new.yaml": text}) == [("new.yaml", "x", one) for one in found]


# --- who may use the cache -------------------------------------------------------------
def uses_cache(step):
    """Does a step take something from GitHub's Actions cache, or leave something there?"""
    action, given = step.get("uses", "").partition("@")[0], step.get("with", {})
    return (action.startswith("actions/cache")
            # these two do when nobody says no
            or action == "actions/setup-go" and given.get("cache") is not False
            or action == "docker/setup-qemu-action" and given.get("cache-image") is not False
            or action in ("actions/setup-node", "actions/setup-python") and bool(given.get("cache"))
            or "type=gha" in "%s %s" % (given.get("cache-from"), given.get("cache-to")))


def cache_jobs(texts):
    """({(workflow, job): its cache-mode} of those that do not say none, [(workflow, job)] of
    those that use the cache). A job that calls a workflow limits that one, and uses none."""
    rights, users = {}, []
    for name, text in texts.items():
        doc = yaml.safe_load(text)
        for job_name, job in doc["jobs"].items():
            mode = job.get("cache-mode", doc.get("cache-mode"))
            if mode != "none":
                rights[name, job_name] = mode
            if any(map(uses_cache, job.get("steps", ()))):
                users.append((name, job_name))
    return rights, users


def test_only_a_job_that_uses_the_cache_has_a_right_to_it():
    rights, users = cache_jobs(WORKFLOWS)
    assert sorted(rights) == sorted(users)
    # Without a cache-mode GitHub gives a workflow of its choice the right to write. One that
    # says write has it for every event, also for those of a stranger: not for a pull request.
    assert rights == {("build.yaml", "build-image"): "write", ("kind-e2e.yaml", "kind-e2e"): None}
    assert triggers(DOCS["build.yaml"]) == {"push", "schedule", "workflow_dispatch"}


def test_the_kind_e2e_keeps_its_cache_for_one_pull_request():
    # GitHub gives what a pull request leaves there to that pull request alone. A run on
    # main would leave it to all of them, and to the test of a published release.
    doc = DOCS["kind-e2e.yaml"]
    [cache] = [step["with"]["cache"] for step in doc["jobs"]["kind-e2e"]["steps"] if uses_cache(step)]
    assert {(trigger, value(cache, contexts)) for trigger, contexts in runs(doc)} == {
        ("pull_request", True), ("workflow_dispatch", False), ("workflow_call", False)}


@pytest.mark.parametrize("top, job, right, used", [
    ("", "steps: [{run: make}]", {None}, False),
    ("cache-mode: none", "steps: [{run: make}]", set(), False),
    ("cache-mode: none", "{cache-mode: write, steps: [{run: make}]}", {"write"}, False),
    ("cache-mode: read", "{cache-mode: none, steps: [{uses: actions/cache@v4}]}", set(), True),
    ("cache-mode: read", "steps: [{uses: actions/cache/restore@v4}]", {"read"}, True),
    ("", "steps: [{uses: actions/setup-go@v5}]", {None}, True),
    ("", "steps: [{uses: actions/setup-go@v5, with: {cache: false}}]", {None}, False),
    ("", "steps: [{uses: actions/setup-node@v4, with: {cache: npm}}]", {None}, True),
    ("", "steps: [{uses: actions/setup-node@v4, with: {node-version: 22}}]", {None}, False),
    ("", "steps: [{uses: docker/setup-qemu-action@v3}]", {None}, True),
    ("", "steps: [{uses: docker/build-push-action@v6, with: {cache-to: 'type=gha,mode=max'}}]", {None}, True),
    ("", "uses: ./.github/workflows/checks.yaml", {None}, False),
])
def test_the_right_to_the_cache_and_its_use_are_found(top, job, right, used):
    text = "%s\njobs:\n  x: %s\n" % (top, job if job.startswith("{") else "{%s}" % job)
    rights, users = cache_jobs({"new.yaml": text})
    assert (set(rights.values()), bool(users)) == (right, used)
