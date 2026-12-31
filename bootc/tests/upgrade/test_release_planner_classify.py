"""release-planner.py classify and classify-since: what main would ship, per
track, from the changes, their fragments and the pre-reboot detector."""

import json
import os

import pytest

from conftest import REPO
from planner import run
from test_release_checks import checks as release_checks

MANIFEST = "bootc/overlay/usr/local/share/k4all-release.yaml"
HOST = "bootc/Containerfile"
TOOL = "bootc/overlay/usr/local/bin/k4all-upgrade"
AREAS = "bootc/upgrade/change-areas.yaml"
BOT = "k4all-release-bot[bot]"


@pytest.fixture(autouse=True)
def outside_actions(monkeypatch):
    """The planner writes annotations under Actions: the same text in CI."""
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)


def change(number, *paths, author="gpillon", commit="c" * 40, merged="2027-01-02T00:00:00Z"):
    return {"commit": commit, "pullRequest": number, "merged": merged if number else None,
            "author": author if number else None, "paths": list(paths)}


def fragment(release_class, pre_reboot=False):
    return "class: %s\npreReboot: %s\n" % (release_class, str(pre_reboot).lower())


def carried(number):
    return "bootc/upgrade/changes/%d.yaml" % number


class Main:
    """A main with ``changes`` since v2.7.6 and ``fragments`` {number: text}.
    With ``patched`` a cluster patch, v2.7.7, shipped before the changes
    ``patched``: they are the only ones since the Latest release."""

    def __init__(self, root, changes, fragments, detector=(), patched=None):
        self.repo, self.facts = root / "repo", root / "facts"
        folder = self.repo / "bootc" / "upgrade" / "changes"
        folder.mkdir(parents=True)
        self.facts.mkdir()
        with open(os.path.join(REPO, AREAS), encoding="utf-8") as fh:
            (self.repo / AREAS).write_text(fh.read())
        for number, text in fragments.items():
            (folder / ("%d.yaml" % number)).write_text(text)
        for track in ("cluster", "node"):
            self.write("classify-%s.json" % track, {"since": "v2.7.6", "changes": changes})
        self.write("classify-pre-reboot.json",
                   {"since": "v2.7.6", "changed": bool(detector), "changes": list(detector)})
        if patched is not None:
            self.write("classify-cluster.json", {"since": "v2.7.7", "changes": patched})

    def write(self, name, doc):
        (self.facts / name).write_text(json.dumps(doc))

    def classify(self, track):
        """(process, the JSON it printed, the verdict it left)."""
        verdict = self.facts / "verdict.json"
        proc = run("classify", "--track", track, "--today", "2026-12-22", "--facts", self.facts,
                   "--repo", self.repo, "--verdict", verdict)
        doc = json.loads(proc.stdout)
        waits = track == "cluster" and (doc["waitsFor"] or doc["gaveUp"] or doc["onItsWay"])
        assert proc.returncode == (1 if doc["red"] else 3 if waits else 0), proc.stderr
        if track == "cluster":
            assert doc["mayCut"] == (proc.returncode == 0)
            assert proc.stderr.count("error: no cluster patch may be cut: #") == len(doc["waitsFor"])
        left = json.loads(verdict.read_text())
        assert (left["track"], left["red"]) == (track, doc["red"])
        return doc

    def watch(self):
        return run("watch", "--today", "2026-12-22", "--facts", self.facts,
                   "--repo", self.repo, "--verdict", self.facts / "watch.json")


@pytest.fixture
def main(tmp_path):
    return lambda changes, fragments=None, **more: Main(tmp_path, changes, fragments or {}, **more)


# --- the two tracks -----------------------------------------------------------
def test_a_host_change_with_no_fragment_stops_the_node_track_only(main):
    repo = main([change(290, HOST)])
    node, cluster = repo.classify("node"), repo.classify("cluster")
    [reason] = node["red"]
    assert "#290" in reason and "changes/290.yaml" in reason
    assert node["included"] == []
    assert cluster["red"] == []
    assert cluster["class"] is None and cluster["later"] == [290]


def test_a_manifest_change_of_class_cluster_ships_with_the_cluster_track(main):
    repo = main([change(290, MANIFEST, "docs/cloister.md")], {290: fragment("cluster")})
    cluster, node = repo.classify("cluster"), repo.classify("node")
    assert cluster == {"track": "cluster", "since": "v2.7.6", "class": "cluster",
                       "preReboot": False, "preRebootWhy": [], "included": [290],
                       "later": [], "waitsFor": [], "onItsWay": {}, "gaveUp": None, "mayCut": True,
                       "red": []}
    # a node that skipped the cluster patches gets it with the node patch
    assert node["included"] == [290] and node["class"] == "node" and node["red"] == []


@pytest.mark.parametrize("given_up, waits", [
    ([], None), (["v2.8.0"], "v2.8.0"), (["v2.8.0", "v2.8.1"], "v2.8.0"), (["v2.8.0", "v2.9.0"], "v2.9.0"),
    (["v2.7.0"], None),             # its replacement is out
    (["v2.7.7"], None)])            # a patch: the next one comes from main
def test_after_a_minor_is_given_up_main_ships_only_in_the_next_minor(main, given_up, waits):
    # its release commit deleted the fragments, or nobody wrote `class: minor`
    repo = main([change(290, MANIFEST)], {290: fragment("cluster")})
    (repo.repo / "bootc/upgrade/releases.yaml").write_text(json.dumps({"releases": [
        {"version": "v2.7.6"}], "givenUp": [
            {"version": version, "date": "2027-01-08", "reason": "It loses routes.", "wasLatest": False}
            for version in given_up]}))
    cluster, node = repo.classify("cluster"), repo.classify("node")
    assert cluster["gaveUp"] == node["gaveUp"] == waits and cluster["red"] == node["red"] == []
    assert cluster["mayCut"] is (waits is None)
    assert node["class"] == ("minor" if waits else "node")
    said = repo.watch()
    assert ("waits, no patch is cut from main: %s was given up" % waits
            in said.stdout) is bool(waits)


