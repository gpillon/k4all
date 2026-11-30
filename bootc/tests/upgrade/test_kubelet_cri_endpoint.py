"""The kubelet's container runtime endpoint around a hop (k4all#185).

kubeadm 1.36 keeps the node's CRI socket in
/var/lib/kubelet/instance-config.yaml and patches it into config.yaml
whenever its kubelet-config phase runs (`kubeadm upgrade apply`, `upgrade
node`, `upgrade node phase kubelet-config`). Where the file is missing it
makes it from --container-runtime-endpoint in kubeadm-flags.env, and where
that names none (a node restored from 1.x) it writes
`containerRuntimeEndpoint: ""` into both files. After the reboot kubelet
falls back to containerd's socket and fails in a loop, while CRI-O runs.

The hop into v2.7.2 runs that kubeadm with the tool of the release it
leaves (ADR-0004), so the fix is twofold:
- `resume --boot`, the new image's tool, gives kubelet CRI-O's socket back
  before the checks after the reboot wait for it, and restarts kubelet;
- before kubeadm (PRE_REBOOT, the node-settings pull), the tool writes
  instance-config.yaml where kubeadm would write an empty one: for the hops
  that start from v2.7.2.
"""

import json
import os
import re

import pytest
import yaml

from conftest import REPO, Proc, ku, release, run_cli, write_graph

CONFIG = ku.KUBELET_CONFIG
INSTANCE = ku.KUBELET_INSTANCE_CONFIG
FLAGS = ku.KUBEADM_FLAGS_FILE
SOCKET = "/run/crio/crio.sock"
CRIO = "unix:///var/run/crio/crio.sock"
# what kubeadm 1.36 writes, and what the heal writes where the file is missing
INSTANCE_LINE = 'containerRuntimeEndpoint: "unix:///var/run/crio/crio.sock"\n'
STAMP = "20261121T024500"          # FakeHost's clock

# config.yaml as kubeadm writes it (sorted keys), with the endpoint line left
# out: each test puts the form it needs in its place.
KUBELET_HEAD = """apiVersion: kubelet.config.k8s.io/v1beta1
authentication:
  anonymous:
    enabled: false
cgroupDriver: systemd
clusterDNS:
- 10.96.0.10
"""
KUBELET_TAIL = """kind: KubeletConfiguration
maxPods: 250
"""

STREAM_27 = [
    release("v2.7.0", "minor", "v2.6.0", "1.36.6", "1.36", 45),
    release("v2.7.1", "patch", "v2.7.0", "1.36.6", "1.36", 45),
    release("v2.7.2", "patch", "v2.7.0", "1.36.7", "1.36", 45),
]


def kubelet_config(endpoint_line):
    return KUBELET_HEAD + endpoint_line + KUBELET_TAIL


def broken(host, endpoint_line='containerRuntimeEndpoint: ""\n',
           instance='containerRuntimeEndpoint: ""\n'):
    """A node as kubeadm 1.36 left it on a node with no CRI socket to carry
    over: config.yaml with ``endpoint_line``, instance-config.yaml with
    ``instance`` (None: no file)."""
    host.write(CONFIG, kubelet_config(endpoint_line))
    if instance is None:
        remove(host, INSTANCE)
    else:
        host.write(INSTANCE, instance)


def remove(host, path):
    if host.exists(path):
        os.remove(host.path(path))


def config_doc(host):
    return yaml.safe_load(host.read(CONFIG))


def restarts(host):
    return [c for c in host.calls if c == ["systemctl", "restart", "kubelet"]]


def backups(host, path):
    directory, name = os.path.split(path)
    return sorted(n for n in os.listdir(host.path(directory))
                  if n.startswith(name + ku.CRI_BACKUP_SUFFIX))


def cri_logs(host):
    return [m for m in host.logs if "kubelet CRI endpoint" in m]


