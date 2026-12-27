#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Guards of the release workflow (.github/workflows/build.yaml).

    release-checks.py new-version VERSION < tags
    release-checks.py published VERSION < releases
    release-checks.py image IMAGE VERSION [--rehearsal]
    release-checks.py graph upgrade-graph.json [--manifest VERSION=FILE]
                            [--rehearsal VERSION]
    release-checks.py latest VERSION [--releases FILE] < tags
    release-checks.py body VERSION --repository OWNER/REPO [--notes-dir DIR]
    release-checks.py cephcsi [RELEASE_MANIFEST]
    release-checks.py pins [RELEASE_MANIFEST] [--final] [--report]
    release-checks.py vm-summary < jobs

new-version  Fails when VERSION is already a tag. A build with that
             version pushes the images of a published release again, and
             nodes follow those images by tag.
published    Prints true when the GitHub release of VERSION is published
             (not a draft), false otherwise. The build of a published
             release changes no file of it: built again, the graph would
             carry what the registry and the code say today.
image        Prints the digest of IMAGE:VERSION, the multi-arch index that nodes
             of the release VERSION get. With --rehearsal VERSION may be no
             release yet, with an image of its rehearsal,
             IMAGE:rehearsal-VERSION. When the registry has both and they
             differ, it asks GitHub (git, and gh with GH_TOKEN): the release
             is out: its own image. No tag VERSION: the rehearsal's, because
             the other one is left from a build whose tag was deleted. A tag
             and no release: nobody knows which is meant, so it fails.
