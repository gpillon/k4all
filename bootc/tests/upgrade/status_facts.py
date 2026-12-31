"""Facts for the tests of the status page: a small repository, and what
status-facts.sh would have fetched. By default everything is well.

    python3 status_facts.py DIR     writes the page of each scenario to DIR
"""

import argparse
import contextlib
import io
import json
import os
import pathlib
import re
import shutil
import sys

import yaml

import planner      # finds release_planner
from release_planner import ai_texts, site
from release_planner.commands import status_page
from release_planner.status_texts import EN

# The links of a status page to the rest of the site.
AROUND = {"../", "../docs/latest/", "../releases/", "../docs/", "../status.json"}

assert planner.UPGRADE in sys.path
NOW = "2026-12-25T17:00:00Z"        # a Friday
WEB = "https://github.com/gpillon/k4all"
OLD = "2026-10-01"
MANIFEST = "bootc/overlay/usr/local/share/k4all-release.yaml"
HOLDS = "bootc/upgrade/holds.yaml"
INTERNAL_REASON = "a note among colleagues: look again when #213 is in"
RELEASES = "bootc/upgrade/releases.yaml"

POLICY = {
    "cilium": {"source": "oci:quay.io/cilium/charts/cilium", "releases": "github:cilium/cilium",
               "lab": True, "pins": ["cilium.version"]},
    "topolvm": {"source": "helm:https://topolvm.github.io/topolvm#topolvm",
                "releases": "github:topolvm/topolvm", "tagPrefix": "topolvm-chart-",
                "line": "chart", "pins": ["topolvm.version"]},
    "traefik": {"source": "helm:https://traefik.github.io/charts#traefik",
                "releases": "github:traefik/traefik-helm-chart", "line": "chart",
                "pins": ["traefik.version"]},
    "cert-manager": {"source": "github:cert-manager/cert-manager",
                     "pins": ["cert-manager.version"]},
    "metrics-server": {"source": "github:kubernetes-sigs/metrics-server",
                       "pins": ["metrics-server.version"]},
    "kube-vip": {"source": "github:kube-vip/kube-vip", "line": "none",
                 "pins": ["kube-vip.version"]},
    "ceph": {"source": "oci:quay.io/ceph/ceph", "lab": True, "pins": ["ceph.version"],
             "notes": "https://docs.ceph.com/en/latest/releases/"},
    "k4all-operator": {"source": "github:gpillon/k4all-operator", "pins": ["k4all-operator.version"],
                       "byHand": "a release in releases.yaml that names the new operator"},
    "kubernetes": {"source": "github:kubernetes/kubernetes", "pins": ["ARG KUBERNETES_VERSION"]},
}
PINS = {"cilium": "1.20.5", "topolvm": "17.3.1", "traefik": "42.4.3", "cert-manager": "v1.21.3",
        "metrics-server": "v0.9.1", "kube-vip": "v1.3.1", "ceph": "v20.2.5",
        "k4all-operator": "v0.8.0", "kubernetes": "1.36.8"}
APPS = {"topolvm": "0.42.1", "traefik": "v3.7.1"}
CRONS = {"release-watch": "43 5 * * 0", "cluster-track": "17 6 * * 1",
         "vm-test-weekly": "17 3 * * 0", "lab": None, "build": "0 3 * * *"}
CHECKS = ("lint-and-test", "chart-pins", "coupled-pins", "kind-e2e")
VM_JOBS = ("test / lint-and-test", "vm-test / fresh", "vm-test / hop from v2.7.8", "release")


def when(day):
    return day if "T" in day else day + "T06:00:00Z"


def a_run(day, conclusion="success", event="schedule", number=1001):
    return {"id": number, "created_at": when(day), "event": event, "conclusion": conclusion,
            "status": "completed" if conclusion else "in_progress"}


def a_lab_run(day, conclusion="success", version="v2.8.1", scenario="sync", fault=None,
              graph=False, number=1777, reached=True, cni="calico"):
    """A run of the lab whose name says what it tested. reached: whether a lab
    took it; None: not known."""
    run = dict(a_run(day, conclusion, "workflow_dispatch", number), test={
        "scenario": scenario, "version": version, "fault": fault, "graph": graph, "cni": cni})
    return run if reached is None else dict(run, reached=reached)


def a_red_build(day="2026-12-25T10:00:00Z", *jobs, number=1555, event="push"):
    """A build of main that failed, with the jobs that did."""
    return dict(a_run(day, "failure", event, number),
                jobs=list(jobs or ("test / tests 1", "test / lint-and-test")))


