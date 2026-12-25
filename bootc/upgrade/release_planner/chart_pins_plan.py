# SPDX-License-Identifier: GPL-3.0-or-later
"""The Helm charts and the manifests that a release manifest pins, and which
ones changed."""

import collections
import copy
import json
import re

from release_planner.policy import image_uses

VERSION = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)([-+][0-9A-Za-z.+-]+)?$")
SET_KEY = re.compile(r"^[^\s.,=\[\]{}\\]+(\.[^\s.,=\[\]{}\\]+)*$")

# repo is empty for an OCI chart, whose chart is the whole oci:// reference.
Pin = collections.namedtuple("Pin", "repo chart version namespace values patches")
# A component of type manifest. urls: its sources, filled in. In both kinds the
# first three fields say what is fetched: another one is a changed pin. The
# last, k4all's patches, is not in the renders: they show what upstream ships.
Manifest = collections.namedtuple(
    "Manifest", "sources urls version inlineManifests patchedCrds patches")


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


def _list(comp, key, kind):
    items = comp.get(key) or []
    if not isinstance(items, list) or not all(isinstance(item, kind) for item in items):
        raise PlanError("%s: not a list, or an item of it is not a %s" % (key, kind.__name__))
    return items


def _manifest(comp, version):
    """The Manifest of a component at ``version``, read and filled in as the
    operator does it. CRDs do not depend on the architecture."""
    sources = _list(comp, "sources", str)
    if not sources and comp.get("source"):
        sources = [str(comp["source"])]
    urls = [source.replace("{{ version }}", version).replace("{{ arch }}", "amd64")
            for source in sources]
    patches = _list(comp, "patches", dict)
    targets = [patch.get("target") or {} for patch in patches]
    return Manifest(sources, urls, version, _list(comp, "inlineManifests", str),
                    [str(target.get("name")) for target in targets
                     if target.get("kind") == "CustomResourceDefinition"], patches)


def _pin(comp, step):
    """The Pin or Manifest of a component at its version, or at a step of its
    upgrade path: a step's values and helmArgs replace the component's."""
    step = step or {}
    version = step.get("version") if step else comp.get("version")
    if not isinstance(version, str) or not VERSION.match(version):
        raise PlanError("%r is not a version" % (version,))
    if comp["type"] == "manifest":
        return _manifest(comp, version)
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
    return Pin(repo, chart, version, comp.get("namespace") or "default", values,
               _list(comp, "patches", dict))


def component_pins(text):
    """{component: [Pin or Manifest]} of a release manifest: each component's
    version first, then the steps of its upgrade path. PlanError when it cannot
    be read. Binaries and static pods bring no CRDs and are left out."""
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
        if comp.get("type") not in ("helm", "helm-oci", "manifest"):
            continue
        steps = comp.get("upgradePath") or []
        if not isinstance(steps, list) or not all(isinstance(s, dict) and s for s in steps):
            raise PlanError("%s: upgradePath is not a list of steps" % name)
        try:
            pins[name] = [_pin(comp, step) for step in [None] + steps]
        except PlanError as exc:
            raise PlanError("%s: %s" % (name, exc)) from None
    return pins


def numbers(version):
    """The three numbers of a pinned version (VERSION)."""
    return tuple(int(part) for part in VERSION.match(version).groups()[:3])


def _numbers(pin):
    return numbers(pin.version)


def _replaced(step, old):
    """The pin of ``old`` that a new upgrade path step follows: the one of
    its own line (major.minor), else the highest one below it."""
    line = [pin for pin in old if _numbers(pin)[:2] == _numbers(step)[:2]]
    below = [pin for pin in old if _numbers(pin) <= _numbers(step)]
    return max(line or below, key=_numbers) if line or below else min(old, key=_numbers)


def _app_images(pin, repositories):
    """{repository: what k4all's values have of it} for a chart's own images."""
    values = getattr(pin, "values", None)
    return {repository: set(image_uses(values, repository)) for repository in repositories}


def plan(old, new, app_images, values=False):
    """The changed pins between two component_pins(), and the charts to pull
    and render and the sources to fetch to check them. ``app_images``:
    {component: the image repositories that its values take from the chart}; a
    change of such an image is a changed pin too. With ``values`` so is any
    other change of what runs: k4all's values, inline manifests and patches.

      changes  [{component, old, new}]  render ids; old is null for a
                                        component that was not in the manifest
      renders  [{id, component, namespace, repo, chart, version, values}],
               with appImages, those repositories, where the values must have
               the chart's own image, or
               [{id, component, sources, urls, version, inlineManifests,
                 patchedCrds}]
    """
    changes, renders = [], {}

    def render(side, name, pin):
        key = "%s-%s-%s" % (name, side, pin.version)
        renders[key] = dict(id=key, component=name, **pin._asdict())
        del renders[key]["patches"]
        return key

    for name, pins in new.items():
        before = old.get(name, [])
        size = None if values else 3
        known = [pin[:size] for pin in before]
        for i, pin in enumerate(pins):
            # the component's own version against its own, a step against all
            images = [] if i or not hasattr(pin, "values") else app_images.get(name, [])
            if pin[:size] in (known if i else known[:1]) and (
                    not images or _app_images(pin, images) == _app_images(before[0], images)):
                continue
            was = None
            if before:
                was = render("old", name, _replaced(pin, before) if i else before[0])
            changes.append({"component": name, "old": was, "new": render("new", name, pin)})
            if images:
                renders[changes[-1]["new"]]["appImages"] = list(images)
    return {"changes": changes, "renders": json.loads(json.dumps(list(renders.values())))}
