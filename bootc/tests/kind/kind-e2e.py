#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""The operator's kind e2e with k4all's release manifests: what to run.

    kind-e2e.py affected < changed-files
    kind-e2e.py select --releases RELEASES.json --graph RELEASES.yaml
                       [--candidate VERSION] < tags
    kind-e2e.py operator RELEASE_MANIFEST
    kind-e2e.py prepare --from RELEASE_MANIFEST --to RELEASE_MANIFEST
                        --config CLUSTER_CONFIG --out DIR
    kind-e2e.py settled --manifest TO.yaml --release STATUS.json --pods PODS.json

affected  Prints true when a changed file (one per line on stdin) is the
          release manifest, this test or its workflow, false otherwise.
select    Prints from= and to=, the tags whose release manifests are
          installed first and upgraded to. from is the highest published
          release (`gh release list --json tagName,isDraft,isPrerelease`),
          below the candidate when there is one. to is empty for the
          checked-out manifest: without a candidate, and for a candidate
          that is not a tag yet but has its entry in releases.yaml.
operator  Prints version= and install=: the k4all-operator the manifest
          pins, and the URL of its install.yaml.
prepare   Writes from.yaml, to.yaml and cluster-config.yaml in DIR and
          prints the job summary (Markdown). The operator's e2e wants every
          component of a manifest Installed, and the operator skips the ones
          the ClusterConfig does not ask for: both manifests lose those, and
          what kind cannot run. A component is left out by a rule below or
          goes in: a new one without a feature gate is tested as it comes.
settled   Prints what is still wrong after the upgrade and fails if anything
          is: a component of to.yaml not at its version, a pod not Ready.
          The operator reports a Helm component Installed without its pods,
          and a rolling update keeps the old pod serving, so the e2e alone
          does not see an image that does not exist. The pods in
          PODS_NOT_IN_KIND may stay not Ready, but their images must pull.

