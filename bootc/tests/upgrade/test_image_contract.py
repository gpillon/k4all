"""Static checks that keep the image, the scripts and releases.yaml in step.

These catch, before any build, the mistakes that would break an upgrade in
the field: an image whose Kubernetes or CRI-O does not match its graph entry,
bootc's auto-update timer left active, scripts that never reach existing
nodes, kubeadm configs that a newer kubeadm rejects.
"""

import configparser
import json
import os
import re
import signal
import socket
import subprocess

import pytest
import yaml

from conftest import REPO, ku, release
from older_stream_repo import Repository
from planner import UPGRADE  # noqa: F401 (puts release_planner on the path)
from release_planner import cluster_patches, given_up, rehearsal_pins
from test_graph import RELEASE_MANIFEST_PATH, missing_tag, rp

BOOTC = os.path.join(REPO, "bootc")
BIN = os.path.join(BOOTC, "overlay", "usr", "local", "bin")


def read(*parts):
    with open(os.path.join(*parts), encoding="utf-8") as fh:
        return fh.read()


def containerfile_args():
    text = read(BOOTC, "Containerfile")
    return dict(re.findall(r"^ARG (\w+)=(\S+)$", text, re.M)), text


def releases_yaml():
    return yaml.safe_load(read(BOOTC, "upgrade", "releases.yaml"))


def in_history(ref, repo):
    """Whether HEAD of ``repo`` contains ``ref``."""
    proc = subprocess.run(["git", "-C", repo, "merge-base", "--is-ancestor", ref, "HEAD"], check=False)
    assert proc.returncode in (0, 1), "git cannot say whether HEAD contains %s" % ref
    return proc.returncode == 0


def given_up_minor(doc, show=rp.git_show, repo=REPO):
    """(version, its entry in `releases`, its operator) of the newest minor that was given up,
    while no newer release is listed: main still has what it brought (k4all#413). The list
    does not say that, so its tag does. None otherwise, and on the branch of a patch of the
    stream before: that one lists it as given up too, and must not have what it brought."""
    listed = [row["version"] for name in ("releases", "clusterPatches") for row in doc.get(name) or []]
    newest = max((version for version in given_up.read(doc) if given_up.is_minor(version)),
                 key=ku.parse_version, default=None)
    if newest is None or any(ku.parse_version(version) > ku.parse_version(newest) for version in listed):
        return None
    texts = [show("refs/tags/" + newest, path)
             for path in ("bootc/upgrade/releases.yaml", RELEASE_MANIFEST_PATH)]
    if None in texts:
        missing_tag(newest)
    if not in_history("refs/tags/" + newest, repo):
        return None
    before, manifest = map(yaml.safe_load, texts)
    (entry,) = [row for row in before["releases"] if row["version"] == newest]
    return newest, entry, manifest["spec"]["components"]["k4all-operator"]["version"]


# --- the image matches its entry in the graph -----------------------------
def test_containerfile_versions_match_the_latest_release_entry():
    # or the minor that was given up last, until main lists the next one
    args, _ = containerfile_args()
    doc = releases_yaml()
    assert (args["KUBERNETES_VERSION"], args["CRIO_MINOR"], int(args["FEDORA_MAJOR"])) in \
        image_versions(doc, given_up_minor(doc))


def image_versions(doc, gone):
    """[(Kubernetes, CRI-O, Fedora)] that the image may have. gone: given_up_minor()."""
    entries = [ku.load_graph(doc)[-1].to_dict()] + [entry for _, entry, _ in filter(None, [gone])]
    return [(entry["kubernetes"], entry["crio"], entry["fedora"]) for entry in entries]


def test_crio_package_follows_the_crio_line():
    args, _ = containerfile_args()
    minor = args["CRIO_MINOR"]
    if ku.k8s_minor(minor) == ku.k8s_minor(args["KUBERNETES_VERSION"]):
        assert args["CRIO_PACKAGE"] == "cri-o" + minor, \
            "an aligned CRI-O must come from the versioned Fedora package"
    else:
        assert args["CRIO_PACKAGE"] == "cri-o" and minor == "1.32", \
            "only the bridge keeps the old unversioned cri-o"


def test_kubernetes_repo_serves_the_pinned_minor():
    args, _ = containerfile_args()
    repo = read(BOOTC, "overlay", "etc", "yum.repos.d", "kubernetes.repo")
    minor = "v%d.%d" % ku.k8s_minor(args["KUBERNETES_VERSION"])
    assert "core:/stable:/%s/rpm/" % minor in repo


def test_base_image_follows_the_fedora_arg():
    _, text = containerfile_args()
    assert "FROM quay.io/fedora/fedora-bootc:${FEDORA_MAJOR}" in text


def test_kubernetes_packages_are_pinned():
    _, text = containerfile_args()
    for pkg in ("kubeadm", "kubelet", "kubectl"):
        assert "%s-${KUBERNETES_VERSION}" % pkg in text


def test_prepulled_images_match_the_pinned_kubernetes():
    _, text = containerfile_args()
    assert 'kubeadm config images list --kubernetes-version "v${KUBERNETES_VERSION}"' in text
    assert "/usr/local/share/k4all-images" in text
    assert "/var/opt/k4all/.imagecache" not in text, \
        "bootc never refreshes /var: images must ship under /usr"


def test_no_floating_downloads_in_the_image_build():
    _, text = containerfile_args()
    assert "releases/latest/download/yq" not in text
    assert "get-helm-3" not in text
    assert "k4all-operator:latest'" not in text


def test_operator_version_is_a_release_tag():
    # "latest" makes operator v0.1.x replace itself with each new stable
    # operator release, outside any k4all upgrade. A rehearsal may pin a test build.
    with open(os.path.join(BOOTC, "overlay", "usr", "local", "share",
                           "k4all-release.yaml"), encoding="utf-8") as fh:
        doc = yaml.safe_load(fh)
    version = rehearsal_pins.final_version(
        REPO, "k4all-operator", doc["spec"]["components"]["k4all-operator"]["version"])
    assert re.fullmatch(r"v\d+\.\d+\.\d+", version), version
    _, text = containerfile_args()
    assert "releases/latest/download/install.yaml" not in text
    workflow = read(REPO, ".github", "workflows", "build.yaml")
    assert "k4all-operator.version =" not in workflow


def test_the_bridge_digest_comes_from_index_digest():
    # The release job stamps k4all-bridge.sh with the bridge's index digest.
    # The graph has it as indexDigest only (build-graph.py): from "digest"
    # jq would give "null", and the bridge would fall back to the tag.
    workflow = read(REPO, ".github", "workflows", "build.yaml")
    line, = [l for l in workflow.splitlines() if l.strip().startswith("BRIDGE_DIGEST=")]
    assert '.indexDigest' in line and '.digest' not in line
    assert 'sha256:*) ;;' in workflow, "an empty digest fails the release job"


def last_sync(doc):
    """(version, notes) of the newest release of releases.yaml that syncs its
    ReleaseManifest: a release with an image that says so, or a cluster patch,
    which is nothing else (k4all#300). A blocked one syncs nowhere."""
    syncs = [(rel.key, rel.version, rel.notes) for rel in ku.load_graph(doc)
             if rel.sync_manifest and not rel.blocked]
    syncs += [(patch.key, patch.version, patch.notes)
              for patch in cluster_patches.read(doc)[0] if not patch.blocked]
    return max(syncs)[1:]


def withdrawn_sync(doc):
    """(version, notes) of the release that brought main's pins and was then
    withdrawn: the newest one that syncs, while it is blocked and no release
    after it, one that does not sync too, is not blocked. None otherwise."""
    rows = [(rel.key, rel.version, rel.notes, rel.sync_manifest, rel.blocked)
            for rel in ku.load_graph(doc)]
    rows += [(patch.key, patch.version, patch.notes, True, patch.blocked)
             for patch in cluster_patches.read(doc)[0]]
    for _, version, notes, syncs, blocked in sorted(rows, reverse=True):
        if not blocked:
            return None
        if syncs:
            return version, notes
    return None


