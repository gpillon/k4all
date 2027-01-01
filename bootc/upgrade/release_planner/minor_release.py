# SPDX-License-Identifier: GPL-3.0-or-later
"""What the next minor release is, and what is in the pull request that prepares it (k4all#265).

A minor is a mandatory stop (ADR-0001), so a person decides about it: he merges the pull request,
tags the merge, and says yes to the promotion. Nothing here merges, tags or publishes, and the
entry has no `automatic`, so no track takes it for its own.

The bot makes one of the two moves that make a minor by themselves, the next minor of Kubernetes
(with CRI-O and the package repository) or the next major of Fedora: never both, and never two
minors of Kubernetes (ADR-0001). It takes the one whose pinned line ends first. An update of a
component outside its line is in the release when somebody merged it: the change on main is the
decision, and an entry of acceptances.yaml goes from there into the notes. Everything else is in the
list of what the bot did not make.

The facts are those of node_track.py without packages.json, and with `minor` of
bootc/upgrade/cut-facts.sh:

  policy-upstream.json   upstream's versions of every pin of the policy
  eol-kubernetes.json, eol-fedora.json   of endoflife.date (watch_checks/eol.py)
"""

import collections
import datetime
import re

from release_planner import acceptances, bot_branches, bumps, classifier, cluster_patches, cut, entry
from release_planner import in_flight, lab_gate, ladder, node_track, versions
from release_planner.entries import EntryError
from release_planner.facts import FactError
from release_planner.holds import HOLDS, load_holds
from release_planner.manifest_edit import EditError
from release_planner.node_track import CONTAINERFILE, Patch
from release_planner.policy import (POLICY, PinError, PolicyError, build_args, load_pinned,
                                    load_policy)
from release_planner.releases_edit import put_node_patch
from release_planner.watch_checks import eol

ACCEPTANCES = "bootc/upgrade/acceptances.yaml"
PACKAGES = "bootc/overlay/etc/yum.repos.d/kubernetes.repo"
KIND_E2E = ".github/workflows/kind-e2e.yaml"
FRAGMENT = "class: minor\npreReboot: false\n"
BRANCH = in_flight.BRANCHES["minor"]
FIELDS = ("version", "kind", "minFrom", "kubernetes", "crio", "fedora", "syncManifest")
SOURCES = (cluster_patches.RELEASES, ladder.DOCS, CONTAINERFILE, PACKAGES, ACCEPTANCES)
KUBERNETES, FEDORA = "Kubernetes", "Fedora"
AGE = datetime.timedelta(days=7)        # as for each version of upstream (k4all#230, decision 9)
DOCS = "https://github.com/gpillon/k4all/blob/main/docs/releasing.md#the-bot-prepares-a-minor"
START = "`gh workflow run minor-release.yaml --repo gpillon/k4all -f dry_run=false`"

# moves: the build arguments, as node_track.updates() has them. left: what the bot did not make,
# each with its reason.
Choice = collections.namedtuple("Choice", "moves left")


# --- the version ---------------------------------------------------------------------------
def next_minor(world):
    """The number of the next minor: one that has a tag, a release or an entry, also as a minor
    that was given up, is never used twice (ADR-0019)."""
    major, minor = versions.release_key(world.latest)[:2]
    known = {*world.tags, *(release.tag for release in world.releases), *cut._listed(world.doc)}
    number = minor + 1
    while "v%d.%d.0" % (major, number) in known:
        number += 1
    return "v%d.%d.0" % (major, number)


def stream(version):
    return "v%d.%d" % versions.release_key(version)[:2]


# --- the move that makes the minor -----------------------------------------------------------
def _minor(text):
    return "%d.%d" % bumps.parse(text)[:2]


