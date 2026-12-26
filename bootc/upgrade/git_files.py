#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Writes the files that a commit has in a folder, each as it is in git:

    git_files.py COMMIT FOLDER DIR      COMMIT:FOLDER as DIR/FOLDER

Not "git archive", which leaves out or changes a file when a .gitattributes of the
commit says so, and not a checkout, which ends at a name that the file system does not
take. A file with such a name gets another one, so the copy has all of them. A link is a
file with its target in it. Exit 1 when the copy is not whole.
"""

import hashlib
import os
import re
import subprocess
import sys

NAME = re.compile(r"[^/\0]{1,200}")


def place(path):
    """Where the file ``path`` goes, below its own folder."""
    folder, *names = path.split("/")
    if all(NAME.fullmatch(name) and len(os.fsencode(name)) <= 200 and name not in (".", "..", ".git")
           for name in names) and len(os.fsencode(path)) <= 1000:
        return path
    return "%s/not-a-name-%s" % (folder, hashlib.sha256(os.fsencode(path)).hexdigest()[:16])


def git(*args, **more):
    return subprocess.run(("git", *args), stdout=subprocess.PIPE, check=True, **more).stdout


def files(commit, folder):
    """(path, content) of each file; a submodule is one without content."""
    rows = [row.split("\t", 1) for row in os.fsdecode(
        git("ls-tree", "-r", "-z", commit, "--", folder + "/")).split("\0") if row]
    rows = [(path, *about.split(" ")[1:]) for about, path in rows]
    blobs = [blob for _, kind, blob in rows if kind == "blob"]
    answer = git("cat-file", "--batch", input="".join(blob + "\n" for blob in blobs).encode())
    at = 0
    for path, kind, blob in rows:
        content = b""
        if kind == "blob":
            end = answer.index(b"\n", at)
            told, size = answer[at:end].split(b" blob ")
            if told != blob.encode():
                raise ValueError("git gave another file than %s" % blob)
            content, at = answer[end + 1:end + 1 + int(size)], end + 2 + int(size)
        yield path, content


def main():
    if len(sys.argv) != 4:
        print(__doc__, file=sys.stderr)
        return 2
    commit, folder, directory = sys.argv[1:]
    os.makedirs(directory, exist_ok=True)
    for path, content in files(commit, folder):
        path = os.path.join(directory, place(path))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "xb") as fh:
            fh.write(content)
    return 0


if __name__ == "__main__":
    sys.exit(main())
