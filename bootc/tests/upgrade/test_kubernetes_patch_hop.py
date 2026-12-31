"""A k4all patch that changes the Kubernetes patch (k4all#132).

v2.7.2 moves Kubernetes 1.36.6 -> 1.36.7: the first k4all patch whose hop
runs kubeadm before its reboot. Every check compares the full version
(k8s_key), so the patch hop runs the same steps as the minor hops that
changed Kubernetes (v2.3.0: 1.35.6 -> 1.35.10, test_driver.py):
- the bootstrap node runs `kubeadm upgrade apply v1.36.7` with the staged
  image's kubeadm; the other control planes and the workers run
  `kubeadm upgrade node`;
- a worker waits (NotYet) until the apiserver runs 1.36.7, a control plane
  until the cluster does;
- POST_BOOT checks the kubelet's full version;
- no version hook runs: they are per Kubernetes minor.
"""

import os

import pytest
import yaml

from conftest import OWN_API, REPO, ku, release, run_cli, write_graph

STREAM_27 = [
    release("v2.7.0", "minor", "v2.6.0", "1.36.6", "1.36", 45),
    release("v2.7.1", "patch", "v2.7.0", "1.36.6", "1.36", 45),
    release("v2.7.2", "patch", "v2.7.0", "1.36.7", "1.36", 45),
]

TARGET, CORDONED = ku.ANNOTATION_TARGET, ku.ANNOTATION_CORDONED


def state(host):
    return ku.load_state(host)


def commands(host, prefix):
    return [c for c in host.calls if c[:len(prefix)] == prefix]


def index_of(host, predicate):
    for i, call in enumerate(host.calls):
        if predicate(call):
            return i
    raise AssertionError("command not run")


def kubeadm_calls(host, verb):
    return [c for c in host.calls if c[1:3] == ["upgrade", verb]]


def reboot_at(host):
    return index_of(host, lambda c: c[:3] == ["bootc", "upgrade", "--from-downloaded"])


def finish(host, limit=10):
    for _ in range(limit):
        st = state(host)
        if not st or st["phase"] == "DONE" or st.get("hold"):
            return st
        run_cli(host, "resume")
    raise AssertionError("upgrade did not settle")


def on_271(make_host, role="bootstrap", nodes=1, mode=None, version="v2.7.1"):
    host = make_host(version=version, kubernetes="1.36.6", role=role, nodes=nodes)
    write_graph(host, STREAM_27)
    if mode:
        host.write(ku.CONFIG_FILE, "mode: %s\n" % mode)
    return host


@pytest.fixture
def no_hooks(monkeypatch):
    """Every version hook, recorded instead of run."""
    ran = []
    monkeypatch.setattr(ku, "HOOKS_BEFORE_MINOR", {
        minor: [lambda upgrader, role, minor=minor: ran.append(minor)]
        for minor in ku.HOOKS_BEFORE_MINOR})
    return ran


# --- the graph ----------------------------------------------------------------
def test_a_kubernetes_patch_inside_a_k4all_patch_is_a_valid_step():
    releases = ku.load_graph(STREAM_27)
    assert ku.validate_graph(releases) == []
    assert ku._validate_step(releases[1], releases[2]) == []
    assert [r.version for r in ku.plan_path(releases, "v2.7.0")] == ["v2.7.2"], \
        "v2.7.0 hops straight to the latest patch"


def test_a_patch_that_changes_the_kubernetes_minor_is_still_refused():
    releases = ku.load_graph(STREAM_27[:2] + [
        release("v2.7.2", "patch", "v2.7.0", "1.37.1", "1.36", 45)])
    assert any("a patch cannot change Kubernetes minor" in e
               for e in ku.validate_graph(releases))


def test_the_repo_graph_moves_v2_7_2_to_kubernetes_1_36_7():
    with open(os.path.join(REPO, "bootc", "upgrade", "releases.yaml"),
              encoding="utf-8") as fh:
        releases = ku.load_graph(yaml.safe_load(fh))
    by_version = {r.version: r for r in releases}
    prev, rel = by_version["v2.7.1"], by_version["v2.7.2"]
    assert rel.kind == "patch" and rel.kubernetes == "1.36.7"
    assert prev.kubernetes == "1.36.6"
    assert ku._validate_step(prev, rel) == []


