"""The upgrade tool of every published release ignores `clusterPatches`
(k4all#300, section 2).

A node reads the graph of the Latest release with the tool of the release
it runs (ADR-0004). So the list that v2.8.0 adds next to `releases` reaches
every tool from v2.2.4 on. Each of them, taken from its tag, gets the repo's
graph with and without the list, through its own load_best_graph and a host
that has no graph in its image: a tool that falls back shows. The answers
must be the same: the releases, the paths, what the timer may run, what the
agent answers to a hop request, and what a saved plan does.
"""

import importlib.machinery
import importlib.util
import json
import os

import pytest
import yaml

from conftest import REPO, TOOL, ku
from test_graph import missing_tag, shipped_tool

RELEASES_YAML = os.path.join(REPO, "bootc", "upgrade", "releases.yaml")
FIRST_TOOL = "v2.2.4"       # the bridge release: the first k4all-upgrade
# The first release whose tool syncs cluster patches, and so reads
# `clusterSync` in the state file (k4all#300).
FIRST_SYNC_TOOL = "v2.8.0"
CFG = {"graphUrl": "https://example.invalid/upgrade-graph.json",
       "image": "ghcr.io/gpillon/k4all-bootc"}
SHA = "ab" * 32


def repo_releases():
    """The releases of the repo as the list has them, a withdrawn one too:
    nodes may run it, and its tool."""
    with open(RELEASES_YAML, encoding="utf-8") as fh:
        return yaml.safe_load(fh)["releases"]


def base_releases():
    """The repo's releases with nothing blocked, and with a v2.8.0 when the
    repo has none yet: a cluster patch is built on v2.8.0 or a later release.

    The graphs below build on the newest release and ask for paths to it. One
    that is withdrawn must not turn them red on that day (k4all#368). What the
    tools answer then is a graph of its own ("the newest release withdrawn"),
    which is asked for every day."""
    releases = repo_releases()
    for entry in releases:
        entry.pop("blocked", None)
    if not any(ku.parse_version(r["version"]) >= ku.parse_version("v2.8.0")
               for r in releases):
        last = releases[-1]
        releases.append(dict(last, version="v2.8.0", kind="minor",
                             minFrom=last["version"], notes="the next minor"))
    return releases


BASE = base_releases()
# The image release of the cluster patches below: the newest release.
IMAGE_RELEASE = BASE[-1]["version"]
_KEY = ku.parse_version(IMAGE_RELEASE)


def later(patch=0, minor=0):
    """A version after the newest release: +patch, or the X.(Y+minor).0."""
    if minor:
        return "v%d.%d.0" % (_KEY[0], _KEY[1] + minor)
    return "v%d.%d.%d" % (_KEY[0], _KEY[1], _KEY[2] + patch)


def patch(version, **extra):
    return dict({"version": version, "imageRelease": IMAGE_RELEASE,
                 "manifest": "https://example.invalid/%s/k4all-release.yaml" % version,
                 "manifestSha256": SHA, "blocked": False, "notes": "a cluster patch"},
                **extra)


def node_release(version, kind, min_from):
    return dict(BASE[-1], version=version, kind=kind, minFrom=min_from,
                notes="a later release")


# name -> (releases, clusterPatches)
VARIANTS = {
    "an empty list": (BASE, []),
    "one with fields nobody knows": (BASE, [patch(
        later(1), track="cluster", gates={"lab": "passed"}, kind="minor",
        minFrom="v2.0.0", kubernetes="9.99.9", digest="sha256:" + SHA,
        indexDigest="sha256:" + SHA, syncManifest=True)]),
    "a blocked one and a second one": (BASE, [patch(later(1), blocked=True),
                                             patch(later(2))]),
    "broken entries": (BASE, [{"version": later(1)}, {}, later(2), 7, None]),
    "a list that is not a list": (BASE, {"version": later(1)}),
    "a node patch after cluster patches": (
        BASE + [node_release(later(3), "patch", IMAGE_RELEASE)],
        [patch(later(1)), patch(later(2))]),
    "the last release before a minor": (
        BASE + [node_release(later(minor=1), "minor", IMAGE_RELEASE)],
        [patch(later(1))]),
    # its cluster patches are blocked with it
    "the newest release withdrawn": (
        BASE[:-1] + [dict(BASE[-1], blocked=True)],
        [patch(later(1), blocked=True)]),
}
CLUSTER_PATCH_VERSIONS = [later(1), later(2)]


def published_tags():
    """Every release of the repo graph from the first tool on. The newest
    one may have no tag yet (the release being prepared): its tool is the
    working tree's."""
    return [r["version"] for r in repo_releases()
            if ku.parse_version(r["version"]) >= ku.parse_version(FIRST_TOOL)]