# --- the heal at boot ----------------------------------------------------------
@pytest.mark.parametrize("line", [
    'containerRuntimeEndpoint: ""\n',      # what kubeadm 1.36 writes
    "containerRuntimeEndpoint: ''\n",
    "containerRuntimeEndpoint:\n",
    "containerRuntimeEndpoint: null\n",
    "",                                    # the key missing
], ids=["double-quotes", "single-quotes", "no-value", "null", "missing"])
def test_an_empty_endpoint_gets_crio_s_socket_and_kubelet_a_restart(make_host, line):
    host = make_host(version="v2.7.2", kubernetes="1.36.7")
    broken(host, endpoint_line=line)
    before = config_doc(host)

    assert run_cli(host, "resume", "--boot") == 0

    after = config_doc(host)
    assert after["containerRuntimeEndpoint"] == CRIO
    before.pop("containerRuntimeEndpoint", None)
    after.pop("containerRuntimeEndpoint")
    assert after == before, "the rest of config.yaml stays"
    assert host.read(INSTANCE) == INSTANCE_LINE
    assert len(restarts(host)) == 1
    assert backups(host, CONFIG) == ["config.yaml.before-cri-fix-" + STAMP]
    assert host.read(CONFIG + ku.CRI_BACKUP_SUFFIX + STAMP) == kubelet_config(line)
    assert backups(host, INSTANCE) == ["instance-config.yaml.before-cri-fix-" + STAMP]
    assert cri_logs(host) == [
        "kubelet CRI endpoint repaired: containerRuntimeEndpoint was empty, now "
        "unix:///var/run/crio/crio.sock in /var/lib/kubelet/config.yaml and "
        "/var/lib/kubelet/instance-config.yaml (backup: "
        "/var/lib/kubelet/config.yaml.before-cri-fix-%s, "
        "/var/lib/kubelet/instance-config.yaml.before-cri-fix-%s); "
        "kubelet restarted" % (STAMP, STAMP)]


def test_the_key_replaced_in_place_keeps_every_other_line(make_host):
    host = make_host(version="v2.7.2", kubernetes="1.36.7")
    broken(host)
    run_cli(host, "resume", "--boot")
    assert host.read(CONFIG) == kubelet_config(
        'containerRuntimeEndpoint: "unix:///var/run/crio/crio.sock"\n')


def test_a_missing_key_is_added_at_the_end(make_host):
    host = make_host(version="v2.7.2", kubernetes="1.36.7")
    host.write(CONFIG, KUBELET_HEAD + KUBELET_TAIL.rstrip("\n"))  # no final newline
    run_cli(host, "resume", "--boot")
    assert host.read(CONFIG) == KUBELET_HEAD + KUBELET_TAIL + \
        'containerRuntimeEndpoint: "unix:///var/run/crio/crio.sock"\n'


def test_a_missing_instance_config_is_written_as_kubeadm_writes_it(make_host):
    host = make_host(version="v2.7.2", kubernetes="1.36.7")
    broken(host, instance=None)
    run_cli(host, "resume", "--boot")
    assert host.read(INSTANCE) == INSTANCE_LINE
    assert backups(host, INSTANCE) == [], "nothing to back up"
    assert cri_logs(host) == [
        "kubelet CRI endpoint repaired: containerRuntimeEndpoint was empty, now "
        "unix:///var/run/crio/crio.sock in /var/lib/kubelet/config.yaml and "
        "/var/lib/kubelet/instance-config.yaml (backup: "
        "/var/lib/kubelet/config.yaml.before-cri-fix-%s); kubelet restarted" % STAMP]


def test_an_instance_config_with_an_endpoint_is_left_alone(make_host):
    host = make_host(version="v2.7.2", kubernetes="1.36.7")
    broken(host, instance='containerRuntimeEndpoint: "unix:///run/crio/crio.sock"\n')
    run_cli(host, "resume", "--boot")
    assert config_doc(host)["containerRuntimeEndpoint"] == CRIO
    assert host.read(INSTANCE) == 'containerRuntimeEndpoint: "unix:///run/crio/crio.sock"\n'
    assert backups(host, INSTANCE) == []
    assert "in /var/lib/kubelet/config.yaml (backup: " in cri_logs(host)[0]


def test_a_kubelet_with_an_endpoint_is_left_alone(make_host):
    host = make_host(version="v2.7.2", kubernetes="1.36.7")
    broken(host, endpoint_line="containerRuntimeEndpoint: unix:///run/crio/crio.sock\n",
           instance=None)
    before = host.read(CONFIG)
    assert run_cli(host, "resume", "--boot") == 0
    assert host.read(CONFIG) == before
    assert not host.exists(INSTANCE), "the heal writes nothing while kubelet is fine"
    assert restarts(host) == [] and cri_logs(host) == []
    assert backups(host, CONFIG) == []


