# SPDX-License-Identifier: GPL-3.0-or-later
"""The history of the releases, the updates and the decisions (k4all#399): what an
event is, what may be added, what a page may show of a file, and where the
history and GitHub do not say the same. docs/release-history.md describes the
format for people. Nothing here reads a file or the network.

An event is one small file, events/ID.json, on the branch BRANCH. That branch has
no commit in common with main. A file is only ever added: what happened later is
an event of its own. The ID is made from what happened (the release, the run, the
commit, the ticket), never from when somebody looked, so the same event has the
same file, whoever writes it, and however often.

    format    FORMAT
    id        the path without events/ and .json
    kind      one of KINDS
    time      when it happened, in UTC
    release   the release that it is about, or null
    by        automation, maintainer, or null: not known, or nobody decided
    proof     the page on GitHub that shows it
    recorded  when this file was made
    later     true: put together more than LATER_HOURS after it happened
    data      what the kind has, as in KINDS
    ai        the place of the text of k4all#397, null until that is built

The tags and the releases on GitHub are the truth, and these files are not.
"""

import datetime
import json
import re

from release_planner import site, versions

FORMAT = 1
BRANCH = "history"
FOLDER, SUFFIX = "events/", ".json"
LATER_HOURS = 24
FILE_LIMIT = 16_000     # bytes of an event
TEXT_LIMIT = 300        # characters of a text
KEYS = ("format", "id", "kind", "time", "release", "by", "proof", "recorded", "later", "data", "ai")
BY = ("automation", "maintainer")
RESULTS = ("passed", "failed", "no-result")
STAGES = ("build", "tests", "publication")
# The last three: on a cluster with three control planes.
SCENARIOS = ("smoke", "install", "hop", "sync", "install-three-control", "hop-three-control",
             "sync-three-control")
PART = r"[a-z0-9](?:[a-z0-9_-]|\.(?!\.)){0,79}"
ID = re.compile(r"%s(/%s){1,3}" % (PART, PART))
DAY = r"\d{4}-\d\d-\d\d"
TIME = re.compile(DAY + r"T\d\d:\d\d:\d\dZ", re.A)
VERSION = r"v\d{1,4}\.\d{1,4}\.\d{1,4}"
PROOF = re.compile(re.escape(site.OURS) + r"/(pull/\d+|issues/\d+|commit/[0-9a-f]{40}|"
                   r"releases/tag/%s|actions/runs/\d+(/attempts/\d+)?)" % VERSION, re.A)


# --- the format -----------------------------------------------------------------------------
def read_time(text):
    """A time of an event as a datetime, or None."""
    if not isinstance(text, str) or not TIME.fullmatch(text):
        return None
    try:
        return datetime.datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=datetime.timezone.utc)
    except ValueError:
        return None


def write_time(time):
    return time.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def cleaned(text, limit=TEXT_LIMIT):
    """``text`` on one line, with no private name in it, and not too long."""
    text = str(text).encode("utf-8", "replace").decode()    # half of a pair is no letter
    text = " ".join(site.without_secrets(text).split())
    return text if len(text) <= limit else text[:limit - 1].rsplit(" ", 1)[0] + "…"


def _pattern(pattern):
    return lambda value: isinstance(value, str) and bool(re.fullmatch(pattern, value, re.A))


def _text(value):
    return isinstance(value, str) and bool(value) and cleaned(value) == value


def _one_of(*values):
    return lambda value: isinstance(value, str) and value in values


def _maybe(rule):
    return lambda value: value is None or rule(value)


def _list(rule, most):
    return lambda value: isinstance(value, list) and len(value) <= most and all(map(rule, value))


def _each(**rules):
    """A mapping with exactly these keys. from_ is from."""
    rules = {key.rstrip("_"): rule for key, rule in rules.items()}
    return lambda value: isinstance(value, dict) and set(value) == set(rules) \
        and all(rule(value[key]) for key, rule in rules.items())


def _counts(value):
    return isinstance(value, dict) and len(value) <= 40 and all(
        name(key) and type(count) is int and 0 < count < 10_000 for key, count in value.items())