# --- the bootstrap node: kubeadm upgrade apply ---------------------------------
@pytest.mark.parametrize("start", ["v2.7.0", "v2.7.1"])
def test_the_bootstrap_runs_kubeadm_upgrade_apply_before_its_reboot(
        make_host, no_hooks, start):
    host = on_271(make_host, version=start)

    assert run_cli(host, "run", "--to", "v2.7.2", "--yes") == 0
    apply, = kubeadm_calls(host, "apply")
    assert apply[0].endswith("/var/lib/k4all/upgrade/bin/kubeadm-1.36.7"), \
        "kubeadm comes from the staged image"
    assert apply[3:] == ["v1.36.7", "--yes", "--config",
                         host.path(ku.KUBEADM_UPGRADE_CONFIG)]
    assert host.calls.index(apply) < reboot_at(host)
    assert host.apiserver == "1.36.7", "before the reboot"
    # no image cache in the staged deployment here: kubeadm pulls them
    assert commands(host, [apply[0], "config", "images", "pull",
                           "--kubernetes-version", "v1.36.7"])
    assert no_hooks == [], "the version hooks are per minor"
    assert host.operator_scale_history == [0], \
        "a hop by hand pauses an operator older than the pause gate"

    st = finish(host)
    assert st["current"] == "v2.7.2" and not st.get("hold")
    assert host.booted["kubernetes"] == "1.36.7"
    assert host.operator_scale_history == [0, 1]
    logs = os.listdir(host.path(ku.STATE_DIR + "/logs"))
    assert any(name.startswith("kubeadm-") for name in logs), \
        "the kubeadm output is kept"


# --- a hop resumed after kubeadm (k4all#167) -------------------------------------
OLD_PROXY = "registry.k8s.io/kube-proxy:v1.36.6"
# `kubectl version` in apiserverReadyTimeoutMinutes, the first look included
LOOKS = 5 * 60 // ku.READY_POLL_SECONDS + 1


def apply_fails_after_the_control_plane(host):
    """kubeadm upgrade apply that times out in its addon/coredns phase:
    the control plane and kubeadm-config are at the target already,
    kube-proxy is not (the VM round, a slow disk)."""
    original = host._kubeadm

    def timing_out(cmd, args):
        if args[:2] == ["upgrade", "apply"]:
            proxy = host.kube_proxy
            original(cmd, args)
            host.kube_proxy = proxy
            from conftest import Proc
            return Proc(returncode=1, stderr="[upgrade/addon] error execution "
                        "phase addon/coredns: context deadline exceeded")
        return original(cmd, args)
    host._kubeadm = timing_out

    def heal():
        host._kubeadm = original
    return heal


def api_away_after_the_first_apply(host):
    """The API server of this node does not answer in the 5 minutes after
    the first kubeadm upgrade apply, which exited 0: a HOLD in PRE_REBOOT.
    It is back for the next look."""
    host.own_api_first = [None] * LOOKS


def test_a_resume_after_a_failed_apply_runs_it_again(make_host):
    host = on_271(make_host)
    heal = apply_fails_after_the_control_plane(host)
    assert run_cli(host, "run", "--to", "v2.7.2", "--yes") == 1
    st = state(host)
    assert st["phase"] == "PRE_REBOOT" and st["hold"]
    assert len(kubeadm_calls(host, "apply")) == 2, "the tool's own retry"
    assert host.cluster_config["kubernetesVersion"] == "v1.36.7"
    assert host.kube_proxy == OLD_PROXY
    assert "kubeadmApplied" not in st["hop"], "kubeadm never exited 0"

    heal()
    run_cli(host, "clear-hold")
    assert run_cli(host, "resume") == 0
    assert len(kubeadm_calls(host, "apply")) == 3, \
        "kubeadm-config at 1.36.7 alone does not skip the apply"
    assert "control plane already at 1.36.7" not in host.logs
    assert ("kubeadm-config names 1.36.7, but nobody says that a kubeadm "
            "upgrade apply went through: it runs again") in host.logs
    assert host.kube_proxy == "registry.k8s.io/kube-proxy:v1.36.7"
    st = state(host)
    assert st["phase"] == "REBOOT" and st["hop"]["kubeadmApplied"] == "1.36.7"
    assert finish(host)["current"] == "v2.7.2"


