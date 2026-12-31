# SPDX-License-Identifier: GPL-3.0-or-later
"""The documentation site for the people who run k4all (k4all#542, ADR-0027): one copy for
each release. bootc/upgrade/docs-site.py is its command line, docs-site/ the Astro project,
docs/errata/ the corrections, and docs/documentation-site.md the guide.

    markdown.py    the sections, the anchors and the links of a page
    errata.py      the files of docs/errata/, and what they do to the pages
    releases.py    which releases the site has, and which of them to build again
    tag_files.py   the files of the repository at a tag
    text.py        the text of one release: its docs/ at the tag, the errata, the links
    contents.py    the page "What is in this release"
    html_pages.py  the small pages that no release owns: the list, and the ones that lead on
    built.py       looks at what was built: dead links, files that do not belong there
    branch.py      puts the built releases and the list together, for the branch docs-site
"""

import re

# The address of the site. It is only here: another domain is a change of these lines, and
# a run of "Documentation site" for all releases.
HOST = "https://gpillon.github.io"
BASE = "/k4all/docs"
HOME = "https://gpillon.github.io/k4all/"       # the home page, which comes with the status page
STATUS = HOME + "releases/"                     # the status page, which publishes all of it

REPOSITORY = "https://github.com/gpillon/k4all"
BRANCH = "docs-site"
FIRST = (2, 8, 0)       # the site has this release and the later ones

TAG = re.compile(r"v(\d+)\.(\d+)\.(\d+)")


class Problem(Exception):
    """Stops the publication. Its text is one sentence that says what to repair."""


def number(tag):
    """v2.8.1 or 2.8.1 as (2, 8, 1). None: not the version of a release."""
    match = TAG.fullmatch(tag if tag.startswith("v") else "v" + tag)
    return tuple(int(part) for part in match.groups()) if match else None
