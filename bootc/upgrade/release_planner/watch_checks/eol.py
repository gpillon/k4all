# SPDX-License-Identifier: GPL-3.0-or-later
"""The pinned Kubernetes minor and Fedora major against their end of life.

Red from 4 months before the date on, so that the next minor release of
k4all is planned in time. Facts: eol-kubernetes.json and eol-fedora.json,
the products of endoflife.date's API v1, whose eolFrom is the day the
upstream support ends (for Kubernetes the end of life, not the start of its
maintenance mode, eoasFrom).
"""

import calendar
import datetime
import re

from release_planner.facts import FactError

TITLE = "End of life"

MONTHS_BEFORE = 4

# (name, file of its dates, the Containerfile's ARG, the line in that ARG)
PRODUCTS = (
    ("Kubernetes", "eol-kubernetes.json", "KUBERNETES_VERSION", r"\d+\.\d+"),
    ("Fedora", "eol-fedora.json", "FEDORA_MAJOR", r"\d+"),
)


def pinned_line(containerfile, arg, pattern):
    """The version line the Containerfile pins in ``arg``."""
    try:
        with open(containerfile, encoding="utf-8") as fh:
            text = fh.read()
    except OSError as exc:
        raise FactError(str(exc)) from None
    found = re.search(r"^ARG %s=(%s)(?![0-9])" % (arg, pattern), text, re.MULTILINE)
    if not found:
        raise FactError("no version in ARG %s of the Containerfile" % arg)
    return found.group(1)


def end_of_life(doc, cycle):
    """The end-of-life date of ``cycle`` in a product of endoflife.date."""
    try:
        dates = {release["name"]: release.get("eolFrom")
                 for release in doc["result"]["releases"]}
    except (AttributeError, KeyError, TypeError):
        raise FactError("the dates are not in the format of endoflife.date") from None
    if cycle not in dates:
        raise FactError("endoflife.date does not list it")
    try:
        return datetime.date.fromisoformat(dates[cycle])
    except (TypeError, ValueError):
        raise FactError("endoflife.date gives no date, but %r" % (dates[cycle],)) from None


def add_months(day, months):
    """``day`` that many months later; the month's last day if it has no such day."""
    years, month = divmod(day.month - 1 + months, 12)
    year, month = day.year + years, month + 1
    return day.replace(year=year, month=month,
                       day=min(day.day, calendar.monthrange(year, month)[1]))


def date_of(facts, name):
    """The end of life of the line of ``name`` that the Containerfile pins. FactError."""
    [(source, arg, pattern)] = [each[1:] for each in PRODUCTS if each[0] == name]
    return end_of_life(facts.json(source), pinned_line(facts.repo_path("bootc/Containerfile"), arg, pattern))


def is_near(date, today):
    return date <= add_months(today, MONTHS_BEFORE)


def warned(facts):
    """The products for which check() is red because of the date, by name. FactError."""
    return [name for name, *_ in PRODUCTS if is_near(date_of(facts, name), facts.today)]


def check(facts):
    red, lines = [], []
    for name, source, arg, pattern in PRODUCTS:
        what = name
        try:
            cycle = pinned_line(facts.repo_path("bootc/Containerfile"), arg, pattern)
            what = "%s %s" % (name, cycle)
            date = end_of_life(facts.json(source), cycle)
        except FactError as exc:
            red.append("could not check the end of life of %s: %s" % (what, exc))
            continue
        line = "%s reaches end of life on %s" % (what, date)
        if is_near(date, facts.today):
            red.append("%s, within %d months or past: plan the next minor release"
                       % (line, MONTHS_BEFORE))
        else:
            lines.append(line)
    return red, lines
