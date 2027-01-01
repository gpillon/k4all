# SPDX-License-Identifier: GPL-3.0-or-later
"""The pages of the status site (k4all#394), made from the state that status.py
wrote and the sentences of status_texts.py. They decide nothing: a colour, an
order or a link comes from the state. site.py has the layout.

index.html        the condition of k4all in one line, the release line with the
                  current and the upcoming release, and what is open: the red and the
                  orange things, then the notices (the yellow ones, and the green ones
                  that are no update)
releases.html     what is in preparation, the upcoming release and all the others, with what
                  they brought
components.html   the updates of the components
automation.html   the jobs

history.html and the page of each release are in history_html.py."""

import collections
import datetime
import re
import string

from release_planner import site
from release_planner.site import sign, tag

# The facts of an item that are days. Everything else is shown as it is.
DAYS = ("asks", "checked", "counts", "end", "ended", "first", "last", "later", "next", "redFrom",
        "released", "since", "sinceReady", "skipped", "until")
# These have tests: when nothing is known of them, the page says that.
TESTED = ("stopped", "candidate-lab", "candidate-no-lab", "candidate-ready", "candidate-big",
          "candidate-rejected", "candidate-no-review", "candidate-person", "candidate-look", "pull",
          "pull-failed", "pull-held", "pull-stuck", "main-failed")
# The release is published, so it has a page with its notes.
PUBLISHED = ("candidate-lab", "candidate-no-lab", "candidate-ready", "candidate-big",
             "candidate-rejected", "candidate-no-review", "candidate-person", "candidate-look",
             "candidate-lab-waits", "candidate-lab-again")
# The colours whose things wait for the project, and so have a filled button.
OPEN = ("red", "orange")
# The step of the release line at which a candidate is, by its place in STEPS.
AT = {"building": 0, "testing": 1, "lab": 2, "waiting": 3}
BEFORE = 3      # so many releases before the current one are on the line
POINTS = 4      # so many points of a group are in the open on the page of the releases
TITLE = 120     # characters of a title from outside
# The sign of an update's state, while nothing about it is out of the ordinary.
UPDATE_SIGNS = {"Scheduled": "clock", "On hold": "hold", "Ready": "check"}


# --- sentences -----------------------------------------------------------------------
def fill(sentence, words):
    """``sentence`` with its facts, or None when one of them is not there. A
    pair is chosen by the count."""
    if isinstance(sentence, tuple):
        sentence = sentence[0 if words.get("count") == 1 else 1]
    facts = [name for _, name, _, _ in string.Formatter().parse(sentence) if name]
    if any(words.get(name) in (None, "") for name in facts):
        return None
    return sentence.format(**{name: words[name] for name in facts})


def fill_all(sentences, words):
    """The sentences whose facts are there."""
    if isinstance(sentences, str):
        sentences = (sentences,)
    return [text for text in (fill(sentence, words) for sentence in sentences) if text]


def listed(texts, names):
    """"a", "a and b", "a, b and c"."""
    if len(names) < 2:
        return "".join(names)
    return texts["and"].format(first=", ".join(names[:-1]), last=names[-1])


def _capital(text):
    return text[:1].upper() + text[1:]


def _date(text):
    return datetime.date.fromisoformat(text)


def _short(text):
    return text if len(text) <= TITLE else text[:TITLE - 1].rstrip() + "…"


