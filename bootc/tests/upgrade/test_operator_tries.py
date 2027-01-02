"""A sync waits while the k4all-operator tries its own new version.

From v0.9.0 the operator takes back a version of itself that does not get Ready,
and tries it three times. Its notes are in the ReleaseManifest,
status.operator.wentBack. Three tries take about an hour, and a sync waits 45
minutes for an operator that notes nothing.
"""

import datetime
import re

import pytest
import yaml

from conftest import FakeHost, ku, publish_graph, run_cli, write_graph
from test_cluster_sync import (C, GRAPH, MESSAGE, NODE_PATCH, NODE_TYPE, PHASE, R,
                               REASON, RELEASE, logged, manifest, other, patch,
                               patch_manifest, printed, state, sync_of)

OLD, NEW, HOP = "v0.8.0", "v0.8.1", NODE_PATCH["version"]
WHY = "not rolled out after 10 minutes: pod new-1: 0 of 1 containers are Ready"
# Minutes after the sync has asked for NEW, and what happens then.
THREE_TRIES = {10: "fails", 26: "runs", 36: "fails", 52: "runs", 62: "fails"}


class Operator:
    """The k4all-operator of a host, at version OLD, that is asked for NEW."""

    def __init__(self, host, news, version=NEW, before=None):
        self.host, self.news, self.version = host, dict(news), version
        self.began, self.note, self.ready = None, before, False
        self.says = []              # (minute, what the sync says it waits for)
        refresh = host._refresh_status

        def refreshed():
            refresh()
            self.write()
        host._refresh_status = refreshed
        host.sleep = self.sleep

    def sleep(self, seconds):
        FakeHost.sleep(self.host, seconds)
        if self.began:
            self.write()

    def minute(self):
        return (self.host.clock - self.began).total_seconds() / 60

    def write(self):
        rm = self.host.release_manifest
        if rm["spec"]["components"][ku.OPERATOR_COMPONENT]["version"] != NEW:
            return
        self.began = self.began or self.host.clock
        for minute in [m for m in self.news if m <= self.minute()]:
            getattr(self, self.news.pop(minute))()
        at = rm["status"]["components"][ku.OPERATOR_COMPONENT]
        at.update({"state": "Installed", "installedVersion": OLD,
                   "appliedHash": "h0", "message": self.message()})
        if self.ready:
            at.update({"installedVersion": NEW, "message": ""})
        elif not self.note:
            at["state"] = "Upgrading"
        self.host.operator_running = NEW if self.ready else OLD
        rm["status"]["operator"] = {"wentBack": self.note} if self.note else {}
        st = state(self.host) or {}
        waiting = ((st.get("clusterSync") or {}) if not st.get("hop") else st).get("waiting")
        if waiting != (self.says[-1][1] if self.says else None):
            self.says.append((int(self.minute()), waiting))

    def fails(self):
        note = self.note or {"tries": 1, "reasons": []}
        self.note = {"version": self.version, "tries": note["tries"],
                     "reasons": note["reasons"] + [WHY],
                     "at": self.host.clock.isoformat()}

    def runs(self):
        self.note = dict(self.note, tries=self.note["tries"] + 1)

    def asked(self):
        self.note = dict(self.note, tries=0, reasons=[])

    def works(self):
        self.note, self.ready = None, True

    def message(self):
        """As the operator writes it (operator_back.go, says)."""
        if not self.note or not self.note["reasons"]:
            return ""
        tries = self.note["tries"]
        said = ("k4all-operator %s did not get Ready, and the version before it (%s), "
                "which still leads, is back: %s" % (self.version, OLD, WHY))
        if tries > len(self.note["reasons"]):
            return "%s. Try %d of 3 runs" % (said, tries)
        if tries < 3:
            return ("%s. That was try %d of 3: the next one starts 15 minutes after the way "
                    "back, and the ClusterUpgrade says when, or what holds it" % (said, tries))
        return ("%s. %s is not tried again by itself; a newer version is. To try it again, "
                "once the cause is gone: kubectl annotate releasemanifest k4all "
                "k4all.magesgate.com/retry-operator=%s" % (said, self.version, self.version))


