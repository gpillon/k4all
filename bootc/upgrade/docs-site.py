#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""The documentation site for the people who run k4all (k4all#542). docs/documentation-site.md
says how it works, and docs_site/ has the parts.

    docs-site.py plan --facts DIR --branch DIR [--only VERSION|all]
        what the site has to have, and which releases to build: one line of JSON
    docs-site.py text VERSION
        puts the text of a release into docs-site/src/, for "astro build"
    docs-site.py check DIR VERSION
        looks at a built site
    docs-site.py assemble --plan FILE --before DIR --new DIR --output DIR
        the content of the branch docs-site
    docs-site.py ready DIR
        whether the content of the branch can be published
    docs-site.py not-here DIR
        the two pages in place of the documentation

facts: releases.json, the list of GitHub's releases, one JSON object in each line, and latest,
the tag of the Latest release. Exit 1, with a sentence that says what to repair, when the
publication has to stop.
"""

import argparse
import functools
import json
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, HERE)

# `plan` and `text` import the parts that need PyYAML themselves: the job of the status page, and
# the one that writes, need nothing but Python
from docs_site import Problem, branch, built, html_pages  # noqa: E402

PROJECT = os.path.join(REPO, "docs-site")
ERRATA = os.path.join(REPO, "docs", "errata")


def _yaml(*path):
    import yaml
    with open(os.path.join(REPO, *path), encoding="utf-8") as fh:
        return yaml.safe_load(fh)


@functools.lru_cache(maxsize=None)
def _tree(origin):
    """The files that a page can be taken from: of main, which is this checkout, or of a tag."""
    from docs_site.tag_files import MainFiles, TagFiles
    return MainFiles(REPO) if origin == "main" else TagFiles(origin, REPO)


def _say(kind, sentence):
    """For a person, and in a run on GitHub also on its page."""
    actions = "::%s title=Documentation site::" % kind if os.environ.get("GITHUB_ACTIONS") else ""
    print(actions + sentence, file=sys.stderr)


def plan(args):
    from docs_site import errata, number, releases, text
    from docs_site.tag_files import TagFiles
    with open(os.path.join(args.facts, "releases.json"), encoding="utf-8") as fh:
        rows = [json.loads(line) for line in fh if line.strip()]
    with open(os.path.join(args.facts, "latest"), encoding="utf-8") as fh:
        latest = fh.read().strip()
    corrections = errata.read(ERRATA)
    made, lists = releases.made_with(REPO), _yaml("docs-site", "pages.yaml")
    found = [{**one, "source": releases.source(
        one["version"], TagFiles(one["version"], REPO).commit, corrections, made,
        text.taken(corrections, number(one["version"]), lists, _tree))}
        for one in releases.wanted(rows, latest, _yaml("bootc", "upgrade", "releases.yaml"))]
    state = branch.state(args.branch)
    for name, version in releases.to_ask(corrections, found, state):
        _say("warning", "docs/errata/%s has no last version, so it is in the documentation of %s "
             "too. Is it still true there? If not, give it a last version." % (name, version))
    print(json.dumps(releases.plan(found, state, branch.folders(args.branch), args.only)))


def make_text(args):
    from docs_site import errata, text
    from docs_site.tag_files import TagFiles
    release = text.make(TagFiles(args.version, REPO), _yaml("docs-site", "pages.yaml"),
                        errata.read(ERRATA), _tree, _yaml("docs-site", "components.yaml"))
    for page, target, why in release.dead:
        _say("error", "%s: a dead link in the page %s: %s (%s). Repair it with a file in "
             "docs/errata/, or name it in docs-site/pages.yaml"
             % (args.version, page or "start", target, why))
    if release.dead:
        return 1
    for made in ("content", "made"):
        shutil.rmtree(os.path.join(PROJECT, "src", made), ignore_errors=True)
    text.write(release, PROJECT)
    print("%s: %d pages, %d corrections" % (args.version, len(release.pages), len(release.done)))
    return 0


def check(args):
    return _wrong(built.look(args.folder, args.version), args.version)


def ready(args):
    return _wrong(branch.look(args.folder), "the branch docs-site")


def _wrong(sentences, what):
    for sentence in sentences:
        _say("error", "%s: %s" % (what, sentence))
    return 1 if sentences else 0


def assemble(args):
    with open(args.plan, encoding="utf-8") as fh:
        branch.assemble(json.load(fh), args.before, args.new, args.output)


def not_here(args):
    for name, page in (("docs/index.html", html_pages.not_here()),
                       ("404.html", html_pages.not_here())):
        path = os.path.join(args.folder, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(page)


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(required=True, metavar="COMMAND")

    def command(name, does, *arguments, **options):
        one = commands.add_parser(name)
        for argument in arguments:
            one.add_argument(argument)
        for option, needed in options.items():
            one.add_argument("--" + option, required=needed)
        one.set_defaults(does=does)
    command("plan", plan, facts=True, branch=True, only=False)
    command("text", make_text, "version")
    command("check", check, "folder", "version")
    command("assemble", assemble, plan=True, before=True, new=True, output=True)
    command("ready", ready, "folder")
    command("not-here", not_here, "folder")
    args = parser.parse_args()
    try:
        return args.does(args)
    except Problem as problem:
        _say("error", str(problem))
        return 1


if __name__ == "__main__":
    sys.exit(main())
