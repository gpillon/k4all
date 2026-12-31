# SPDX-License-Identifier: GPL-3.0-or-later
"""The code that the workflows run at a version that is written in the repository, and that
is not what k4all ships: the bump policy looks after that (k4all#481).

Tools: nothing moves their pins, and the watch says which one has a newer version. Facts:
workflow-tools.json, what fetch-upstream.py found.
Actions: Dependabot moves them (.github/dependabot.yml). The watch says whether each commit
is the one of the version beside it, because GitHub also runs a commit that only a fork of
the action has. Facts: action-tags.json, {"OWNER/REPO VERSION": COMMIT, or null when the
repository has no such tag}, without those that could not be asked.
"""

import collections
import glob
import os
import re

# pin: where the version is, in one of FILES; group 1 is the version. source: of
# fetch-upstream.py. tag: a final version there, each group a number; the default is x.y.z.
# prefix: what the source writes before the version.
Tool = collections.namedtuple("Tool", ("name", "pin", "source", "tag", "prefix"),
                              defaults=(r"v?(\d+)\.(\d+)\.(\d+)", ""))
TOOLS = (
    Tool("BuildKit", r"docker\.io/moby/buildkit:(v[\d.]+)@", "github:moby/buildkit"),
    # It has the releases of two other images too, desktop/ and buildkit/.
    Tool("binfmt", r"docker\.io/tonistiigi/binfmt:qemu-(v[\d.]+-\d+)@", "github:tonistiigi/binfmt",
         r"v(\d+)\.(\d+)\.(\d+)-(\d+)", "deploy/"),
    Tool("kind", r"KIND_VERSION: (v[\d.]+)", "github:kubernetes-sigs/kind"),
    Tool("Grype", r"GRYPE_VERSION: (v[\d.]+)", "github:anchore/grype"),
    Tool("ruff", r"astral-sh/ruff-pre-commit\s+rev: (v[\d.]+)", "github:astral-sh/ruff-pre-commit"),
    Tool("pytest", r"\bpytest==([\d.]+)", "pypi:pytest"),
    Tool("pytest-xdist", r"\bpytest-xdist==([\d.]+)", "pypi:pytest-xdist"),
    Tool("execnet", r"\bexecnet==([\d.]+)", "pypi:execnet"),
    # Dependabot leaves it out: a person tries a new version first.
    Tool("actions/download-artifact", r"actions/download-artifact@[0-9a-f]{40}  # (v[\d.]+)",
         "github:actions/download-artifact"),
    # The other packages of that file are renewed together with it.
    Tool("anthropic", r"\banthropic==([\d.]+)", "pypi:anthropic"),
)
FILES = (".github/workflows/*.yaml", ".pre-commit-config.yaml", "bootc/upgrade/ai-requirements.txt")
# They have no list of releases that says what a newer one is.
NOT_LOOKED_AT = (("bootc-image-builder", "it is pinned by digest and has no versions"),
                 ("shellcheck-py", "it has no releases on GitHub"))

ACTION = re.compile(r"""^[ \t]*(?:-[ \t]+)?["']?uses["']?[ \t]*:[ \t]*([\w.-]+/[\w.-]+)[\w./-]*"""
                    r"@([0-9a-f]{40})[ \t]+#[ \t]*(v[\w.-]+)", re.M)

# places: the files with this version.
Pin = collections.namedtuple("Pin", ("tool", "version", "places"))


def key(tool, version, prefix=""):
    """The order of a final version of ``tool``, or None for anything else."""
    match = (re.fullmatch(re.escape(prefix) + tool.tag, version)
             if isinstance(version, str) else None)
    return tuple(int(part) for part in match.groups()) if match else None


def read_pins(repo):
    """[Pin] of the repository in ``repo``, and [Tool] of those with no pin there."""
    texts = {}
    for pattern in FILES:
        for path in sorted(glob.glob(os.path.join(repo, pattern))):
            with open(path, encoding="utf-8") as fh:
                texts[os.path.relpath(path, repo)] = fh.read()
    pins, missing = [], []
    for tool in TOOLS:
        found = {}
        for path, text in texts.items():
            for version in dict.fromkeys(re.findall(tool.pin, text)):
                found.setdefault(version, []).append(path)
        pins += [Pin(tool, version, places) for version, places in found.items()]
        if not found:
            missing.append(tool)
    return pins, missing


def sources_to_fetch(pins):
    """{source: [versions it must list]}, for fetch-upstream.py: it stops reading at them."""
    wanted = {}
    for pin in pins:
        prefix = pin.tool.prefix
        version = prefix + pin.version if prefix else pin.version.removeprefix("v")
        wanted.setdefault(pin.tool.source, []).append(version)
    return wanted


def newest(pin, entry):
    """The row of the newest final version in ``entry``, what fetch-upstream.py found for
    the source of ``pin``, or None when there is no newer one. ValueError when that cannot
    be told."""
    if "error" in entry:
        raise ValueError(entry["error"])
    rows = {key(pin.tool, row["version"], pin.tool.prefix): row for row in entry["versions"]
            if not row.get("prerelease")}
    rows.pop(None, None)
    pinned = key(pin.tool, pin.version)
    if pinned not in rows:
        raise ValueError("its list does not have the pinned version")
    return rows[max(rows)] if max(rows) > pinned else None


def read_actions(repo):
    """{"OWNER/REPO VERSION": {commit: [file]}} of the actions that the workflows run."""
    actions = {}
    for path in sorted(glob.glob(os.path.join(repo, FILES[0]))):
        with open(path, encoding="utf-8") as fh:
            for name, commit, version in ACTION.findall(fh.read()):
                places = actions.setdefault("%s %s" % (name, version), {}).setdefault(commit, [])
                if os.path.relpath(path, repo) not in places:
                    places.append(os.path.relpath(path, repo))
    return actions