def operator_of(notes):
    """The version of the operator that the notes of a release name, or None."""
    found = re.search(r"operator (v\d+\.\d+\.\d+)", " ".join(notes.split()))
    return found and ku.parse_version(found[1])


def may_pin(doc, pinned, tags, test_build=False):
    """Whether main may pin the operator ``pinned``, with releases.yaml ``doc``. tags: of
    the releases. One that is listed and has no tag is being prepared: it brings what
    main pins, so it has to name that. test_build: a rehearsal pins a test build of
    ``pinned``, which may be newer than the operator that the release names so far."""
    wanted = ku.parse_version(pinned)
    last = last_sync(doc)
    if last and last[0] not in tags and not test_build:
        return wanted == operator_of(last[1])
    named = [operator_of(sync[1]) for sync in (last_sync(doc), withdrawn_sync(doc)) if sync]
    return wanted in named or (named[0] is not None and wanted > named[0])


def test_the_pinned_operator_comes_with_a_sync():
    # Clusters get a new operator only through a ReleaseManifest sync (a
    # patch may carry one: v2.6.1). The newest release that syncs names the
    # operator that main pins, or main pins a newer one: that one waits for the
    # next release, which the cluster track may cut by itself (k4all#257). The
    # release has to name it, from the pull request on that prepares it: until its tag is
    # there only the operator that it names is right here. `release-planner.py next-release`
    # asks the same, also in the build of its tag.
    # When that release is withdrawn, main still has its pins, and `blocked:
    # true` must be able to go in alone, at once (k4all#368): until the next
    # release the pin may also be the one that the withdrawn release names.
    # A minor that was given up leaves the list (k4all#413): main keeps its operator,
    # which never goes back, also while a patch of the stream before it is prepared.
    doc = releases_yaml()
    pinned = release_components()["k4all-operator"]["version"]
    if (given_up_minor(doc) or [None])[-1] == pinned:
        return
    tags = subprocess.run(["git", "-C", REPO, "tag", "--list", "v*"], capture_output=True,
                          text=True, check=True).stdout.split()
    if not tags:
        missing_tag("v2.8.0")       # nobody knows which release is being prepared
    final = rehearsal_pins.final_version(REPO, "k4all-operator", pinned)
    assert may_pin(doc, final, tags, test_build=final != pinned), \
        (last_sync(doc), withdrawn_sync(doc), pinned)


@pytest.mark.parametrize("blocked, pinned, right", [
    (False, "v0.8.1", True), (False, "v0.8.2", True), (False, "v0.8.10", True),
    (False, "v0.8.0", False),       # clusters have a newer one
    (True, "v0.8.1", True), (True, "v0.8.0", True), (True, "v0.7.9", False),
])
def test_main_may_pin_an_operator_that_waits_for_its_release(blocked, pinned, right):
    doc = {"releases": [release("v2.8.0", "minor", "v2.7.8", "1.36.8", "1.36", 45,
                                syncManifest=True, notes="k4all-operator v0.8.0")],
           "clusterPatches": [{"version": "v2.8.1", "imageRelease": "v2.8.0", "blocked": blocked,
                               "notes": "It has k4all-operator\nv0.8.1."}]}
    assert may_pin(doc, pinned, ["v2.8.0", "v2.8.1"]) is right


@pytest.mark.parametrize("pinned, right", [("v0.8.1", True), ("v0.8.2", False), ("v0.8.0", False)])
def test_a_release_that_is_prepared_names_the_operator_that_main_pins(pinned, right):
    # lint-and-test is required, and next-release is not: with an older one in its notes
    # it would be merged, and only the build of its tag would stop
    doc = {"releases": [release("v2.8.0", "minor", "v2.7.8", "1.36.8", "1.36", 45,
                                syncManifest=True, notes="k4all-operator v0.8.0")],
           "clusterPatches": [{"version": "v2.8.1", "imageRelease": "v2.8.0",
                               "notes": "It has k4all-operator v0.8.1."}]}
    assert may_pin(doc, pinned, ["v2.8.0"]) is right


@pytest.mark.parametrize("tests, right", [("v0.8.1", True), ("v0.8.2", True), ("v0.8.0", False)])
def test_a_rehearsal_may_try_an_operator_that_the_release_does_not_name_yet(tests, right):
    # its test build comes before the published version, which the release will name
    doc = {"releases": [release("v2.8.0", "minor", "v2.7.8", "1.36.8", "1.36", 45,
                                syncManifest=True, notes="k4all-operator v0.8.0")],
           "clusterPatches": [{"version": "v2.8.1", "imageRelease": "v2.8.0",
                               "notes": "It has k4all-operator v0.8.1."}]}
    assert may_pin(doc, tests, ["v2.8.0"], test_build=True) is right


@pytest.mark.parametrize("releases, gone, found", [
    (["v2.8.0"], [], None),
    (["v2.8.0"], ["v2.9.0"], ("v2.9.0", {"version": "v2.9.0"}, "v0.9.0")),
    # a patch from a branch
    (["v2.8.0", "v2.8.1"], ["v2.9.0"], ("v2.9.0", {"version": "v2.9.0"}, "v0.9.0")),
    (["v2.8.0"], ["v2.9.0", "v2.9.1", "v2.10.0"], ("v2.10.0", {"version": "v2.10.0"}, "v0.10.0")),
    (["v2.8.0", "v2.10.0"], ["v2.9.0"], None),                      # that one names it
    (["v2.8.0"], ["v2.8.1"], None),                                 # a patch: the next one names it
])
def test_main_keeps_what_a_given_up_minor_brought(monkeypatch, releases, gone, found):
    doc = {"releases": [{"version": version} for version in releases], "givenUp": [
        {"version": version, "date": "2027-01-08", "reason": "r", "wasLatest": False} for version in gone]}

    def show(ref, path):
        version = ref.removeprefix("refs/tags/")
        return yaml.safe_dump({"spec": {"components": {"k4all-operator": {
            "version": version.replace("v2.", "v0.")}}}} if path == RELEASE_MANIFEST_PATH else
                              {"releases": [{"version": "v2.8.0"}, {"version": version}]})
    monkeypatch.setitem(globals(), "in_history", lambda ref, repo: True)
    assert given_up_minor(doc, show) == found


@pytest.mark.parametrize("where, kubernetes", [("main", ["1.36.8", "1.37.1"]), ("branch", ["1.36.8"])])
def test_the_branch_of_an_older_patch_does_not_get_the_kubernetes_of_the_minor(tmp_path, where, kubernetes):
    # both list v2.9.0 as given up, and only main has what it brought
    repo = Repository(tmp_path)
    if where == "branch":
        repo.start().pick(repo.fix).release()
    v29 = release("v2.9.0", "minor", "v2.8.0", "1.37.1", "1.37", 45)
    doc = {"releases": [release("v2.8.0", "minor", "v2.7.8", "1.36.8", "1.36", 45)],
           "givenUp": [{"version": "v2.9.0", "date": "2027-01-08", "reason": "r", "wasLatest": False}]}

    def show(ref, path):
        return yaml.safe_dump({"spec": {"components": {"k4all-operator": {"version": "v0.9.0"}}}}
                              if path == RELEASE_MANIFEST_PATH else {"releases": [v29]})
    gone = given_up_minor(doc, show, repo.path)
    assert [versions[0] for versions in image_versions(doc, gone)] == kubernetes


