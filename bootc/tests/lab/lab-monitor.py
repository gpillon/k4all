#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Give commands to the monitor of a QEMU, and print what it says.

    lab-monitor.py SOCKET COMMAND...

Exit 1 when it does not answer each within TIMEOUT seconds."""

import os
import socket
import sys

TIMEOUT = 5
PROMPT = b"(qemu) "


def answer(sock):
    text = b""
    while not text.endswith(PROMPT):
        data = sock.recv(65536)
        if not data:
            raise OSError("the monitor hung up")
        text += data
    return text.decode(errors="replace").replace("\r", "")


def main(path, *commands):
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(TIMEOUT)
        try:
            # A socket's path has at most 107 bytes.
            os.chdir(os.path.dirname(path) or ".")
            sock.connect(os.path.basename(path))
            print(answer(sock))
            for command in commands:
                sock.sendall(command.encode() + b"\n")
                print(answer(sock))
        except OSError as exc:
            print("lab-monitor: %s: %s" % (path, exc), file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    sys.exit(main(*sys.argv[1:]))
