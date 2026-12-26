"""A small k4all with a given-up minor, in real git (k4all#413): `origin` and a clone.

    v2.8.3  Latest, on main
      |  \\
      |   main: the operator 0.9.0 and Cilium 1.21 (the content of v2.9.0), the release
      |   v2.9.0, then the fix that v2.8.4 needs
      v2.8.4: a branch at the tag v2.8.3

With `image`, the Latest release is a cluster patch for that image release. Two changes of
the host came to main between the two, #440 with `class: minor` and #441 with `class: node`,
and after them what `then` does.
"""

import os
import subprocess

import yaml

MANIFEST = "bootc/overlay/usr/local/share/k4all-release.yaml"
FIX = "bootc/overlay/usr/local/bin/k4all-fix"
HOST = "bootc/overlay/usr/local/bin/k4all-host"
RELEASES = "bootc/upgrade/releases.yaml"


def listing(version, image=None, gave_up=()):
    """releases.yaml of the commit that is tagged as ``version``."""
    return yaml.safe_dump({"releases": [{"version": image or version}], "clusterPatches": [
        {"version": version, "imageRelease": image}] if image else [],
                           "givenUp": [{"version": one} for one in gave_up]})


def fragment(number, release_class):
    return {"bootc/upgrade/changes/%d.yaml" % number: "class: %s\npreReboot: true\n" % release_class}


class Repository:
    def __init__(self, path, latest="v2.8.3", patch="v2.8.4", image=None, then=None):
        self.origin, self.path = path / "origin.git", path / "clone"
        self.latest, self.patch, self.branch = latest, patch, "release/" + patch
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.origin)], check=True)
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.path)], check=True)
        self.git("remote", "add", "origin", str(self.origin))
        self.pins = {"cilium": "1.20.6", "k4all-operator": "v0.8.1", "traefik": "43.3.1"}
        self.commit("feat: everything", {FIX: "bug\n", RELEASES: listing(image or latest), "other": "1\n",
                                         HOST: "one\ntwo\nthree\nfour\nfive\nsix\nseven\neight\nnine\n"})
        self.shipped = self.commit("feat: a tool", {HOST + "-tool": "x\n"})
        if image:
            self.git("tag", image)
            self.big = self.pull("big", "feat(host)!: a contract that hops rely on", dict(
                fragment(440, "minor"), **{HOST: "ONE\ntwo\nthree\nfour\nfive\nsix\nseven\neight\nnine\n"}))
            self.small = self.pull("small", "feat(host): a small thing", dict(
                fragment(441, "node"), **{HOST: "ONE\ntwo\nthree\nfour\nfive\nsix\nseven\neight\nNINE\n"}))
            if then:
                then(self)
            self.commit("release: " + latest, {RELEASES: listing(latest, image), "docs/notes": "x\n"})
        self.git("tag", latest)
        self.pull("cilium", "feat(cilium)!: Cilium 1.21", {}, cilium="1.21.0")
        self.commit("feat(operator)!: k4all-operator v0.9.0", {}, **{"k4all-operator": "v0.9.0"})
        self.minor = self.commit("release: v2.9.0", {RELEASES: listing("v2.9.0")})
        self.git("tag", "v2.9.0")
        self.commit("release: v2.9.0 is given up", {RELEASES: listing(latest, image, ["v2.9.0"])})
        self.fix = self.commit("fix: the bug", {FIX: "repaired\n"})
        self.push("main", latest, "v2.9.0", *([image] if image else []))

    def git(self, *args, cwd=None):
        return subprocess.run(
            ["git", "-C", str(cwd or self.path), "-c", "user.name=n", "-c", "user.email=n@example.com",
             "-c", "commit.gpgsign=false", *args],
            check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, message, files, **pins):
        self.pins.update(pins)
        files = dict(files, **{MANIFEST: yaml.safe_dump({"spec": {"components": {
            # as many lines as the real one has at least between two versions
            name: {"chart": name, "management": "Managed", "namespace": name, "priority": 1,
                   "version": version} for name, version in self.pins.items()}}})})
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

    def pull_a_revert(self, commit, *also, text=None, keep_fragments=False, then={}):
        """A pull request that takes ``commit`` of main back, as GitHub's button does, and
        ``also``, each in a commit of its own. text: what the file HOST has then, when it is
        not just the revert. then: {title: files} of more commits in it. Its merge."""
        name = "revert-" + commit[:12]
        self.git("checkout", "-q", "-b", name)
        for one in (commit, *also):
            self.revert(one)
            if text:
                (self.path / HOST).write_text(text)
            if keep_fragments:
                self.git("checkout", "HEAD^1", "--", "bootc/upgrade/changes")
            self.git("commit", "-q", "-a", "--amend", "--no-edit")
        for title, files in then.items():
            self.commit(title, files)
        self.git("checkout", "-q", "main")
        self.git("merge", "-q", "--no-ff", "-m", "Merge pull request #1 from " + name, name)
        return self.head()

    def head(self):
        return self.git("rev-parse", "HEAD")

    def push(self, *refs):
        self.git("push", "-q", "-f", "origin", *refs)

    def start(self, at=None):
        """The branch of the patch."""
        self.git("checkout", "-q", "-B", self.branch, at or self.latest)
        return self.read_pins()

    def read_pins(self):
        """The next commit goes on with the pins that are there."""
        self.pins = {name: spec["version"] for name, spec in yaml.safe_load(
            (self.path / MANIFEST).read_text())["spec"]["components"].items()}
        return self

    def pick(self, *args):
        self.git("cherry-pick", "-x", *args)
        return self.read_pins()

    def revert(self, commit):
        merge = len(self.git("rev-list", "--parents", "-1", commit).split()) > 2
        self.git("revert", "--no-edit", *(("-m", "1") if merge else ()), commit)
        return self

    def release(self):
        """The release commit of the patch, and its tag."""
        self.commit("release: " + self.patch, {
            RELEASES: listing(self.patch), "docs/release-notes/%s.md" % self.patch: "x\n",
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
