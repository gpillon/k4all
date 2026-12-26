# SPDX-License-Identifier: GPL-3.0-or-later
"""The pages of the history on the status site (k4all#399), made from history.json
(history_doc.py), the state (status.py) and the sentences of history_texts.py:

history.html         all events, the newest first, and where they and GitHub differ.
                     After PER_PAGE of them comes history-2.html, and so on
release-vX.Y.Z.html  a release: what GitHub says of it, all that it brings, and its
                     events in the order of time

They change nothing on the other pages: no colour comes from the history. An event is
text from outside. Every text goes through tag(), which escapes it, and a link is its
proof, a page of k4all on GitHub (history.PROOF), or another page of the site."""


from release_planner import history, site, status_html
from release_planner.site import sign, tag
from release_planner.status_html import Words, fill, fill_all, listed

PER_PAGE = 60
# What happened is no state of today, so its sign is a ring, never a colour.
SIGNS = {"release-published": "ring", "release-current": "check", "release-taken-back": "dash",
         "release-blocked": "cross", "release-unblocked": "check", "updates-merged": "check",
         "updates-declined": "cross", "update-held": "hold", "hold-ended": "ring",
         "change-accepted": "check", "advisory-accepted": "check", "problem-opened": "cross",
         "problem-closed": "check"}
RESULTS = {"passed": "check", "failed": "cross", "no-result": "dash"}


def file_of(number):
    """The page of the history with this number, from 1."""
    return "history.html" if number == 1 else "history-%d.html" % number


class Told(Words):
    """Turns the events into words."""

    def __init__(self, state, texts):
        super().__init__(state, texts)
        self.of_history = texts["history"]

    def moment(self, text):
        """A time as a day and a time of day."""
        return text and "%s, %s" % (self.day(text[:10]), text[11:16])

    def decided(self, by):
        """The word for who decided, or None: nobody did, or it is not known."""
        return self.texts["by"].get({"automation": "bot", "maintainer": "hand"}.get(by))

    def of_event(self, event):
        """{fact: words}. One that does not apply is None."""
        said, data = self.of_history, event["data"]
        words = {"release": event["release"], "kind": event["kind"], "id": event["id"]}
        if not event["known"]:
            return words
        words.update({key: value for key, value in data.items() if isinstance(value, str)})
        for key, there in (("type", self.texts["releaseKinds"]), ("as", said["as"]),
                           ("result", said["result"]), ("at", said["at"]),
                           ("scenario", said["scenario"]), ("network", said["network"]),
                           ("prepared", said["prepared"])):
            if key in data:
                words[key] = there.get(data[key])
        if words.get("type"):
            words["type"] = words["type"][0]
        words["seen"] = said["seen"] if data.get("seen") else None
        if "name" in data:
            name = self.component(data["name"])[0]
            words["update"] = "%s %s" % (name, self.version(data["version"], None, data["package"]))
            words["also"] = listed(self.texts, [each.removeprefix("v") for each in data.get("also", ())])
        if "until" in data:
            words["until"] = self.day(data["until"])
        if "job" in data:
            words["job"] = self.texts["machines"].get(data["job"], (data["job"],))[0]
            words["what"] = said["problem"]["ticket" if "/issues/" in event["proof"] else "failed"]
            words["about"] = self._about(data.get("about", {}))
            words["since"] = self.moment(data.get("since"))
        if "tests" in data:
            words["tests"] = self._tests(data["tests"])
        return words

    def _about(self, counts):
        texts, found = self.of_history["aboutTicket"], {}
        for kind, count in counts.items():
            kind = kind if kind in texts else "other"
            found[kind] = found.get(kind, 0) + count
        return listed(self.texts, [fill(texts[kind], {"count": found[kind]})
                                   for kind in texts if kind in found])

    def _tests(self, rows):
        named = status_html._test_names(rows, self.texts)
        return ". ".join("%s: %s" % (word, ", ".join(name for name, given in named if given == result))
                         for result, (_, word) in self.texts["testResults"].items()
                         if result in {given for _, given in named})

    def changes(self, data):
        """What a merge changed, in a line that opens."""
        said, rows = self.of_history, status_html._changes(data["changes"], self)
        names = [said["change" if not old else "changeFrom" if new else "changeGone"].format(
            **{"name": name, "from": old, "to": new}) for name, old, new in rows]
        if len(names) < 4:
            return ", ".join(names)
        return status_html._folded(fill(said["changes"], {"count": len(names)}),
                                   tag("ul", [tag("li", name) for name in names]))


