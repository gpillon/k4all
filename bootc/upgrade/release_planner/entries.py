# SPDX-License-Identifier: GPL-3.0-or-later
"""The files where people record decisions for the watch: holds.yaml and
acknowledgements.yaml. Each is one list of mappings, and every field of an
entry is a required text."""

import os


class EntryError(Exception):
    """The file cannot be used at all: none of its entries counts."""


def load_entries(path, fields, entry):
    """[entry(fields of one, need)] of the file at ``path``, whose one key is
    its name. need(condition, message) refuses the file. No file is no entry.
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
        unknown = sorted(set(row) - set(fields))
        need(not unknown, "unknown field %s" % ", ".join(unknown))
        for field in fields:
            need(isinstance(row.get(field), str) and row[field].strip(), "no %s" % field)
        return entry(row, need)
    return [load(number, row) for number, row in enumerate(rows, 1)]