def test_a_resume_after_a_finished_apply_skips_it(make_host):
    host = on_271(make_host)
    api_away_after_the_first_apply(host)
    assert run_cli(host, "run", "--to", "v2.7.2", "--yes") == 1
    st = state(host)
    assert st["phase"] == "PRE_REBOOT" and st["hold"]
    assert st["hop"]["kubeadmApplied"] == "1.36.7", \
        "saved before the version check"

    run_cli(host, "clear-hold")
    assert run_cli(host, "resume") == 0
    assert len(kubeadm_calls(host, "apply")) == 1
    assert "control plane already at 1.36.7" in host.logs
    assert state(host)["phase"] == "REBOOT"
    assert finish(host)["current"] == "v2.7.2"


def test_a_kube_proxy_behind_the_target_is_not_treated_as_done(make_host):
    host = on_271(make_host)
    api_away_after_the_first_apply(host)
    assert run_cli(host, "run", "--to", "v2.7.2", "--yes") == 1
    assert state(host)["hop"]["kubeadmApplied"] == "1.36.7"
    host.kube_proxy = OLD_PROXY

    run_cli(host, "clear-hold")
    assert run_cli(host, "resume") == 0
    assert len(kubeadm_calls(host, "apply")) == 2
    assert ("kube-proxy runs 1.36.6, the control plane 1.36.7: kubeadm "
            "upgrade apply runs again") in host.logs
    assert host.kube_proxy == "registry.k8s.io/kube-proxy:v1.36.7"
    assert state(host)["phase"] == "REBOOT"


def test_without_kube_proxy_the_finished_apply_decides(make_host):
    # Cilium's kube-proxy replacement: kubeadm installed no kube-proxy
    host = on_271(make_host)
    host.kube_proxy = None
    api_away_after_the_first_apply(host)
    assert run_cli(host, "run", "--to", "v2.7.2", "--yes") == 1
    run_cli(host, "clear-hold")
    assert run_cli(host, "resume") == 0
    assert len(kubeadm_calls(host, "apply")) == 1
    assert "control plane already at 1.36.7" in host.logs
    assert host.kube_proxy is None


def test_kubeadm_config_at_1_36_7_alone_does_not_skip_the_apply(make_host):
    # a new plan on a cluster where an earlier apply stopped part-way
    host = on_271(make_host)
    host.cluster_config["kubernetesVersion"] = "v1.36.7"
    host.apiserver = host.cluster_version = "1.36.7"
    assert run_cli(host, "run", "--to", "v2.7.2", "--yes") == 0
    apply, = kubeadm_calls(host, "apply")
    assert apply[3] == "v1.36.7"
    assert host.kube_proxy == "registry.k8s.io/kube-proxy:v1.36.7"
    assert "control plane already at 1.36.7" not in host.logs


def test_a_control_plane_ahead_of_the_hop_is_left_alone(make_host):
    # kubeadm refuses an apply that goes down
    host = on_271(make_host)
    host.cluster_config["kubernetesVersion"] = "v1.36.8"
    host.apiserver = host.cluster_version = "1.36.8"
    host.static_pods("1.36.8")
    assert run_cli(host, "run", "--to", "v2.7.2", "--yes") == 0
    assert not kubeadm_calls(host, "apply") and not kubeadm_calls(host, "node")
    assert "control plane already at 1.36.8" in host.logs


def test_an_old_control_plane_follows_a_cluster_that_is_ahead_of_the_hop(make_host):
    # another one took it there; this one has the old static pods
    host = on_271(make_host)
    host.cluster_config["kubernetesVersion"] = "v1.36.8"
    assert run_cli(host, "run", "--to", "v2.7.2", "--yes") == 0
    assert not kubeadm_calls(host, "apply")
    assert len(kubeadm_calls(host, "node")) == 1
    assert ku.own_control_plane_version(host) == "1.36.8"


@pytest.mark.parametrize("image, version", [
    ("registry.k8s.io/kube-proxy:v1.36.7", "1.36.7"),
    ("registry.k8s.io/kube-proxy:v1.36.6@sha256:" + "0" * 64, "1.36.6"),
    ("registry.example:5000/k8s/kube-proxy:v1.36.7", "1.36.7"),
    ("registry.example:5000/k8s/kube-proxy", None),
    ("registry.k8s.io/kube-proxy@sha256:" + "0" * 64, None),
    ("example/kube-proxy:latest", None),
    ("", None),
])
def test_the_kube_proxy_version_comes_from_its_image_tag(image, version):
    assert ku.image_tag_version(image) == version