def moves_to(name, args, to):
    """The moves of the build arguments ``args`` that take ``name`` to the version ``to``."""
    def move(pin, what, new):
        return {"pin": "ARG " + pin, "name": what, "from": args["ARG " + pin], "to": new}
    if name == FEDORA:
        return [move("FEDORA_MAJOR", "fedora", to)]
    return [move("KUBERNETES_VERSION", "kubernetes", to), move("CRIO_PACKAGE", "cri-o", "cri-o" + _minor(to)),
            move("CRIO_MINOR", "cri-o minor", _minor(to))]


def wrong_moves(moves, args):
    """Why ``moves``, of a job that ran other people's programs, are not the next minor of
    Kubernetes or the next major of Fedora for main's ``args``."""
    if not moves:
        return []
    now, to = args["ARG KUBERNETES_VERSION"], str(moves[0]["to"])
    major, minor = bumps.parse(now)[:2]
    for name, form in ((KUBERNETES, r"%d\.%d\.\d{1,3}" % (major, minor + 1)),
                       (FEDORA, str(int(args["ARG FEDORA_MAJOR"]) + 1))):
        if re.fullmatch(form, to, re.ASCII) and moves == moves_to(name, args, to):
            return []
    return ["it moves something else than the next minor of Kubernetes or the next major of Fedora"]


def _next_kubernetes(found, args, holds, today):
    """(the version, None) or (None, why not). found: of bumps.decide(). FactError."""
    now = args["ARG KUBERNETES_VERSION"]
    line = (bumps.parse(now)[0], bumps.parse(now)[1] + 1)
    for each in found["errors"]:
        if each["name"] == "kubernetes":
            raise FactError("the versions of Kubernetes: %s" % each["error"])
    said = "%s %d.%d" % (KUBERNETES, *line)
    for each in found["outOfLine"]:
        if each["name"] == "kubernetes" and bumps.parse(each["to"])[:2] == line:
            held = next((hold for hold in holds if hold.component == "kubernetes" and today < hold.expires
                         and bumps.parse(hold.version) == bumps.parse(each["to"])), None)
            return (None, "%s is held until %s in holds.yaml" % (said, held.expires)) if held else (
                each["to"], None)
    young = [each for each in found["notYet"] if each["name"] == "kubernetes"
             and bumps.parse(each["to"])[:2] == line]
    return None, "%s: %s" % (said, "not yet, " + young[0]["why"] if young else "it is not out")


def _next_fedora(facts, args):
    """(the major, None) or (None, why not). FactError."""
    to = str(int(args["ARG FEDORA_MAJOR"]) + 1)
    try:
        rows = {row["name"]: row.get("releaseDate") for row in facts.json("eol-fedora.json")["result"]["releases"]}
        out = datetime.date.fromisoformat(rows[to]) if rows.get(to) else None
    except (KeyError, TypeError, ValueError, AttributeError):
        raise FactError("the dates are not in the format of endoflife.date") from None
    if out and out <= facts.today - AGE:
        return to, None
    return None, "%s %s: %s" % (FEDORA, to, "not yet, it is younger than 7 days" if out and out <= facts.today
                                else "it is not out")


def _undecided(found, holds, today):
    """The updates of components outside their line, which nobody merged: a line for each."""
    held = {(hold.component, bumps.parse(hold.version)): hold.expires for hold in holds if today < hold.expires}
    rows = []
    for each in found["outOfLine"]:
        if each["name"] == "kubernetes":
            continue
        until = held.get((each["name"], bumps.parse(each["to"])))
        rows.append("%s %s → %s (%s): %s" % (
            each["name"], each["from"], each["to"], ", ".join(each["why"]),
            "held until %s in holds.yaml" % until if until else
            "nobody decided about it. To have it in this release, merge its own pull request first"))
    return rows + ["%s: could not check its updates: %s" % (each["name"], each["error"])
                   for each in found["errors"]]


