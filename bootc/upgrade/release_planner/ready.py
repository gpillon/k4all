# SPDX-License-Identifier: GPL-3.0-or-later
"""The updates that never ship by themselves, each ready for the maintainer: which ones
get a pull request of the release bot, and what it says (k4all#396). Used by
`ready-updates`; nothing here reads a file or the network, and nothing here merges.

A text says only what the facts say. What is not known has its own part.
"""

import calendar
import collections
import datetime
import re
import urllib.parse

from release_planner import answers, bot_branches, bot_owned, bumps, lab_gate, one_line
from release_planner.cluster_track import cell
from release_planner.holds import decision
from release_planner.policy import image_uses, read_steps

# One branch for each group of pins that move together, whatever the version: a newer
# version is then an update of the same pull request. It is never the branch of
# bot-owned, so nothing that merges by itself looks at it.
PREFIX = "bot/update/"
# Every update of one starts main's checks again, up to 90 minutes of kind-e2e and half
# an hour of tests, and so does every merge of one for the others. Two keep that small,
# and two are what one person decides in one go.
OPEN_AT_MOST = 2
# "Later" proposes the first day of a month that is at least so far away: a date that
# changed each day would change the text each day.
LATER_DAYS = 45
REASON = 500        # letters of what a check says: GitHub takes no text over 65536
CLASSES = ("cluster", "node", "minor")      # the later one wins, as in CONTRIBUTING.md
MOVES_WITH = "moves with "                  # how bumps.decide begins that reason
# How chart_pins begins a change of a CRD that is not additive: no other reason of it names
# the old and the new version.
CRD = re.compile(r"[\w.-]+ \S+ -> \S+: ")

# What the required checks try, for somebody who does not know them.
CHECKS = collections.OrderedDict((
    ("kind-e2e", "installs the last release in a small test cluster, upgrades it to this, and "
                 "wants every component healthy"),
    ("chart-pins", "looks if the new version takes the settings of k4all, and if it still reads "
                   "the data (CRDs) that clusters have"),
    ("coupled-pins", "looks if the versions that belong together moved together"),
    ("lint-and-test", "the tests of this repository"),
))
RESULTS = {None: "not started", "": "still running", "success": "passed"}

# An update, or several that move together, that the bot prepares. key: the group.
# updates: as `bump` has them. ended: [(update, Hold)] of those with a hold that ended.
Offer = collections.namedtuple("Offer", "key updates ended")


# --- which updates ---------------------------------------------------------------------
def _not_prepared(entry, update, lines, components, holds, today):
    """Why the bot makes no pull request with ``update``, or None. lines: all the newer
    lines of the entry, the oldest first."""
    if entry.track != "cluster":
        return ("it is a part of the system image, and the bot prepares only what the release "
                "manifest has")
    if entry.by_hand:
        return "it needs more than its versions: %s" % entry.by_hand
    if lines[0] is not update and read_steps(components, entry):
        return "a cluster takes one step at a time, and %s comes first, which is on hold until %s" % (
            lines[0]["to"], decision(lines[0], holds, today).hold.expires)
    return None


def _group_waits(group, entries, bump, chosen):
    """Why a group cannot move whole now, or None."""
    for each in bump["errors"]:
        if entries[each["name"]].group == group:
            return "could not check %s: %s" % (each["name"], each["error"])
    for each in bump["notYet"]:
        if each["group"] == group and not each["why"].startswith(MOVES_WITH):
            return "moves with %s %s, which is %s" % (each["name"], each["to"], each["why"])
    for each in bump["outOfLine"]:
        if entries[each["name"]].group == group and each["name"] not in chosen:
            return "moves with %s, which is not decided or on hold" % each["name"]
    return None


