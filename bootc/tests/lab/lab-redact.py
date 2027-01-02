#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Keep a lab's settings out of the public log and artifacts of a lab job.

    lab-redact.py check             the settings file is valid
    lab-redact.py mask              GitHub's ::add-mask:: commands, for the
                                    log of every later step
    lab-redact.py filter            stdin to stdout, redacted
    lab-redact.py tree DIR          redact every file of DIR in place

All take --settings FILE (default /etc/k4all-lab/settings.env, the file of
docs/lab-runner.md) and --words FILE: more words to redact, one a line
(lab-facts.sh: the runner VM's own addresses and names).

Every value of the settings file is redacted, whole and in its parts (the
host of a URL, the address of 192.0.2.7/24), except those of PUBLIC keys. A
VLAN number is redacted only where the text says it is one ("vlan 7",
"eth0.7"): a bare 7 is everywhere. A value too short to find safely is
refused.

No message names a value, only its key or its line. Exit 0 done, 1 refused:
the settings or a file cannot be read, so nothing may be uploaded.
"""

import argparse
import gzip
import json
import os
import re
import sys

SETTINGS = "/etc/k4all-lab/settings.env"
# Keys whose value is public (the size is a runner label), and their values.
PUBLIC = {
    "LAB_SIZE": ("lab-3node", "lab-2node", "lab-3small"),
    "LAB_REGISTRATION": ("ephemeral", "persistent", "jit"),
}
VLAN_KEY = "LAB_VLAN"
MIN_LENGTH = 4
# Parts of a value that say nothing about a lab, and that a node's logs are
# full of.
GENERIC = {"http", "https", "true", "false", "none", "localhost", "local", "internal",
           "root", "admin", "user", "core", "runner", "ubuntu", "k4all"}
# How GitHub's masks, which are plain substrings, can cover a VLAN number.
VLAN_MASKS = ("LAB_VLAN=%s", "VLAN=%s", "vlan=%s", "vlan%s", "vlan %s", "VLAN %s", "eth0.%s",
              "ens18.%s")
STARS = b"***"


class Refused(Exception):
    pass


def read_settings(path):
    """{key: value} of the settings file, validated."""
    try:
        with open(path, encoding="utf-8") as fh:
            lines = fh.read().splitlines()
    except (OSError, UnicodeDecodeError) as exc:
        raise Refused("cannot read the settings file: %s" % type(exc).__name__) from None
    settings = {}
    for number, raw in enumerate(lines, 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        match = re.match(r"^([A-Z][A-Z0-9_]*)=(.*)$", line)
        if not match:
            raise Refused("line %d of the settings file is not KEY=VALUE" % number)
        key, value = match.group(1), match.group(2).strip()
        if len(value) > 1 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1].strip()
        if value:
            settings[key] = value
    for key, allowed in PUBLIC.items():
        if settings.get(key) not in allowed:
            raise Refused("%s must be one of: %s" % (key, ", ".join(allowed)))
    if VLAN_KEY in settings and not re.match(r"^\d{1,4}$", settings[VLAN_KEY]):
        raise Refused("%s must be a number" % VLAN_KEY)
    return settings


def parts_of(value):
    """The words of a value that would give something away on their own."""
    words = set()
    for word in re.split(r"[\s,;/@=]+", value):
        words.add(word)
        match = re.match(r"^([^:]+):([^:]+)$", word)    # host:port, user:password
        if match:
            words.update(match.groups())
    for word in list(words):
        if re.match(r"^[\w-]+(\.[\w-]+)+$", word) and re.search(r"[A-Za-z]", word):
            host, domain = word.split(".", 1)
            words.add(host)
            if "." in domain:
                words.add(domain)
    return {w for w in words if len(w) >= MIN_LENGTH and w.strip(":").lower() not in GENERIC
            and not re.match(r"^\d{1,5}$", w)}


def secrets_of(settings, words_path):
    """The words to redact, longest first."""
    words = set()
    for key, value in settings.items():
        if key in PUBLIC or key == VLAN_KEY:
            continue
        found = parts_of(value)
        if len(value) >= MIN_LENGTH and value.lower() not in GENERIC:
            found.add(value)
        if not found:
            raise Refused("the value of %s is too short to redact (%d characters at least)"
                          % (key, MIN_LENGTH))
        words |= found
    if words_path:
        try:
            with open(words_path, encoding="utf-8") as fh:
                words |= {w for w in fh.read().split()
                          if len(w) >= MIN_LENGTH and w.lower() not in GENERIC}
        except (OSError, UnicodeDecodeError) as exc:
            raise Refused("cannot read the words file: %s" % type(exc).__name__) from None
    # As JSON writes them, for the evidence of kubectl -o json.
    words |= {json.dumps(w)[1:-1] for w in words}
    return sorted(words, key=lambda w: (-len(w), w))


def redactor(settings, secrets):
    """A function bytes -> (redacted bytes, number of places)."""
    rules = []
    if secrets:
        rules.append((re.compile(b"|".join(re.escape(w.encode()) for w in secrets), re.I),
                      STARS))
    if VLAN_KEY in settings:
        number = settings[VLAN_KEY].encode()
        rules.append((re.compile(
            rb"((?:vlan|\bvid)[\W_]*(?:id[\W_]*|tag[\W_]*)?|\btag=|"
            rb"\b(?:en|eth|bond|br|vmbr)\w*\.)" + number + rb"(?!\d)", re.I),
            rb"\1" + STARS))

    def redact(data):
        places = 0
        for regex, new in rules:
            data, count = regex.subn(new, data)
            places += count
        return data, places
    return redact


def redact_file(path, redact):
    if path.endswith(".gz"):
        with gzip.open(path, "rb") as fh:
            data = fh.read()
    else:
        with open(path, "rb") as fh:
            data = fh.read()
    data, places = redact(data)
    if places:
        if redact(data)[1]:
            raise Refused("a value is still in a file after the redaction")
        with (gzip.open if path.endswith(".gz") else open)(path, "wb") as fh:
            fh.write(data)
    return places


def redact_tree(root, redact):
    """Redacts the files of root, and their names. Links go: an upload
    follows them out of the tree."""
    files = places = 0
    for directory, subdirs, names in os.walk(root, topdown=False):
        for name in names + subdirs:
            path = os.path.join(directory, name)
            if os.path.islink(path):
                os.unlink(path)
                continue
            if name in names:
                files += 1
                try:
                    places += redact_file(path, redact)
                except (OSError, EOFError) as exc:
                    raise Refused("cannot redact a file: %s" % type(exc).__name__) from None
            new, renamed = redact(os.fsencode(name))
            if renamed:
                places += renamed
                os.rename(path, os.path.join(directory, os.fsdecode(new)))
    return files, places


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("command", choices=("check", "mask", "filter", "tree"))
    parser.add_argument("dir", nargs="?")
    parser.add_argument("--settings", default=SETTINGS)
    parser.add_argument("--words", default="")
    # intermixed: before Python 3.12 an option between the command and the
    # directory makes parse_args refuse the directory
    args = parser.parse_intermixed_args(argv)
    if (args.command == "tree") != bool(args.dir):
        parser.error("tree, and only tree, needs a directory")
    try:
        settings = read_settings(args.settings)
        secrets = secrets_of(settings, args.words)
        redact = redactor(settings, secrets)
        if args.command == "check":
            print("the settings file is valid: %s, %s"
                  % tuple(settings[key] for key in PUBLIC))
        elif args.command == "mask":
            words = {v for w in secrets for v in (w, w.lower(), w.upper())}
            if VLAN_KEY in settings:
                words |= {mask % settings[VLAN_KEY] for mask in VLAN_MASKS}
            for word in sorted(words):
                print("::add-mask::" + word.replace("%", "%25"))
        elif args.command == "filter":
            for line in sys.stdin.buffer:
                sys.stdout.buffer.write(redact(line)[0])
                sys.stdout.buffer.flush()
        else:
            print("%d files, %d places redacted" % redact_tree(args.dir, redact))
    except Refused as exc:
        print("lab-redact: %s" % exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