@pytest.fixture(params=["cluster patch", "hop"])
def sync(request, make_host):
    """A sync that asks the operator for NEW, to its end: (host, the operator)."""
    def factory(news, config="", on_sleep=None, **kwargs):
        host = make_host(version=R, kubernetes="1.36.8", role="bootstrap")
        graph = GRAPH + [NODE_PATCH] if request.param == "hop" else GRAPH
        write_graph(host, graph)
        publish_graph(host, graph, [patch(host)])
        host.write(ku.CONFIG_FILE, "mode: manual\n" + config)
        host.release_manifest = manifest(R)
        host.annotations.update({RELEASE: R, NODE_TYPE: "bootstrap"})
        host.labels[ku.LABEL_CONTROL_PLANE] = ""
        host._refresh_status()
        operator = Operator(host, news, **kwargs)
        if on_sleep:
            sleep = host.sleep
            host.sleep = lambda seconds: (sleep(seconds), on_sleep(host, operator))
        if request.param == "hop":
            run_cli(host, "run", "--to", HOP, "--yes")
            host.write(ku.IMAGE_RELEASE_MANIFEST, yaml.safe_dump(patch_manifest(HOP)))
            run_cli(host, "resume", "--boot")
        else:
            run_cli(host, "run", "--to", C, "--yes")
        return host, operator
    return factory


def hold(host):
    """The HOLD of the sync, which the Node has too."""
    st = state(host)
    of = st if st.get("hop") else st["clusterSync"]
    assert of["hold"] and not of.get("waiting"), of
    begins = "" if st.get("hop") else "cluster patch %s: " % C
    assert host.annotations[PHASE] == "HOLD"
    assert host.annotations[REASON] == of["hold"]["code"] == "OperatorNotRunning"
    assert host.annotations[MESSAGE] == begins + of["hold"]["reason"]
    return of["hold"]["reason"]


def done(host):
    st = state(host)
    assert not st.get("hold") and not st.get("hop") and not st.get("waiting"), st
    assert not sync_of(host) or sync_of(host)["phase"] == "DONE" \
        and not sync_of(host)["waiting"]
    assert host.release_manifest["spec"]["components"]["traefik"]["version"] == "39.0.1"
    assert not {PHASE, REASON, MESSAGE} & set(host.annotations)
    return True


def news_in(host):
    return [line for line in host.logs if "and the sync waits for it until" in line]


def test_an_operator_that_notes_nothing_has_45_minutes(sync):
    host, operator = sync({})
    assert hold(host) == "k4all-operator v0.8.1 not running after 45 minutes (state Upgrading)"
    assert operator.minute() == 45 and not operator.says and not news_in(host)


def test_the_hold_comes_half_an_hour_after_the_last_try(sync):
    host, operator = sync(THREE_TRIES)
    assert operator.minute() == 92
    assert hold(host) == (
        "k4all-operator v0.8.1 not running after 92 minutes (state Installed): "
        + operator.message())
    assert "is not tried again by itself" in operator.message()
    said = [re.sub(r", and the sync waits for it until \S+$", "", line)
            for line in news_in(host)]
    assert said == ["k4all-operator v0.8.1 did not get Ready in try 1",
                    "try 2 of k4all-operator v0.8.1 runs",
                    "k4all-operator v0.8.1 did not get Ready in try 2",
                    "try 3 of k4all-operator v0.8.1 runs",
                    "k4all-operator v0.8.1 did not get Ready in try 3"]
    assert [minute for minute, _ in operator.says] == [10, 26, 36, 52, 62]


def test_the_third_try_that_works_ends_without_a_hold(sync):
    def components(host, operator):     # they need until minute 70
        host.component_status = {"traefik": {"state": "Upgrading"}} if (
            operator.ready and operator.minute() < 70) else {}
        host._refresh_status()
    host, operator = sync({**THREE_TRIES, 62: "works"}, on_sleep=components)
    assert done(host) and 70 <= operator.minute() < 72
    assert not logged(host, "HOLD")
    assert operator.says[-1] == (62, None), "the wait for the components is another one"


def test_status_and_the_node_say_which_try(sync):
    seen = []

    def look(host, operator):
        if operator.began and operator.minute() == 40:
            seen.append((host.annotations[MESSAGE], printed(host, "status")[1]))
    host, operator = sync(THREE_TRIES, on_sleep=look)
    until = (operator.began + datetime.timedelta(minutes=66)).isoformat(timespec="minutes")
    text = ("k4all-operator v0.8.1 did not get Ready in try 2, and the sync waits for it "
            "until " + until)
    (message, status), = seen
    assert message.startswith("waiting: ") and message.endswith(text)
    assert text in status