def knows_the_cluster_sync(tag):
    return ku.parse_version(tag) >= ku.parse_version(FIRST_SYNC_TOOL)


def tool_of(tag, tmp_path):
    if tag == repo_releases()[-1]["version"]:
        try:
            return shipped_tool(tag, tmp_path)
        except (pytest.skip.Exception, pytest.fail.Exception):
            loader = importlib.machinery.SourceFileLoader("k4all_upgrade_tree", TOOL)
            module = importlib.util.module_from_spec(
                importlib.util.spec_from_loader("k4all_upgrade_tree", loader))
            loader.exec_module(module)
            return module
    return shipped_tool(tag, tmp_path)


class GraphHost:
    """A node whose graphUrl answers ``doc`` and whose image has no graph:
    a tool that falls back to the image's graph finds none, and says so."""

    def __init__(self, doc):
        self.doc = doc
        self.logs = []
        self.asked_for_the_image_graph = False

    def fetch(self, url, timeout=20):
        assert url == CFG["graphUrl"]
        return json.dumps(self.doc).encode()

    def log(self, message):
        self.logs.append(message)

    def exists(self, path):
        self.asked_for_the_image_graph = True
        return False


def outcome(call, *args):
    """What ``call`` answers: the versions of the releases it returns, its
    plain answer, or the error it raises."""
    try:
        result = call(*args)
    except Exception as exc:  # pylint: disable=broad-except
        return "%s: %s" % (type(exc).__name__, exc)
    if isinstance(result, list):
        return [rel.version for rel in result]
    return getattr(result, "version", result)


def answers(tool, doc):
    """Everything a node of this tool would do with the graph ``doc``."""
    host = GraphHost(doc)
    releases = tool.load_best_graph(host, CFG)
    assert not host.asked_for_the_image_graph, \
        "the tool fell back to the graph in its image: %s" % host.logs
    assert not [m for m in host.logs if "cannot fetch" in m], host.logs
    versions = [rel.version for rel in releases]
    targets = versions + CLUSTER_PATCH_VERSIONS
    out = {
        "errors": tool.validate_graph(releases),
        "releases": [rel.to_dict() for rel in releases],
        "images": [rel.image_ref(CFG["image"]) for rel in releases],
        "paths": {}, "auto": {}, "hops": {}, "saved": {},
    }
    by_version = {rel.version: rel for rel in releases}
    for current in versions:
        for target in [None] + targets:
            out["paths"][current, target] = outcome(
                tool.plan_path, releases, current, target)
        try:
            path = tool.plan_path(releases, current)
        except tool.NoPathError:
            path = []
        for allow in ("patch", "minor"):
            out["auto"][current, allow] = outcome(
                tool.auto_allowed, path, current, allow)
        # the agent's answer to upgrade-target: the release before the
        # node's own, the two after it, the newest, and a cluster patch
        at = versions.index(current)
        near = versions[max(0, at - 1):at] + versions[at + 1:at + 3]
        for target in near + versions[-1:] + CLUSTER_PATCH_VERSIONS:
            out["hops"][current, target] = outcome(
                tool.check_single_hop, releases, current, target)
        if not hasattr(tool, "stale_hop"):
            continue
        # a plan saved before this graph was published (k4all#73): the
        # timer's, and one of `run` or of the operator (the same rules)
        for nxt in versions[at + 1:at + 2] + versions[-1:]:
            if by_version[nxt].key <= by_version[current].key:
                continue
            state = {"current": current, "target": versions[-1], "hop": None,
                     "pending": [by_version[nxt].to_dict()]}
            out["saved"][current, nxt] = (
                outcome(tool.stale_hop, releases, dict(state, mode="auto")),
                outcome(tool.replan, releases, dict(state, mode="auto"), "patch"),
                outcome(tool.replan, releases, dict(state, mode="auto"), "minor"),
                outcome(tool.replan, releases, dict(state, mode="operator"), "patch"))
    return out


@pytest.mark.parametrize("tag", published_tags())
def test_a_published_tool_gives_the_same_answers_with_the_list(tag, tmp_path):
    tool = tool_of(tag, tmp_path)
    plains = {}
    for name, (releases, patches) in VARIANTS.items():
        key = json.dumps(releases)
        if key not in plains:
            plains[key] = answers(tool, {"schema": 1, "image": CFG["image"],
                                         "releases": releases})
        plain = plains[key]
        with_list = answers(tool, {"schema": 1, "image": CFG["image"],
                                   "releases": releases,
                                   "clusterPatches": patches})
        assert plain["errors"] == [], name
        assert [r["version"] for r in plain["releases"]] == [
            r["version"] for r in releases], name
        for what in plain:
            assert with_list[what] == plain[what], "%s: %s" % (name, what)
        # the fixture does plan: an answer that is always an error would
        # compare equal too
        newest = [r["version"] for r in releases if not r.get("blocked")][-1]
        assert plain["paths"][FIRST_TOOL, None][-1] == newest, name
        assert plain["hops"][IMAGE_RELEASE, later(1)] == (
            "NoPathError: release %s is not in the upgrade graph or is blocked"
            % later(1)), name
        if hasattr(tool, "stale_hop"):
            assert plain["saved"], name


