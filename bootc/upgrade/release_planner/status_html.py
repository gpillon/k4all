# SPDX-License-Identifier: GPL-3.0-or-later
"""Today's page of the status site (k4all#394), made from the state that
status.py wrote and the sentences of status_texts.py. It decides nothing: a
colour, an order or a link comes from the state. site.py has the layout."""

import datetime
import string

from release_planner import site
from release_planner.site import tag

# The facts of an item that are days. Everything else is shown as it is.
DAYS = ("asks", "checked", "counts", "end", "ended", "first", "last", "later", "next", "redFrom",
        "released", "since", "sinceReady", "skipped", "until")
# These have tests: when nothing is known of them, the page says that.
TESTED = ("stopped", "candidate-lab", "candidate-no-lab", "candidate-ready", "candidate-big",
          "candidate-person", "pull", "pull-failed", "pull-held", "pull-stuck")
# Their steps are how to write down that a security problem does not matter.
SECURITY = ("security-unsure", "security-part", "system-soon", "system-due", "system")
FEW = 3         # so many green lines are not folded
NAMED = 5       # so many changes of a release are named
TITLE = 120     # characters of a title from outside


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
        """The version that people know: the application's, when its package has
        numbers of its own."""
        words = {"version": version.removeprefix("v"), "app": app and app.removeprefix("v")}
        form = "both" if app else "package" if package else "plain"
        return self.texts["versions"][form].format(**words)

    def of(self, item):
        """{fact: words} of an item."""
        texts, data = self.texts, item["data"]
        words = {}
        for key, value in data.items():
            if isinstance(value, str):
                words[key] = self.day(value) if key in DAYS else value
            elif isinstance(value, int) and not isinstance(value, bool):
                words[key] = value
        # a day to wait for is easier with its weekday
        words["next"] = self.day(data.get("next"), weekday=True)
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
            words["missing"] = listed(texts, [texts["facts"][name] for name in data["facts"]])
        if item["kind"] == "stopped":
            words["stoppedWhy"], words["stoppedDo"] = texts["stopped"][data["why"]]
        if item["kind"] == "candidate-runs":
            words["stepNow"] = fill(texts["stepNow"][data["step"]], words)
        if item["kind"] == "run-failed":
            words["noQuestion"] = texts["noQuestion"] if data["asked"] is False else None
        if item["kind"] == "late":
            words["never"] = None if data["last"] else texts["never"]
        if item["kind"] == "pull-runs":
            words[data["why"]] = texts[data["why"]]     # merges or testing
        if item["kind"] == "candidate-not-known":
            words["unsure"] = texts["unsure"][data["why"]]
        if item["kind"] in ("candidate-lab-waits", "candidate-no-lab"):
            words["noResult"] = texts["noResult"]["stuck" if data["stuck"] else "waits"]
            words["runsNow"] = texts["runsNow"] if data["step"] == "lab" else None
            words["labDo"] = texts["labDo"]["now" if data["step"] == "lab" else "none"]
        if item["kind"] == "candidate-ready":
            words["labDone"] = texts["labDone"][data["lab"]]
        if data.get("untested") is not None:
            self._untested(data, words)
        if "updates" in data:
            words.update(self._system(data))
        if "changes" in data:
            names = _changes(data["changes"], self)
            words.update(changes=listed(texts, names), count=len(names))
        if "entries" in data:
            words["lists"] = listed(texts, [texts["listOf"][name] for name in sorted(
                {entry["name"] for entry in data["entries"]})])
        if item["kind"] == "pull-stuck":
            words["stuck"] = texts["stuck"][data["why"]]
        if item["kind"] == "pull-held":
            words["stopped"] = " ".join(texts["held"][stop] for stop in data["stops"])
        if item["kind"] == "no-result":
            following = next(each["next"] for each in self.state["machines"]
                             if each["key"] == item["machine"])
            words["nextRun"] = fill(texts["nextRun"], {"next": self.day(following, weekday=True)})
        return words

    def part(self, data):
        """A component that has a security problem, and what repairs it."""
        words = {"name": self.component(data["name"])[0], "version": self.version(data["from"]),
                 "fixed": data["to"] and self.version(data["to"])}
        return " ".join(fill_all(self.texts["part"], words))

    def _untested(self, data, words):
        """The parts that only a person tests, each said once."""
        texts = self.texts["untested"]
        names = {self.texts["testedAs"].get(name) or self.component(name)[0]
                 for name in data["untested"]}
        facts = {"names": listed(self.texts, sorted(names))}
        words["alsoYou"] = fill(texts["alsoYou"], facts)
        words["untestedWhy"] = fill(texts["why"], facts) or texts["whyNot"]
        words["untestedDo"] = fill(texts["do"], facts) or texts["doNot"]
        words["thenDo"] = texts["command"] if data.get("command") \
            else texts["form"].format(version=data["version"])

    def _system(self, data):
        texts, high = self.texts, data["high"]
        total = sum(high.values())
        one = 0 if total == 1 else 1
        found = listed(texts, [texts["highIn"][name][one].format(count=high[name])
                               for name in sorted(high)])
        named, ready = ([
            "%s %s" % (self.component(each["name"])[0], self.version(each["to"]))
            for each in data[key]] for key in ("updates", "ready"))
        facts = {"count": len(ready), "ready": listed(texts, ready),
                 "sinceReady": self.day(data["sinceReady"])}
        return {
            # each version once
            "system": listed(texts, [each for each in named if each not in ready]),
            "brings": listed(texts, ready + [each for each in named if each not in ready]),
            "systemTitle": fill(texts["systemTitle"]["high" if high else "ready" if ready
                                                     else "soon"],
                                {"count": total if high else len(ready)}),
            "readyOnes": fill(texts["ready"], facts),
            "starts": texts["starts"]["itself" if data["byItself"] else "person"],
            "highs": fill(texts["highs"], {"found": found, "count": total,
                                           "checked": self.day(data["checked"])}),
        }

    def _update(self, data):
        texts, app = self.texts, data["app"] or {}
        name, what = self.component(data["name"])
        to = self.version(data["to"], app.get("to"), data["package"])
        return {
            "update": "%s %s" % (name, to), "to": to, "what": what, "key": data["name"],
            "from": self.version(data["from"], app.get("from"), data["package"]),
            "also": listed(texts, [version.removeprefix("v") for version in data["also"]]),
            "line": fill(texts["line"], {"first": self.day(data.get("first"))}),
            "whys": " ".join(texts["why"][why] for why in data.get("why", ())),
            "overdueFrom": self.day(data["redFrom"]) if data.get("overdue") else None,
            "askUntil": None if data.get("overdue") else self.day(data.get("redFrom")),
        }


