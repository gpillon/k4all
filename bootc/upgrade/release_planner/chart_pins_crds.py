# SPDX-License-Identifier: GPL-3.0-or-later
"""Which changes between two sets of CRDs are not additive.

Not looked at: tighter patterns and bounds, CEL rules, defaults, and what
anyOf, oneOf and not say. They change in most upstream releases."""

import json


def crds_of(docs):
    """{name: spec} of the CRDs among rendered documents. ValueError when a
    CRD cannot be read."""
    crds = {}
    for doc in docs:
        if not isinstance(doc, dict):
            continue
        if doc.get("kind") == "List":
            crds.update(crds_of(doc.get("items") or []))
        elif doc.get("kind") == "CustomResourceDefinition":
            try:
                spec = doc["spec"]
                for version in spec["versions"]:
                    version["name"], version["served"], version["storage"]
                crds[doc["metadata"]["name"]] = spec
            except (KeyError, TypeError):
                raise ValueError("a CRD without name or versions") from None
    return crds


def _all_of(schema):
    return [schema] + [each for each in schema.get("allOf") or [] if isinstance(each, dict)]


def _required(schema):
    return {name for each in _all_of(schema) for name in each.get("required") or []}


def _enum(schema):
    """The values the schema takes, as JSON; None when it lists none."""
    enums = [[json.dumps(value) for value in each["enum"]]
             for each in _all_of(schema) if each.get("enum")]
    if not enums:
        return None
    return [value for value in enums[0] if all(value in enum for enum in enums)]


def _kind(schema):
    if schema.get("x-kubernetes-int-or-string"):
        return "integer or string"
    return schema.get("type") or "any type"


def _wider(old, new):
    """Whether every value of the kind ``old`` is one of the kind ``new``."""
    return new in (old, "any type") or (old, new) in (
        ("integer", "number"), ("integer", "integer or string"), ("string", "integer or string"))


def _children(schema):
    """{path: schema} of what is under a schema: .field, [*] for the items
    of a list, {*} for the free keys of a map."""
    children = {".%s" % name: each for name, each in (schema.get("properties") or {}).items()}
    if schema.get("items"):
        children["[*]"] = schema["items"]
    free = schema.get("additionalProperties")
    if free or free == {}:
        children["{*}"] = free if isinstance(free, dict) else {}
    elif schema.get("x-kubernetes-preserve-unknown-fields"):
        children["{*}"] = {}
    return children


def _schema_changes(path, old, new):
    """(path, what) of each change under a field that both sides have."""
    if not _wider(_kind(old), _kind(new)):
        yield path, "the type %s becomes %s" % (_kind(old), _kind(new))
        return
    before, after = _enum(old), _enum(new)
    if after is not None and before is None:
        yield path, "an enum now limits its values to %s" % ", ".join(after)
    elif after is not None:
        for value in before:
            if value not in after:
                yield path, "the enum value %s is removed" % value
    for name in sorted(_required(new) - _required(old)):
        yield "%s.%s" % (path, name), "the field is required now"
    children = _children(new)
    for key, child in _children(old).items():
        if key in children:
            yield from _schema_changes(path + key, child, children[key])
        else:
            yield path + key, "the field is removed"


def _storage(spec):
    return next((v["name"] for v in spec["versions"] if v["storage"]), None)


def _crd_changes(old, new):
    """What is not additive between two specs of one CRD."""
    if old.get("scope") != new.get("scope"):
        yield "the scope %s becomes %s" % (old.get("scope"), new.get("scope"))
    if _storage(old) != _storage(new):
        yield "the storage version %s becomes %s" % (_storage(old), _storage(new))
    versions = {version["name"]: version for version in new["versions"]}
    for before in old["versions"]:
        name = before["name"]
        after = versions.get(name)
        if after is None:
            yield "%s: the version is removed" % name
            continue
        if before["served"] and not after["served"]:
            yield "%s: the version is no longer served" % name
        schemas = [(each.get("schema") or {}).get("openAPIV3Schema") or {}
                   for each in (before, after)]
        for path, what in _schema_changes("", *schemas):
            yield "%s %s: %s" % (name, path or ".", what)


def compare(old, new):
    """The changes from the CRDs ``old`` to ``new`` (crds_of) that are not
    additive, one line each, naming the CRD, the version and the field."""
    found = []
    for name in sorted(old):
        if name not in new:
            found.append("%s: the CRD is removed" % name)
            continue
        try:
            found += ["%s %s" % (name, what) for what in _crd_changes(old[name], new[name])]
        except (AttributeError, KeyError, TypeError) as exc:
            raise ValueError("the schema of %s: %r" % (name, exc)) from None
    return found