def choose(bump, policy, components, holds, today):
    """([Offer], [(group, why)] of the undecided updates that the bot does not prepare, {group}
    of those that could not be checked). bump: the output of `bump`."""
    entries = {entry.name: entry for entry in policy}
    lines, told = collections.OrderedDict(), []
    for update in bump["outOfLine"]:
        lines.setdefault(update["name"], []).append(update)
    chosen, ended = collections.OrderedDict(), {}
    for name, updates in lines.items():
        updates.sort(key=lambda update: bumps.parse(update["to"]))
        states = [(update, decision(update, holds, today)) for update in updates]
        undecided = [(update, state) for update, state in states if not state.held]
        if not undecided:
            continue        # its hold says all
        update, state = undecided[0]
        entry = entries[name]
        why = _not_prepared(entry, update, updates, components, holds, today)
        if why:
            told.append((entry.group, "%s: %s" % (_move(update), why)))
            continue
        chosen[name], ended[name] = update, state.hold
        told += [(entry.group, "%s: after %s" % (_move(later), update["to"]))
                 for later, _ in undecided[1:]]
    groups = collections.OrderedDict()
    for name, update in chosen.items():
        groups.setdefault(entries[name].group, []).append(update)
    offers = []
    for group, updates in groups.items():
        why = _group_waits(group, entries, bump, chosen)
        if why:
            told.append((group, "%s: %s" % (", ".join(map(_move, updates)), why)))
            continue
        partners = [each for each in bump["notYet"] if each["group"] == group]
        offers.append(Offer(group, updates + partners,
                            [(update, ended[update["name"]]) for update in updates
                             if ended[update["name"]]]))
    unread = {entries[each["name"]].group for each in bump["errors"]}
    return offers, told, unread


def moved(offer):
    """What the job that rendered the charts looked at, and the other one asks for."""
    return [_move(update) for update in offer.updates]


def _move(update):
    return "%s %s → %s" % (update["name"], update["from"], update["to"])


def asking(offer):
    """The updates that need a decision. The others only move with them."""
    return [update for update in offer.updates if "line" in update]


def moves(offer):
    """Every place to edit."""
    return [pin for update in offer.updates for pin in update["pins"]]


def touched(updates, components):
    """The components of the release manifest that ``updates`` change, by a version or an
    image."""
    pins = [pin["pin"] for update in updates for pin in update["pins"]]
    return sorted({pin[:-len(".version")] for pin in pins if "/" not in pin}
                  | {name for name, spec in components.items() for pin in pins
                     if "/" in pin and image_uses(spec, pin)})


def steps(offer, components):
    """[(component, version)] of the steps that the component upgrade paths get: the
    version of today, for a component that has a path and leaves its line."""
    found = []
    for pin in moves(offer):
        name, dot, last = pin["pin"].rpartition(".")
        if dot and last == "version" and "/" not in name \
                and (components.get(name) or {}).get("upgradePath") \
                and bumps.parse(pin["from"])[:2] != bumps.parse(pin["to"])[:2]:
            found.append((name, pin["from"]))
    return found


# --- what the update is for a release --------------------------------------------------------
def is_crd(reason):
    return bool(CRD.match(reason))


def release_class(offer, components, red):
    """(the class of its change fragment, why in words). red: the reasons of `chart-pins`."""
    whys = {why for update in asking(offer) for why in update["why"]}
    if any(is_crd(reason) for reason in red):
        return "minor", "it changes the format of stored data (a CRD) in a way that is not additive"
    if any("major" in why for why in whys):
        return "minor", "it is a new major version"
    if any((components.get(pin["pin"][:-len(".version")]) or {}).get("type") == "static-pod"
           for pin in moves(offer)):
        return "node", "the host writes this component on each node"
    return "cluster", "only the release manifest changes"


def _said(reason):
    """What a check says, as code."""
    return cell(reason if len(reason) <= REASON else reason[:REASON - 1] + "…")


