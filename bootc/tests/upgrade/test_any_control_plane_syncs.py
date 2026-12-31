"""Any control plane finishes an upgrade (k4all#553, k4all#313 sections 2, 3).

At the end of its hop a control plane applies the release manifest when the
cluster's release is older than the release it booted. The nodes here are
fake hosts with one cluster between them: one ReleaseManifest and one list of
Nodes. OLD is a published tool, which applies it on the bootstrap node only.
"""

import pytest
import yaml

from conftest import FakeHost, Proc, ku, publish_graph, release, run_cli
from test_cluster_sync import manifest, patch
from test_graph import shipped_tool

PHASE, REASON = ku.ANNOTATION_PHASE, ku.ANNOTATION_REASON
MESSAGE, GATE = ku.ANNOTATION_MESSAGE, ku.ANNOTATION_IN_PROGRESS

X = "v2.8.0"
BEFORE = "v2.8.3"           # Y before the first release with this tool
Y = "v2.8.6"                # Y with this tool
NEW_KUBERNETES = "v2.8.7"
GRAPH = [release("v2.8.0", "minor", "v2.7.8", "1.36.8", "1.36", 45,
                 syncManifest=True),
         release(BEFORE, "patch", X, "1.36.8", "1.36", 45, syncManifest=True),
         release(Y, "patch", X, "1.36.8", "1.36", 45, syncManifest=True),
         release(NEW_KUBERNETES, "patch", X, "1.36.9", "1.36", 45,
                 syncManifest=True)]
VERSIONS = {X: ("v0.8.0", "39.0.0"), BEFORE: ("v0.8.3", "39.0.3"),
            "v2.8.5": ("v0.8.5", "39.0.5"), Y: ("v0.9.0", "39.0.6"),
            NEW_KUBERNETES: ("v0.9.1", "39.0.7")}


def of(version):
    operator, traefik = VERSIONS[version]
    return manifest(version, operator=operator, traefik=traefik)


def kubernetes(name):
    """What the nodes have in common of Kubernetes: the first one says it."""
    def write(self, value):
        if not self.starting or name not in self.cluster.kubernetes:
            self.cluster.kubernetes[name] = value
    return property(lambda self: self.cluster.kubernetes[name], write)


class Member(FakeHost):
    """A node of a Cluster."""

    def __init__(self, cluster, name, root, **kwargs):
        self.cluster, self.name, self.starting = cluster, name, True
        super().__init__(root, **kwargs)
        self.starting = False
        self.on_sleep = None                # called at each sleep
        self.resume_unit = "inactive"

    def hostname(self):
        return self.name

    release_manifest = property(
        lambda self: self.cluster.manifest,
        lambda self, value: value and setattr(self.cluster, "manifest", value))
    rm_owners = property(
        lambda self: self.cluster.owners,
        lambda self, value: value and setattr(self.cluster, "owners", value))
    apiserver_up = property(
        lambda self: self.cluster.up, lambda self, value: None)
    cluster_config = kubernetes("cluster_config")
    cluster_version = kubernetes("cluster_version")
    kube_proxy = kubernetes("kube_proxy")
    kubeadm_config_annotations = kubernetes("kubeadm_config_annotations")
    operator_running = property(
        lambda self: self.cluster.operator,
        lambda self, value: setattr(self.cluster, "operator", value))
    extra_nodes = property(
        lambda self: [n._node() for n in self.cluster.nodes if n is not self]
        + self.cluster.strangers, lambda self, value: None)

    def _refresh_status(self):
        super()._refresh_status()
        meta = self.release_manifest["metadata"]
        meta["resourceVersion"] = str(int(meta.get("resourceVersion", 0)) + 1)

    def sleep(self, seconds):
        super().sleep(seconds)
        assert len(self.sleeps) < 2000, "waits for ever"
        if self.on_sleep:
            self.on_sleep()

    def run(self, argv, check=True, input_text=None, timeout=None):
        if argv[:2] == ["systemctl", "is-active"] and argv[2] == ku.RESUME_UNIT:
            return Proc(self.resume_unit + "\n")
        return super().run(argv, check, input_text, timeout)