@pytest.mark.parametrize("path,text", [
    (FLAGS, 'KUBELET_KUBEADM_ARGS="--container-runtime-endpoint=unix:///var/run/'
            'crio/crio.sock --pod-infra-container-image=registry.k8s.io/pause:3.10"\n'),
    (FLAGS, 'KUBELET_KUBEADM_ARGS="--node-ip=198.51.100.7 '
            '--container-runtime-endpoint unix:///run/crio/crio.sock"\n'),
    ("/etc/sysconfig/kubelet",
     "KUBELET_EXTRA_ARGS=--container-runtime-endpoint=unix:///run/crio/crio.sock\n"),
    ("/etc/systemd/system/kubelet.service.d/30-cri.conf",
     '[Service]\nEnvironment="KUBELET_EXTRA_ARGS=--container-runtime-endpoint='
     'unix:///run/crio/crio.sock"\n'),
], ids=["kubeadm-flags.env", "kubeadm-flags.env-space", "sysconfig", "drop-in"])
def test_an_endpoint_given_as_a_flag_wins_and_nothing_changes(make_host, path, text):
    host = make_host(version="v2.7.2", kubernetes="1.36.7")
    broken(host)
    host.write(path, text)
    before = host.read(CONFIG)
    assert run_cli(host, "resume", "--boot") == 0
    assert host.read(CONFIG) == before
    assert host.read(INSTANCE) == 'containerRuntimeEndpoint: ""\n'
    assert restarts(host) == [] and cri_logs(host) == []


@pytest.mark.parametrize("text", [
    '# KUBELET_KUBEADM_ARGS="--container-runtime-endpoint=unix:///run/crio/crio.sock"\n'
    'KUBELET_KUBEADM_ARGS="--node-ip=198.51.100.7"\n',
    'KUBELET_KUBEADM_ARGS="--container-runtime-endpoint= --node-ip=198.51.100.7"\n',
    'KUBELET_KUBEADM_ARGS="--container-runtime-endpoint=\'\'"\n',
], ids=["commented-out", "empty", "empty-quoted"])
def test_a_flag_without_a_value_does_not_count(make_host, text):
    host = make_host(version="v2.7.2", kubernetes="1.36.7")
    broken(host)
    host.write(FLAGS, text)
    run_cli(host, "resume", "--boot")
    assert config_doc(host)["containerRuntimeEndpoint"] == CRIO
    assert len(restarts(host)) == 1
    assert host.read(FLAGS) == text, "the flags file is not kubelet config"


def test_without_crio_s_socket_nothing_changes(make_host):
    host = make_host(version="v2.7.2", kubernetes="1.36.7")
    broken(host)
    remove(host, SOCKET)
    before = host.read(CONFIG)
    assert run_cli(host, "resume", "--boot") == 0
    assert host.read(CONFIG) == before
    assert host.read(INSTANCE) == 'containerRuntimeEndpoint: ""\n'
    assert restarts(host) == []
    assert cri_logs(host) == [
        "WARNING: kubelet CRI endpoint not repaired: /var/lib/kubelet/config.yaml "
        "has no containerRuntimeEndpoint, and CRI-O's socket /run/crio/crio.sock "
        "is missing"]


def test_crio_s_socket_under_var_run_counts(make_host):
    # /var/run is a link to /run on the node; the fake root has no link
    host = make_host(version="v2.7.2", kubernetes="1.36.7")
    broken(host)
    remove(host, SOCKET)
    host.write("/var/run/crio/crio.sock", "")
    run_cli(host, "resume", "--boot")
    assert config_doc(host)["containerRuntimeEndpoint"] == CRIO


def test_a_failed_restart_is_a_warning_and_the_resume_goes_on(make_host):
    host = make_host(version="v2.7.2", kubernetes="1.36.7")
    ku.save_state(host, {"phase": "DONE", "current": "v2.7.2", "pending": [],
                         "hop": None, "hold": None, "mode": "manual", "history": []})
    broken(host)
    host.kubelet_restart_rc = 1
    assert run_cli(host, "resume", "--boot") == 0
    assert config_doc(host)["containerRuntimeEndpoint"] == CRIO, \
        "kubelet takes it at its next start"
    assert host.read(INSTANCE) == INSTANCE_LINE
    line, = cri_logs(host)
    assert line.startswith("WARNING: kubelet CRI endpoint repaired: ")
    assert line.endswith(", but `systemctl restart kubelet` failed (rc 1): "
                         "Job for kubelet.service failed")