def answer(state, texts):
    """The answer to "does it need you?"."""
    colours = [item["colour"] for item in state["items"]]
    if state["answer"] != "needs-you":
        return fill(texts["answers"][state["answer"]], {"count": colours.count("yellow")})
    counts = [fill(texts["counts"][colour], {"count": colours.count(colour)})
              for colour in ("red", "orange") if colour in colours]
    return texts["yes"].format(counts=", ".join(counts))


# --- parts -----------------------------------------------------------------------------------
def _mark(symbol, colour=None):
    """A symbol; the words next to it say the same."""
    return tag("span", symbol, class_=" ".join(filter(None, ("mark", colour))), aria_hidden="true")


def _tests(rows, texts):
    """The results of tests: one line when all passed, else each with a symbol
    and a word."""
    if not rows:
        return tag("p", texts["testsNotKnown"])
    named = []
    for row in rows:
        known = texts["tests"].get(row["name"], row["name"])
        if row["name"] == "upgrade":
            known = known[0].format(**{"from": row["from"]}) if row["from"] else known[1]
        named.append((known, row["result"]))
    if all(result == "passed" for _, result in named):
        return tag("p", texts["allPassed"].format(names=", ".join(name for name, _ in named)))
    lines = []
    for name, result in named:
        symbol, word = texts["testResults"][result]
        lines.append(tag("li", _mark(symbol), "%s: %s" % (name, word)))
    return [tag("p", texts["tested"]), tag("ul", lines)]


def _buttons(item, title, texts):
    """The choices, as links to GitHub. One without its link is not there."""
    given = [name for name in ("accept", "later", "no") if name in item["choices"]]
    if not given:
        return None
    return [
        tag("p", [tag("a", texts["choices"][name],
                      tag("span", ": " + title, class_="unseen"),
                      class_="button first" if name == "accept" else "button",
                      href=item["choices"][name])
                  for name in given], class_="buttons"),
        tag("p", texts["buttons"], " ", texts["accept"] if "accept" in given else None,
            class_="quiet")]


def _ai(item, texts):
    if not item["ai"]:
        return None
    return tag("blockquote", tag("strong", texts["ai"]), " ", item["ai"], class_="ai")


def _sentences(item):
    """The key of its sentences: the ones of its kind, or of a special case."""
    if item["data"].get("before"):
        return "weekly-before"
    if item["kind"] == "lab-release" and item["data"]["newest"]:
        return "lab-release-image"
    if item["kind"] == "no-result" and item["machine"] == "lab":
        return "no-result-lab"
    return item["kind"]