Tags come one per line, as `git tag -l` prints them.
"""

import argparse
import importlib.machinery
import importlib.util
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, "..", "..", "overlay", "usr", "local", "bin",
                    "k4all-upgrade")

AFFECTED_FILES = (
    "bootc/overlay/usr/local/share/k4all-release.yaml",
    ".github/workflows/kind-e2e.yaml",
)
AFFECTED_DIRS = ("bootc/tests/kind/",)

OPERATOR = "k4all-operator"

# ClusterConfig features turned on for the test, and the feature gates that
# opens in the operator (FeatureEnabled in its internal/engine/deps.go).
FEATURES_ON = {
    "argocd": ("argocd",),
    "cloister": ("cloister",),
    "nfs": ("nfs", "snapshots"),
    "ovsCni": ("ovsCni",),
}

GATES_OFF = {
    "virt": "KubeVirt needs /dev/kvm in the node, or slow emulation",
    "virtMetadata": "serves KubeVirt's VMs, and KubeVirt is left out",
    "rook": "Ceph needs raw disks",
    "velero": "needs an object store for its backups",
}

LEFT_OUT = {
    "cilium": "the test runs on calico, and a cluster has one CNI",
    "cilium-cli": "goes with cilium",
    "kube-vip": "the host writes its static pod, for a cluster with HA",
    OPERATOR: "the test installs the pinned operator itself",
}

# Pods of installed components that cannot get Ready in kind, by the prefix
# of namespace/name.
PODS_NOT_IN_KIND = {
    "nmstate/nmstate-handler-": "needs the D-Bus socket of a host with NetworkManager",
    "topolvm-system/topolvm-lvmd-": "needs the LVM volume group vg_data",
    "topolvm-system/topolvm-node-": "waits for lvmd",
}

IMAGE_ERRORS = ("ErrImagePull", "ImagePullBackOff", "InvalidImageName",
                "ErrImageNeverPull")


def load_tool():
    """k4all-upgrade, for its version rules (as build-graph.py loads it)."""
    loader = importlib.machinery.SourceFileLoader("k4all_upgrade", TOOL)
    spec = importlib.util.spec_from_loader("k4all_upgrade", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def load_yaml(path):
    import yaml
    with open(path, encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def load_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def is_affected(paths):
    return any(path in AFFECTED_FILES or path.startswith(AFFECTED_DIRS)
               for path in paths)


def select(tool, releases, listed, tags, candidate=None):
    """(from, to) as the docstring says; ValueError when there is none."""
    published = [rel["tagName"] for rel in releases
                 if not rel["isDraft"] and not rel["isPrerelease"]
                 and tool.is_version(rel["tagName"])]
    to = ""
    if candidate:
        candidate = tool.normalize_version(candidate)
        key = tool.parse_version(candidate)
        published = [tag for tag in published if tool.parse_version(tag) < key]
        if candidate in tags:
            to = candidate
        elif candidate not in listed:
            raise ValueError("%s is neither a tag nor an entry of releases.yaml"
                             % candidate)
    if not published:
        raise ValueError("no published release%s"
                         % (" before %s" % candidate if candidate else ""))
    return max(published, key=tool.parse_version), to


def components_of(manifest):
    return (manifest.get("spec") or {}).get("components") or {}


def operator_pin(manifest):
    """(version, URL of install.yaml) of the operator the manifest pins."""
    spec = components_of(manifest).get(OPERATOR) or {}
    version, source = spec.get("version"), spec.get("source")
    if not version or not source:
        raise ValueError("the manifest pins no %s (version and source)" % OPERATOR)
    return version, source.replace("{{ version }}", version)


def reason_left_out(name, spec):
    """Why the test leaves the component out, or None."""
    if name in LEFT_OUT:
        return LEFT_OUT[name]
    gate = spec.get("featureGate")
    if gate and not any(gate in gates for gates in FEATURES_ON.values()):
        return GATES_OFF.get(gate, "its feature gate %s is not on in this test" % gate)
    if spec.get("management") == "Unmanaged":
        return "Unmanaged: the operator does not install it"
    return None


def split_components(components):
    """(names the test installs, {name left out: reason})."""
    left_out = {}
    for name, spec in components.items():
        reason = reason_left_out(name, spec)
        if reason:
            left_out[name] = reason
    return [name for name in components if name not in left_out], left_out


def filtered(manifest):
    """The manifest with only the components the test installs."""
    components = components_of(manifest)
    kept, _ = split_components(components)
    spec = dict(manifest["spec"], components={name: components[name] for name in kept})
    return dict(manifest, spec=spec)


def with_features(config):
    """The ClusterConfig with FEATURES_ON turned on."""
    spec = dict(config["spec"])
    spec["features"] = dict(spec.get("features") or {})
    for feature in FEATURES_ON:
        spec["features"][feature] = dict(spec["features"].get(feature) or {},
                                         enabled=True)
    return dict(config, spec=spec)


def summary(old, new):
    """The job summary: what is installed, and what is left out and why."""
    before = components_of(filtered(old))
    after = components_of(filtered(new))
    lines = ["### Installed in kind", "",
             "| Component | From | To |", "|---|---|---|"]
    for name, spec in after.items():
        target = ("removed" if spec.get("management") == "Removed"
                  else spec.get("version"))
        lines.append("| %s | %s | %s |"
                     % (name, before.get(name, {}).get("version", "-"), target))
    if before == after:
        lines += ["", "The two manifests are the same for these components: "
                      "nothing to upgrade in kind."]
    components = components_of(new)
    _, left_out = split_components(components)
    lines += ["", "### Left out in kind", "",
              "| Component | Version | Why |", "|---|---|---|"]
    lines += ["| %s | %s | %s |" % (name, components[name].get("version"), reason)
              for name, reason in left_out.items()]
    lines += ["", "### Installed, but these pods cannot run in kind", "",
              "| Pod | Why |", "|---|---|"]
    lines += ["| %s* | %s |" % item for item in PODS_NOT_IN_KIND.items()]
    return "\n".join(lines)


def component_problems(components, status):
    problems = []
    for name, spec in components.items():
        got = status.get(name) or {}
        if spec.get("management") == "Removed":
            want, reached = "Removed", got.get("state") == "Removed"
        else:
            want = "Installed %s" % spec.get("version")
            reached = (got.get("state") == "Installed"
                       and got.get("installedVersion") == spec.get("version"))
        if not reached:
            problems.append("component %s: want %s, is %s %s (%s)" % (
                name, want, got.get("state"), got.get("installedVersion", ""),
                got.get("message", "")))
    return problems


def pod_problem(pod):
    """Why the pod is a problem, or None."""
    meta, status = pod["metadata"], pod.get("status") or {}
    phase = status.get("phase")
    of_job = any(owner.get("kind") == "Job" for owner in meta.get("ownerReferences") or [])
    if meta.get("deletionTimestamp") or phase == "Succeeded" or (phase == "Failed" and of_job):
        return None
    if any(cond["type"] == "Ready" and cond["status"] == "True"
           for cond in status.get("conditions") or []):
        return None
    containers = ((status.get("initContainerStatuses") or [])
                  + (status.get("containerStatuses") or []))
    waiting = [((c.get("state") or {}).get("waiting") or {}).get("reason") for c in containers]
    waiting = [reason for reason in waiting if reason]
    name = "%s/%s" % (meta["namespace"], meta["name"])
    if (name.startswith(tuple(PODS_NOT_IN_KIND))
            and not any(reason in IMAGE_ERRORS for reason in waiting)):
        return None
    return "pod %s: not Ready, %s (%s)" % (name, phase, ", ".join(waiting) or "no reason")


def unsettled(manifest, release, pods):
    """What is still wrong in the cluster after the upgrade."""
    status = (release.get("status") or {}).get("components") or {}
    problems = component_problems(components_of(manifest), status)
    if not pods.get("items"):
        problems.append("the cluster has no pods")
    return problems + [p for p in map(pod_problem, pods.get("items") or []) if p]


def prepare(old, new, config, out):
    import yaml
    for name, data in (("from.yaml", filtered(old)), ("to.yaml", filtered(new)),
                       ("cluster-config.yaml", with_features(config))):
        with open(os.path.join(out, name), "w", encoding="utf-8") as fh:
            yaml.safe_dump(data, fh, sort_keys=False)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("affected")
    cmd = sub.add_parser("select")
    cmd.add_argument("--releases", required=True)
    cmd.add_argument("--graph", required=True)
    cmd.add_argument("--candidate")
    cmd = sub.add_parser("operator")
    cmd.add_argument("manifest")
    cmd = sub.add_parser("prepare")
    cmd.add_argument("--from", dest="old", required=True)
    cmd.add_argument("--to", dest="new", required=True)
    cmd.add_argument("--config", required=True)
    cmd.add_argument("--out", required=True)
    cmd = sub.add_parser("settled")
    cmd.add_argument("--manifest", required=True)
    cmd.add_argument("--release", required=True)
    cmd.add_argument("--pods", required=True)
    args = parser.parse_args(argv)

    try:
        if args.command == "affected":
            print("true" if is_affected(sys.stdin.read().splitlines()) else "false")
        elif args.command == "select":
            releases = load_json(args.releases)
            listed = {rel["version"] for rel in load_yaml(args.graph)["releases"]}
            print("from=%s\nto=%s" % select(load_tool(), releases, listed,
                                            set(sys.stdin.read().split()),
                                            args.candidate))
        elif args.command == "operator":
            print("version=%s\ninstall=%s" % operator_pin(load_yaml(args.manifest)))
        elif args.command == "settled":
            problems = unsettled(load_yaml(args.manifest), load_json(args.release),
                                 load_json(args.pods))
            if problems:
                print("\n".join(problems))
                return 1
        else:
            old, new = load_yaml(args.old), load_yaml(args.new)
            prepare(old, new, load_yaml(args.config), args.out)
            print(summary(old, new))
    except ValueError as err:
        print("kind-e2e: %s" % err, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