def test_a_list_of_given_up_releases_that_cannot_be_read_stops_both_tracks(main):
    repo = main([change(290, MANIFEST)], {290: fragment("cluster")})
    (repo.repo / "bootc/upgrade/releases.yaml").write_text("releases: []\ngivenUp: 7\n")
    for track in ("cluster", "node"):
        [reason] = repo.classify(track)["red"]
        assert "could not check" in reason and "`givenUp` is not a list" in reason


@pytest.mark.parametrize("paths", [[MANIFEST], [MANIFEST, HOST]])
def test_an_unclassified_manifest_change_stops_both_tracks(main, paths):
    repo = main([change(290, *paths)])
    for track in ("cluster", "node"):
        doc = repo.classify(track)
        [reason] = doc["red"]
        assert "#290" in reason and doc["included"] == []


def test_a_manifest_change_of_a_later_class_is_for_later(main):
    repo = main([change(290, MANIFEST), change(291, MANIFEST, HOST), change(292, MANIFEST)],
                {290: fragment("node"), 291: fragment("minor"), 292: fragment("cluster")})
    cluster = repo.classify("cluster")
    assert cluster["included"] == [292] and cluster["later"] == [290, 291]
    assert cluster["red"] == [] and cluster["class"] == "cluster"


def test_a_later_class_from_before_a_cluster_patch_is_not_forgotten(main):
    # v2.7.7 shipped #292; no node patch has shipped #290 and #291
    new = [change(293, MANIFEST)]
    repo = main([change(290, MANIFEST), change(291, HOST), change(292, MANIFEST)] + new,
                {290: fragment("node"), 291: fragment("node"), 292: fragment("cluster"),
                 293: fragment("cluster")}, patched=new)
    cluster = repo.classify("cluster")
    assert cluster["since"] == "v2.7.7" and cluster["red"] == []
    assert cluster["included"] == [293] and cluster["later"] == [290, 291]


@pytest.mark.parametrize("paths, red", [([MANIFEST], 1), ([HOST], 0)])
def test_an_unclassified_change_from_before_a_cluster_patch_still_stops_the_next(main, paths, red):
    # nobody said whether v2.7.7 could ship it
    cluster = main([change(290, *paths)], patched=[]).classify("cluster")
    assert len(cluster["red"]) == red and all("#290" in reason for reason in cluster["red"])
    assert cluster["included"] == []


# --- may the cluster track cut (R-11 of k4all#300) ----------------------------
@pytest.mark.parametrize("paths", [[MANIFEST], [MANIFEST, HOST]])
@pytest.mark.parametrize("release_class, ships_with", [
    ("node", "the next node patch"), ("minor", "the next minor")])
def test_a_waiting_manifest_change_of_a_later_class_stops_the_cluster_track(
        main, paths, release_class, ships_with):
    # a cluster patch ships main's whole manifest, so #290 would go out with #292
    repo = main([change(290, *paths), change(292, MANIFEST)],
                {290: fragment(release_class), 292: fragment("cluster")})
    cluster = repo.classify("cluster")
    assert cluster["mayCut"] is False and cluster["red"] == []
    [held] = cluster["waitsFor"]
    assert (held["pullRequest"], held["class"]) == (290, release_class)
    assert "#290" in held["reason"] and "ships with %s" % ships_with in held["reason"]


@pytest.mark.parametrize("release_class", ["node", "minor"])
def test_a_waiting_host_change_does_not_stop_the_cluster_track(main, release_class):
    # story 44 of k4all#230
    repo = main([change(290, HOST), change(292, MANIFEST)],
                {290: fragment(release_class), 292: fragment("cluster")})
    cluster = repo.classify("cluster")
    assert cluster["mayCut"] is True and cluster["waitsFor"] == []
    assert cluster["later"] == [290] and cluster["included"] == [292]


def test_a_change_from_before_the_last_cluster_patch_still_stops_the_next(main):
    # for example its fragment was corrected after v2.7.7 went out
    new = [change(293, MANIFEST)]
    repo = main([change(290, MANIFEST)] + new,
                {290: fragment("node"), 293: fragment("cluster")}, patched=new)
    assert [held["pullRequest"] for held in repo.classify("cluster")["waitsFor"]] == [290]


def test_a_node_patch_that_shipped_the_change_frees_the_cluster_track(main):
    # the facts start at that node patch; the fragment may still be in the tree
    repo = main([change(292, MANIFEST)], {290: fragment("node"), 292: fragment("cluster")})
    cluster = repo.classify("cluster")
    assert cluster["mayCut"] is True and cluster["waitsFor"] == []


def test_an_unclassified_manifest_change_is_red_and_not_waiting(main):
    repo = main([change(290, MANIFEST), change(291, MANIFEST), change(292, MANIFEST)],
                {291: "class: patch\n", 292: fragment("cluster")})
    cluster = repo.classify("cluster")
    assert len(cluster["red"]) == 2
    assert cluster["mayCut"] is False and cluster["waitsFor"] == []


def test_with_nothing_to_ship_nothing_forbids_a_cut(main):
    # a rerun of the release job on a published tag has no change either
    cluster = main([change(290, HOST)], {290: fragment("node")}).classify("cluster")
    assert cluster["mayCut"] is True and cluster["class"] is None


def test_the_watch_says_what_the_cluster_track_waits_for_and_is_not_red(main):
    repo = main([change(290, MANIFEST), change(292, MANIFEST)],
                {290: fragment("node"), 292: fragment("cluster")})
    text = repo.watch().stdout
    [line] = [line for line in text.splitlines() if "waits" in line]
    assert "Cluster track" in line and "#290" in line and "next node patch" in line
    red = json.loads((repo.facts / "watch.json").read_text())["red"]
    assert not any("#290" in reason for reason in red)