def _card(item, words, texts):
    """A red, orange or yellow item."""
    kind, facts = texts["kinds"][_sentences(item)], words.of(item)
    title = fill(kind["title"], facts)
    choices, link, go = item["choices"], item["link"], kind.get("go", texts["go"])
    do = fill_all(kind.get("do", ()), facts)
    if item["kind"] == "decision":
        go = texts["todayHolds" if "/blob/" in link else "todayIssue"]
        if len(choices) < 3:
            do.append(texts["today"])
        else:
            link = None
    elif item["kind"] == "stopped" and item["data"]["why"] == "held":
        go = texts["todayIssue" if "/issues/" in link else "heldRuns"]
    elif item["kind"] == "pull":
        link = None         # its button goes there
    elif item["kind"] in ("security-unsure", "security-part") or (
            item["kind"] == "system-soon" and item["data"]["high"]):
        go = texts["highGo"]
    elif item["kind"] in ("candidate-lab-waits", "candidate-no-lab") and "/runs/" in link:
        go = texts["labRun"]
    tests = None
    if item["kind"] == "decision" and not item["tests"]:
        tests = tag("p", texts["notTested"])
    elif item["tests"] or item["kind"] in TESTED:
        tests = _tests(item["tests"], texts)
    news, check = item["data"].get("news"), item["data"].get("check")
    said = [tag("p", text) for text in fill_all(kind["say"], facts)]
    listed_as = [(_short(entry["title"]), entry["link"])    # a title from outside
                 for entry in item["data"].get("entries", ())] + [
                     (words.part(part), part["link"]) for part in item["data"].get("parts", ())]
    if listed_as:
        said.insert(1, tag("ul", [tag("li", tag("a", text, href=to)) for text, to in listed_as]))
    return tag(
        "article",
        tag("h3", _mark(texts["colours"][item["colour"]][0], item["colour"]), title),
        said,
        tag("p", tag("a", texts["news"], href=news)) if news else None,
        _ai(item, texts), tests,
        tag("p", tag("strong", texts["do"]), " ", " ".join(do)) if do else None,
        tag("p", tag("code", item["data"]["command"])) if item["data"].get("command") else None,
        _buttons(item, title, texts),
        tag("p", tag("a", go, href=link)) if link else None,
        tag("p", tag("a", texts["highGo"], href=check)) if check else None,
        tag("p", tag("a", texts["highSteps" if item["kind"] in SECURITY else "stepsLink"],
                     href=item["data"]["steps"]))
        if item["data"].get("steps") else None,
        class_="card " + item["colour"])


def _green(items, words, texts):
    """The green items: a list for each kind."""
    groups = {}
    for item in items:
        kind, facts = texts["kinds"][item["kind"]], words.of(item)
        heading = fill(kind["group"], facts) or kind["group"].partition(" {")[0]
        note = " ".join(text if text.endswith((".", "?", "!", "…")) else text + "."
                        for text in fill_all(kind["note"], facts))
        # what one can do about them all, and where
        hint = [tag("p", kind["hint"], " ", tag("a", kind["go"], href=item["link"]))] \
            if "hint" in kind else []
        groups.setdefault(heading, (hint, []))[1].append(tag(
            "li", tag("strong", fill(kind["title"], facts)), ": " if note else None, note,
            _ai(item, texts)))
    return [[tag("h3", heading), hint, tag("ul", lines, class_="rows")]
            for heading, (hint, lines) in groups.items()]


def _items(state, words, texts):
    """A section for each colour that is there, the worst first."""
    sections = []
    for colour in ("red", "orange", "yellow", "green"):
        items = [item for item in state["items"] if item["colour"] == colour]
        if not items:
            continue
        symbol, meaning = texts["colours"][colour]
        if colour == "green":
            content = _green(items, words, texts)
            if len(items) > FEW:
                content = tag("details", tag("summary", texts["folded"].format(count=len(items))),
                              content, class_="more")
            content = tag("div", content, class_="card green")
        else:
            content = [_card(item, words, texts) for item in items]
        sections.append(tag("section", tag("h2", _mark(symbol, colour), " ", meaning), content))
    return sections