class Cluster:
    def __init__(self, path, **nodes):
        self.path, self.nodes, self.up = path, [], True
        self.manifest, self.owners, self.strangers = of(X), None, []
        self.operator, self.kubernetes = "v0.8.0", {}
        for name, role in nodes.items():
            self.add(name, role)
        self.nodes[0]._refresh_status()

    def add(self, name, role, version=X):
        operator = self.operator
        node = Member(self, name, self.path / name, version=version,
                      kubernetes="1.36.8", role=role)
        self.operator = operator
        node.annotations.update({ku.ANNOTATION_RELEASE: version,
                                 ku.ANNOTATION_NODE_TYPE: role})
        node.labels[ku.LABEL_CONTROL_PLANE] = ""
        publish_graph(node, GRAPH, [patch(node, "v2.8.5", doc=of("v2.8.5"),
                                          image=BEFORE)])
        self.nodes.append(node)
        setattr(self, name, node)
        return node

    @property
    def release(self):
        return self.manifest["spec"]["osImage"]["imageTag"]

    def applied(self):
        """Who wrote the whole manifest, and of which release."""
        return [(n.name, doc["spec"]["osImage"]["imageTag"])
                for n in self.nodes for doc in n.applied_manifests]


@pytest.fixture
def cluster(tmp_path):
    made = []

    def factory(**nodes):
        made.append(1)
        return Cluster(tmp_path / ("cluster-%d" % len(made)), **nodes)
    return factory


@pytest.fixture
def old(tmp_path):
    return shipped_tool("v2.8.0", tmp_path)


NOT_YET = 3     # what `run` answers for a hop that has to wait


def start(node, to, tool=ku):
    """The hop up to its reboot, with the tool of the release it leaves."""
    assert tool.main(["run", "--to", to, "--yes"], host=node) in (0, NOT_YET)
    node.write(ku.IMAGE_RELEASE_MANIFEST, yaml.safe_dump(of(to)))
    return ku.load_state(node)


def end(node, tool=ku):
    """After the reboot, with the tool of the release it booted."""
    tool.main(["resume", "--boot"], host=node)
    return ku.load_state(node)


def hop(node, to, before=ku, after=ku):
    st = start(node, to, before)
    if not (st or {}).get("hop"):
        return st                           # it did not start
    st = end(node, after)
    assert st["phase"] == "DONE" and st["current"] == to, st
    assert GATE not in node.annotations and PHASE not in node.annotations
    assert REASON not in node.annotations
    return st


# --- section 3, rows 4 to 13 ---------------------------------------------------
@pytest.mark.parametrize("row", range(4, 14))
def test_who_applies_the_manifest_with_mixed_releases(cluster, old, row):
    if row in (4, 5, 6):
        # B exists, and goes first
        for to, tool in ((BEFORE, old), (Y, ku)):
            c = cluster(b1="bootstrap", c1="control", c2="control")
            waits = start(c.c1, to, old)
            assert not (waits or {}).get("hop"), "the bootstrap node goes first"
            hop(c.b1, to, old, tool)
            assert c.applied() == [("b1", to)]
            if row == 6:
                hop(c.c1, to, old, tool)
                hop(c.c2, to, old, tool)
                assert c.applied() == [("b1", to)] and c.release == to
    elif row == 7:
        c = cluster(c1="control", c2="control")
        for node in c.nodes:
            hop(node, BEFORE, old, old)
        assert c.applied() == [] and c.release == X, "the silent case"
        assert old.main(["sync-manifest"], host=c.c1) == 0
        assert c.applied() == [("c1", BEFORE)] and c.release == BEFORE
        # and a cluster left like that is finished by the next hop
        c = cluster(c3="control", c4="control")
        for node in c.nodes:
            hop(node, BEFORE, old, old)
        for node in c.nodes:
            hop(node, Y, old, ku)
        assert c.applied() == [("c3", Y)] and c.release == Y
    elif row == 8:
        c = cluster(c1="control", c2="control")
        for node in c.nodes:
            hop(node, Y, old, ku)
        assert c.applied() == [("c1", Y)] and c.release == Y
        comps = c.manifest["spec"]["components"]
        assert comps["k4all-operator"]["version"] == "v0.9.0"
        assert comps["traefik"]["version"] == "39.0.6"
    elif row == 9:
        # The tool that the node leaves decides: before v2.9.0 only the
        # bootstrap node runs kubeadm apply
        c = cluster(c1="control", c2="control")
        assert not (start(c.c1, NEW_KUBERNETES, old) or {}).get("hop")
        assert any("run the upgrade on the bootstrap node first" in line
                   for line in c.c1.logs)
        assert c.applied() == [] and c.c1.reboots == 0
    elif row == 10:
        # What each of them does with kubeadm: test_any_control_plane_first.py
        c = cluster(c1="control", c2="control")
        for node in c.nodes:
            hop(node, NEW_KUBERNETES)
        assert c.applied() == [("c1", NEW_KUBERNETES)]
    elif row == 11:
        for to, tool, again in ((BEFORE, old, [("b1", BEFORE)]), (Y, ku, [])):
            c = cluster(c1="control")
            hop(c.c1, to, old, tool)
            if tool is old:
                old.main(["sync-manifest"], host=c.c1)
            hop(c.add("b1", "bootstrap"), to, old, tool)
            assert c.applied() == [("c1", to)] + again and c.release == to
        # the cluster is past the release that it boots
        c = cluster(c1="control")
        hop(c.c1, Y, old, ku)
        hop(c.add("b1", "bootstrap"), BEFORE, old, old)
        assert c.applied() == [("c1", Y)] and c.release == Y
    elif row == 12:
        c = cluster(c1="control", c2="control")
        hop(c.c1, Y, old, ku)
        hop(c.c2, BEFORE, old, ku)
        assert c.applied() == [("c1", Y)]
        assert run_cli(c.c2, "sync-manifest") == 0
        assert c.applied() == [("c1", Y)] and c.release == Y
    elif row == 13:
        c = cluster(b1="bootstrap", b2="bootstrap")
        for node in (c.b2, c.b1):
            hop(node, Y, old, ku)
        assert c.applied() == [("b2", Y)] and c.release == Y


