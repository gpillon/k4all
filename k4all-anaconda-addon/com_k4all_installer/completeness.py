# K4All Anaconda Addon - What the K4All page still needs
# Copyright (C) 2024 K4All Project
# SPDX-License-Identifier: GPL-2.0-or-later

"""What is missing before the K4All page is complete, in words.

The graphical and the text page both ask here. In an install with nobody
there (``text --non-interactive``) Anaconda stops at a page that is not
complete and names only its title, on its screen and in its log. So the text
page puts the reason in its title, and it goes to the log and to the serial
console from here (#530).
"""

import os
import re

from pyanaconda.anaconda_loggers import get_module_logger
from pyanaconda.flags import flags

from com_k4all_installer.constants import VALID_ROLES

log = get_module_logger(__name__)

ACTIVE_CONSOLES = "/sys/class/tty/console/active"
CONSOLE_DIR = "/dev"

_reported = set()


def missing_settings(module):
    """One sentence for each setting the page needs, with the kickstart
    option that gives it; [] when the page is complete."""
    role = ""
    try:
        role = module.Role
    except Exception:
        log.debug("K4All: the role cannot be read", exc_info=True)
    if role not in VALID_ROLES:
        return ["the node has no role: --role=bootstrap, --role=control or --role=worker"]

    missing = []
    try:
        ha = module.HaType
        if ha != "none" and not module.ApiControlEndpoint:
            missing.append(
                f"--ha={ha} needs the virtual IP of the control plane, a free address of "
                "the nodes' network: --api-control-endpoint=<address>")
        if role == "bootstrap":
            missing += _missing_ingress(module)
    except Exception:
        log.error("K4All: the settings cannot be read", exc_info=True)
    return missing


def _missing_ingress(module):
    traefik, cilium = module.IngressTraefikEnabled, module.IngressCiliumEnabled
    if not traefik and not cilium:
        return ["no ingress controller is on: leave Traefik on, or give Cilium's ingress "
                "its address with --ingress-cilium-ip=<address>"]
    if traefik and cilium:
        ips = module.IngressTraefikDedicatedIP, module.IngressCiliumDedicatedIP
        if ips[0] == ips[1]:
            return ["Traefik and Cilium's ingress need two different addresses: "
                    "--ingress-traefik-ip=<address> or --ingress-cilium-ip=<address>"]
    return []


def nobody_is_there():
    """True when Anaconda asks nothing: it stops at a page not complete."""
    return not flags.ksprompt


def report(missing):
    """Say once, in the log and on the serial console, why the install stops.
    Returns the reason."""
    reason = "; ".join(missing)
    text = f"K4All: the line %addon com_k4all_installer of the kickstart is not complete: {reason}."
    if text not in _reported:
        _reported.add(text)
        log.error(text)
        for name in _other_consoles():
            _write(name, text)
    return reason


def _write(name, text):
    """One try that never waits: a console may have nobody at the other end."""
    try:
        console = os.open(f"{CONSOLE_DIR}/{name}", os.O_WRONLY | os.O_NONBLOCK | os.O_NOCTTY)
        try:
            os.write(console, f"\r\n{text}\r\n".encode())
        finally:
            os.close(console)
    except OSError:
        log.warning("K4All: cannot write to the console %s", name, exc_info=True)


def _other_consoles():
    """The kernel's consoles where Anaconda is not: it runs on a screen, or on
    the last console."""
    try:
        with open(ACTIVE_CONSOLES, encoding="utf-8") as active:
            names = active.read().split()
    except OSError:
        return []
    return [name for name in names[:-1] if not re.fullmatch(r"tty\d+", name)]