def test_one_minor_change_makes_the_release_a_minor(main):
    repo = main([change(290, HOST), change(291, HOST), change(292, MANIFEST)],
                {290: fragment("node"), 291: fragment("minor"), 292: fragment("cluster")})
    node = repo.classify("node")
    assert node["class"] == "minor" and node["included"] == [290, 291, 292]
    assert node["red"] == []


def test_a_change_that_no_release_class_depends_on_is_left_out(main):
    repo = main([change(272, "docs/cloister.md"), change(None, "bootc/upgrade/releases.yaml")])
    node, cluster = repo.classify("node"), repo.classify("cluster")
    assert (node["included"], node["red"], node["class"]) == ([], [], "node")
    assert (cluster["included"], cluster["red"], cluster["class"]) == ([], [], None)


# --- bot bumps ----------------------------------------------------------------
def test_a_bump_of_the_release_bot_ships_without_a_fragment(main):
    repo = main([change(290, MANIFEST, author=BOT)])
    assert repo.classify("cluster")["included"] == [290]
    assert repo.classify("node")["included"] == [290]


def test_another_bot_or_a_host_change_of_the_release_bot_needs_a_fragment(main):
    repo = main([change(290, MANIFEST, author="dependabot[bot]"),
                 change(291, MANIFEST, HOST, author=BOT)])
    for track in ("cluster", "node"):
        assert len(repo.classify(track)["red"]) == 2


def test_the_fragment_of_a_bot_bump_counts(main):
    repo = main([change(290, MANIFEST, author=BOT)], {290: fragment("node")})
    cluster = repo.classify("cluster")
    assert cluster["included"] == [] and cluster["later"] == [290]


@pytest.mark.parametrize("patched", [None, []])
def test_a_bot_bump_whose_fragment_was_deleted_is_not_of_class_cluster(main, patched):
    # Somebody made it `class: node`. The release commit of the node patch
    # deleted that, and the node patch is not Latest yet, or was blocked.
    path = "bootc/upgrade/changes/290.yaml"
    repo = main([change(290, MANIFEST, path, author=BOT), change(295, path, "docs/x.md")],
                patched=patched)
    cluster = repo.classify("cluster")
    assert cluster["mayCut"] is False and cluster["included"] == []
    [reason] = cluster["red"]
    assert "#290" in reason and path in reason and "deleted" in reason


# --- a release that is not the Latest one yet -----------------------------------
# As v2.8.3: a node patch after v2.8.0, while the cluster patch v2.8.2 is Latest. #523 touches
# only the release manifest, #435 nothing that ships, and the bot moved the pins of #468.
MANIFESTS, BOTS, NEITHER = (334, 445, 523), (468,), (435,)
HOSTS = (425, 430, 450, 454, 456, 457, 463, 466, 495, 498, 505, 511, 512)
SHIPPED = sorted(MANIFESTS + BOTS + NEITHER + HOSTS)
RELEASES_FILE = "bootc/upgrade/releases.yaml"
ENTRIES = [{"version": "v2.8.0", "kind": "minor"}, {"version": "v2.8.3", "kind": "patch"}]


def tagged(row, tag, prerelease=True, assets=("upgrade-graph.json",)):
    """``row`` with the tag of a release. prerelease None: its build has not published it."""
    found = {"tag": tag, "prerelease": prerelease, "assets": [] if prerelease is None else list(assets)}
    return dict(row, releases=row.get("releases", []) + [found])


def takes_away(number, *files, also=(RELEASES_FILE,), **fields):
    """The release commit of the files ``files``."""
    return change(number, "docs/release-notes/x.md", *also, *map(carried, files), **fields)


class Candidate:
    """The history up to the release commit, #530, and its tag."""

    def __init__(self, tmp_path):
        self.path = tmp_path
        self.before = [change(n, HOST if n in HOSTS else "docs/x.md" if n in NEITHER else MANIFEST,
                              carried(n), author=BOT if n in BOTS else "gpillon")
                       for n in reversed(SHIPPED)]      # nobody merges in the order of the numbers
        self.release = tagged(takes_away(530, *SHIPPED), "v2.8.3")
        self.after, self.files, self.tags = [], {}, ["v2.8.0", "v2.8.2"]
        self.entries, self.more = [dict(row) for row in ENTRIES], {}

    def main(self):
        rows = self.before + [self.release] + self.after
        repo = Main(self.path, rows, self.files)
        tags = self.tags + [each["tag"] for row in rows for each in row.get("releases", [])]
        repo.write("classify-node.json", {"since": "v2.8.0", "tags": tags, "changes": rows})
        # the Latest one is a cluster patch from the middle of it
        repo.write("classify-cluster.json", {"since": "v2.8.2", "tags": tags, "changes": rows[4:]})
        repo.write("classify-pre-reboot.json", {"since": "v2.8.0", "changed": False, "changes": []})
        (repo.repo / RELEASES_FILE).write_text(json.dumps(dict({"releases": self.entries}, **self.more)))
        return repo

    def classify(self):
        repo = self.main()
        return repo.classify("cluster"), repo.classify("node")

    def nothing_is_known(self):
        cluster, node = self.classify()
        assert cluster["onItsWay"] == node["onItsWay"] == {}
        assert cluster["mayCut"] is False
        assert len(node["red"]) == len(SHIPPED) - len(NEITHER)
        assert len(cluster["red"]) == len(MANIFESTS + BOTS)
        return cluster, node


@pytest.fixture
def candidate(tmp_path):
    return Candidate(tmp_path)


