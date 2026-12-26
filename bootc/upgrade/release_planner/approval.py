# SPDX-License-Identifier: GPL-3.0-or-later
"""The maintainer's yes to a release that waits for it, today a minor (k4all#434).
Used by `promote`, `approval-request` and `approval-text`.

approval.yaml asks with GitHub's review of a deployment: a job in the environment
ENVIRONMENT starts only when one of its required reviewers approved it. The click
stands for one thing, "the maintainer said yes", and for one release as it was
shown: BOUND. It makes nothing green. The promotion asks all its questions again
after it, and compares.

GitHub has three traps, and each rule here is about one of them
(docs.github.com, "Deployments and environments", "Managing environments", "Re-running
workflows and jobs"):

  - a job in an environment without protection runs at once, and an environment that
    is not there is made without any. So nobody is asked before the protection was
    read, and the job that writes looks whether somebody approved this very run
  - a request waits up to 30 days, and the release goes on living. So the click is
    compared with the facts of its own moment
  - the reviews are of a run and not of one of its attempts, and they have no time.
    So a re-run asks and promotes nothing (approval.yaml), and a rejection has the day
    on which the first attempt ended

A rejection is a decision and no fault: nothing is red for it. The issue of the
promotion stays open for what a person can do next (`person` in the verdict).

Only one candidate may wait (promotion.py). So a minor that waits, or was rejected,
keeps every patch from its promotion. A block is no way out: no node can go past a
blocked minor. It can be given up (given_up.py): then a patch of the stream before it can
go out, and the next minor takes its place. The texts here say it.

Facts, written by promote-facts.sh:

  approval/environment.json   {name, can_admins_bypass, protection_rules: [{type,
                              reviewers}]}, or null when GitHub does not have it
  approval/requests/runs.json the runs that left a request, [{id, path, event,
                              head_branch, status, created_at, updated_at,
                              html_url, own}], each as its first attempt was. own: it
                              is the run that fetched the facts
  approval/requests/ID-request.json   what that run asked for: request_of()
  approval/requests/ID-reviews.json   its reviews, [{state, by, environments: [name]}].
                              by: GitHub's type of the reviewer. An app can approve too
  TAG/commit.json             {"sha": the commit of the tag}
"""

import collections
import re

from release_planner import candidates, given_up, one_line, results
from release_planner.facts import FactError

ENVIRONMENT = "release-approval"
WORKFLOW = ".github/workflows/approval.yaml"
EVENTS = ("schedule", "workflow_dispatch")
ASK = "gh workflow run approval.yaml"       # as a person does it
DOCS = "docs/releasing.md, \"Approving a minor\""
DAYS = 30           # GitHub ends a run that waited longer
REMEMBERED = 90     # days that GitHub keeps a request: retention-days in approval.yaml

# What the click stands for, and what a reason calls it.
BOUND = {"version": "the release", "latest": "the Latest release", "commit": "the commit of its tag",
         "assets": "its files", "results": "the results of its tests",
         "notTested": "what was not tested"}
FILES = ("version", "commit", "assets")

# The state of the request for a minor. NOT_YET: a check is red or missing, or the
# release is not a day old. DUE: the next run of approval.yaml asks. NOT_SET_UP:
# nobody can be asked.
NOT_YET, DUE, WAITING, REJECTED, NOT_SET_UP = (
    "not-yet", "due", "waiting", "rejected", "not-set-up")
ENDED = "ended"     # of a run: nobody can answer it any more
APPROVED = "approved"

# day: of the request, or of its rejection. own: the run that reads the facts.
# answer: APPROVED, REJECTED or None.
Asked = collections.namedtuple("Asked", "id url day state own answer request")


def state(word, asked=None, why=None, request=None):
    """The field `approval` of a decision."""
    return {"state": word, "run": asked and asked.url, "since": asked and asked.day, "why": why,
            "request": request}


# --- the facts ---------------------------------------------------------------------
def commit_of(facts, version):
    name = "%s/commit.json" % version
    commit = facts.json(name)
    if not isinstance(commit, dict) or not re.fullmatch(r"[0-9a-f]{40}", str(commit.get("sha"))):
        raise FactError("%s is not a commit" % name)
    return commit["sha"]


def not_protected(facts):
    """Why a job in the environment could start without a person, or None.
    FactError when nobody can tell."""
    name = "approval/environment.json"
    environment = facts.json(name)
    if environment is None:
        return "the environment %s is not there, or this workflow may not read it" % ENVIRONMENT
    try:
        reviewers = [one for rule in environment["protection_rules"]
                     if rule["type"] == "required_reviewers" for one in rule["reviewers"]]
        bypass = environment["can_admins_bypass"]
        if environment["name"] != ENVIRONMENT or not isinstance(bypass, bool):
            raise TypeError
    except (KeyError, TypeError):
        raise FactError("%s is not an environment of GitHub's API" % name) from None
    if not reviewers:
        return "the environment %s has no required reviewer" % ENVIRONMENT
    if bypass:
        return "in the environment %s an administrator can go on without a review" % ENVIRONMENT
    return None


