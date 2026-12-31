# SPDX-License-Identifier: GPL-3.0-or-later
"""Whether the upgrade tool's work before the reboot changed (k4all#241).

Up to the reboot a hop runs with the tool of the release the node leaves
(ADR-0004). So a release that changes that work cannot be skipped: every
later release has a minFrom that names it or a newer one (ADR-0012).

The fingerprint of that work is the code reached from ENTRY_POINTS without
going through STOPS, function by function and constant by constant, plus the
files in OTHER_FILES. Comments, docstrings, formatting and moved code do not
count. Text in the code does (it may be a command). Code that both sides of
the reboot use counts: a false alarm costs one line in KNOWN_SKIPPABLE, a miss lets
nodes skip a release they need. The tools are parsed, never run.
"""

import ast
import os
import re
import subprocess

from release_planner import fragments

TOOL = "bootc/overlay/usr/local/bin/k4all-upgrade"
# What else runs, or is read, before the reboot.
OTHER_FILES = (
    "bootc/overlay/usr/local/bin/k4all-backup.sh",          # BACKUP
    "bootc/overlay/usr/local/share/k4all-upgrade.yaml.default",
    "bootc/systemd/k4all-upgrade.service",
    "bootc/systemd/k4all-upgrade.timer",
    "bootc/systemd/k4all-upgrade-agent.service",
    "bootc/systemd/k4all-upgrade-agent.timer",
)

# Who starts a hop. The phases follow from `drive`, through Upgrader.STEPS.
# test_pre_reboot.py fails when a command of the tool is in neither list, or
# when a name of these lists is no longer in the tool.
ENTRY_POINTS = (
    "cmd_run", "cmd_auto", "cmd_agent",
    "_may_retry_parked",        # `resume` by hand, for a hop that waits
    "load_config", "Lock",      # main uses them before every command
)
# Not the work before the reboot of a hop.
STOPS = (
    # after the reboot: the tool of the new release
    "Upgrader.post_boot", "Upgrader.sync", "Upgrader.commit",
    "Upgrader.rollback", "cmd_resume", "cmd_sync_manifest",
    # the sync of a cluster patch: no hop, no reboot (k4all#300)
    "Upgrader._run_cluster_sync",
    # the node's settings, which the agent applies between hops
    "node_settings_pass",
    # they start no hop
    "cmd_plan", "cmd_status", "cmd_clear_hold", "cmd_kube_vip_manifest",
    "cmd_check_endpoint",
)

# How the tool names the objects of its two big classes. Only what is used of
# them counts; of any other class, all of it.
RECEIVERS = {"upgrader": "Upgrader", "host": "Host"}

# Releases that changed the work before the reboot and that a later release
# lets nodes skip all the same: {version: why}. test_pre_reboot.py fails for
# any other. A new line needs a review of the release's diff; to raise the
# later releases' minFrom is the normal way out.
KNOWN_SKIPPABLE = {
    # Past failures. They were published before this check and before
    # ADR-0012; their graph entries cannot change any more.
    "v2.6.1": "STAGE matches an image by its index digest, stopping pods that "
              "fail to stop is logged once, a new plan keeps the history",
    "v2.6.2": "BACKUP saves the node's IP, its active connections and its own "
              "/etc files (k4all-backup.sh)",
    "v2.6.6": "PREFLIGHT holds on a budget that allows no disruption (#87), a "
              "saved plan is checked again (#73), DRAIN labels its node (#86)",
    # On purpose: see the comment of v2.7.4 in releases.yaml.
    "v2.7.3": "PREFLIGHT takes the operator's verdict for no release as "
              "stale (k4all-operator#112); it does no new work",
}


def _docstrings_removed(tree):
    for node in ast.walk(tree):
        body = getattr(node, "body", None)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) \
                and body and isinstance(body[0], ast.Expr) \
                and isinstance(body[0].value, ast.Constant) \
                and isinstance(body[0].value.value, str):
            node.body = body[1:] or [ast.Pass()]
    return tree


def _bound_names(statement):
    if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return [statement.name]
    if isinstance(statement, (ast.Import, ast.ImportFrom)):
        return [(alias.asname or alias.name).split(".")[0] for alias in statement.names]
    return sorted({node.id for node in ast.walk(statement)
                   if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)})


def _self_attribute(statement):
    """x of a statement `self.x = value`, else None."""
    if isinstance(statement, ast.Assign) and len(statement.targets) == 1:
        target = statement.targets[0]
        if isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name) \
                and target.value.id == "self":
            return target.attr
    return None