# --- which API server is asked after kubeadm (k4all#535) -----------------------------
OWN = "the apiserver of this node (https://127.0.0.1:6443)"


def asked_for_its_version(host):
    """The kubectl arguments of each `kubectl version`, in order."""
    return [c[6:] for c in host.calls if c[0] == "kubectl" and c[3] == "version"]


def test_another_control_plane_at_the_api_address_does_not_stop_the_first_one(
        make_host):
    # kube-vip moved the address while kubeadm restarted this control plane
    host = on_271(make_host, nodes=3)
    host.address_elsewhere = "1.36.6"
    assert run_cli(host, "run", "--to", "v2.7.2", "--yes") == 0
    assert state(host)["phase"] == "REBOOT"
    assert asked_for_its_version(host) == [[
        "--request-timeout=20s", OWN_API, "--tls-server-name=kubernetes"]]
    assert finish(host)["current"] == "v2.7.2"


def test_an_api_server_that_comes_back_late_is_waited_for(make_host):
    host = on_271(make_host, nodes=3)
    host.address_elsewhere = "1.36.6"
    host.own_api_first = [None, None, "1.36.6"]
    assert run_cli(host, "run", "--to", "v2.7.2", "--yes") == 0
    assert state(host)["phase"] == "REBOOT"
    assert host.sleeps.count(ku.READY_POLL_SECONDS) == 3
    assert [line for line in host.logs if line.startswith(OWN)] == [
        OWN + " does not answer after kubeadm upgrade apply v1.36.7: The connection "
        "to the server 127.0.0.1:6443 was refused; waiting up to 5 minutes",
        OWN + " reports 1.36.6 after kubeadm upgrade apply v1.36.7; waiting up to "
        "5 minutes"]
    assert len(kubeadm_calls(host, "apply")) == 1


@pytest.mark.parametrize("answer, says", [
    (None, "does not answer after kubeadm upgrade apply v1.36.7: The connection to "
           "the server 127.0.0.1:6443 was refused"),
    ("1.36.6", "reports 1.36.6 after kubeadm upgrade apply v1.36.7"),
    ("", "does not say its version after kubeadm upgrade apply v1.36.7"),
])
def test_an_api_server_that_never_gets_there_is_a_hold_that_names_it(
        make_host, answer, says):
    # what the address of the cluster answers makes it no better
    host = on_271(make_host, nodes=3)
    host.address_elsewhere = "1.36.7"
    host.own_api_first = [answer] * LOOKS * 2
    began = host.clock
    assert run_cli(host, "run", "--to", "v2.7.2", "--yes") == 1
    st = state(host)
    assert st["phase"] == "PRE_REBOOT"
    assert st["hold"]["reason"] == "%s %s (still after 5 minutes)" % (OWN, says)
    assert (host.clock - began).total_seconds() == 5 * 60
    assert not commands(host, ["bootc", "upgrade"])

    # clear-hold and resume ask the same server again, without a second kubeadm
    run_cli(host, "clear-hold")
    assert run_cli(host, "resume") == 1
    assert state(host)["hold"]["reason"] == st["hold"]["reason"]
    host.address_elsewhere = "1.36.6"       # still at another control plane
    run_cli(host, "clear-hold")
    assert run_cli(host, "resume") == 0
    assert len(kubeadm_calls(host, "apply")) == 1
    assert {tuple(asked[1:]) for asked in asked_for_its_version(host)} == {
        (OWN_API, "--tls-server-name=kubernetes")}
    assert finish(host)["current"] == "v2.7.2"


def test_what_is_about_the_cluster_still_goes_to_its_address(make_host):
    # kubeadm-config and kube-proxy are the same at every API server
    host = on_271(make_host, nodes=3)
    api_away_after_the_first_apply(host)
    assert run_cli(host, "run", "--to", "v2.7.2", "--yes") == 1
    run_cli(host, "clear-hold")
    assert run_cli(host, "resume") == 0
    own = [c[3:5] for c in host.calls if c[0] == "kubectl" and OWN_API in c]
    assert own and {tuple(c) for c in own} == {("version", "-o")}
    assert commands(host, ["kubectl", "--kubeconfig",
                           host.path(ku.ADMIN_KUBECONFIG), "-n", "kube-system",
                           "get", "configmap", "kubeadm-config"])