def _event(event, words, here=False):
    """An event as a point of a list. here: on the page of its release."""
    texts, said, facts = words.texts, words.of_history, words.of_event(event)
    title, lines = said["events"][event["kind"]] if event["known"] else said["unknown"]
    title = fill(title, facts)
    drawn = RESULTS[event["data"]["result"]] if event["known"] and "result" in event["data"] \
        else SIGNS.get(event["kind"], "ring") if event["known"] else "unknown"
    found = []
    for line in lines:
        if line == "{changes}":
            found.append(words.changes(event["data"]))
        else:
            found += fill_all(line, facts)
    by, proof = words.decided(event["by"]), event["proof"]
    if by:
        found.append("%s: %s" % (texts["columns"]["by"], by))
    if event["later"] and event["recorded"]:
        found.append(said["recorded"].format(recorded=words.day(event["recorded"][:10])))
    if event["release"] and not here:
        title = tag("a", title, href=status_html.release_file(event["release"]))
    time = event["time"] and (words.moment(event["time"]) if here else event["time"][11:16])
    return tag(
        "li", tag("span", time, class_="quiet time"),
        tag("div", tag("p", sign(drawn), tag("b", title), class_="state"),
            tag("div", [each if isinstance(each, site.Html) else tag("span", each) for each in found],
                status_html._link(status_html._opens(proof, texts), proof, facts["release"])
                if proof else None, class_="told quiet")))


def _differences(rows, words):
    """What the history and GitHub do not say in the same way."""
    if not rows:
        return None
    said, found = words.of_history, []
    for row in rows:
        about, facts = row["about"], {key: row[key] for key in ("release", "history", "github")}
        if about == "published":
            facts.update({key: words.moment(row[key]) for key in ("history", "github")})
        elif about == "blocked" and row["history"]:
            about = "not-blocked"
        elif about == "tag" and not row["github"]:
            about = "tag-gone"
        elif about == "current":
            facts["history"] = row["history"] or words.texts["notKnown"]
        found.append(said["differences"][about].format(**facts))
    return tag("section", tag("h2", said["differs"]), tag("p", said["differsAbout"], class_="quiet"),
               tag("ul", [tag("li", sign("dash"), tag("span", line), class_="state")
                          for line in found], class_="differences"), id="differences")


def _days(events, words):
    """The events by the day on which they happened."""
    days = {}
    for event in events:
        days.setdefault((event["time"] or "")[:10], []).append(event)
    return tag("ol", [tag(
        "li", sign("ring"),
        tag("div", tag("h3", words.day(day) if day else words.of_history["undated"]), class_="when"),
        tag("div", tag("ol", [_event(event, words) for event in found], class_="events"), class_="what"),
        class_="release day") for day, found in days.items()], class_="releases")


def _history(state, record, texts):
    """{file: content} of the pages with all the events."""
    words, said, events = Told(state, texts), texts["history"], record["events"]
    parts = [events[at:at + PER_PAGE] for at in range(0, len(events), PER_PAGE)] or [[]]
    found = {}
    for number, part in enumerate(parts, 1):
        turn = tag(
            "p", tag("a", said["newer"], href=file_of(number - 1)) if number > 1 else None,
            tag("span", said["pageOf"].format(number=number, count=len(parts))),
            tag("a", said["older"], href=file_of(number + 1)) if number < len(parts) else None,
            class_="links") if len(parts) > 1 else None
        missing = said["record"].get(record["record"]) or (None if events else said["empty"])
        found[file_of(number)] = status_html._page(
            state, texts, "history.html" if number == 1 else file_of(number), [
                _differences(record["differences"], words) if number == 1 else None,
                tag("p", missing) if missing else _days(part, words), turn,
                tag("p", said["truth"], class_="quiet")],
            title=said["page"], band=[tag("h2", said["page"], class_="condition"),
                                      tag("p", said["about"], class_="lead")])
    return found