def _units(tree):
    """{name: [nodes]}: the top-level names of the tool, and Class.name for
    what the classes of RECEIVERS hold. What __init__ sets is a unit of its
    own: a new attribute that only the sync reads is no work before the
    reboot."""
    units = {}
    for statement in tree.body:
        if isinstance(statement, ast.ClassDef) and statement.name in RECEIVERS.values():
            for member in statement.body:
                if isinstance(member, ast.FunctionDef) and member.name == "__init__":
                    rest = []
                    for line in member.body:
                        name = _self_attribute(line)
                        if name:
                            units.setdefault("%s.%s" % (statement.name, name),
                                             []).append(line)
                        else:
                            rest.append(line)
                    member.body = rest or [ast.Pass()]
                for name in _bound_names(member):
                    units.setdefault("%s.%s" % (statement.name, name), []).append(member)
        elif isinstance(statement, (ast.Import, ast.ImportFrom)):
            for alias in statement.names:
                one = ast.Import([alias]) if isinstance(statement, ast.Import) \
                    else ast.ImportFrom(statement.module, [alias], statement.level)
                units.setdefault(_bound_names(one)[0], []).append(one)
        else:
            for name in _bound_names(statement):
                units.setdefault(name, []).append(statement)
    return units


def _receiver(node, own_class):
    """The class of RECEIVERS that the expression ``node`` is an object of."""
    if isinstance(node, ast.Name):
        return own_class if node.id == "self" else RECEIVERS.get(node.id)
    if isinstance(node, ast.Attribute):         # self.host, upgrader.host
        return RECEIVERS.get(node.attr)
    return None


def _used_by(name, nodes):
    """The names that a unit may use."""
    own_class = name.split(".")[0] if "." in name else None
    for node in (inner for outer in nodes for inner in ast.walk(outer)):
        if isinstance(node, ast.Name):
            yield node.id
            if node.id in RECEIVERS.values():
                yield node.id + ".__init__"
        elif isinstance(node, ast.Attribute):
            owner = _receiver(node.value, own_class)
            if owner:
                yield "%s.%s" % (owner, node.attr)
        elif name == "Upgrader.STEPS" and isinstance(node, ast.Constant):
            yield "Upgrader.%s" % node.value    # drive calls them by name


def _tool_units(text):
    return _units(_docstrings_removed(ast.parse(text)))


def unlisted(text):
    """What ENTRY_POINTS and STOPS miss of the tool ``text``: its commands in
    neither list, and the listed names that it does not have."""
    units, listed = _tool_units(text), set(ENTRY_POINTS + STOPS)
    return (sorted(name for name in units
                   if name.startswith("cmd_") and name not in listed),
            sorted(listed - set(units)))


def _shell_or_unit(text):
    """Without comment lines and blank lines, except inside a here-document."""
    lines, end = [], None
    for line in text.splitlines():
        if end is not None:
            lines.append(line)
            if line.lstrip("\t") == end:
                end = None
            continue
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        lines.append(line)
        opened = re.search(r"(?<!<)<<-?\s*[\"']?(\w+)", line)
        if opened:
            end = opened.group(1)
    return "\n".join(lines)


def _other_file(path, text):
    if path.endswith(".yaml.default"):
        import yaml
        try:
            return repr(yaml.safe_load(text))
        except yaml.YAMLError as exc:
            raise ValueError("%s is not valid YAML: %s" % (path, exc)) from None
    return _shell_or_unit(text)


def fingerprint(files):
    """{name: normalised content} of the work before the reboot, from
    ``files``: {path: text} of TOOL and OTHER_FILES."""
    if TOOL not in files:
        raise ValueError("no %s" % TOOL)
    units = _tool_units(files[TOOL])
    found, todo = {}, list(ENTRY_POINTS)
    while todo:
        name = todo.pop()
        if name in found or name in STOPS or name not in units:
            continue
        found[name] = "\n".join(ast.dump(node) for node in units[name])
        todo.extend(_used_by(name, units[name]))
    for path in OTHER_FILES:
        if path in files:
            found[os.path.basename(path)] = _other_file(path, files[path])
    return found


def changes(old, new):
    """What differs between two fingerprints, as a sorted list of texts."""
    out = []
    for name in sorted(set(old) | set(new)):
        if name not in new:
            out.append("%s removed" % name)
        elif name not in old:
            out.append("%s added" % name)
        elif old[name] != new[name]:
            out.append("%s changed" % name)
    return out


