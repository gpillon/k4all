# SPDX-License-Identifier: GPL-3.0-or-later
"""The bump policy (bootc/upgrade/bump-policy.yaml, which documents its
format) and the pins it names: in the release manifest, in the build
arguments of the node image, and in its package repositories."""

import collections
import os
import re

POLICY = "bootc/upgrade/bump-policy.yaml"
MANIFEST = "bootc/overlay/usr/local/share/k4all-release.yaml"
CONTAINERFILE = "bootc/Containerfile"
PACKAGE_REPOS = "bootc/overlay/etc/yum.repos.d/"

LINES = ("major.minor", "chart", "none")
SOURCE = re.compile(r"^(helm:https://[^#\s]+#\S+|oci:[^\s:]+|github:[^/\s]+/[^/\s]+)$")
FIELDS = {"source", "releases", "tagPrefix", "notes", "line", "group", "lab", "nodeImage", "pins",
          "moreImages", "imageArgs",
          "appPins", "minorPins", "variants", "final", "byHand"}
# The values of the switch autoMerge, and whether the bot merges.
AUTO_MERGE = {"report-only": False, "bot-owned": True}
# The values of the switch autoCut, and whether the cluster track cuts releases.
AUTO_CUT = {"report-only": False, "cluster-patch": True}
# The values of the switch nodeTrack: whether the node track opens the pull request of a node
# patch, and whether it also merges that and tags the merge.
NODE_TRACK = {"report-only": False, "pull-request": True, "node-patch": True}
NODE_PATCHES = {"report-only": False, "pull-request": False, "node-patch": True}
# Whether the bot opens the pull request of a minor. A person merges and tags it.
MINOR_RELEASE = {"report-only": False, "pull-request": True}
# Whether the watch starts the node track for a critical security advisory.
CRITICAL_ADVISORIES = {"report-only": False, "node-track": True}
# Whether the release bot opens a pull request for each update that needs the maintainer.
READY_UPDATES = {"report-only": False, "pull-requests": True}
# Whether it writes the maintainer's "later" and "no" into holds.yaml.
UPDATE_ANSWERS = {"report-only": False, "merge": True}
# How the policy names a build argument of the Containerfile.
ARG = "ARG "
BUILD_ARG = re.compile(r"^ARG[ \t]+(\w+)=(\S+)", re.M)
# The minor that a build argument ends with (1.36, cri-o1.36), and the stream
# in a URL of a package repository (.../stable:/v1.36/rpm/).
ARG_MINOR = re.compile(r"(?<![\d.])(\d+\.\d+)$")
STREAM = re.compile(r"/(v(\d+\.\d+))(?=/)")
# A setting of a .repo file with the lines that continue it, which are indented.
# A comment starts its line with # or ;.
SETTING = re.compile(r"^(\w+)[ \t]*=(.*(?:\n(?:[ \t]+.*|[#;].*))*)", re.M)
REPO_COMMENT = re.compile(r"^[ \t]*[#;].*", re.M)
# A key of moreImages.
VERSION_OR_MINOR = re.compile(r"\d+\.\d+(\.\d+)?")

# One entry of the policy, with every default filled in.
Entry = collections.namedtuple(
    "Entry", "name source releases tag_prefix notes line group lab node_image pins"
    " app_pins minor_pins variants final track by_hand more_images"
    " image_args")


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