# --- the state file after a cluster patch sync (k4all#300, "The state file") --
# A tool reads state.json of a newer tool after a rollback by hand
# (ADR-0004). For a tool before v2.8.0 `clusterSync` is a key it does not
# know, and the history has an entry with a result it does not know: it
# must read the file as if neither were there. A tool from v2.8.0 on knows
# the key, and must read it.
def synced_states():
    """(plain, with): state files as the tool of this tree writes them
    around a cluster patch sync, and the same without the sync."""
    hop = {"from": "v2.7.8", "to": IMAGE_RELEASE, "result": "ok",
           "at": "2027-01-10T02:40:00"}
    synced = {"from": IMAGE_RELEASE, "to": later(1), "result": "synced",
              "at": "2027-01-16T02:31:07"}
    base = {"schema": 1, "mode": "auto", "target": IMAGE_RELEASE,
            "current": IMAGE_RELEASE, "pending": [], "image": CFG["image"],
            "hop": None, "phase": "DONE", "rollbacks": 0, "hold": None,
            "history": [hop], "updatedAt": "2027-01-16T02:31:07"}
    sync = {"release": later(1), "imageRelease": IMAGE_RELEASE,
            "from": IMAGE_RELEASE, "mode": "auto", "phase": "SYNC",
            "applied": False, "waiting": None, "hold": None,
            "at": "2027-01-16T02:31:07"}
    pairs = []
    for name, change, history in (
            ("waiting", {"phase": "PREFLIGHT", "waiting": "nodes not Ready: w"}, [hop]),
            ("running", {}, [hop]),
            ("on hold", {"applied": True, "hold": {
                "reason": "components failed after the sync: traefik",
                "phase": "SYNC", "at": "2027-01-16T03:20:00"}}, [hop]),
            ("done", {"phase": "DONE", "applied": True}, [hop, synced])):
        pairs.append((name, dict(base, history=[hop]),
                      dict(base, history=history, clusterSync=dict(sync, **change))))
    # a node that never hopped: its state file starts with the sync
    fresh = dict(base, target=None, history=[])
    pairs.append(("done, no plan before", fresh, dict(
        fresh, history=[synced],
        clusterSync=dict(sync, phase="DONE", applied=True))))
    return pairs


def reads_of(tool, state):
    """What a tool makes of a state file, wherever it reads one outside a
    plan of its own."""
    import contextlib
    import io
    got = {"active": bool(tool._active(state))}
    for target in (None, IMAGE_RELEASE, later(1)):
        got["report", target] = outcome(tool.node_report, json.loads(
            json.dumps(state)), "bootstrap", None, None, target)
    for name in ("_agent_may_start", "_parked", "operator_driven"):
        if hasattr(tool, name):
            got[name] = outcome(getattr(tool, name), state)
    if hasattr(tool, "refuse_while_sync_pending"):
        got["refusal"] = outcome(tool.refuse_while_sync_pending, state)
    for booted in ("v2.7.8", IMAGE_RELEASE):
        if hasattr(tool, "uncommitted_release_line"):
            got["line", booted] = outcome(tool.uncommitted_release_line,
                                          state, booted)
        if hasattr(tool, "_print_upgrade"):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                tool._print_upgrade(json.loads(json.dumps(state)), booted)
            got["status", booted] = out.getvalue()
    return got


@pytest.mark.parametrize("tag", [
    tag for tag in published_tags() if not knows_the_cluster_sync(tag)])
def test_a_published_tool_ignores_the_cluster_sync_of_a_state_file(tag, tmp_path):
    tool = tool_of(tag, tmp_path)
    assert not hasattr(tool, "cluster_sync_of"), \
        "%s is before %s and knows the key" % (tag, FIRST_SYNC_TOOL)
    for name, plain, with_sync in synced_states():
        before, after = reads_of(tool, plain), reads_of(tool, with_sync)
        assert before["active"] is False, name
        # the tool does answer: errors on both sides would compare equal
        assert isinstance(before["report", IMAGE_RELEASE], dict), name
        for what in before:
            assert after[what] == before[what], "%s: %s" % (name, what)


