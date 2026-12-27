# K4All Anaconda Addon - The questions of the text pages
# Copyright (C) 2024 K4All Project
# SPDX-License-Identifier: GPL-2.0-or-later

"""Asks for a value in the text installer, and refuses one that cannot be right.

A check gets the answer without its blanks and returns why it is refused, or "".
"""

import ipaddress
import re

from pyanaconda.ui.tui.tuiobject import Dialog

_HOST = re.compile(r"[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?")
_DEVICE = re.compile(r"[^\s/,]{1,15}")


def address(value):
    try:
        ipaddress.IPv4Address(value)
    except ValueError:
        return f"{value} is not an IPv4 address, such as 192.168.1.200"
    return ""


def network(value):
    try:
        if "/" in value:
            ipaddress.IPv4Network(value, strict=False)
            return ""
    except ValueError:
        pass
    return f"{value} is not a network, such as 10.96.0.0/16"


def endpoint(value):
    """A name or an address, with a port or without: as kubeadm takes it."""
    host, colon, port = value.partition(":")
    if colon and not (port.isdecimal() and 0 < int(port) < 65536):
        return f"{port} is not a port"
    if re.fullmatch(r"[0-9.]+", host):
        return address(host)
    if len(host) > 253 or not _HOST.fullmatch(host):
        return f"{host} is not a host name or an IPv4 address"
    return ""


def devices(value):
    for name in value.split(","):
        if not _DEVICE.fullmatch(name.strip()):
            return f"{value} is not a list of network devices, such as eth1,bond0"
    return ""


def ask(title, check, empty):
    """The answer to a question about ``title``. ENTER alone answers "", and
    ``empty`` says in the question what that does."""
    def accepts(answer, report):
        refusal = check(answer.strip()) if answer.strip() else ""
        if refusal:
            report(refusal)
        return not refusal

    answer = Dialog(f"{title} (nothing: {empty})", conditions=[accepts]).run()
    return (answer or "").strip()
