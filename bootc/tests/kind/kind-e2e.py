#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""The operator's kind e2e with k4all's release manifests.

What kind can run of them, and whether the cluster settled. When the test runs,
and from which manifest to which, is the release planner's to say (kind-due and
kind-manifests of bootc/upgrade/release-planner.py).

    kind-e2e.py operator RELEASE_MANIFEST
    kind-e2e.py prepare --from RELEASE_MANIFEST --to RELEASE_MANIFEST
                        --config CLUSTER_CONFIG --out DIR
    kind-e2e.py settled --manifest TO.yaml --release STATUS.json --pods PODS.json
    kind-e2e.py second-address < PODS.json
    kind-e2e.py refused --release STATUS.json --pods PODS.json
                        (--report GINKGO.json | --manifest TO.yaml)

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
second-address
          Prints `IMAGE SOURCE` for each image that its registry refuses to send
          (429 or 5xx) and that is at a second address too: SOURCE is that
          address, with the sha256 that the registry named. An image that
          does not exist is not among them. second-address.sh pulls them.
refused   After a red test: tells whether refused downloads are the only reason
          (see refused.py). They are when each component that is not at its
          state, and each pod that is a problem, waits for one. With --report the
          red step is the operator's suite: then its only failure has to be
          the wait for the components.
"""

import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), ".."))
import refused  # noqa: E402  pylint: disable=wrong-import-position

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

# Where the same images are, for a registry that refuses. ECR has a limit of data
# for each address, and the runners of GitHub share theirs with everybody: 5 of
# the first 206 runs were red for Argo CD's Redis (k4all#398).
SECOND_ADDRESS = {
    "ecr-public.aws.com/docker/library/": "docker.io/library/",
    "public.ecr.aws/docker/library/": "docker.io/library/",
}
TAGGED = re.compile(r"[a-z0-9._/-]+:[A-Za-z0-9._-]+")
# The operator, about a component: what it could not fetch itself, and what its
# rollout waits for, in the first 10 minutes and later. Of the workloads that are
# late it names the first.
FETCH = re.compile(r"(?:fetch|pull chart)\b")
ROLLOUT = re.compile(
    r"(?:applied, rollout not complete|rollout not complete after \d+ minutes): \w+ ([a-z0-9-]+)/\S+: [^;]*; pod (\S+): "
    r"container \S+: (?:ErrImagePull|ImagePullBackOff) \(image \S+\)"
    r"(?: \(and (\d+) more not rolled out\))?")
# How the suite says that it waited for the components, and for nothing else.
WAITED = re.compile(r"Timed out after [\d.]+s\.\n"
                    r"(?:ReleaseManifest never reached Ready=True|components not at their target state)\n")
# How containerd says it, after the registry told it the tag's sha256.
REFUSED = re.compile(r"/manifests/(sha256:[0-9a-f]{64})(?:\?\S*)?: (?:429|5\d\d) ")


def load_yaml(path):
    import yaml
    with open(path, encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def load_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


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


def second_addresses(pods):
    """[(image, the same image at its second address)] of what a registry refuses."""
    found = set()
    for pod in pods.get("items") or []:
        status = pod.get("status") or {}
        for container in ((status.get("initContainerStatuses") or [])
                          + (status.get("containerStatuses") or [])):
            waiting = (container.get("state") or {}).get("waiting") or {}
            refused = REFUSED.search(waiting.get("message") or "")
            image = container.get("image") or ""
            for first, second in SECOND_ADDRESS.items():
                if (refused and waiting.get("reason") in IMAGE_ERRORS and image.startswith(first)
                        and TAGGED.fullmatch(image)):
                    name = image[len(first):].rpartition(":")[0]
                    found.add((image, "%s%s@%s" % (second, name, refused.group(1))))
    return sorted(found)


def refused_images(pod):
    """The refusal of each image that the pod waits for. None in it, or nothing,
    when something else is wrong with the pod too."""
    found, status = [], pod.get("status") or {}
    for container in ((status.get("initContainerStatuses") or [])
                      + (status.get("containerStatuses") or [])):
        state = container.get("state") or {}
        waiting = state.get("waiting") or {}
        if (container.get("ready") or waiting.get("reason") == "PodInitializing"
                or (state.get("terminated") or {}).get("exitCode") == 0):
            continue
        found.append(refused.refusal(container.get("image") or "", waiting.get("message") or "")
                     if waiting.get("reason") in IMAGE_ERRORS else None)
    return found


def refused_component(message, waiting):
    """The refusal that keeps a component from its state, "" when it is one of the
    pods ``waiting`` {(namespace, pod): its workload} for a refused image, or None."""
    if FETCH.match(message):
        return refused.of_url(message)
    late = ROLLOUT.fullmatch(message)
    if not late or late.group(1, 2) not in waiting:
        return None
    # each workload that is late has a pod of its own that waits
    late_ones = {of for (namespace, _), of in waiting.items() if namespace == late.group(1)}
    return "" if len(late_ones) > int(late.group(3) or 0) else None


def workload(meta):
    """The name of the workload of a pod: of a Deployment's pod it is without the hash of
    its ReplicaSet, as the old and the new pods are of one Deployment."""
    owner = next((owner.get("name") for owner in meta.get("ownerReferences") or []), None)
    template = (meta.get("labels") or {}).get("pod-template-hash")
    return owner.removesuffix("-" + template) if owner and template else owner


def only_refused(manifest, release, pods):
    """The reason (refused.py) when refused downloads explain all that unsettled()
    finds, or "". Without a ``manifest`` the components are those of the cluster, and
    one of them has to be a problem: the suite waited for them."""
    status = (release.get("status") or {}).get("components") or {}
    bad = [pod for pod in pods.get("items") or [] if pod_problem(pod)]
    images = [image for pod in bad for image in refused_images(pod) or [None]]
    waiting = {(pod["metadata"]["namespace"], pod["metadata"]["name"]): workload(pod["metadata"])
               for pod in bad}
    names = [name for name, spec in components_of(manifest or release).items()
             if component_problems({name: spec}, status)]
    fetches = [refused_component((status.get(name) or {}).get("message") or "", waiting)
               for name in names]
    if not pods.get("items") or None in fetches or not (names or manifest):
        return ""
    return refused.reason(images + [fetch for fetch in fetches if fetch])


def waited_only(report):
    """Is the only failure of the operator's suite that the components did not come?"""
    failed = [spec for suite in report for spec in suite.get("SpecReports") or []
              if spec.get("State") not in ("passed", "skipped", "pending")]
    return (len(failed) == 1 and failed[0].get("State") == "failed"
            and not failed[0].get("AdditionalFailures")
            and bool(WAITED.match((failed[0].get("Failure") or {}).get("Message") or "")))


