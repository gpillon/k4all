#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""The short texts of an AI on the status page (k4all#397), in three steps. Each is
a step of another job of status-page.yaml, and hands DIR to the next:

    ai-texts.py ask SITE DIR    puts the texts that are kept on the pages in SITE,
                                and writes DIR/kept.json, and DIR/asks.json when a
                                text is missing. Reads GitHub's API (GH_TOKEN with
                                actions: read). TRIAL=true: one question more, whose
                                answer is only in the summary of the run. It is asked
                                also while the texts are off (perMonth: 0)
    ai-texts.py call DIR        asks the AI service, and writes DIR/answers.json.
                                Nothing else is in that job
    ai-texts.py keep SITE DIR ANSWERS
                                checks ANSWERS/answers.json, and puts the good ones
                                on the pages and in DIR/kept.json. ANSWERS is what
                                the job with the AI left: nothing else in it is read

release_planner/ai_texts.py has the rules, ai_services.py the services, and
ai-texts.yaml the settings. An AI only adds text to pages that are complete
without it, so what goes wrong here is a line in the summary and exit 0. SITE is
written at the end of a step, or not at all.

The texts are kept in the artifact ai-texts of the last run of the page, with the count
of the month's questions. The first run of all leaves an empty one and asks nothing. When
a run of the month left a count and it cannot be read, no run asks anything until it can be
read, or until the next month: the count never starts at 0 again. So a store that is lost
each time costs nothing.
"""

import datetime
import io
import json
import os
import subprocess
import sys
import urllib.parse
import zipfile

import yaml

import ai_services
import github_api
from release_planner import REPO, ai_texts, status_texts
from release_planner.site import place

REPOSITORY = os.environ.get("GITHUB_REPOSITORY") or "gpillon/k4all"
MANIFEST = "bootc/overlay/usr/local/share/k4all-release.yaml"
MOST = 60_000_000       # bytes of a log or of an artifact
USES = 2000             # characters of k4all's own settings of a component
TRIAL = "trial"
TRIAL_NOTES = ("Breaking changes: the setting `proxy.legacyMode` is removed. Installations that set "
               "it have to use `proxy.mode` before the update. The default log level is now `warn`. "
               "Fixes: a memory leak in the controller.")


def say(line):
    """One line for the log and for the summary of the run."""
    print(line)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as fh:
            fh.write(line + "\n\n")


def read(*path):
    with open(os.path.join(*path), encoding="utf-8") as fh:
        return fh.read()


def write(content, *path):
    """The whole file, or the one that was there."""
    path = os.path.join(*path)
    with open(path + ".part", "w", encoding="utf-8") as fh:
        fh.write(content)
    os.replace(path + ".part", path)


def put_on(site, state, texts):
    """The pages of SITE again, with ``texts`` at their items."""
    for name, content in (ai_texts.pages(state, texts) if texts else {}).items():
        write(content, site, place(name))


# --- GitHub ----------------------------------------------------------------------------
class InAHurry(github_api.Patience):
    """No text is worth waiting for the end of a rate limit."""

    def wait(self, seconds):
        raise github_api.RateLimited()


def get(path):
    return json.loads(github_api.gh_api(path, InAHurry()))


def download(path):
    """The bytes of an answer that is a file."""
    done = subprocess.run(("gh", "api", path), stdout=subprocess.PIPE, check=False, timeout=90)
    if done.returncode or len(done.stdout) > MOST:
        raise github_api.ApiError("%s: no file that can be read" % path)
    return done.stdout


def unpacked(path):
    """kept.json in the artifact, or None."""
    try:
        with zipfile.ZipFile(io.BytesIO(download(path))) as fh:
            return json.loads(fh.read("kept.json"))
    except (KeyError, ValueError, zipfile.BadZipFile):
        return None


def last_kept(today):
    """kept.json of the newest run that left one, however it ended: it may have asked. None:
    nobody asked anything in this month, so the count starts at 0. Lost: somebody may have.
    ApiError: nobody knows.

    Without a store that can be read, its age tells the two apart: an older one has no count
    of this month. Without any store, a run of the page that ended well in this month has
    left one. The first run of all has none before it."""
    base, month = "repos/%s/actions" % REPOSITORY, today.isoformat()[:7]
    # The order of the list is less than an hour off, and no hour has 100 pages. So the first
    # 100 rows, the most that GitHub gives at once, have the newest one.
    store = ai_texts.newest_store(get(base + "/artifacts?name=ai-texts&per_page=100")["artifacts"])
    if store:
        doc = None if store["expired"] else unpacked("%s/artifacts/%d/zip" % (base, store["id"]))
        if ai_texts.is_store(doc):
            return doc
        lost = store["created_at"][:7] >= month
    else:
        lost = get(base + "/workflows/status-page.yaml/runs?branch=main&status=success"
                          "&created=%%3E%%3D%s-01&per_page=1" % month)["total_count"] > 0
    if lost:
        raise ai_texts.Lost()
    return None


def notes(want, settings):
    """The question about the release notes of an update, or None."""
    texts = []
    for tag in ai_texts.tags_to_read(want):
        try:
            texts.append("%s\n%s" % (tag, get("repos/%s/releases/tags/%s" % (
                want["repository"], urllib.parse.quote(urllib.parse.unquote(tag), safe="")))["body"]
                or ""))
        except github_api.RateLimited:
            raise
        except github_api.ApiError:
            continue        # not each line has a release for its first version
    text = ai_texts.readable_notes(texts, settings["limits"]["notes"])
    if len(text) < 80:
        return None
    pinned = yaml.safe_load(read(REPO, MANIFEST))["spec"]["components"].get(want["name"], {})
    uses = {name: pinned[name] for name in ("values", "helmArgs") if name in pinned}
    name, what = status_texts.EN["components"].get(want["name"], (want["name"], ""))
    return ai_texts.question(
        dict(want, name=name), key_of_notes(want),
        {"releaseNotes": text, "k4allUses": ai_texts.fit(json.dumps(uses), USES)},
        what=what and " (%s)" % what)


def key_of_notes(want):
    return "notes:%s:%s:%s" % (want["name"], want["from"], want["to"])


def log(want, job, settings):
    """The question about the log of a job that failed."""
    text = download("repos/%s/actions/jobs/%d/logs" % (REPOSITORY, job["id"]))
    step = next((step["name"] for step in job["steps"] if step["conclusion"] == "failure"),
                "not known")
    return ai_texts.question(want, "log:%d" % job["id"], {"log": ai_texts.excerpt(
        text.decode("utf-8", "replace"), settings["limits"]["log"])}, job=job["name"], step=step)


def find(want, settings):
    """(the key of a text, the function that makes its question), or (None, None)
    when there can be none."""
    if want["kind"] == "notes":
        return key_of_notes(want), lambda: notes(want, settings)
    job = ai_texts.failed_job(get("repos/%s/actions/runs/%d/jobs?filter=latest&per_page=100" % (
        REPOSITORY, want["run"]))["jobs"])
    return ("log:%d" % job["id"], lambda: log(want, job, settings)) if job else (None, None)


# --- the steps -------------------------------------------------------------------------
def ask(site, folder, today):
    settings, state = ai_texts.settings(), json.loads(read(site, "status.json"))
    try:
        doc = last_kept(today)
    except ai_texts.Lost:
        say("AI texts: nothing is asked, also no trial, until the count of this month's questions can be "
            "read, or until the next month starts a new one. A run of this month left a count, and this "
            "run could not read it.")
        return
    kept = ai_texts.Kept(today, settings["limits"], settings["keepDays"], doc)
    texts, asks = {}, []
    for want in ai_texts.wanted(state):
        try:
            key, make = find(want, settings)
            text = key and kept.see(key)
            if text:
                texts[want["item"]] = text
            elif key and doc is not None and len(asks) < settings["limits"]["perRun"] \
                    and kept.may_ask(key):
                question = make()
                if question:
                    kept.ask(key)
                    asks.append(question)
        except (github_api.ApiError, subprocess.SubprocessError, ValueError, KeyError) as exc:
            say("AI texts: nothing for `%s`: %s." % (want["item"], type(exc).__name__))
    if os.environ.get("TRIAL") == "true":
        key = "%s:%s" % (TRIAL, os.environ.get("GITHUB_RUN_ID", "0"))
        if kept.may_try():
            kept.ask(key)
            asks.append(ai_texts.question(
                {"item": None, "kind": "notes", "name": "Example", "from": "1.4.2", "to": "2.0.0"},
                key, {"releaseNotes": TRIAL_NOTES, "k4allUses": "{}"}, what=""))
    os.makedirs(folder, exist_ok=True)
    if asks:
        write(ai_texts.as_json(asks), folder, "asks.json")
    write(ai_texts.as_json(kept.doc()), folder, "kept.json")
    put_on(site, state, texts)
    most = settings["limits"]["perMonth"]
    say("AI texts: %d kept ones on the page, %d to ask for, %s.%s" % (
        len(texts), len(asks), "%d of %d questions of this month used" % (kept.months[kept.month], most)
        if most else "new texts are off (perMonth: 0)",
        "" if doc is not None else " There was no store, so this run leaves one."))
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as fh:
            fh.write("kept=true\nasks=%s\n" % ("true" if asks else "false"))


def call(folder):
    settings, rows = ai_texts.settings(), []
    asks = json.loads(read(folder, "asks.json"))[:settings["limits"]["perRun"] + 1]
    try:
        service, why = ai_services.service(settings), ""
    except ai_services.NotSetUp as exc:
        service, why = lambda _: ai_services.Answer("no access"), " (%s)" % exc
    say("AI service: %s, model %s%s." % (settings["kind"], settings["model"], why))
    total = 0
    for each in asks:
        answer = service(each)
        money = ai_texts.cost(settings, answer.read, answer.written)
        total += money
        rows.append({"key": each["key"], "outcome": answer.outcome, "text": answer.text})
        say("- `%s`: %s%s. %s." % (
            each["key"], answer.outcome, " (%s)" % answer.detail if answer.detail else "",
            "%d tokens read, %d written, %.4f dollars" % (answer.read, answer.written, money)
            if answer.read or answer.written else "The service told no use"))
    say("Cost of this run: %.4f dollars, with the prices in %s." % (total, ai_texts.SETTINGS))
    write(ai_texts.as_json(rows), folder, "answers.json")


def keep(site, folder, left, today):
    settings, state = ai_texts.settings(), json.loads(read(site, "status.json"))
    asks = {each["key"]: each for each in json.loads(read(folder, "asks.json"))}
    kept = ai_texts.Kept(today, settings["limits"], settings["keepDays"],
                         json.loads(read(folder, "kept.json")))
    try:
        found = ai_texts.answers(read(left, "answers.json"), asks)
    except (OSError, ValueError):
        found = {}
        say("AI texts: the job that asks left no answers.")
    texts = {}
    for key, (outcome, text) in found.items():
        became = kept.answer(key, outcome, text)
        say("- `%s`: %s" % (key, became))
        if became == "text":
            if asks[key]["item"] is None:
                say("  The answer to the trial: %s" % kept.texts[key]["text"])
            else:
                texts[asks[key]["item"]] = kept.texts[key]["text"]
    put_on(site, state, texts)
    kept.texts = {key: entry for key, entry in kept.texts.items() if not key.startswith(TRIAL)}
    write(ai_texts.as_json(kept.doc()), folder, "kept.json")
    os.remove(os.path.join(folder, "asks.json"))


def main(argv):
    today = datetime.datetime.now(datetime.timezone.utc).date()
    steps = {"ask": (2, lambda *names: ask(*names, today)), "call": (1, call),
             "keep": (3, lambda *names: keep(*names, today))}
    if len(argv) < 1 or argv[0] not in steps or len(argv) - 1 != steps[argv[0]][0]:
        print(__doc__, file=sys.stderr)
        return 2
    try:
        steps[argv[0]][1](*argv[1:])
    except Exception as exc:    # whatever it is, the pages are there without a text
        say("AI texts: no text from the step `%s`: %s." % (argv[0], type(exc).__name__))
        print("%s: %s" % (type(exc).__name__, exc), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
