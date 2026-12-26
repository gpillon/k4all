"""A small k4all with a given-up minor, in real git (k4all#413): `origin` and a clone.

    v2.8.3  Latest, on main
      |  \\
      |   main: the operator 0.9.0 and Cilium 1.21 (the content of v2.9.0), the release
      |   v2.9.0, then the fix that v2.8.4 needs
      v2.8.4: a branch at the tag v2.8.3
"""

import os
import subprocess

import yaml

MANIFEST = "bootc/overlay/usr/local/share/k4all-release.yaml"
FIX = "bootc/overlay/usr/local/bin/k4all-fix"
RELEASES = "bootc/upgrade/releases.yaml"


class Repository:
    def __init__(self, path, latest="v2.8.3", patch="v2.8.4"):
        self.origin, self.path = path / "origin.git", path / "clone"
        self.latest, self.patch, self.branch = latest, patch, "release/" + patch
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.origin)], check=True)
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.path)], check=True)
        self.git("remote", "add", "origin", str(self.origin))
        self.pins = {"cilium": "1.20.6", "k4all-operator": "v0.8.1", "traefik": "43.3.1"}
        self.commit("feat: everything", {FIX: "bug\n", RELEASES: latest + "\n", "other": "1\n"})
        self.git("tag", latest)
        self.pull("cilium", "feat(cilium)!: Cilium 1.21", {}, cilium="1.21.0")
        self.commit("feat(operator)!: k4all-operator v0.9.0", {}, **{"k4all-operator": "v0.9.0"})
        self.minor = self.commit("release: v2.9.0", {RELEASES: "v2.9.0\n"})
        self.git("tag", "v2.9.0")
        self.fix = self.commit("fix: the bug", {FIX: "repaired\n"})
        self.push("main", latest, "v2.9.0")

    def git(self, *args, cwd=None):
        return subprocess.run(
            ["git", "-C", str(cwd or self.path), "-c", "user.name=n", "-c", "user.email=n@example.com",
             "-c", "commit.gpgsign=false", *args],
            check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, message, files, **pins):
        self.pins.update(pins)
        files = dict(files, **{MANIFEST: yaml.safe_dump({"spec": {"components": {
            name: {"version": version} for name, version in self.pins.items()}}})})
        for name, text in files.items():
            os.makedirs(os.path.dirname(self.path / name), exist_ok=True)
            (self.path / name).write_text(text)
        self.git("add", ".")
        self.git("commit", "-q", "--allow-empty", "-m", message)
        return self.head()

    def pull(self, branch, message, files, **pins):
        """A pull request, merged into main with a merge commit. Its merge."""
        self.git("checkout", "-q", "-b", branch)
        self.commit(message, files, **pins)
        self.git("checkout", "-q", "main")
        self.git("merge", "-q", "--no-ff", "-m", "Merge pull request #1 from " + branch, branch)
        return self.head()

    def head(self):
        return self.git("rev-parse", "HEAD")

    def push(self, *refs):
        self.git("push", "-q", "-f", "origin", *refs)

    def start(self, at=None):
        """The branch of the patch."""
        self.git("checkout", "-q", "-B", self.branch, at or self.latest)
        self.pins = {name: spec["version"] for name, spec in yaml.safe_load(
            (self.path / MANIFEST).read_text())["spec"]["components"].items()}
        return self

    def pick(self, *args):
        self.git("cherry-pick", "-x", *args)
        return self

    def release(self):
        """The release commit of the patch, and its tag."""
        self.commit("release: " + self.patch, {
            RELEASES: self.patch + "\n", "docs/release-notes/%s.md" % self.patch: "x\n",
            "bootc/upgrade/changes/431.yaml": "class: node\n"})
        self.git("tag", "-f", self.patch)
        self.push(self.branch, self.patch)
        return self

    def as_the_runner_has_it(self, path, ref, depth=1):
        """A checkout like the one of actions/checkout: one commit and no other ref."""
        subprocess.run(["git", "init", "-q", str(path)], check=True)
        self.git("remote", "add", "origin", "file://" + str(self.origin), cwd=path)
        self.git("fetch", "-q", "--no-tags", "--depth=%d" % depth, "origin", ref, cwd=path)
        self.git("checkout", "-q", "FETCH_HEAD", cwd=path)
        return path