def files_in_tree(repo):
    """The ``files`` of a working tree."""
    files = {}
    for path in (TOOL,) + OTHER_FILES:
        try:
            with open(os.path.join(repo, path), encoding="utf-8") as fh:
                files[path] = fh.read()
        except FileNotFoundError:
            pass
    return files


def files_at(repo, tag):
    """The ``files`` of a release, from its tag. LookupError without it."""
    def git(*args):
        return subprocess.run(("git", "-C", repo) + args, capture_output=True,
                              encoding="utf-8", check=True).stdout
    ref = "refs/tags/%s" % tag
    try:
        git("rev-parse", "--verify", "--quiet", ref + "^{commit}")
    except subprocess.CalledProcessError:
        raise LookupError("tag %s is not in this checkout" % tag) from None
    there = git("ls-tree", "-r", "--name-only", "--full-tree", ref, "--",
                TOOL, *OTHER_FILES).splitlines()
    return {path: git("show", "%s:%s" % (ref, path)) for path in there}


def changed_since(repo, tag):
    """What changed in the work before the reboot between the release ``tag``
    and the working tree of ``repo``: a list of texts, empty when nothing
    did. LookupError without the tag, ValueError when a tool cannot be read."""
    return changes(fingerprint(files_at(repo, tag)),
                   fingerprint(files_in_tree(repo)))


def _fragments_of(repo, old, new):
    """[N] of the change fragments that say `preReboot: true` and that main got or lost between
    the tags ``old`` and ``new``. The pull request of a release takes out the ones that it ships,
    but not the one of a change that was merged after it was written: that one stays on main."""
    def git(*args):
        return subprocess.run(("git", "-C", repo) + args, capture_output=True,
                              encoding="utf-8", check=True).stdout
    old, new, found = "refs/tags/" + old, "refs/tags/" + new, set()

    def look(which, before, after, tree):
        for path in git("diff", "--name-only", "--no-renames", "--diff-filter=" + which, before, after,
                        "--", fragments.CHANGES).splitlines():
            number = fragments.number_of(path)
            try:
                if number and fragments.parse(git("show", "%s:%s" % (tree, path)), path).pre_reboot:
                    found.add(number)
            except fragments.FragmentError:
                found.add(number)       # nobody knows what it said
    for commit in git("log", "--first-parent", "-m", "--format=%H", "--diff-filter=D",
                      "%s..%s" % (old, new), "--", fragments.CHANGES).split():
        look("D", commit + "^", commit, commit + "^")
    look("AM", old, new, new)
    return sorted(found)


def changed_by_release(repo, releases):
    """{version: what it changed in the work before the reboot, as texts} of the patches of
    the newest stream in ``releases``, the graph as the upgrade tool loads it, by the
    detector and by the change fragments that each one shipped. No later release may skip one
    that has something here. LookupError, ValueError."""
    releases = [rel for rel in releases if not rel.blocked]
    out = {}
    for old, new in zip(releases, releases[1:]):
        if new.key[:2] != releases[-1].key[:2] or new.key[2] == 0:
            continue
        out[new.version] = []
        if new.version not in KNOWN_SKIPPABLE:
            out[new.version] = changes(fingerprint(files_at(repo, old.version)),
                                       fingerprint(files_at(repo, new.version))) + [
                "the change fragment of #%d" % number
                for number in _fragments_of(repo, old.version, new.version)]
    return out


def skippable_changes(releases, fingerprint_of, known=()):
    """The releases that changed the work before the reboot and that a later
    one lets nodes skip: [(version, changes, versions of the later ones)].

    ``releases``: the graph, as the upgrade tool loads it. ``known``: versions
    to leave out, such as KNOWN_SKIPPABLE. A blocked release
    is on no path, so its change counts for the next one. A minor passes by
    itself: the graph's rules let no later release skip it."""
    releases = [rel for rel in releases if not rel.blocked]
    out = []
    for index in range(1, len(releases)):
        rel = releases[index]
        skipping = [later.version for later in releases[index + 1:]
                    if later.min_from_key < rel.key]
        if not skipping or rel.version in known:
            continue
        changed = changes(fingerprint_of(releases[index - 1].version),
                          fingerprint_of(rel.version))
        if changed:
            out.append((rel.version, changed, skipping))
    return out