def choose(facts, row, only=None):
    """The Choice for a main whose last release with an image has the entry ``row``. only: the
    products that may move, for a run of the clock. FactError."""
    try:
        policy, pinned = load_policy(facts.repo_path(POLICY)), load_pinned(facts.repo_path)
        holds = load_holds(facts.repo_path(HOLDS), {each.name for each in policy})
    except EntryError as exc:
        raise FactError(str(exc)) from None
    args = {name: value for name, value in pinned.items() if str(name).startswith("ARG ")}
    found = bumps.decide(policy, pinned, facts.json("policy-upstream.json")["sources"], facts.today)
    left = _undecided(found, holds, facts.today)
    there = [name for name, moved in (
        (KUBERNETES, _minor(args["ARG KUBERNETES_VERSION"]) != _minor(row["kubernetes"])),
        (FEDORA, int(args["ARG FEDORA_MAJOR"]) != row["fedora"])) if moved]
    can, moves = {}, []
    for name, (to, why) in ((KUBERNETES, _next_kubernetes(found, args, holds, facts.today)),
                            (FEDORA, _next_fedora(facts, args))):
        if name in there:
            continue
        if why:
            left.insert(0, why)
        elif only is not None and name not in only:
            left.insert(0, "%s %s: the pinned one is far from its end of life, and only a start by hand "
                           "moves it then" % (name, to))
        else:
            can[name] = to
    ends = {name: eol.date_of(facts, name) for name in can}
    order = sorted(can, key=lambda name: ends[name])
    if order and not there:
        moves = moves_to(order[0], args, can[order.pop(0)])
    left[:0] = ["%s %s: a release never brings a new minor of Kubernetes and a new major of Fedora "
                "together (ADR-0001). It is for the minor after this one" % (name, can[name]) for name in order]
    return Choice(moves, left)


# --- the files ---------------------------------------------------------------------------------
def with_moves(texts, moves):
    """{path: text} of the Containerfile and of the package repository, with ``moves``. EditError."""
    if not moves:
        return {}
    out = {CONTAINERFILE: node_track.with_moves(texts[CONTAINERFILE], moves)}
    if moves[0]["name"] == "kubernetes":
        old, new = ("/v%s/" % _minor(moves[0][side]) for side in ("from", "to"))
        if texts[PACKAGES].count(old) != 2 or len(re.findall(r"/v\d+\.\d+/", texts[PACKAGES])) != 2:
            raise EditError("%s has not two addresses with %s" % (PACKAGES, old))
        out[PACKAGES] = texts[PACKAGES].replace(old, new)
    return out


def without_acceptances(text, version, accepted):
    """``text`` of acceptances.yaml after the release ``version``, whose entries are in its notes.
    EditError when it has one for another release."""
    others = [acceptances.name(each) for each in accepted if each.release != version]
    if others:
        raise EditError("%s has an entry for another release than %s (%s): correct its `release` first"
                        % (ACCEPTANCES, version, ", ".join(others)))
    head, found, _ = text.partition("\nacceptances:")
    if not found:
        raise EditError("%s has no list `acceptances`" % ACCEPTANCES)
    return head + "\nacceptances: []\n"


def frozen(version, previous):
    """What a cluster of the stream before has to know."""
    return ("Automatic patches of %s stop with %s: a cluster on %s gets no more of them, not even a security "
            "fix, until you start the upgrade to %s." % (stream(previous), version, stream(previous), version))


def _what(patch, row):
    """Kubernetes 1.37.4 (from 1.36.9) and so on: what makes this a minor."""
    new = patch.fields
    said = ["%s %s (from %s)" % (name, new[key], row[key]) for name, key in (
        (KUBERNETES, "kubernetes"), ("CRI-O", "crio"), (FEDORA, "fedora")) if new[key] != row[key]]
    return ", ".join(said)


def graph_notes(patch, row, moves, operator):
    """The short notes of the entry, which the Upgrades page shows."""
    said = entry.said_of([move for move in moves if move.entry.name != entry.OPERATOR])
    return " ".join(filter(None, [
        "A minor release: no node can skip it, and it accepts nodes on %s or a later patch of %s."
        % (patch.fields["minFrom"], stream(patch.previous)),
        frozen(patch.version, patch.previous),
        "It brings %s." % _what(patch, row) if _what(patch, row) else "",
        "Updates of the cluster's components: %s." % said if said else "",
        "It comes with %s %s. Read the release notes before the upgrade." % (entry.OPERATOR, operator)]))