@pytest.mark.parametrize("patches, version", [
    ([], "v2.8.0"),
    ([("v2.8.1", False), ("v2.8.2", False)], "v2.8.2"),
    ([("v2.8.1", False), ("v2.8.2", True)], "v2.8.1"),
    ([("v2.8.1", False), ("v2.8.2", False), ("v2.8.4", False)], "v2.8.4"),
])
def test_a_cluster_patch_brings_an_operator_too(patches, version):
    doc = {"releases": [
        release("v2.8.0", "minor", "v2.7.8", "1.36.8", "1.36", 45, syncManifest=True,
                notes="of v2.8.0"),
        release("v2.8.3", "patch", "v2.8.0", "1.36.8", "1.36", 45, syncManifest=True,
                blocked=True)],
        "clusterPatches": [{"version": v, "imageRelease": "v2.8.0", "blocked": blocked,
                            "notes": "of " + v, "more": 1} for v, blocked in patches]}
    assert last_sync(doc) == (version, "of " + version)


@pytest.mark.parametrize("later, last, withdrawn", [
    # (version, syncs, blocked), after v2.8.0; v2.8.3 and v2.8.4 have an image
    ([("v2.8.1", True, False)], "v2.8.1", None),
    ([("v2.8.1", True, True)], "v2.8.0", "v2.8.1"),
    ([("v2.8.3", True, True)], "v2.8.0", "v2.8.3"),
    ([("v2.8.1", True, False), ("v2.8.2", True, True)], "v2.8.1", "v2.8.2"),
    # two of them: main has the pins of the newest one
    ([("v2.8.1", True, True), ("v2.8.2", True, True)], "v2.8.0", "v2.8.2"),
    # the next release is there: it names the pin, or the test is red
    ([("v2.8.1", True, True), ("v2.8.2", True, False)], "v2.8.2", None),
    ([("v2.8.1", True, True), ("v2.8.3", True, False)], "v2.8.3", None),
    # also when it does not sync: no cluster would get the pinned operator
    ([("v2.8.1", True, True), ("v2.8.3", False, False)], "v2.8.0", None),
    ([("v2.8.1", True, True), ("v2.8.3", False, True)], "v2.8.0", "v2.8.1"),
    ([("v2.8.1", True, True), ("v2.8.3", False, True), ("v2.8.4", False, False)],
     "v2.8.0", None),
    # a withdrawn release that syncs nothing brought no pin
    ([("v2.8.3", False, True)], "v2.8.0", None),
])
def test_a_withdrawn_release_may_still_name_the_operator(later, last, withdrawn):
    images = [release("v2.8.0", "minor", "v2.7.8", "1.36.8", "1.36", 45,
                      syncManifest=True, notes="of v2.8.0")]
    patches = []
    for version, syncs, blocked in later:
        if version in ("v2.8.3", "v2.8.4"):
            images.append(release(version, "patch", "v2.8.0", "1.36.8", "1.36", 45,
                                  syncManifest=syncs, blocked=blocked,
                                  notes="of " + version))
        else:
            patches.append({"version": version, "imageRelease": "v2.8.0",
                            "blocked": blocked, "notes": "of " + version})
    doc = {"releases": images, "clusterPatches": patches}
    assert last_sync(doc) == (last, "of " + last)
    assert withdrawn_sync(doc) == (
        (withdrawn, "of " + withdrawn) if withdrawn else None)


def test_release_manifest_pins_every_component():
    # A floating version moves clusters outside any k4all release, and
    # upgradePath steps only make sense between fixed versions.
    with open(os.path.join(BOOTC, "overlay", "usr", "local", "share",
                           "k4all-release.yaml"), encoding="utf-8") as fh:
        components = yaml.safe_load(fh)["spec"]["components"]
    floating = [name for name, comp in components.items()
                if str(comp.get("version", "")).strip() in ("", "latest")]
    assert floating == []
    for name, comp in components.items():
        steps = [step["version"] for step in comp.get("upgradePath", [])]
        assert comp["version"] not in steps, name
        assert len(set(steps)) == len(steps), name


def test_traefik_waits_only_for_metallb():
    # Traefik needs MetalLB for its LoadBalancer IP (the operator's helm
    # wait), not cert-manager: that dependency came from ingress-nginx.
    with open(os.path.join(BOOTC, "overlay", "usr", "local", "share",
                           "k4all-release.yaml"), encoding="utf-8") as fh:
        components = yaml.safe_load(fh)["spec"]["components"]
    assert components["traefik"]["dependsOn"] == ["metallb"]


def test_traefik_image_ships_with_the_image():
    # Traefik replaces ingress-nginx during a manifest sync; k4all-upgrade
    # loads the shipped images first, so the routes come back without a pull.
    _, text = containerfile_args()
    assert "helm show chart traefik" in text
    assert '"docker.io/traefik:${TRAEFIK_TAG}"' in text


# --- ingress: Traefik only, from v2.4.0 ---------------------------------------
REDIRECT = "traefik-redirect-https@kubernetescrd"
MIDDLEWARE_ANNOTATION = "traefik.ingress.kubernetes.io/router.middlewares"


def release_components():
    with open(os.path.join(BOOTC, "overlay", "usr", "local", "share",
                           "k4all-release.yaml"), encoding="utf-8") as fh:
        return yaml.safe_load(fh)["spec"]["components"]


def nginx_leftovers(node, path="values"):
    """Paths of ingress-nginx classes and annotations inside chart values."""
    found = []
    if isinstance(node, dict):
        for key, value in node.items():
            here = "%s.%s" % (path, key)
            if str(key).startswith("nginx.ingress.kubernetes.io/"):
                found.append(here)
            elif key in ("ingressClassName", "className", "ingressClass") \
                    and value == "nginx":
                found.append(here)
            else:
                found += nginx_leftovers(value, here)
    elif isinstance(node, list):
        for i, value in enumerate(node):
            found += nginx_leftovers(value, "%s[%d]" % (path, i))
    return found


def test_k4all_routes_use_the_traefik_class():
    # From v2.4.0 k4all no longer points at ingress-nginx: its own routes use
    # the traefik class and the redirect Middleware. Only traefik's nginx
    # IngressClass stays, for users' Ingresses.
    components = release_components()
    for name, comp in components.items():
        values = dict(comp.get("values") or {})
        if name == "traefik":
            values["extraObjects"] = [o for o in values["extraObjects"]
                                      if o["kind"] != "IngressClass"]
        assert nginx_leftovers(values) == [], name
    for name, ingress in (
            ("headlamp", components["headlamp"]["values"]["ingress"]),
            ("argocd", components["argocd"]["values"]["server"]["ingress"])):
        assert ingress["ingressClassName"] == "traefik", name
        assert ingress["annotations"] == {MIDDLEWARE_ANNOTATION: REDIRECT}, name
    # The headlamp hook writes the dashboard route once the Middleware is there.
    assert "traefik" in components["headlamp"]["dependsOn"]
    assert "traefik" in components["argocd"]["dependsOn"]


def test_traefik_ships_the_redirect_middleware():
    values = release_components()["traefik"]["values"]
    assert values["providers"]["kubernetesCRD"]["enabled"] is True
    middlewares = [o for o in values["extraObjects"] if o["kind"] == "Middleware"]
    assert middlewares == [{
        "apiVersion": "traefik.io/v1alpha1", "kind": "Middleware",
        "metadata": {"name": "redirect-https", "namespace": "traefik"},
        "spec": {"redirectScheme": {"scheme": "https", "permanent": True}}}]
    meta = middlewares[0]["metadata"]
    assert REDIRECT == "%s-%s@kubernetescrd" % (meta["namespace"], meta["name"])
    nginx = [o for o in values["extraObjects"] if o["kind"] == "IngressClass"]
    assert [o["metadata"]["name"] for o in nginx] == ["nginx"]
    assert nginx[0]["metadata"]["annotations"] == {
        "ingressclass.kubernetes.io/is-default-class": "false"}


def test_ingress_nginx_is_gone_from_the_release():
    # Every cluster passes v2.4.0 (a minor), whose sync uninstalled
    # ingress-nginx (management: Removed); from v2.6.0 the manifest no longer
    # lists it, and nothing may depend on it.
    components = release_components()
    assert "ingress-nginx" not in components
    for name, comp in components.items():
        assert "ingress-nginx" not in comp.get("dependsOn", []), name
    graph = ku.load_graph(yaml.safe_load(read(BOOTC, "upgrade", "releases.yaml")))
    removed_in = [r for r in graph if r.version == "v2.4.0"]
    assert removed_in and removed_in[0].kind == "minor", \
        "the release that uninstalls ingress-nginx must be a mandatory stop"
    assert removed_in[0].sync_manifest, \
        "and it must sync its ReleaseManifest, or the uninstall never happens"


