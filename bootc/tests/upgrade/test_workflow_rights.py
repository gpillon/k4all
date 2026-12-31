"""What every workflow says itself: the rights of its token, the exact code that it runs,
when a new run may cancel an old one, and which jobs may use GitHub's Actions cache.

An action runs with the token of its job. A tag like v3 can be moved to other code, a
commit cannot. To check a new pin, its commit is the one of its tag (the line with ^{}
when there is one). Ask the repository itself, because GitHub also runs a commit that only
a fork of it has:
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


# Every job that may write something, in any workflow, and every job that runs for a release
# and does not simply read the repository: a right that is missing there shows only when a
# release is on its way. This is GitHub's own token. The one of the release bot has its rights
# in the step that makes it.
RIGHTS = {
    ("approval.yaml", "close"): "actions: write",
    ("approval.yaml", "promote"): "contents: write, actions: read",
    ("approval.yaml", "report"): "contents: read, actions: read, issues: write",
    ("build.yaml", "build-image"): "contents: read, packages: write",
    ("build.yaml", "push-manifest"): "contents: read, packages: write",
    ("build.yaml", "build-iso"): "contents: read, packages: read",
    ("build.yaml", "vm-test"): "contents: read, actions: read",
    ("build.yaml", "vm-summary"): "contents: read, actions: read",
    ("build.yaml", "release"): "contents: write",
    ("build.yaml", "cluster-patch"): "contents: read, actions: read",
    ("build.yaml", "vm-sync"): "contents: read, actions: read",
    ("build.yaml", "release-cluster-patch"): "contents: write",
    ("build.yaml", "published-vm-sync"): "contents: read, actions: read",
    ("build.yaml", "published-vm-test"): "contents: read, actions: read",
    ("cluster-track.yaml", "report"): "contents: read, issues: write",
    ("docs-site.yaml", "write"): "contents: write",
    ("headlamp-plugin.yaml", "image"): "contents: read, packages: write",
    ("history.yaml", "write"): "contents: write",
    ("lab-candidate.yaml", "start"): "contents: read, actions: write",
    ("lab-candidate.yaml", "next"): "contents: read, actions: write",
    ("minor-release.yaml", "candidate"): "actions: write",
    ("minor-release.yaml", "lab"): "actions: write",
    ("minor-release.yaml", "report"): "contents: read, issues: write",
    ("node-track.yaml", "candidate"): "actions: write",
    ("node-track.yaml", "report"): "contents: read, issues: write",
    ("promotion.yaml", "promote"): "contents: write, actions: read",
    ("promotion.yaml", "report"): "contents: read, issues: write",
    ("ready-updates.yaml", "report"): "contents: read, issues: write",
    ("release-watch.yaml", "node-patch"): "contents: read, pull-requests: read, actions: write",
    ("release-watch.yaml", "watch"): "contents: read, issues: write, actions: read",
    ("status-page.yaml", "ai"): "contents: read, id-token: write",
    ("status-page.yaml", "publish"): "contents: read, pages: write, id-token: write",
    ("update-answers.yaml", "reply"): "contents: read, issues: write, pull-requests: read",
    ("update-answers.yaml", "report"): "contents: read, issues: write",
    ("vm-test.yaml", "plan"): "contents: read, actions: read",
    ("vm-test.yaml", "vm"): "contents: read, actions: read",
}


def larger_rights(texts):
    """{(workflow, job): its rights} of the jobs that belong into RIGHTS."""
    docs = {name: yaml.safe_load(text) for name, text in texts.items()}
    release = {"build.yaml"} | {job["uses"].rpartition("/")[2] for job in docs["build.yaml"]["jobs"].values()
                                if job.get("uses", "").startswith("./")}
    rights = {(name, job_name): job.get("permissions", doc.get("permissions")) or {}
              for name, doc in docs.items() for job_name, job in doc["jobs"].items()}
    return {where: said for where, said in rights.items() if "write" in said.values()
            or where[0] in release and said != {"contents": "read"}}


def test_a_job_has_the_rights_that_are_written_here_and_no_other():
    assert larger_rights(WORKFLOWS) == {
        where: yaml.safe_load("{%s}" % said) for where, said in RIGHTS.items()}


@pytest.mark.parametrize("name, top, job, found", [
    ("new.yaml", "contents: read", "", None),
    ("new.yaml", "contents: read", "permissions: {contents: read, actions: read}", None),
    ("new.yaml", "contents: read", "permissions: {id-token: write}", {"id-token": "write"}),
    ("new.yaml", "contents: write", "", {"contents": "write"}),
    ("build.yaml", "contents: read", "", None),
    ("build.yaml", "contents: read", "permissions: {}", {}),
    ("build.yaml", "contents: read", "permissions: {contents: read, actions: read}",
     {"contents": "read", "actions": "read"}),
    ("tests.yaml", "contents: read", "permissions: {contents: read, actions: read}",     # is called
     {"contents": "read", "actions": "read"}),
])
def test_a_job_with_larger_rights_is_found(name, top, job, found):
    text = "permissions: {%s}\njobs:\n  %s: {uses: ./.github/workflows/%s.yaml}\n"
    texts = {"build.yaml": text % ("contents: read", "call", "tests"),
             "tests.yaml": text % ("contents: read", "call", "tests")}
    texts[name] = "permissions: {%s}\njobs:\n  call:\n    uses: ./.github/workflows/tests.yaml\n" \
        "    permissions: {contents: read}\n  x:\n    runs-on: x\n    %s\n" % (top, job)
    assert larger_rights(texts) == ({} if found is None else {(name, "x"): found})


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


def test_a_version_is_one_commit_or_one_digest():
    # only a person can ask GitHub whether it is the right one: see above
    text = "".join(WORKFLOWS.values())
    actions = {(action, version, commit) for action, commit, version in
               re.findall(r"uses: ([\w./-]+)@([0-9a-f]{40})  # (\S+)", text)}
    for pins in (actions, set(PINNED_IMAGE.findall(text))):
        assert len(pins) == len({pin[:2] for pin in pins}) == len({pin[::2] for pin in pins}) > 0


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


PINNED_IMAGE = re.compile(r"([\w./-]+):([\w.-]+)@(sha256:[0-9a-f]{64})")
RUNS_AN_IMAGE = re.compile(r"\b(?:docker|podman) (?:run|pull|create)\b|\bbuildx create\b")


def moving_programs(texts):
    """[(workflow, job, what it is)] of each image of named_image() without its version and
    its digest, and of each download that nothing compares with a sha256 after it. Our own
    releases are not among them: their tests compare the files themselves. In a job that can
    write the repository or its packages also every other image without a digest, and a
    download whose address cannot be read here."""
    wrong = []
    for name, text in texts.items():
        doc = yaml.safe_load(text)
        for job_name, job in doc["jobs"].items():
            rights = job.get("permissions", doc.get("permissions")) or {}
            publishes = "write" in (rights.get("contents"), rights.get("packages"))
            images = [one["image"] if isinstance(one, dict) else one for one in
                      [job.get("container"), *job.get("services", {}).values()] if one and publishes]
            for step in job.get("steps", ()):
                if named_image(step) is not None:
                    images.append(named_image(step))
                script = step.get("run", "").replace("\\\n", " ")
                for line in script.splitlines():
                    if publishes and RUNS_AN_IMAGE.search(line) and not PINNED_IMAGE.search(line):
                        wrong.append((name, job_name, line.strip()))
                    if not re.search(r"\b(?:curl|wget)\b", line):
                        continue
                    urls = re.findall(r"https://[^\s\"']+", line)
                    [file] = re.findall(r" -\w*[oO] *\"?([^\s\"]+)", line) or [""]
                    checked = file and re.search(r"  %s\" \| sha256sum --check$" % re.escape(file),
                                                 script[script.index(line):], re.M)
                    wrong += [(name, job_name, url) for url in urls
                              if not url.startswith("https://github.com/${GITHUB_REPOSITORY}/")
                              and ("/latest/" in url or not checked)]
                    if publishes and not urls:
                        wrong.append((name, job_name, line.strip()))
            wrong += [(name, job_name, image) for image in images if not PINNED_IMAGE.fullmatch(image)]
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
    # too early, another file, a check that ends nothing, and a sum that no name can keep
    ([CHECK, 'curl -fsSL -o "$RUNNER_TEMP/tool" "%s"' % OF_ITS_VERSION], OF_ITS_VERSION),
    (['curl -fsSL -o "$RUNNER_TEMP/tools" "%s"' % OF_ITS_VERSION, CHECK], OF_ITS_VERSION),
    (['curl -fsSL -o "$RUNNER_TEMP/tool" "%s"' % OF_ITS_VERSION, CHECK + " || true"], OF_ITS_VERSION),
    (['curl -fsSL -o "$RUNNER_TEMP/tool" "%s"' % THE_NEWEST, CHECK], THE_NEWEST),
    (["curl -fsSL %s | sudo bash" % OF_ITS_VERSION], OF_ITS_VERSION),
    (['curl -fsSL -o graph.json "https://github.com/${GITHUB_REPOSITORY}/releases/latest/download/graph.json"'], None),
])
def test_a_download_that_nobody_checks_is_found(lines, wrong):
    text = "jobs:\n  x:\n    steps:\n      - run: |\n" + "".join("          %s\n" % line for line in lines)
    assert moving_programs({"new.yaml": text}) == [("new.yaml", "x", wrong)] * (wrong is not None)


@pytest.mark.parametrize("job", [
    "steps: [{run: docker run --privileged %s}]", "steps: [{run: sudo podman pull %s}]",
    "steps: [{run: 'docker buildx create --use --driver-opt image=%s'}]",
    "{container: '%s', steps: []}", "{container: {image: '%s'}, steps: []}",
    "{services: {db: {image: '%s'}}, steps: []}",
])
@pytest.mark.parametrize("rights", ["packages: write", "contents: write", "contents: read"])
def test_a_job_that_can_publish_runs_no_image_that_can_move(job, rights):
    def found(image):
        text = "permissions: {%s}\njobs:\n  x: %s\n" % (
            rights, job % image if job.startswith("{") else "{%s}" % (job % image))
        return moving_programs({"new.yaml": text})
    assert found(AN_IMAGE + A_DIGEST) == []
    assert len(found(AN_IMAGE)) == ("write" in rights)


@pytest.mark.parametrize("line, wrong", [
    ('curl -fsSL -o tool "$URL"', True), ("wget http://example.org/tool", True),
    ("docker manifest create a:v1 a:v1-amd64", False)])
def test_a_job_that_can_publish_downloads_nothing_from_an_unknown_address(line, wrong):
    text = "permissions: {packages: %s}\njobs:\n  x:\n    steps:\n      - run: |\n          %s\n"
    assert moving_programs({"new.yaml": text % ("write", line)}) == [("new.yaml", "x", line)] * wrong
    assert moving_programs({"new.yaml": text % ("read", line)}) == []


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
         "startsWith": str.startswith, "endsWith": str.endswith,
         "contains": lambda where, what: what in where}


def value(text, contexts):
    """What GitHub makes of a text with ${{ }}, or of a text that is one."""
    def evaluate(expression):
        expression = re.sub(r"!(?!=)", " not ", expression).replace("&&", " and ").replace("||", " or ")
        try:
            return eval(expression.strip(), WORDS, contexts)      # our own files
        except (NameError, SyntaxError) as exc:
            raise AssertionError("value() cannot read ${{ %s }}, teach it: %s" % (expression, exc)) from None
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


def test_no_run_takes_the_place_of_one_that_waits_to_promote():
    # The job after an approval waits in this group. A block without `queue: max` cancels what
    # waits, also what came from another workflow.
    found = {(name, block.get("queue"), block["cancel-in-progress"]) for name, doc in DOCS.items()
             for block in blocks(doc) if re.search(r"(^|')promotion($|')", block["group"])}
    assert found == {("promotion.yaml", "max", False), ("approval.yaml", "max", False)}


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


# --- the cache of GitHub Actions ------------------------------------------------------
# The inputs that use it, with what they are when a step says nothing. The program of buildx
# comes from there only with a `version`.
CACHE_INPUTS = {"actions/setup-go": {"cache": True}, "actions/setup-node": {"cache": ""},
                "actions/setup-python": {"cache": ""}, "docker/setup-qemu-action": {"cache-image": True},
                "docker/setup-buildx-action": {"cache-binary": True},
                "docker/build-push-action": {"cache-from": "", "cache-to": ""}}


def cached(texts):
    """{(workflow, job, kind of run, what)} of all that a job takes from the cache or leaves
    there. The kinds are tag, branch and pull_request."""
    found = set()
    for name, text in texts.items():
        doc = yaml.safe_load(text)
        for trigger, contexts in runs(doc):
            kind = trigger if trigger == "pull_request" else contexts["github"].ref_type
            contexts = dict(contexts, matrix=Context(arch="amd64"), needs=Context(
                version={"outputs": {"is_tag": "true" if kind == "tag" else "false"}}))
            for job_name, job in doc["jobs"].items():
                for step in job.get("steps", ()):
                    action = step.get("uses", "").partition("@")[0]
                    used = {way: value(step.get("with", {}).get(way, default), contexts)
                            for way, default in CACHE_INPUTS.get(action, {}).items()}
                    used[action] = action.startswith("actions/cache")
                    used["run"] = re.search(r"--cache-(from|to)\b", step.get("run", ""))
                    found |= {(name, job_name, kind, way) for way, what in used.items() if what}
    return found


def cache_rights(texts):
    """{(workflow, job): its cache-mode} of the jobs that do not say none."""
    docs = {name: yaml.safe_load(text) for name, text in texts.items()}
    modes = {(name, job_name): job.get("cache-mode", doc.get("cache-mode"))
             for name, doc in docs.items() for job_name, job in doc["jobs"].items()}
    return {where: mode for where, mode in modes.items() if mode != "none"}


def test_no_release_has_anything_from_the_cache():
    # Neither GitHub nor buildkit checks who wrote what is in it. A layer from there would be
    # in the image that the graph names, and a compiled test could say that a release is good.
    assert cached(WORKFLOWS) == {
        # a build of main or of a branch, which nobody installs, is minutes faster with it
        ("build.yaml", "build-image", "branch", "cache-from"),
        ("build.yaml", "build-image", "branch", "cache-to"),
        # what a pull request leaves there, GitHub gives to that pull request alone
        ("kind-e2e.yaml", "kind-e2e", "pull_request", "cache")}


def test_only_a_job_that_uses_the_cache_has_a_right_to_it():
    # Without a cache-mode the event decides: a pull request may write, but only its own.
    # One that says write has it for every event, also for those that a stranger can cause.
    # A job that calls a workflow limits that one.
    assert cache_rights(WORKFLOWS) == {
        ("build.yaml", "build-image"): "write", ("kind-e2e.yaml", "kind-e2e"): None}
    assert triggers(DOCS["build.yaml"]) == {"push", "schedule", "workflow_dispatch"}


@pytest.mark.parametrize("on, step, found", [
    ("push", "{uses: actions/checkout@v4}", set()),
    ("schedule", "{uses: actions/cache@v4}", {("branch", "actions/cache")}),
    ("pull_request", "{uses: actions/cache/restore@v4}", {("pull_request", "actions/cache/restore")}),
    ("schedule", "{uses: actions/setup-go@v5}", {("branch", "cache")}),
    ("schedule", "{uses: actions/setup-go@v5, with: {cache: false}}", set()),
    ("schedule", "{uses: actions/setup-node@v4, with: {cache: npm}}", {("branch", "cache")}),
    ("schedule", "{uses: actions/setup-node@v4}", set()),
    ("schedule", "{uses: docker/setup-qemu-action@v3}", {("branch", "cache-image")}),
    ("schedule", "{uses: docker/setup-qemu-action@v3, with: {cache-image: false}}", set()),
    ("schedule", "{uses: docker/setup-buildx-action@v3, with: {version: v0.39.1}}", {("branch", "cache-binary")}),
    ("schedule", "{uses: docker/build-push-action@v6, with: {cache-to: type=gha}}", {("branch", "cache-to")}),
    ("schedule", "{run: docker buildx build --cache-from type=gha .}", {("branch", "run")}),
    ("push", "{uses: docker/build-push-action@v6, with: {cache-from: \"${{ github.ref_type != 'tag' && 'type=gha' || '' }}\"}}",
     {("branch", "cache-from")}),
    ("push", "{uses: docker/build-push-action@v6, with: {cache-from: type=gha}}",
     {("branch", "cache-from"), ("tag", "cache-from")}),
])
def test_what_uses_the_cache_is_found(on, step, found):
    # also before another step with the same action
    text = "on: %s\njobs:\n  x:\n    steps:\n      - %s\n      - {uses: docker/build-push-action@v6}\n" % (on, step)
    assert cached({"new.yaml": text}) == {("new.yaml", "x", *one) for one in found}


@pytest.mark.parametrize("top, job, rights", [
    ("", "runs-on: x", {("new.yaml", "x"): None}),
    ("cache-mode: none", "runs-on: x", {}),
    ("cache-mode: none", "{runs-on: x, cache-mode: write}", {("new.yaml", "x"): "write"}),
    ("cache-mode: read", "{runs-on: x, cache-mode: none}", {}),
    ("cache-mode: read", "runs-on: x", {("new.yaml", "x"): "read"}),
    ("", "uses: ./.github/workflows/checks.yaml", {("new.yaml", "x"): None}),
])
def test_a_job_with_a_right_to_the_cache_is_found(top, job, rights):
    text = "%s\njobs:\n  x: %s\n" % (top, job if job.startswith("{") else "{%s}" % job)
    assert cache_rights({"new.yaml": text}) == rights