def _upgrading(patch, row):
    new = patch.fields
    lines = [frozen(patch.version, patch.previous),
             "No upgrade skips this release. A node on an older release goes through %s first." % new["minFrom"]]
    if new["kubernetes"] != row["kubernetes"]:
        lines.append("The hop runs kubeadm for Kubernetes %s before the reboot, and each control plane restarts "
                     "its static pods once." % new["kubernetes"])
    if _minor(new["kubernetes"]) != _minor(row["kubernetes"]):
        lines.append("Look before the upgrade whether you use an API that Kubernetes %s removes: "
                     "https://kubernetes.io/docs/reference/using-api/deprecation-guide/"
                     % _minor(new["kubernetes"]))
    lines.append("The cluster gets the release manifest of this release after the first hop." if new["syncManifest"]
                 else "The components of the cluster do not change.")
    return "\n".join("- " + line for line in lines)


def notes(patch, row, sections, accepted):
    """docs/release-notes/VERSION.md. sections: what `release-notes changes` prints."""
    new = patch.fields
    table = "\n".join("| %s | %s | %s |" % each for each in (
        (KUBERNETES, row["kubernetes"], new["kubernetes"]), ("CRI-O", row["crio"], new["crio"]),
        (FEDORA, row["fedora"], "%s, with its updates" % new["fedora"])))
    changes = ["- %s: %s." % (title, node_track._links(numbers)) for name, title in (
        ("minor", "What needs a minor release"), *node_track.CLASSES.items())
        for numbers in [sorted(n for n, each in patch.included.items() if each == name)] if numbers]
    return "\n".join(filter(None, [
        "%s is a minor release: every node goes through it, and reboots into its new OS image.\n" % patch.version,
        "The release automation of k4all prepared this release and these notes. Read upstream's notes of a "
        "component that is important for you before you update.\n",
        "### Upgrading\n\n%s\n" % _upgrading(patch, row),
        "### The nodes\n\n| Part | From (%s) | To |\n|---|---|---|\n%s\n" % (patch.previous, table),
        acceptances.notes(accepted), sections,
        "### Changes in k4all\n\n%s\n" % ("\n".join(changes) or "None since %s." % patch.previous)]))


def with_row(text, patch, row):
    """docs/upgrades.md with the row of this minor at the end of the table. EditError."""
    head, found, rest = text.partition(ladder.HEAD)
    rows = re.match(r"(?:\|.*\n)*", rest)[0]
    if not found or not rows or "| %s |" % patch.version in rows:
        raise EditError("%s has no table for the row of %s" % (ladder.DOCS, patch.version))
    return head + found + rows + "| %s | minor: %s. %s gets no more automatic patches |\n" % (
        patch.version, _what(patch, row) or "changes that need a mandatory stop",
        stream(patch.previous)) + rest[len(rows):]


def files(patch, texts, row, graph, text, accepted):
    """{path: text}. texts: {path: text} of main. graph: the short notes. text: the notes. EditError,
    ValueError."""
    out = {cluster_patches.RELEASES: put_node_patch(texts[cluster_patches.RELEASES], patch.fields, graph),
           entry.NOTES % patch.version: text, ladder.DOCS: with_row(texts[ladder.DOCS], patch, row),
           **with_moves(texts, patch.moves)}
    if accepted:
        out[ACCEPTANCES] = without_acceptances(texts[ACCEPTANCES], patch.version, accepted)
    return out