def test_the_dashboards_names_are_the_operators_alone():
    # The headlamp hook of k4all-operator v0.9.0 writes them all; a second
    # writer on a node disagrees with it. A node only enables units it has.
    dispatcher = read(BIN, "k4all-role-dispatcher.sh")
    for unit in re.findall(r"systemctl enable (\S+)", dispatcher):
        assert os.path.exists(os.path.join(BOOTC, "systemd", unit)), unit
    for folder, _, files in os.walk(BIN):
        for name in files:
            with open(os.path.join(folder, name), encoding="utf-8", errors="replace") as fh:
                assert not re.search(r"kubectl[^\n]* (patch|apply|replace) ingress\b", fh.read()), name


def test_image_records_its_release():
    _, text = containerfile_args()
    assert '"${K4ALL_VERSION}" > /usr/local/share/k4all-upgrade/version' in text
    assert "/usr/local/share/k4all-upgrade/releases.json" in text
    for label in ("io.k4all.version", "io.k4all.kubernetes", "io.k4all.crio",
                  "io.k4all.fedora"):
        assert label in text


# --- unattended upgrades ------------------------------------------------------
def test_bootc_auto_update_timer_is_masked():
    _, text = containerfile_args()
    assert "systemctl mask bootc-fetch-apply-updates.timer" in text


def test_k4all_upgrade_units_are_installed_and_enabled():
    _, text = containerfile_args()
    assert "systemctl enable k4all-upgrade.timer" in text
    assert "systemctl enable k4all-upgrade-resume.service" in text
    for unit in ("k4all-upgrade.timer", "k4all-upgrade.service",
                 "k4all-upgrade-resume.service"):
        assert os.path.exists(os.path.join(BOOTC, "systemd", unit)), unit
    resume = read(BOOTC, "systemd", "k4all-upgrade-resume.service")
    assert "Type=exec" in resume, "post-boot checks must not block boot"
    # --boot: only hops past their reboot (a waiting hop is the timer's)
    assert "ExecStart=/usr/local/bin/k4all-upgrade resume --boot" in resume
    assert ku.build_parser().parse_args(["resume", "--boot"]).boot


def test_upgrade_agent_timer_is_installed_and_enabled():
    # The ClusterUpgrade protocol: the agent reads upgrade-target every
    # minute and right after boot, behind the resume of a hop. Until an
    # operator writes upgrade-target (from v2.4.0) it only publishes the
    # node's release and node-type.
    _, text = containerfile_args()
    assert "systemctl enable k4all-upgrade-agent.timer" in text
    for unit in ("k4all-upgrade-agent.timer", "k4all-upgrade-agent.service"):
        assert os.path.exists(os.path.join(BOOTC, "systemd", unit)), unit
    service = read(BOOTC, "systemd", "k4all-upgrade-agent.service")
    assert "ExecStart=/usr/local/bin/k4all-upgrade agent" in service
    assert "Type=oneshot" in service, "a hop must not run twice"
    assert re.search(r"^After=.*\bk4all-upgrade-resume\.service\b", service, re.M)
    assert "[Install]" not in service, "started by the timer only"
    timer = read(BOOTC, "systemd", "k4all-upgrade-agent.timer")
    assert re.search(r"^OnCalendar=minutely$", timer, re.M)
    assert re.search(r"^OnBootSec=\S+$", timer, re.M)
    assert "WantedBy=timers.target" in timer
    assert ku.build_parser().parse_args(["agent"]).command == "agent"


def test_upgrade_tool_is_executable():
    assert os.access(os.path.join(BIN, "k4all-upgrade"), os.X_OK)


# --- scripts that later hops rely on ---------------------------------------
def test_role_dispatcher_runs_on_every_boot():
    unit = read(BOOTC, "systemd", "fck8s-role-dispatcher.service")
    assert "role-dispatcher.done" not in unit
    script = read(BIN, "k4all-role-dispatcher.sh")
    assert "STAMP_FILE" in script and "copy_overrides \"$OVERRIDES_BASE/$dir\" scripts" in script


def test_kubeadm_configs_are_v1beta4_without_flexvolume_flag():
    # v1beta3 goes away in kubeadm 1.37; the controller-manager flex mount
    # in kubeadm 1.36.
    for role in ("bootstrap", "control", "worker"):
        docs = list(yaml.safe_load_all(read(BIN, "overrides", role,
                                            "k8s-config-%s.yaml" % role)))
        for doc in docs:
            if doc["apiVersion"].startswith("kubelet.config.k8s.io/"):
                continue
            assert doc["apiVersion"] == "kubeadm.k8s.io/v1beta4", role
            cm = doc.get("controllerManager") or {}
            names = [a["name"] for a in cm.get("extraArgs") or []]
            assert "flex-volume-plugin-dir" not in names, role


def test_bootstrap_kubelet_config_allows_250_pods():
    # kubeadm init stores it in kube-system/kubelet-config, which the nodes
    # that join later download; kubeadm refuses the same kind twice.
    docs = list(yaml.safe_load_all(read(BIN, "overrides", "bootstrap",
                                        "k8s-config-bootstrap.yaml")))
    kubelet = [d for d in docs if d["kind"] == "KubeletConfiguration"]
    assert len(kubelet) == 1
    assert kubelet[0]["apiVersion"] == "kubelet.config.k8s.io/v1beta1"
    assert kubelet[0]["maxPods"] == 250


def test_new_installs_own_the_250_pods_kubeadm_gives_them():
    # A new install's ClusterConfig owns maxPods (spec §3), with the value
    # kubeadm's bootstrap config gives the cluster, so the node settings
    # controller finds kubelet-config as it wants it: no rollout after the
    # install. kubeadm init takes the value of /etc/k4all-config.yaml, so a
    # kickstart's own maxPods agrees too.
    with open(os.path.join(BOOTC, "overlay", "etc", "k4all-config.yaml.default"),
              encoding="utf-8") as fh:
        default = yaml.safe_load(fh)["spec"]
    docs = list(yaml.safe_load_all(read(BIN, "overrides", "bootstrap",
                                        "k8s-config-bootstrap.yaml")))
    [kubelet] = [d for d in docs if d["kind"] == "KubeletConfiguration"]
    assert default["nodes"]["kubelet"]["maxPods"] == kubelet["maxPods"] == 250
    script = read(BIN, "overrides", "bootstrap", "setup-k8s-init.sh")
    assert "'.spec.nodes.kubelet.maxPods // 250'" in script
    assert '(select(.kind == "KubeletConfiguration") | .maxPods) = ' in script


def test_bootstrap_init_pins_the_control_plane_to_the_kubelet():
    script = read(BIN, "overrides", "bootstrap", "setup-k8s-init.sh")
    assert ".kubernetesVersion) = " in script


def test_ph3_never_resets_an_existing_cluster():
    script = read(BIN, "overrides", "bootstrap-control", "setup-k8s-ph3.sh")
    guard = script.index("/etc/kubernetes/admin.conf")
    reset = script.index("kubeadm reset --force")
    assert guard < reset


def test_release_helpers_read_spec_components():
    utils = read(BIN, "k4all-utils")
    assert '".components.' not in utils
    assert ".spec.components." in utils


def test_backup_and_restore_keep_the_yaml_config():
    assert "/etc/k4all-config.yaml" in read(BIN, "k4all-backup.sh")
    assert "k4all-config.yaml" in read(BIN, "k4all-restore.sh")


