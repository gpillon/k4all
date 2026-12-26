# SPDX-License-Identifier: GPL-3.0-or-later
"""Moves pins in the text of the release manifest.

Only the version text changes: a YAML round trip would lose the comments and
the layout. The YAML parser says where each value is in the text, so of two
equal versions the right one moves.
"""

import re

from release_planner.bumps import VERSION
from release_planner.policy import PinError, read_pin

STEP = re.compile(r"^(?P<name>[^/]+?)(?:\.upgradePath\[(?P<step>\d+)\])?\.version$")


class EditError(Exception):
    """A pin cannot be moved by changing its text."""


def _value(node, key):
    """The node at ``key`` of a mapping node, or None."""
    for name, value in getattr(node, "value", None) or []:
        if name.value == key:
            return value
    return None


def _scalar(text, node, move):
    """The edit of a scalar that is the version and nothing else."""
    start, end = node.start_mark.index, node.end_mark.index
    if text[start:end].strip("'\"") != move["from"]:
        raise EditError("%s is not written as %s" % (move["pin"], move["from"]))
    start = text.index(move["from"], start)
    return start, start + len(move["from"]), move["to"]


def _component(text, components, move):
    where = STEP.match(move["pin"])
    node = _value(components, where["name"]) if where else None
    if node is not None and where["step"]:
        steps = _value(node, "upgradePath")
        steps = steps.value if steps is not None else []
        node = steps[int(where["step"])] if int(where["step"]) < len(steps) else None
    node = _value(node, "version")
    if node is None:
        raise EditError("no %s in the release manifest" % move["pin"])
    return [_scalar(text, node, move)]


def _image(text, root, move):
    """Every use of an image: as REPOSITORY:TAG in a value, also inside the
    text of an inline manifest, and as Helm values that split it."""
    digest = move.get("digest")
    use = re.compile(r"(?<![\w./-])%s:(%s)%s(?![\w.@-])" % (
        re.escape(move["pin"]), re.escape(move["from"]),
        "@(%s)" % re.escape(digest["from"]) if digest else ""))
    edits, nodes, seen = [], [root], set()
    while nodes:
        node = nodes.pop()
        if id(node) in seen:        # an alias is its anchor's node
            continue
        seen.add(id(node))
        if node.id == "mapping":
            nodes += [value for _, value in node.value]
            repository, tag = _value(node, "repository"), _value(node, "tag")
            if tag is not None and tag.id == "scalar" and repository is not None \
                    and repository.value == move["pin"]:
                edits.append(_scalar(text, tag, move))
        elif node.id == "sequence":
            nodes += node.value
        else:
            for found in use.finditer(text, node.start_mark.index, node.end_mark.index):
                edits.append(found.span(1) + (move["to"],))
                if digest:
                    edits.append(found.span(2) + (digest["to"],))
    if not edits:
        raise EditError("no image %s:%s in the release manifest" % (move["pin"], move["from"]))
    return edits


def apply(text, moves):
    """``text`` with the ``moves`` ([{pin, from, to, digest?}] of `bump`)
    applied. EditError, and no text, when one of them cannot be."""
    import yaml
    root = yaml.compose(text, Loader=yaml.SafeLoader)
    components = _value(_value(root, "spec"), "components")
    edits = []
    for move in moves:
        edits += (_image(text, components, move) if "/" in move["pin"]
                  else _component(text, components, move))
    for start, end, new in sorted(edits, reverse=True):
        text = text[:start] + new + text[end:]
    _verify(yaml.safe_load(text)["spec"]["components"], moves)
    return text


def add_step(text, name, version):
    """``text`` with ``version`` as the new last step of the component upgrade path of
    ``name``, written as the steps before it. EditError."""
    import yaml
    node = _value(_value(_value(yaml.compose(text, Loader=yaml.SafeLoader), "spec"), "components"),
                  name)
    path = _value(node, "upgradePath")
    last = path.value[-1] if path is not None and path.value else None
    row = _value(last, "version")
    if row is None or path.flow_style or len(last.value) != 1 or VERSION.fullmatch(version) is None:
        raise EditError("%s has no upgradePath that a step can be added to" % name)
    start = text.rindex("\n", 0, last.start_mark.index) + 1
    end = text.find("\n", row.end_mark.index) + 1 or len(text)
    if text[start:last.start_mark.index].strip() != "-":
        raise EditError("the last step of %s is not on a line of its own" % name)
    value = text[row.start_mark.index:row.end_mark.index].replace(row.value, version)
    line = text[start:row.start_mark.index] + value + "\n"
    old = yaml.safe_load(text)
    text = text[:end] + line + text[end:]
    old["spec"]["components"][name]["upgradePath"].append({"version": version})
    if yaml.safe_load(text) != old:
        raise EditError("the new step of %s changes something else" % name)
    return text


def read_move(components, pin):
    """(version text, digest or None) at the ``pin`` of a move, also of an
    upgradePath step. PinError."""
    step = STEP.match(pin)
    if not (step and step["step"]):
        return read_pin(components, pin)
    try:
        return str(components[step["name"]]["upgradePath"][int(step["step"])]["version"]), None
    except (KeyError, IndexError, TypeError):
        raise PinError("no pin %s in the release manifest" % pin) from None


def _verify(components, moves):
    """Reads each pin back as the planner reads it everywhere else."""
    for move in moves:
        try:
            found = read_move(components, move["pin"])
        except PinError as exc:
            raise EditError(str(exc)) from None
        if found != (move["to"], (move.get("digest") or {}).get("to")):
            raise EditError("%s is %s after the edit, not %s"
                            % (move["pin"], found[0], move["to"]))