@pytest.mark.parametrize("annotation, bound, server", [
    ("192.0.2.11:6443", None, "https://127.0.0.1:6443"),
    ("192.0.2.11:8443", "0.0.0.0", "https://127.0.0.1:8443"),
    ("192.0.2.11:6443", "::", "https://127.0.0.1:6443"),
    ("[2001:db8::11]:6443", None, "https://[::1]:6443"),
    # an API server that listens on one address does not answer on loopback
    ("192.0.2.11:6443", "192.0.2.11", "https://192.0.2.11:6443"),
    ("[2001:db8::11]:6443", "2001:db8::11", "https://[2001:db8::11]:6443"),
    ("192.0.2.11:none", None, None),
    (None, None, None),
])
def test_where_the_own_api_server_answers_comes_from_its_static_pod(
        make_host, annotation, bound, server):
    host = make_host()
    host.write(ku.APISERVER_MANIFEST, yaml.safe_dump({
        "metadata": {"annotations": {ku.APISERVER_ENDPOINT_ANNOTATION: annotation}
                     if annotation else {}},
        "spec": {"containers": [{"command": ["kube-apiserver"] + (
            ["--bind-address=" + bound] if bound else [])}]}}))
    assert ku.own_api_server(host) == server


@pytest.mark.parametrize("text", [None, "", "metadata: [\n"])
def test_a_static_pod_that_names_no_address_leaves_the_one_in_admin_conf(
        make_host, text):
    host = on_271(make_host)
    if text is None:
        os.unlink(host.path(ku.APISERVER_MANIFEST))
    else:
        host.write(ku.APISERVER_MANIFEST, text)
    host.static_pods = lambda version: None     # and kubeadm leaves it like that
    host.address_elsewhere = "1.36.6"
    assert run_cli(host, "run", "--to", "v2.7.2", "--yes") == 1
    assert asked_for_its_version(host)[0] == ["--request-timeout=20s"]
    assert state(host)["hold"]["reason"] == (
        "the apiserver at the address in /etc/kubernetes/admin.conf reports 1.36.6 "
        "after kubeadm upgrade apply v1.36.7 (still after 5 minutes)")


# --- more time for etcd (k4all#544) ----------------------------------------------------
def config_seen_by_kubeadm(host):
    """What the file of --config says at each `kubeadm upgrade`, in order."""
    seen, original = [], host._kubeadm

    def reading(cmd, args):
        if args[0] == "upgrade":
            with open(args[args.index("--config") + 1], encoding="utf-8") as fh:
                seen.append(yaml.safe_load(fh))
        return original(cmd, args)
    host._kubeadm = reading
    return seen


# All of it: each other field would change what kubeadm does without a file.
MORE_TIME = {"apiVersion": "kubeadm.k8s.io/v1beta4", "kind": "UpgradeConfiguration",
             "timeouts": {"etcdAPICall": "10m0s"}}


@pytest.mark.parametrize("role", ["bootstrap", "control", "worker"])
def test_kubeadm_waits_longer_for_etcd_and_nothing_else_changes(make_host, role):
    host = {"bootstrap": lambda: on_271(make_host),
            "control": lambda: control_plane(make_host, bootstrap_done=True),
            "worker": lambda: worker(make_host, "1.36.7")}[role]()
    seen = config_seen_by_kubeadm(host)
    assert run_cli(host, "run", "--to", "v2.7.2", "--yes") == 0
    assert seen == [MORE_TIME]
    run, = kubeadm_calls(host, "apply") + kubeadm_calls(host, "node")
    assert [a for a in run[3:] if a.startswith("--")] == (
        ["--yes", "--config"] if role == "bootstrap" else ["--config"]), \
        "no --etcd-upgrade=false: the upgrade renews etcd's certificates"


def kubeadm_fails_once(host, verb):
    original, runs = host._kubeadm, []

    def failing(cmd, args):
        if args[:2] == ["upgrade", verb]:
            runs.append(args)
            if len(runs) == 1:
                from conftest import Proc
                return Proc(returncode=1, stderr="fatal error creating etcd client: "
                            "context deadline exceeded")
        return original(cmd, args)
    host._kubeadm = failing
    return runs