def test_a_node_that_applies_nothing_says_so(cluster, monkeypatch):
    c = cluster(b1="bootstrap", c1="control")
    healed = []
    monkeypatch.setattr(ku.Upgrader, "_cilium_api_endpoint",
                        lambda self: healed.append(self.host.name))
    hop(c.b1, Y)
    hop(c.c1, Y)
    assert healed == ["b1"], "Cilium is prepared for a sync only"
    assert any("does not apply the manifest of " + Y in line for line in c.c1.logs)


@pytest.mark.parametrize("tag", [None, "latest"])
def test_a_release_that_cannot_be_compared_is_the_bootstrap_nodes(cluster, tag):
    c = cluster(c1="control", b1="bootstrap")
    c.manifest["spec"]["osImage"] = {"imageTag": tag} if tag else {}
    c.b1.annotations[ku.ANNOTATION_RELEASE] = Y     # so that c1 may go first
    hop(c.c1, Y)
    assert c.applied() == []
    hop(c.b1, Y)
    assert c.applied() == [("b1", Y)]


# --- two at the same moment ----------------------------------------------------
def both_booted(cluster, old, first=Y, second=Y):
    """The tool of a release before v2.9.0 knows no turn of the control planes."""
    c = cluster(c1="control", c2="control")
    start(c.c1, first, old)
    start(c.c2, second, old)
    return c


def test_the_second_one_waits_and_applies_nothing(cluster, old):
    c = both_booted(cluster, old)
    seen = []

    def c2_meanwhile():
        """At the first wait of c1's sync, c2 comes to its own."""
        c.c1.on_sleep = None
        seen.append((c.c1.annotations[PHASE], c.c1.annotations[REASON]))

        def c1_ends():
            seen.append((c.c2.annotations[MESSAGE], GATE in c.c2.annotations))
            c.c1.component_status.clear()
            c.c1._refresh_status()
            c.manifest["spec"]["osImage"]["imageTag"] = Y
            c.c2.on_sleep = None
        c.c2.on_sleep = c1_ends
        assert end(c.c2)["current"] == Y
    c.c1.component_status = {"traefik": {"state": "Upgrading"}}
    c.c1.on_sleep = c2_meanwhile
    # c2 looks before step 2 has written the release
    write = ku.Upgrader._write_components

    def late(self, kc, new):
        self.host.sleep(1)
        write(self, kc, new)
    ku.Upgrader._write_components = late
    try:
        assert end(c.c1)["current"] == Y
    finally:
        ku.Upgrader._write_components = write
    assert seen == [("SYNC", ku.REASON_APPLYING),
                    ("waiting: node c1 applies a release manifest first", False)]
    assert c.applied() == [("c1", Y)]


