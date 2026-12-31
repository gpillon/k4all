#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Look at a cluster with three control planes from outside, once a second, for ever.

    lab-control-look.py FILE API NAME=ADDRESS...

API: the address that kube-vip gives to one of the nodes. It runs on the machine of the
lab, so no reboot of a node takes it away. It logs in nowhere and has no key: it sees
what anybody in that network sees. FILE gets a row for each look, "TIME WHO WHAT ok|no",
with the time at which the look began:

    api answers     there is an API server at the address: any answer to /version
    api ready       and it says at /readyz that it is ready, which asks etcd
    NAME on         the node answers a ping: its system runs
    NAME etcd       the port of its etcd member is open: the member runs
    NAME whole      its own API server says that it is ready. That one asks the etcd member
                    of its node, which answers only when it is up to date with a majority
    NAME ingress    Traefik at its address passes a request on to the pods of control-probes.yaml

Each has a loop of its own, so one that waits holds up no other. lab-control-checks.py reads
the rows.
"""

import datetime
import os
import socket
import subprocess
import sys
import threading
import time

HOST = "control.k4all.lab"
ETCD, API = (int(port) for port in os.environ.get("LOOK_PORTS", "2379 6443").split())
# Seconds that a look may take. An API server gives etcd two seconds before it says no.
PORT_LIMIT, WEB_LIMIT, READY_LIMIT = 1, 1, 4
EVERY = 1


def is_on(address):
    # Never the SSH port: sshd shuts a client out for a while that comes again and again and
    # does not log in (PerSourcePenalties), and the lab's own SSH comes from the same address.
    return subprocess.run(["ping", "-n", "-q", "-c", "1", "-W", str(PORT_LIMIT), address], stdin=subprocess.DEVNULL,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False).returncode == 0


def is_open(address, port):
    try:
        with socket.create_connection((address, port), timeout=PORT_LIMIT):
            return True
    except OSError:
        return False


def ask(url, limit, *more):
    """(HTTP status or 000, the body's first line)"""
    proc = subprocess.run(["curl", "-sk", "-m", str(limit), "-w", "\n%{http_code}", *more, url],
                          stdin=subprocess.DEVNULL, capture_output=True, check=False)
    rows = proc.stdout.decode(errors="replace").splitlines() or ["000"]
    return rows[-1], rows[0]


def api(address, path, limit):
    return ask("https://%s:%d%s" % (address, API, path), limit)[0]


def ingress(address):
    # From http to https when Traefik sends us there, as it does with a browser.
    status, body = ask("http://%s/hostname" % HOST, WEB_LIMIT, "-L", "--resolve", "%s:80:%s" % (HOST, address),
                       "--resolve", "%s:443:%s" % (HOST, address))
    return status == "200" and body.startswith("web-")


def looks_of(address, nodes):
    """[(who, what, a look that says yes or no)]"""
    found = [("api", "answers", lambda: api(address, "/version", 2) != "000"),
             ("api", "ready", lambda: api(address, "/readyz", READY_LIMIT) == "200")]
    for name, ip in nodes:
        found += [(name, "on", lambda ip=ip: is_on(ip)), (name, "etcd", lambda ip=ip: is_open(ip, ETCD)),
                  (name, "whole", lambda ip=ip: api(ip, "/readyz", READY_LIMIT) == "200"),
                  (name, "ingress", lambda ip=ip: ingress(ip))]
    return found


def main(argv):
    path, address, nodes = argv[0], argv[1], [text.split("=") for text in argv[2:]]
    with open(path, "a", encoding="utf-8", buffering=1) as fh:
        lock = threading.Lock()

        def loop(who, what, look):
            while True:
                began, stamp = time.monotonic(), datetime.datetime.now(datetime.timezone.utc)
                word = "ok" if look() else "no"
                with lock:
                    fh.write("%s %s %s %s\n" % (stamp.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z", who, what, word))
                time.sleep(max(0.0, EVERY - (time.monotonic() - began)))

        threads = [threading.Thread(target=loop, args=look) for look in looks_of(address, nodes)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()


if __name__ == "__main__":
    main(sys.argv[1:])