def needs(offer, policy, red, coupled):
    """What a person has to add before this can be merged, as Markdown texts. red, coupled:
    the reasons of the checks `chart-pins` and `coupled-pins`."""
    entries = {entry.name: entry for entry in policy}
    found = []
    for update in offer.updates:
        images, key = entries[update["name"]].more_images, bumps.parse(update["to"])
        if images and not {bumps.number(key), "%d.%d" % key[:2]} & set(images):
            found.append(
                "%s can start images that no file names. Look them up for %s and write them in "
                "`bootc/upgrade/bump-policy.yaml`, under `moreImages` of `%s`: `lint-and-test` is "
                "red until then" % (update["name"], cell(update["to"]), update["name"]))
    crds = [reason for reason in red if is_crd(reason)]
    if crds:
        found.append(
            "a new version of stored data (CRD) is not compatible with the old one: %s. Copy the "
            "entry that the red check `chart-pins` prints into `bootc/upgrade/acceptances.yaml`, "
            "with your reason, or answer No" % "; ".join(map(_said, bot_owned.short(crds))))
    others = [reason for reason in red if not is_crd(reason)]
    found += ["the check `chart-pins` says: %s" % _said(reason) for reason in bot_owned.short(others)]
    return found + ["the check `coupled-pins` says: %s" % _said(reason)
                    for reason in bot_owned.short(coupled)]


# --- the answers ------------------------------------------------------------------------------
def later_day(today):
    """The day that "Later" proposes."""
    day = today + datetime.timedelta(days=LATER_DAYS)
    left = calendar.monthrange(day.year, day.month)[1] - day.day
    return day if day.day == 1 else day + datetime.timedelta(days=left + 1)


def asked(offer):
    """[(component, version)] that an answer to the pull request is about: those that need one."""
    return [(update["name"], update["to"]) for update in asking(offer)]


def answer_link(web, template, pairs, **fields):
    """The link to a form of .github/ISSUE_TEMPLATE, filled in."""
    named = ", ".join("%s %s" % pair for pair in pairs)
    title = {"update-later.yml": "Later: ", "update-no.yml": "No: "}[template] + named
    return "%s/issues/new?%s" % (web, urllib.parse.urlencode(
        dict({"template": template, "title": title, "update": named}, **fields),
        quote_via=urllib.parse.quote))


def answer_links(web, pairs, today):
    """{later, no}: the links of the two answers."""
    return {"later": answer_link(web, "update-later.yml", pairs, date=later_day(today).isoformat()),
            "no": answer_link(web, "update-no.yml", pairs)}


# --- the texts ------------------------------------------------------------------------------------
def title(offer):
    return "chore(pins): " + ", ".join("%s %s" % (update["name"], update["to"])
                                       for update in offer.updates)


LINK = re.compile(r"https://[^\s()<>|\[\]\"]+")


def _versions(update):
    app = update.get("app")
    return ["%s%s" % (cell(update[side]), ", application %s" % cell(app[side]) if app else "")
            for side in ("from", "to")]


def _line(update):
    """The line that an answer is about, in words."""
    return "%s %s" % (update["name"], update["line"].replace("chart ", "chart major "))


NEXT = {"cluster": "the next cluster patch", "node": "the next node patch",
        "minor": "the next minor release"}


def _ships(plan):
    """The release that brings it. plan["ships"]: that one's class, which can be later than the
    class of the change, or None: not known."""
    klass, ships = plan["class"], plan["ships"]
    if ships is None:
        return ("It ships with %s, if nothing on `main` waits for a later release: this run could "
                "not check that" % NEXT[klass])
    return "It ships with %s%s%s" % (
        NEXT[ships], "" if ships == klass else ", because a change on `main` waits for that one already",
        "" if ships == "cluster" else ", and **until then no cluster patch comes out**")


def _for_how_long(offer, lasts, today):
    """How long a "No" of today holds. lasts: {component: answers.lasts()}."""
    found = collections.OrderedDict()
    for update in asking(offer):
        found.setdefault(lasts[update["name"]], []).append(_line(update))
    texts = []
    for time, lines in found.items():
        until = today + time
        # the month alone: a day would change the text every day
        texts.append("**not asked again for %s**: %s, until about %s %d" % (
            "one year" if time == answers.YEAR else "%d days" % time.days, " and ".join(lines),
            calendar.month_name[until.month], until.year))
    return "; ".join(texts)