@pytest.mark.parametrize("has_its_tag", [True, False])
def test_what_a_release_ships_asks_for_no_fragment_before_it_is_latest(candidate, has_its_tag):
    if not has_its_tag:
        candidate.release = takes_away(530, *SHIPPED)       # merged a minute ago
    repo = candidate.main()
    cluster, node = repo.classify("cluster"), repo.classify("node")
    assert cluster["red"] == node["red"] == []
    assert node["onItsWay"] == {"v2.8.3": SHIPPED} and len(SHIPPED) == 18
    assert (node["class"], node["included"]) == ("node", [])
    # the cluster track looks at the release manifest only, as always
    assert cluster["onItsWay"] == {"v2.8.3": sorted(MANIFESTS + BOTS)}
    assert (cluster["class"], cluster["included"], cluster["waitsFor"]) == (None, [], [])
    assert cluster["later"] == sorted(HOSTS)
    text = repo.watch().stdout.split("## What main would ship\n")[1].split("\n## ")[0]
    assert "RED" not in text
    assert "Cluster track, in v2.8.3, which is not the Latest release yet: #334, #445, " \
        "#468, #523\n" in text


def test_no_cluster_patch_is_cut_from_main_while_that_release_waits(candidate):
    # A cluster patch ships main's whole manifest, on the image of the release before: the
    # build of its tag goes by this exit code.
    candidate.after = [change(540, MANIFEST, author=BOT)]
    repo = candidate.main()
    cluster = repo.classify("cluster")      # it looks at the exit code too
    assert (cluster["class"], cluster["included"], cluster["red"]) == ("cluster", [540], [])
    assert cluster["mayCut"] is False
    said = run("classify", "--track", "cluster", "--today", "2027-01-01", "--facts", repo.facts,
               "--repo", repo.repo)
    assert said.returncode == 3
    assert "no cluster patch may be cut: v2.8.3 is not the Latest release yet" in said.stderr
    assert "#334, #445, #468, #523" in said.stderr


def test_once_it_is_latest_the_cluster_track_goes_on(main):
    repo = main([change(540, MANIFEST, author=BOT)])
    cluster = repo.classify("cluster")
    assert cluster["mayCut"] is True and cluster["onItsWay"] == {} and cluster["included"] == [540]


@pytest.mark.parametrize("published", [None, True])
def test_a_tag_whose_build_still_runs_counts(candidate, published):
    candidate.release = tagged(takes_away(530, *SHIPPED), "v2.8.3", published)
    assert candidate.classify()[1]["onItsWay"] == {"v2.8.3": SHIPPED}


def test_the_tag_on_a_later_commit_after_a_failed_build(candidate):
    # as v2.8.0: the release commit took the files away, and a repair got the tag
    candidate.release = takes_away(530, *SHIPPED)
    candidate.after = [change(531, "docs/x.md"), tagged(change(532, "docs/y.md"), "v2.8.3")]
    assert candidate.classify()[1]["onItsWay"] == {"v2.8.3": SHIPPED}


def test_the_tag_on_the_last_commit_of_a_rebased_release_pull_request(candidate):
    candidate.release = takes_away(530, *SHIPPED)
    candidate.after = [tagged(change(530, "docs/y.md"), "v2.8.3")]
    assert candidate.classify()[1]["onItsWay"] == {"v2.8.3": SHIPPED}


def test_each_of_two_releases_has_its_own_changes(candidate):
    # not allowed (candidates.py), and nothing here goes wrong for it
    candidate.entries.append({"version": "v2.8.4", "kind": "patch"})
    candidate.after = [change(540, HOST, carried(540)), takes_away(541, 540)]
    assert candidate.classify()[1]["onItsWay"] == {"v2.8.3": SHIPPED, "v2.8.4": [540]}


def test_a_minor_counts_too(candidate):
    candidate.release = tagged(takes_away(530, *SHIPPED), "v2.9.0")
    candidate.entries[1] = {"version": "v2.9.0", "kind": "minor"}
    cluster, node = candidate.classify()
    assert node["onItsWay"] == {"v2.9.0": SHIPPED} and cluster["mayCut"] is False


@pytest.mark.parametrize("where", ["before the release commit", "between it and the tag", "after the tag"])
@pytest.mark.parametrize("path", [HOST, MANIFEST])
def test_a_change_that_never_had_a_fragment_stays_red(candidate, where, path):
    new = change(529, path)
    if where == "before the release commit":
        candidate.before.append(new)
    elif where == "after the tag":
        candidate.after = [new]
    else:
        candidate.release = takes_away(530, *SHIPPED)
        candidate.after = [new, tagged(change(532, "docs/y.md"), "v2.8.3")]
    cluster, node = candidate.classify()
    assert node["onItsWay"] == {"v2.8.3": SHIPPED}
    for doc in (node, cluster) if path == MANIFEST else (node,):
        [reason] = doc["red"]
        assert "#529 has no change fragment" in reason


def test_a_change_after_the_tag_whose_file_somebody_deletes_is_red(candidate):
    # no release took it away, and none ships it
    candidate.after = [change(540, MANIFEST, carried(540)), takes_away(541, 540)]
    cluster, node = candidate.classify()
    for doc in (cluster, node):
        [reason] = doc["red"]
        assert "#540" in reason
    assert node["onItsWay"] == {"v2.8.3": SHIPPED}


@pytest.mark.parametrize("before", [True, False])
def test_a_fragment_that_another_pull_request_deleted_is_red(candidate, before):
    # before the tag one that is no release commit, and after it one that no release ships
    if before:
        candidate.before.append(takes_away(529, 334, also=()))
    else:
        candidate.after = [takes_away(541, 334)]
    candidate.release = tagged(takes_away(530, *SHIPPED[1:]), "v2.8.3")
    cluster, node = candidate.classify()
    for doc in (cluster, node):
        [reason] = doc["red"]
        assert "#334" in reason
    assert node["onItsWay"] == {"v2.8.3": SHIPPED[1:]}


