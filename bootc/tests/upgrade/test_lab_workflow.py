"""What keeps a lent lab safe: which workflows may reach a lab runner, and
the runner recipe of bootc/tests/lab/runner."""

import glob
import ipaddress
import os
import re
import subprocess

import pytest
import yaml

from conftest import REPO

LAB = os.path.join(REPO, "bootc", "tests", "lab")
RECIPE = os.path.join(LAB, "runner")
WORKFLOWS = {os.path.basename(path): open(path, encoding="utf-8").read()
             for path in glob.glob(os.path.join(REPO, ".github", "workflows", "*.y*ml"))}
# None of these runs the code of a fork. workflow_call has its caller's event.
SAFE_TRIGGERS = {"workflow_dispatch", "schedule", "workflow_call"}


def triggers(workflow):
    on = workflow.get("on", workflow.get(True))     # YAML 1.1 reads "on" as true
    return {on} if isinstance(on, str) else set(on)


def unsafe_lab_workflows(texts):
    """[(workflow, trigger)] that could bring other people's code to a lab:
    workflows with a job for a self-hosted runner, or that call one."""
    parsed = {name: yaml.safe_load(text) for name, text in texts.items()}
    lab = {name for name, doc in parsed.items() for job in doc["jobs"].values()
           # also inside a matrix or an expression: anywhere in the job
           if re.search(r"k4all-lab\b(?!-)|self-hosted|lab-[23]node", yaml.safe_dump(job))}
    while True:
        callers = {name for name, doc in parsed.items() for job in doc["jobs"].values()
                   if os.path.basename(job.get("uses", "")) in lab} - lab
        if not callers:
            break
        lab |= callers
    return sorted((name, trigger) for name in lab
                  for trigger in triggers(parsed[name]) - SAFE_TRIGGERS)


def test_no_workflow_brings_a_pull_request_to_a_lab():
    assert unsafe_lab_workflows(WORKFLOWS) == []


@pytest.mark.parametrize("on", ["pull_request", "[workflow_dispatch, pull_request]",
                                "{workflow_dispatch: , pull_request_target: {types: [opened]}}",
                                "{workflow_run: {workflows: [Checks]}}"])
@pytest.mark.parametrize("job", [
    "runs-on: k4all-lab",
    "runs-on: [self-hosted, k4all-lab, lab-3node]",
    "runs-on: {labels: k4all-lab}",
    "{runs-on: '${{ matrix.on }}', strategy: {matrix: {on: [k4all-lab]}}}",
    "uses: ./.github/workflows/lab.yaml",
])
def test_such_a_workflow_is_found(on, job):
    texts = dict(WORKFLOWS, **{"new.yaml": "on: %s\njobs:\n  x: %s\n" % (
        on, job if job.startswith("{") else "{%s}" % job)})
    assert {name for name, _ in unsafe_lab_workflows(texts)} == {"new.yaml"}


def test_the_lab_job_holds_no_credentials():
    workflow = yaml.safe_load(WORKFLOWS["lab.yaml"])
    assert workflow["permissions"] == {"contents": "read"}
    job = workflow["jobs"]["smoke"]
    assert "k4all-lab" in job["runs-on"]
    assert not {"environment", "permissions", "secrets"} & set(job)
    assert "secrets." not in WORKFLOWS["lab.yaml"]


def test_nothing_is_uploaded_unless_it_was_redacted():
    steps = yaml.safe_load(WORKFLOWS["lab.yaml"])["jobs"]["smoke"]["steps"]
    uploads = [i for i, step in enumerate(steps) if "upload" in step.get("uses", "")]
    redact = [i for i, step in enumerate(steps) if step.get("id") == "redact"]
    assert len(uploads) == len(redact) == 1 and redact[0] < uploads[0]
    assert "steps.redact.outcome == 'success'" in steps[uploads[0]]["if"]


# ---------------------------------------------------------------------------
# The private network
# ---------------------------------------------------------------------------
def network():
    names = ("LAB_SUBNET", "LAB_NODES", "LAB_DHCP_RANGE")
    out = subprocess.run(["bash", "-c", '. "$1"; shift; for n; do printf "%s\\0" "${!n}"; done',
                          "-", os.path.join(LAB, "network.env"), *names],
                         capture_output=True, text=True, check=True).stdout
    return dict(zip(names, out.split("\0")))


@pytest.mark.parametrize("used", ["10.100.0.0/18", "10.96.0.0/16", "10.85.0.0/16",
                                  "10.0.2.0/24", "172.17.0.0/16", "192.168.122.0/24"])
def test_the_bridge_meets_no_network_of_a_node(used):
    ours = ipaddress.ip_network(network()["LAB_SUBNET"])
    assert not ours.overlaps(ipaddress.ip_network(used))


def test_every_nested_node_has_its_own_address():
    env = network()
    ours = ipaddress.ip_network(env["LAB_SUBNET"])
    nodes = [line.split("=") for line in env["LAB_NODES"].splitlines()]
    assert [name for name, _, _ in nodes] == ["control", "worker1", "worker2"]
    addresses = [ipaddress.ip_address(ip) for _, _, ip in nodes]
    low, high = map(ipaddress.ip_address, env["LAB_DHCP_RANGE"].split(","))
    assert len(set(addresses)) == len({mac for _, mac, _ in nodes}) == 3
    assert all(a in ours and not low <= a <= high for a in addresses)
    for name, mac, ip in nodes:
        proc = subprocess.run([os.path.join(LAB, "lab-network.sh"), "node", name],
                              capture_output=True, text=True, check=True)
        assert proc.stdout.split() == ["lab-" + name, mac, ip]
        assert len("lab-" + name) <= 15     # the kernel's limit


