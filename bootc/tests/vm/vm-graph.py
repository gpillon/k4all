#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""The upgrade graph of the VM test, and the releases its hops start from.

    vm-graph.py graph PUBLISHED.json RELEASES.yaml CANDIDATE INDEX_DIGEST
                [--from VERSION ...] -o OUT.json
    vm-graph.py starts PUBLISHED.json RELEASES.yaml CANDIDATE
    vm-graph.py upto GRAPH.json CANDIDATE [--from VERSION] -o OUT.json
    vm-graph.py hops GRAPH.json CANDIDATE [--from VERSION | both]
    vm-graph.py sync GRAPH.json PATCH IMAGE_RELEASE MANIFEST.yaml
                [--manifest-url URL] [-o OUT.json]
    vm-graph.py next-patch GRAPH.json IMAGE_RELEASE MANIFEST.yaml
                --manifest-url URL --output-dir DIR

graph: the test graph = the published graph, the one every node reads
(the upgrade-graph.json of the Latest release), plus the candidate's entry
of releases.yaml with the index digest of the candidate image (as
indexDigest, never as digest: ADR-0009). A published entry of the same
version is replaced, so the candidate's entry is always the branch's. The
result must pass the rules of k4all-upgrade (as build-graph.py checks
them), and each --from release must reach the candidate.

next-patch: a cluster patch that no release has, vX.Y.999, for a cluster on
IMAGE_RELEASE (restore-test.sh). DIR/k4all-release.yaml is MANIFEST, the one
of the image, with that tag, and DIR/upgrade-graph.json lists it, with the
manifest at URL. Prints its version. The rules of `sync` hold for the two.

starts: the start releases of the hop jobs, as a JSON list: the newest
published release before the candidate, and the candidate's minFrom
(ADR-0012). One release when they are the same; a minFrom that has no
entry in the published graph (no k4all-upgrade, no ISO) is left out.

upto: for a graph that has the candidate already: the same without what is
newer, so that the candidate is the latest release a node can reach. Prints
{"start", "path", "digest"}: the start release (--from, else the newest one
before the candidate), its hops, and the candidate's index digest. --from may be a
cluster patch, which has no image: then there is "image" too, its image release,
which the nodes have there and which the path begins at.

hops: for a graph that has the candidate already: the jobs of the lab's hop
scenario, as a JSON list of {"name", "start"}, with "image" as above. One, "hop",
from --from (or the default of upto). With both, one per start: the newest before
the candidate, a release or a cluster patch, and the candidate's minFrom,
"hop-from-VERSION"; only "hop" when they are the same. A cluster patch that is
blocked, or a prerelease, is on no cluster and is no start of both.