def test_a_config_yaml_that_is_no_mapping_is_a_warning(make_host):
    host = make_host(version="v2.7.2", kubernetes="1.36.7")
    host.write(CONFIG, "- not a kubelet config\n")
    assert run_cli(host, "resume", "--boot") == 0
    assert host.read(CONFIG) == "- not a kubelet config\n"
    assert restarts(host) == []
    assert cri_logs(host) == ["WARNING: kubelet CRI endpoint not repaired: "
                              "/var/lib/kubelet/config.yaml is not a YAML mapping"]


def test_a_line_that_cannot_be_set_in_place_changes_nothing(make_host):
    # the empty value on the line after its key: replacing the key's line
    # would leave it behind
    host = make_host(version="v2.7.2", kubernetes="1.36.7")
    text = 'kind: KubeletConfiguration\ncontainerRuntimeEndpoint:\n  ""\n'
    host.write(CONFIG, text)
    assert run_cli(host, "resume", "--boot") == 0
    assert host.read(CONFIG) == text
    assert restarts(host) == [] and backups(host, CONFIG) == []
    assert cri_logs(host) == ["WARNING: kubelet CRI endpoint not repaired: "
                              "cannot set containerRuntimeEndpoint in place"]


def test_an_instance_config_kubeadm_did_not_write_is_replaced_whole(make_host):
    # only kubeadm writes it, one line: anything else there is rewritten,
    # with its backup, once config.yaml could be set
    host = make_host(version="v2.7.2", kubernetes="1.36.7")
    broken(host, instance='containerRuntimeEndpoint:\n  ""\n')
    run_cli(host, "resume", "--boot")
    assert host.read(INSTANCE) == INSTANCE_LINE
    assert host.read(INSTANCE + ku.CRI_BACKUP_SUFFIX + STAMP) == \
        'containerRuntimeEndpoint:\n  ""\n'
    assert len(restarts(host)) == 1


def test_no_kubelet_config_no_heal(make_host):
    host = make_host(version="v2.7.2", kubernetes="1.36.7")
    remove(host, CONFIG)
    remove(host, INSTANCE)
    assert run_cli(host, "resume", "--boot") == 0
    assert not host.exists(CONFIG) and not host.exists(INSTANCE)
    assert restarts(host) == [] and cri_logs(host) == []


def test_a_second_boot_changes_nothing(make_host):
    host = make_host(version="v2.7.2", kubernetes="1.36.7")
    broken(host)
    run_cli(host, "resume", "--boot")
    config, instance = host.read(CONFIG), host.read(INSTANCE)
    host.clock = host.clock.replace(hour=4)
    host.logs.clear()

    assert run_cli(host, "resume", "--boot") == 0
    assert host.read(CONFIG) == config and host.read(INSTANCE) == instance
    assert len(restarts(host)) == 1, "no second restart"
    assert len(backups(host, CONFIG)) == 1 and len(backups(host, INSTANCE)) == 1
    assert cri_logs(host) == []


def test_the_heal_runs_with_no_plan_and_with_a_hold(make_host):
    host = make_host(version="v2.7.2", kubernetes="1.36.7")
    broken(host)
    assert run_cli(host, "resume", "--boot") == 0   # no state at all
    assert len(restarts(host)) == 1

    broken(host)
    ku.save_state(host, {"phase": "REBOOT", "current": "v2.7.1", "pending": [],
                         "hop": {"from": "v2.7.1", "to": "v2.7.2"},
                         "hold": {"reason": "by hand"}, "mode": "manual",
                         "history": []})
    assert run_cli(host, "resume", "--boot") == 0
    assert len(restarts(host)) == 2
    assert "on hold: by hand" in host.logs


def test_a_resume_by_hand_does_not_heal(make_host):
    # mid-hop, before the reboot, a restart would meet the old kubelet with
    # the new config: only the boot heals
    host = make_host(version="v2.7.2", kubernetes="1.36.7")
    broken(host)
    before = host.read(CONFIG)
    assert run_cli(host, "resume") == 0
    assert host.read(CONFIG) == before and restarts(host) == []