def _newer(offer, components):
    """What happens to the lines after the one that got a "No"."""
    asked_about = [update["name"] for update in asking(offer)]
    stepped = [name for name, _ in steps(offer, components) if name in asked_about]
    return ("A newer line of %s gets no pull request before that day, because a cluster takes one "
            "step at a time: only the weekly check of the releases asks about it"
            % " and ".join(stepped) if stepped else "A newer line is a new question")


def _answers(offer, components, plan, links, today, ready):
    # a list and no table: a phone shows it whole
    lines = " and ".join(map(_line, asking(offer)))
    first = "" if ready else "first see \"Not ready yet\" below, then "
    return ("- **Accept**: %smerge this pull request when its checks are green. %s.\n"
            "- **Later**: [open this form](%s) and create the issue. You are asked again about %s on "
            "%s, or on the day that you write in the form. Its later versions wait until then too.\n"
            "- **No**: [open this form](%s) and create the issue. This line is then %s. That hides its "
            "later versions too, **also one with a security repair**, and nothing here tells you "
            "about those. %s.\n\n"
            "After Later or No this closes by itself, or it goes on with a newer line when there is one."
            % (first, _ships(plan), links["later"], lines, later_day(today), links["no"],
               _for_how_long(offer, plan["lasts"], today), _newer(offer, components)))


REASONS = {
    "chart major": "it is a new major version of its chart",
    "component major": "it is a new major version",
    "component minor": "it brings new features, and not only fixes",
    "new component upgrade path step": "older clusters need one more step on their way",
}


def _changes(offer, components, klass, why, names, web):
    rows = []
    for update in offer.updates:
        old, new = _versions(update)
        rows.append("| %s | %s | %s | %s | %s |" % (
            update["name"], old, new, update["released"][:10],
            "[what is new](%s)" % update["notes"] if LINK.fullmatch(update["notes"] or "")
            else "no link"))
    lines = []
    for update in offer.updates:
        known, does = names.get(update["name"], (update["name"], None))
        gates = [(components.get(name) or {}).get("featureGate")
                 for name in touched([update], components)]
        lines.append("`%s` is %s%s.%s" % (
            update["name"], known, ": " + does if does else "",
            " Only clusters with the feature gate %s have it." % " or ".join(
                "`%s`" % gate for gate in sorted(set(gates))) if gates and all(gates) else ""))
        lines.append("You are asked about %s because %s." % (update["name"], " and ".join(
            REASONS.get(each, each) for each in update["why"])) if update in asking(offer)
                     else "%s moves with it." % update["name"])
    lines += ["Clusters on an older release pass through %s %s first: this adds that step."
              % step for step in steps(offer, components)]
    lines.append("For a release this is a change of the class `%s`: %s "
                 "([classes](%s/blob/main/CONTRIBUTING.md#change-fragments))." % (klass, why, web))
    return ("### What changes for a cluster\n\n"
            "| Component | From | To | Released | Upstream |\n|---|---|---|---|---|\n%s\n\n%s"
            % ("\n".join(rows), "\n".join("- " + one_line(line) for line in lines)))


def _tested(offer, components, checks, head, kind):
    """checks: {required check: its state} of the commit ``head``, or None: it is new."""
    rows = ["| `%s` | %s | %s |" % (name, text, "runs now" if checks is None else
                                    RESULTS.get(checks[name], "**red** (%s)" % checks[name]))
            for name, text in CHECKS.items()]
    when = ("The checks start when the bot writes this." if checks is None else
            "These are the results that the bot found for the commit %s." % head[:7])
    text = ("### What was tested\n\n%s The end of the page always has the newest results.\n\n"
            "| Check | What it does | Result |\n|---|---|---|\n%s" % (when, "\n".join(rows)))
    parts = [name for name in touched(offer.updates, components) if name not in kind.left_out]
    if parts:
        text += "\n\nOf what changes here, `kind-e2e` installs %s." % ", ".join(parts)
    return text