graph        Fails when an entry of the upgrade graph has `digest`, or has
             an indexDigest that is not the digest of the release's
             multi-arch index in the registry (docker buildx imagetools,
             logged in as the release job is). The k4all-upgrade of
             v2.2.4 - v2.6.0 switches to image@digest on `digest` and then
             stops in HOLD at STAGE; build-graph.py writes indexDigest only,
             and this checks the file that is about to be uploaded.
             It also fails on a cluster patch (`clusterPatches`, k4all#300)
             that a node's upgrade tool would drop, that breaks a rule of
             build-graph.py, or whose manifestSha256 is not the sha256 of
             its manifest: the published asset at its `manifest` URL, or
             FILE for the VERSION being built, which is not uploaded yet.
             build-graph.py copies the sha256 of an older cluster patch
             from the graph before, so this is where a manifest that
             changed after it was published shows. A blocked one may have
             no manifest, and its asset is not read.
             --rehearsal VERSION: this one release may have the image of its
             rehearsal, as for the command image.
latest       Prints true when VERSION is a release (not a prerelease) and
             no release tag is higher, false otherwise. Fails when VERSION
             is not one of the tags: the list is empty or not this
             repository's, and says nothing. The tag of a minor that
             releases.yaml (or FILE) gives up does not count, nor one of its
             patches (k4all#413). The steps that make a release Latest by
             hand ask it (release-path.py make-latest). No build does that.
body         Prints the GitHub release body of VERSION: release-body.md
             (next to this script) for VERSION and REPO, then
             docs/release-notes/VERSION.md (or DIR/VERSION.md). With
             --isos it says which ISOs are split, from the files in that
             directory: the text named x86_64 only, long after the aarch64
             ones were split too. Without
             notes it warns: the release job published v2.6.7 without
             them, added by hand later. The release step reads the body
             from a file, so the notes never pass through a ${{ }}
             expression (a run script would execute them).
cephcsi      Fails when the cephcsi image of the release manifest (the
             `image` of ceph-csi-drivers; by default in the manifest the
             image ships) or its "-rocky9" build is not in the registry
             (skopeo inspect --raw: it reads the manifest, pulls nothing).
             The k4all-operator of k4all v2.7.2 runs one of the two on
             every cluster with Rook, the "-rocky9" one when a node's CPU
             is below x86-64-v3 (#121): a missing one leaves the CSI
             plugins without an image. A manifest without it passes.
pins         Lists every artifact the release manifest (by default the one
             the image ships) pins, its templates resolved as the operator
             resolves them, and checks that each one exists: an image has
             a multi-arch index with linux/amd64 and linux/arm64 (skopeo
             inspect --raw, anonymous; the few in AMD64_ONLY, which
             upstream publishes for amd64 only, need linux/amd64 alone), a Helm chart version is in its
             repository's index.yaml, a helm-oci chart tag is in its
             registry, a manifest or binary URL answers. A pin it cannot
             read or resolve is a problem too, never skipped. It prints
             each pin and how many of each kind it checked, and fails on
             any problem. --final also fails on a pin that is not a final
             release (a prerelease such as -rc.1, -beta, -lab, a moving tag
             such as latest, a localhost image): the build of a release
             tag. --report turns every problem into a warning and exits 0:
             the pull request report, where a missing pin is normal (the
             addon image of a release is published after its merge). A pin
             that is not published yet says so: a registry that refuses an
             anonymous read (ghcr.io answers 403 for an image that does not
             exist), or a GitHub release asset that answers 404.
vm-summary   Prints, as Markdown for the run summary, which VM tests of a
             build.yaml run passed. It only tells: what stops a release is
             that the release job needs vm-test.

Tags come one per line on stdin, as `git tag -l` or `git ls-remote --tags`
prints them. Releases come as `gh release list --json tagName,isDraft`
prints them. Jobs come as a JSON list of the run's jobs, as GitHub's API
gives them (name, conclusion, html_url). Versions compare as k4all-upgrade compares them.
"""

import argparse
import collections
import concurrent.futures
import hashlib
import http.client
import importlib.machinery
import importlib.util
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, "..", "overlay", "usr", "local", "bin", "k4all-upgrade")

# What a multi-arch tag points to (docker manifest push writes the OCI one).
INDEX_MEDIA_TYPES = (
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
)


def load_tool():
    """k4all-upgrade, for its version rules (as build-graph.py loads it)."""
    loader = importlib.machinery.SourceFileLoader("k4all_upgrade", TOOL)
    spec = importlib.util.spec_from_loader("k4all_upgrade", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def read_tags(text):
    """Tag names from `git tag -l` or `git ls-remote --tags` output."""
    tags = set()
    for line in text.splitlines():
        fields = line.split()
        if not fields:
            continue
        name = fields[-1]
        if name.startswith("refs/tags/"):
            name = name[len("refs/tags/"):]
        if name.endswith("^{}"):        # ls-remote's peeled annotated tag
            name = name[:-len("^{}")]
        tags.add(name)
    return tags


def new_version_error(version, tags):
    """Why a build may not use ``version``, or None."""
    if version in tags:
        return ("%s is already a tag: a build with this version would push "
                "the images of that release again, over the ones nodes "
                "follow by tag. Use a version that is not a tag yet."
                % version)
    return None


def is_published(version, releases):
    """True when ``releases`` (gh release list --json tagName,isDraft) has
    a published release, not a draft, for ``version``."""
    return any(rel.get("tagName") == version and rel.get("isDraft") is False
               for rel in releases)


def is_latest(version, tags, parse_version):
    """True when ``version`` is a release, not a prerelease, and no release
    tag in ``tags`` is higher. GitHub never makes a prerelease Latest, so
    prerelease tags do not count either."""
    def release_key(name):
        if not name.startswith("v") or "-" in name:
            return None
        try:
            return parse_version(name)
        except ValueError:
            return None

    key = release_key(version)
    if key is None:
        return False
    return all(other is None or other <= key for other in map(release_key, tags))


def read_given_up(path):
    """The versions that releases.yaml gives up and that close no stream: a minor, and
    the patches that were given up with it. OSError, ValueError."""
    sys.path.insert(0, HERE)
    import yaml
    from release_planner import given_up
    try:
        with open(path, encoding="utf-8") as fh:
            gone = given_up.read(yaml.safe_load(fh))
    except (yaml.YAMLError, AttributeError) as exc:
        raise ValueError(exc) from None
    return {version for version in gone if given_up.minor_of(version) in gone}


def registry_index(image, version):
    """What ``image:version`` points to in the registry, as `docker buildx
    imagetools inspect --format '{{json .Manifest}}'` prints it (as
    build-graph.py reads it); LookupError when it cannot be read."""
    ref = "%s:%s" % (image, version)
    proc = subprocess.run(
        ["docker", "buildx", "imagetools", "inspect", ref,
         "--format", "{{json .Manifest}}"],
        capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise LookupError(proc.stderr.strip()
                          or "docker exited with %d" % proc.returncode)
    try:
        manifest = json.loads(proc.stdout)
    except ValueError as exc:
        raise LookupError("unreadable output: %s" % exc) from exc
    if not isinstance(manifest, dict):
        raise LookupError("unexpected output: %s" % proc.stdout.strip())
    return manifest


# The version job of build.yaml puts this before the version in the name of an
# image that no tag's build pushes.
REHEARSAL = "rehearsal-"


def ask_github(*command):
    """What ``command`` prints; LookupError when it fails."""
    proc = subprocess.run(command, cwd=HERE, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise LookupError("GitHub does not answer: %s: %s" % (
            " ".join(command[:3]), proc.stderr.strip() or "exit code %d" % proc.returncode))
    return proc.stdout


def tag_and_release(version):
    """(is ``version`` a tag, is its release out), as GitHub has it now. LookupError."""
    if version not in read_tags(ask_github(
            "git", "ls-remote", "--tags", "origin", "refs/tags/" + version)):
        return False, False
    releases = json.loads(ask_github(
        "gh", "release", "list", "--repo", os.environ.get("GITHUB_REPOSITORY", "gpillon/k4all"),
        "--limit", "1000", "--json", "tagName,isDraft"))
    return True, is_published(version, releases)


def rehearsal_index(image, version):
    """registry_index() of a version that may be no release yet: its own image,
    or the one of its rehearsal. LookupError also when nobody can say which."""
    found, missing = {}, []
    for name in (version, REHEARSAL + version):
        try:
            found[name] = registry_index(image, name)
        except LookupError as exc:
            # Any other failure says nothing about whether there is one.
            if "not found" not in str(exc):
                raise
            missing.append(str(exc))
    if not found:
        raise LookupError("; ".join(missing))
    own, rehearsed = found.get(version), found.get(REHEARSAL + version)
    if rehearsed is None:
        return own
    if own is None:
        print("%s:%s is not there: %s has the image of its rehearsal"
              % (image, version, REHEARSAL + version), file=sys.stderr)
        return rehearsed
    if own.get("digest") == rehearsed.get("digest"):
        return own
    tagged, out = tag_and_release(version)
    if out:
        return own
    if tagged:
        # "not found": download.sh does not ask again
        raise LookupError(
            "it is %s, and %s is %s. The tag %s is there and a published release was not found, so "
            "its build still runs, or it failed: nobody can say which image is meant. Start this "
            "again when the release is out, or when the tag is deleted (docs/releasing.md, \"When "
            "the build of a tag failed\")" % (own.get("digest"), REHEARSAL + version,
                                             rehearsed.get("digest"), version))
    print("%s:%s is %s, left from a build whose tag was deleted: %s has the image of the rehearsal"
          % (image, version, own.get("digest"), REHEARSAL + version), file=sys.stderr)
    return rehearsed


def is_index(manifest):
    """True for a multi-arch index (manifest list)."""
    return (manifest.get("mediaType") in INDEX_MEDIA_TYPES
            or bool(manifest.get("manifests")))


def graph_errors(doc, lookup=registry_index):
    """What keeps upgrade-graph.json ``doc`` from being published.
    ``lookup(image, version)`` returns what registry_index does."""
    if not isinstance(doc, dict):
        return ["the graph is not a JSON object"]
    image = doc.get("image")
    releases = doc.get("releases")
    if not image:
        return ["the graph names no image"]
    if not releases or not isinstance(releases, list):
        return ["the graph lists no release"]
    errors = []
    for entry in releases:
        version = entry.get("version", "?")
        if "digest" in entry:
            errors.append(
                "%s has digest: the k4all-upgrade of v2.2.4 - v2.6.0 would "
                "switch to it and stop in HOLD at STAGE (indexDigest only)"
                % version)
        index = entry.get("indexDigest")
        if not index:
            errors.append("%s has no indexDigest" % version)
            continue
        ref = "%s:%s" % (image, version)
        try:
            manifest = lookup(image, version)
        except LookupError as exc:
            errors.append("%s: cannot read %s from the registry: %s"
                          % (version, ref, exc))
            continue
        if not is_index(manifest):
            errors.append("%s: %s is not a multi-arch index (%s)"
                          % (version, ref, manifest.get("mediaType", "?")))
        elif manifest.get("digest") != index:
            errors.append("%s: indexDigest is %s, the registry has %s for %s"
                          % (version, index, manifest.get("digest"), ref))
    return errors


def cluster_patch_errors(doc, tool, files=None, read=None):
    """What keeps the cluster patches of upgrade-graph.json ``doc`` from
    being published. ``tool`` is k4all-upgrade (load_tool): the entries are
    read as a node reads them. ``files`` maps a version to its manifest on
    disk, for the release being built; any other manifest is read with
    ``read(url)``, which returns its bytes or raises LookupError."""
    if not isinstance(doc, dict):
        return []
    files = files or {}
    errors = []
    try:
        releases = tool.load_graph(doc)
    except (ValueError, TypeError, AttributeError) as exc:
        return ["cannot read the releases: %s" % exc]
    if doc.get("clusterPatches") is None:
        # A graph from before v2.8.0 has no such key. From v2.8.0 on
        # build-graph.py always writes the list, also when it is empty.
        floor = tool.parse_version(tool.CLUSTER_PATCH_FLOOR)
        if any(rel.key >= floor for rel in releases):
            return ["the graph lists %s or a later release and has no "
                    "clusterPatches list: build-graph.py always writes it"
                    % tool.CLUSTER_PATCH_FLOOR]
        return []
    patches = tool.load_cluster_patches(
        doc, releases, need_manifest=True,
        warn=lambda message: errors.append(
            "%s (a node's upgrade tool does the same)" % message))
    errors += tool.validate_cluster_patches(releases, patches)
    listed = {patch.version for patch in patches}
    errors += ["--manifest %s: the graph lists no such cluster patch" % version
               for version in sorted(set(files) - listed)]
    for patch in patches:
        if patch.blocked:
            continue
        if patch.version in files:
            where = files[patch.version]
            try:
                with open(where, "rb") as fh:
                    data = fh.read()
            except OSError as exc:
                errors.append("cluster patch %s: cannot read %s: %s"
                              % (patch.version, where, exc))
                continue
        else:
            where = patch.manifest
            if not where.startswith(("https://", "http://")):
                errors.append("cluster patch %s: its manifest %s is not an "
                              "http(s) URL" % (patch.version, where))
                continue
            try:
                data = read(where)
            except LookupError as exc:
                errors.append("cluster patch %s: cannot read its manifest %s: "
                              "%s" % (patch.version, where, exc))
                continue
        found = hashlib.sha256(data).hexdigest()
        if found != patch.manifest_sha256:
            errors.append("cluster patch %s: manifestSha256 is %s, %s has %s: "
                          "every node would refuse it"
                          % (patch.version, patch.manifest_sha256, where, found))
    return errors


RELEASE_MANIFEST = os.path.normpath(os.path.join(
    HERE, "..", "overlay", "usr", "local", "share", "k4all-release.yaml"))
CEPHCSI_COMPONENT = "ceph-csi-drivers"
# The tag suffix of upstream's cephcsi build for CPUs below x86-64-v3 (the
# operator's olderCPUsTagSuffix).
CEPHCSI_OLDER_CPUS = "-rocky9"


def cephcsi_images(manifest):
    """The cephcsi builds a release manifest (a parsed k4all-release.yaml)
    can run: the image of ceph-csi-drivers and its "-rocky9" build; [] when
    it names none. ValueError when the image has no tag to add the suffix
    to (a digest, or no tag), as the operator needs one."""
    components = ((manifest or {}).get("spec") or {}).get("components") or {}
    image = (components.get(CEPHCSI_COMPONENT) or {}).get("image")
    if not image:
        return []
    _, colon, tag = image.rpartition(":")
    if "@" in image or not colon or "/" in tag:
        raise ValueError("%s's image %r is not REPOSITORY:TAG: the build for "
                         "older CPUs is the tag with %s"
                         % (CEPHCSI_COMPONENT, image, CEPHCSI_OLDER_CPUS))
    return [image, image + CEPHCSI_OLDER_CPUS]


def registry_has(ref):
    """Reads ``ref``'s manifest from the registry (skopeo inspect --raw:
    no layer is pulled); LookupError when it cannot be read."""
    proc = subprocess.run(["skopeo", "inspect", "--raw", "docker://" + ref],
                          capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise LookupError(proc.stderr.strip()
                          or "skopeo exited with %d" % proc.returncode)


def cephcsi_errors(manifest, lookup=registry_has):
    """What keeps the cephcsi builds of ``manifest`` from being used: one
    line per image the registry does not have. ``lookup(ref)`` raises
    LookupError for a missing one, as registry_has does."""
    try:
        images = cephcsi_images(manifest)
    except ValueError as exc:
        return [str(exc)]
    errors = []
    for ref in images:
        try:
            lookup(ref)
        except LookupError as exc:
            errors.append("cannot read %s from the registry: %s" % (ref, exc))
    return errors


# --- pins ---------------------------------------------------------------------
# The operator resolves these two literal strings in a component's source,
# sources and image (its engine's templateSpec), and nothing else: Helm
# values, inline manifests and patches are applied as written.
VERSION_TEMPLATE = "{{ version }}"
ARCH_TEMPLATE = "{{ arch }}"
# The architectures of k4all: each image needs both, {{ arch }} takes both.
ARCHES = ("amd64", "arm64")
# Images upstream publishes for amd64 only, which k4all pins anyway, with
# why: a single image passes, an index needs linux/amd64. Each one's limit
# on arm64 nodes is in the docs.
AMD64_ONLY = {
    # Velero's KubeVirt plugin (v0.10.0: one amd64 image). Velero loads it
    # only with Virtualization on; then the operator (v0.7.3 on) runs
    # Velero's server on amd64 nodes, and on a cluster with no amd64 node
    # leaves the plugin out (no VM backups there).
    "quay.io/kubevirt/kubevirt-velero-plugin": "KubeVirt publishes it for amd64 only",
}
COMPONENT_TYPES = ("helm", "helm-oci", "manifest", "binary", "static-pod")
# (kind, label), in the order of the counts.
PIN_KINDS = (("image", "images"), ("helm", "helm charts"),
             ("helm-oci", "helm-oci charts"), ("url", "URLs"))
# The image build pre-pulls the operator image, tagged with the version of
# the k4all-operator component (bootc/Containerfile).
OPERATOR_COMPONENT = "k4all-operator"
OPERATOR_IMAGE = "ghcr.io/gpillon/k4all-operator"
# Tags that move to each new build: never the pin of a final release.
MOVING_TAGS = frozenset(("latest", "main", "master", "head", "stable", "edge",
                         "dev", "develop", "nightly", "snapshot"))
# semver: what follows the first "-" after the numbers is a prerelease.
SEMVER_PRERELEASE = re.compile(r"^v?\d+(?:\.\d+)*-(.+)$")
# The usual words without a "-" (1.2.3rc1, 1.2.3.beta).
PRERELEASE_WORD = re.compile(
    r"(?i)(?:^|[^a-z])(alpha|beta|rc|pre|preview|dev|lab|test|snapshot|nightly"
    r"|canary)(?:[^a-z]|$)")
# NAME[:TAG][@DIGEST]; the first part of NAME may be HOST[:PORT].
IMAGE_REF = re.compile(
    r"^(?P<name>[A-Za-z0-9._-]+(?::[0-9]+(?=/))?"
    r"(?:/[a-z0-9]+(?:(?:[._]|__|-+)[a-z0-9]+)*)*)"
    r"(?::(?P<tag>[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}))?"
    r"(?:@(?P<digest>sha256:[0-9a-f]{64}))?$")
HELM_SET = re.compile(r"^--set(?:-string)?[ =](.*)$")

# kind: image, helm, helm-oci or url. ref: the image reference, the Helm
# repository URL, the helm-oci reference (REPOSITORY:TAG) or the URL. where:
# the field that pins it. version: what --final reads (the image tag, the
# chart version, the version put in the URL; None for a URL without one).
# chart: the Helm chart name.
Pin = collections.namedtuple("Pin", "kind ref where version chart")


def split_image(ref):
    """(name, tag, digest) of an image reference; tag and digest may be None.
    ValueError when ``ref`` is not NAME[:TAG][@DIGEST]."""
    match = IMAGE_REF.match(ref) if isinstance(ref, str) else None
    if not match:
        raise ValueError("%r is not an image reference (NAME[:TAG][@DIGEST])" % (ref,))
    return match.group("name"), match.group("tag"), match.group("digest")


def resolve_templates(text, version):
    """``text`` with {{ version }} and {{ arch }} resolved as the operator
    resolves them: one text per architecture when it names one. ValueError
    when a template is left that the operator would leave as it is."""
    resolved = text.replace(VERSION_TEMPLATE, version)
    texts = ([resolved.replace(ARCH_TEMPLATE, arch) for arch in ARCHES]
             if ARCH_TEMPLATE in resolved else [resolved])
    for each in texts:
        if "{{" in each or "}}" in each:
            raise ValueError("%r has a template the operator does not resolve "
                             "(only %s and %s)" % (text, VERSION_TEMPLATE, ARCH_TEMPLATE))
    return texts


def _image_from_parts(parts):
    """(ref, problem) of a Helm values `image` mapping (registry,
    repository, tag, digest); (None, None) when it names no image (a
    pullPolicy alone)."""
    if not any(key in parts for key in ("repository", "tag", "digest")):
        return None, None
    fields = {key: parts.get(key) for key in ("registry", "repository", "tag", "digest")}
    if any(value is not None and not isinstance(value, str) for value in fields.values()):
        return None, "%r: the image fields must be strings" % (parts,)
    if not fields["repository"]:
        return None, ("%r sets a tag without its repository: the chart's "
                      "default repository is not in the manifest" % (parts,))
    if not fields["tag"] and not fields["digest"]:
        return None, ("%r has no tag: the chart's default tag is not in the "
                      "manifest" % (parts,))
    ref = fields["repository"]
    if fields["registry"]:
        ref = fields["registry"].rstrip("/") + "/" + ref
    if fields["tag"]:
        ref += ":" + fields["tag"]
    if fields["digest"]:
        ref += "@" + fields["digest"]
    return ref, None


def images_in(node, path):
    """(where, ref, problem) of each image a Helm values tree, a Kubernetes
    object or a patch names: the string of an `image` key, an `image`
    mapping of repository and tag, the value of a JSON patch operation on an
    .../image path."""
    if isinstance(node, dict):
        if ("op" in node and isinstance(node.get("path"), str)
                and node["path"].endswith("/image") and isinstance(node.get("value"), str)):
            yield "%s.value" % path, node["value"], None
        for key, value in node.items():
            where = "%s.%s" % (path, key)
            if key == "image" and isinstance(value, str):
                yield where, value, None
                continue
            if key == "image" and isinstance(value, dict):
                ref, problem = _image_from_parts(value)
                if ref or problem:
                    yield where, ref, problem
                    continue
            yield from images_in(value, where)
    elif isinstance(node, list):
        for i, item in enumerate(node):
            yield from images_in(item, "%s[%d]" % (path, i))


def images_in_helm_args(args, path):
    """(where, ref, problem) of each image a list of helmArgs sets
    (--set KEY.image=REF); a problem for a part of one (--set image.tag=X),
    which the script cannot complete."""
    if not isinstance(args, list):
        yield path, None, "helmArgs is not a list"
        return
    for i, arg in enumerate(args):
        where = "%s[%d]" % (path, i)
        match = HELM_SET.match(arg.strip()) if isinstance(arg, str) else None
        if not match:
            continue
        for pair in match.group(1).split(","):
            key, sep, value = pair.partition("=")
            parts = key.strip().split(".")
            if not sep:
                continue
            if parts[-1] == "image":
                yield where, value.strip(), None
            elif "image" in parts[:-1] and parts[-1] in ("repository", "tag", "registry", "digest"):
                yield where, None, ("%r sets a part of an image: the rest is the "
                                    "chart's, not in the manifest" % (arg,))


class _Pins:
    """The pins of a release manifest, each once, and what keeps one from
    being read."""

    def __init__(self):
        self.pins = []
        self.problems = []
        self._seen = set()

    def problem(self, where, message):
        self.problems.append("%s: %s" % (where, message))

    def add(self, kind, ref, where, version=None, chart=None):
        key = (kind, ref, chart, version) if kind == "helm" else (kind, ref)
        if key not in self._seen:
            self._seen.add(key)
            self.pins.append(Pin(kind, ref, where, version, chart))

    def image(self, ref, where, version=None):
        """An image pin; ``version`` is what --final reads (its tag by
        default)."""
        if isinstance(ref, str) and ("{{" in ref or "}}" in ref):
            self.problem(where, "%r has a template the operator does not resolve here" % ref)
            return
        try:
            _, tag, _ = split_image(ref)
        except ValueError as exc:
            self.problem(where, str(exc))
            return
        self.add("image", ref, where, tag if version is None else version)

    def found(self, found):
        for where, ref, problem in found:
            if problem:
                self.problem(where, problem)
            else:
                self.image(ref, where)


def _component_pins(pins, name, comp):
    """The pins of the component ``name``: what its version and each
    version of its upgradePath resolve to (the operator applies each step
    as the component with the step's version, values and helmArgs)."""
    import yaml
    if not isinstance(comp, dict):
        pins.problem(name, "not a mapping")
        return
    kind = comp.get("type")
    if kind not in COMPONENT_TYPES:
        pins.problem(name, "type %r is not one of %s" % (kind, ", ".join(COMPONENT_TYPES)))
        return
    steps = comp.get("upgradePath") or []
    if not isinstance(steps, list) or not all(isinstance(step, dict) for step in steps):
        pins.problem(name, "upgradePath is not a list of steps")
        steps = []

    # What does not depend on the version, read once.
    fields = []
    if "source" in comp:
        fields.append(("source", comp["source"]))
    if "sources" in comp:
        if isinstance(comp["sources"], list):
            fields += [("sources[%d]" % i, text) for i, text in enumerate(comp["sources"])]
        else:
            pins.problem(name, "sources is not a list")
    if kind == "binary" and not fields:
        pins.problem(name, "a binary without source")
    sources = []
    for field, text in fields:
        where = "%s.%s" % (name, field)
        if not isinstance(text, str):
            pins.problem(where, "%r is not a URL" % (text,))
            continue
        try:
            resolve_templates(text, "")
        except ValueError as exc:
            pins.problem(where, str(exc))
            continue
        if urllib.parse.urlsplit(text).scheme not in ("http", "https"):
            pins.problem(where, "%r is not an http(s) URL" % text)
            continue
        sources.append((field, text))
    image = comp.get("image")
    if kind == "static-pod" and not image:
        pins.problem(name, "a static-pod without image")
    if "image" in comp:
        try:
            if not isinstance(image, str):
                raise ValueError("%r is not an image reference" % (image,))
            resolve_templates(image, "")
        except ValueError as exc:
            pins.problem("%s.image" % name, str(exc))
            image = None
    repo, chart = comp.get("repo"), comp.get("chart")
    if kind == "helm" and not (isinstance(repo, str) and repo and isinstance(chart, str) and chart):
        pins.problem(name, "a helm component needs repo and chart")
        kind = None
    if kind == "helm-oci" and not (isinstance(repo, str) and repo):
        pins.problem(name, "a helm-oci component needs repo")
        kind = None
    templated = [text for text in [image] + [text for _, text in sources]
                 if text and VERSION_TEMPLATE in text]

    versions = [("version", comp.get("version"), None)]
    versions += [("upgradePath[%d].version" % i, step.get("version"), step)
                 for i, step in enumerate(steps)]
    for label, version, step in versions:
        at = "" if step is None else " (%s)" % label
        if not isinstance(version, str) or not version.strip():
            pins.problem("%s.%s" % (name, label), "%r is not a version" % (version,))
            continue
        version = version.strip()
        if version == "latest" and (kind in ("helm", "helm-oci") or templated):
            pins.problem("%s.%s" % (name, label),
                         "version latest is resolved at install time (versionUrl): "
                         "not a pin")
            continue
        if kind == "helm":
            pins.add("helm", repo, "%s.%s" % (name, label), version, chart)
        elif kind == "helm-oci":
            ref = "%s:%s" % (repo[len("oci://"):] if repo.startswith("oci://") else repo,
                             version.replace("+", "_"))   # Helm's OCI tag
            try:
                split_image(ref)
                pins.add("helm-oci", ref, "%s.%s" % (name, label), version)
            except ValueError as exc:
                pins.problem("%s.%s" % (name, label), str(exc))
        for field, text in sources:
            for url in resolve_templates(text, version):
                pins.add("url", url, "%s.%s%s" % (name, field, at),
                         version if VERSION_TEMPLATE in text else None)
        if image:
            for ref in resolve_templates(image, version):
                pins.image(ref, "%s.image%s" % (name, at))
        # A step's values and helmArgs replace the component's when it has
        # them; otherwise the component's apply (read once, below).
        step_path = "%s.%s" % (name, label[:-len(".version")])
        if step is not None and "values" in step:
            pins.found(images_in(step["values"], step_path + ".values"))
        if step is not None and "helmArgs" in step:
            pins.found(images_in_helm_args(step["helmArgs"], step_path + ".helmArgs"))

    pins.found(images_in(comp.get("values"), "%s.values" % name))
    if "helmArgs" in comp:
        pins.found(images_in_helm_args(comp["helmArgs"], "%s.helmArgs" % name))
    inline = comp.get("inlineManifests") or []
    if not isinstance(inline, list):
        pins.problem(name, "inlineManifests is not a list")
        inline = []
    for i, text in enumerate(inline):
        where = "%s.inlineManifests[%d]" % (name, i)
        try:
            docs = list(yaml.safe_load_all(text)) if isinstance(text, str) else None
        except yaml.YAMLError as exc:
            pins.problem(where, "unreadable YAML: %s" % exc)
            continue
        if docs is None:
            pins.problem(where, "not a string")
            continue
        for j, doc in enumerate(docs):
            pins.found(images_in(doc, where if len(docs) == 1 else "%s{%d}" % (where, j)))
    patches = comp.get("patches") or []
    if not isinstance(patches, list):
        pins.problem(name, "patches is not a list")
        patches = []
    for i, patch in enumerate(patches):
        where = "%s.patches[%d].patch" % (name, i)
        text = patch.get("patch") if isinstance(patch, dict) else None
        if not isinstance(text, str):
            pins.problem(where, "not a string")
            continue
        try:
            body = yaml.safe_load(text)     # JSON is YAML
        except yaml.YAMLError as exc:
            pins.problem(where, "unreadable patch: %s" % exc)
            continue
        pins.found(images_in(body, where))


def release_pins(manifest):
    """(pins, problems): every artifact ``manifest`` (a parsed
    k4all-release.yaml) pins, each once, in the order of the file, and what
    the script cannot read or resolve. Two more come from conventions: the
    "-rocky9" cephcsi build (see cephcsi) and the operator image the image
    build pre-pulls. Not pins: spec.osImage, the image this build makes (CI
    stamps its tag), and versionUrl, which resolves a version "latest" (a
    problem itself)."""
    pins = _Pins()
    spec = manifest.get("spec") if isinstance(manifest, dict) else None
    components = spec.get("components") if isinstance(spec, dict) else None
    if not isinstance(components, dict) or not components:
        pins.problem("spec.components", "the manifest lists no component")
        return pins.pins, pins.problems
    for name, comp in components.items():
        _component_pins(pins, name, comp)

    try:
        cephcsi = cephcsi_images(manifest)
    except ValueError as exc:
        pins.problem("%s.image" % CEPHCSI_COMPONENT, str(exc))
        cephcsi = []
    if cephcsi:
        _, tag, _ = split_image(cephcsi[0])
        pins.image(cephcsi[1], "%s.image (its %s build, for CPUs below x86-64-v3)"
                   % (CEPHCSI_COMPONENT, CEPHCSI_OLDER_CPUS), version=tag)
    operator = (components.get(OPERATOR_COMPONENT) or {}).get("version")
    if isinstance(operator, str) and operator.strip() not in ("", "latest"):
        pins.image("%s:%s" % (OPERATOR_IMAGE, operator.strip()),
                   "%s.version (the operator image the image build pre-pulls)"
                   % OPERATOR_COMPONENT)
    return pins.pins, pins.problems


def pin_text(pin):
    """How a pin reads in the report."""
    if pin.kind == "helm":
        return "%s %s (%s)" % (pin.chart, pin.version, pin.ref)
    return pin.ref


def _bare(version):
    return version[1:] if version.startswith("v") else version


def pin_problems(pin, lookup):
    """What keeps ``pin`` from being installed: [] when its registry or
    server has it. ``lookup`` has the methods of Network."""
    try:
        if pin.kind == "image":
            name, _, digest = split_image(pin.ref)
            # skopeo refuses NAME:TAG@DIGEST; the runtime pulls the digest
            manifest = lookup.image("%s@%s" % (name, digest) if digest else pin.ref)
            arches = ("amd64",) if name in AMD64_ONLY else ARCHES
            if not is_index(manifest):
                if name in AMD64_ONLY:
                    return []
                return ["%s is a single image (%s), not a multi-arch index of %s"
                        % (pin.ref, manifest.get("mediaType", "?"),
                           " and ".join("linux/" + arch for arch in ARCHES))]
            have = {((m.get("platform") or {}).get("os"),
                     (m.get("platform") or {}).get("architecture"))
                    for m in manifest.get("manifests") or [] if isinstance(m, dict)}
            missing = ["linux/" + arch for arch in arches if ("linux", arch) not in have]
            if missing:
                return ["%s has no %s image" % (pin.ref, " and no ".join(missing))]
        elif pin.kind == "helm-oci":
            lookup.image(pin.ref)
        elif pin.kind == "helm":
            # Helm takes the version as a semver constraint: v1.2.3 is 1.2.3
            versions = lookup.chart_versions(pin.ref, pin.chart)
            if _bare(pin.version) not in {_bare(str(v)) for v in versions}:
                return ["%s %s is not in the index.yaml of %s"
                        % (pin.chart, pin.version, pin.ref)]
        else:
            lookup.url(pin.ref)
    except LookupError as exc:
        return ["cannot read %s: %s%s" % (pin_text(pin), exc, _unpublished(pin, str(exc)))]
    return []


# skopeo's words when the registry refuses the anonymous token: ghcr.io
# answers so for an image that does not exist as for a private one.
REGISTRY_REFUSED = re.compile(r"invalid status code from registry 403\b")


def _unpublished(pin, why):
    """What a lookup failure means when the pin is not published yet: ""
    when it says nothing more than the failure itself."""
    if pin.kind == "image" and REGISTRY_REFUSED.search(why):
        return " (no such image for an anonymous reader: not published yet, or private)"
    if (pin.kind == "url" and why == "HTTP 404"
            and urllib.parse.urlsplit(pin.ref).hostname == "github.com"
            and "/releases/download/" in pin.ref):
        return " (no such release asset: the release is not published yet, or lacks the file)"
    return ""


def prerelease(version):
    """Why ``version`` (a component or chart version, an image tag) cannot
    be the pin of a final release, or None."""
    bare = version.split("+", 1)[0]      # semver build metadata
    if bare.lower() in MOVING_TAGS:
        return "%s is a moving tag" % version
    match = SEMVER_PRERELEASE.match(bare)
    if match:
        return "%s is a prerelease (-%s)" % (version, match.group(1))
    if PRERELEASE_WORD.search(bare):
        return "%s is a prerelease" % version
    return None


def final_problems(pin):
    """Why ``pin`` cannot be the pin of a final release: [] when it can."""
    problems = []
    version = pin.version
    if pin.kind == "image":
        name, tag, digest = split_image(pin.ref)
        host = name.split("/", 1)[0] if "/" in name else ""
        if host.split(":")[0] in ("localhost", "127.0.0.1"):
            problems.append("%s is a local image" % pin.ref)
        if tag is None and digest is None:
            problems.append("%s has no tag: whatever the registry calls latest" % pin.ref)
        if digest and version and version.lower() in MOVING_TAGS:
            version = None      # the digest pins it
    if version:
        why = prerelease(version)
        if why:
            problems.append(why)
    if pin.kind == "url":
        url = urllib.parse.urlsplit(pin.ref)
        segments = url.path.split("/")
        if "latest" in segments:
            problems.append("%s follows the latest release" % pin.ref)
        if url.hostname == "raw.githubusercontent.com" and len(segments) > 3 \
                and segments[3].lower() in MOVING_TAGS:
            problems.append("%s follows the branch %s" % (pin.ref, segments[3]))
        for segment in segments:
            if segment != pin.version and re.match(r"^v?\d+\.\d+", segment):
                why = prerelease(segment)
                if why:
                    problems.append("%s: %s" % (pin.ref, why))
    return problems


def check_pins(pins, lookup, final=False, jobs=8):
    """[(pin, problems)] in the order of ``pins``; with ``final`` the
    problems include each prerelease or moving pin."""
    def check(pin):
        problems = pin_problems(pin, lookup)
        if final:
            problems += final_problems(pin)
        return pin, problems
    with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as pool:
        return list(pool.map(check, pins))


def pin_counts(pins):
    """How many pins of each kind: "images 2, helm charts 1, ..."."""
    counts = collections.Counter(pin.kind for pin in pins)
    return ", ".join("%s %d" % (label, counts[kind]) for kind, label in PIN_KINDS)


class Network:
    """The lookups of the pins command: skopeo for images and helm-oci
    charts (it reads manifests, pulls nothing, and asks anonymously, as a
    node does), HTTP for Helm indexes and URLs. Tests pass an object with
    the same three methods."""

    USER_AGENT = "release-checks"
    TIMEOUT = 60
    ATTEMPTS = 3

    def __init__(self):
        self._indexes = {}
        self._lock = threading.Lock()

    def image(self, ref):
        """The manifest or index ``ref`` names in its registry; LookupError
        when it cannot be read."""
        try:
            proc = subprocess.run(
                ["skopeo", "inspect", "--raw", "--no-creds", "--retry-times", "2",
                 "docker://" + ref],
                capture_output=True, text=True, check=False, timeout=300)
        except FileNotFoundError:
            raise LookupError("skopeo is not installed") from None
        except subprocess.TimeoutExpired:
            raise LookupError("skopeo timed out") from None
        if proc.returncode != 0:
            lines = proc.stderr.strip().splitlines()
            if not lines:
                raise LookupError("skopeo exited with %d" % proc.returncode)
            # time="..." level=fatal msg="Error parsing image name \"REF\": WHY"
            match = re.search(r'msg="(.*)"$', lines[-1])
            why = match.group(1).replace('\\"', '"') if match else lines[-1]
            raise LookupError(why.split('": ', 1)[-1] if why.startswith("Error parsing") else why)
        try:
            manifest = json.loads(proc.stdout)
        except ValueError as exc:
            raise LookupError("unreadable manifest: %s" % exc) from None
        if not isinstance(manifest, dict):
            raise LookupError("unexpected manifest: %.200s" % proc.stdout.strip())
        return manifest

    def chart_versions(self, repo, chart):
        """The versions of ``chart`` in the index.yaml of ``repo``."""
        index = self._index(repo)
        entries = index.get("entries") if isinstance(index, dict) else None
        if not isinstance(entries, dict):
            raise LookupError("its index.yaml has no entries")
        if chart not in entries:
            raise LookupError("its index.yaml has no chart %s" % chart)
        return [str(entry.get("version")) for entry in entries[chart] or []
                if isinstance(entry, dict)]

    def url(self, url):
        """Nothing when ``url`` answers, redirects followed (a GitHub
        release asset redirects to its storage); LookupError otherwise."""
        def answer():
            try:
                with self._open(url, "HEAD"):
                    return
            except urllib.error.HTTPError as exc:
                if exc.code not in (403, 405, 501):
                    raise
            try:
                with self._open(url, "GET", {"Range": "bytes=0-0"}):    # HEAD refused
                    return
            except urllib.error.HTTPError as exc:
                if exc.code != 416:     # an empty file has no byte 0
                    raise
        self._retry(answer)

    def read(self, url):
        """The bytes at ``url``, redirects followed; LookupError otherwise."""
        return self._retry(lambda: self._read(url))

    def _index(self, repo):
        url = repo.rstrip("/") + "/index.yaml"
        with self._lock:        # each index once, however many versions
            if url not in self._indexes:
                import yaml
                try:
                    data = self._retry(lambda: self._read(url))
                    loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
                    self._indexes[url] = yaml.load(data, Loader=loader)
                except LookupError as exc:
                    self._indexes[url] = "cannot read %s: %s" % (url, exc)
                except yaml.YAMLError as exc:
                    self._indexes[url] = "unreadable %s: %s" % (url, exc)
            index = self._indexes[url]
        if isinstance(index, str):
            raise LookupError(index)
        return index

    def _open(self, url, method, headers=None):
        request = urllib.request.Request(
            url, method=method, headers=dict({"User-Agent": self.USER_AGENT}, **(headers or {})))
        return urllib.request.urlopen(request, timeout=self.TIMEOUT)

    def _read(self, url):
        with self._open(url, "GET") as response:
            return response.read()

    def _retry(self, call):
        """call(), again on a server error or a network one."""
        for attempt in range(1, self.ATTEMPTS + 1):
            try:
                return call()
            except urllib.error.HTTPError as exc:
                if (exc.code < 500 and exc.code != 429) or attempt == self.ATTEMPTS:
                    raise LookupError("HTTP %d" % exc.code) from None
            except (http.client.InvalidURL, ValueError) as exc:     # not a URL to ask
                raise LookupError(str(exc)) from None
            except (urllib.error.URLError, OSError, http.client.HTTPException) as exc:
                if attempt == self.ATTEMPTS:
                    raise LookupError(str(getattr(exc, "reason", exc))) from None
            time.sleep(2 * attempt)


NOTES_DIR =os.path.join(HERE, "..", "..", "docs", "release-notes")
BODY_TEMPLATE = os.path.join(HERE, "release-body.md")


def release_notes(version, notes_dir, is_version):
    """(text, warning) for the notes of ``version``: the file's text ending
    with a newline, or "" and why. ValueError for a version that is not one
    (the name of the file is the version, never a path)."""
    if (not version.startswith("v") or not is_version(version)
            or os.path.basename(version) != version):
        raise ValueError("not a release version: %r" % (version,))
    path = os.path.join(notes_dir, version + ".md")
    try:
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
    except FileNotFoundError:
        shown = os.path.relpath(path, os.path.join(HERE, "..", ".."))
        return "", "%s has no release notes (%s): its release body ends without them" % (
            version, shown)
    if text and not text.endswith("\n"):
        text += "\n"
    return text, None


# An ISO of a release, whole or a part of it, as the build-iso job names it.
ISO_FILE = re.compile(r"^k4all-.+-(x86_64|aarch64)\.iso\.zst(\.part-[a-z]+)?$")


def split_isos(names):
    """The start of the sentence on how to reassemble the ISOs: it names an
    architecture only when all its ISOs in ``names`` are split."""
    split, whole = set(), set()
    for match in filter(None, map(ISO_FILE.match, names)):
        (split if match.group(2) else whole).add(match.group(1))
    if not split or split & whole:
        return "If an ISO is split into parts, reassemble it first"
    arches = " and ".join(sorted(split, reverse=True))
    if whole:
        return "The %s ISOs are split into parts, reassemble them first" % arches
    return "The ISOs are split into parts (%s), reassemble them first" % arches


def release_body(version, repository, notes_dir, is_version,
                 template=BODY_TEMPLATE, isos=()):
    """(body, warning): the template for ``version``, ``repository``
    (OWNER/REPO) and the file names ``isos``, then a blank line and the
    notes, if any."""
    owner, sep, name = repository.partition("/")
    if not (owner and sep and name) or "/" in name:
        raise ValueError("not OWNER/REPO: %r" % (repository,))
    notes, problem = release_notes(version, notes_dir, is_version)
    with open(template, encoding="utf-8") as fh:
        text = fh.read()
    text = (text.replace("@@VERSION@@", version)
            .replace("@@REPOSITORY@@", repository)
            .replace("@@OWNER@@", owner)
            .replace("@@SPLIT_ISOS@@", split_isos(isos)))
    if not text.endswith("\n"):
        text += "\n"
    if notes:
        text += "\n" + notes
    return text, problem


# Jobs of vm-test.yaml, as the API names them in a run of build.yaml: the
# calling job, then the job. A cluster patch is tested by the job that
# calls it as vm-sync (its one job, "sync from <image release>").
VM_JOB_PREFIX = ("vm-test / ", "vm-sync / ")
VM_GRAPH_JOB = "test graph"     # what the VM tests start from, not a test
VM_WHY_JOB = "only refused downloads?"      # looks at why they are red, not a test either


def vm_summary(jobs):
    """Markdown that says which VM tests in ``jobs`` passed."""
    rows = []
    ran = passed = 0
    for job in jobs:
        prefix = [p for p in VM_JOB_PREFIX if job["name"].startswith(p)]
        if not prefix:
            continue
        name = job["name"][len(prefix[0]):]
        if name == VM_WHY_JOB:
            continue
        conclusion = job.get("conclusion") or "not finished"
        success = conclusion == "success"
        if name == VM_GRAPH_JOB:
            if success:
                continue
        elif conclusion != "skipped":
            ran += 1
            passed += success
        rows.append("| [%s](%s) | %s |" % (name, job["html_url"],
                                           "passed" if success else "**%s**" % conclusion))
    lines = ["### VM tests: " + ("%d of %d passed" % (passed, ran) if ran else "none ran")]
    if rows:
        lines += ["", "| VM test | Result |", "|---|---|"] + rows
    return "\n".join(lines) + "\n"


def warning(message):
    """A warning line; a GitHub Actions annotation under Actions."""
    prefix = "::warning::" if os.environ.get("GITHUB_ACTIONS") == "true" else "warning: "
    print(prefix + message, file=sys.stderr)


def error(message):
    """An error line; a GitHub Actions annotation under Actions."""
    prefix = "::error::" if os.environ.get("GITHUB_ACTIONS") == "true" else "error: "
    print(prefix + message, file=sys.stderr)


def main(argv=None, lookup=None):
    """``lookup``: what the pins command reads the registries and servers
    with (Network() by default; tests pass their own)."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    new_version = sub.add_parser("new-version",
                                 help="fail when VERSION is already a tag")
    new_version.add_argument("version")
    published = sub.add_parser("published",
                               help="print whether VERSION is a published release")
    published.add_argument("version")
    image = sub.add_parser("image", help="print the digest of the image of VERSION")
    image.add_argument("image")
    image.add_argument("version")
    image.add_argument("--rehearsal", action="store_true",
                       help="when it is not there: the one of its rehearsal")
    graph = sub.add_parser("graph",
                           help="check upgrade-graph.json against the registry")
    graph.add_argument("path")
    graph.add_argument("--manifest", action="append", default=[],
                       metavar="VERSION=FILE",
                       help="the manifest of the cluster patch being built, "
                            "which is not uploaded yet")
    graph.add_argument("--rehearsal", metavar="VERSION",
                       help="this release may have the image of its rehearsal")
    latest = sub.add_parser("latest",
                            help="print whether VERSION is the highest release")
    latest.add_argument("version")
    latest.add_argument("--releases", metavar="FILE", default=os.path.join(HERE, "releases.yaml"),
                        help="which releases are given up (default: %(default)s)")
    body = sub.add_parser("body",
                          help="print the GitHub release body of VERSION")
    body.add_argument("version")
    body.add_argument("--repository", required=True,
                      help="OWNER/REPO, as GITHUB_REPOSITORY")
    body.add_argument("--notes-dir", default=NOTES_DIR,
                      help="the notes directory (default: docs/release-notes)")
    body.add_argument("--isos", metavar="DIR",
                      help="the directory of the ISOs to upload, to say which "
                           "are split")
    cephcsi = sub.add_parser("cephcsi",
                             help="check that both cephcsi builds are in the registry")
    cephcsi.add_argument("manifest", nargs="?", default=RELEASE_MANIFEST,
                         help="the release manifest (default: the image's "
                              "k4all-release.yaml)")
    pins = sub.add_parser("pins",
                          help="check that every artifact the release manifest pins exists")
    pins.add_argument("manifest", nargs="?", default=RELEASE_MANIFEST,
                      help="the release manifest (default: the image's "
                           "k4all-release.yaml)")
    pins.add_argument("--final", action="store_true",
                      help="also fail on a pin that is not a final release "
                           "(a prerelease, a moving tag, a localhost image)")
    pins.add_argument("--report", action="store_true",
                      help="report only: print each problem as a warning and exit 0")
    sub.add_parser("vm-summary",
                   help="print which VM tests of a run passed, as Markdown")
    args = parser.parse_args(argv)

    if args.command == "new-version":
        problem = new_version_error(args.version, read_tags(sys.stdin.read()))
        if problem:
            error(problem)
            return 1
        print("%s is not a tag yet" % args.version)
    elif args.command == "published":
        try:
            releases = json.loads(sys.stdin.read())
        except ValueError as exc:
            error("cannot read the release list: %s" % exc)
            return 1
        if not isinstance(releases, list):
            error("the release list is not a JSON array")
            return 1
        print("true" if is_published(args.version, releases) else "false")
    elif args.command == "image":
        try:
            found = (rehearsal_index if args.rehearsal else registry_index)(args.image, args.version)
            if not str(found.get("digest", "")).startswith("sha256:"):
                raise LookupError("the registry gives it no digest: %s" % found)
        except LookupError as exc:
            error("%s:%s: %s" % (args.image, args.version, exc))
            return 1
        print(found["digest"])
    elif args.command == "graph":
        try:
            with open(args.path, encoding="utf-8") as fh:
                doc = json.load(fh)
        except (OSError, ValueError) as exc:
            error("cannot read %s: %s" % (args.path, exc))
            return 1
        problems = graph_errors(doc, lambda image, version: (
            rehearsal_index if version == args.rehearsal else registry_index)(image, version))
        if not problems:
            tool = load_tool()
            try:
                files = {tool.normalize_version(version): path
                         for version, _, path in (item.partition("=")
                                                  for item in args.manifest)}
                if not all(files.values()):
                    raise ValueError("no file")
            except ValueError:
                error("--manifest: write each one as VERSION=FILE")
                return 1
            problems = cluster_patch_errors(doc, tool, files,
                                            (lookup or Network()).read)
        for problem in problems:
            error("%s: %s" % (args.path, problem))
        if problems:
            return 1
        print("%s: no digest, and each indexDigest is the registry's "
              "(%d releases)" % (args.path, len(doc["releases"])))
        if doc.get("clusterPatches"):
            print("%s: each cluster patch that is not blocked has the sha256 "
                  "of its manifest (%d cluster patches)"
                  % (args.path, len(doc["clusterPatches"])))
    elif args.command == "latest":
        tags = read_tags(sys.stdin.read())
        if args.version not in tags:
            # `git ls-remote` failed, or asked another repository. With no
            # tag to compare with, every version would be the highest.
            error("%s is not in the list of tags (%d tags): cannot tell "
                  "whether it is the highest release" % (args.version, len(tags)))
            return 1
        try:
            gone = read_given_up(args.releases)
        except (ImportError, OSError, ValueError) as exc:
            error("cannot read which releases %s gives up: %s" % (args.releases, exc))
            return 1
        latest = args.version not in gone and is_latest(
            args.version, tags - gone, load_tool().parse_version)
        print("true" if latest else "false")
    elif args.command == "body":
        try:
            isos = os.listdir(args.isos) if args.isos is not None else ()
            text, problem = release_body(args.version, args.repository,
                                         args.notes_dir, load_tool().is_version,
                                         isos=isos)
        except (OSError, ValueError) as exc:
            error("release body: %s" % exc)
            return 1
        if problem:
            warning(problem)
        sys.stdout.write(text)
    elif args.command == "cephcsi":
        try:
            import yaml     # only here: the other commands need no PyYAML
        except ImportError:
            error("the cephcsi check needs PyYAML")
            return 1
        try:
            with open(args.manifest, encoding="utf-8") as fh:
                manifest = yaml.safe_load(fh)
        except (OSError, yaml.YAMLError) as exc:
            error("cannot read %s: %s" % (args.manifest, exc))
            return 1
        problems = cephcsi_errors(manifest)
        for problem in problems:
            error("%s: %s" % (args.manifest, problem))
        if problems:
            return 1
        images = cephcsi_images(manifest)
        if images:
            print("%s: %s are in the registry" % (args.manifest, ", ".join(images)))
        else:
            print("%s: no cephcsi image to check" % args.manifest)
    elif args.command == "pins":
        return pins_command(args.manifest, args.final, args.report,
                            lookup if lookup is not None else Network())
    elif args.command == "vm-summary":
        try:
            jobs = json.loads(sys.stdin.read())
        except ValueError as exc:
            error("cannot read the job list: %s" % exc)
            return 1
        if not isinstance(jobs, list):
            error("the job list is not a JSON array")
            return 1
        sys.stdout.write(vm_summary(jobs))
    return 0


def pins_command(path, final, report_only, lookup):
    """The pins command: each pin and its verdict on stdout, each problem
    as an error (a warning with ``report_only``), then the counts."""
    try:
        import yaml     # only here and in cephcsi: the other commands need no PyYAML
    except ImportError:
        error("the pins check needs PyYAML")
        return 1
    try:
        with open(path, encoding="utf-8") as fh:
            manifest = yaml.safe_load(fh)
    except (OSError, yaml.YAMLError) as exc:
        error("cannot read %s: %s" % (path, exc))
        return 1
    report = warning if report_only else error
    pins, unreadable = release_pins(manifest)
    problems = 0
    for problem in unreadable:
        print("FAIL %-8s %s" % ("?", problem))
        report("%s: %s" % (path, problem))
        problems += 1
    for pin, found in check_pins(pins, lookup, final=final):
        print("%-4s %-8s %s  [%s]" % ("FAIL" if found else "ok", pin.kind, pin_text(pin), pin.where))
        for problem in found:
            report("%s: %s: %s" % (path, pin.where, problem))
            problems += 1
    summary = "%s: %d pins checked (%s)" % (path, len(pins), pin_counts(pins))
    if problems:
        summary += ": %d problem%s" % (problems, "" if problems == 1 else "s")
    else:
        summary += ": each one is there" + (", and none is a prerelease" if final else "")
    if report_only:
        summary += " (report only)"
    print(summary)
    return 1 if problems and not report_only else 0


if __name__ == "__main__":
    sys.exit(main())
