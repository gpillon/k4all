# SPDX-License-Identifier: GPL-3.0-or-later
"""The two places in the text of a final release that change when it is promoted
(k4all#254). A comment marks each, and GitHub does not show comments:

  in-test  after the title: no cluster takes the release yet. The promotion
           removes it
  tested   after the notes: what was tested. Empty until the promotion. k4all#258
           is to write more there: only the marks have to stay

A text without the marks stays as it is: nobody's text stops a promotion."""

import re

from release_planner import results

IN_TEST, TESTED = "in-test", "tested"

# True also when a person promotes the release and leaves the text: it says what
# GitHub shows.
NOTICE = """\
> [!IMPORTANT]
> **In test: clusters do not take it yet.** As long as GitHub shows this release
> as a pre-release, no cluster is offered it. Its files are tested first.
"""


def _marked(name, text=""):
    return "<!-- k4all:%s -->\n%s<!-- /k4all:%s -->\n" % (name, text, name)


def _place(name, more=""):
    # GitHub's form sends CRLF
    return re.compile(r"<!-- k4all:%s -->.*?<!-- /k4all:%s -->%s" % (name, name, more), re.S)


def _checked(body):
    if not body.strip():
        raise ValueError("the text of the release is empty")
    return body


def candidate(body):
    """The text of a release that is published and not promoted."""
    title, _, rest = _checked(body).partition("\n")
    return "%s\n\n%s%s\n%s" % (title, _marked(IN_TEST, NOTICE), rest.rstrip("\n") + "\n",
                               _marked(TESTED))


def promoted(body, found=None):
    """The text of the release when it becomes Latest. ``found``: the results
    [{check, result, run}] of the checks, or None when nobody has them: then
    only the notice goes away."""
    text = _place(IN_TEST, r"(\r?\n)*").sub("", _checked(body))
    if found is None:
        return text
    if not found:
        raise ValueError("the decision has no result of a check")
    tested = ("### What was tested\n\nThe files of this release, after they were published:\n\n%s"
              % results.table(found))
    return _place(TESTED).sub(lambda _: _marked(TESTED, tested).rstrip("\n"), text)