def _release(version, state, record, words, texts):
    """The page of a release."""
    said, latest = texts["history"]["release"], state["latest"]
    candidate, item = state["candidate"] or {}, status_html._upcoming(state)
    known = next((row for row in state["history"] or () if row["version"] == version), None)
    upcoming = known is None and candidate.get("version") == version
    current = bool(latest) and latest["version"] == version
    row, columns = known or (candidate if upcoming else {}), texts["columns"]
    facts = []
    if known:
        kind = texts["releaseKinds"].get(known["kind"])
        facts = [
            (columns["state"], status_html._state("orange", texts["withdrawn"])
             if known["withdrawn"] else None),
            (said["date"], words.day(known["date"])),
            (columns["kind"], ", ".join(kind) if kind else texts["notKnown"]),
            (columns["by"], texts["by"].get(known["by"], texts["notKnown"])),
            (texts["validation"], status_html._validation(known["tests"], texts, current))]
    elif upcoming and item:
        facts = [(columns["state"], tag("a", sign(item["colour"]), tag(
            "span", status_html._title(item, words)), href="index.html#upcoming", class_="state")),
                 (texts["validation"], status_html._validation(item["tests"], texts))]
    published = known or (upcoming and item and item["kind"] in status_html.PUBLISHED)
    events = [event for event in record["events"] if event["release"] == version]
    groups = [(name, [each["text"] for each in row.get("highlights") or () if each["group"] == group])
              for group, name in texts["groups"].items()]
    changes = row.get("changes")
    rows = status_html._changes(changes or (), words)
    about = said["about"]["current" if current else "previous" if known else
                          "upcoming" if upcoming else "unknown"]
    content = [
        _differences([each for each in record["differences"] if each["release"] == version], words),
        tag("section", tag("h2", said["facts"]),
            status_html._facts([(label, value) for label, value in facts if value]),
            tag("p", status_html._notes(version, texts) if published else None,
                tag("a", said["all"], href="releases.html"), class_="links")),
        tag("section", tag("h2", said["events"]),
            tag("ol", [_event(event, words, True) for event in reversed(events)], class_="events dated")
            if events else tag("p", texts["history"]["record"].get(record["record"], said["noEvents"]))),
        tag("section", tag("h2", said["brings"]), status_html._highlights(groups),
            tag("p", texts["selection"], class_="quiet selection") if row.get("highlights") else None,
            status_html._table("changes", ("part", "old", "new"), [
                [tag("b", name), old or texts["none"], new or texts["none"]]
                for name, old, new in rows], texts) if rows else tag(
                    "p", texts["changesNotKnown" if changes is None else "noChanges"], class_="quiet"))
        if row else None]
    return status_html._page(
        state, texts, None, content, title=said["title"].format(release=version), band=[
            tag("h2", version, class_="condition"),
            tag("p", " ".join(filter(None, (about + ".", row.get("summary")))), class_="lead")])


def pages(state, record, texts):
    """{file: content} of the pages that the history brings to the site."""
    words, candidate = Told(state, texts), (state["candidate"] or {}).get("version")
    found = {row["version"] for row in state["history"] or ()} | {candidate} | {
        event["release"] for event in record["events"]}
    return {**_history(state, record, texts), **{
        status_html.release_file(version): _release(version, state, record, words, texts)
        for version in sorted(filter(history.release, found), key=history.order, reverse=True)}}