def _is_texts(value):
    return isinstance(value, list) and all(isinstance(text, str) and text for text in value)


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
    for text in ("tagPrefix", "notes", "group", "byHand"):
        need(isinstance(fields.get(text, ""), str), "%s is not a text" % text)
    need(releases or source.startswith("github:") or fields.get("notes"),
         "no link to upstream's notes: set releases, or notes")
    line = fields.get("line", LINES[0])
    need(line in LINES, "line is not one of %s" % ", ".join(LINES))
    for flag in ("lab", "nodeImage"):
        need(isinstance(fields.get(flag, False), bool), "%s is not true or false" % flag)
    pins = fields.get("pins")
    need(pins and _is_texts(pins), "pins is not a list of pins")
    for pin in pins:
        need(pin.startswith(ARG) or "/" in pin or pin.endswith(".version"),
             "pins: %s is not COMPONENT.version, an image repository or ARG NAME" % pin)
    args = [pin for pin in pins if pin.startswith(ARG)]
    need(not args or args == pins, "pins of the cluster track and of the node track (ARG)")
    app_pins = fields.get("appPins", [])
    need(_is_texts(app_pins) and all("/" in pin for pin in app_pins),
         "appPins is not a list of image repositories")
    need(not app_pins or line == "chart", "appPins without line: chart")
    minor_pins = fields.get("minorPins", [])
    need(_is_texts(minor_pins), "minorPins is not a list of pins")
    for pin in minor_pins:
        need(pin.startswith(ARG) or (pin.startswith(PACKAGE_REPOS) and pin.endswith(".repo")),
             "minorPins: %s is not ARG NAME or a .repo file in %s" % (pin, PACKAGE_REPOS))
    variants = fields.get("variants", [])
    need(_is_texts(variants), "variants is not a list of tag suffixes")
    need(not variants or source.startswith("oci:"), "variants without an oci source")
    more_images = fields.get("moreImages")
    need(more_images is None or (isinstance(more_images, dict) and more_images and all(
        isinstance(key, str) and VERSION_OR_MINOR.fullmatch(key) and isinstance(text, str)
        for key, text in more_images.items())),
         'moreImages is not a text for each "X.Y" or "X.Y.Z", in quotes')
    image_args = fields.get("imageArgs")
    need(image_args is None or (image_args and _is_texts(image_args) and all(
        re.fullmatch(r"--[\w-]+", each) for each in image_args)),
         "imageArgs is not a list of --ARGUMENT")
    final = fields.get("final")
    try:
        final = re.compile(final) if final is not None else None
    except (TypeError, re.error):
        need(False, "final is not a regular expression")
    return Entry(name, source, releases, fields.get("tagPrefix", ""), fields.get("notes"), line,
                 fields.get("group", name), fields.get("lab", False),
                 fields.get("nodeImage", False), tuple(pins), tuple(app_pins), tuple(minor_pins),
                 tuple(variants), final, "node" if args else "cluster",
                 " ".join(fields.get("byHand", "").split()) or None,
                 {key: " ".join(text.split()) for key, text in (more_images or {}).items()},
                 tuple(image_args or ()))


def load_policy(path):
    """The entries of the policy, in its order. PolicyError."""
    doc = _yaml(path)
    components = doc.get("components") if isinstance(doc, dict) else None
    if not isinstance(components, dict) or not components:
        raise PolicyError("bump-policy.yaml: no components")
    entries = [_entry(name, fields) for name, fields in components.items()]
    tracks, owners = {}, dict.fromkeys(load_not_bumped(path), "notBumped")
    for entry in entries:
        if tracks.setdefault(entry.group, entry.track) != entry.track:
            raise PolicyError("bump-policy.yaml: the group %s has pins of the cluster track "
                              "and of the node track" % entry.group)
        for pin in entry.pins + entry.app_pins:
            if pin in owners:
                raise PolicyError("bump-policy.yaml: %s is in %s and in %s"
                                  % (pin, owners[pin], entry.name))
            owners[pin] = entry.name
    return entries


def load_without_lab(path):
    """The components of the release manifest that the policy says need no lab:
    `lab: false`. One that says nothing is not among them. PolicyError."""
    said = {name for name, fields in _yaml(path)["components"].items()
            if fields.get("lab") is False}
    return {pin[:-len(".version")] for entry in load_policy(path) if entry.name in said
            for pin in entry.pins if pin.endswith(".version")}


def _switch(path, name, values):
    """What the switch ``name`` of the policy says. PolicyError, also when it is not
    there, or there twice: YAML takes the last one, and a person who stops the bot may
    have written the first. A switch that nobody can read is no yes."""
    import yaml
    doc = _yaml(path)
    value = doc.get(name) if isinstance(doc, dict) else None
    if not isinstance(value, str) or value not in values:
        raise PolicyError("bump-policy.yaml: %s is not %s" % (name, " or ".join(values)))
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    keys = [key.value for key, _ in yaml.compose(text, Loader=yaml.SafeLoader).value]
    if keys.count(name) != 1 or len(re.findall("^%s:" % name, text, re.M)) != 1:
        raise PolicyError("bump-policy.yaml: exactly one line has to begin with `%s:`, and nothing "
                          "else may set it" % name)
    return values[value]


