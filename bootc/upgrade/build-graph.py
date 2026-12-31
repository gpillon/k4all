#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Build upgrade-graph.json from bootc/upgrade/releases.yaml.

    build-graph.py releases.yaml [-o upgrade-graph.json]
                   [--image ghcr.io/gpillon/k4all-bootc]
                   [--digest v2.2.4=sha256:...] [--resolve-digests]
                   [--require-digests]
                   [--repository gpillon/k4all]
                   [--manifest v2.8.1=k4all-release.yaml]
                   [--previous-graph upgrade-graph.json]
                   [--require-manifests]

The versioning rules live in k4all-upgrade itself; this script imports them,
so the CI, the image and the node all agree on what a valid graph is.

Each release gets the digest of its multi-arch index as `indexDigest`, never
as `digest`. The k4all-upgrade of v2.2.4 - v2.6.0 switches to image@digest
when an entry has `digest`, then cannot match what bootc staged (bootc
reports the platform manifest's digest) and stops in HOLD at STAGE. Those
tools ignore keys they do not know, so they keep using the release tags.

It is the digest of --digest, which the release job gives for the image that its
own run pushed, else the `indexDigest` of the entry in releases.yaml, else
(--resolve-digests) what the release's tag names in the registry. A release that
the graph of the release before (--previous-graph) gives another digest stops the
graph: nodes got that image, and somebody pushed over its tag. A person who means
the new one writes it into the entry: `indexDigest: sha256:...`
(docs/releasing.md, "An older release has another image").

Cluster patches (`clusterPatches`, k4all#300) are published next to
`releases`, each with `manifest`, the URL of the k4all-release.yaml attached
to its GitHub release, and `manifestSha256`. A cluster patch has no image:
its manifest is all a node gets of it, and the sha256 in the graph is what
binds that file to the graph. The two fields come from:

    --manifest VERSION=FILE   the file about to be uploaded for VERSION, the
                              release being built. It is checked: a
                              ReleaseManifest, stamped with VERSION, with the
                              kube-vip pin of its image release. A node
                              refuses a file that fails one of these.
    --previous-graph FILE     the upgrade-graph.json of the release before,
                              for every older cluster patch. Its file was
                              checked when it was published and is never
                              uploaded again, so its sha256 is copied, never
                              computed again (release-checks.py graph then
                              compares it with the published asset).

A blocked cluster patch may have neither: its release job may never have
run. The fields an entry of releases.yaml carries beyond version,
imageRelease, blocked and notes are not published.

The releases that a person gave up (`givenUp`, k4all#413) are copied. What the
file alone shows to be wrong with that list stops the graph
(release_planner/given_up.py).
"""

import argparse
import hashlib
import importlib.machinery
import importlib.util
import json
import os
import re
import subprocess
import sys

from release_planner import given_up

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, "..", "overlay", "usr", "local", "bin", "k4all-upgrade")


def load_tool():
    loader = importlib.machinery.SourceFileLoader("k4all_upgrade", TOOL)
    spec = importlib.util.spec_from_loader("k4all_upgrade", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def load_yaml(path):
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    try:
        import yaml  # pylint: disable=import-outside-toplevel
        return yaml.safe_load(text)
    except ImportError:
        out = subprocess.run(["yq", "-o=json", "eval", ".", path],
                             capture_output=True, text=True, check=True).stdout
        return json.loads(out)


DIGEST_RE = re.compile(r"sha256:[0-9a-f]+")


def given_digests(items):
    """({version: digest}, errors) of the --digest arguments."""
    out, errors = {}, []
    for item in items:
        version, _, digest = item.partition("=")
        if not DIGEST_RE.fullmatch(digest):
            errors.append("--digest %s: write it as VERSION=sha256:..." % item)
        out[version] = digest
    return out, errors


def moved_images(path, tool, entries, stated):
    """Why ``entries`` cannot be published: a release has another image than the
    graph of the release before gave to nodes, and its digest in releases.yaml
    (``stated``) does not say that this is meant. previous_patches() says when that
    graph cannot be read."""
    with open(path, encoding="utf-8") as fh:
        before = {tool.normalize_version(entry["version"]): entry.get("indexDigest")
                  for entry in json.load(fh).get("releases", [])}
    return ["%s: its image is %s, and the graph of the release before gave nodes %s. "
            "The image of a release never changes: docs/releasing.md, \"An older "
            "release has another image\", says what to do"
            % (entry["version"], entry["indexDigest"], before[entry["version"]])
            for entry in entries
            if entry.get("indexDigest") and before.get(entry["version"])
            and entry["indexDigest"] not in (before[entry["version"]], stated[entry["version"]])]


def resolve_digest(image, version):
    """Digest of the multi-arch index (manifest list) for image:version, or ''."""
    proc = subprocess.run(
        ["docker", "buildx", "imagetools", "inspect", "%s:%s" % (image, version),
         "--format", "{{json .Manifest}}"],
        capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        return ""
    return json.loads(proc.stdout).get("digest", "")


RELEASE_MANIFEST_PATH = "bootc/overlay/usr/local/share/k4all-release.yaml"
MANIFEST_ASSET = "k4all-release.yaml"
KUBE_VIP_COMPONENT = "kube-vip"


SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def manifest_url(repository, version):
    """Where the release job attaches a cluster patch's manifest."""
    return "https://github.com/%s/releases/download/%s/%s" % (
        repository, version, MANIFEST_ASSET)


def parse_manifest(text):
    try:
        import yaml  # pylint: disable=import-outside-toplevel
        return yaml.safe_load(text)
    except ImportError:
        out = subprocess.run(["yq", "-o=json", "eval", ".", "-"], input=text,
                             capture_output=True, text=True, check=True).stdout
        return json.loads(out)


def manifest_at_tag(version):
    """The release manifest of release ``version``, from its tag; None when
    this checkout does not have it."""
    proc = subprocess.run(
        ["git", "-C", HERE, "show", "%s:%s" % (version, RELEASE_MANIFEST_PATH)],
        capture_output=True, text=True, check=False)
    return proc.stdout if proc.returncode == 0 else None


def dig(doc, *keys):
    """``doc[k1][k2]...``; None where a level is not a mapping."""
    for key in keys:
        doc = doc.get(key) if isinstance(doc, dict) else None
    return doc


def kube_vip_pin(manifest):
    """What the host writes kube-vip from: its version and its image."""
    comp = dig(manifest, "spec", "components", KUBE_VIP_COMPONENT)
    return dig(comp, "version"), dig(comp, "image")


def pairs(items, flag):
    """({name: value}, errors) of the ``NAME=VALUE`` arguments of ``flag``."""
    out, errors = {}, []
    for item in items:
        name, eq, value = item.partition("=")
        if not (name and eq and value):
            errors.append("%s %s: write it as VERSION=FILE" % (flag, item))
        else:
            out[name] = value
    return out, errors


def lost_given_up(path, data):
    """Why the list `givenUp` has less than the graph of the release before.
    published_patches() says when that graph cannot be read."""
    try:
        with open(path, encoding="utf-8") as fh:
            before = json.load(fh)
        return given_up.lost(before if isinstance(before, dict) else {}, data)
    except (OSError, ValueError):
        return []


def previous_patches(path, tool):
    """({version: entry}, errors): the cluster patches the graph of the
    release before published. They are not asked again of releases.yaml: a
    published cluster patch stays in the graph."""
    try:
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
    except (OSError, ValueError) as exc:
        return {}, ["--previous-graph %s: cannot read it: %s" % (path, exc)]
    entries = doc.get("clusterPatches") if isinstance(doc, dict) else None
    out = {}
    for entry in entries if isinstance(entries, list) else []:
        try:
            out[tool.normalize_version(entry["version"])] = entry
        except (KeyError, TypeError, ValueError, AttributeError):
            continue        # release-checks.py refused it when it was built
    return out, []


def manifest_errors(patch, manifest, image_manifest):
    """Why the file ``manifest`` cannot be the manifest of cluster patch
    ``patch``, whose image release has ``image_manifest`` (None: it could
    not be read)."""
    if not isinstance(manifest, dict) or manifest.get("kind") != "ReleaseManifest":
        return ["cluster patch %s: its manifest is not a ReleaseManifest"
                % patch.version]
    errors = []
    tag = dig(manifest, "spec", "osImage", "imageTag")
    if tag != patch.version:
        errors.append("cluster patch %s: its manifest is stamped %r "
                      "(spec.osImage.imageTag), not %s: a node would refuse it"
                      % (patch.version, tag, patch.version))
    if image_manifest is None:
        errors.append("cluster patch %s: cannot read the release manifest of "
                      "its image release %s (its tag is not in this checkout; "
                      "give --manifest %s=FILE)"
                      % (patch.version, patch.image_release, patch.image_release))
    elif kube_vip_pin(manifest) != kube_vip_pin(image_manifest):
        errors.append("cluster patch %s: its kube-vip pin is %s, its image "
                      "release %s has %s. The host writes kube-vip from the "
                      "node's own files, a sync never moves it: a new pin "
                      "ships in a node patch"
                      % (patch.version, kube_vip_pin(manifest),
                         patch.image_release, kube_vip_pin(image_manifest)))
    return errors


def published_entry_problem(tool, patch, before, repository):
    """Why the entry ``before``, which the graph of the release before
    published for ``patch``, cannot be carried over; None when it can, or
    when there is none."""
    if not before:
        return None
    try:
        image = tool.normalize_version(before.get("imageRelease"))
    except (ValueError, TypeError, AttributeError):
        image = before.get("imageRelease")
    if image != patch.image_release:
        # Its manifest was built, pin-checked and tested on that release.
        return ("the graph of the release before published it on %s, "
                "releases.yaml says %s. A published cluster patch keeps its "
                "image release: when that release is blocked, give the "
                "cluster patch blocked: true"
                % (image, patch.image_release))
    url, sha256 = before.get("manifest"), before.get("manifestSha256")
    if url is None and sha256 is None:
        return None         # published blocked, with no manifest
    if not isinstance(sha256, str) or not SHA256_RE.match(sha256):
        return ("the graph of the release before gives it the manifestSha256 "
                "%r, which is not 64 hex digits" % (sha256,))
    if url != manifest_url(repository, patch.version):
        return ("the graph of the release before gives it the manifest %r, "
                "not its release's own asset %s"
                % (url, manifest_url(repository, patch.version)))
    return None


def published_patches(tool, patches, releases, args):
    """(entries of clusterPatches to publish, errors)."""
    files, errors = pairs(args.manifest, "--manifest")
    files = {tool.normalize_version(v): path for v, path in files.items()}
    listed = {p.version for p in patches} | {r.version for r in releases}
    errors += ["--manifest %s: no such release in the graph" % version
               for version in sorted(set(files) - listed)]
    previous = {}
    if args.previous_graph:
        previous, problems = previous_patches(args.previous_graph, tool)
        errors += problems
    # Also when the key is gone from releases.yaml, or is empty.
    errors += ["cluster patch %s: the graph of the release before published "
               "it and releases.yaml does not list it. A published cluster "
               "patch stays in the graph: to withdraw it, give it "
               "blocked: true" % version
               for version in sorted(set(previous) - {p.version for p in patches})]
    out = []
    for patch in patches:
        entry = patch.to_dict()
        entry.pop("manifest", None)
        entry.pop("manifestSha256", None)
        manifest = sha256 = None
        before = previous.get(patch.version) or {}
        problem = published_entry_problem(tool, patch, before, args.repository)
        if problem:
            errors.append("cluster patch %s: %s" % (patch.version, problem))
            before = {}
        if patch.version in files:
            with open(files[patch.version], "rb") as fh:
                raw = fh.read()
            sha256 = hashlib.sha256(raw).hexdigest()
            manifest = manifest_url(args.repository, patch.version)
            if before.get("manifestSha256") not in (None, "", sha256):
                errors.append(
                    "cluster patch %s: %s has sha256 %s, the graph of the "
                    "release before published %s: a published manifest is "
                    "never uploaded again"
                    % (patch.version, files[patch.version], sha256,
                       before["manifestSha256"]))
            image_text = None
            if patch.image_release in files:
                with open(files[patch.image_release], encoding="utf-8") as fh:
                    image_text = fh.read()
            else:
                image_text = manifest_at_tag(patch.image_release)
            errors.extend(manifest_errors(
                patch, parse_manifest(raw.decode("utf-8")),
                None if image_text is None else parse_manifest(image_text)))
        elif before.get("manifest") and before.get("manifestSha256"):
            manifest, sha256 = before["manifest"], before["manifestSha256"]
        if manifest:
            entry = {"version": entry.pop("version"),
                     "imageRelease": entry.pop("imageRelease"),
                     "manifest": manifest, "manifestSha256": sha256, **entry}
        elif args.require_manifests and not patch.blocked:
            errors.append("no manifest for cluster patch %s: give --manifest "
                          "%s=FILE for the release being built, or "
                          "--previous-graph for an older one"
                          % (patch.version, patch.version))
        out.append(entry)
    return out, errors


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("releases")
    parser.add_argument("-o", "--output", default="-")
    parser.add_argument("--image", default="ghcr.io/gpillon/k4all-bootc")
    parser.add_argument("--digest", action="append", default=[],
                        metavar="VERSION=DIGEST",
                        help="index digest of a release (written as indexDigest)")
    parser.add_argument("--resolve-digests", action="store_true",
                        help="look up missing digests in the registry")
    parser.add_argument("--require-digests", action="store_true",
                        help="fail when a release has no digest")
    parser.add_argument("--repository", default="gpillon/k4all",
                        help="OWNER/REPO whose releases carry the manifests of "
                             "the cluster patches")
    parser.add_argument("--manifest", action="append", default=[],
                        metavar="VERSION=FILE",
                        help="the k4all-release.yaml about to be uploaded for "
                             "a cluster patch (or the one of its image "
                             "release, instead of the one at its tag)")
    parser.add_argument("--previous-graph", metavar="FILE",
                        help="the upgrade-graph.json of the release before: "
                             "the manifests of the older cluster patches, and "
                             "the images that the older releases keep")
    parser.add_argument("--require-manifests", action="store_true",
                        help="fail when a cluster patch that is not blocked "
                             "has no manifest")
    args = parser.parse_args(argv)

    tool = load_tool()
    data = load_yaml(args.releases) or {}
    releases = tool.load_graph(data)
    errors = tool.validate_graph(releases)
    # On a node a cluster patch that cannot be used is dropped and hops go
    # on. Here it stops the graph: nothing broken is published.
    patches = tool.load_cluster_patches(data, releases, warn=errors.append,
                                        need_manifest=False)
    errors += tool.validate_cluster_patches(releases, patches)
    errors += given_up.problems(data)
    known, problems = given_digests(args.digest)
    errors += problems
    if not errors and args.previous_graph:
        errors = lost_given_up(args.previous_graph, data)
    if not errors:
        cluster_patches, errors = published_patches(tool, patches, releases, args)
    if errors:
        for err in errors:
            print("graph error: %s" % err, file=sys.stderr)
        return 1

    out = []
    for rel in releases:
        entry = rel.to_dict()
        entry.pop("digest", None)       # never: see the module docstring
        digest = known.get(rel.version) or rel.index_digest
        if not digest and args.resolve_digests:
            digest = resolve_digest(args.image, rel.version)
        if digest:
            entry["indexDigest"] = digest
        elif args.require_digests:
            print("graph error: no digest for %s" % rel.version, file=sys.stderr)
            return 1
        out.append(entry)
    if args.previous_graph:
        errors = moved_images(args.previous_graph, tool, out,
                              {rel.version: rel.index_digest for rel in releases})
        for err in errors:
            print("graph error: %s" % err, file=sys.stderr)
        if errors:
            return 1

    doc = json.dumps({"schema": 1, "image": args.image, "releases": out,
                      "clusterPatches": cluster_patches,
                      given_up.LIST: given_up.as_rows(given_up.read(data))},
                     indent=2) + "\n"
    if args.output == "-":
        sys.stdout.write(doc)
    else:
        with open(args.output, "w", encoding="utf-8") as fh:
            fh.write(doc)
    return 0


if __name__ == "__main__":
    sys.exit(main())