def an_issue(track, *reasons, number=289, bot=True):
    """The issue of a red track, as release-planner.py issue writes it."""
    body = ("<!-- k4all-track: %s -->\nThe %s of the release automation is red and needs a human:"
            "\n\n%s\nLast red run: %s/actions/runs/1001\n\nThe next red run updates this issue, "
            "and the next green run closes it.\n"
            % (track, track, "".join("- %s\n" % reason for reason in reasons), WEB))
    return {"number": number, "title": "Release automation: the %s is red" % track, "body": body,
            "bot": bot}


def write_pins(root, pins, more=()):
    components = {name: {"version": version} for name, version in pins.items()
                  if name != "kubernetes"}
    write(root / MANIFEST, yaml.safe_dump({"spec": {"components": components}}))
    write(root / "bootc/Containerfile", "\n".join(
        ["ARG KUBERNETES_VERSION=" + pins["kubernetes"], *more, ""]))


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


class Status:
    """What a test may change before make()."""

    def __init__(self, path):
        self.path, self.repo, self.facts = path, path / "repo", path / "facts"
        self.now = NOW
        self.policy, self.pins, self.holds = json.loads(json.dumps(POLICY)), dict(PINS), []
        self.crons = dict(CRONS)
        self.sources = {}
        for name, version in PINS.items():
            self.upstream(name, version, OLD, APPS.get(name))
        self.runs = {"watch": [a_run("2026-12-20")], "cluster": [a_run("2026-12-21")],
                     "vm-weekly": [a_run("2026-12-20")], "build": [a_run("2026-12-25", event="push")],
                     "lab": [a_run("2026-12-22", event="workflow_dispatch")]}
        self.since = {}
        self.off, self.node_track = [], "report-only"
        self.only_on_a_branch = []      # GitHub lists these workflows too
        self.issues, self.pulls = [], []
        self.graph = {"releases": [{"version": "v2.7.7", "kind": "patch"},
                                   {"version": "v2.7.8", "kind": "patch"},
                                   {"version": "v2.8.0", "kind": "minor"}]}
        self.tags = ["v2.7.7", "v2.7.8", "v2.8.0"]
        self.releases = [self.a_release("v2.8.0", "2026-12-24", latest=True),
                         self.a_release("v2.7.8", "2026-12-24"),
                         self.a_release("v2.7.7", "2026-12-23")]
        # each was tested with an upgrade from the one before
        self.builds = {tag: self.a_build(jobs=[
            job.replace("v2.7.8", {"v2.7.8": "v2.7.7", "v2.7.7": "v2.7.6"}.get(tag, "v2.7.8"))
            for job in VM_JOBS]) for tag in self.tags}
        self.tag_pins = {"v2.7.7": dict(PINS, kubernetes="1.36.7", topolvm="17.3.0"),
                         "v2.7.8": dict(PINS, topolvm="17.3.0"), "v2.8.0": dict(PINS)}
        self.cluster_waits = {"day": "2026-12-14", "action": "nothing", "waits": []}
        self.advisories = {"run": 900, "day": "2026-12-20", "lines": [
            "the kernel 7.0.4 (v2.8.0): nothing in the known exploited vulnerabilities",
            "Kubernetes 1.36.8 (v2.8.0): nothing in the Kubernetes CVE feed"]}
        self.candidate = self.promotion = self.choices = self.ai = None
        self.unread = {}        # what the last page could not read, and since when
        self.bot_merges = False
        self.dockerfile = []    # more lines of it
        self.merged = []        # [(day, pins)]: how main changed since Latest, newest first
        self.missing = []       # facts that could not be fetched
        # {number: (class, title)} of the change fragments on main, and {tag: the numbers that
        # its tree has}. title: None when GitHub did not give it. lines: {number: more lines of it}
        self.changes, self.tag_changes, self.lines = {}, {}, {}
        # what history-read.sh fetched: whether the branch is there, its files, the tags
        self.branch, self.events, self.commits = None, {}, {}

    # --- what a test says about the world --------------------------------------
    def a_patch(self, version="v2.8.1"):
        """A cluster patch on its way: its tag, and its entry of releases.yaml."""
        self.tags.append(version)
        self.tag_pins[version] = dict(self.pins)
        self.graph["clusterPatches"] = [{"version": version, "imageRelease": "v2.8.0",
                                         "notes": "x"}]

    def merge(self, day, **pins):
        """A pull request that moves these pins (_ for -) is on main since ``day``."""
        for name, version in pins.items():
            name = name.replace("_", "-")
            self.pins[name] = version
            if version.removeprefix("v") not in json.dumps(self.sources[POLICY[name]["source"]]):
                self.upstream(name, version, OLD, APPS.get(name))
        self.merged.insert(0, (day, dict(self.pins)))

    def change(self, number, release_class="node", title="fix(installer): a change", tags=(), lines=""):
        """The change of a pull request is on main, and in the trees of these tags."""
        self.changes[number], self.lines[number] = (release_class, title), lines
        for tag in tags:
            self.tag_changes.setdefault(tag, []).append(number)

    @staticmethod
    def a_release(tag, day, latest=False, prerelease=False, draft=False):
        return {"tagName": tag, "publishedAt": when(day), "isLatest": latest,
                "isPrerelease": prerelease, "isDraft": draft}

    @staticmethod
    def a_build(conclusion="success", jobs=VM_JOBS, bot=False, number=77,
                started="2026-12-25T16:10:00Z", **results):
        """results: {a word of the job's name: its conclusion}."""
        rows = []
        for name in jobs:
            result = next((value for word, value in results.items() if word in name), "success")
            rows.append({"name": name, "conclusion": result,
                         "status": "completed" if result else "in_progress"})
        return {"id": number, "status": "completed" if conclusion else "in_progress",
                "started": started, "conclusion": conclusion, "bot": bot, "jobs": rows}

    def upstream(self, name, version, day, app=None, url=None):
        """A new version of a component, out since ``day``."""
        entry = POLICY[name]
        number = version.removeprefix("v")
        for source in filter(None, (entry["source"], entry.get("releases"))):
            row = {"version": version, "date": when(day)}
            if source.startswith("github:"):
                tag = entry.get("tagPrefix", "v") + number
                row.update(version=tag, url=url or "https://github.com/%s/releases/tag/%s"
                           % (source[len("github:"):], tag))
            if source.startswith("helm:"):
                row["appVersion"] = app
            self.sources.setdefault(source, {"versions": []})["versions"].append(row)

    def hold(self, component, version, expires, public="after the next big release"):
        """public: the sentence for the page, or None. The reason is not for the page."""
        self.holds.append({"component": component, "version": version, "expires": expires,
                           "reason": INTERNAL_REASON, **({"public": public} if public else {})})

    def a_pull(self, title="chore(pins): cert-manager v1.21.4", merges=False,
               committed="2026-12-25T15:20:00Z", done="2026-12-25T16:00:00Z", state="clean",
               draft=False, labels=(), changes=False, **results):
        """results: {a check: its conclusion}; None while it runs, "" when it
        never started. committed: its last commit; done: when the checks ended."""
        self.bot_merges = merges
        checks = []
        for name in CHECKS:
            result = results.get(name.replace("-", "_"), "success")
            if result != "":
                checks.append({"id": len(checks), "name": name, "app": "github-actions",
                               "status": "completed" if result else "in_progress",
                               "conclusion": result, "completed": done if result else None})
        self.pulls = [{"number": 401, "title": title, "draft": draft, "labels": list(labels),
                       "changesAsked": changes, "committed": committed, "state": state,
                       "checks": checks}]

    def a_published_patch(self, day="2026-12-25"):
        """v2.8.1 is built and tested, and a prerelease: users do not get it."""
        self.a_patch()
        self.releases.append(self.a_release("v2.8.1", day, prerelease=True))
        self.builds["v2.8.1"] = self.a_build(jobs=("test / lint-and-test",
                                                   "vm-sync / sync from v2.8.0", "release"))

    def the_patch_is_the_newest(self):
        """Users have v2.8.1 now, on the system image of v2.8.0."""
        self.a_published_patch("2026-12-24T12:00:00Z")
        for release in self.releases:
            newest = release["tagName"] == "v2.8.1"
            release.update(isLatest=newest, isPrerelease=False)

    def promotes_on_thursday(self):
        self.crons["promotion"] = "37 7 * * 4"
        self.runs["promotion"] = [a_run("2026-12-24")]
        if self.promotion is None:
            self.thursday_will("nothing", version=None)

    def thursday_will(self, action, *red, version="v2.8.1", lab=None, run=None, person=False,
                      untested=(), why=None):
        """The decision of release-planner.py promote (k4all#254). lab: the
        state of the test in the lab (k4all#259)."""
        self.promotion = {"action": action, "version": version, "red": list(red), "lab": lab and {
            "state": lab, "since": "2026-12-25", "run": run, "needsPerson": person,
            "untested": list(untested), "why": why}}

    def the_lab_starts_by_itself(self):
        """k4all#259: a release gets its test in the lab without a person."""
        self.promotes_on_thursday()
        self.crons["lab-candidate"] = "23 */3 * * *"

    # --- the files ---------------------------------------------------------------
    def write(self):
        for root in (self.repo, self.facts):
            shutil.rmtree(root, ignore_errors=True)
        write(self.repo / "bootc/upgrade/bump-policy.yaml",
              yaml.safe_dump(dict(
                  {"autoMerge": "bot-owned"} if self.bot_merges else {},
                  nodeTrack=self.node_track, components=self.policy), sort_keys=False))
        write(self.repo / HOLDS, yaml.safe_dump({"holds": self.holds}))
        write(self.repo / RELEASES, yaml.safe_dump(self.graph))
        write_pins(self.repo, self.pins, self.dockerfile)
        for number, (release_class, _) in self.changes.items():
            write(self.repo / ("bootc/upgrade/changes/%d.yaml" % number),
                  "class: %s\npreReboot: false\n%s" % (release_class, self.lines[number]))
        for name, cron in self.crons.items():       # one, or a list of them
            crons = [cron] if isinstance(cron, str) else cron
            on = {"schedule": [{"cron": each} for each in crons]} if cron else {"workflow_dispatch": None}
            write(self.repo / ".github/workflows" / (name + ".yaml"), yaml.safe_dump({"on": on}))
        facts = {
            "releases": self.releases, "tags": self.tags, "issues": self.issues,
            "pulls": self.pulls, "upstream": {"sources": self.sources},
            "workflows": [{"path": ".github/workflows/%s.yaml" % name,
                           "state": "disabled_inactivity" if name in self.off else "active"}
                          for name in self.crons] + [
                              {"path": ".github/workflows/" + name, "state": "active"}
                              for name in self.only_on_a_branch],
            "candidate": self.candidate, "promotion": self.promotion,
            "previous": {"unread": self.unread}, "advisories": self.advisories,
            "cluster-waits": self.cluster_waits,
            "merged": [when(day) for day, _ in self.merged], "choices": self.choices,
            "titles": [{"number": number, "title": self.changes[number][1]}
                       for number in sorted(self.changes, reverse=True)[:40]]}
        facts.update({"runs-" + key: {"since": self.since.get(key, "2026-06-01T10:00:00+02:00"),
                                      "runs": runs} for key, runs in self.runs.items()})
        facts.update({"builds/" + tag: build for tag, build in self.builds.items()})
        for name, doc in facts.items():
            if doc is not None and name not in self.missing:
                write(self.facts / (name + ".json"),
                      doc if isinstance(doc, str) else json.dumps(doc))
        for tag in self.tags:       # one that says nothing else has what main has
            if re.fullmatch(r"v[\d.]+", tag):
                self.tag_pins.setdefault(tag, dict(self.pins))
        for tag, pins in self.tag_pins.items():
            if "tags/" + tag not in self.missing:
                write_pins(self.facts / "tags" / tag, pins, self.dockerfile)
                write(self.facts / "tags" / tag / "fragments.json",
                      json.dumps(self.tag_changes.get(tag, [])))
        for at, (_, pins) in enumerate(self.merged):
            write_pins(self.facts / "merged" / str(at), pins, self.dockerfile)
        if self.branch is not None:
            write(self.facts / "history/known.json", json.dumps({"branch": self.branch}))
            write(self.facts / "history/tags.json", json.dumps(self.commits))
        for path, text in self.events.items():
            write(self.facts / "history/known" / path, text)
        self.facts.mkdir(exist_ok=True)

    def make(self, output=None):
        """Makes the site; afterwards state is what it says, files the pages that the
        others lead to, html all of them, and more the pages under them."""
        self.write()
        output = output or self.path / "page"
        parser, said = argparse.ArgumentParser(), io.StringIO()
        status_page.add_arguments(parser)
        # not a process each: there are hundreds
        with contextlib.redirect_stdout(said):
            assert status_page.run(parser.parse_args([
                "--facts", str(self.facts), "--now", self.now, "--repo", str(self.repo),
                "--output", str(output)])) == 0
        self.said = said.getvalue()
        with open(os.path.join(output, "status.json"), encoding="utf-8") as fh:
            self.state = json.load(fh)
        if self.ai:         # what ai-texts.py does afterwards
            for name, content in ai_texts.pages(self.state, self.ai).items():
                write(pathlib.Path(output, site.place(name)), content)
            self.state = ai_texts.attach(self.state, self.ai)
        self.files = {}
        for name in EN["pages"]:
            with open(os.path.join(output, site.place(name)), encoding="utf-8") as fh:
                self.files[name] = fh.read()
        self.html = "".join(self.files.values())
        self.more = {}
        for name in sorted(set(os.listdir(os.path.join(output, site.FOLDER))) - set(self.files)):
            with open(os.path.join(output, site.place(name)), encoding="utf-8") as fh:
                self.more[name] = fh.read()
        return self

    # --- what the page says ----------------------------------------------------------
    def kinds(self, colour=None):
        return sorted(item["kind"] for item in self.state["items"]
                      if colour in (None, item["colour"]))

    def item(self, kind):
        [item] = [item for item in self.state["items"] if item["kind"] == kind]
        return item

    def machine(self, key):
        [machine] = [each for each in self.state["machines"] if each["key"] == key]
        return machine