def test_a_fragment_that_somebody_corrected_before_the_release_changes_nothing(candidate):
    candidate.before.append(change(529, carried(334)))
    assert candidate.classify()[1]["onItsWay"] == {"v2.8.3": SHIPPED}


def test_a_fragment_that_is_back_counts(candidate):
    candidate.after = [change(540, carried(334))]
    candidate.files = {334: fragment("node")}
    cluster, node = candidate.classify()
    assert node["included"] == [334] and node["onItsWay"] == {"v2.8.3": SHIPPED[1:]}
    assert [held["pullRequest"] for held in cluster["waitsFor"]] == [334]


def test_a_fragment_that_came_back_with_the_block_of_its_release_counts(candidate):
    # the same pull request changes releases.yaml, and it deletes nothing
    candidate.entries[1].update(blocked=True)
    candidate.entries.append({"version": "v2.8.4", "kind": "patch"})
    candidate.after = [change(540, RELEASES_FILE, carried(334)), tagged(change(541, "docs/x.md"), "v2.8.4")]
    candidate.files = {334: fragment("node")}
    node = candidate.classify()[1]
    assert node["included"] == [334] and 334 not in node["onItsWay"].get("v2.8.4", [])


# --- a tag that ships nothing to anybody ---
def test_a_tag_that_is_not_on_main_ships_nothing(candidate):
    # nobody knows from main what is in it, or what became of it
    candidate.release = takes_away(530, *SHIPPED)
    candidate.tags.append("v2.8.3")
    candidate.nothing_is_known()


def test_without_the_tags_nothing_is_known(candidate):
    candidate.release = takes_away(530, *SHIPPED)
    repo = candidate.main()
    for track in ("cluster", "node"):
        path = os.path.join(repo.facts, "classify-%s.json" % track)
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
        del doc["tags"]
        repo.write("classify-%s.json" % track, doc)
        [reason] = repo.classify(track)["red"]
        assert "could not check" in reason and "which release is on its way" in reason


@pytest.mark.parametrize("tag, listed", [
    ("v2.8.3-rc.1", []), ("v2.8.3-rc.1", ["v2.8.3-rc.1"]), ("headlamp-plugin-v0.7.3", []),
    ("v2.8.3", []), ("v2.8.3", ["v2.7.9"])])
def test_a_rehearsal_or_another_tag_ships_nothing(candidate, tag, listed):
    candidate.release = tagged(takes_away(530, *SHIPPED), tag)
    candidate.entries[1:] = [{"version": version, "kind": "patch"} for version in listed]
    candidate.nothing_is_known()


def test_a_cluster_patch_ships_no_change_of_a_node_patch(candidate):
    candidate.entries.pop()
    candidate.more = {"clusterPatches": [{"version": "v2.8.3", "imageRelease": "v2.8.0"}]}
    candidate.nothing_is_known()


@pytest.mark.parametrize("why", ["blocked", "taken over", "given up"])
def test_a_release_that_never_becomes_latest_ships_nothing(candidate, why):
    if why == "given up":
        candidate.entries.pop()
        candidate.more = {"givenUp": [{"version": "v2.8.3", "date": "2027-01-08", "wasLatest": False,
                                       "reason": "It loses routes."}]}
    else:
        candidate.entries[1].update({"blocked": True}, **{"takenOverBy": "v2.8.4"} if "over" in why else {})
    _, node = candidate.nothing_is_known()
    assert "#334 has no change fragment" in node["red"][-1]


@pytest.mark.parametrize("prerelease, assets", [
    (True, ["upgrade-graph.json", "promotion.json"]), (True, ["promotion-20270107T073709Z.json"]),
    (False, ["upgrade-graph.json"])])
def test_a_release_that_was_taken_back_ships_nothing(candidate, prerelease, assets):
    # The block is not on main yet. The next release ships these changes once more.
    candidate.release = tagged(takes_away(530, *SHIPPED), "v2.8.3", prerelease, assets)
    candidate.nothing_is_known()


def test_what_was_taken_over_is_in_the_release_that_took_it(candidate):
    candidate.entries[1].update(blocked=True, takenOverBy="v2.8.4")
    candidate.entries.append({"version": "v2.8.4", "kind": "patch"})
    candidate.after = [change(540, HOST, carried(540)), tagged(takes_away(541, 540), "v2.8.4")]
    cluster, node = candidate.classify()
    assert cluster["red"] == node["red"] == []
    assert node["onItsWay"] == {"v2.8.4": SHIPPED + [540]}


def test_without_the_list_of_releases_nothing_is_known(candidate):
    repo = candidate.main()
    for text in ("releases: 7\n", "releases: []\ngivenUp: 7\n"):
        (repo.repo / RELEASES_FILE).write_text(text)
        for track in ("cluster", "node"):
            [reason] = repo.classify(track)["red"]
            assert "could not check" in reason and "releases.yaml" in reason


# --- an integration branch: pull requests that came inside another one ---------
@pytest.mark.parametrize("inner", ["node", "minor"])
@pytest.mark.parametrize("patched", [None, []])
def test_a_later_class_inside_a_cluster_pull_request_is_red(main, inner, patched):
    # as release-v2.7.3: #290 was merged into the branch of #295, and only
    # #295 into main, so GitHub names #295 alone
    repo = main([change(295, MANIFEST, carried(290), carried(295))],
                {290: fragment(inner), 295: fragment("cluster")}, patched=patched)
    for track in ("cluster", "node"):
        doc = repo.classify(track)
        [reason] = doc["red"]
        assert "#295" in reason and "#290" in reason and "`class: %s`" % inner in reason
        assert doc["included"] == []