def test_short_image_names_resolve_on_docker_io_only():
    # CRI-O 1.35 enforces short-name mode: with Fedora's three search
    # registries "nginx:latest" is ambiguous and the pod never starts.
    conf = read(BOOTC, "overlay", "etc", "containers", "registries.conf.d",
                "50-k4all-short-names.conf")
    lines = [l for l in conf.splitlines() if l.strip() and not l.startswith("#")]
    assert lines == ['unqualified-search-registries = ["docker.io"]']
    text = read(BOOTC, "Containerfile")
    assert "/etc/containers/registries.conf.d/50-k4all-short-names.conf" in text


def test_kube_vip_is_the_hosts():
    # Operators up to v0.4.x rewrite a Managed static-pod kube-vip as a Pod
    # with the image alone, and the API VIP goes away. From v2.4.0 the
    # manifest also pins the version k4all-upgrade writes.
    with open(os.path.join(BOOTC, "overlay", "usr", "local", "share",
                           "k4all-release.yaml"), encoding="utf-8") as fh:
        kube_vip = yaml.safe_load(fh)["spec"]["components"]["kube-vip"]
    assert kube_vip["management"] == "Unmanaged"
    assert re.fullmatch(r"v\d+\.\d+\.\d+", kube_vip["version"])


def test_rook_is_optional():
    # Rook comes only with its feature: an operator that does not know the
    # "rook" gate (before k4all v2.7.0) treats it as off and skips both
    # charts. The CSI drivers need the ceph-csi operator and the Driver CRD
    # of the rook-ceph chart.
    components = release_components()
    for name in ("rook-ceph", "ceph-csi-drivers"):
        assert components[name]["featureGate"] == "rook", name
        assert components[name]["namespace"] == "rook-ceph", name
    assert "rook-ceph" in components["ceph-csi-drivers"]["dependsOn"]


def test_cairn_goes_before_rook():
    # The reconciler uninstalls a feature's components in reverse
    # dependency order (consoles first): without dependsOn, Cairn's roles
    # went first only by a tie-break on names.
    assert release_components()["cairn"]["dependsOn"] == ["rook-ceph"]


def test_rook_runs_under_selinux_with_snapshots():
    # k4all nodes enforce SELinux: without privileged pods Rook cannot chown
    # /var/lib/rook. Without the snapshotter sidecar (snapshotPolicy none, the
    # chart's default) a VolumeSnapshot of ceph-rbd never becomes ready.
    components = release_components()
    assert components["rook-ceph"]["values"]["hostpathRequiresPrivileged"] is True
    rbd = components["ceph-csi-drivers"]["values"]["drivers"]["rbd"]
    assert rbd["name"] == "rook-ceph.rbd.csi.ceph.com"
    assert rbd["snapshotPolicy"] == "volumeSnapshot"


def test_ceph_csi_plugins_log_to_their_output():
    # #122: with log rotation on (the chart's default, in its defaults and
    # in each driver) the unprivileged controller plugins log to a file on
    # a hostPath SELinux does not let them write, and exit at their first
    # error line. Off in both places: a driver's own value wins over the
    # defaults, and the chart sets one in every driver.
    values = release_components()["ceph-csi-drivers"]["values"]
    defaults = values["operatorConfig"]["driverSpecDefaults"]
    assert defaults["log"]["rotation"]["enabled"] is False
    for name, driver in values["drivers"].items():
        assert driver["log"]["rotation"]["enabled"] is False, name
    # not by making them privileged, which would widen them
    for spec in [defaults] + list(values["drivers"].values()):
        assert not (spec.get("controllerPlugin") or {}).get("privileged")


def test_the_cephfs_driver_is_declared_as_the_operator_renders_it():
    # The operator of k4all v2.7.2 turns the CephFS driver on (enabled,
    # snapshotPolicy volumeSnapshot, as RBD's) while CephFS is wanted or a
    # volume of it exists; the release leaves it off, so an older operator
    # never runs it, under the provisioner name of the ceph-cephfs class.
    cephfs = release_components()["ceph-csi-drivers"]["values"]["drivers"]["cephfs"]
    assert cephfs["enabled"] is False
    assert cephfs["name"] == "rook-ceph.cephfs.csi.ceph.com"
    assert cephfs["snapshotPolicy"] == "volumeSnapshot"


def test_the_cephcsi_image_is_a_standard_build_tag():
    # #121: the operator's image rule starts from the component's image and
    # adds "-rocky9" for CPUs below x86-64-v3, so it is the standard build,
    # named by tag (a digest has no "-rocky9" twin). Helm does not read it.
    comp = release_components()["ceph-csi-drivers"]
    assert re.fullmatch(r"quay\.io/cephcsi/cephcsi:v\d+\.\d+\.\d+", comp["image"]), \
        comp["image"]
    assert "image" not in comp["values"] and "cephcsi" not in comp["values"]


def test_nfs_is_optional_and_makes_no_class_of_its_own():
    # features.nfs (gate nfs: an older operator skips it). The operator's
    # hook makes the StorageClasses, their mount-option Secrets and the
    # VolumeSnapshotClass nfs; the snapshot API comes from the
    # snapshot-controller component, not from the chart.
    comp = release_components()["csi-driver-nfs"]
    assert comp["type"] == "helm" and comp["chart"] == "csi-driver-nfs"
    assert comp["featureGate"] == "nfs"
    assert comp["namespace"] == "csi-nfs"
    # the chart index lists versions without a "v" (chart = driver version)
    assert re.fullmatch(r"\d+\.\d+\.\d+", comp["version"]), comp["version"]
    values = comp["values"]
    assert values["storageClass"]["create"] is False
    assert values["volumeSnapshotClass"]["create"] is False
    assert values["externalSnapshotter"]["enabled"] is False
    assert values["controller"]["replicas"] == 1
    assert values["driver"]["mountPermissions"] == 0
    assert set(comp["dependsOn"]) == {"calico", "cilium"}


SNAPSHOTTER = "https://raw.githubusercontent.com/kubernetes-csi/external-snapshotter/{{ version }}/"
SNAPSHOT_CRDS = [
    "snapshot.storage.k8s.io_volumesnapshotclasses.yaml",
    "snapshot.storage.k8s.io_volumesnapshotcontents.yaml",
    "snapshot.storage.k8s.io_volumesnapshots.yaml",
    "groupsnapshot.storage.k8s.io_volumegroupsnapshotclasses.yaml",
    "groupsnapshot.storage.k8s.io_volumegroupsnapshotcontents.yaml",
    "groupsnapshot.storage.k8s.io_volumegroupsnapshots.yaml",
]


def test_snapshot_controller_comes_with_virt_or_rook():
    # D13: VM snapshots (KubeVirt, Hangar), CDI's snapshot clones and
    # ceph-rbd's VolumeSnapshotClass need the snapshot API and its
    # controller. Gate "snapshots": on with virt or rook; an operator that
    # does not know it (before k4all v2.7.0) installs nothing.
    comp = release_components()["snapshot-controller"]
    assert comp["type"] == "manifest"
    assert comp["featureGate"] == "snapshots"
    assert re.fullmatch(r"v\d+\.\d+\.\d+", comp["version"])
    # The CRDs first (the Deployment's informers need them), then RBAC,
    # all at the pinned tag.
    assert comp["sources"] == (
        [SNAPSHOTTER + "client/config/crd/" + crd for crd in SNAPSHOT_CRDS]
        + [SNAPSHOTTER + "deploy/kubernetes/snapshot-controller/rbac-snapshot-controller.yaml"])
    # Upstream's files carry kube-system; a component namespace would also
    # land on the CRDs and ClusterRoles the operator's list does not know.
    assert "namespace" not in comp
    assert set(comp["dependsOn"]) == {"calico", "cilium"}