def _day(value):
    try:
        return _pattern(DAY)(value) and bool(datetime.date.fromisoformat(value))
    except ValueError:
        return False


def _flag(value):
    return isinstance(value, bool)


name = _pattern(r"[a-z0-9][a-z0-9-]{0,40}")     # of a component, a job, a finding
release = _pattern(VERSION)

# {kind: (whether it is about a release, the rule of its data)}
KINDS = {
    # --- a release ---
    # as: what it was when it was published. That made it Latest, or it was a candidate
    # that a promotion makes Latest later. commit: of its tag
    "release-published": (True, _each(
        as_=_one_of("current", "candidate"), type=_maybe(_one_of("minor", "node", "cluster")),
        commit=_maybe(_pattern("[0-9a-f]{40}")))),
    # it is the Latest release now. seen: nothing says when, so time is when that was seen
    "release-current": (True, _each(seen=_flag)),
    # it was, and is no more, without a newer one. current: the Latest release since
    "release-taken-back": (True, _each(current=release)),
    # releases.yaml. replacedBy: the release that has its content, or the fix
    "release-blocked": (True, _each(replacedBy=_maybe(release))),
    "release-unblocked": (True, _each()),
    # out of the list for good (given_up.py). reason: the one of releases.yaml, which is for
    # everybody. replacedBy: when the same merge brought the release in its place
    "release-given-up": (True, _each(reason=_text, replacedBy=_maybe(release))),
    # --- its tests ---
    # the run of the build of its tag. at: where one ended that did not pass. from: the
    # release that an upgrade started at
    "release-tested": (True, _each(
        result=_one_of(*RESULTS), at=_maybe(_one_of(*STAGES)),
        tests=_list(_each(name=_text, from_=_maybe(release),
                          result=_one_of("passed", "failed", "not-known")), 60))),
    # a run of the lab on its published files
    "lab-tested": (True, _each(result=_one_of(*RESULTS), scenario=_one_of(*SCENARIOS),
                               network=_maybe(_one_of("calico", "cilium")))),
    # --- an update ---
    # a change of the pins on main. prepared: who wrote it, and by: who merged it.
    # package: whether the version is the one of a chart with numbers of its own. step:
    # it is a step of the upgrade path, and not the version that k4all installs
    "updates-merged": (False, _each(prepared=_maybe(_one_of(*BY)), changes=_list(_each(
        name=name, from_=_maybe(_text), to=_maybe(_text), package=_flag, step=_flag), 80))),
    # the pull request with updates that the bot prepared was closed, and not merged
    "updates-declined": (False, _each(what=_text)),
    # an entry of holds.yaml, and its end before the day that it names. also: other
    # versions of the same component, with the same reason and day. reason, here and
    # below: the sentence for everybody (PUBLIC in entries.py), or null. Never the
    # reason of the entry, which is a note among the people who work on k4all
    "update-held": (False, _each(name=name, version=_text, package=_flag, also=_list(_text, 20),
                                 until=_day, reason=_maybe(_text))),
    "hold-ended": (False, _each(name=name, version=_text, package=_flag)),
    # an entry of acceptances.yaml: a change of a CRD that is not additive
    "change-accepted": (True, _each(name=name, version=_text, package=_flag,
                                    reason=_maybe(_text))),
    # an entry of acknowledgements.yaml
    "advisory-accepted": (False, _each(advisory=_text, reason=_maybe(_text))),
    # --- a red ---
    # the ticket of a track, or a run that failed and left none. about: {what a reason
    # of the ticket is about (REASONS of status.py): how many}
    "problem-opened": (False, _each(job=name, about=_counts)),
    # since: the time of the event that opened it
    "problem-closed": (False, _each(job=name, since=lambda value: bool(read_time(value)))),
}


def path_of(identity):
    return FOLDER + identity + SUFFIX


def id_of(path):
    """The ID of the file at ``path``, or None: no event can be there."""
    if not path.startswith(FOLDER) or not path.endswith(SUFFIX):
        return None
    identity = path[len(FOLDER):-len(SUFFIX)]
    return identity if ID.fullmatch(identity) else None