def test_a_fragment_inside_that_is_not_valid_is_red(main):
    repo = main([change(295, MANIFEST, carried(290))],
                {290: "class: patch\n", 295: fragment("cluster")})
    [reason] = repo.classify("cluster")["red"]
    assert "#295" in reason and carried(290) in reason


def test_a_bot_bump_with_a_later_class_inside_is_red(main):
    repo = main([change(295, MANIFEST, carried(290), author=BOT)], {290: fragment("node")})
    [reason] = repo.classify("cluster")["red"]
    assert "#290" in reason


def test_cluster_pull_requests_inside_a_cluster_one_ship(main):
    repo = main([change(295, MANIFEST, carried(290), carried(291), carried(295))],
                {290: fragment("cluster"), 291: fragment("cluster"), 295: fragment("cluster")})
    cluster = repo.classify("cluster")
    assert cluster["red"] == [] and cluster["included"] == [295]


def test_a_commit_that_deletes_fragments_carries_none(main):
    repo = main([change(295, MANIFEST, carried(280), carried(281))], {295: fragment("cluster")})
    cluster = repo.classify("cluster")
    assert cluster["red"] == [] and cluster["included"] == [295]


def test_a_fragment_inside_that_was_deleted_later_is_red(main):
    # The release commit #299 of a node patch deleted both. The node patch was
    # blocked, and only the fragment that the red message named came back (#300).
    repo = main([change(295, MANIFEST, carried(290), carried(295)),
                 change(299, HOST, carried(290), carried(295), carried(299)),
                 change(300, carried(295))],
                {295: fragment("cluster"), 299: fragment("node")})
    cluster = repo.classify("cluster")
    [reason] = cluster["red"]
    assert "#295" in reason and carried(290) in reason and "deleted" in reason


@pytest.mark.parametrize("paths", [[MANIFEST], [HOST]])
def test_a_deleted_fragment_inside_a_node_pull_request_is_red(main, paths):
    # it may have said `class: minor`, and a minor may not go out as a node patch
    repo = main([change(295, *paths, carried(290), carried(295)),
                 change(299, HOST, carried(290), carried(295), carried(299)),
                 change(300, carried(295))],
                {295: fragment("node"), 299: fragment("node")})
    [reason] = repo.classify("node")["red"]
    assert "#295" in reason and carried(290) in reason and "deleted" in reason


def test_a_deleted_fragment_inside_a_minor_one_changes_nothing(main):
    repo = main([change(295, HOST, carried(290), carried(295)), change(300, carried(290))],
                {295: fragment("minor")})
    node = repo.classify("node")
    assert node["red"] == [] and node["class"] == "minor"


def test_a_fragment_of_a_listed_change_speaks_for_that_change_only(main):
    # #295 corrected the fragment of #290, which came to main by itself
    repo = main([change(290, MANIFEST), change(295, MANIFEST, carried(290), carried(295))],
                {290: fragment("node"), 295: fragment("cluster")})
    cluster = repo.classify("cluster")
    assert cluster["red"] == [] and cluster["included"] == [295]
    assert [held["pullRequest"] for held in cluster["waitsFor"]] == [290]


@pytest.mark.parametrize("inner, outer, code", [
    ("cluster", "cluster", 0),      # the change of #290 was reverted, or it was no `node`
    ("node", "node", 3),            # it was one: the whole of #295 waits
])
def test_a_later_pull_request_that_corrects_a_fragment_is_the_way_out(main, inner, outer, code):
    repo = main([change(295, MANIFEST, carried(290), carried(295)),
                 change(296, carried(290), carried(295))],
                {290: fragment(inner), 295: fragment(outer)})
    cluster = repo.classify("cluster")      # which checks the exit code against the fields
    assert cluster["red"] == [] and cluster["mayCut"] == (code == 0)
    assert bool(cluster["waitsFor"]) == (code == 3)


def test_a_reverted_change_stops_waiting_once_its_fragment_is_corrected(main):
    # #296 took the change of #290 back and made its fragment `class: cluster`
    repo = main([change(290, MANIFEST), change(296, MANIFEST, carried(290), carried(296))],
                {290: fragment("cluster"), 296: fragment("cluster")})
    cluster = repo.classify("cluster")
    assert cluster["mayCut"] is True and cluster["included"] == [290, 296]


@pytest.mark.parametrize("outer, inner, highest", [
    ("node", ["minor"], "minor"),
    ("node", ["cluster", "minor", "node"], "minor"),
    ("minor", ["node"], "minor"),
    ("node", ["cluster"], "node"),
    ("node", ["node"], "node"),
])
@pytest.mark.parametrize("paths", [[MANIFEST], [MANIFEST, HOST], [HOST]])
def test_the_latest_class_among_a_pull_request_and_those_inside_wins(
        main, outer, inner, highest, paths):
    numbers = range(290, 290 + len(inner))
    repo = main([change(299, *paths, *map(carried, numbers), carried(299))],
                {299: fragment(outer), **dict(zip(numbers, map(fragment, inner)))})
    node = repo.classify("node")
    assert (node["class"], node["included"], node["red"]) == (highest, [299], [])
    [section] = json.loads((repo.facts / "verdict.json").read_text())["sections"]
    assert "class `%s`" % highest in section["lines"][0]
    minor = "Node track: this is a minor release and no node patch"
    assert any(minor in line for line in section["lines"]) == (highest == "minor")
    assert (minor in repo.watch().stdout) == (highest == "minor")

    cluster = repo.classify("cluster")
    assert cluster["red"] == [] and cluster["later"] == [299]
    assert [(held["pullRequest"], held["class"]) for held in cluster["waitsFor"]] == (
        [(299, highest)] if MANIFEST in paths else [])
    for held in cluster["waitsFor"]:
        assert "ships with the next %s" % {"node": "node patch"}.get(highest, highest) \
            in held["reason"]
        # whoever opens the fragment of #299 reads another class there
        [source] = [n for n, one in zip(numbers, inner) if one == highest != outer] or [None]
        assert ("#%s" % source in held["reason"]) == (source is not None)