class Words:
    """Turns what the state has into words."""

    def __init__(self, state, texts):
        self.state, self.texts = state, texts
        self.today = _date(state["made"][:10])

    def day(self, text, weekday=False):
        return text and site.day(self.texts, _date(text), self.today, weekday)

    def component(self, name):
        return self.texts["components"].get(name, (name, None))

    def version(self, version, app=None, package=False):
        """The version that people know: the application's, when its chart has
        numbers of its own."""
        words = {"version": version.removeprefix("v"), "app": app and app.removeprefix("v")}
        form = "both" if app else "package" if package else "plain"
        return self.texts["versions"][form].format(**words)

    def of(self, item):
        """{fact: words} of an item."""
        texts, data, latest = self.texts, item["data"], self.state["latest"]
        words = {"current": latest and latest["version"]}
        for key, value in data.items():
            if isinstance(value, str):
                words[key] = self.day(value) if key in DAYS else value
            elif isinstance(value, int) and not isinstance(value, bool):
                words[key] = value
        if item["machine"]:
            words["machine"] = texts["machines"][item["machine"]][0]
            words["again"] = texts["again"].get(item["machine"])
            words["form"] = texts["form"].get(item["machine"])
        if "to" in data:
            words.update(self._update(data))
        if "names" in data:
            words["names"] = listed(texts, [self.component(name)[0] for name in data["names"]])
        if "with" in data:
            words["with"] = listed(texts, [self.component(name)[0] for name in data["with"]])
        if "facts" in data:
            # a fact that nobody gave a name must not stop the page: it says that something is missing
            names = [texts["facts"].get(name, texts["facts"]["other"]) for name in data["facts"]]
            words["missing"] = listed(texts, list(dict.fromkeys(names)))
        if item["kind"] == "stopped":
            for key, text in zip(("stoppedTitle", "stoppedWhy", "stoppedDo"),
                                 texts["stopped"][data["why"]]):
                words[key] = fill(text, words)
        if item["kind"] == "candidate-next":
            words["behindDo"] = fill(texts["behindDo"][data["why"]], words)
        if item["kind"] in ("candidate-runs", "candidate-lab-waits"):
            words["stepNow"] = fill(texts["stepNow"][data["step"]], words)
            words["dayNote"] = texts["dayNote"] if data["step"] == "waiting" else None
        if item["kind"] == "run-failed":
            words["noTicket"] = texts["noTicket"] if data["asked"] is False else None
        if item["kind"] == "late":
            # a run without a result is no last run, but it is not "never" either
            known = data["last"] or any(each["unfinished"] for each in self.state["machines"]
                                        if each["key"] == item["machine"])
            words["never"] = None if known else texts["never"]
        if item["kind"] == "pull-runs":
            words[data["why"]] = texts[data["why"]]     # merges or testing
        if item["kind"] == "candidate-not-known":
            words["unsure"] = texts["unsure"][data["why"]]
        if item["kind"] in ("candidate-lab-waits", "candidate-no-lab"):
            runs = data["step"] == "lab"
            words["runsNow"] = texts["runsNow"] if runs else None
            words["noResult"] = texts["noResult"]["stuck"] if data["stuck"] else \
                None if runs else texts["noResult"]["waits"]
            words["labDo"] = texts["labDo"]["now" if runs else "stuck" if data["stuck"]
                                            else "waits"]
        if item["kind"] == "candidate-look":
            facts = dict(words, withdrawn=listed(texts, data.get("withdrawn", [])))
            why, steps = texts["look"][data["why"]]
            words["lookWhy"], words["lookDo"] = fill(why, facts), fill(steps, facts)
            words["thenDo"] = self._approval(data) if data["why"] == "withdrawn" else None
        if item["kind"] == "candidate-ready":
            words["labDone"] = texts["labDone"][data["lab"]]
        if data.get("untested") is not None:
            self._untested(data, words)
        if "updates" in data:
            words.update(self._system(data))
        if "changes" in data:
            names = ["%s %s" % (name, to) for name, _, to in _changes(data["changes"], self)]
            words.update(changes=listed(texts, names), count=len(names))
        if item["kind"] == "merged-long":
            words["mergedDo"] = fill(texts["mergedDo"]["minor" if data["minor"] else "component"], words)
        if "entries" in data:
            words["lists"] = listed(texts, [texts["listOf"][name] for name in sorted(
                {entry["name"] for entry in data["entries"]})])
        if item["kind"] == "security-later" and data["version"] != words["current"]:
            words["imageOf"] = data["version"]
        if item["kind"] == "pull-stuck":
            words["stuck"] = texts["stuck"][data["why"]]
        if item["kind"] == "pull-held":
            words["stopped"] = ", ".join(texts["held"][stop] for stop in data["stops"])
        if item["kind"] == "no-result":
            following = next(each["next"] for each in self.state["machines"]
                             if each["key"] == item["machine"])
            words["nextRun"] = fill(texts["nextRun"], {"next": self.day(following)})
        return words

    def affected(self, part):
        """A component with a security advisory, and the version with the fix."""
        return "".join(fill_all(self.texts["affected"], {
            "name": self.component(part["name"])[0], "version": self.version(part["from"]),
            "fixed": part["to"] and self.version(part["to"])}))

    def _untested(self, data, words):
        """The parts that no automatic test runs, each said once."""
        texts = self.texts["untested"]
        names = {self.texts["testedAs"].get(name) or self.component(name)[0]
                 for name in data["untested"]}
        facts = {"names": listed(self.texts, sorted(names))}
        words["alsoManual"] = fill(texts["alsoManual"], facts)
        words["untestedWhy"] = fill(texts["why"], facts) or texts["whyNot"]
        words["untestedDo"] = fill(texts["do"], facts) or texts["doNot"]
        words["thenDo"] = self._approval(data)

    def _approval(self, data):
        """How a release is promoted by hand. The page shows the command below this."""
        texts = self.texts["untested"]
        return texts["command"] if data.get("command") else texts["form"].format(version=data["version"])

    def _system(self, data):
        texts, high = self.texts, data["high"]
        total = sum(high.values())
        found = listed(texts, [texts["highIn"][name][0 if total == 1 else 1].format(
            count=high[name]) for name in sorted(high)])
        ready = len(data["ready"])
        return {
            "brings": listed(texts, ["%s %s" % (self.component(each["name"])[0],
                                                self.version(each["to"]))
                                     for each, _ in system_updates(data)]),
            "systemTitle": fill(texts["systemTitle"]["high" if high else "ready" if ready
                                                     else "soon"],
                                {"count": total if high else ready})
            if high or ready else texts["systemTitle"]["soon"],
            "starts": texts["starts"]["itself" if data["byItself"] else "person"],
            "highs": fill(texts["highs"], {"found": found, "count": total,
                                           "checked": self.day(data["checked"])}),
        }

    def _update(self, data):
        texts, app = self.texts, data["app"] or {}
        name = self.component(data["name"])[0]
        to = self.version(data["to"], app.get("to"), data["package"])
        known = self.version(app["to"]) if app.get("to") else to
        return {
            "update": "%s %s" % (name, to), "short": "%s %s" % (name, known), "to": to,
            "key": data["name"],
            "from": self.version(data["from"], app.get("from"), data["package"]),
            "also": listed(texts, [version.removeprefix("v") for version in data["also"]]),
            "whys": _capital(listed(texts, [texts["why"][why] for why in data.get("why", ())])),
            "overdueFrom": self.day(data["redFrom"]) if data.get("overdue") else None,
            "askUntil": None if data.get("overdue") else self.day(data.get("redFrom")),
        }


