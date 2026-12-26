"""Facts for the tests of the history (k4all#399): what history-facts.sh would have
fetched, and a small repository. By default three releases are out, and nothing else
happened."""

import argparse
import contextlib
import io
import json
import shutil

import yaml

import planner      # finds release_planner
from release_planner import history, history_files
from release_planner.commands import history_events as command
from status_facts import PINS, POLICY, RELEASES, write, write_pins

assert planner.UPGRADE
NOW = "2026-12-26T12:00:00Z"
SHA = {"v2.7.0": "a" * 40, "v2.8.0": "b" * 40, "v2.8.1": "c" * 40}
ACCEPTANCES = "bootc/upgrade/acceptances.yaml"
ACKNOWLEDGEMENTS = "bootc/upgrade/acknowledgements.yaml"
JOBS = {"test / lint-and-test": "success", "vm-test / fresh": "success",
        "vm-test / hop from v2.7.8": "success", "release": "success"}


def a_release(tag, published, latest=False, prerelease=False, records=(), draft=False):
    return {"tag": tag, "published": published, "draft": draft, "prerelease": prerelease,
            "latest": latest, "records": [
                {"name": name, "created": created, "run": run} for name, created, run in records]}


def a_build(number=900, attempt=1, ended="2026-12-24T17:40:00Z", conclusion="success", by="person",
            status="completed", **jobs):
    """jobs: {a word of a job's name: its conclusion}."""
    rows = [{"name": name, "conclusion": next(
        (value for word, value in jobs.items() if word in name), given)} for name, given in JOBS.items()]
    return {"id": number, "attempt": attempt, "ended": ended, "status": status,
            "conclusion": conclusion, "by": by, "jobs": rows}


def a_lab_run(number=700, attempt=1, created="2026-12-26T03:00:00Z", ended="2026-12-26T04:00:00Z",
              conclusion="success", reached=None, status="completed", named=True, version="v2.8.1",
              scenario="sync", network=None, graph=False, fault=None):
    return {"id": number, "attempt": attempt, "created": created, "ended": ended, "status": status,
            "conclusion": conclusion, "reached": reached, "test": {
                "scenario": scenario, "version": version, "network": network, "graph": graph,
                "fault": fault} if named else None}


def a_run(number, day, conclusion="success", event="schedule"):
    return {"id": number, "created": day + "T06:00:00Z", "ended": day + "T06:10:00Z",
            "event": event, "conclusion": conclusion}


def a_ticket(number, opened, closed=None, by=None, job="watch", reasons=(), main=True, now=None):
    """reasons: of its first text; now: the ones of the text that it has now."""
    first, body = ("<!-- k4all-track: %s -->\nThe job is red:\n\n%s\nLast red run: x\n" % (
        job, "".join("- %s\n" % reason for reason in rows)) for rows in (reasons, now or reasons))
    return {"number": number, "opened": opened, "closed": closed, "closedBy": by, "body": body,
            "first": first, "main": main}


class World:
    """What a test may change before make()."""

    def __init__(self, path):
        self.path, self.repo, self.facts = path, path / "repo", path / "facts"
        self.now, self.branch, self.known, self.missing = NOW, True, {}, []
        self.releases = [
            a_release("v2.8.1", "2026-12-25T17:20:52Z", prerelease=True),
            a_release("v2.8.0", "2026-12-24T17:49:47Z", latest=True),
            a_release("v2.7.0", "2026-11-27T00:42:25Z"),
            a_release("v2.6.8", "2026-11-01T00:00:00Z")]
        self.tags = dict(SHA)
        # GitHub has none any more for two of them
        self.builds = {"v2.7.0": [], "v2.8.0": [a_build()], "v2.8.1": []}
        self.lab, self.tickets, self.declined = [], [], []
        self.runs = {"watch": [], "cluster": [], "vm-weekly": []}
        self.complete = True
        self.graph = {"releases": [{"version": "v2.7.0", "kind": "patch"},
                                   {"version": "v2.8.0", "kind": "minor"}],
                      "clusterPatches": [{"version": "v2.8.1", "imageRelease": "v2.8.0",
                                          "notes": "x"}]}
        self.changes = []
        self.decisions = {}     # {HOLDS, ...: its document} on main today

    def change(self, commit="d" * 40, time="2026-12-23T15:29:12Z", number=288, by="person",
               author="bot", before=None, after=None):
        """A merge. before, after: {path: its document, or for "pins" {name: version}}."""
        self.changes.append((
            {"commit": commit, "time": time,
             "pull": number and {"number": number, "by": by, "author": author}},
            before or {}, after or {}))

    def write(self):
        for root in (self.repo, self.facts):
            shutil.rmtree(root, ignore_errors=True)
        write(self.repo / "bootc/upgrade/bump-policy.yaml",
              yaml.safe_dump({"components": POLICY}, sort_keys=False))
        write(self.repo / RELEASES, yaml.safe_dump(self.graph))
        for path, doc in self.decisions.items():
            write(self.repo / path, yaml.safe_dump(doc))
        facts = {"known": {"branch": self.branch}, "releases": self.releases, "tags": self.tags,
                 "lab": self.lab, "tickets": self.tickets, "declined": self.declined,
                 "changes": [change for change, _, _ in self.changes]}
        facts.update({"builds/" + tag: runs for tag, runs in self.builds.items()})
        facts.update({"runs-" + job: {"complete": self.complete, "runs": runs}
                      for job, runs in self.runs.items()})
        for name, doc in facts.items():
            if name not in self.missing:
                write(self.facts / (name + ".json"), json.dumps(doc))
        for at, (_, *trees) in enumerate(self.changes):
            for when, tree in zip(("before", "after"), trees):
                root = self.facts / "changes" / str(at) / when
                write_pins(root, dict(PINS, **tree.get("pins", {})))
                for path, doc in tree.items():
                    if path != "pins":
                        write(root / path, doc if isinstance(doc, str) else yaml.safe_dump(doc))
        for path, text in self.known.items():
            write(self.facts / "known" / path, text)

    def make(self, code=0):
        """Runs history-events: files are the new ones, events what is in them."""
        self.write()
        output = self.path / "new"
        shutil.rmtree(output, ignore_errors=True)
        parser, out, err = argparse.ArgumentParser(), io.StringIO(), io.StringIO()
        command.add_arguments(parser)
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            assert command.run(parser.parse_args([
                "--facts", str(self.facts), "--now", self.now, "--repo", str(self.repo),
                "--output", str(output)])) == code
        self.said = out.getvalue() + err.getvalue()
        self.files = history_files.read(str(output))
        self.events = {history.id_of(path): json.loads(text) for path, text in self.files.items()}
        return self

    def add(self):
        """The history has the new files now."""
        self.known.update(self.files)
        return self

    def of(self, kind):
        return [event for event in self.events.values() if event["kind"] == kind]

    def one(self, kind):
        [event] = self.of(kind)
        return event