def load_auto_merge(path):
    """Whether the release bot merges its own pull requests by itself: the
    switch ``autoMerge``. PolicyError."""
    return _switch(path, "autoMerge", AUTO_MERGE)


def load_auto_cut(path):
    """Whether the cluster track cuts a cluster patch by itself: the switch
    ``autoCut``. PolicyError."""
    return _switch(path, "autoCut", AUTO_CUT)


def load_node_track(path):
    """Whether the node track opens the pull request of a node patch: the switch
    ``nodeTrack`` (k4all#262). PolicyError."""
    return _switch(path, "nodeTrack", NODE_TRACK)


def load_node_patches(path):
    """Whether the node track merges that pull request and tags the merge by itself: the same
    switch (k4all#263). PolicyError."""
    return _switch(path, "nodeTrack", NODE_PATCHES)


def load_minor_release(path):
    """Whether the bot opens the pull request of a minor: the switch ``minorRelease``
    (k4all#265). It has no value with which the bot merges or tags one. PolicyError."""
    return _switch(path, "minorRelease", MINOR_RELEASE)


def load_critical_advisories(path):
    """The switch ``criticalAdvisories`` (k4all#264). PolicyError."""
    return _switch(path, "criticalAdvisories", CRITICAL_ADVISORIES)


def load_ready_updates(path):
    """The switch ``readyUpdates`` (k4all#396). PolicyError."""
    return _switch(path, "readyUpdates", READY_UPDATES)


def load_update_answers(path):
    """The switch ``updateAnswers`` (k4all#396). PolicyError."""
    return _switch(path, "updateAnswers", UPDATE_ANSWERS)


def load_not_bumped(path):
    """{pin: why the bump never moves it}. PolicyError."""
    doc = _yaml(path)
    reasons = (doc.get("notBumped") if isinstance(doc, dict) else None) or {}
    if not isinstance(reasons, dict):
        raise PolicyError("bump-policy.yaml: notBumped is not a mapping")
    for pin, why in reasons.items():
        if not isinstance(why, str) or not why.strip():
            raise PolicyError("bump-policy.yaml: notBumped: %s has no reason" % pin)
    return {str(pin): " ".join(why.split()) for pin, why in reasons.items()}


def load_pinned(repo_path):
    """Everything the policy's pins can name, for read_pins: the components
    of the release manifest, the build arguments of the Containerfile as
    {"ARG NAME": value}, and the package repositories as {path: text}.
    ``repo_path`` gives a file of the repository."""
    path = repo_path(CONTAINERFILE)
    try:
        with open(path, encoding="utf-8") as fh:
            args = build_args(fh.read())
    except OSError as exc:
        raise PolicyError("cannot read %s: %s" % (path, exc)) from None
    return dict(load_components(repo_path(MANIFEST)), **args, **_package_repos(repo_path))


def _package_repos(repo_path):
    """{path: text} of the .repo files; a tree without them has none."""
    texts, directory = {}, repo_path(PACKAGE_REPOS)
    try:
        for name in sorted(os.listdir(directory)) if os.path.isdir(directory) else []:
            if name.endswith(".repo"):
                with open(os.path.join(directory, name), encoding="utf-8") as fh:
                    texts[PACKAGE_REPOS + name] = fh.read()
    except OSError as exc:
        raise PolicyError("cannot read %s: %s" % (directory, exc)) from None
    return texts


def build_args(containerfile):
    """{"ARG NAME": value} of the build arguments that have a default."""
    return {ARG + name: value for name, value in BUILD_ARG.findall(containerfile)}


def load_components(path):
    """spec.components of a release manifest. PolicyError."""
    try:
        components = _yaml(path)["spec"]["components"]
    except (KeyError, TypeError):
        components = None
    if not isinstance(components, dict):
        raise PolicyError("%s lists no components" % path)
    return components