def system_updates(data):
    """[(an update of the system image, whether it is merged)], each version once,
    the merged ones first."""
    before = {each["name"]: each["from"] for each in data["updates"]}
    ready = [dict(each, **{"from": before.get(each["name"])}) for each in data["ready"]]
    known = {(each["name"], each["to"]) for each in ready}
    return [(each, True) for each in ready] + [
        (each, False) for each in data["updates"] if (each["name"], each["to"]) not in known]


def _sentences(item):
    """The key of its sentences: the ones of its kind, or of a special case."""
    if item["data"].get("before"):
        return "weekly-before"
    if item["kind"] == "lab-release" and item["data"]["newest"]:
        return "lab-release-image"
    if item["kind"] == "no-result" and item["machine"] == "lab":
        return "no-result-lab"
    if item["kind"] == "late" and item["machine"] == "build":
        return "late-build"
    return item["kind"]


def _title(item, words):
    return fill(words.texts["kinds"][_sentences(item)]["title"], words.of(item))


def _upcoming(state):
    """The item of the upcoming release, or None."""
    version = (state["candidate"] or {}).get("version")
    return next((item for item in state["items"]
                 if version and item["id"] == "candidate:" + version), None)


def condition(state, texts):
    """The condition of k4all in one line: the first thing that is open, else how
    far the upcoming release is."""
    words, upcoming = Words(state, texts), _upcoming(state)
    if state["answer"] == "needs-you":
        return _title(state["items"][0], words)
    if state["answer"] != "not-known" and upcoming:
        return _title(upcoming, words)
    return texts["conditions"][state["answer"]]


def answer(state, texts):
    """The same with its state, for a text without colours."""
    return "%s %s." % (texts["status"].format(state=texts["colours"][state["colour"]]),
                       condition(state, texts))


# --- parts -----------------------------------------------------------------------------------
def _state(name, word, more=None):
    """A state: its sign, its word, and what follows it."""
    return tag("span", sign(name), tag("span", tag("b", word), more), class_="state")


def _link(text, link, about=None, button=None):
    """A link; about: the thing that it belongs to, for who hears the page."""
    return tag("a", text, tag("span", ": " + about, class_="unseen") if about else None,
               href=link, class_=button)


def _opens(link, texts):
    """The name of a link by what it opens."""
    return next((name for part, name in texts["links"] if part in link), texts["otherLink"])


def _notes(version, texts, button=None):
    return _link(texts["notes"], "%s/releases/tag/%s" % (site.OURS, version), version, button)


def release_file(version):
    """The page of a release (history_html.py), or None: no page has this name."""
    return "release-%s.html" % version if re.fullmatch(r"v\d+\.\d+\.\d+", version, re.A) else None


def _details(version, texts):
    file = release_file(version)
    return _link(texts["history"]["release"]["details"], file, version) if file else None


def _test_names(rows, texts):
    """[(name, result)] of tests."""
    named = []
    for row in rows:
        known = texts["tests"].get(row["name"], row["name"])
        if isinstance(known, tuple):
            known = fill(known[0], row) or known[1]
        named.append((known, row["result"]))
    return named


def _tests(rows, texts):
    """The results of tests: a line for each result, the worst first."""
    if not rows:
        return _state("unknown", texts["notKnown"])
    named = _test_names(rows, texts)
    return tag("ul", [
        tag("li", _state(name, word, ": " + ", ".join(
            test for test, given in named if given == result)))
        for result, (name, word) in texts["testResults"].items()
        if result in {given for _, given in named}], class_="tests")


def _folded(summary, *content, **attributes):
    return tag("details", tag("summary", summary), tag("div", content, class_="more"), **attributes)