@pytest.mark.parametrize("role, verb", [("bootstrap", "apply"), ("control", "node")])
def test_the_second_try_has_the_file_too_and_waits_for_its_own_api_server(
        make_host, role, verb):
    host = on_271(make_host, nodes=3) if role == "bootstrap" \
        else control_plane(make_host, bootstrap_done=True)
    runs = kubeadm_fails_once(host, verb)
    seen = config_seen_by_kubeadm(host)
    kubectl, own = host._kubectl, []

    def own_etcd_away(args, input_text, kubeconfig=""):
        # another control plane is at the address, and is ready all along
        if args[:3] == ["get", "--raw", "/readyz"] and OWN_API in args:
            own.append(len(runs))
            if len(own) < 4:
                from conftest import Proc
                return Proc(returncode=1, stderr="[-]etcd failed: reason withheld")
        return kubectl(args, input_text, kubeconfig)
    host._kubectl = own_etcd_away
    assert run_cli(host, "run", "--to", "v2.7.2", "--yes") == 0
    assert len(runs) == 2 and runs[0] == runs[1]
    assert seen == [MORE_TIME, MORE_TIME]
    assert own == [1, 1, 1, 1], "asked until it was ready, before the second try"
    assert (OWN + " is not ready: failed checks: etcd; waiting up to 5 minutes") \
        in host.logs


def test_kubeadm_has_the_time_to_put_etcd_back(make_host, monkeypatch):
    """With an etcd that never comes up kubeadm 1.36.8 looks ten times for the old
    one, puts its data back, and looks ten times more (performEtcdStaticPodUpgrade
    in staticpods.go). It must not be killed before that."""
    host, limits = on_271(make_host), []
    run = host.run

    def noting(argv, check=True, input_text=None, timeout=None):
        if list(argv)[1:3] == ["upgrade", "apply"]:
            limits.append(timeout)
        return run(argv, check=check, input_text=input_text, timeout=timeout)
    monkeypatch.setattr(host, "run", noting)
    assert run_cli(host, "run", "--to", "v2.7.2", "--yes") == 0
    minutes = int(MORE_TIME["timeouts"]["etcdAPICall"].split("m")[0])
    until_etcd_is_asked = 5 + 5 + minutes       # upgradeManifests twice, Sync
    assert limits[0] / 60 > until_etcd_is_asked + 2 * (10 * minutes + 9 * 0.25)


# --- the other nodes: kubeadm upgrade node --------------------------------------
def bootstrap_node(release, kubelet):
    return {"metadata": {"name": "kube-bootstrap-1", "annotations": {
        ku.ANNOTATION_RELEASE: release, ku.ANNOTATION_NODE_TYPE: "bootstrap"}},
        "status": {"nodeInfo": {"kubeletVersion": kubelet},
                   "conditions": [{"type": "Ready", "status": "True"}]}}


def control_plane(make_host, bootstrap_done):
    host = on_271(make_host, role="control", nodes=3)
    if bootstrap_done:
        host.applied_elsewhere("1.36.7")
        host.extra_nodes = [bootstrap_node("v2.7.2", "v1.36.7")]
    else:
        host.extra_nodes = [bootstrap_node("v2.7.1", "v1.36.6")]
    return host


def test_a_control_plane_without_admin_conf_waits_until_the_cluster_runs_1_36_7(
        make_host):
    host = control_plane(make_host, bootstrap_done=False)
    os.rename(host.path(ku.ADMIN_KUBECONFIG), host.path(ku.KUBELET_KUBECONFIG))
    assert run_cli(host, "run", "--to", "v2.7.2", "--yes") == 3
    assert state(host) is None, "not yet: no plan, no HOLD"
    assert ("not yet: the cluster is at 1.36.6, and this node has no "
            "/etc/kubernetes/admin.conf to take it to 1.36.7: a control plane "
            "that has one goes first") in host.logs
    assert not commands(host, ["bootc", "switch"])