def _unknown(offer, components, plan):
    names, kind = touched(offer.updates, components), plan["kind"]
    lines = ["Nobody has read the changes of the new version. The link above has them.",
             "`kind-e2e` is a small test cluster: no applications and no data of yours."]
    lines += ["`kind-e2e` does not install %s: %s." % (name, kind.left_out[name])
              for name in names if name in kind.left_out]
    lines += ["The pods %s do not start in `kind-e2e`: %s." % (cell(pods + "*"), why)
              for pods, why in kind.pods.items()
              if any(pods.startswith(name) for name in names if name not in kind.left_out)]
    lines.append("It did not run in the lab, on real nodes." + (
        " That comes before users get it: see below." if _lab_first(plan) else ""))
    return "### What is not known\n\n" + "\n".join("- " + one_line(line) for line in lines)


def _lab_first(plan):
    """Whether no release that can bring it gets to users without the test in the lab."""
    return lab_gate.NEEDS_LAB.get(plan["ships"] or plan["class"]) == lab_gate.ALWAYS


def _after(offer, components, plan):
    klass, ships = plan["class"], plan["ships"]
    text = "It waits on `main` for %s" % NEXT[ships or klass]
    if ships is None:
        text += (". When another change there needs a later release, it waits for that one: this run "
                 "could not check it.")
    elif ships == "cluster":
        text += ", which clusters take without a new system image."
    else:
        text += (".%s Until that one is out, no cluster patch can be cut, also not one with other "
                 "fixes." % ("" if ships == klass else " Another change there needs that one already."))
    if _lab_first(plan):
        text += (" Its release then has to pass the test in the lab, on several nodes, before it "
                 "becomes the current one.")
        if set(touched(offer.updates, components)) & set(lab_gate.OF_CILIUM):
            text += (" It moves Cilium, so it is tested there two times: on a cluster with Calico, and "
                     "then on one with Cilium. Both tests start by themselves, and both have to be "
                     "green.")
        if (ships or klass) in lab_gate.CONTROLS_FOR:
            text += " The last test is an upgrade of a cluster with three control planes."
        text += (" The lab tests only what its clusters have. The report of the promotion lists the "
                 "rest as NOT TESTED.")
    return "### What happens after the merge\n\n%s The merge alone changes no cluster." % text


# What `kind-e2e` cannot say. left_out: {component: why it is not in the test}. pods: {start of
# namespace/name: why it does not start there}.
Kind = collections.namedtuple("Kind", "left_out pods")


def body(offer, components, plan, checks, head, web, today, waiting=()):
    """The text of the pull request. plan: {class, why, needs, kind: Kind, names: {component:
    (name, what it is)}, ships: as _ships() has it, lasts: {component: how long a "No" holds}}.
    waiting: the names of the updates that wait for a place."""
    wants = plan["needs"]
    parts = ["**%s: your decision.** The release bot made this and never merges it."
             % ", ".join("%s %s" % (update["name"], cell(update["to"])) for update in offer.updates),
             _answers(offer, components, plan, answer_links(web, asked(offer), today), today,
                      not wants)]
    for update, hold in offer.ended:
        parts.append("You decided on this before: not until %s. The reason was: %s"
                     % (hold.expires, cell(hold.reason)))
    if wants:
        parts.append("### Not ready yet\n\nA person has to do this on the branch of this pull "
                     "request first:\n\n" + "\n".join("- %s." % one_line(want) for want in wants))
    parts += [_changes(offer, components, plan["class"], plan["why"], plan["names"], web),
              _tested(offer, components, checks, head, plan["kind"]),
              _unknown(offer, components, plan), _after(offer, components, plan)]
    if waiting:
        parts.append("### Other updates that wait for you\n\nAt most %d of these pull requests are "
                     "open at a time. When this one is decided, the next one comes: %s."
                     % (OPEN_AT_MOST, ", ".join(waiting)))
    red_from = min(max([decision(update, [], today).red_from]
                       + [hold.expires for ended, hold in offer.ended if ended is update])
                   for update in asking(offer))
    parts.append("---\nWithout an answer, the weekly check of the releases is red from %s on. "
                 "Closing this page is no answer: the bot opens it again. "
                 "The bot writes this text and these commits again when something changes, for "
                 "example for a newer version. When you push a commit of your own, it leaves the "
                 "pull request to you. [How this works](%s/blob/main/docs/releasing.md"
                 "#updates-that-need-the-maintainer)" % (red_from, web))
    return "\n\n".join(parts) + "\n"