def texts(node):
    """Every text in ``node``, and the images that Helm values split."""
    if isinstance(node, str):
        yield node
    elif isinstance(node, (dict, list)):
        if isinstance(node, dict) and isinstance(node.get("repository"), str) \
                and isinstance(node.get("tag"), str):
            # Helm values that split an image
            yield "%s:%s" % (node["repository"], node["tag"])
        for value in (node.values() if isinstance(node, dict) else node):
            yield from texts(value)


def image_uses(node, repository):
    """[(tag, digest or None)] of an image repository in ``node``, one for each
    place."""
    use = re.compile(r"(?<![\w./-])%s:([\w][\w.-]*)(?:@(sha256:[0-9a-f]{64}))?"
                     % re.escape(repository))
    return [(tag, digest or None) for text in texts(node) for tag, digest in use.findall(text)]


def read_pin(components, pin):
    """(version text, digest or None) at ``pin``: a build argument, a
    component's version, or the tag that every use of an image repository
    has (values, inline manifests, patches)."""
    if pin.startswith(ARG):
        if pin not in components:
            raise PinError("no %s in the Containerfile" % pin)
        return components[pin], None
    if "/" not in pin:
        version = (components.get(pin[:-len(".version")]) or {}).get("version")
        if not isinstance(version, str):
            raise PinError("no pin %s in the release manifest" % pin)
        return version, None
    found = set(image_uses(components, pin))
    if not found:
        raise PinError("no image %s in the release manifest" % pin)
    if len(found) > 1:
        raise PinError("%s has more than one tag: %s" % (pin, ", ".join(sorted(
            tag + ("@" + digest if digest else "") for tag, digest in found))))
    return found.pop()


def read_places(components, pin):
    """{(place, version text, digest or None)} of every place that has
    ``pin``: an image has one for each component, or build argument, that
    uses it. Unlike read_pins, they may disagree; no place is an empty set."""
    if "/" in pin:
        return {("%s in %s" % (pin, holder),) + use
                for holder, node in components.items() for use in image_uses(node, pin)}
    try:
        return {(pin,) + read_pin(components, pin)}
    except PinError:
        return set()


def read_minors(components, pin):
    """{(place, text, minor or None)} of a pin of ``minorPins``: a build
    argument, or each URL of a package repository that names a stream. No
    place is an empty set."""
    text = components.get(pin)
    if text is None:
        return set()
    if pin.startswith(ARG):
        minor = ARG_MINOR.search(text)
        return {(pin, text, minor and minor.group(1))}
    return {("%s %s" % (pin, key), stream, minor)
            for key, value in SETTING.findall(text)
            for stream, minor in STREAM.findall(REPO_COMMENT.sub("", value))}


def read_pins(components, entry):
    """[(pin, version text)] of the entry's pins."""
    return [(pin, read_pin(components, pin)[0]) for pin in entry.pins]


def read_app_pins(components, entry):
    """[(pin, version text)] of the images that have the application's
    version of the entry's chart."""
    return [(pin, read_pin(components, pin)[0]) for pin in entry.app_pins]


def read_digests(components, entry):
    """{pin: digest} of the entry's images that are pinned by digest too."""
    digests = {pin: read_pin(components, pin)[1] for pin in entry.pins + entry.app_pins}
    return {pin: digest for pin, digest in digests.items() if digest}


def read_not_bumped(components, reasons):
    """[{pin, version, why}] of load_not_bumped's pins. PolicyError."""
    try:
        return [{"pin": pin, "version": read_pin(components, pin)[0], "why": why}
                for pin, why in reasons.items()]
    except PinError as exc:
        raise PolicyError("bump-policy.yaml: notBumped: %s" % exc) from None


def read_steps(components, entry):
    """[(pin, version text)] of the upgradePath steps of its components."""
    return [("%s.upgradePath[%d].version" % (name, i), str(step["version"]))
            for name in (pin[:-len(".version")] for pin in entry.pins
                         if pin.endswith(".version"))
            for i, step in enumerate((components.get(name) or {}).get("upgradePath") or [])]