def _validation(rows, texts, current=False):
    """The tests of a release, each with its name. The current one says it, too,
    when no result of the lab is known."""
    if rows and current and not any(row["name"] == "lab" for row in rows):
        rows = rows + [{"name": "lab", "from": None, "result": "not-known"}]
    return _tests(rows, texts)


def _facts(rows):
    """Facts as label and value. rows: [(label, value)]."""
    return tag("dl", [tag("div", tag("dt", label), tag("dd", value)) for label, value in rows]) \
        if rows else None


def _ai(item, texts):
    """The text of an AI. It stands last and in a box of its own, away from the state,
    the next step and the buttons. Its label links what the AI had read."""
    if not item["ai"]:
        return None
    about, source = ("notes", item["data"].get("news")) if item["kind"] == "decision" \
        else ("log", item["link"])
    label, what = texts["ai"][about]
    return tag("blockquote", tag("b", label, " ", _link(what, source) if source else what, ":"),
               " ", item["ai"])


def _rows(kind, facts):
    """The facts of a kind that are there."""
    return [(label, text) for label, text in
            ((label, fill(text, facts)) for label, text in kind.get("facts", ())) if text]


def _links(item, title, texts, colour):
    """The links of an item: the filled button first, when something is open."""
    data, given = item["data"], [name for name in ("accept", "later", "no")
                                 if name in item["choices"]]
    # the button of a pull request goes there, and three choices are all there is
    own = None if item["kind"] == "pull" or len(given) == 3 else item["link"]
    found = [(texts["choices"][name], item["choices"][name]) for name in given]
    more = [(_opens(own, texts), own)] if own else []
    if item["kind"] in PUBLISHED:
        more.append((texts["notes"], "%s/releases/tag/%s" % (site.OURS, data["version"])))
    if data.get("news"):
        more.append((texts["news"], data["news"]))
    more += [(_opens(data[key], texts), data[key]) for key in ("check", "steps") if data.get(key)]
    if colour in OPEN and not found:
        found, more = more[:1], more[1:]
    if not found and not more:
        return None
    return [tag("p", [_link(text, link, title, "button" if at else "button first")
                      for at, (text, link) in enumerate(found)],
                [_link(text, link, title) for text, link in more], class_="links"),
            tag("p", texts["buttons"], class_="quiet") if given else None]


def _thing(item, words, texts, heading=True):
    """What is open, or worth a notice: the title, the cause, the next step, and
    the facts next to them."""
    kind, facts, colour = texts["kinds"][_sentences(item)], words.of(item), item["colour"]
    title, data, rows = fill(kind["title"], facts), item["data"], _rows(kind, facts)
    following = kind.get("next", ())
    if len(item["choices"]) == 3:
        following = kind.get("nextChoices", following)
    tests = None
    if item["kind"] == "decision" and not item["tests"]:
        tests = texts["notTested"]
    elif item["tests"] or item["kind"] in TESTED:
        tests = _tests(item["tests"], texts)
    # titles from outside, or components with their versions
    advisories = [(_short(entry["title"]), entry["link"]) for entry in data.get("entries", ())] + [
        (words.affected(part), part["link"]) for part in data.get("parts", ())]
    if advisories:
        rows.append((fill(texts["advisory"], {"count": len(advisories)}), tag("ul", [
            tag("li", _link(text, link)) for text, link in advisories])))
    if tests:
        rows.append((texts["validation"], tests))
    said, steps = fill_all(kind.get("text", ()), facts), fill_all(following, facts)
    main = [tag("p", " ".join(said)) if said else None,
            tag("p", tag("b", texts["next"]), " ", " ".join(steps), class_="step")
            if steps else None,
            tag("p", tag("code", data["command"])) if data.get("command") else None,
            _links(item, title, texts, colour), _ai(item, texts)]
    return tag(
        "article",
        # what goes on by itself is not a result, so it has no check
        tag("h3", sign(*(("clock", "live") if colour == "green" else (colour,))),
            tag("span", texts["colours"][colour] + ": ", class_="unseen"),
            tag("span", title)) if heading else None,
        tag("div", main, class_="said") if any(main) else None,
        _facts(rows), class_="thing" + (" open" if colour in OPEN else ""))


def _section(key, texts, *content):
    return tag("section", tag("h2", texts["headings"][key]), content, id=key)


# --- the condition and the release line ---------------------------------------------------
def _by_state(updates, texts):
    """"3 ready and 6 on hold": how many of the updates have which state. Their number alone
    would add up what comes with the next release and what stays out on purpose."""
    found = collections.Counter(word for _, _, (word, _) in updates)
    return listed(texts, [fill(texts["countsByState"][word], {"count": count})
                          for word, count in found.items()])


def _condition(state, texts, counted):
    """The sign of the worst colour, the condition, and how much is open. counted:
    [(what, how many, the section that has them, and how many of them have which state)]."""
    counts = [tag("li", tag("a", fill(texts["counts"][key], {"count": count, "states": states}),
                            href=place)) for key, count, place, states in counted if count]
    colour = state["colour"]
    return [tag("p", sign(colour), tag("span", texts["colours"][colour] + ": ", class_="word unseen"),
                tag("span", condition(state, texts), id="answer", data_old=texts["oldAnswer"]),
                class_="condition"),
            tag("ul", counts, class_="counts") if counts else None]


