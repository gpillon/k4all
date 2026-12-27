# K4All Anaconda Addon - What the K4All page still needs
# Copyright (C) 2024 K4All Project
# SPDX-License-Identifier: GPL-2.0-or-later

"""What is missing before the K4All page is complete, in words.

The graphical and the text page both ask here. In an install with nobody
there (``text --non-interactive``) Anaconda stops at a page that is not
complete and names only its title, on its own screen: the reason goes to that
screen, to the log and to the serial console too (#530).
"""

import logging
import re

from pyanaconda.flags import flags

from com_k4all_installer.constants import VALID_ROLES

log = logging.getLogger(__name__)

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


def page_complete(module):
    """True when nothing is missing. In an install with nobody there, what is
    missing is said once: Anaconda stops right after this."""
    missing = missing_settings(module)
    if missing and not flags.ksprompt:
        _report(missing)
    return not missing


def _report(missing):
    text = ("K4All: the kickstart is not complete, so the install stops here. "
            "In the line %addon com_k4all_installer: " + "; ".join(missing) + ".")
    if text in _reported:
        return
    _reported.add(text)
    log.error(text)
    print(text, flush=True)
    for name in _serial_consoles():
        try:
            with open(f"{CONSOLE_DIR}/{name}", "w", encoding="utf-8") as console:
                console.write(f"\r\n{text}\r\n")
        except OSError:
            log.warning("K4All: cannot write to the console %s", name, exc_info=True)


def _serial_consoles():
    """The kernel's consoles that are not the screen: Anaconda is there."""
    try:
        with open(ACTIVE_CONSOLES, encoding="utf-8") as active:
            names = active.read().split()
    except OSError:
        return []
    return [name for name in names if not re.fullmatch(r"tty\d+", name)]