sync: the graph of the sync job (k4all#300): GRAPH is the graph that lists
the cluster patch PATCH, as the release job built it or as its GitHub
release carries it, and MANIFEST is the manifest of PATCH. It fails unless a
cluster on IMAGE_RELEASE that reads GRAPH syncs PATCH with MANIFEST: PATCH
is listed, is not blocked and keeps the image of IMAGE_RELEASE; its
manifestSha256 is MANIFEST's and MANIFEST is stamped PATCH; PATCH is the
cluster patch k4all-upgrade chooses, or a prerelease, which it takes only by
name (the sync job names it); and no hop is ahead of the node, which would
come first. With --manifest-url the graph is written with that URL as
the manifest of PATCH, same sha256: the URL the runner serves MANIFEST at.
"""

import argparse
import hashlib
import importlib.machinery
import importlib.util
import json
import os
import re
import sys

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, "..", "..", "overlay", "usr", "local", "bin",
                    "k4all-upgrade")
DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")


def load_tool():
    loader = importlib.machinery.SourceFileLoader("k4all_upgrade", TOOL)
    spec = importlib.util.spec_from_loader("k4all_upgrade", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def load_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def load_yaml(path):
    with open(path, encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def candidate_entry(tool, releases_yaml, candidate):
    """The candidate's entry of releases.yaml, as build-graph.py writes it."""
    version = tool.normalize_version(candidate)
    for rel in tool.load_graph(releases_yaml):
        if rel.version == version:
            if rel.blocked:
                raise ValueError("%s is blocked in releases.yaml" % version)
            entry = rel.to_dict()
            entry.pop("digest", None)
            return entry
    raise ValueError("%s has no entry in releases.yaml" % version)


def test_graph(tool, published, releases_yaml, candidate, digest, starts=()):
    """The test graph (a dict) and the plan of each start release, as
    {start: [versions]}. Raises ValueError on any error."""
    if not DIGEST_RE.match(digest or ""):
        raise ValueError("not an index digest: %r" % (digest,))
    entry = candidate_entry(tool, releases_yaml, candidate)
    entry["indexDigest"] = digest
    version = entry["version"]
    entries = [dict(e) for e in published.get("releases", [])
               if tool.normalize_version(e.get("version", "")) != version]
    entries.append(entry)
    entries.sort(key=lambda e: tool.parse_version(e["version"]))
    with_digest = [e["version"] for e in entries if "digest" in e]
    if with_digest:
        # The tools of v2.2.4 - v2.6.0 stop in HOLD at STAGE on it.
        raise ValueError("entries with digest (ADR-0009): %s"
                         % ", ".join(with_digest))
    graph = {"schema": published.get("schema", 1),
             "image": published.get("image", "ghcr.io/gpillon/k4all-bootc"),
             "releases": entries}
    releases = tool.load_graph(graph)
    errors = tool.validate_graph(releases)
    if errors:
        raise ValueError("the test graph is invalid: %s" % "; ".join(errors))
    plans = {}
    for start in starts:
        start = tool.normalize_version(start)
        try:
            path = tool.plan_path(releases, start, version)
        except tool.NoPathError as exc:
            raise ValueError("no path from %s to %s: %s"
                             % (start, version, exc)) from exc
        if not path or path[-1].version != version:
            raise ValueError("the plan from %s does not reach %s: %s"
                             % (start, version, [r.version for r in path]))
        plans[start] = [r.version for r in path]
    return graph, plans


def start_releases(tool, published, releases_yaml, candidate):
    """The newest published release before the candidate, then its minFrom
    (each once, oldest first)."""
    entry = candidate_entry(tool, releases_yaml, candidate)
    key = tool.parse_version(entry["version"])
    listed = {r.version: r for r in tool.load_graph(published)}
    before = [r for r in listed.values() if r.key < key and not r.blocked]
    starts = set()
    if before:
        starts.add(max(before, key=lambda r: r.key).version)
    min_from = entry["minFrom"]
    if min_from in listed and not listed[min_from].blocked:
        starts.add(min_from)
    else:
        print("minFrom %s is not a published release: no hop from it"
              % min_from, file=sys.stderr)
    return sorted(starts, key=tool.parse_version)


def patches_before(tool, graph, version, releases):
    """(the cluster patches older than ``version``, what is wrong with the graph's)"""
    problems = []
    patches = tool.load_cluster_patches(graph, releases, warn=problems.append)
    problems += tool.validate_cluster_patches(releases, patches)
    return [p for p in patches if p.key < tool.parse_version(version)], problems


def image_of(tool, graph, version, start, releases):
    """The release whose image the nodes of a cluster on ``start`` have: ``start``
    itself, but for a cluster patch. Raises ValueError."""
    if start not in [tool.normalize_version(str(e.get("version") or "")) for e in graph.get("clusterPatches") or []
                     if isinstance(e, dict)]:
        return start
    patches, problems = patches_before(tool, graph, version, releases)
    if problems:
        raise ValueError("the graph is invalid: %s" % "; ".join(problems))
    patch = next(p for p in patches if p.version == start)
    if patch.withdrawn():
        raise ValueError("the start %s is blocked in the graph" % start)
    return patch.image_release


def graph_upto(tool, graph, candidate, start=""):
    """(the graph up to the candidate, start, path, digest). Raises ValueError."""
    version = tool.normalize_version(candidate)
    key = tool.parse_version(version)
    entries = [dict(e, version=tool.normalize_version(e["version"]))
               for e in graph.get("releases", []) if tool.parse_version(e["version"]) <= key]
    graph = dict(graph, releases=entries)
    if graph.get("clusterPatches"):
        graph["clusterPatches"] = [e for e in graph["clusterPatches"] if not (
            isinstance(e, dict) and tool.is_version(e.get("version")) and tool.parse_version(e["version"]) > key)]
    releases = {r.version: r for r in tool.load_graph(graph)}
    if version not in releases:
        raise ValueError("%s is not in the graph" % version)
    if releases[version].blocked:
        raise ValueError("%s is blocked in the graph" % version)
    [entry] = [e for e in entries if e["version"] == version]
    if not DIGEST_RE.match(entry.get("indexDigest") or ""):
        raise ValueError("%s: not an index digest: %r" % (version, entry.get("indexDigest")))
    errors = tool.validate_graph(list(releases.values()))
    if errors:
        raise ValueError("the graph is invalid: %s" % "; ".join(errors))
    if start:
        start = tool.normalize_version(start)
        if tool.parse_version(start) >= key:
            raise ValueError("the start %s is not older than %s" % (start, version))
    else:
        before = [r for r in releases.values() if r.version != version and not r.blocked]
        if not before:
            raise ValueError("nothing before %s in the graph" % version)
        start = max(before, key=lambda r: r.key).version
    image = image_of(tool, graph, version, start, list(releases.values()))
    try:
        path = tool.plan_path(list(releases.values()), image, version)
    except tool.NoPathError as exc:
        raise ValueError("no path from %s to %s: %s" % (image, version, exc)) from exc
    return graph, start, [r.version for r in path], entry["indexDigest"]


def with_image(tool, graph, candidate, start):
    """{"start"}, and "image" when that is a cluster patch."""
    image = image_of(tool, graph, tool.normalize_version(candidate), start, tool.load_graph(graph))
    return dict({"start": start}, **({} if image == start else {"image": image}))


def lab_hops(tool, graph, candidate, start=""):
    """The hop jobs of the lab. Raises ValueError when one cannot reach it."""
    if start != "both":
        graph, start = graph_upto(tool, graph, candidate, start)[:2]
        return [dict({"name": "hop"}, **with_image(tool, graph, candidate, start))]
    version = tool.normalize_version(candidate)
    graph, newest = graph_upto(tool, graph, candidate)[:2]
    releases = tool.load_graph(graph)
    # What most clusters run when the candidate comes.
    patches = [p for p in patches_before(tool, graph, version, releases)[0]
               if not p.withdrawn() and not p.prerelease]
    if patches and patches[-1].key > tool.parse_version(newest):
        newest = graph_upto(tool, graph, candidate, patches[-1].version)[1]
    [entry] = [r for r in releases if r.version == version]
    # minFrom may be no entry of the graph: the workflow then finds no ISO of it
    # and says so. A hop that was asked for must not vanish.
    first = graph_upto(tool, graph, candidate, entry.min_from)[1]
    if first == newest:
        print("minFrom is the newest release before %s: one hop, from %s" % (version, newest),
              file=sys.stderr)
        return [{"name": "hop", "start": newest}]
    return [dict({"name": "hop-from-" + v}, **with_image(tool, graph, version, v)) for v in (newest, first)]


def sync_graph(tool, graph, patch, image_release, manifest_bytes,
               manifest_url=None):
    """The graph of the sync job (a dict). Raises ValueError unless a
    cluster on ``image_release`` that reads it syncs ``patch`` with the
    manifest ``manifest_bytes``."""
    patch = tool.normalize_version(patch)
    image_release = tool.normalize_version(image_release)
    releases = tool.load_graph(graph)
    errors = tool.validate_graph(releases)
    problems = []
    patches = tool.load_cluster_patches(graph, releases, warn=problems.append,
                                        need_manifest=True)
    errors += problems + tool.validate_cluster_patches(releases, patches)
    if errors:
        raise ValueError("the graph is invalid: %s" % "; ".join(errors))
    entry = next((p for p in patches if p.version == patch), None)
    if entry is None:
        raise ValueError("the graph lists no cluster patch %s" % patch)
    if entry.blocked:
        raise ValueError("%s is blocked in the graph" % patch)
    if entry.image_release != image_release:
        raise ValueError("%s keeps the image of %s, not of %s"
                         % (patch, entry.image_release, image_release))
    found = hashlib.sha256(manifest_bytes).hexdigest()
    if found != entry.manifest_sha256:
        raise ValueError("manifestSha256 of %s is %s, the manifest has %s"
                         % (patch, entry.manifest_sha256, found))
    manifest = yaml.safe_load(manifest_bytes.decode("utf-8")) or {}
    tag = ((manifest.get("spec") or {}).get("osImage") or {}).get("imageTag")
    if manifest.get("kind") != "ReleaseManifest" or tag != patch:
        raise ValueError("the manifest is not the ReleaseManifest of %s "
                         "(kind %s, spec.osImage.imageTag %s)"
                         % (patch, manifest.get("kind"), tag))
    # A prerelease (v2.8.1-rc.1, the rehearsal of a cluster patch) is taken
    # only by name: no cluster chooses it, and the sync job names it (`--to`).
    # By name the tool takes a listed one that is newer than what the cluster
    # runs, and the loader above lists none that is not.
    if not getattr(entry, "prerelease", False):
        chosen = tool.next_cluster_patch(patches, image_release, image_release)
        if chosen is None or chosen.version != patch:
            raise ValueError("a cluster on %s would sync %s, not %s"
                             % (image_release, chosen.version if chosen else "nothing", patch))
    # Hops come first: with a hop ahead the node would take it, and the sync
    # of that release would carry its pins.
    try:
        ahead = tool.plan_path(releases, image_release, None)
    except tool.NoPathError as exc:
        raise ValueError("no plan from %s: %s" % (image_release, exc)) from exc
    if ahead:
        raise ValueError("a node on %s has a hop ahead (%s): it would hop, "
                         "not sync %s" % (image_release,
                                          " -> ".join(r.version for r in ahead), patch))
    out = dict(graph)
    if manifest_url:
        out["clusterPatches"] = [
            dict(e, manifest=manifest_url)
            if isinstance(e, dict) and e.get("version")
            and tool.normalize_version(str(e["version"])) == patch else e
            for e in graph.get("clusterPatches") or []]
    return out


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("graph")
    p.add_argument("published")
    p.add_argument("releases")
    p.add_argument("candidate")
    p.add_argument("digest")
    p.add_argument("--from", dest="starts", action="append", default=[])
    p.add_argument("-o", "--output", default="-")
    p = sub.add_parser("starts")
    p.add_argument("published")
    p.add_argument("releases")
    p.add_argument("candidate")
    p = sub.add_parser("upto")
    p.add_argument("graph")
    p.add_argument("candidate")
    p.add_argument("--from", dest="start", default="")
    p.add_argument("-o", "--output", required=True)
    p = sub.add_parser("hops")
    p.add_argument("graph")
    p.add_argument("candidate")
    p.add_argument("--from", dest="start", default="")
    p = sub.add_parser("sync")
    p.add_argument("graph")
    p.add_argument("patch")
    p.add_argument("image_release")
    p.add_argument("manifest")
    p.add_argument("--manifest-url", default="")
    p.add_argument("-o", "--output", default="")
    p = sub.add_parser("next-patch")
    p.add_argument("graph")
    p.add_argument("image_release")
    p.add_argument("manifest")
    p.add_argument("--manifest-url", required=True)
    p.add_argument("--output-dir", required=True)
    args = parser.parse_args(argv)

    tool = load_tool()
    if args.command == "hops":
        try:
            print(json.dumps(lab_hops(tool, load_json(args.graph), args.candidate, args.start)))
        except ValueError as exc:
            print("vm-graph: %s" % exc, file=sys.stderr)
            return 1
        return 0
    if args.command == "sync":
        return cmd_sync(tool, args)
    if args.command == "next-patch":
        return cmd_next_patch(tool, args)
    if args.command == "upto":
        try:
            graph, start, path, digest = graph_upto(tool, load_json(args.graph),
                                                    args.candidate, args.start)
        except ValueError as exc:
            print("vm-graph: %s" % exc, file=sys.stderr)
            return 1
        with open(args.output, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(graph, indent=2) + "\n")
        print(json.dumps(dict(with_image(tool, graph, args.candidate, start), path=path, digest=digest)))
        return 0
    published = load_json(args.published)
    releases_yaml = load_yaml(args.releases)
    try:
        if args.command == "starts":
            print(json.dumps(start_releases(tool, published, releases_yaml,
                                            args.candidate)))
            return 0
        graph, plans = test_graph(tool, published, releases_yaml,
                                  args.candidate, args.digest, args.starts)
    except ValueError as exc:
        print("vm-graph: %s" % exc, file=sys.stderr)
        return 1
    for start, path in plans.items():
        print("plan: %s -> %s" % (start, " -> ".join(path)), file=sys.stderr)
    doc = json.dumps(graph, indent=2) + "\n"
    if args.output == "-":
        sys.stdout.write(doc)
    else:
        with open(args.output, "w", encoding="utf-8") as fh:
            fh.write(doc)
    return 0


def next_patch(tool, graph, image_release, manifest_text, manifest_url):
    """(version, graph, manifest as bytes) of `next-patch`. ValueError."""
    image_release = tool.normalize_version(image_release)
    version = "%s.999" % image_release.rpartition(".")[0]
    manifest = yaml.safe_load(manifest_text)
    manifest["spec"]["osImage"]["imageTag"] = version
    data = yaml.safe_dump(manifest, sort_keys=False, allow_unicode=True).encode("utf-8")
    graph = dict(graph, clusterPatches=(graph.get("clusterPatches") or []) + [{
        "version": version, "imageRelease": image_release, "blocked": False,
        # an address as a release has it: sync_graph() looks, then puts the real one there
        "manifest": "https://github.com/gpillon/k4all/releases/download/%s/k4all-release.yaml" % version,
        "manifestSha256": hashlib.sha256(data).hexdigest(),
        "notes": "Made up by the restore test. No release has it."}])
    return version, sync_graph(tool, graph, version, image_release, data, manifest_url), data


def cmd_next_patch(tool, args):
    try:
        with open(args.manifest, encoding="utf-8") as fh:
            version, graph, manifest = next_patch(tool, load_json(args.graph), args.image_release,
                                                  fh.read(), args.manifest_url)
    except (OSError, ValueError, KeyError, TypeError, yaml.YAMLError) as exc:
        print("vm-graph: %s" % exc, file=sys.stderr)
        return 1
    os.makedirs(args.output_dir, exist_ok=True)
    with open(os.path.join(args.output_dir, "k4all-release.yaml"), "wb") as fh:
        fh.write(manifest)
    with open(os.path.join(args.output_dir, "upgrade-graph.json"), "w", encoding="utf-8") as fh:
        fh.write(json.dumps(graph, indent=2) + "\n")
    print(version)
    return 0


def cmd_sync(tool, args):
    try:
        with open(args.manifest, "rb") as fh:
            manifest = fh.read()
        graph = sync_graph(tool, load_json(args.graph), args.patch,
                           args.image_release, manifest, args.manifest_url)
    except (OSError, ValueError, yaml.YAMLError) as exc:
        print("vm-graph: %s" % exc, file=sys.stderr)
        return 1
    print("sync: a cluster on %s syncs %s" % (args.image_release, args.patch),
          file=sys.stderr)
    if args.output:
        doc = json.dumps(graph, indent=2) + "\n"
        if args.output == "-":
            sys.stdout.write(doc)
        else:
            with open(args.output, "w", encoding="utf-8") as fh:
                fh.write(doc)
    return 0


if __name__ == "__main__":
    sys.exit(main())