def test_a_cluster_pull_request_with_a_later_one_inside_names_the_later_class(main):
    repo = main([change(295, MANIFEST, carried(290), carried(295))],
                {290: fragment("minor"), 295: fragment("cluster")})
    cluster = repo.classify("cluster")      # red wins: the fragment of #295 is wrong
    assert len(cluster["red"]) == 1 and cluster["later"] == [295]
    assert [held["class"] for held in cluster["waitsFor"]] == ["minor"]


FOR_PEOPLE = 'summary: "A line for people."\nhideUntilRelease: true\n'


@pytest.mark.parametrize("outer, inner", [("cluster", "cluster"), ("node", "cluster"), ("cluster", "minor")])
def test_a_line_for_people_changes_no_class(tmp_path, outer, inner):
    changes = [change(295, MANIFEST, carried(290), carried(295)), change(299, HOST, carried(299))]
    texts = {290: fragment(inner), 295: fragment(outer), 299: fragment("node", True)}
    found = []
    for name, more in (("without", ""), ("with", FOR_PEOPLE)):
        (tmp_path / name).mkdir()
        repo = Main(tmp_path / name, changes, {number: text + more for number, text in texts.items()})
        found.append([repo.classify(track) for track in ("cluster", "node")])
    assert found[0] == found[1]


@pytest.mark.parametrize("outer", ["cluster", "node", "minor"])
@pytest.mark.parametrize("text, why", [
    ("class: patch\n", "must have the keys"),
    # no pull request can be both: a cluster patch ships no upgrade tool
    (fragment("cluster", True), "contradicts itself"),
])
def test_a_wrong_fragment_inside_is_red_whatever_the_outer_one_says(main, outer, text, why):
    repo = main([change(295, MANIFEST, carried(290), carried(295))],
                {290: text, 295: fragment(outer)})
    for track in ("cluster", "node"):
        doc = repo.classify(track)
        [reason] = doc["red"]
        assert "#295" in reason and carried(290) in reason and why in reason
        assert doc["included"] == []


@pytest.mark.parametrize("outer", ["node", "minor"])
def test_a_release_commit_that_deletes_fragments_keeps_its_own_class(main, outer):
    repo = main([change(299, HOST, carried(290), carried(291), carried(299))],
                {299: fragment(outer)})
    node = repo.classify("node")
    assert (node["class"], node["included"], node["red"]) == (outer, [299], [])


# --- fragments that say the wrong thing ---------------------------------------
@pytest.mark.parametrize("paths, text, cluster_red", [
    ([HOST], fragment("cluster"), 0),               # a host change never blocks it
    ([HOST, MANIFEST], fragment("cluster"), 1),
    ([MANIFEST], fragment("cluster", True), 1),
    ([MANIFEST], "class: patch\n", 1),
    ([HOST], "class: patch\n", 0),
])
def test_a_wrong_fragment_is_red_and_names_the_pull_request(main, paths, text, cluster_red):
    repo = main([change(290, *paths)], {290: text})
    [reason] = repo.classify("node")["red"]
    assert "#290" in reason
    cluster = repo.classify("cluster")
    assert len(cluster["red"]) == cluster_red and cluster["included"] == []


def test_a_waiting_change_with_a_wrong_fragment_is_red_too(main):
    # 3 says that nobody has to repair anything
    cluster = main([change(290, MANIFEST)], {290: fragment("node", True)}).classify("cluster")
    [reason] = cluster["red"]
    assert "#290" in reason and "preReboot" in reason
    assert [held["pullRequest"] for held in cluster["waitsFor"]] == [290]


def test_a_direct_commit_to_the_host_is_red_and_named(main):
    repo = main([change(None, HOST, commit="abcdef1234" + "0" * 30)])
    [reason] = repo.classify("node")["red"]
    assert "abcdef1" in reason
    assert repo.classify("cluster")["red"] == []


def test_a_pull_request_merged_as_several_commits_is_one_change(main):
    # rebased: apart, the first commit would contradict `preReboot: true`
    repo = main([change(290, MANIFEST), change(290, TOOL)], {290: fragment("node", True)})
    node = repo.classify("node")
    assert node["included"] == [290] and node["red"] == []


# --- the work before the reboot -----------------------------------------------
def test_a_change_before_the_reboot_needs_a_new_min_from_after_the_node_patch(main):
    repo = main([change(290, TOOL)], {290: fragment("node")},
                detector=["Upgrader.drain changed"])
    node = repo.classify("node")
    # the detector wins over a fragment that says false, and it is no failure
    assert node["preReboot"] is True and node["red"] == []
    assert node["preRebootWhy"] == ["Upgrader.drain changed"]
    # ADR-0012: the entries after this node patch name it, not its own
    text = repo.watch().stdout
    assert "this node patch keeps its `minFrom`" in text
    assert "every release after it needs a `minFrom` that names it or a newer one" in text
    # a cluster patch ships no tool
    assert repo.classify("cluster")["preReboot"] is False


def test_a_fragment_alone_can_say_that_the_work_before_the_reboot_changed(main):
    node = main([change(290, TOOL)], {290: fragment("node", True)}).classify("node")
    assert node["preReboot"] is True and "#290" in node["preRebootWhy"][0]


def test_without_such_a_change_min_from_stays(main):
    repo = main([change(290, HOST)], {290: fragment("node")})
    assert repo.classify("node")["preReboot"] is False
    assert "every release after it" not in repo.watch().stdout