def _fits(fields, row, previous):
    """FactError when a release may not bring all that at once (ADR-0001)."""
    (major, old), (new_major, new) = (bumps.parse(each)[:2] for each in (row["kubernetes"], fields["kubernetes"]))
    if new_major != major or new - old not in (0, 1) or fields["fedora"] - row["fedora"] not in (0, 1) \
            or new != old and fields["fedora"] != row["fedora"]:
        raise FactError("%s has Kubernetes %s and Fedora %s, and this one would have %s and %s: a release brings one "
                        "minor of Kubernetes or one major of Fedora (ADR-0001). A person has to divide it"
                        % (previous, row["kubernetes"], row["fedora"], fields["kubernetes"], fields["fedora"]))
    if fields["crio"] != _minor(fields["kubernetes"]):
        raise FactError("main has CRI-O %s with Kubernetes %s" % (fields["crio"], fields["kubernetes"]))


def make(facts, world, ships, version, row, moves):
    """The Patch, for a main with nothing in the way. FactError, EditError."""
    previous = entry.image_release(world.doc, version)
    if ships["since"] != previous:
        raise FactError("the changes are the ones since %s, and the last image is the one of %s"
                        % (ships["since"], previous))
    args = build_args(node_track.with_moves(cut.read_text(facts.repo_path(CONTAINERFILE)), moves))
    oldest = node_track.min_from(world.doc, version, previous, facts.json("pre-reboot-releases.json"))
    fields = dict(zip(FIELDS, (
        version, "minor", oldest, args["ARG KUBERNETES_VERSION"], args["ARG CRIO_MINOR"],
        int(args["ARG FEDORA_MAJOR"]), node_track.sync(world.doc, version, oldest, world.tags, facts))))
    _fits(fields, row, previous)
    return Patch(version, previous, fields, moves, node_track._classes(ships, facts), ships["preRebootWhy"],
                 *node_track._fragments(facts, ships["included"]))


def wrong_plan(texts, written, version, moves, gone, accepted):
    """Why ``written``, {path: text} of a job that ran other people's programs, is not what is made of
    main's ``texts``, as texts. Taken as they are, because a person reads and merges them: the notes,
    the short ones of the entry, `minFrom` and `syncManifest`."""
    import yaml
    notes_path, args = entry.NOTES % version, build_args(texts[CONTAINERFILE])
    if not re.fullmatch(r"v\d+\.\d+\.0", version, re.ASCII):
        return ["%s is no minor" % version]
    wrong = wrong_moves(moves, args)
    if wrong or not all(isinstance(number, int) for number in gone):
        return wrong or ["it takes out something else than change fragments"]
    if not {cluster_patches.RELEASES, notes_path} <= set(written):
        return ["it does not have the files of a minor"]
    releases = yaml.safe_load(texts[cluster_patches.RELEASES])
    row = yaml.safe_load(written[cluster_patches.RELEASES])["releases"][-1]
    if tuple(row) != FIELDS + ("notes",) or (row["version"], row["kind"]) != (version, "minor"):
        return ["the last entry of releases.yaml is not the one of %s, a minor" % version]
    previous = entry.image_release(releases, version)
    patch = Patch(version, previous, {name: row[name] for name in FIELDS}, moves, {}, [], gone, [])
    made = files(patch, texts, node_track._row(releases, previous), row["notes"], written[notes_path], accepted)
    if set(made) != set(written):
        return ["it has other files than the ones of a minor"]
    wrong = ["%s is not main's with the minor and nothing else" % path for path in made if made[path] != written[path]]
    args = build_args(made.get(CONTAINERFILE, texts[CONTAINERFILE]))
    if [args.get("ARG " + name) for name in ("KUBERNETES_VERSION", "CRIO_MINOR", "FEDORA_MAJOR")] != [
            row["kubernetes"], row["crio"], str(row["fedora"])]:
        wrong.append("the entry of %s does not have the versions of the image" % version)
    return wrong


# --- the pull request -----------------------------------------------------------------------------
def title(version):
    return "chore(release): %s, a minor" % version