@pytest.mark.parametrize("ends,minutes", [("works", 92), ("fails", 122)])
def test_a_person_asks_for_a_retry_inside_the_wait(sync, ends, minutes):
    host, operator = sync({**THREE_TRIES, 80: "asked", 82: "runs", 92: ends})
    assert logged(host, "a person asked to try k4all-operator v0.8.1 again, and the sync")
    assert minutes <= operator.minute() < minutes + 2
    if ends == "works":
        assert done(host)
    else:
        assert "after 122 minutes" in hold(host)


def test_a_retry_that_is_seen_when_its_try_runs_already(sync):
    host, operator = sync({**THREE_TRIES, 79.9: "asked", 80: "runs", 89: "works"})
    assert done(host) and logged(host, "try 1 of k4all-operator v0.8.1 runs")


def test_the_tries_of_another_version_are_not_waited_for(sync):
    host, operator = sync(THREE_TRIES, version="v0.8.9")
    assert "after 45 minutes" in hold(host)
    assert operator.minute() == 45 and not operator.says and not news_in(host)


def test_tries_from_before_the_wait_are_no_news(sync):
    host, operator = sync({}, before={"version": NEW, "tries": 3, "reasons": [WHY] * 3,
                                      "at": "2026-11-21T01:00:00"})
    assert "after 45 minutes (state Installed): k4all-operator v0.8.1 did" in hold(host)
    assert operator.minute() == 45 and not operator.says and not news_in(host)


@pytest.mark.parametrize("minutes,ends", [(180, 180), (70, 92)])
def test_a_longer_time_in_the_settings_stays(sync, minutes, ends):
    host, operator = sync(THREE_TRIES, config="componentsTimeoutMinutes: %d\n" % minutes)
    assert "after %d minutes" % ends in hold(host) and operator.minute() == ends


@pytest.mark.parametrize("news,after", [
    ({10: "fails"}, 45),                                    # the ClusterUpgrade is paused
    ({10: "fails", 26: "runs", 36: "fails"}, 66)])
def test_the_hold_promises_no_other_try(sync, news, after):
    host, operator = sync(news)
    assert "the next one starts" in operator.message()
    assert hold(host) == (
        "k4all-operator v0.8.1 not running after %d minutes (state Installed): "
        "k4all-operator v0.8.1 did not get Ready, and the version before it (v0.8.0), which "
        "still leads, is back: %s. That was try %d of 3" % (after, WHY, len(news) // 2 + 1))


def test_a_hop_of_another_node_pauses_the_operator_during_its_tries(sync):
    def hops(host, operator):
        worker = other("worker-1")
        if operator.began and 70 <= operator.minute() < 90:
            worker["metadata"]["annotations"][ku.ANNOTATION_IN_PROGRESS] = "x->y"
        host.extra_nodes = [worker]
    host, operator = sync(THREE_TRIES, on_sleep=hops)
    reason = hold(host)
    if sync_of(host) is None:       # the bootstrap node's hop waits for no other one
        assert "after 92 minutes" in reason
        return
    assert "after 112 minutes" in reason and operator.minute() == 112
    (_, before), (begins, paused), (ends, after) = operator.says[-3:]
    assert "the hop of node worker-1 pauses the k4all-operator" in paused
    assert (begins, ends) == (70, 90)
    until = [datetime.datetime.fromisoformat(text.rsplit(" ", 1)[1]) for text in (before, after)]
    assert before.split(" until ")[0] == after.split(" until ")[0]
    assert until[1] - until[0] == datetime.timedelta(minutes=20)


def test_sync_manifest_by_hand_waits_too(make_host):
    host = make_host(version=R, role="bootstrap")
    host.write(ku.IMAGE_RELEASE_MANIFEST, yaml.safe_dump(patch_manifest(C)))
    host.release_manifest = manifest(R)
    host._refresh_status()
    Operator(host, {**THREE_TRIES, 62: "works"})
    assert run_cli(host, "sync-manifest") == 0
    assert len(news_in(host)) == 4
