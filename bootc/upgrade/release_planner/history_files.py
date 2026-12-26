# SPDX-License-Identifier: GPL-3.0-or-later
"""The files of the history (k4all#399) in a folder: a copy of its branch, or what a
run wants to add."""

import os

from release_planner import history


def read(directory):
    """{path below ``directory``: text} of every file in it. A link is not followed, and
    a file that is too long to be an event is cut, so it is none."""
    files = {}
    for folder, _, names in os.walk(directory):
        for name in names:
            path = os.path.join(folder, name)
            if os.path.islink(path) or not os.path.isfile(path):
                text = ""
            else:
                with open(path, encoding="utf-8", errors="replace") as fh:
                    text = fh.read(history.FILE_LIMIT + 1)
            files[os.path.relpath(path, directory).replace(os.sep, "/")] = text
    return files


def write(directory, files):
    """files: {path: text}, each path of one of history.id_of()."""
    for path, text in files.items():
        path = os.path.join(directory, path)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)


def events(directory):
    """The events of a copy of the branch, as history.shown gives them. Only what is in
    its folder: the branch has a README too."""
    return [history.shown(path, text) for path, text in sorted(read(directory).items())
            if path.startswith(history.FOLDER)]