def _answer(reviews):
    """What the reviewers of the environment said. One no is a no, and only a person
    can say yes."""
    said = {review["state"] for review in reviews if ENVIRONMENT in review["environments"]
            and (review["state"] != APPROVED or review["by"] == "User")}
    return next((word for word in (REJECTED, APPROVED) if word in said), None)


def requests(facts):
    """[Asked], the newest first. A run of another workflow, or one that is not on
    main, asked for nothing, whatever its artifact is called. FactError."""
    rows, found = facts.json("approval/requests/runs.json"), []
    try:
        if not isinstance(rows, list):
            raise TypeError
        for row in rows:
            if row["path"] != WORKFLOW or row["head_branch"] != "main" or row["event"] not in EVENTS:
                continue
            number = int(row["id"])
            request = facts.json("approval/requests/%d-request.json" % number)
            said = _answer(facts.json("approval/requests/%d-reviews.json" % number))
            found.append(Asked(
                number, row["html_url"],
                row["updated_at" if said == REJECTED else "created_at"][:10],
                REJECTED if said == REJECTED else
                ENDED if row["status"] == "completed" else WAITING,
                row["own"], said, request if isinstance(request, dict) else {}))
    except (KeyError, TypeError, ValueError, AttributeError):
        raise FactError("the requests for approval are not runs of GitHub's API") from None
    return sorted(found, key=lambda asked: asked.id, reverse=True)


# --- before the click ----------------------------------------------------------------
def request_of(facts, version, latest, published, found, lines, not_tested):
    """What a request asks for and shows. ``found``: the assets and the results, as
    the decision of a promotion has them. ``lines``: what else a person should know.
    ``not_tested``: what no test looked at, which the click is for too."""
    return {"version": version, "latest": latest, "commit": commit_of(facts, version),
            "assets": found["assets"], "results": found["results"], "published": published,
            "lines": lines, "notTested": not_tested, "trial": False}


def trial_of(latest, assets):
    """A request that can promote nothing, to see one: the release is Latest."""
    return {"version": latest, "latest": latest, "commit": None, "assets": assets, "results": [],
            "published": None, "lines": [], "notTested": [], "trial": True}


def _same(asked, request, fields=BOUND):
    return not asked.get("trial") and all(asked.get(field) == request[field] for field in fields)


def look(facts, request, ready):
    """(the state() of the request for ``request``, what to say of it). ``ready``:
    every check is green, and the release is a day old. A rejection counts without
    that too: a result that is gone does not take it back. The field `why` is a red
    reason. FactError."""
    version, asked = request["version"], requests(facts)
    # A run that sees its own yes here promoted nothing: approval.yaml, `report`.
    lost = next((one for one in asked if one.own and one.answer == APPROVED
                 and one.request.get("version") == version), None)
    if lost:
        return state(NOT_YET, None, "%s was approved, and nothing came of it: the job that promotes it "
                     "ended before it looked (%s). The next run of approval.yaml asks again"
                     % (version, lost.url)), "the answer was lost"
    last = next((one for one in asked if _same(one.request, request, FILES)), None)
    rejected = last and last.state == REJECTED
    if not ready and not rejected:
        return state(NOT_YET), (
            "approval.yaml asks when every check is green and the release is a day old")
    waits = next((one for one in asked if one.state == WAITING and _same(one.request, request)), None)
    problem = ready and not_protected(facts)
    if problem:
        why = ("%s is green, and nobody can be asked to approve it: %s. A job there would run "
               "without a yes. Set it up (%s)" % (version, problem, DOCS))
        return state(NOT_SET_UP, waits, why, request), "nobody can be asked"
    if waits:
        return state(WAITING, waits, None, request), (
            "the request of %s waits for an answer: %s" % (waits.day, waits.url))
    if rejected:
        return state(REJECTED, last, None, request if ready else None), (
            "%s was rejected on %s (%s), and stays a prerelease. Nobody is asked again for the same "
            "files. Until it is approved or given up, no patch is promoted, an urgent one included. "
            "What can be done: ask once more with `%s`, and approve it. Or give it up: then an urgent "
            "patch of the stream before it can go out, and the next minor, %s, takes its place "
            "(docs/releasing.md, \"%s\"). Do not block it: no node can go past a blocked minor (%s)"
            % (version, last.day, last.url, ASK, candidates.minor_after(version), given_up.DOCS, DOCS))
    return state(DUE, None, None, request), (
        "every check is green. The next run of approval.yaml asks for the approval")