def fragment(klass):
    return "class: %s\npreReboot: false\n" % klass


# --- what to do with the pull requests --------------------------------------------------------------
# head: the commit that the branch has to be at still, or "": there is no such branch.
Action = collections.namedtuple("Action", "action key number branch head comment stop_auto_merge line")


def _same(mine, theirs):
    """GitHub may change the ends of the lines."""
    return mine.strip() == (theirs or "").replace("\r\n", "\n").strip()


def key_of(branch):
    """The group of pins that a branch is about."""
    return bot_branches.base(branch)[len(PREFIX):]


def _on_open(pull, offer, why_not, unread, written):
    """The Action on an open pull request of the bot. written(offer): {manifest, fragment} as the
    bot would write them on main now."""
    key, name = key_of(pull["branch"]), "#%d" % pull["number"]

    def act(action, line, comment="", stop=False):
        return Action(action, key, pull["number"], pull["branch"], pull["head"], comment, stop, line)

    theirs = bot_branches.theirs(pull)
    if theirs:
        return act("leave", "%s has work of a person (%s): the bot leaves it to them"
                   % (name, ", ".join(theirs)))
    if offer:
        now = written(offer)
        if all(now[part] == pull[part] for part in now):
            return act("text", "%s is up to date: %s" % (name, title(offer)))
        return act("update", "%s gets %s" % (name, title(offer)), stop=pull["autoMerge"])
    if key in unread:
        return act("leave", "%s stays as it is: could not check its new version" % name)
    stopped = bot_owned.stops(pull["draft"], pull["labels"], pull["reviews"])
    if stopped:
        return act("leave", "%s has nothing left to decide, but somebody stopped it (%s): it stays "
                   "open until a person closes it" % (name, ", ".join(stopped)))
    return act("close", "%s closes: %s" % (name, why_not), "Closed: %s." % why_not)


def why_gone(key, bump, policy, holds, today, told):
    """Why the bot does not offer the group ``key`` any more, in one line."""
    names = {entry.name for entry in policy if entry.group == key}
    if not names:
        return "no component has this name any more"
    held = [state.hold for update in bump["outOfLine"] if update["name"] in names
            for state in [decision(update, holds, today)] if state.held]
    if held:
        return "; ".join("%s %s is on hold until %s (%s)" % (
            hold.component, hold.version, hold.expires, cell(hold.reason)) for hold in held)
    for group, line in told:
        if group == key:
            return line
    return "`main` has the version already, or the project took it back"


def decide(offers, pulls, branches, unread, gone, written):
    """([Action], the names of the offers that wait for a place). offers: [(Offer, whether a
    person has to add something)]. pulls: from the bot's branches; one that is not the bot's
    changes nothing here (bot_branches.strangers). branches: as bot_branches.free() has them.
    gone(key): why_gone()."""
    by_key = {offer.key: offer for offer, _ in offers}
    actions = [_on_open(pull, by_key.get(key), gone(key), unread, written)
               for pull in sorted(pulls, key=lambda pull: pull["number"]) if bot_branches.is_the_bots(pull)
               for key in [key_of(pull["branch"])]]
    there = {action.key for action in actions}
    places = OPEN_AT_MOST - sum(action.action != "close" for action in actions)
    # what the maintainer can decide with one tap first, then what waits longest
    new = sorted(((wants, min(update["since"] for update in asking(offer)),
                   offer.key) for offer, wants in offers if offer.key not in there))
    waiting = []
    for _, _, key in new:
        if places > 0:
            places -= 1
            branch, head, left = bot_branches.free(PREFIX + key, pulls, branches)
            actions.append(Action("create", key, None, branch, head, "", False, "; ".join(
                ["a new pull request: %s" % title(by_key[key])] + left)))
        else:
            waiting.append(", ".join("%s %s" % pair for pair in asked(by_key[key])))
    return actions, waiting


def same_text(pull, new_title, new_body):
    return pull["title"] == new_title and _same(new_body, pull["body"])
