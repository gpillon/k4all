# SPDX-License-Identifier: GPL-3.0-or-later
"""The chart pins of a release manifest, and which ones changed."""

import collections
import copy
import json
import re

VERSION = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)([-+][0-9A-Za-z.+-]+)?$")
SET_KEY = re.compile(r"^[^\s.,=\[\]{}\\]+(\.[^\s.,=\[\]{}\\]+)*$")

# repo is empty for an OCI chart, whose chart is the whole oci:// reference.
Pin = collections.namedtuple("Pin", "repo chart version namespace values")


class PlanError(Exception):
    """A manifest, or a pin in it, that cannot be read."""


def yaml_documents(text):
    """The YAML documents of ``text`` as Kubernetes and Helm read them: PyYAML
    alone makes dates of dates and refuses the plain `=` some CRDs have in an
    enum. ValueError when it is not YAML."""
    import yaml

    class Loader(getattr(yaml, "CSafeLoader", yaml.SafeLoader)):
        yaml_implicit_resolvers = {
            first: [(tag, regexp) for tag, regexp in resolvers
                    if tag not in ("tag:yaml.org,2002:timestamp", "tag:yaml.org,2002:value")]
            for first, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()}

    try:
        return list(yaml.load_all(text, Loader=Loader))
    except yaml.YAMLError as exc:
        raise ValueError("not YAML: %s" % " ".join(str(exc).split())) from None


def _set_value(text):
    """The value of a `--set key=value`, with the type Helm gives it."""
    if text in ("true", "false", "null"):
        return {"true": True, "false": False, "null": None}[text]
    if re.match(r"^(0|-?[1-9]\d*)$", text):
        return int(text)
    return text


def _apply_set(values, arg):
    """Applies one helmArg to ``values`` as the operator does (Helm's --set).
    Lists and escapes are refused: a wrong guess would check other values."""
    if not isinstance(arg, str):
        raise PlanError("helmArg %r is not a string" % (arg,))
    text = re.sub(r"^--set[ =]", "", arg)
    if text.startswith("-") or re.search(r"[\\{}]", text):
        raise PlanError("helmArg %r: only --set KEY=VALUE can be read here" % arg)
    for pair in text.split(","):
        key, sep, value = pair.partition("=")
        if not sep or not SET_KEY.match(key):
            raise PlanError("helmArg %r: only --set KEY=VALUE can be read here" % arg)
        node = values
        *parents, last = key.split(".")
        for parent in parents:
            if not isinstance(node.get(parent), dict):
                node[parent] = {}
            node = node[parent]
        node[last] = _set_value(value)


def _pin(comp, step):
    """The Pin of a component at its version, or at a step of its upgrade
    path: a step's values and helmArgs replace the component's."""
    step = step or {}
    version = step.get("version") if step else comp.get("version")
    if not isinstance(version, str) or not VERSION.match(version):
        raise PlanError("%r is not a chart version" % (version,))
    repo, chart = comp.get("repo"), comp.get("chart")
    if not isinstance(repo, str) or not repo:
        raise PlanError("no repo")
    if comp["type"] == "helm-oci":
        repo, chart = "", repo if repo.startswith("oci://") else "oci://" + repo
    elif not isinstance(chart, str) or not chart:
        raise PlanError("no chart")
    values = copy.deepcopy(step.get("values", comp.get("values")) or {})
    args = step.get("helmArgs", comp.get("helmArgs")) or []
    if not isinstance(values, dict) or not isinstance(args, list):
        raise PlanError("values is not a mapping, or helmArgs not a list")
    for arg in args:
        _apply_set(values, arg)
    return Pin(repo, chart, version, comp.get("namespace") or "default", values)


def chart_pins(text):
    """{component: [Pin]} of a release manifest: each component's version
    first, then the steps of its upgrade path. PlanError when it cannot be
    read."""
    try:
        [manifest] = yaml_documents(text)
        components = manifest["spec"]["components"]
        items = list(components.items())
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise PlanError("no spec.components: %s" % exc) from None
    pins = {}
    for name, comp in items:
        if not isinstance(comp, dict):
            raise PlanError("%s: not a mapping" % name)
        if comp.get("type") not in ("helm", "helm-oci"):
            continue
        steps = comp.get("upgradePath") or []
        if not isinstance(steps, list) or not all(isinstance(s, dict) and s for s in steps):
            raise PlanError("%s: upgradePath is not a list of steps" % name)
        try:
            pins[name] = [_pin(comp, step) for step in [None] + steps]
        except PlanError as exc:
            raise PlanError("%s: %s" % (name, exc)) from None
    return pins


def _numbers(pin):
    return tuple(int(part) for part in VERSION.match(pin.version).groups()[:3])


def _replaced(step, old):
    """The pin of ``old`` that a new upgrade path step follows: the one of
    its own line (major.minor), else the highest one below it."""
    line = [pin for pin in old if _numbers(pin)[:2] == _numbers(step)[:2]]
    below = [pin for pin in old if _numbers(pin) <= _numbers(step)]
    return max(line or below, key=_numbers) if line or below else min(old, key=_numbers)


def plan(old, new):
    """The changed chart pins between two chart_pins(), and the charts to
    pull and render to check them:

      changes  [{component, old, new}]  render ids; old is null for a chart
                                        that was not in the manifest
      renders  [{id, component, namespace, repo, chart, version, values}]
    """
    changes, renders = [], {}

    def render(side, name, pin):
        key = "%s-%s-%s" % (name, side, pin.version)
        renders[key] = dict(id=key, component=name, **pin._asdict())
        return key

    for name, pins in new.items():
        before = old.get(name, [])
        known = [pin[:3] for pin in before]
        for i, pin in enumerate(pins):
            # the component's own version against its own, a step against all
            if pin[:3] in (known if i else known[:1]):
                continue
            was = None
            if before:
                was = render("old", name, _replaced(pin, before) if i else before[0])
            changes.append({"component": name, "old": was, "new": render("new", name, pin)})
    return {"changes": changes, "renders": json.loads(json.dumps(list(renders.values())))}
