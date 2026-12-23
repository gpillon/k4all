# SPDX-License-Identifier: GPL-3.0-or-later
"""Whether a chart takes k4all's values, as Helm decides it.

Helm checks the chart's own values with ours on top (a null of ours removes
the chart's), against the values.schema.json of the chart and of each
subchart that is on. `import-values` of a dependency is not read."""

import copy
import json
import os

from .chart_pins_plan import yaml_documents


def _mapping(directory, name):
    """The mapping in a YAML file of a chart; {} when there is no file."""
    path = os.path.join(directory, name)
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as fh:
        try:
            docs = yaml_documents(fh.read())
        except ValueError as exc:
            raise ValueError("%s: %s" % (name, exc)) from None
    doc = docs[0] if docs else None
    if not isinstance(doc or {}, dict):
        raise ValueError("%s is not a mapping" % name)
    return doc or {}


def _coalesce(values, defaults):
    """``values`` with the ``defaults`` it does not set; a null removes one."""
    merged = dict(values)
    for key, default in defaults.items():
        if key not in merged:
            merged[key] = copy.deepcopy(default)
        elif merged[key] is None:
            del merged[key]
        elif isinstance(merged[key], dict) and isinstance(default, dict):
            merged[key] = _coalesce(merged[key], default)
    return merged


def _lookup(values, path):
    for key in path.split("."):
        values = values.get(key) if isinstance(values, dict) else None
    return values


def _is_on(dependency, values):
    """Whether Helm renders a dependency: its first condition that is a bool
    decides, then its tags."""
    for path in (dependency.get("condition") or "").split(","):
        value = _lookup(values, path.strip()) if path.strip() else None
        if isinstance(value, bool):
            return value
    tags = [_lookup(values, "tags.%s" % tag) for tag in dependency.get("tags") or []]
    return True in tags or False not in tags


def _subcharts(directory, values):
    """(key in the values, directory) of each subchart that is on."""
    vendored = {}
    parent = os.path.join(directory, "charts")
    for entry in sorted(os.listdir(parent)) if os.path.isdir(parent) else []:
        path = os.path.join(parent, entry)
        if os.path.exists(os.path.join(path, "Chart.yaml")):
            vendored[_mapping(path, "Chart.yaml").get("name")] = path
    declared = _mapping(directory, "Chart.yaml").get("dependencies") or []
    for dependency in declared:
        if not _is_on(dependency, values):
            continue
        if dependency["name"] not in vendored:
            raise ValueError("the subchart %s is not in the chart" % dependency["name"])
        yield dependency.get("alias") or dependency["name"], vendored[dependency["name"]]
    names = {dependency["name"] for dependency in declared}
    for name, path in vendored.items():
        if name not in names:
            yield name, path


def _where(path, error):
    for part in error.absolute_path:
        path += "[%d]" % part if isinstance(part, int) else ".%s" % part
    return path or "(top level)"


def _message(error):
    """The library's message, which starts with the value: short."""
    text = " ".join(error.message.split())
    return text if len(text) <= 240 else "%s ... %s" % (text[:80], text[-150:])


def _schema_errors(directory, values, path):
    """The errors of ``values`` against the chart's own schema; None when it
    has none."""
    import jsonschema
    import jsonschema_specifications
    import referencing.exceptions
    file = os.path.join(directory, "values.schema.json")
    if not os.path.exists(file):
        return None
    try:
        with open(file, encoding="utf-8") as fh:
            schema = json.load(fh)
        validator = jsonschema.validators.validator_for(
            schema, default=jsonschema.Draft202012Validator)
        validator.check_schema(schema)
        # with this registry a $ref to another site is an error, not a download
        checker = validator(schema, registry=jsonschema_specifications.REGISTRY)
        errors = sorted(checker.iter_errors(values), key=lambda error: _where("", error))
    except (ValueError, jsonschema.SchemaError, referencing.exceptions.Unresolvable) as exc:
        text = " ".join(str(exc).split())
        raise ValueError("values.schema.json%s: %s"
                         % (" of " + path if path else "", text[:200])) from None
    return ["%s: %s" % (_where(path, error), _message(error)) for error in errors]


def _computed(directory, values):
    """The values Helm hands to a chart, with its subcharts' under their
    keys, and [(path, directory, values)] of the chart and each subchart that
    is on."""
    merged = _coalesce(values, _mapping(directory, "values.yaml"))
    charts = [("", directory, merged)]
    for key, subchart in _subcharts(directory, merged):
        own = merged.get(key) or {}
        if not isinstance(own, dict):
            raise ValueError("the values of the subchart %s are not a mapping" % key)
        shared = _coalesce(merged.get("global") or {}, own.get("global") or {})
        merged[key], below = _computed(subchart, dict(own, **{"global": shared}))
        charts += [(".%s%s" % (key, path), where, each) for path, where, each in below]
    return merged, charts


def check(directory, values):
    """What the schemas of the chart in ``directory`` refuse in ``values``,
    one line each with the path; None when it has no schema. ValueError when
    the chart cannot be read."""
    if not os.path.exists(os.path.join(directory, "Chart.yaml")):
        raise ValueError("the chart was not pulled")
    try:
        _, charts = _computed(directory, values)
    except (AttributeError, KeyError, TypeError) as exc:
        raise ValueError("Chart.yaml: %r" % exc) from None
    found = [_schema_errors(where, each, path) for path, where, each in charts]
    if all(errors is None for errors in found):
        return None
    return [error for errors in found for error in errors or []]