def test_snapshot_controller_runs_the_pinned_image():
    # The setup file of a tag runs the previous release's image (v8.7.0's
    # runs v8.6.0): the Deployment is inline, its image bumped with version.
    comp = release_components()["snapshot-controller"]
    docs = [yaml.safe_load(m) for m in comp["inlineManifests"]]
    assert [(d["kind"], d["metadata"]["namespace"], d["metadata"]["name"]) for d in docs] == \
        [("Deployment", "kube-system", "snapshot-controller")]
    pod = docs[0]["spec"]["template"]["spec"]
    assert pod["serviceAccountName"] == "snapshot-controller"
    [container] = pod["containers"]
    assert container["image"] == \
        "registry.k8s.io/sig-storage/snapshot-controller:" + comp["version"]
    assert "--leader-election=true" in container["args"]


def test_snapshot_users_come_after_the_snapshot_controller():
    # Ordering only (dependsOn of an inactive component is ignored): the
    # API is there when the Rook hook seeds ceph-rbd's VolumeSnapshotClass,
    # when the CSI drivers' snapshotter sidecar starts, and when KubeVirt,
    # CDI and Hangar first look for it.
    components = release_components()
    for name in ("rook-ceph", "ceph-csi-drivers", "kubevirt", "hangar"):
        assert "snapshot-controller" in components[name]["dependsOn"], name


def test_kubevirt_live_migrates_its_workloads():
    # D3: a release invariant. After a KubeVirt update the VMs move to the
    # new virt-launcher by live migration (those that cannot migrate keep
    # running on the old one). A merge patch after upstream's CR, whose
    # workloadUpdateStrategy is {}: the operator's apply does not undo it.
    patches = [p for p in release_components()["kubevirt"]["patches"]
               if p["target"]["kind"] == "KubeVirt"]
    methods = [json.loads(p["patch"]).get("spec", {}).get("workloadUpdateStrategy")
               for p in patches]
    methods = [m for m in methods if m]
    assert methods == [{"workloadUpdateMethods": ["LiveMigrate"]}]
    patch = next(p for p in patches if "workloadUpdateStrategy" in p["patch"])
    assert patch["type"] == "merge"
    assert patch["target"] == {"apiVersion": "kubevirt.io/v1", "kind": "KubeVirt",
                               "name": "kubevirt", "namespace": "kubevirt"}


def test_topolvm_volumes_wait_for_their_pod():
    # Multi-node lab: with Immediate binding a PVC got its volume on the
    # control plane while its pod was meant for the worker, and the pod
    # stayed Pending. k4all's storageClasses list replaces the chart's,
    # which sets WaitForFirstConsumer.
    manifest = yaml.safe_load(read(BOOTC, "overlay", "usr", "local", "share",
                                   "k4all-release.yaml"))
    classes = manifest["spec"]["components"]["topolvm"]["values"]["storageClasses"]
    assert classes
    for entry in classes:
        assert entry["storageClass"]["volumeBindingMode"] == \
            "WaitForFirstConsumer", entry["name"]


def test_topolvm_controller_rolls_out_on_a_single_node():
    # One replica plus the chart's required anti-affinity: a surge rollout
    # never completes on a single node (seen in the lab after the v2.4.0 sync).
    manifest = yaml.safe_load(read(BOOTC, "overlay", "usr", "local", "share",
                                   "k4all-release.yaml"))
    controller = manifest["spec"]["components"]["topolvm"]["values"]["controller"]
    assert controller["replicaCount"] == 1
    rolling = controller["updateStrategy"]["rollingUpdate"]
    assert rolling["maxSurge"] == 0 and rolling["maxUnavailable"] == 1


# wait-for-lvmd runs the chart's own image, already on every node.
TOPOLVM_IMAGE = "ghcr.io/topolvm/topolvm-with-sidecar"
LVMD_SOCKET = "/run/topolvm/lvmd.sock"


def topolvm_component():
    return yaml.safe_load(read(BOOTC, "overlay", "usr", "local", "share",
                               "k4all-release.yaml"))["spec"]["components"]["topolvm"]


def wait_for_lvmd(values):
    wait = [c for c in values["node"].get("initContainers") or []
            if c.get("name") == "wait-for-lvmd"]
    assert len(wait) == 1, "topolvm-node has no wait-for-lvmd initContainer"
    return wait[0]


def test_topolvm_node_waits_for_lvmd():
    # #61: topolvm-node exits when lvmd's socket is not there, and lvmd is
    # another DaemonSet: on a node that joined or booted, topolvm-node
    # crash-looped until its back-off reached a start after lvmd's.
    topolvm = topolvm_component()
    values = topolvm["values"]
    assert not values["node"].get("lvmdEmbedded"), \
        "the embedded lvmd has no socket: drop wait-for-lvmd with it"
    assert values["node"].get("lvmdSocket", LVMD_SOCKET) == LVMD_SOCKET
    assert values["lvmd"].get("socketName", LVMD_SOCKET) == LVMD_SOCKET
    wait = wait_for_lvmd(values)
    # By tag and digest. That they are the pinned chart's needs the chart: the
    # check `chart-pins` compares them, for the images that the policy names.
    assert re.fullmatch(re.escape(TOPOLVM_IMAGE) + r":\d+\.\d+\.\d+@sha256:[0-9a-f]{64}",
                        wait["image"])
    policy = yaml.safe_load(read(BOOTC, "upgrade", "bump-policy.yaml"))["components"]["topolvm"]
    assert policy["pins"] == ["topolvm.version"] and policy["appPins"] == [TOPOLVM_IMAGE]
    assert wait["command"][:2] == ["/bin/sh", "-c"]
    # The chart's volume for lvmd's socket directory, read-only.
    assert wait["volumeMounts"] == [{"name": "lvmd-socket-dir",
                                     "mountPath": os.path.dirname(LVMD_SOCKET),
                                     "readOnly": True}]


def test_wait_for_lvmd_may_stat_the_socket_under_selinux():
    # lvmd's socket is container_var_run_t on the host. A container_t process
    # gets "Permission denied" on its stat, so `[ -S ]` stays false and
    # topolvm-node never left Init on an enforcing node (v2.6.5 VM test).
    # topolvm-node and lvmd run privileged (spc_t); the init container needs
    # the same SELinux type, nothing more.
    wait = wait_for_lvmd(topolvm_component()["values"])
    ctx = wait.get("securityContext") or {}
    assert (ctx.get("seLinuxOptions") or {}).get("type") == "spc_t"
    assert not ctx.get("privileged")
    assert ctx.get("capabilities", {}).get("drop") == ["ALL"]


def run_wait_for_lvmd(tmp_path):
    script = wait_for_lvmd(topolvm_component()["values"])["command"][2]
    assert LVMD_SOCKET in script
    socket_dir = tmp_path / "topolvm"
    socket_dir.mkdir()
    script = script.replace(os.path.dirname(LVMD_SOCKET), str(socket_dir))
    proc = subprocess.Popen(["/bin/sh", "-c", script], stdout=subprocess.PIPE,
                            text=True)
    return proc, socket_dir / os.path.basename(LVMD_SOCKET)


def test_wait_for_lvmd_ends_once_the_socket_listens(tmp_path):
    proc, path = run_wait_for_lvmd(tmp_path)
    try:
        path.touch()  # a plain file is not lvmd's socket
        with pytest.raises(subprocess.TimeoutExpired):
            proc.wait(timeout=1.5)
        path.unlink()
        lvmd = socket.socket(socket.AF_UNIX)
        lvmd.bind(str(path))
        lvmd.listen(1)
        assert proc.wait(timeout=5) == 0
        lvmd.close()
    finally:
        proc.kill()
        proc.wait()


def test_wait_for_lvmd_stops_on_sigterm(tmp_path):
    # As PID 1 without a trap the shell ignores SIGTERM: a pod deleted while
    # it waits would last its whole grace period.
    proc, _ = run_wait_for_lvmd(tmp_path)
    try:
        with pytest.raises(subprocess.TimeoutExpired):
            proc.wait(timeout=0.5)
        proc.send_signal(signal.SIGTERM)
        assert proc.wait(timeout=5) == 143
    finally:
        proc.kill()
        proc.wait()