def test_the_resume_unit_runs_at_boot_even_while_kubelet_fails():
    with open(os.path.join(REPO, "bootc", "systemd", "k4all-upgrade-resume.service"),
              encoding="utf-8") as fh:
        unit = fh.read()
    assert "ExecStart=/usr/local/bin/k4all-upgrade resume --boot" in unit
    after = re.search(r"^After=(.*)$", unit, re.M).group(1).split()
    assert "kubelet.service" in after and "crio.service" in after
    assert not re.search(r"^(Requires|BindsTo|Requisite)=.*kubelet", unit, re.M), \
        "ordering only: a failing kubelet must not keep the heal from running"


# --- the hop into v2.7.2: the old tool's kubeadm, the new tool's heal -----------
def kubeadm_136(host):
    """kubeadm 1.36's kubelet-config phase in the fake kubeadm: a missing
    instance-config.yaml is made from --container-runtime-endpoint in
    kubeadm-flags.env (the flag then leaves that file), "" when it names
    none; then the file is patched into config.yaml. Returns what
    instance-config.yaml held (None: no file) when each kubeadm upgrade
    started."""
    original, seen = host._kubeadm, []

    def run(cmd, args):
        if args[:2] in (["upgrade", "apply"], ["upgrade", "node"]):
            seen.append(host.read(INSTANCE) if host.exists(INSTANCE) else None)
            if not host.exists(INSTANCE):
                if not host.exists(FLAGS):
                    return Proc(returncode=1, stderr="error reading kubeadm flags file")
                match = re.match(r'KUBELET_KUBEADM_ARGS="(.*)"$', host.read(FLAGS).strip())
                endpoint, rest = "", []
                for arg in (match.group(1).split() if match else []):
                    if arg.startswith("--container-runtime-endpoint="):
                        endpoint = arg.split("=", 1)[1]
                    else:
                        rest.append(arg)
                if endpoint:
                    host.write(FLAGS, 'KUBELET_KUBEADM_ARGS="%s"\n' % " ".join(rest))
                host.write(INSTANCE, "containerRuntimeEndpoint: %s\n" % json.dumps(endpoint))
            doc = yaml.safe_load(host.read(CONFIG)) or {}
            doc.update(yaml.safe_load(host.read(INSTANCE)) or {})
            host.write(CONFIG, yaml.safe_dump(doc))
        return original(cmd, args)
    host._kubeadm = run
    return seen


def kubelet_needs_an_endpoint(host):
    """kubelet reads its endpoint when it starts (the boot, a restart): with
    none it dials containerd's socket and fails in a loop, and on a single
    node the API server, a static pod, is down with it."""
    def endpoint():
        return ku.kubelet_flag_cri_endpoint(host)[0] or ku.cri_endpoint_in(host, CONFIG)
    running = {"endpoint": endpoint()}
    reboot_now, dispatch = host.reboot_now, host._dispatch

    def rebooting():
        reboot_now()
        running["endpoint"] = endpoint()

    def dispatching(argv, input_text):
        if argv[:2] in (["systemctl", "restart"], ["systemctl", "start"]) \
                and argv[2] == "kubelet":
            proc = dispatch(argv, input_text)
            if proc.returncode == 0:
                running["endpoint"] = endpoint()
            return proc
        down = not running["endpoint"]
        if down and argv[:3] == ["systemctl", "is-active", "kubelet"]:
            return Proc("activating\n")
        if down and argv[0] == "kubectl":
            return Proc(returncode=1, stderr="The connection to the server "
                        "198.51.100.10:6443 was refused")
        return dispatch(argv, input_text)
    host.reboot_now, host._dispatch = rebooting, dispatching


def restored_from_1x(make_host, role="bootstrap", nodes=1):
    """A v2.7.1 node restored from 1.x: no instance-config.yaml, and its
    kubeadm-flags.env names no CRI endpoint; kubelet runs on CRI-O through
    config.yaml."""
    host = make_host(version="v2.7.1", kubernetes="1.36.6", role=role, nodes=nodes)
    write_graph(host, STREAM_27)
    host.write(CONFIG, kubelet_config("containerRuntimeEndpoint: %s\n" % CRIO))
    remove(host, INSTANCE)
    host.write(FLAGS, 'KUBELET_KUBEADM_ARGS="--pod-infra-container-image='
               'registry.k8s.io/pause:3.10.1"\n')
    return host