def prepare(old, new, config, out):
    import yaml
    for name, data in (("from.yaml", filtered(old)), ("to.yaml", filtered(new)),
                       ("cluster-config.yaml", with_features(config))):
        with open(os.path.join(out, name), "w", encoding="utf-8") as fh:
            yaml.safe_dump(data, fh, sort_keys=False)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    sub = parser.add_subparsers(dest="command", required=True)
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
    sub.add_parser("second-address")
    cmd = sub.add_parser("refused")
    cmd.add_argument("--release", required=True)
    cmd.add_argument("--pods", required=True)
    of = cmd.add_mutually_exclusive_group(required=True)
    of.add_argument("--report")
    of.add_argument("--manifest")
    args = parser.parse_args(argv)

    try:
        if args.command == "operator":
            print("version=%s\ninstall=%s" % operator_pin(load_yaml(args.manifest)))
        elif args.command == "second-address":
            pods = json.loads(sys.stdin.read() or "{}")     # nothing: no answer of kubectl
            for pair in second_addresses(pods if isinstance(pods, dict) else {}):
                print("%s %s" % pair)
        elif args.command == "refused":
            other = args.report and not waited_only(load_json(args.report))
            refused.tell("" if other else only_refused(
                args.manifest and load_yaml(args.manifest), load_json(args.release),
                load_json(args.pods)))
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