def slug(text):
    """``text`` as a part of an ID."""
    text = re.sub(r"[^a-z0-9._-]+|\.{2,}", "-", str(text).lower()).strip("-._")[:60]
    return text or "x"


def is_later(time, recorded):
    return recorded - time > datetime.timedelta(hours=LATER_HOURS)


def make(kind, identity, time, proof, now, release=None, by=None, **data):
    """The event. time, now: datetimes; a time after ``now`` is the one of a clock
    that is not ours, and counts as now. ``from_`` in data is from."""
    time, now = (each.astimezone(datetime.timezone.utc).replace(microsecond=0)
                 for each in (min(time, now), now))
    return {"format": FORMAT, "id": identity, "kind": kind, "time": write_time(time),
            "release": release, "by": by, "proof": proof, "recorded": write_time(now),
            "later": is_later(time, now), "data": {key.rstrip("_"): value
                                                   for key, value in data.items()}, "ai": None}


def problems(event):
    """Why ``event`` is not in the format; [] when it is."""
    if not isinstance(event, dict) or set(event) != set(KEYS):
        return ["it does not have the keys %s" % ", ".join(KEYS)]
    time, recorded = read_time(event["time"]), read_time(event["recorded"])
    found = []

    def need(condition, message):
        if not condition:
            found.append(message)
    need(event["format"] == FORMAT and type(event["format"]) is int, "format is not %d" % FORMAT)
    need(isinstance(event["id"], str) and ID.fullmatch(event["id"]), "id is not one")
    need(time and recorded, "time or recorded is no time")
    if time and recorded:
        need(time <= recorded, "it was recorded before it happened")
        need(event["later"] is is_later(time, recorded), "later is not what the two times say")
    need(event["by"] is None or _one_of(*BY)(event["by"]), "by is nobody who decides")
    need(isinstance(event["proof"], str) and PROOF.fullmatch(event["proof"]),
         "proof is no page of k4all on GitHub")
    need(event["ai"] is None, "ai has no format yet")
    if not isinstance(event["kind"], str) or event["kind"] not in KINDS:
        return found + ["no such kind"]
    about_release, rule = KINDS[event["kind"]]
    need(release(event["release"]) if about_release else event["release"] is None,
         "release does not fit the kind")
    need(rule(event["data"]), "data does not fit the kind")
    if not found:
        need(len(write(event).encode()) <= FILE_LIMIT, "it is too long")
    return found


def write(event):
    """The text of its file: the same event is the same text."""
    return json.dumps({key: event[key] for key in KEYS}, indent=1, ensure_ascii=False) + "\n"


def parse(text):
    """The document in ``text``, or None."""
    try:
        return json.loads(text)
    except (ValueError, RecursionError):
        return None


# --- what may be added -------------------------------------------------------------------------
def to_add(files, tree):
    """({path: text} to add, [(path, why not)]). files: {path: text} that a run made,
    tree: the paths that the branch has. What is there is never written again,
    whatever the new file says. One that is not in the format is refused, and stops
    no other."""
    tree = set(tree)
    folders = {path[:at] for path in tree for at, letter in enumerate(path) if letter == "/"}
    adding, refused = {}, []
    for path in sorted(files):
        event, identity = parse(files[path]), id_of(path)
        if identity is None:
            refused.append((path, "no event can be there"))
        elif path in tree:
            continue
        elif path in folders or any(path.startswith(other + "/") for other in tree):
            refused.append((path, "a file and a folder cannot have one name"))
        elif problems(event):
            refused.append((path, "; ".join(problems(event))))
        elif event["id"] != identity:
            refused.append((path, "its id is another one"))
        else:
            adding[path] = write(event)
    return adding, refused