@pytest.fixture
def old_tool_before_the_reboot(monkeypatch):
    """The tool of v2.7.0 and v2.7.1 runs the hop up to its reboot: it does
    not write instance-config.yaml before kubeadm. Call the result to get
    the new image's tool back, after the reboot."""
    monkeypatch.setattr(ku, "instance_config_before_kubeadm", lambda host: False)
    return monkeypatch.undo


def test_the_hop_into_v2_7_2_heals_the_endpoint_before_its_post_boot_checks(
        make_host, old_tool_before_the_reboot):
    host = restored_from_1x(make_host)
    seen = kubeadm_136(host)
    kubelet_needs_an_endpoint(host)

    assert run_cli(host, "run", "--to", "v2.7.2", "--yes") == 0
    assert seen == [None]
    assert host.read(INSTANCE) == 'containerRuntimeEndpoint: ""\n'
    assert config_doc(host)["containerRuntimeEndpoint"] == "", \
        "what the old tool's kubeadm left (#185)"
    assert ku.load_state(host)["phase"] == "REBOOT"

    old_tool_before_the_reboot()
    booted = len(host.calls)
    assert run_cli(host, "resume", "--boot") == 0
    after_boot = host.calls[booted:]
    restart = after_boot.index(["systemctl", "restart", "kubelet"])
    first_check = next(i for i, c in enumerate(after_boot)
                       if c[:2] in (["bootc", "status"], ["systemctl", "is-active"])
                       or c[0] == "kubectl")
    assert restart < first_check, \
        "the heal runs before the post-boot checks wait for kubelet"
    assert config_doc(host)["containerRuntimeEndpoint"] == CRIO
    assert host.read(INSTANCE) == INSTANCE_LINE
    st = ku.load_state(host)
    assert st["phase"] == "DONE" and st["current"] == "v2.7.2"
    assert not st.get("hold") and not st.get("rollbacks"), "no rollback"
    assert any(m.startswith("kubelet CRI endpoint repaired: ") for m in host.logs)


def test_without_the_heal_the_same_hop_rolls_back(make_host, monkeypatch,
                                                  old_tool_before_the_reboot):
    # what the published v2.7.2 tool did: the reason for the heal
    host = restored_from_1x(make_host)
    kubeadm_136(host)
    kubelet_needs_an_endpoint(host)
    run_cli(host, "run", "--to", "v2.7.2", "--yes")
    monkeypatch.setattr(ku, "heal_kubelet_cri_endpoint", lambda host: False)
    run_cli(host, "resume", "--boot")
    st = ku.load_state(host)
    assert st["phase"] == "ROLLBACK_REBOOT" and st["rollbacks"] == 1
    assert "kubelet is activating" in st["rollbackReason"]


# --- before kubeadm: the hops that start from v2.7.2 ----------------------------
def test_a_missing_instance_config_is_written_before_kubeadm_upgrade_apply(make_host):
    host = restored_from_1x(make_host)
    seen = kubeadm_136(host)
    kubelet_needs_an_endpoint(host)

    assert run_cli(host, "run", "--to", "v2.7.2", "--yes") == 0
    assert seen == [INSTANCE_LINE], "written before kubeadm ran"
    assert config_doc(host)["containerRuntimeEndpoint"] == CRIO, \
        "kubeadm carried it into config.yaml"
    assert ("kubelet CRI endpoint: wrote /var/lib/kubelet/instance-config.yaml "
            "with unix:///var/run/crio/crio.sock before kubeadm (it was missing)"
            ) in host.logs
    write = host.logs.index("kubelet CRI endpoint: wrote /var/lib/kubelet/"
                            "instance-config.yaml with unix:///var/run/crio/"
                            "crio.sock before kubeadm (it was missing)")
    assert write < host.logs.index("kubeadm upgrade apply v1.36.7")

    assert run_cli(host, "resume", "--boot") == 0
    assert restarts(host) == [], "nothing to heal after the reboot"
    assert ku.load_state(host)["current"] == "v2.7.2"


def test_a_worker_s_kubeadm_upgrade_node_gets_it_too(make_host):
    host = restored_from_1x(make_host, role="worker", nodes=3)
    host.apiserver = "1.36.7"       # the control planes went first
    host.unschedulable = True       # drained from a control plane
    seen = kubeadm_136(host)
    assert run_cli(host, "run", "--to", "v2.7.2", "--yes") == 0
    assert seen == [INSTANCE_LINE]
    assert config_doc(host)["containerRuntimeEndpoint"] == CRIO