def _stop(name, title, word, *classes):
    """A stop of the line: its sign on the rail, and its words under it."""
    return tag("li", sign(*(name if isinstance(name, tuple) else (name,))), tag("b", title),
               " ", tag("span", word), class_=" ".join(("stop",) + classes))


def _step(at, step, state, item, texts):
    """A step of the upcoming release: behind it, where it stands, or ahead."""
    candidate, name, mark = state["candidate"], step["step"], step["mark"]
    here = AT[candidate["step"]]
    if name == "thursday" and not candidate["byItself"]:
        name = "yes"
    if at == here and mark == "stopped":
        # failed is only what was done: no promotion ran, or nobody knows
        mark = "overdue" if candidate["stopped"] == "slow" else \
            mark if candidate["stopped"] in ("build", "tests", "lab") else "blocked"
    elif at == here and mark == "now" and step["step"] == "thursday":
        kind = item and item["kind"]
        mark = "scheduled" if kind in ("candidate-runs", "candidate-early") else \
            "not-known" if kind == "candidate-not-known" else "approval"
    drawn, word = texts["marks"][mark]
    colour = item["colour"] if item else "yellow"
    if at == here:
        drawn = colour if colour != "green" else (drawn, "live")
    return _stop(drawn, texts["steps"][name], word,
                 "done" if at < here else "here" if at == here else "ahead")


def _line(state, words, texts):
    """The release line: the releases before the current one, the current one, and
    the steps of the upcoming one."""
    latest, candidate, history = state["latest"], state["candidate"], state["history"] or []
    heads, parts = texts["headings"], []
    names = [release["version"] for release in history]
    if latest and latest["version"] in names:
        older = [release for release in history[names.index(latest["version"]) + 1:]
                 if not release["withdrawn"]][:BEFORE]
        if older:
            parts.append(tag(
                "section", tag("h2", heads["previous"]),
                tag("ol", [_stop("ring", release["version"], words.day(release["date"]), "done")
                           for release in reversed(older)], class_="stops"), class_="before"))
    release = next((each for each in history if latest and each["version"] == latest["version"]),
                   None)
    parts.append(tag(
        "section", tag("h2", heads["current"]),
        tag("p", latest["version"] if latest else texts["notKnown"],
            class_="version" if latest else "version none"),
        tag("div", sign("ring"), class_="station"),
        tag("div",
            tag("p", _state("orange", texts["withdrawn"]))
            if release and release["withdrawn"] else None,
            tag("p", texts["published"].format(date=words.day(latest["date"]))),
            tag("p", ", ".join(texts["releaseKinds"][release["kind"]])
                if release and release["kind"] else None),
            # no word for all of them: each has its own in there
            _folded(texts["validation"], _validation(release["tests"], texts, True))
            if release else None,
            tag("p", _notes(latest["version"], texts), class_="links"),
            class_="said") if latest else None, class_="now"))
    item = _upcoming(state)
    version = (candidate or {}).get("version")
    steps = (candidate or {}).get("steps")
    title = item and _title(item, words)
    parts.append(tag(
        "section", tag("h2", heads["upcoming"]),
        tag("p", version or texts["notKnown" if candidate is None else "noCandidate"],
            class_="version" if version else "version none"),
        tag("ol", [_step(at, step, state, item, texts) for at, step in enumerate(steps)],
            class_="stops") if steps else tag("div", class_="stops empty"),
        # the condition above it says the same title
        _thing(item, words, texts, heading=title != condition(state, texts)) if item else None,
        class_="next" if steps else "next idle", id="upcoming"))
    return tag("div", parts, class_="line" + ("" if len(parts) == 3 else " first"))


# --- the releases ------------------------------------------------------------------------------
def _changes(changes, words):
    """[(name, from, to)] of what changed. A part can have two numbers, of its chart
    and of the application in it: they are one part."""
    found = {}
    for each in changes:
        name = words.component(each["name"])[0]
        found.setdefault(name, {})["package" if each["package"] else "app"] = each
    rows = []
    for name, numbers in found.items():
        package, app = numbers.get("package"), numbers.get("app")
        rows.append([name] + [
            words.version(package[key], app and app[key], package=True) if package and package[key]
            else words.version(app[key]) if app and app[key] else None for key in ("from", "to")])
    return rows


def _highlights(groups):
    """groups: [(name, texts)]."""
    found = [tag("div", tag("h4", name), tag("ul", [tag("li", text) for text in points]))
             for name, points in groups if points]
    return tag("div", found, class_="highlights") if found else None