def test_two_that_start_in_the_same_moment_do_no_harm(cluster, old, monkeypatch):
    alone = cluster(c0="control")
    hop(alone.c0, Y)
    c = both_booted(cluster, old)
    # neither saw the other one
    monkeypatch.setattr(ku, "sync_turn", lambda *args: None)
    wait = ku.Upgrader._wait_operator

    def c2_meanwhile(self, kc, want, **kwargs):
        if self.host is c.c1:
            assert end(c.c2)["phase"] == "DONE"
        return wait(self, kc, want, **kwargs)
    monkeypatch.setattr(ku.Upgrader, "_wait_operator", c2_meanwhile)
    assert end(c.c1)["phase"] == "DONE"
    assert sorted(c.applied()) == [("c1", Y), ("c2", Y)]
    assert c.manifest["spec"] == alone.manifest["spec"]
    assert c.manifest["status"] == alone.manifest["status"]


@pytest.mark.parametrize("moment", ["before step 1", "before step 2",
                                    "between the look and the write"])
def test_an_older_manifest_is_never_put_back(cluster, old, monkeypatch, moment):
    c = both_booted(cluster, old, BEFORE, Y)
    monkeypatch.setattr(ku, "sync_turn", lambda *args: None)

    def c2_meanwhile():
        if c.c2.booted["version"] == Y and ku.load_state(c.c2)["phase"] != "DONE":
            assert end(c.c2)["phase"] == "DONE"
    name = {"before step 1": "_set_operator", "before step 2": "_write_components",
            "between the look and the write": "_apply"}[moment]
    real = getattr(ku.Upgrader, name)

    def late(self, *args, **kwargs):
        if self.host is c.c1:
            c2_meanwhile()
        return real(self, *args, **kwargs)
    monkeypatch.setattr(ku.Upgrader, name, late)
    st = end(c.c1)
    assert st["phase"] == "DONE" and st["current"] == BEFORE, st
    assert c.applied() == [("c2", Y)] and c.release == Y
    assert c.manifest["spec"]["components"]["k4all-operator"]["version"] == "v0.9.0"
    assert any("sync skipped" in line for line in c.c1.logs)


def test_a_write_that_meets_the_operators_status_is_made_again(cluster, monkeypatch):
    c = cluster(c1="control")
    start(c.c1, Y)
    real, tries = ku.Upgrader._apply, []

    def busy(self, *args, **kwargs):
        tries.append(1)
        if len(tries) < 4:
            self.host._refresh_status()
        return real(self, *args, **kwargs)
    monkeypatch.setattr(ku.Upgrader, "_apply", busy)
    assert end(c.c1)["phase"] == "DONE"
    assert len(tries) == 4 and c.applied() == [("c1", Y)]


def test_the_first_server_side_apply_is_made_again(cluster, monkeypatch):
    # kubectl 1.33 on a real API server, over a client-side apply
    c = cluster(c1="control")
    start(c.c1, Y)
    real = ku.Upgrader._apply

    def warns(self, *args, **kwargs):
        done = real(self, *args, **kwargs)
        if len(self.host.applied_manifests) == 1:
            done.stderr = ("Warning: failed to re-apply configuration after "
                           "performing Server-Side Apply migration. This is "
                           "non-fatal and will be retried next time you apply.")
        return done
    monkeypatch.setattr(ku.Upgrader, "_apply", warns)
    assert end(c.c1)["phase"] == "DONE"
    assert c.applied() == [("c1", Y)] * 2


def node(name, node_type="control", phase="SYNC", reason=None, ready=True):
    ann = {ku.ANNOTATION_NODE_TYPE: node_type}
    ann.update({k: v for k, v in ((PHASE, phase), (REASON, reason)) if v})
    return {"metadata": {"name": name, "annotations": ann},
            "status": {"conditions": [
                {"type": "Ready", "status": "True" if ready else "False"}]}}


@pytest.mark.parametrize("other,role,first", [
    (node("c1"), "control", "c1"),
    (node("c3"), "control", None),
    (node("c3", reason=ku.REASON_APPLYING), "control", "c3"),
    (node("c3", reason=ku.REASON_APPLYING), "bootstrap", "c3"),
    (node("c1"), "bootstrap", None),
    # a tool that does not say Applying does it on the bootstrap node
    (node("z", "bootstrap"), "control", "z"),
    (node("c1", ready=False), "control", None),
    (node("c1", reason=ku.REASON_STOPPED), "control", None),
    (node("c1", phase="HOLD"), "control", None),
    (node("c1", phase="REBOOT"), "control", None),
    (node("c1", "worker"), "control", None),
])
def test_whose_turn_it_is(other, role, first):
    assert ku.sync_turn([node("c2"), other], "c2", role) == first
    assert ku.sync_turn(None, "c2", role) is None


