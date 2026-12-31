# SPDX-License-Identifier: GPL-3.0-or-later
"""The page "What is in this release": a table of the components from the manifest at the tag,
with the words of docs-site/components.yaml."""

import re

import yaml

MANIFEST = "bootc/overlay/usr/local/share/k4all-release.yaml"
SYSTEM = "bootc/Containerfile"
NAME, TITLE = "in-this-release", "What is in this release"


def rows(tag, words):
    """[(name, version, what it is for, when it is there, page)] of a release."""
    if MANIFEST not in tag.paths:
        return []
    text = tag.read(MANIFEST)
    there, found = yaml.safe_load(text)["spec"]["components"], []
    system = re.search(r"(?m)^ARG KUBERNETES_VERSION=(\S+)", tag.read(SYSTEM)) \
        if SYSTEM in tag.paths else None
    if system:
        found.append(("Kubernetes", system.group(1), "The cluster itself", "Always", None))
    for one in words["components"]:
        component = there.get(one.get("id"), {})
        if "image" in one:
            image = re.search(re.escape(one["image"]) + r":v?([\w.-]+)", text)
            version = image and image.group(1)
        elif component.get("management") != "Removed":
            version = str(component.get("version") or "").removeprefix("v")
        else:
            version = None
        if version:
            # a Helm chart has numbers of its own
            chart = "chart " if component.get("type", "").startswith("helm") else ""
            gate = one.get("gate") or component.get("featureGate")
            found.append((one["name"], chart + version, one["for"], words["when"].get(
                gate or one.get("id"), "Always"), one.get("page")))
    return found


def page(tag, words, link):
    """Its Markdown, or None: the tag has no manifest. link(page): the address of a page of this
    release, or None when it does not have it."""
    found = rows(tag, words)
    if not found:
        return None
    lines = ["# " + TITLE, "", "The components of k4all %s, with the versions that it brings. One "
             "with a setting such as `features.virt` is there when that is on in the "
             "ClusterConfig, or under Settings in Headlamp." % tag.tag, "",
             "| Component | Version | What it is for | When it is there |", "|---|---|---|---|"]
    for name, version, what, when, its_page in found:
        address = its_page and link(its_page)
        lines.append("| %s | %s | %s | %s |" % (
            "[%s](%s)" % (name, address) if address else name, version, what, when))
    return "\n".join(lines) + "\n"