def test_the_endpoint_kubelet_runs_with_is_kept(make_host):
    host = restored_from_1x(make_host)
    host.write(CONFIG, kubelet_config("containerRuntimeEndpoint: unix:///run/crio/crio.sock\n"))
    assert ku.instance_config_before_kubeadm(host) is True
    assert host.read(INSTANCE) == 'containerRuntimeEndpoint: "unix:///run/crio/crio.sock"\n'


def test_a_present_instance_config_is_untouched(make_host):
    host = restored_from_1x(make_host)
    host.write(INSTANCE, 'containerRuntimeEndpoint: "unix:///run/crio/crio.sock"\n')
    seen = kubeadm_136(host)
    run_cli(host, "run", "--to", "v2.7.2", "--yes")
    assert seen == ['containerRuntimeEndpoint: "unix:///run/crio/crio.sock"\n']
    assert backups(host, INSTANCE) == []
    assert cri_logs(host) == []


def test_an_empty_instance_config_is_written_with_a_backup(make_host):
    # left by an earlier hop's kubeadm: a rollback puts back config.yaml and
    # kubeadm-flags.env, not instance-config.yaml
    host = restored_from_1x(make_host)
    host.write(INSTANCE, 'containerRuntimeEndpoint: ""\n')
    seen = kubeadm_136(host)
    run_cli(host, "run", "--to", "v2.7.2", "--yes")
    assert seen == [INSTANCE_LINE]
    assert backups(host, INSTANCE) == ["instance-config.yaml.before-cri-fix-" + STAMP]
    assert ("kubelet CRI endpoint: wrote /var/lib/kubelet/instance-config.yaml "
            "with unix:///var/run/crio/crio.sock before kubeadm (its "
            "containerRuntimeEndpoint was empty; backup: /var/lib/kubelet/"
            "instance-config.yaml.before-cri-fix-%s)" % STAMP) in host.logs


def test_a_flag_in_kubeadm_flags_env_is_left_to_kubeadm(make_host):
    host = restored_from_1x(make_host)
    host.write(FLAGS, 'KUBELET_KUBEADM_ARGS="--container-runtime-endpoint='
               'unix:///var/run/crio/crio.sock --pod-infra-container-image='
               'registry.k8s.io/pause:3.10.1"\n')
    seen = kubeadm_136(host)
    run_cli(host, "run", "--to", "v2.7.2", "--yes")
    assert seen == [None], "kubeadm moves the flag into the file itself"
    assert host.read(INSTANCE) == INSTANCE_LINE
    assert "container-runtime-endpoint" not in host.read(FLAGS)
    assert cri_logs(host) == []


def test_without_flags_file_it_is_written_and_kubeadm_does_not_fail(make_host):
    host = restored_from_1x(make_host)
    remove(host, FLAGS)
    seen = kubeadm_136(host)
    assert run_cli(host, "run", "--to", "v2.7.2", "--yes") == 0
    assert seen == [INSTANCE_LINE]


def test_no_endpoint_and_no_crio_socket_is_a_warning_and_the_hop_goes_on(make_host):
    host = restored_from_1x(make_host)
    host.write(CONFIG, kubelet_config(""))
    remove(host, SOCKET)
    seen = kubeadm_136(host)
    assert run_cli(host, "run", "--to", "v2.7.2", "--yes") == 0
    assert seen == [None]
    assert ("WARNING: kubelet CRI endpoint: /var/lib/kubelet/instance-config.yaml "
            "not written before kubeadm (it was missing): kubelet has no "
            "endpoint, and CRI-O's socket /run/crio/crio.sock is missing"
            ) in host.logs


def test_a_hop_that_keeps_kubernetes_writes_nothing(make_host):
    host = make_host(version="v2.7.0", kubernetes="1.36.6")
    write_graph(host, STREAM_27[:2])
    remove(host, INSTANCE)
    run_cli(host, "run", "--to", "v2.7.1", "--yes")
    assert not host.exists(INSTANCE), "no kubeadm, nothing to write"
    assert "Kubernetes stays at 1.36.6" in host.logs