def _brought(release, words, texts):
    """What a release brings: its highlights, and all the changes of components."""
    changes = release.get("changes")
    groups = [(name, [each["text"] for each in release.get("highlights") or ()
                      if each["group"] == group]) for group, name in texts["groups"].items()]
    more = [(name, points[POINTS:]) for name, points in groups]
    rows, further = _changes(changes or (), words), any(points for _, points in more)
    folded = ([fill(texts["changes"], {"count": len(rows)})] if rows else []) + (
        [texts["points"]] if further else [])
    return [
        _highlights([(name, points[:POINTS]) for name, points in groups]),
        # the reader of the notes takes only what it can read without doubt
        tag("p", texts["selection"], class_="quiet selection") if release.get("highlights") else None,
        None if changes else tag("p", texts["changesNotKnown" if changes is None else "noChanges"],
                                 class_="quiet"),
        _folded(_capital(listed(texts, folded)), _table(
            "changes", ("part", "old", "new"),
            [[tag("b", name), old or texts["none"], new] for name, old, new in rows], texts)
                if rows else None, _highlights(more)) if folded else None]


def _release(release, words, texts, about, drawn, *classes):
    """A release on its page. about: [what is under its name, (label, value), ...]."""
    version = release["version"]
    return tag(
        "li", sign(drawn),
        tag("div", tag("h3", version), [tag("p", line, class_="quiet") for line in about[0]],
            class_="when"),
        tag("div", tag("p", release["summary"], class_="summary") if release.get("summary") else None,
            tag("div", [tag("div", tag("span", label, class_="quiet") if label else None, value)
                        for label, value in about[1:] if value], class_="about"),
            _brought(release, words, texts), class_="what"),
        class_=" ".join(("release",) + classes), id=version)


def _releases(state, words, texts):
    """The upcoming release, and the others, the newest first."""
    latest, candidate, item = state["latest"], state["candidate"] or {}, _upcoming(state)
    rows = []
    if candidate.get("version"):
        version = candidate["version"]
        rows.append(_release(candidate, words, texts, [
            [texts["headings"]["upcoming"]],
            (texts["columns"]["state"], item and _link(
                [sign(item["colour"]), tag("span", _title(item, words))], "index.html#upcoming")),
            (None, _notes(version, texts) if item and item["kind"] in PUBLISHED else None),
            (None, _details(version, texts)),
            (texts["validation"], _validation(item["tests"], texts) if item else None),
        ], "ring", "coming"))
    for release in state["history"] or ():
        version = release["version"]
        current = bool(latest) and version == latest["version"]
        kind = texts["releaseKinds"].get(release["kind"])
        date = words.day(release["date"])
        rows.append(_release(release, words, texts, [
            [date] + ([texts["headings"]["current"]] if current else []),
            (texts["columns"]["state"], _state("orange", texts["withdrawn"])
             if release["withdrawn"] else None),
            (texts["columns"]["kind"], ", ".join(kind) if kind else texts["notKnown"]),
            (texts["columns"]["by"], texts["by"].get(release["by"], texts["notKnown"])),
            (None, _notes(version, texts)),
            (None, _details(version, texts)),
            (texts["validation"], _validation(release["tests"], texts, current)),
        ], "ring", *(("current",) if current else ())))
    return rows


# --- the tables -----------------------------------------------------------------------------
def _table(name, columns, rows, texts):
    """rows: [the cells]. On a phone a row becomes a block, and then a browser
    forgets that it is a table: the roles say it. The label of a cell is shown
    there."""
    labels = [texts["columns"][column] for column in columns]
    return tag(
        "table",
        tag("thead", tag("tr", [
            tag("th", label, class_="c-" + column, scope="col", role="columnheader")
            for column, label in zip(columns, labels)], role="row"), role="rowgroup"),
        tag("tbody", [tag("tr", [
            tag("td" if at else "th", tag("span", label, class_="label", aria_hidden="true"),
                tag("div", cell),
                class_="c-" + column + (" empty" if cell == texts["none"] else ""),
                role="cell" if at else "rowheader", scope=None if at else "row")
            for at, (column, label, cell) in enumerate(zip(columns, labels, cells))], role="row")
            for cells in rows], role="rowgroup"), class_=name, role="table")


def _updates(state, words):
    """[(an item, one of its updates, the state of it)] for the table; the item is
    the update when that is None."""
    texts, found = words.texts, []
    for item in state["items"]:
        data = item["data"]
        if "state" in texts["kinds"][item["kind"]]:
            found.append((item, None, texts["kinds"][item["kind"]]["state"]))
        elif "updates" in data:
            found += [(item, each, texts["parts"]["ready" if merged else "system"])
                      for each, merged in system_updates(data)]
        elif "changes" in data:
            part = texts["parts"]["merged-minor" if item["data"].get("minor") else "merged"]
            found += [(item, each, part) for each in data["changes"]]
    return found