def test_etcd_tools_come_from_the_etcd_image():
    # The image has no etcd package from Fedora 45 on.
    install = read(BOOTC, "Containerfile").split("dnf clean all")[0]
    assert not re.search(r"^\s+etcd\b", install, re.M)
    assert "--entrypoint /usr/local/bin/etcdctl" in read(BIN, "k4all-backup.sh")
    restore = read(BIN, "k4all-restore.sh")
    assert "--entrypoint /usr/local/bin/etcdutl" in restore


def test_fedora_repos_are_visible_to_the_iso_build():
    # bootc-image-builder reads /etc/yum.repos.d only; Fedora 45 ships its
    # repo files in /usr/share/dnf5/repos.d.
    text = read(BOOTC, "Containerfile")
    assert "/usr/share/dnf5/repos.d/*.repo" in text
    # Relative: the builder mounts the image under another root, so an
    # absolute link resolves outside it (the ISO build then fails again).
    assert 'ln -s "../../usr/share/dnf5/repos.d/$b" "/etc/yum.repos.d/$b"' in text


def test_crio_finds_the_container_policy_on_fedora_45():
    # containers-common 0.69 (Fedora 45) ships policy.json and registries.conf
    # under /usr/share/containers; CRI-O only reads /etc/containers/policy.json
    # and every pull failed after the F43 -> F45 hop.
    text = read(BOOTC, "Containerfile")
    assert "for f in policy.json registries.conf" in text
    assert 'ln -s "../../usr/share/containers/$f" "/etc/containers/$f"' in text


def test_no_device_trees_in_the_image():
    # ostree copies /usr/lib/modules/<kernel>/dtb to /boot with every kernel:
    # 106 MB on arm64. After the packages: one of them could bring a kernel.
    packages, rest = read(BOOTC, "Containerfile").split("dnf clean all", 1)
    assert "\nRUN rm -rf /usr/lib/modules/*/dtb/*\n" in rest
    assert "dnf install" not in rest and "dtb" not in packages


def test_lvm_setup_keeps_thick_volumes():
    script = read(BIN, "setup-lvm.sh")
    assert "lvs --noheadings -o lv_name vg_data" in script


def test_update_node_delegates_to_k4all_upgrade():
    script = read(BIN, "update-node.sh")
    assert "k4all-upgrade run" in script
    assert "bootc upgrade" not in script


def test_deploy_operator_fallback_paths_exist_in_the_image():
    script = read(BIN, "deploy-operator.sh")
    _, text = containerfile_args()
    assert "/usr/local/share/k4all-operator/install.yaml" not in script
    assert "/usr/local/share/k4all-operator-install.yaml" in script
    assert "/usr/local/share/k4all-operator-install.yaml" in text
    assert "prerelease == false" in script


def test_headlamp_carries_the_pinned_k4all_plugin():
    # The k4all Headlamp plugin is an image that an initContainer copies into
    # Headlamp's plugins dir. Pinned per release like every component: a
    # floating tag would change the UI outside any k4all upgrade, and
    # IfNotPresent would keep whichever build a node pulled first.
    with open(os.path.join(BOOTC, "overlay", "usr", "local", "share",
                           "k4all-release.yaml"), encoding="utf-8") as fh:
        values = yaml.safe_load(fh)["spec"]["components"]["headlamp"]["values"]
    plugin = [c for c in values.get("initContainers") or []
              if c.get("name") == "k4all-plugin"]
    assert len(plugin) == 1, "headlamp has no k4all-plugin initContainer"
    image = plugin[0]["image"]
    repo, _, tag = image.split("@")[0].rpartition(":")
    assert repo == "ghcr.io/gpillon/k4all-headlamp-plugin", image
    assert re.fullmatch(r"\d+\.\d+\.\d+(-[0-9A-Za-z.-]+)?", tag), \
        "the plugin image needs a release tag, not %r" % tag
    assert any(v.get("name") == "k4all-plugin" and "emptyDir" in v
               for v in values.get("volumes") or [])
    mount = "%s/k4all-headlamp-plugin" % values["config"]["pluginsDir"].rstrip("/")
    assert any(m.get("name") == "k4all-plugin" and m.get("mountPath") == mount
               and m.get("readOnly") is True
               for m in values.get("volumeMounts") or []), mount


# --- Hangar and Cairn (k4all v2.7.0) ---------------------------------------
# The operator's headlamp hook leaves out a plugin's entries, found by these
# names, while its feature is off (hooks/headlamp_plugins.go).
CONSOLE_PLUGINS = {
    "hangar": ("hangar-plugin", "ghcr.io/kalik1/hangar-headlamp-plugin", "virt"),
    "cairn": ("cairn-plugin", "ghcr.io/kalik1/cairn-headlamp-plugin", "rook"),
    "cloister": ("cloister-plugin", "ghcr.io/kalik1/cloister-headlamp-plugin", "cloister"),
    "galleria": ("galleria-plugin", "ghcr.io/kalik1/galleria-headlamp-plugin", "galleria"),
}


def plugin_tag(values, name, repo):
    plugin = [c for c in values.get("initContainers") or []
              if c.get("name") == name]
    assert len(plugin) == 1, "headlamp has no %s initContainer" % name
    image_repo, _, tag = plugin[0]["image"].split("@")[0].rpartition(":")
    assert image_repo == repo, plugin[0]["image"]
    assert re.fullmatch(r"\d+\.\d+\.\d+(-[0-9A-Za-z.-]+)?", tag), \
        "the %s image needs a release tag, not %r" % (name, tag)
    return tag


def test_headlamp_carries_the_pinned_console_plugins():
    # Hangar (KubeVirt), Cairn (Rook), Cloister and Galleria are copied into Headlamp
    # like the k4all plugin: pinned images, an emptyDir each, mounted read-only at
    # <pluginsDir>/<package name>, the folder Headlamp loads the plugin from.
    values = release_components()["headlamp"]["values"]
    for component, (name, repo, _) in CONSOLE_PLUGINS.items():
        plugin_tag(values, name, repo)
        assert any(v.get("name") == name and "emptyDir" in v
                   for v in values.get("volumes") or []), name
        mount = "%s/%s-headlamp-plugin" % (
            values["config"]["pluginsDir"].rstrip("/"), component)
        assert any(m.get("name") == name and m.get("mountPath") == mount
                   and m.get("readOnly") is True
                   for m in values.get("volumeMounts") or []), mount


def test_headlamp_reads_the_hosted_clusters_cloister_lists():
    # Cloister keeps a kubeconfig without credentials in the ConfigMap
    # cloister-clusters of Headlamp's namespace (spec.access.listInHeadlamp
    # of a hosted cluster). Headlamp reads it as a second kubeconfig, and
    # again when it changes: that needs watchPlugins in a cluster, and the
    # ConfigMap mounted as a directory (a subPath file is never updated).
    # optional: the pod starts without Cloister.
    component = release_components()["headlamp"]
    values = component["values"]
    assert component["namespace"] == "headlamp", \
        "Cloister's chart writes the list to the namespace headlamp"
    volume = [v for v in values["volumes"] if v.get("name") == "cloister-clusters"]
    assert volume == [{"name": "cloister-clusters", "configMap": {
        "name": "cloister-clusters", "optional": True}}], volume
    mount = [m for m in values["volumeMounts"] if m.get("name") == "cloister-clusters"]
    assert len(mount) == 1 and mount[0].get("readOnly") is True, mount
    assert "subPath" not in mount[0], "a subPath mount is never updated"
    path = mount[0]["mountPath"].rstrip("/")
    assert not path.startswith(values["config"]["pluginsDir"].rstrip("/")), \
        "Headlamp would take the list for a plugin"
    assert "-kubeconfig=%s/config" % path in values["config"]["extraArgs"]
    assert values["config"]["watchPlugins"] is True