# --- after the click --------------------------------------------------------------------
def not_approved(facts, request):
    """Why the review of this run does not stand for ``request``, what the promotion
    found now, or None. FactError."""
    asked = next((one for one in requests(facts) if one.own), None)
    if asked is None:
        raise FactError("this run asked nobody")
    version, problem = request["version"], not_protected(facts)
    if problem:
        return "%s: nobody approved it as it has to be: %s (%s)" % (version, problem, DOCS)
    if asked.answer != APPROVED:
        return "%s: %s" % (version, "it was rejected" if asked.answer == REJECTED else
                           "nobody approved it in this run")
    # A request that does not say what it is counts as a trial.
    if asked.request.get("trial") is not False:
        return "%s: the request was a trial, and a trial promotes nothing" % version
    other = [what for field, what in BOUND.items() if asked.request.get(field) != request[field]]
    if other:
        return ("%s is not what was approved: %s changed since the request. Nothing was promoted, and "
                "a new request comes with the next run of approval.yaml" % (version, " and ".join(other)))
    return None


# --- what the request shows ---------------------------------------------------------------
# One paragraph is one line: GitHub can show a line end as one.
TRIAL = """\
# A trial: nothing is published

This is how a request looks. {version} is the Latest release already, so either button changes nothing.

Open **Review deployments** on this page, tick `{environment}`, and press **Approve and deploy** or **Reject**.
"""
SHOWN = """\
# Approve {version}?

{version} is a minor release, published on {published}. Every check of its files is green, and it waits for a yes. Now {latest} is the Latest release.

Open **Review deployments** on this page, tick `{environment}`, then:

| Button | What it does |
|---|---|
| **Approve and deploy** | Every check is asked again. When all are green and nothing changed, {version} becomes the Latest release, and clusters are offered it. A node takes it by itself only with `autoAllow: minor` |
| **Reject** | {version} stays a prerelease, and no cluster is offered it. Nobody is asked again for these files, for {remembered} days from this request |

**Until {version} is approved or given up, no patch goes out, an urgent one included.** That is so while it waits, and also after **Reject**. There are two ways on. Approve it: after a rejection, ask once more with `{ask}`. Or give it up: then an urgent patch of the stream before it can go out, and the next minor, {next}, takes its place. ["{up}"]({url}/blob/main/docs/releasing.md#{part}) has the steps. Do not block it: no node can go past a blocked minor.

Do not approve from Friday 12:30 to Saturday 16:30 UTC: somewhere clusters update by themselves then. Without an answer the request ends after {days} days, and a new one comes.

[The release]({url}/releases/tag/{version}) | [Every change since {latest}]({url}/compare/{latest}...{version})
"""


def _cell(text):
    return one_line(text).replace("|", "/")


def _list(title, lines):
    return ["### %s\n\n%s" % (title, "\n".join("- " + one_line(line) for line in lines))] if lines else []


def _folded(title, text):
    return "<details><summary>%s</summary>\n\n%s\n\n</details>" % (title, text)


def markdown(request, notes, url):
    """The request, for the summary of the run. ``notes``: the text of the release.
    ``url``: the repository. ValueError when something of it cannot be shown."""
    try:
        if request["trial"]:
            return TRIAL.format(version=request["version"], environment=ENVIRONMENT)
        if not notes.strip():
            raise ValueError("the release has no text")
        files = "\n".join("| %s | %s |" % (_cell(name), digest.partition(":")[2])
                          for name, digest in sorted(request["assets"].items()))
        parts = [SHOWN.format(environment=ENVIRONMENT, days=DAYS, remembered=REMEMBERED, ask=ASK,
                              url=url, next=candidates.minor_after(request["version"]),
                              up=given_up.DOCS, part=given_up.DOCS.lower().replace(" ", "-"), **{
                     field: request[field] for field in ("version", "latest", "published")}),
                 results.tested(request["results"]).strip()]
        parts += _list("Not tested", request["notTested"])
        parts += _list("Also", request["lines"])
        # The text of the release is the last one: it can hide what comes after it.
        parts += [_folded("What exactly is approved", "The tag %s at commit %s, with these files:\n\n"
                          "| File | sha256 |\n|---|---|\n%s"
                          % (request["version"], request["commit"], files)),
                  _folded("The text of the release", notes.strip())]
        return "\n\n".join(part.strip("\n") for part in parts) + "\n"
    except (KeyError, TypeError, AttributeError) as exc:
        raise ValueError("the request is not the one of approval-request: %r" % exc) from None