def _update(item, part, state, words, texts):
    """The row of an update."""
    facts, kind, data = words.of(item), texts["kinds"][item["kind"]], part or item["data"]
    name, what = words.component(data["name"])
    word, more = state
    colour = item["colour"]
    if part:
        old, new = part["from"], part["to"]
        facts.update({"from": old and words.version(old, None, part.get("package")),
                      "to": words.version(new, None, part.get("package"))})
    drawn = _state(colour if colour != "green" else UPDATE_SIGNS.get(word, "ring"), word,
                   "".join(fill_all(more, facts)))
    # what is open has its facts on the first page
    details = None if part or colour in OPEN else [
        _facts(_rows(kind, facts)) if kind.get("facts") else None,
        tag("p", _link(texts["news"], data["news"], name)) if data.get("news") else None]
    return [[tag("b", name), " ", tag("span", what, class_="quiet") if what else None],
            facts["from"] or texts["none"], facts["to"],
            facts.get("released") if not part else texts["none"],
            _folded(drawn, details) if details and any(details) else drawn]


def _next_run(machine, words, texts):
    if machine["next"]:
        return words.day(machine["next"], weekday=True)
    if machine["result"] in ("not-built", "off"):
        return texts["none"]
    return texts["onRelease" if machine["onRelease"] else "byHand" if machine["byHand"]
                 else "notKnown"]


def _machine(machine, words, texts):
    name, what = texts["machines"][machine["key"]]
    word, more = texts["results"][machine["result"]]
    if machine["result"] in ("fine", "on-purpose") and machine["colour"] not in (None, "green"):
        word, more = texts["colours"][machine["colour"]], texts["lastRunFine"]
    more = [more] if more else []
    if machine["running"]:
        more.append(texts["runningNow"])
    if machine["unfinished"]:
        more.append(texts["unfinished"].format(unfinished=words.day(machine["unfinished"])))
    # not looked up, not a job of its own, or it never ran
    last = {"off": texts["notKnown"], "not-known": texts["notKnown"],
            "not-built": texts["none"]}.get(machine["result"], texts["never"])
    return [[tag("b", name), " ", tag("span", what, class_="quiet")],
            words.day(machine["last"] or machine["unfinished"]) or last,
            _state("ring" if machine["result"] == "never" else machine["colour"] or "dash", word,
                   "".join(more)), _next_run(machine, words, texts)]


# --- what is in preparation ------------------------------------------------------------------
def _planned_changes(found, texts):
    """The changes of an update: POINTS in the open, and the others folded."""
    said, changes = texts["preparation"], found["changes"]
    if changes is None:
        return tag("p", texts["notKnown"])
    if not changes and not found["more"]:
        return tag("p", said["none"])
    rows = [tag("li", each["title"] or texts["notKnown"], " ", _link(
        "#%d" % each["number"], "%s/pull/%d" % (site.OURS, each["number"]), each["title"]))
            for each in changes]
    more = tag("p", fill(said["more"], {"count": found["more"]})) if found["more"] else None
    folded = rows[POINTS:]
    return [tag("ul", rows[:POINTS]) if rows else None,
            _folded(fill(said["further"], {"count": len(folded) + found["more"]}),
                    tag("ul", folded), more)
            if folded else more]


def _planned_components(found, state, words, texts):
    """The versions of the next cluster update: the ones on main, then the new ones."""
    merged, updates = found["merged"], found["updates"]
    if merged is None and not updates:
        return tag("p", texts["notKnown"])
    rows = [[tag("b", name), old or texts["none"], new,
             _state(UPDATE_SIGNS["Ready"], texts["preparation"]["merged"])]
            for name, old, new in _changes(merged or (), words)]
    items = {item["id"]: item for item in state["items"]}
    for each in updates or ():
        item = items[each["id"]]
        name, old, new, _, given = _update(
            item, None, texts["kinds"][item["kind"]]["state"], words, texts)
        rows.append([name, old, new, given])
    names = listed(texts, [words.component(name)[0] for name in found["unread"]])
    gaps = [text for there, text in (
        (merged is None, texts["preparation"]["mergedNotKnown"]),
        (updates is None, texts["updatesNotKnown"]),
        (names, "%s." % fill(texts["kinds"]["updates-not-known"]["title"], {"names": names})))
            if there]
    return [_table("updates", ("component", "from", "to", "state"), rows, texts)
            if rows else None if gaps else tag("p", texts["noUpdates"]),
            [tag("p", gap, class_="quiet") for gap in gaps]]