def lab_tests(repo_path, version, branch):
    """([the inputs of lab.yaml for the image of the pull request], [what the lab cannot do])."""
    tests = [cni for cni in lab_gate.tests_for("node", True) if lab_gate.can_run(repo_path, cni)]
    return [lab_gate.inputs_of("node", version, cni) for cni in tests], [
        "No lab test%s of %s: %s" % (lab_gate.WITH[cni], branch, lab_gate.NO_CONTROLS)
        for cni in lab_gate.tests_for("node", True) if cni not in tests]


def body(patch, row, left, lines, run_url):
    """The text of the pull request. left: what the bot did not make. lines: what else to know."""
    new = patch.fields
    said = ["`%s` %s → %s" % (move["pin"], move["from"], move["to"]) for move in patch.moves]
    said.append("the entry in `releases.yaml`, with `minFrom: %s` and `syncManifest: %s`, the notes, and the row in "
                "`docs/upgrades.md`" % (new["minFrom"], str(new["syncManifest"]).lower()))
    needs = [number for number, each in patch.included.items() if each == "minor"]
    if needs:
        said.append("it ships what needs a minor and is on `main` already: %s" % node_track._links(sorted(needs)))
    if patch.gone:
        said.append("the change fragments of what it ships go: %s" % ", ".join("#%d" % one for one in patch.gone))
    if patch.stays:
        said.append("these fragments stay, because their pull request is open, or is no change since %s: %s"
                    % (patch.previous, ", ".join("#%d" % one for one in patch.stays)))
    bullets = lambda rows: "\n".join("- " + each for each in rows)      # noqa: E731
    return (
        "%(version)s, a minor release%(what)s. **The bot never merges, tags or publishes a minor: a person does.**\n\n"
        "### What the bot changed\n\n%(said)s\n\n### What it did not make\n\n%(left)s\n\n"
        "### The tests\n\nBesides the checks, the bot starts a build of this branch (the image, the ISOs, a fresh "
        "install and the hops in VMs) and, when that is green, the lab: a hop with Calico, one with Cilium and, when "
        "`lab.yaml` has that size, one on three control planes: the job `tested` of the run says it when that one is "
        "missing. All of them are among the checks of the last commit. They publish nothing.\n\n"
        "### What you do\n\n"
        "1. Read the notes and the list above. Correct the text on this branch: the bot then never writes it "
        "again. `git grep -n -i \"from %(version)s\" docs` finds the pages that name this release.\n"
        "2. When every check, the build and the lab are green, merge this, and tag the merge `%(version)s`.\n"
        "3. The tag publishes a prerelease. When its own tests and the lab are green, `approval.yaml` asks for your yes, "
        "or start `promotion.yaml` by hand.\n\n"
        "While this is open, no patch is cut: one release at a time. Close it when it has to wait, and leave its branch: the "
        "clock then opens no other. To write it new from `main` as it is now, start %(start)s.\n\n[How the bot prepares a minor](%(docs)s) · [The run](%(run)s)\n" % {
            "version": patch.version, "what": ": " + _what(patch, row) if _what(patch, row) else "",
            "said": bullets(said), "left": bullets(left + lines) or "Nothing is left.", "start": START,
            "docs": DOCS, "run": run_url})


def closing(run_url):
    return ("The release bot closes this: there is no minor to prepare any more. [The run](%s) says why.\n\n"
            "[How the bot prepares a minor](%s)\n" % (run_url, DOCS))


# --- the decision ------------------------------------------------------------------------------------
def _more(facts, ships, moves):
    """Lines on what a person has to look at, or to do in this pull request."""
    lines, classes = [], node_track._classes(ships, facts)
    if moves and moves[0]["name"] == "kubernetes":
        lines.append("`KIND_NODE_IMAGE` in `%s` still has the Kubernetes before this one: the bot may not change a "
                     "workflow" % KIND_E2E)
        lines.append("Whether Fedora has the package `%s` is not looked up: without it the build of this branch is red"
                     % moves[1]["to"])
    light = sorted(number for number, each in classes.items() if each != "minor")
    if light:
        lines.append("`main` also has changes that need no minor (%s). A minor carries nothing else (ADR-0010): when it "
                     "can wait, let a patch ship them first" % node_track._links(light))
    return lines