def test_headlamp_says_whether_the_chart_binds_its_service_account():
    """From chart 0.47 the default (null) makes an upgrade read the binding of
    the cluster, and fail when it is not the one it expects."""
    values = release_components()["headlamp"]["values"]
    assert values["clusterRoleBinding"] == {"create": True}


def test_cert_manager_passes_through_every_minor():
    """Upstream supports one minor at a time (helm goes through each step)."""
    comp = release_components()["cert-manager"]
    minors = [int(version.split(".")[1]) for version in
              [step["version"] for step in comp["upgradePath"]] + [comp["version"]]]
    assert minors == list(range(minors[0], minors[-1] + 1))


def test_multus_has_memory_for_its_start():
    # With upstream's 50Mi its container was OOM-killed at its start.
    patch, = release_components()["multus-cni"]["patches"]
    container, = yaml.safe_load(patch["patch"])["spec"]["template"]["spec"]["containers"]
    assert container["name"] == "kube-multus"
    limit = re.fullmatch(r"(\d+)Mi", container["resources"]["limits"]["memory"])
    assert limit and int(limit.group(1)) >= 200


def test_the_hangar_plugin_volume_has_room_for_its_remote_desktop_client():
    # Hangar 0.3.0's plugin folder holds IronRDP's web client (about 5 MB)
    # and unpacks to about 7 MiB; the next IronRDP builds grow it. An
    # emptyDir over its sizeLimit gets Headlamp's pod evicted (k4all#192).
    values = release_components()["headlamp"]["values"]
    volume, = [v for v in values["volumes"] if v["name"] == "hangar-plugin"]
    limit = volume["emptyDir"]["sizeLimit"]
    assert limit.endswith("Mi") and int(limit[:-2]) >= 32, limit


# k4all component -> (console, file of the console's GitHub Release).
CONSOLE_BUNDLES = {
    "hangar": ("hangar", "hangar-cluster.yaml"),
    "hangar-node-agent": ("hangar", "hangar-node-agent.yaml"),
    # k4all v2.7.2, Hangar v0.2.0 (k4all-operator#66)
    "hangar-guest-bridge": ("hangar", "hangar-guest-bridge.yaml"),
    "cairn": ("cairn", "cairn-cluster.yaml"),
    "cloister-engine": ("cloister", "cloister-engine.yaml"),
    "cloister": ("cloister", "cloister-cluster.yaml"),
    "cloister-boot": ("cloister", "cloister-boot-alone.yaml"),
}
# The components with a gate of their own: the boot server runs without hosted clusters too.
OWN_GATES = {"cloister-boot": "cloisterBootServer"}


def test_console_cluster_objects_come_from_their_plugin_release():
    # Each console's cluster objects (roles, Hangar's delete protection,
    # node agent and guest bridge, Cloister, its engine and its boot server) are files of the
    # GitHub Release whose image Headlamp runs, behind the console's
    # feature: one release pins plugin and objects.
    components = release_components()
    values = components["headlamp"]["values"]
    for component, (console, asset) in CONSOLE_BUNDLES.items():
        name, repo, gate = CONSOLE_PLUGINS[console]
        comp = components[component]
        assert comp["type"] == "manifest", component
        assert comp["featureGate"] == OWN_GATES.get(component, gate), component
        assert comp["version"] == "v" + plugin_tag(values, name, repo), component
        assert comp["source"] == ("https://github.com/kalik1/%s/releases/"
                                  "download/{{ version }}/%s" % (console, asset))
        # Namespaced objects carry their namespace in the file: the
        # component's namespace would also be set on cluster-scoped kinds
        # the operator does not know (ValidatingAdmissionPolicy).
        assert "namespace" not in comp, component
    assert set(components["hangar"]["dependsOn"]) >= {"kubevirt", "cdi"}
    assert "kubevirt" in components["hangar-node-agent"]["dependsOn"]
    # the guest bridge reaches the VMs' libvirt sockets of KubeVirt's pods
    assert components["hangar-guest-bridge"]["dependsOn"] == ["kubevirt"]


def test_cloister_comes_after_its_engine_and_the_engine_after_cert_manager():
    # The engine's webhooks get their certificates from cert-manager, whose
    # CRDs its file uses; Cloister's controller watches the engine's CRDs. In
    # reverse on the way out: the boot server and Cloister first, then the engine.
    components = release_components()
    assert components["cloister-engine"]["dependsOn"] == ["cert-manager"]
    assert components["cloister"]["dependsOn"] == ["cloister-engine"]
    assert components["cloister-boot"]["dependsOn"] == ["cloister"]


def test_galleria_is_a_plugin_and_nothing_else():
    # features.galleria gates only Headlamp's galleria-plugin entries:
    # Galleria's hub and OLM are installed from Galleria when asked, so no
    # component of the release has the gate. The entry runs the command of
    # Galleria's image.
    components = release_components()
    assert not [n for n, c in components.items() if c.get("featureGate") == "galleria"]
    init, = [c for c in components["headlamp"]["values"]["initContainers"]
             if c["name"] == "galleria-plugin"]
    assert init["command"] == [
        "sh", "-c", "cp -R /plugins/galleria-headlamp-plugin/. /galleria-plugin/"]


def test_hangar_replaces_kubevirt_manager():
    # kubevirt-manager is Removed. Without sources an operator that removes
    # it from its manifests deletes nothing: the one pinned here removes it
    # through its kubevirt-manager hook, which keeps the PriorityClasses VMs
    # name, the image catalog with images in it and a namespace with the
    # user's objects. Nothing may depend on it any more.
    components = release_components()
    kvm = components["kubevirt-manager"]
    assert kvm["management"] == "Removed"
    for field in ("source", "sources", "inlineManifests", "patches"):
        assert field not in kvm, field
    for name, comp in components.items():
        assert "kubevirt-manager" not in comp.get("dependsOn", []), name


def test_kubevirt_and_cdi_pass_through_every_minor():
    """KubeVirt goes one minor at a time and never back; virtctl is its tag."""
    components = release_components()
    for name in ("kubevirt", "cdi"):
        comp = components[name]
        minors = [int(version.split(".")[1]) for version in
                  [step["version"] for step in comp["upgradePath"]] + [comp["version"]]]
        assert minors == list(range(minors[0], minors[-1] + 1)), name
    assert components["virtctl"]["version"] == components["kubevirt"]["version"]


def test_metadata_service_comes_with_the_operator():
    # k4all-metadata is the operator's own component: its image is built
    # and tagged with the operator's release, so a bump of one is a bump of
    # the other. No sources (the operator's hook renders its policies), so
    # an operator that does not know its gate must leave it out: under
    # featureGate virt an operator before v0.6.0 would fail it ("no source
    # URLs"). It needs KubeVirt's VirtualMachineInstance kind.
    components = release_components()
    md = components["k4all-metadata"]
    assert md["type"] == "manifest"
    assert md["version"] == components["k4all-operator"]["version"]
    assert md["image"] == "ghcr.io/gpillon/k4all-metadata:{{ version }}"
    assert md["featureGate"] == "virtMetadata"
    assert md["dependsOn"] == ["kubevirt"]
    for field in ("source", "sources", "inlineManifests", "patches", "namespace"):
        assert field not in md, field


def test_the_main_bridge_keeps_the_default_route():
    # #384: a NIC added to a running node took it (100, and the bridge had 800).
    where = os.path.join("usr", "lib", "NetworkManager", "conf.d")
    conf = configparser.ConfigParser()
    conf.read_string(read(BOOTC, "overlay", where, "40-k4all-main-bridge.conf"))
    (section,) = conf.sections()
    assert section.startswith("connection"), "a default for connections, with any suffix"
    assert conf[section]["match-device"] == "interface-name:ovs-bridge", \
        "no other device: a VLAN (400) must not win over the NIC of a node without the bridge"
    for family in ("ipv4", "ipv6"):
        assert 0 < int(conf[section][family + ".route-metric"]) < 100, "better than Ethernet"
    assert "COPY overlay/%s/ /%s/\n" % (where, where) in read(BOOTC, "Containerfile")
