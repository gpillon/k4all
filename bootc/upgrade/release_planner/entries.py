# SPDX-License-Identifier: GPL-3.0-or-later
"""The files where people record decisions: holds.yaml and
acknowledgements.yaml for the watch, acceptances.yaml for `chart-pins`. Each is
one list of mappings, and every field of an entry is a required text, or a
required list of texts.

The reason of an entry is a note among the people who work on k4all. The status page is
for everybody, so it never shows the reason: an entry may have one more field, PUBLIC,
with a sentence for that page. Without it the page has the link to the entry only."""

import os
import re

from release_planner import site

PUBLIC = "public"
PUBLIC_LIMIT = 200
# An order, as far as a program can see one: at the start, or after a semicolon or a colon.
ORDER = (r"(?i:\bplease\b|(?:^|[;:]\s+(?:and |then )?)(?:(?:do not|don't|never|always)\b"
         r"|(?:look|wait|go)\s+(?:again|at|back|for|out|to|until)\b"
         r"|(?:add|ask|change|check|close|delete|install|keep|make|merge|move|open|read|remove|run|see|set|"
         r"start|stop|take|test|try|update|use|write)\s+"
         r"(?:the|an?|it|its|this|that|these|those|them|all|both|one|sure|again)\b))")
# {what a sentence for the page does not have: how that looks}. The page speaks to nobody.
NOT_PLAIN = {
    "more than one sentence": r"[.!?]\s+\S", "the name of a file": r"\.(ya?ml|json|py|sh|md|html)\b",
    # podNetwork, and not eBPF
    "code": "`", "the name of a field": r"\b(?!macOS\b|openSUSE\b)[a-z]{2,}[A-Z]|(?<!\S)\.\w",
    "the number of a ticket": r"#\d", "a link": "://", "a question": r"\?", "an @": "@",
    "an order": ORDER,
    "a word that speaks to somebody": r"(?i:\b(?:you|your|yours|yourself|we|our|ours|us|me|my|I|somebody|"
                                      r"nobody|person|people|users?)\b)"}


class EntryError(Exception):
    """The file cannot be used at all: none of its entries counts."""


def _is_text(value):
    return isinstance(value, str) and bool(value.strip())


def public_of(fields):
    """The sentence for the page of the fields of an entry, or None."""
    return " ".join(fields[PUBLIC].split()) if PUBLIC in fields else None


def public_problems(text):
    """Why ``text`` is no sentence for the page, as far as a program can say it; []
    also for None. The files are checked with this in every pull request, and a program
    that only reads them does not ask."""
    if text is None:
        return []
    found = [what for what, pattern in NOT_PLAIN.items() if re.search(pattern, text)]
    return found + ["a private name or address"] * (site.without_secrets(text) != text) \
        + ["no full stop at the end"] * (not text.endswith(".")) \
        + ["more than %d letters" % PUBLIC_LIMIT] * (len(text) > PUBLIC_LIMIT)


def not_public(path, entries):
    """[the message for each entry whose sentence for the page is none]."""
    return ["%s: %s %d: %s has %s" % (os.path.basename(path), type(entry).__name__.lower(), number,
                                      PUBLIC, ", ".join(public_problems(entry.public)))
            for number, entry in enumerate(entries, 1) if public_problems(entry.public)]


def load_entries(path, fields, entry, lists=()):
    """[entry(fields of one, need)] of the file at ``path``, whose one key is
    its name. ``lists``: the fields that are a list of texts. PUBLIC may be there or not.
    need(condition, message) refuses the file. No file is no entry.
    EntryError."""
    import yaml
    filename = os.path.basename(path)
    key = os.path.splitext(filename)[0]
    try:
        with open(path, encoding="utf-8") as fh:
            # every value as the text in the file: 1.10 is no number
            doc = yaml.load(fh, Loader=yaml.BaseLoader)
    except FileNotFoundError:
        return []
    except (OSError, ValueError, yaml.YAMLError) as exc:
        raise EntryError("cannot read %s: %s" % (filename, " ".join(str(exc).split()))) from None
    rows = doc.get(key) if isinstance(doc, dict) else None
    if not isinstance(rows, list):
        raise EntryError("%s: %s is not a list" % (filename, key))

    def load(number, row):
        def need(condition, message):
            if not condition:
                raise EntryError("%s: %s %d: %s" % (filename, key[:-1], number, message))

        need(isinstance(row, dict), "not a mapping")
        unknown = sorted(set(row) - {*fields, PUBLIC})
        need(not unknown, "unknown field %s" % ", ".join(unknown))
        for field in fields:
            value = row.get(field)
            if field in lists:
                need(isinstance(value, list) and value and all(map(_is_text, value)),
                     "%s is not a list of texts" % field)
            else:
                need(_is_text(value), "no %s" % field)
        need(PUBLIC not in row or _is_text(row[PUBLIC]), "%s is not a text" % PUBLIC)
        return entry(row, need)
    return [load(number, row) for number, row in enumerate(rows, 1)]