def reads_the_cluster_sync(tool):
    """A tool that knows `clusterSync` shows a sync on HOLD as a HOLD on
    the Node, where the same file without the key shows nothing."""
    name, plain, with_sync = synced_states()[2]
    assert name == "on hold"
    assert hasattr(tool, "cluster_sync_of")
    before, after = reads_of(tool, plain), reads_of(tool, with_sync)
    assert before["active"] is False and after != before
    assert isinstance(before["report", None], dict), before["report", None]
    assert before["report", None].get(tool.ANNOTATION_PHASE) is None
    assert after["report", None][tool.ANNOTATION_PHASE] == "HOLD"


def test_a_published_tool_from_the_first_that_syncs_reads_the_cluster_sync(
        tmp_path):
    """Not a parameter per tag: until v2.8.0 is in the graph there is none,
    and an empty set of parameters would be a skip. A release that is in
    the graph with no tag yet (the release being prepared) is read from
    this tree, as everywhere in this file."""
    for tag in published_tags():
        if knows_the_cluster_sync(tag):
            reads_the_cluster_sync(tool_of(tag, tmp_path))


def test_the_tool_of_this_tree_does_read_the_cluster_sync():
    """So the test of the older tools would catch one that did."""
    reads_the_cluster_sync(ku)
    _, _, with_sync = synced_states()[2]
    assert ku.node_report(with_sync, "bootstrap")[ku.ANNOTATION_PHASE] == "HOLD"


def test_every_published_tool_is_in_one_of_the_two_tests():
    older = [t for t in published_tags() if not knows_the_cluster_sync(t)]
    newer = [t for t in published_tags() if knows_the_cluster_sync(t)]
    assert older + newer == published_tags(), "the graph is in version order"
    assert older[0] == FIRST_TOOL and "v2.7.8" in older


def test_the_test_runs_every_release_from_the_first_tool():
    tags = published_tags()
    assert tags[0] == FIRST_TOOL and len(tags) >= 21
    assert tags == [r["version"] for r in repo_releases()], \
        "the repo graph starts at the first k4all-upgrade"


def test_a_tool_that_reads_the_list_would_be_caught(tmp_path):
    # the fixture's own proof: a tool that counts a cluster patch as a
    # release gives another answer
    tag = published_tags()[0]
    text = open(str(tmp_path_tool(tag, tmp_path)), encoding="utf-8").read()
    marker = 'entries = data.get("releases", []) if isinstance(data, dict) else data'
    assert text.count(marker) == 1
    reads_it = tmp_path / "reads-the-list"
    reads_it.write_text(text.replace(marker, marker + (
        '\n    if isinstance(data, dict) and isinstance(data.get("clusterPatches"), list):'
        '\n        entries = entries + [dict(entries[-1], version=p["version"],'
        ' kind="patch", minFrom=p["imageRelease"]) for p in data["clusterPatches"]'
        ' if isinstance(p, dict) and "imageRelease" in p]')))
    loader = importlib.machinery.SourceFileLoader("k4all_upgrade_reads", str(reads_it))
    tool = importlib.util.module_from_spec(
        importlib.util.spec_from_loader("k4all_upgrade_reads", loader))
    loader.exec_module(tool)
    releases, patches = VARIANTS["one with fields nobody knows"]
    plain = answers(tool, {"releases": releases})
    with_list = answers(tool, {"releases": releases, "clusterPatches": patches})
    assert with_list["paths"] != plain["paths"]
    assert with_list["hops"] != plain["hops"]


def tmp_path_tool(tag, tmp_path):
    """The file shipped_tool writes for ``tag``."""
    shipped_tool(tag, tmp_path)
    return tmp_path / ("k4all-upgrade-" + tag)


def test_a_fall_back_to_the_image_graph_would_be_caught():
    class FallsBack:
        NoPathError = ku.NoPathError

        @staticmethod
        def load_best_graph(host, cfg):
            host.log("cannot fetch %s (boom); using the graph in the image"
                     % cfg["graphUrl"])
            host.exists("/usr/local/share/k4all-upgrade/releases.json")
            return ku.load_graph({"releases": BASE})
    with pytest.raises(AssertionError, match="fell back"):
        answers(FallsBack, {"releases": BASE, "clusterPatches": []})


def test_missing_tag_is_what_a_checkout_without_tags_gets(tmp_path, monkeypatch):
    # in CI a checkout without the tags must fail, not skip every tool
    monkeypatch.setenv("CI", "true")
    with pytest.raises(pytest.fail.Exception):
        missing_tag("v0.0.0-missing")