# --- facts that are missing or wrong ------------------------------------------
@pytest.mark.parametrize("name, tracks", [
    ("classify-cluster.json", ["cluster"]),
    # the cluster track reads there what still waits for a node patch
    ("classify-node.json", ["cluster", "node"]),
    ("classify-pre-reboot.json", ["node"]),
])
@pytest.mark.parametrize("doc", [None, [], {}, {"since": "v2.7.6"},
                                 {"since": "v2.7.6", "changes": [{}], "changed": "no"}])
def test_a_fact_that_cannot_be_read_is_red_never_nothing_to_ship(main, name, tracks, doc):
    repo = main([])
    if doc is None:
        (repo.facts / name).unlink()
    else:
        repo.write(name, doc)
    for track in ("cluster", "node"):
        result = repo.classify(track)
        assert bool(result["red"]) == (track in tracks)
        assert all("could not check" in reason for reason in result["red"])
    if name == "classify-pre-reboot.json":
        assert repo.classify("node")["preReboot"] is None


def test_a_detector_run_since_another_release_does_not_count(main):
    repo = main([])
    repo.write("classify-pre-reboot.json", {"since": "v2.7.5", "changed": False, "changes": []})
    [reason] = repo.classify("node")["red"]
    assert "could not check" in reason and "v2.7.5" in reason


# --- the watch ----------------------------------------------------------------
def test_the_watch_shows_both_tracks_and_does_not_turn_red_for_them(main):
    repo = main([change(290, MANIFEST), change(291, HOST), change(292, HOST),
                 change(293, MANIFEST)],
                {290: fragment("cluster"), 291: fragment("node", True)})
    text = repo.watch().stdout.split("## What main would ship\n")[1].split("\n## ")[0]
    assert "**Cluster track**, since v2.7.6: class `cluster`, `preReboot: false`" in text
    assert "**Node track**, since v2.7.6: class `node`, `preReboot: true`" in text
    assert "Cluster track, included: #290\n" in text
    assert "Node track, included: #290, #291\n" in text
    assert "Cluster track, **RED**: #293" in text
    assert "Node track, **RED**: #292" in text
    red = json.loads((repo.facts / "watch.json").read_text())["red"]
    assert not any("#29" in reason for reason in red)


def test_the_day_is_an_argument_as_in_the_other_commands(tmp_path):
    proc = run("classify", "--track", "node", "--facts", tmp_path)
    assert proc.returncode == 2 and "--today" in proc.stderr


def test_the_watch_shows_what_it_could_not_check_and_is_not_red_for_it(tmp_path):
    run("watch", "--today", "2026-12-22", "--facts", tmp_path, "--repo", tmp_path,
        "--verdict", tmp_path / "watch.json")
    [section] = [section for section in
                 json.loads((tmp_path / "watch.json").read_text())["sections"]
                 if section["title"] == "What main would ship"]
    assert section["red"] == []
    assert sum("could not check" in line for line in section["lines"]) >= 2


# --- since which release ------------------------------------------------------
RELEASES = """
releases:
  - {version: v2.8.0, kind: minor}
  - {version: v2.8.1, kind: patch}
  - {version: v2.8.9, kind: patch}
  - {version: v2.8.10, kind: patch}
  - {version: v2.8.12, kind: patch, blocked: true}
  - {version: v2.8.15, kind: patch}
clusterPatches:
  - {version: v2.8.11, imageRelease: v2.8.10}
  - {version: v2.8.13, imageRelease: v2.8.10}
"""


@pytest.mark.parametrize("latest, node", [
    ("v2.8.10", "v2.8.10"),
    ("v2.8.11", "v2.8.10"),     # a cluster patch is no entry of `releases`
    ("v2.8.13", "v2.8.10"),     # a blocked node patch was never taken
    ("v2.8.15", "v2.8.15"),
])
def test_each_track_starts_at_its_own_last_release(tmp_path, latest, node):
    path = tmp_path / "bootc" / "upgrade" / "releases.yaml"
    path.parent.mkdir(parents=True)
    path.write_text(RELEASES)
    proc = run("classify-since", "--latest", latest, "--repo", tmp_path)
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout) == {"cluster": latest, "node": node}


@pytest.mark.parametrize("latest", ["", "headlamp-plugin-v0.5.0", "v2.8.1-rc.1", "v2.7.9"])
def test_a_latest_release_that_makes_no_sense_is_an_error(tmp_path, latest):
    path = tmp_path / "bootc" / "upgrade" / "releases.yaml"
    path.parent.mkdir(parents=True)
    path.write_text(RELEASES)
    proc = run("classify-since", "--latest", latest, "--repo", tmp_path)
    assert proc.returncode == 1 and proc.stdout == ""


# --- which tags are releases --------------------------------------------------
@pytest.mark.parametrize("tag", [
    "v2.8.9", "v2.8.10", "v2.10.0", "v2.8.0-rc1", "v2.8.0-rc.1", "2.8.10", "v2.8", "v2.8.10.1",
    "headlamp-plugin-v0.5.0", "v2.8.10+x", " v2.8.10", ""])
def test_the_planner_and_the_release_workflow_agree_on_what_a_release_is(tool, tag):
    proc = run("latest", "--tag", tag)
    release = release_checks.is_latest(tag, [], tool.parse_version)
    assert (proc.returncode, proc.stdout) == ((0, tag + "\n") if release else (1, ""))
    assert release or repr(tag) in proc.stderr


def test_releases_are_in_the_order_of_the_upgrade_tool(tmp_path, tool):
    versions = ["v2.10.0", "v2.9.9", "v2.8.10", "v2.8.9"]
    path = tmp_path / "bootc" / "upgrade" / "releases.yaml"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"releases": [{"version": v} for v in versions]}))
    proc = run("classify-since", "--latest", "v2.11.0", "--repo", tmp_path)
    assert json.loads(proc.stdout)["node"] == max(versions, key=tool.parse_version)
