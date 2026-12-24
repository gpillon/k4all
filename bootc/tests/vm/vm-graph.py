#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""The upgrade graph of the VM test, and the releases its hops start from.

    vm-graph.py graph PUBLISHED.json RELEASES.yaml CANDIDATE INDEX_DIGEST
                [--from VERSION ...] -o OUT.json
    vm-graph.py starts PUBLISHED.json RELEASES.yaml CANDIDATE
    vm-graph.py upto GRAPH.json CANDIDATE [--from VERSION] -o OUT.json
    vm-graph.py hops GRAPH.json CANDIDATE [--from VERSION | both]

graph: the test graph = the published graph, the one every node reads
(the upgrade-graph.json of the Latest release), plus the candidate's entry
of releases.yaml with the index digest of the candidate image (as
indexDigest, never as digest: ADR-0009). A published entry of the same
version is replaced, so the candidate's entry is always the branch's. The
result must pass the rules of k4all-upgrade (as build-graph.py checks
them), and each --from release must reach the candidate.

starts: the start releases of the hop jobs, as a JSON list: the newest
published release before the candidate, and the candidate's minFrom
(ADR-0012). One release when they are the same; a minFrom that has no
entry in the published graph (no k4all-upgrade, no ISO) is left out.

upto: for a graph that has the candidate already: the same without what is
newer, so that the candidate is the latest release a node can reach. Prints
{"start", "path", "digest"}: the start release (--from, else the newest one
before the candidate), its hops, and the candidate's index digest.

hops: for a graph that has the candidate already: the jobs of the lab's hop
scenario, as a JSON list of {"name", "start"}. One, "hop", from --from (or the
default of upto). With both, one per start release: the newest one before the
candidate, and the candidate's minFrom, "hop-from-VERSION"; only "hop" when they
are the same release.
"""

import argparse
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


def graph_upto(tool, graph, candidate, start=""):
    """(the graph up to the candidate, start, path, digest). Raises ValueError."""
    version = tool.normalize_version(candidate)
    key = tool.parse_version(version)
    entries = [dict(e, version=tool.normalize_version(e["version"]))
               for e in graph.get("releases", []) if tool.parse_version(e["version"]) <= key]
    graph = dict(graph, releases=entries)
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
    try:
        path = tool.plan_path(list(releases.values()), start, version)
    except tool.NoPathError as exc:
        raise ValueError("no path from %s to %s: %s" % (start, version, exc)) from exc
    return graph, start, [r.version for r in path], entry["indexDigest"]


def lab_hops(tool, graph, candidate, start=""):
    """The hop jobs of the lab. Raises ValueError when one cannot reach it."""
    if start != "both":
        return [{"name": "hop", "start": graph_upto(tool, graph, candidate, start)[1]}]
    version = tool.normalize_version(candidate)
    newest = graph_upto(tool, graph, candidate)[1]
    [entry] = [r for r in tool.load_graph(graph) if r.version == version]
    # minFrom may be no entry of the graph: the workflow then finds no ISO of it
    # and says so. A hop that was asked for must not vanish.
    first = graph_upto(tool, graph, candidate, entry.min_from)[1]
    if first == newest:
        print("minFrom is the newest release before %s: one hop, from %s" % (version, newest),
              file=sys.stderr)
        return [{"name": "hop", "start": newest}]
    return [{"name": "hop-from-" + v, "start": v} for v in (newest, first)]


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
    args = parser.parse_args(argv)

    tool = load_tool()
    if args.command == "hops":
        try:
            print(json.dumps(lab_hops(tool, load_json(args.graph), args.candidate, args.start)))
        except ValueError as exc:
            print("vm-graph: %s" % exc, file=sys.stderr)
            return 1
        return 0
    if args.command == "upto":
        try:
            graph, start, path, digest = graph_upto(tool, load_json(args.graph),
                                                    args.candidate, args.start)
        except ValueError as exc:
            print("vm-graph: %s" % exc, file=sys.stderr)
            return 1
        with open(args.output, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(graph, indent=2) + "\n")
        print(json.dumps({"start": start, "path": path, "digest": digest}))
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


if __name__ == "__main__":
    sys.exit(main())