def _preparation(state, words, texts):
    """What is on the main branch and comes after the newest release (k4all#536)."""
    said, blocks = texts["preparation"], []
    for kind, found in state["inPreparation"].items():
        if kind == "minor" and found["changes"] == [] and not found["more"]:
            continue
        facts = [(texts["columns"]["kind"], ", ".join(texts["releaseKinds"][kind]))]
        parts = [(said["changes"], _planned_changes(found, texts))]
        if kind == "cluster":
            [machine] = [each for each in state["machines"] if each["key"] == "cluster"]
            facts.append((said["next"], _next_run(machine, words, texts)))
            waits = found["waits"]
            facts.append((said["waits"], texts["notKnown"] if waits is None else fill(said["asOf"], {
                "what": " ".join(said["waitsFor"][each] for each in waits["for"] or ["nothing"]),
                "day": words.day(waits["day"])})))
            parts.append((said["components"], _planned_components(found, state, words, texts)))
        blocks.append(tag("article", tag("h4", said[kind]), _facts(facts), [
            tag("div", tag("h5", name), tag("div", content), class_="part")
            for name, content in parts]))
    # the releases under it are as deep as this heading, so it is no part of them or they of it
    return tag("section", tag("h3", texts["headings"]["preparation"]),
               tag("p", said["note"], class_="quiet"), blocks, id="preparation",
               class_="preparation")


# --- the pages --------------------------------------------------------------------------------
def _page(state, texts, file, content, title=None, band=None):
    made = datetime.datetime.strptime(state["made"], "%Y-%m-%dT%H:%M:%SZ")
    if band is None:
        title, about = texts["pages"][file], texts["aboutPage"][file]
        band = [tag("h2", title, class_="condition"), tag("p", about, class_="lead")]
    return site.page(texts, made, title, content, list(texts["pages"].items()), file, band)


def today(state, texts):
    """index.html, from the state."""
    words, upcoming = Words(state, texts), _upcoming(state)
    updates = _updates(state, words)
    rows = [item for item, _, _ in updates]
    # an update that goes on by itself has its row, and needs no notice
    things = {key: [item for item in state["items"] if item is not upcoming
                    and item["colour"] in colours
                    and not (item in rows and item["colour"] == "green")]
              for key, colours in (("red", ("red",)), ("orange", ("orange",)),
                                   ("yellow", ("yellow", "green")))}
    counted = []
    for key, found in things.items():
        on_line = upcoming is not None and upcoming["colour"] == key
        counted.append((key, len(found) + on_line, "#" + (key if found else "upcoming"), None))
    counted.append(("updates", len(updates), "components.html", _by_state(updates, texts)))
    return _page(state, texts, "index.html", [
        _section(key, texts, tag("div", [_thing(item, words, texts) for item in found],
                                 class_="things" if key in OPEN else "things notes"))
        for key, found in things.items() if found], condition(state, texts), [
            _condition(state, texts, counted), _line(state, words, texts)])


def releases(state, texts):
    """releases.html"""
    words = Words(state, texts)
    rows = _releases(state, words, texts)
    return _page(state, texts, "releases.html", [
        _preparation(state, words, texts),
        tag("p", texts["upcomingNotKnown"], class_="quiet") if state["candidate"] is None else None,
        tag("ol", rows, class_="releases") if rows else tag("p", texts["notKnown"]),
        tag("p", texts["labNote"], class_="quiet") if rows else None])


def components(state, texts):
    """components.html"""
    words = Words(state, texts)
    updates = _updates(state, words)
    unread = [item for item in state["items"] if item["kind"].startswith("updates-not-known")]
    known = not unread and not any("upstream" in item["data"].get("facts", ())
                                   for item in state["items"])
    # what goes on by itself with more than one of them: when, and who starts it
    together = {item["id"]: item for item, part, _ in updates if part and item["colour"] == "green"}
    holds = [item["link"] for item, _, _ in updates if item["kind"] in ("on-hold", "hold-ends")]
    return _page(state, texts, "components.html", [
        _table("updates", ("component", "from", "to", "released", "state"),
               [_update(item, part, given, words, texts) for item, part, given in updates], texts)
        if updates else tag("p", texts["noUpdates"]) if known else None,
        # also next to a table: it has only what could be read
        None if known else [tag("p", fill(texts["kinds"][item["kind"]]["title"], words.of(item)) + ".",
                                class_="quiet") for item in unread]
        or tag("p", texts["updatesNotKnown"], class_="quiet"),
        tag("p", texts["holdNote"], " ", _link(_opens(holds[0], texts), holds[0]), class_="quiet")
        if holds else None,
        tag("section", tag("div", [_thing(item, words, texts) for item in together.values()],
                           class_="things notes")) if together else None])


def automation(state, texts):
    """automation.html"""
    words, others = Words(state, texts), state["otherIssues"]
    return _page(state, texts, "automation.html", [
        _table("machines", ("machine", "last", "result", "next"),
               [_machine(machine, words, texts) for machine in state["machines"]], texts),
        tag("p", texts["clockNote"], class_="quiet"),
        tag("p", fill(texts["otherIssues"], {"count": others}), " ", _link(
            texts["otherTickets"], site.OURS + "/labels/ready-for-human"), class_="quiet")
        if others else None])


PAGES = {"index.html": today, "releases.html": releases, "components.html": components,
         "automation.html": automation}


def pages(state, texts):
    """{file: content} of the site."""
    return {file: make(state, texts) for file, make in PAGES.items()}
