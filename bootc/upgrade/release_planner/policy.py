# SPDX-License-Identifier: GPL-3.0-or-later
"""The bump policy (bootc/upgrade/bump-policy.yaml, which documents its
format) and the pins of the release manifest that it names."""

import collections
import re

POLICY = "bootc/upgrade/bump-policy.yaml"
MANIFEST = "bootc/overlay/usr/local/share/k4all-release.yaml"

LINES = ("major.minor", "chart", "none")
SOURCE = re.compile(r"^(helm:https://[^#\s]+#\S+|oci:[^\s:]+|github:[^/\s]+/[^/\s]+)$")
FIELDS = {"source", "releases", "tagPrefix", "notes", "line", "group", "lab", "nodeImage", "pins"}

# One entry of the policy, with every default filled in.
Entry = collections.namedtuple(
    "Entry", "name source releases tag_prefix notes line group lab node_image pins")


class PolicyError(Exception):
    """The policy cannot be used at all."""


class PinError(Exception):
    """A pin the policy names cannot be read."""


def _yaml(path):
    import yaml
    try:
        with open(path, encoding="utf-8") as fh:
            return yaml.safe_load(fh)
    except (OSError, yaml.YAMLError) as exc:
        raise PolicyError("cannot read %s: %s" % (path, " ".join(str(exc).split()))) from None


def _entry(name, fields):
    def need(condition, message):
        if not condition:
            raise PolicyError("bump-policy.yaml: %s: %s" % (name, message))

    need(isinstance(fields, dict), "not a mapping")
    unknown = sorted(str(key) for key in set(fields) - FIELDS)
    need(not unknown, "unknown field %s" % ", ".join(unknown))
    source, releases = fields.get("source"), fields.get("releases")
    need(isinstance(source, str) and SOURCE.match(source),
         "source is not helm:URL#CHART, oci:REPOSITORY or github:OWNER/REPO")
    need(releases is None or (isinstance(releases, str) and releases.startswith("github:")
                              and SOURCE.match(releases)),
         "releases is not github:OWNER/REPO")
    for text in ("tagPrefix", "notes", "group"):
        need(isinstance(fields.get(text, ""), str), "%s is not a text" % text)
    need(releases or source.startswith("github:") or fields.get("notes"),
         "no link to upstream's notes: set releases, or notes")
    line = fields.get("line", LINES[0])
    need(line in LINES, "line is not one of %s" % ", ".join(LINES))
    for flag in ("lab", "nodeImage"):
        need(isinstance(fields.get(flag, False), bool), "%s is not true or false" % flag)
    pins = fields.get("pins")
    need(isinstance(pins, list) and pins and all(isinstance(pin, str) for pin in pins),
         "pins is not a list of pins")
    for pin in pins:
        need("/" in pin or pin.endswith(".version"),
             "pins: %s is neither COMPONENT.version nor an image repository" % pin)
    return Entry(name, source, releases, fields.get("tagPrefix", ""), fields.get("notes"), line,
                 fields.get("group", name), fields.get("lab", False),
                 fields.get("nodeImage", False), tuple(pins))


def load_policy(path):
    """The entries of the policy, in its order. PolicyError."""
    doc = _yaml(path)
    components = doc.get("components") if isinstance(doc, dict) else None
    if not isinstance(components, dict) or not components:
        raise PolicyError("bump-policy.yaml: no components")
    return [_entry(name, fields) for name, fields in components.items()]


def load_components(path):
    """spec.components of a release manifest. PolicyError."""
    try:
        components = _yaml(path)["spec"]["components"]
    except (KeyError, TypeError):
        components = None
    if not isinstance(components, dict):
        raise PolicyError("%s lists no components" % path)
    return components


def _texts(node):
    if isinstance(node, str):
        yield node
    elif isinstance(node, (dict, list)):
        for value in (node.values() if isinstance(node, dict) else node):
            yield from _texts(value)


def _read(components, pin):
    """The version text at ``pin``: a component's version, or the tag that
    every use of an image repository has (values, inline manifests, patches)."""
    if "/" not in pin:
        version = (components.get(pin[:-len(".version")]) or {}).get("version")
        if not isinstance(version, str):
            raise PinError("no pin %s in the release manifest" % pin)
        return version
    use = re.compile(r"(?<![\w./-])%s:([\w][\w.-]*)(@sha256:)?" % re.escape(pin))
    found = {match.groups() for text in _texts(components) for match in use.finditer(text)}
    if not found:
        raise PinError("no image %s in the release manifest" % pin)
    if any(digest for _, digest in found):
        raise PinError("%s is pinned by digest, which the bump cannot move yet" % pin)
    if len(found) > 1:
        raise PinError("%s has more than one tag: %s"
                       % (pin, ", ".join(sorted(tag for tag, _ in found))))
    return found.pop()[0]


def read_pins(components, entry):
    """[(pin, version text)] of the entry's pins."""
    return [(pin, _read(components, pin)) for pin in entry.pins]


def read_steps(components, entry):
    """[(pin, version text)] of the upgradePath steps of its components."""
    return [("%s.upgradePath[%d].version" % (name, i), str(step["version"]))
            for name in (pin[:-len(".version")] for pin in entry.pins if "/" not in pin)
            for i, step in enumerate((components.get(name) or {}).get("upgradePath") or [])]
