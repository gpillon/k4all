# SPDX-License-Identifier: GPL-3.0-or-later
"""The two places in the text of a final release that change when it is promoted
(k4all#254). A comment marks each, and GitHub does not show comments:

  in-test  after the title: no cluster takes the release yet, that it failed its
           tests, or that it was given up. The promotion removes it
  tested   after the notes: what was tested (release_notes.py). Empty until the
           promotion

Everything else belongs to people and stays, byte for byte. Nobody's text stops a
promotion: without its place, what was tested comes at the end."""

import re

from release_planner import results
from release_planner.given_up import is_minor

IN_TEST, TESTED = "in-test", "tested"

# True also when a person promotes the release and leaves the text: it says what
# GitHub shows.
SAID = "In test: clusters do not take it yet"
NOTICE = """\
> [!IMPORTANT]
> **%s.** As long as GitHub shows this release
> as a pre-release, no cluster is offered it. Its files are tested first.
""" % SAID
SAID_FAILED = "It failed its tests. Do not install it."
FAILED = """\
> [!CAUTION]
> **%s**
""" % SAID_FAILED
GIVEN_UP = """\
> [!CAUTION]
> **{version} was given up. Do not install it.**
>
> {reason}
>
> No cluster is offered it. A cluster on it stays as it is and gets no fixes. {after}
"""
# {place}: what takes its place, by whether somebody has named it
AFTER = "{place}, and a cluster on {version} can go there when that is the Latest release."
KUBERNETES = ("{place}, with an older Kubernetes version, and Kubernetes does not go back. Do not take a "
              "cluster that was installed from {version} there: install it again. With `autoAllow: minor` it "
              "goes there by itself, so take that out of its settings first.")


def _marked(name, text=""):
    return "<!-- k4all:%s -->\n%s<!-- /k4all:%s -->\n" % (name, text, name)


def _place(name, more=""):
    # Never over another mark: one that lost its end would take the text after it.
    return re.compile(r"<!-- k4all:%s -->(?:(?!<!-- /?k4all:).)*<!-- /k4all:%s -->%s"
                      % (name, name, more), re.S)


def _checked(body):
    if not body.strip():
        raise ValueError("the text of the release is empty")
    return body


def candidate(body):
    """The text of a release that is published and not promoted."""
    title, _, rest = _checked(body).partition("\n")
    return "%s\n\n%s%s\n%s" % (title, _marked(IN_TEST, NOTICE), rest.rstrip("\n") + "\n",
                               _marked(TESTED))


def failed(body, warning=FAILED):
    """The text of a release that failed its tests. Without the place of the notice,
    the warning comes after the title."""
    mark = _marked(IN_TEST, warning)
    text, there = _place(IN_TEST).subn(lambda _: mark.rstrip("\n"), _checked(body))
    if there:
        return text
    title, rest = re.match(r"([^\r\n]*)(.*)", body, re.S).groups()
    return "%s\n\n%s%s" % (title, mark, rest)


def given_up(body, entry):
    """The text of a release that was given up. ``entry``: the GivenUp of given_up.py."""
    place = "%s takes its place" % (entry.replaced_by or "The next minor release"
                                    if is_minor(entry.version) else entry.replaced_by or "The next release")
    after = (KUBERNETES if entry.kubernetes_back else AFTER).format(place=place, version=entry.version)
    return failed(body, GIVEN_UP.format(version=entry.version, reason=" ".join(entry.reason.split()),
                                        after=after))


def promoted(body, found=None):
    """The text of the release when it becomes Latest. ``found``: the results
    [{check, result, run}] of the checks, or None when nobody has them: then
    only the notice goes away."""
    # with the empty line after it. GitHub's form sends CRLF
    text = _place(IN_TEST, r"(?:\r?\n){0,2}").sub("", _checked(body))
    if found is None:
        return text
    if not found:
        raise ValueError("the decision has no result of a check")
    tested = _marked(TESTED, results.tested(found))
    text, there = _place(TESTED).subn(lambda _: tested.rstrip("\n"), text)
    if there:
        return text
    ends = re.search(r"(?:\r?\n){0,2}\Z", text).group().count("\n")
    return text + "\n" * (2 - ends) + tested


def still_in_test(text):
    """Whether the notice, the warning, or a mark of them is still in the text of a
    promoted release: one of the two marks was gone, or both."""
    return SAID in text or SAID_FAILED in text or "k4all:%s" % IN_TEST in text