def test_a_node_that_died_in_its_sync_is_not_waited_for_for_ever(cluster):
    c = cluster(c2="control")
    start(c.c2, Y)
    c.strangers = [node("c1", reason=ku.REASON_APPLYING)]
    began = c.c2.clock
    assert end(c.c2)["phase"] == "DONE"
    assert c.applied() == [("c2", Y)]
    assert (c.c2.clock - began).total_seconds() >= 45 * 60


def test_a_cluster_patch_in_work_ends_first(cluster):
    # Its sync waits for the pause gate of this hop, and this hop for the sync.
    c = cluster(c1="control", c2="control")
    start(c.c2, Y)
    state = {"current": X, "clusterSync": {"release": "v2.8.5",
                                           "phase": ku.CLUSTER_SYNC_SYNC}}
    c.c1.annotations.update(
        {k: v for k, v in ku.node_report(state, "control").items() if v})
    assert c.c1.annotations[REASON] == ku.REASON_APPLYING

    def goes_on():
        if GATE not in c.c2.annotations:
            c.manifest["spec"]["osImage"]["imageTag"] = "v2.8.5"
            c.c1.annotations.pop(PHASE)
    c.c2.on_sleep = goes_on
    assert end(c.c2)["phase"] == "DONE"
    assert c.applied() == [("c2", Y)] and c.release == Y
    assert len(c.c2.sleeps) < 60


def test_another_hop_that_pauses_the_operator_does_not_fail_the_sync(cluster):
    c = cluster(c1="control", c2="control")
    start(c.c1, Y)
    c.c1.component_status = {"traefik": {"state": "Upgrading"}}
    said = []

    def c2_hops():
        c.c2.annotations[GATE] = "x->y"
        if len(c.c1.sleeps) > 300:      # past componentsTimeoutMinutes
            said.append(ku.load_state(c.c1).get("waiting"))
            c.c2.annotations.pop(GATE)
            c.c1.component_status.clear()
            c.c1._refresh_status()
            c.c1.on_sleep = None
    c.c1.on_sleep = c2_hops
    st = end(c.c1)
    assert st["phase"] == "DONE" and not st.get("waiting"), st
    assert said == ["the hop of node c2 pauses the k4all-operator"]


# --- the API server is away ----------------------------------------------------
@pytest.mark.parametrize("moment", ["manifest_due", "_wait_operator",
                                    "_write_components", "_wait_components",
                                    "_commit_once"])
def test_an_api_server_that_is_away_does_not_fail_the_hop(
        cluster, monkeypatch, capsys, moment):
    c = cluster(c1="control")
    start(c.c1, Y)
    real, gone, said = getattr(ku.Upgrader, moment), [], []

    def away(self, *args, **kwargs):
        if not gone:
            gone.append(self.host.clock)
            c.up = False
        return real(self, *args, **kwargs)
    monkeypatch.setattr(ku.Upgrader, moment, away)

    def two_hours():
        if gone and not c.up and (c.c1.clock - gone[0]).total_seconds() > 7200:
            st = ku.load_state(c.c1)
            assert not st.get("hold")
            run_cli(c.c1, "status")
            said.append(capsys.readouterr().out)
            c.up = True
    c.c1.on_sleep = two_hours
    st = end(c.c1)
    assert st["phase"] == "DONE" and st["current"] == Y and not st.get("hold"), st
    assert c.release == Y and GATE not in c.c1.annotations
    assert "Waiting:   the API server does not answer; the node runs " + Y in said[0]
    assert "k4all-upgrade tries again by itself" in said[0]
    assert "HOLD" not in said[0]
    assert MESSAGE not in c.c1.annotations


def test_an_error_of_the_sync_itself_is_still_a_hold(cluster):
    c = cluster(c1="control")
    start(c.c1, Y)
    c.c1.component_status = {"traefik": {
        "state": "Failed", "message": "Unable to connect to the server"}}
    st = end(c.c1)
    assert "components failed after the sync: traefik" in st["hold"]["reason"]
    assert c.c1.annotations[PHASE] == "HOLD"
    # the manifest is there, and the sync is still this node's
    assert c.release == Y
    run_cli(c.c1, "clear-hold")
    run_cli(c.c1, "resume")
    assert ku.load_state(c.c1)["hold"], "it did not wait for the components"
    c.c1.component_status.clear()
    run_cli(c.c1, "clear-hold")
    run_cli(c.c1, "resume")
    assert ku.load_state(c.c1)["phase"] == "DONE"