# ---------------------------------------------------------------------------
# The recipe
# ---------------------------------------------------------------------------
def script(path, text):
    path.write_text("#!/bin/bash\n" + text)
    path.chmod(0o755)


@pytest.fixture
def vm(tmp_path):
    """A runner VM's directories, with stand-ins for GitHub's runner."""
    for name in ("etc", "state", "runner"):
        (tmp_path / name).mkdir()
    script(tmp_path / "runner" / "config.sh",
           'echo "$ACTIONS_RUNNER_INPUT_TOKEN|$*" >>"%s/config.log"; touch .runner\n' % tmp_path)
    script(tmp_path / "runner" / "run.sh", 'echo ran >>"%s/run.log"\n' % tmp_path)
    return tmp_path


def in_vm(vm, name, *args, mode="ephemeral", stdin="", **env):
    (vm / "etc" / "settings.env").write_text(
        "LAB_SIZE=lab-2node\nLAB_REGISTRATION=%s\n" % mode)
    user = subprocess.run(["id", "-un"], capture_output=True, text=True, check=True).stdout.strip()
    return subprocess.run(
        [os.path.join(RECIPE, name), *args], input=stdin, capture_output=True, text=True,
        timeout=30, check=False,
        env=dict(os.environ, LAB_ETC=str(vm / "etc"), LAB_STATE=str(vm / "state"),
                 RUNNER_DIR=str(vm / "runner"), RUNNER_USER=user, POLL="0.1", **env))


@pytest.mark.parametrize("mode,ephemeral", [("ephemeral", True), ("persistent", False)])
def test_one_line_of_the_settings_sets_the_registration(vm, mode, ephemeral):
    proc = in_vm(vm, "register.sh", mode=mode, stdin="T0KEN\n")
    assert proc.returncode == 0, proc.stderr
    token, args = (vm / "config.log").read_text().strip().split("|")
    assert token == "T0KEN" and "T0KEN" not in args + proc.stdout + proc.stderr
    assert ("--ephemeral" in args.split()) is ephemeral
    assert "--labels k4all-lab,lab-2node" in args


def test_a_vm_takes_one_job_and_no_more_until_it_is_reset(vm):
    assert in_vm(vm, "register.sh", "--needs-token").returncode == 0
    in_vm(vm, "register.sh", stdin="T\n")
    assert in_vm(vm, "register.sh", "--needs-token").returncode != 0
    assert in_vm(vm, "run-one-job.sh").returncode == 0
    (vm / "runner" / ".runner").unlink()        # an ephemeral runner removes it
    assert in_vm(vm, "register.sh", "--needs-token").returncode != 0
    assert in_vm(vm, "run-one-job.sh").returncode != 0
    assert (vm / "run.log").read_text() == "ran\n"


def test_a_persistent_runner_stops_after_its_first_job(vm):
    (vm / "runner" / ".runner").touch()
    (vm / "runner" / "bin").mkdir()
    # The listener goes on until it gets a signal; its first job ends at once.
    script(vm / "runner" / "bin" / "Runner.Listener",
           'trap \'echo stopped >>"%s/run.log"; exit 0\' INT\n'
           'touch "$LAB_STATE/job-done"\nwhile true; do sleep 0.1; done\n' % vm)
    script(vm / "runner" / "run.sh", '"$RUNNER_DIR/bin/Runner.Listener"\n')
    assert in_vm(vm, "run-one-job.sh", mode="persistent").returncode == 0
    assert (vm / "run.log").read_text() == "stopped\n"


@pytest.mark.parametrize("event,taken", [
    ("workflow_dispatch", True), ("schedule", True),
    ("pull_request", False), ("pull_request_target", False), ("push", False), ("", False)])
def test_the_runner_itself_refuses_other_events(vm, event, taken):
    proc = in_vm(vm, "job-started.sh", GITHUB_EVENT_NAME=event)
    assert (proc.returncode == 0) is taken


@pytest.mark.parametrize("off,waits,reset,want", [
    (True, False, "true", ["reset", "start"]),
    (True, False, "false", ["reset"]),              # never start a dirty VM
    (False, True, "true", ["token T0KEN"]),
    (False, False, "true", []),                     # a job is running
])
def test_the_reset_loop(tmp_path, off, waits, reset, want):
    log = tmp_path / "log"
    log.touch()
    script(tmp_path / "vm", 'case "$*" in\n*--needs-token) exit %d ;;\n'
           '*register.sh) echo "token $(cat)" >>"%s" ;;\nesac\n' % (0 if waits else 1, log))
    (tmp_path / "conf").write_text(
        "VM_OFF=%s\nVM_RESET='echo reset >>%s; %s'\nVM_START='echo start >>%s'\n"
        "VM_SSH=%s/vm\nTOKEN_COMMAND='echo T0KEN'\n"
        % (str(off).lower(), log, reset, log, tmp_path))
    proc = subprocess.run([os.path.join(RECIPE, "reset-loop.sh"), tmp_path / "conf", "--once"],
                          capture_output=True, text=True, check=False)
    assert log.read_text().splitlines() == want, proc.stderr
    assert "T0KEN" not in proc.stdout + proc.stderr


def test_the_example_settings_are_valid():
    subprocess.run(["python3", os.path.join(LAB, "lab-redact.py"), "check", "--settings",
                    os.path.join(RECIPE, "settings.env.example")], check=True)