def test_a_control_plane_runs_kubeadm_upgrade_node_after_an_apply(make_host, no_hooks):
    host = control_plane(make_host, bootstrap_done=True)
    assert run_cli(host, "run", "--to", "v2.7.2", "--yes") == 0
    assert not kubeadm_calls(host, "apply")
    node, = kubeadm_calls(host, "node")
    assert node[0].endswith("/kubeadm-1.36.7")
    assert node[3:] == ["--config", host.path(ku.KUBEADM_UPGRADE_CONFIG)]
    assert host.calls.index(node) < reboot_at(host)
    assert commands(host, [node[0], "config", "images", "pull",
                           "--kubernetes-version", "v1.36.7"]), \
        "a control plane runs the control-plane images too"
    assert no_hooks == []
    assert finish(host)["current"] == "v2.7.2"


def worker(make_host, apiserver, cordoned=True):
    host = on_271(make_host, role="worker", nodes=3)
    host.apiserver = apiserver
    host.unschedulable = cordoned       # drained from a control plane
    return host


def test_a_worker_waits_until_the_apiserver_runs_1_36_7(make_host):
    host = worker(make_host, "1.36.6")
    assert run_cli(host, "run", "--to", "v2.7.2", "--yes") == 3
    assert state(host) is None
    assert ("not yet: the apiserver is at 1.36.6; upgrade the control plane "
            "to 1.36.7 first") in host.logs
    assert not commands(host, ["bootc", "switch"])


def test_a_worker_runs_kubeadm_upgrade_node_once_the_apiserver_is_ahead(make_host):
    host = worker(make_host, "1.36.7")
    assert run_cli(host, "run", "--to", "v2.7.2", "--yes") == 0
    node, = kubeadm_calls(host, "node")
    assert node[0].endswith("/kubeadm-1.36.7")
    assert host.calls.index(node) < reboot_at(host)
    assert not commands(host, [node[0], "config", "images"]), \
        "a worker runs no control-plane image"
    assert finish(host)["current"] == "v2.7.2"
    assert host.booted["kubernetes"] == "1.36.7"


# --- the hop the k4all-operator asks for ----------------------------------------
def test_the_agent_runs_the_apply_on_the_bootstrap_without_pausing_the_operator(
        make_host):
    host = on_271(make_host, nodes=3, mode="managed")
    host.annotations[TARGET] = "v2.7.2"
    assert run_cli(host, "agent") == 0
    apply, = kubeadm_calls(host, "apply")
    assert apply[3] == "v1.36.7"
    assert host.operator_scale_history == [], \
        "an operator that writes upgrade-target knows the pause gate"
    assert host.annotations[ku.ANNOTATION_IN_PROGRESS] == "v2.7.1->v2.7.2"
    assert finish(host)["current"] == "v2.7.2"
    assert host.annotations[ku.ANNOTATION_DONE] == "v2.7.2"
    assert host.operator_scale_history == []


def test_the_agent_on_a_worker_waits_for_the_apiserver_then_runs_upgrade_node(
        make_host):
    host = worker(make_host, "1.36.6", cordoned=False)
    host.write(ku.CONFIG_FILE, "mode: managed\n")
    host.annotations[CORDONED] = "true"
    host.annotations[TARGET] = "v2.7.2"
    assert run_cli(host, "agent") == 0
    st = state(host)
    assert st["phase"] == "PREFLIGHT" and st["hold"] is None
    assert st["waiting"].startswith("the apiserver is at 1.36.6")
    assert not kubeadm_calls(host, "node")

    host.apiserver = "1.36.7"           # the bootstrap's hop went through
    assert run_cli(host, "agent") == 0
    assert kubeadm_calls(host, "node")
    assert host.operator_scale_history == []
    assert finish(host)["current"] == "v2.7.2"
    assert host.annotations[ku.ANNOTATION_DONE] == "v2.7.2"


# --- POST_BOOT: the kubelet's full version ---------------------------------------
def test_post_boot_wants_kubelet_1_36_7_not_only_the_minor(make_host):
    host = on_271(make_host)
    assert run_cli(host, "run", "--to", "v2.7.2", "--yes") == 0
    assert host.booted["version"] == "v2.7.2"
    host.booted["kubernetes"] = "1.36.6"    # an image whose kubelet stayed behind
    run_cli(host, "resume")
    st = state(host)
    assert st["phase"] == "ROLLBACK_REBOOT"
    assert "kubelet is 1.36.6, expected 1.36.7" in st["rollbackReason"]
    assert commands(host, ["bootc", "rollback"])