# --- what a page may show ------------------------------------------------------------------------
def shown(path, text):
    """The event of the file at ``path`` for a page, with ``known``: whether this
    program can read it. Of one that it cannot, only what is safe by itself is
    left: it is shown as unknown, and never dropped. Everything here is still text
    from outside: whoever shows it has to escape it."""
    event, identity = parse(text), id_of(path)
    if identity and event is not None and not problems(event) and event["id"] == identity:
        return dict(event, known=True)
    given = event if isinstance(event, dict) else {}
    kind, by, about = given.get("kind"), given.get("by"), given.get("release")
    proof, times = given.get("proof"), [given.get(key) for key in ("time", "recorded")]
    time, recorded = (each if read_time(each) else None for each in times)
    return {
        "format": None, "id": cleaned(path.removeprefix(FOLDER).removesuffix(SUFFIX), 120),
        "kind": cleaned(kind, 60) or None if isinstance(kind, str) else None,
        "time": time, "release": about if release(about) else None,
        "by": by if isinstance(by, str) and by in BY else None,
        "proof": proof if isinstance(proof, str) and PROOF.fullmatch(proof) else None,
        "recorded": recorded, "later": given.get("later") is True, "data": {}, "ai": None,
        "known": False}


def newest_first(events):
    """The events in order; one without a time is the last."""
    return sorted(events, key=lambda event: (event["time"] or "", event["id"]), reverse=True)


# --- the events that were there when the history began ----------------------------------------------
def begun(events):
    """The day on which the first events were recorded, or None: at most one of them
    was put together later, and says so itself. An event that is older than the
    newest one of this part (is_first) was recorded on that day too, or it says
    another day: nothing was recorded before it, and what was recorded in time
    is newer. So a page can say it once, where the part begins."""
    day = min((event["recorded"] for event in events if event["known"]), default="")[:10]
    return day if sum(is_first(event, day) for event in events) > 1 else None


def is_first(event, day):
    """Whether ``event`` was put together on ``day``, the one of begun()."""
    return bool(day) and event["later"] and (event["recorded"] or "")[:10] == day


# --- which release is the current one --------------------------------------------------------------
def order(version):
    return versions.release_key(version)


def current(events):
    """The release that the events call the current one, or None."""
    found = None
    for event in reversed(newest_first(events)):
        if not event["known"] or not event["time"]:
            continue
        kind, data = event["kind"], event["data"]
        if kind == "release-current" or (kind == "release-published" and data["as"] == "current"):
            found = event["release"]
        elif kind == "release-taken-back":
            found = data["current"]
    return found


def blocked(events):
    """The releases that the events call blocked."""
    found = {}
    for event in reversed(newest_first(events)):
        if event["known"] and event["kind"] in ("release-blocked", "release-unblocked",
                                                "release-given-up"):
            found[event["release"]] = event["kind"] == "release-blocked"
    return {version for version, is_blocked in found.items() if is_blocked}


# --- the history and GitHub -----------------------------------------------------------------------
def differences(events, truth, since):
    """[{release, about, history, github}]: where the two do not say the same, the
    newest release first. truth: {"published": {version: the time on GitHub}, "tags":
    {version: commit}, "blocked": the versions that releases.yaml blocks, "latest"};
    a part that is None is not known, and is not compared. since: the oldest release
    of the history.

      missing    GitHub has the release, and the history does not
      gone       the other way round
      published  the two times are not the same
      tag        the tag is on another commit than when the event was recorded
      blocked    only one of them says that it is blocked
      current    another release is the current one"""
    found, told = [], {}
    published, tags, latest = (truth.get(key) for key in ("published", "tags", "latest"))
    for event in events:
        if event["known"] and event["kind"] == "release-published":
            told[event["release"]] = event

    def add(version, about, history=None, github=None):
        found.append({"release": version, "about": about, "history": history, "github": github})
    for version in sorted({*told, *(published or ())}, key=order, reverse=True):
        event = told.get(version)
        if order(version) < order(since):
            continue
        if published is not None:
            if event is None:
                add(version, "missing", None, published[version])
            elif version not in published:
                add(version, "gone", event["time"])
            elif event["time"] != published[version]:
                add(version, "published", event["time"], published[version])
        commit = event and event["data"]["commit"]
        if commit and tags is not None and tags.get(version) != commit:
            add(version, "tag", commit, tags.get(version))
    if truth.get("blocked") is not None and events:
        here, there = blocked(events), {version for version in truth["blocked"]
                                        if order(version) >= order(since)}
        for version in sorted(here ^ there, key=order, reverse=True):
            add(version, "blocked", version in here, version in there)
    if latest and events and current(events) != latest:
        add(latest, "current", current(events), latest)
    return found