# --- the pages to look at ----------------------------------------------------------
def all_green(status):
    status.promotes_on_thursday()
    status.upstream("cert-manager", "v1.21.4", "2026-12-15")
    status.upstream("metrics-server", "v0.9.2", "2026-12-23")
    status.upstream("topolvm", "17.4.0", "2026-12-02", "0.43.0")
    status.hold("topolvm", "17.4.0", "2027-02-15", "planned for a later cluster patch")
    status.a_published_patch()
    status.runs["lab"] = [a_lab_run("2026-12-25T10:00:00Z")]
    status.thursday_will("promote")
    for number in range(460, 466):
        status.change(number, title="fix(installer): the repair %d of the installer" % number)
    status.change(470, "cluster", "feat(headlamp): the page shows more")


def four_colours(status):
    status.upstream("topolvm", "17.4.0", "2026-12-02", "0.43.0")
    status.upstream("traefik", "43.3.0", "2026-12-14", "v3.8.0")
    status.upstream("cilium", "1.20.6", "2026-12-15")
    status.upstream("cert-manager", "v1.21.4", "2026-12-15")
    status.upstream("ceph", "v21.2.0", "2026-10-28")
    status.hold("ceph", "v21.2.0", "2027-03-31", "a new main version never goes back")
    status.merge("2026-12-16", kube_vip="v1.3.2", metrics_server="v0.9.2")
    status.runs["watch"] = [a_run("2026-12-20", "failure")]
    status.issues = [an_issue(
        "watch",
        "runc 1.3.1 (v2.8.0) is affected by CVE-2026-1 (critical), fixed in 1.3.2: "
        "https://github.com/opencontainers/runc. Ship the fix, or, if it does not matter for k4all, "
        "acknowledge it",
        "topolvm 17.3.1 → 17.4.0 (component minor) needs a decision: the first newer version")]
    new = "%s/issues/new?title=%s&labels=decision"
    status.choices = {"update:traefik:43.3.0": {
        "accept": WEB + "/pull/402", "later": new % (WEB, "Later%3A+traefik"),
        "no": new % (WEB, "No%3A+traefik"),
        "tests": [{"name": name, "conclusion": "success"} for name in CHECKS]}}
    status.ai = {"update:traefik:43.3.0": "The notes of Traefik 3.8 say that two old settings are "
                                          "gone. k4all uses neither of them."}


def stopped_in_the_lab(status):
    status.promotes_on_thursday()
    status.a_published_patch()
    status.runs["lab"] = [a_lab_run("2026-12-25T10:00:00Z", "failure")]


def too_old(status):
    all_green(status)
    status.now = "2026-12-22T04:23:00Z"
    status.runs["cluster"] = [a_run("2026-12-21")]
    status.runs["lab"] = [a_run("2026-12-21", event="workflow_dispatch")]
    status.runs["promotion"] = [a_run("2026-12-17")]
    status.releases = [status.a_release("v2.7.7", "2026-12-18", latest=True)]
    status.tags, status.tag_pins["v2.7.7"] = ["v2.7.7"], dict(PINS)
    status.thursday_will("nothing", version=None)


SCENARIOS = (all_green, four_colours, stopped_in_the_lab, too_old)


def main(directory):
    import pathlib
    import tempfile
    for scenario in SCENARIOS:
        with tempfile.TemporaryDirectory() as work:
            status = Status(pathlib.Path(work))
            scenario(status)
            status.make(pathlib.Path(directory) / scenario.__name__.replace("_", "-"))
            print(scenario.__name__, status.said.strip())


if __name__ == "__main__":
    main(sys.argv[1])