def _latest(state, words, texts):
    latest, candidate = state["latest"], state["candidate"]
    if latest:
        version = latest["version"]
        out = tag("p", tag("strong", texts["latest"].format(
            version=version, date=words.day(latest["date"]))), " ",
            tag("a", texts["notes"], href="%s/releases/tag/%s" % (site.OURS, version)))
    else:
        out = tag("p", texts["notKnown"])
    if candidate is None:
        coming = tag("p", texts["candidateNotKnown"])
    elif candidate["version"] is None:
        coming = tag("p", texts["noCandidate"])
    elif not candidate["steps"]:
        coming = tag("p", texts["candidate"].format(version=candidate["version"]))
    else:
        steps = []
        for each in candidate["steps"]:
            symbol, word = texts["marks"][each["mark"]]
            name = each["step"]
            if name == "thursday" and not candidate["byItself"]:
                name = "yes"
            steps.append(tag("li", _mark(symbol, "red" if each["mark"] == "stopped" else None),
                             "%s: %s" % (texts["steps"][name], word)))
        coming = [tag("h3", texts["candidate"].format(version=candidate["version"])),
                  tag("ol", steps)]
    return tag("section", tag("h2", texts["latestTitle"]),
               tag("div", out, coming, class_="card plain"))


def _machine(machine, words, texts):
    name, what = texts["machines"][machine["key"]]
    said = []
    if machine["last"] and machine["result"] not in ("off", "not-known"):
        said.append(texts["last"].format(last=words.day(machine["last"])))
    said.append(texts["results"][machine["result"]])
    if machine["unfinished"]:
        said.append(texts["unfinished"].format(unfinished=words.day(machine["unfinished"])))
    if machine["running"]:
        said.append(texts["results"]["running"])
    if machine["next"]:
        said.append(texts["next"].format(next=words.day(machine["next"], weekday=True)))
    elif machine["result"] not in ("not-built", "off"):
        said.append(texts["onRelease" if machine["onRelease"] else "byHand" if machine["byHand"]
                          else "nextNotKnown"])
    symbol = texts["colours"][machine["colour"]][0] if machine["colour"] else texts["noColour"]
    return tag("li", _mark(symbol, machine["colour"]), tag("strong", name), " ",
               tag("span", what, class_="quiet"), tag("br"), " ".join(said))


def _changes(changes, words):
    """The names of what changed. A part can have two numbers, of its package and
    of the application in it: they are one name."""
    found = {}
    for each in changes:
        name = words.component(each["name"])[0]
        found.setdefault(name, {})["package" if each["package"] else "app"] = each["to"]
    names = []
    for name, numbers in found.items():
        package, app = numbers.get("package"), numbers.get("app")
        version = words.version(package, app, package=True) if package else words.version(app)
        names.append("%s %s" % (name, version))
    return names


def _release(release, words, texts):
    version, changes = release["version"], release["changes"]
    if changes is None:
        changed = texts["changesNotKnown"]
    elif not changes:
        changed = texts["nothingChanged"]
    else:
        names = _changes(changes, words)
        said = listed(texts, names) if len(names) <= NAMED + 1 else texts["more"].format(
            first=", ".join(names[:NAMED]), count=len(names) - NAMED)
        changed = texts["changed"].format(changes=said)
    return tag(
        "article",
        tag("h3", texts["historyDate"].format(version=version, date=words.day(release["date"]))),
        tag("p", tag("strong", texts["withdrawn"])) if release["withdrawn"] else None,
        tag("p", texts["releaseKinds"][release["kind"]]) if release["kind"] else None,
        tag("p", changed),
        _tests(release["tests"], texts),
        tag("p", texts["by"].get(release["by"], texts["byNotKnown"]), " ",
            tag("a", texts["notes"], tag("span", ": " + version, class_="unseen"),
                href="%s/releases/tag/%s" % (site.OURS, version))),
        class_="card plain")


def today(state, texts):
    """index.html, from the state."""
    words, said = Words(state, texts), answer(state, texts)
    others = state["otherIssues"]
    content = [
        tag("div", tag("p", _mark(texts["colours"][state["colour"]][0], state["colour"]),
                       texts["question"], class_="question"),
            tag("h1", said, id="answer", data_old=texts["oldAnswer"]),
            class_="card answer " + state["colour"]),
        _items(state, words, texts),
        _latest(state, words, texts),
        tag("section", tag("h2", texts["machinesTitle"]),
            tag("ul", [_machine(machine, words, texts) for machine in state["machines"]],
                class_="card plain rows")),
        tag("section", tag("h2", texts["historyTitle"]),
            [_release(release, words, texts) for release in state["history"]]
            if state["history"] else tag("p", texts["notKnown"]),
            tag("p", texts["labNote"], class_="quiet")),
        tag("p", fill(texts["otherIssues"], {"count": others}), " ",
            tag("a", texts["otherLink"], href=site.OURS + "/labels/ready-for-human"),
            class_="quiet") if others else None,
    ]
    made = datetime.datetime.strptime(state["made"], "%Y-%m-%dT%H:%M:%SZ")
    return site.page(texts, made, said, content)