@pytest.mark.parametrize("error,away", [
    ("kubectl get x failed (rc=1): The connection to the server 10.0.0.1:6443 "
     "was refused - did you specify the right host or port?", True),
    ("cannot read the ReleaseManifest: Unable to connect to the server: dial "
     "tcp 10.0.0.1:6443: i/o timeout", True),
    ("cannot write the ReleaseManifest: Error from server (ServiceUnavailable): "
     "x", True),
    ("kubectl get x failed (rc=1): Unable to connect to the server: tls: failed "
     "to verify certificate: x509: certificate has expired", False),
    ("cannot write the ReleaseManifest: Error from server (InternalError): "
     "failed calling webhook: connection refused", False),
    ("k4all-operator v1 not running after 45 minutes: Unable to connect to the "
     "server", False),
])
def test_which_errors_are_an_api_server_that_is_away(cluster, error, away):
    c = cluster(c1="control")
    up = ku.Upgrader(c.c1, ku.load_config(c.c1))
    assert up.api_away(ku.UpgradeError(error)) is away
    c.up = False
    assert up.api_away(ku.UpgradeError(error)) is True


# --- a hop that is given up ----------------------------------------------------
@pytest.mark.parametrize("cluster_has,up,owed", [(X, True, True), (Y, True, False),
                                                 (X, False, True)])
def test_a_control_plane_that_gives_its_hop_up_owes_the_sync(
        cluster, cluster_has, up, owed):
    c = cluster(c1="control")
    start(c.c1, Y)
    c.manifest = of(cluster_has)
    c.c1._refresh_status()
    c.up = up
    st = ku.load_state(c.c1)
    st["phase"], st["hold"] = "SYNC", {"reason": "x", "phase": "SYNC"}
    ku.save_state(c.c1, st)
    run_cli(c.c1, "clear-hold", "--abandon")
    assert bool(ku.load_state(c.c1).get("syncPending")) is owed


# --- stopped, or finishing -----------------------------------------------------
def left_alone(c, phase):
    start(c.c1, Y)
    st = ku.load_state(c.c1)
    if phase == "STAGE":            # a kill before the reboot
        c.c1.booted = {"version": X, "kubernetes": "1.36.8"}
        c.c1.write(ku.VERSION_FILE, X + "\n")
        st["hop"].pop("rebootFromBoot", None)
    st["phase"] = phase
    ku.save_state(c.c1, st)


@pytest.mark.parametrize("phase,says", [
    ("STAGE", "`sudo k4all-upgrade resume`"),
    ("SYNC", "`sudo systemctl start k4all-upgrade-resume`")])
def test_the_agent_says_that_nothing_works_on_the_hop(cluster, phase, says):
    c = cluster(c1="control")
    left_alone(c, phase)
    assert run_cli(c.c1, "agent") == 0
    ann = c.c1.annotations
    assert ann[PHASE] == phase and ann[REASON] == ku.REASON_STOPPED
    assert ann[MESSAGE].startswith("stopped: ") and says in ann[MESSAGE]
    # whoever goes on with it takes that back
    run_cli(c.c1, "resume")
    if phase == "STAGE":
        end(c.c1)
    assert REASON not in ann and MESSAGE not in ann, ann


@pytest.mark.parametrize("unit", ["active", "activating"])
def test_a_hop_that_the_unit_works_on_has_not_stopped(cluster, unit):
    c = cluster(c1="control")
    left_alone(c, "SYNC")
    c.c1.resume_unit = unit
    run_cli(c.c1, "agent")
    assert REASON not in c.c1.annotations and MESSAGE not in c.c1.annotations


def test_a_hold_is_a_hold_and_not_stopped(cluster):
    c = cluster(c1="control")
    left_alone(c, "SYNC")
    st = ku.load_state(c.c1)
    st["hold"] = {"reason": "x", "phase": "SYNC"}
    ku.save_state(c.c1, st)
    run_cli(c.c1, "agent")
    assert c.c1.annotations[PHASE] == "HOLD" and REASON not in c.c1.annotations


def test_status_names_the_command_when_the_tool_died_while_it_waited(
        cluster, capsys):
    c = cluster(c1="control")
    left_alone(c, "SYNC")
    st = ku.load_state(c.c1)
    st["waiting"] = "the API server does not answer"
    ku.save_state(c.c1, st)
    run_cli(c.c1, "status")
    out = capsys.readouterr().out
    assert "Stopped:   no k4all-upgrade works on this hop now" in out