def decide(facts, now, event, sections=None):
    """(cut.Plan, the Patch or None, what the bot did not make). action: nothing, wait, stop or write.
    sections(world): as for cut.decide()."""
    plan, left = cut.Plan(cut.STOP, None, None, {}, [], [], [], {}, None, None), []
    clock = event == "schedule"
    try:
        warned = eol.warned(facts) if clock else None
        if clock and not warned:
            return plan._replace(action=cut.NOTHING, lines=[
                "Kubernetes and Fedora are both more than %d months from their end of life" % eol.MONTHS_BEFORE]), None, []
        world = cut.read_world(facts, now, "minor", False)
        plan = plan._replace(pull=world.pull, lines=list(world.left_out))
        if clock and world.pull:
            return plan._replace(action=cut.NOTHING, lines=[
                "#%d is open, and the clock never writes it new: start %s for that" % (world.pull, START)]), None, []
        closed = [name for name in facts.json("branches.json") if bot_branches.is_one_of(BRANCH, name)]
        if clock and closed:
            # who merges one deletes its branch with it, and the bot does when it closes one
            return plan._replace(action=cut.NOTHING, lines=[
                "the branch `%s` is there without a pull request: somebody closed that one, and the clock opens no other. "
                "Start %s for one, or delete the branch" % (closed[0], START)]), None, []
        failed = node_track.red_main(facts.json("main-runs.json"), now)
        holds = world.holds + ([failed] if failed else [])
        ships = classifier.classify("node", facts)
        plan = plan._replace(waits=[hold.why for hold in holds], since={hold.why: hold.since for hold in holds})
        if holds:
            # what an open release has not tagged yet looks like changes that nobody classified
            return plan._replace(action=cut.WAIT), None, []
        if ships["gaveUp"]:
            raise FactError("whether %s, the minor that was given up, is repaired on main: a person prepares the one "
                            "that takes its place (docs/releasing.md, \"The next minor\")" % ships["gaveUp"])
        version = next_minor(world)
        row = node_track._row(world.doc, entry.image_release(world.doc, version))
        moves, left = choose(facts, row, warned)
        plan = plan._replace(red=ships["red"], lines=plan.lines + classifier.lines(ships))
        if plan.red:
            return plan, None, left
        args = load_pinned(facts.repo_path)
        there = _minor(args["ARG KUBERNETES_VERSION"]) != _minor(row["kubernetes"]) \
            or int(args["ARG FEDORA_MAJOR"]) != row["fedora"]
        if not moves and not there and ships["class"] != "minor":
            return plan._replace(action=cut.NOTHING, lines=plan.lines + [
                "Nothing on main needs a minor, and the bot can make none"]), None, left
        patch = make(facts, world, ships, version, row, moves)
        accepted = acceptances.load_acceptances(facts.repo_path(ACCEPTANCES))
        text, problems = sections(world) if sections else (cut.NOT_KNOWN, [])
        components, operator, _ = cut.moves_of(facts)
        texts = {path: cut.read_text(facts.repo_path(path)) for path in SOURCES}
        made = files(patch, texts, row, graph_notes(patch, row, components, operator),
                     notes(patch, row, text, accepted), accepted)
        wrong = node_track.wrong_version(world, version, cluster_patches.load_text(made[cluster_patches.RELEASES]))
        plan = plan._replace(version=version, image=patch.previous, files=made, red=problems + wrong)
        return plan._replace(action=cut.STOP if plan.red else cut.WRITE), patch, left + _more(facts, ships, moves)
    except (FactError, EditError, EntryError, PolicyError, PinError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:
        why = str(exc) if isinstance(exc, (FactError, EditError, EntryError, PolicyError, PinError)) else \
            "the facts are not in the format of cut-facts.sh: %r" % exc
        return plan._replace(action=cut.STOP, red=plan.red + ["could not check: %s" % why]), None, left
