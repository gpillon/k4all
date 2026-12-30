# K4All Anaconda Addon - the data of a node that joins by itself
# Copyright (C) 2024 K4All Project
# SPDX-License-Identifier: GPL-2.0-or-later

"""The join data, version 1: its fields and their checks.

They come from the join volume (join_volume.py) or from the key ``joinNode``
in the %addon section of a kickstart (service/kickstart.py). The format is
described in docs/join-volume.md of gpillon/k4all; k4all-operator writes it.
Every check is a ValueError that says what to do and never repeats a token,
a key or a password.
"""

import datetime
import ipaddress
import json
import os
import re

VERSION = 1
ROLES = ("worker", "control")

VOLUME_FIELDS = ("version", "release", "role", "name", "disk", "network",
                 "user", "join")
NETWORK_FIELDS = ("interface", "address", "gateway", "dns")
USER_FIELDS = ("sshKeys", "passwordHash")
JOIN_FIELDS = ("endpoint", "token", "caCertHashes", "certificateKey",
               "expiresAt")

# In a kickstart these are commands of the kickstart, and those count.
KICKSTART_COMMANDS = {
    "role": "--role of the %addon line",
    "name": "network --hostname",
    "disk": "ignoredisk, clearpart and part",
    "network": "network",
    "user": "user and sshkey",
}

LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
NAME = re.compile(r"%s(?:\.%s)*" % (LABEL, LABEL))
RELEASE = re.compile(r"v?\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?")
TOKEN = re.compile(r"[a-z0-9]{6}\.[a-z0-9]{16}")
CA_HASH = re.compile(r"sha256:[0-9a-f]{64}")
CERTIFICATE_KEY = re.compile(r"[0-9a-f]{64}")
DISK = re.compile(r"/dev/[A-Za-z0-9][A-Za-z0-9/_.:+=@-]*")
INTERFACE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,14}"
                       r"|[0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){5}")
SSH_KEY = re.compile(r"(?:ssh|ecdsa|sk-ssh|sk-ecdsa)-[A-Za-z0-9@.-]+ "
                     r"[A-Za-z0-9+/]+={0,3}(?: [A-Za-z0-9@._+:/ -]*)?")
# crypt(3): yescrypt, SHA-512, SHA-256, bcrypt.
PASSWORD_HASH = re.compile(r"\$(?:y|6|5|2[aby])\$[A-Za-z0-9./$=,]{20,200}")


def _fields(data, known, where, required=()):
    if not isinstance(data, dict):
        raise ValueError("%s is not an object with fields" % where)
    unknown = sorted(str(key) for key in set(data) - set(known))
    if unknown:
        raise ValueError("%s has fields that this release of k4all does not "
                         "know: %s" % (where, ", ".join(unknown)))
    for key in required:
        if data.get(key) in (None, "", [], {}):
            raise ValueError("%s has no %s" % (where, key))
    return {key: value for key, value in data.items() if value is not None}


def _match(value, pattern, what):
    """The value itself, when all of it has the pattern."""
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise ValueError("%s is not valid" % what)
    return value


def _version(data):
    if data.get("version") != VERSION or data.get("version") is True:
        raise ValueError(
            "the join data has the format version %r, and this release of "
            "k4all reads version %d" % (data.get("version"), VERSION))


def check_endpoint(value):
    """HOST:PORT; an IPv6 address in brackets."""
    host, colon, port = str(value).rpartition(":")
    if not colon or not re.fullmatch(r"\d{1,5}", port) \
            or not 0 < int(port) < 65536:
        raise ValueError("join.endpoint is not HOST:PORT")
    try:
        if host.startswith("[") and host.endswith("]"):
            ipaddress.IPv6Address(host[1:-1])
        elif re.fullmatch(r"[\d.]+", host):
            ipaddress.IPv4Address(host)
        else:
            _match(host.lower(), NAME, "the host")
    except ValueError as error:
        raise ValueError("join.endpoint is not HOST:PORT") from error
    return str(value)


def expires_at(value):
    """The time as a datetime; only UTC, as the operator writes it."""
    try:
        return datetime.datetime.strptime(
            str(value), "%Y-%m-%dT%H:%M:%SZ").replace(
                tzinfo=datetime.timezone.utc)
    except ValueError as error:
        raise ValueError("join.expiresAt is not a time such as "
                         "2030-01-31T12:00:00Z") from error


def clock_warning(join, now=None):
    """What to say when the join looks over by the clock of this machine.

    Never an error: a PC that ran Windows keeps local time in its hardware
    clock, which the installer reads as UTC. The API server knows whether the
    token is still good, and the first boot asks it.
    """
    now = now or datetime.datetime.now(datetime.timezone.utc)
    if not join.get("expiresAt") or now < expires_at(join["expiresAt"]):
        return ""
    return ("the join was open until %s, and the clock of this machine says "
            "%s. The clock can be wrong, so the installation goes on. If the "
            "join is over, the node says so at its first boot, and needs a new "
            "one" % (join["expiresAt"], now.strftime("%Y-%m-%dT%H:%M:%SZ")))


def mark(join):
    """The LVM tag on the system that was installed with this join data.

    The first half of the token is its public name in the cluster, and each
    new join has another one.
    """
    return "k4all-join-" + join["token"].partition(".")[0]


def check_join(join, role):
    """The object ``join``, for a node of this role."""
    if role not in ROLES:
        raise ValueError("join data is for a worker or a control plane, not "
                         "for the role %s" % (role or "(none)"))
    join = _fields(join, JOIN_FIELDS, "join", ("endpoint", "token"))
    if not join.get("caCertHashes"):
        raise ValueError(
            "the join data has no hash of the cluster's CA (caCertHashes): "
            "without it the node could join a false cluster")
    if not isinstance(join["caCertHashes"], list):
        raise ValueError("join.caCertHashes is not a list")
    check_endpoint(join["endpoint"])
    _match(join["token"], TOKEN, "join.token")
    for value in join["caCertHashes"]:
        _match(value, CA_HASH, "a hash in join.caCertHashes")
    if role == "control":
        _match(join.get("certificateKey"), CERTIFICATE_KEY,
               "join.certificateKey, which a control plane needs,")
    elif join.get("certificateKey"):
        raise ValueError("join.certificateKey is for a control plane, and "
                         "this node is a worker")
    if join.get("expiresAt"):
        expires_at(join["expiresAt"])
    return join


def check_network(network):
    network = _fields(network, NETWORK_FIELDS, "network")
    if "interface" in network:
        _match(network["interface"], INTERFACE, "network.interface")
    if "address" not in network:
        if "gateway" in network or "dns" in network:
            raise ValueError("network has a gateway or DNS servers and no "
                             "address")
        return network
    try:
        address = ipaddress.IPv4Interface(network["address"])
        if "/" not in network["address"] or address.network.prefixlen > 30:
            raise ValueError
    except (TypeError, ValueError) as error:
        raise ValueError("network.address is not an IPv4 address with its "
                         "prefix, such as 192.0.2.20/24") from error
    dns = network.get("dns", [])
    if not isinstance(dns, list):
        raise ValueError("network.dns is not a list")
    try:
        servers = [ipaddress.IPv4Address(value) for value in dns]
        gateway = ipaddress.IPv4Address(network.get("gateway"))
    except ValueError as error:
        raise ValueError("network with an address needs a gateway, and the "
                         "gateway and DNS servers are IPv4 addresses") from error
    if gateway not in address.network or gateway == address.ip:
        raise ValueError("network.gateway is not in the network of the address")
    if not servers:
        raise ValueError("network with an address needs a DNS server")
    return network


def check_user(user):
    user = _fields(user, USER_FIELDS, "user")
    keys = user.get("sshKeys", [])
    if not isinstance(keys, list):
        raise ValueError("user.sshKeys is not a list")
    for key in keys:
        _match(key, SSH_KEY, "a key in user.sshKeys")
    if user.get("passwordHash"):
        _match(user["passwordHash"], PASSWORD_HASH,
               "user.passwordHash (as mkpasswd or openssl passwd -6 write it)")
    if not keys and not user.get("passwordHash"):
        raise ValueError("user has neither an SSH key nor a password hash: "
                         "nobody could log in to the node")
    return user


def check_volume(data):
    """All of node.json on a join volume."""
    if not isinstance(data, dict):
        raise ValueError("the join data is not an object with fields")
    _version(data)
    data = _fields(data, VOLUME_FIELDS, "the join data",
                   ("release", "role", "disk", "user", "join"))
    if data["role"] not in ROLES:
        raise ValueError("role is not worker or control")
    _match(data["release"], RELEASE, "release")
    if "name" in data:
        _match(data["name"], NAME, "name")
        if len(data["name"]) > 63 or data["name"].startswith("localhost"):
            raise ValueError("name is not valid")
    _match(data["disk"], DISK, "disk")
    if ".." in data["disk"]:
        raise ValueError("disk is not valid")
    data["network"] = check_network(data.get("network", {}))
    data["user"] = check_user(data["user"])
    data["join"] = check_join(data["join"], data["role"])
    return data


def check_kickstart(data, role):
    """The key joinNode of a kickstart's %addon section."""
    if not isinstance(data, dict):
        raise ValueError("joinNode is not an object with fields")
    _version(data)
    for key, command in KICKSTART_COMMANDS.items():
        if key in data:
            raise ValueError("joinNode.%s: in a kickstart this is %s"
                             % (key, command))
    data = _fields(data, ("version", "release", "join"), "joinNode", ("join",))
    if "release" in data:
        _match(data["release"], RELEASE, "release")
    data["join"] = check_join(data["join"], role)
    return data


# --- the release that this installer installs ---------------------------------

REPO = "/run/install/repo/container"
KICKSTART = "/run/install/ks.cfg"


def installer_release(repo=REPO, kickstart=KICKSTART):
    """The k4all release of the OS image that the installer writes.

    An ISO holds the image, whose label says it. A kickstart that takes the
    image from a registry says it with the tag. "" when neither tells.
    """
    try:
        with open(kickstart, encoding="utf-8", errors="replace") as stream:
            for line in stream:
                words = line.split()
                if words[:1] != ["ostreecontainer"]:
                    continue
                for word in words:
                    tag = re.search(r"/k4all[a-z-]*:(%s)$" % RELEASE.pattern, word)
                    if tag:
                        return re.sub(r"-(amd64|arm64)$", "", tag.group(1))
    except OSError:
        pass
    try:
        def blob(digest):
            path = os.path.join(repo, "blobs", *digest.split(":"))
            with open(path, encoding="utf-8") as stream:
                return json.load(stream)

        with open(os.path.join(repo, "index.json"), encoding="utf-8") as stream:
            image = json.load(stream)["manifests"][0]
        config = blob(blob(image["digest"])["config"]["digest"])
        return config["config"]["Labels"]["io.k4all.version"] or ""
    except (OSError, ValueError, LookupError, TypeError):
        return ""


def check_release(wanted, found):
    """The node gets the OS release of the cluster, and no other."""
    if not found:
        raise ValueError("cannot tell which release of k4all this installer "
                         "installs, and the cluster has %s" % wanted)
    if wanted.lstrip("v") != found.lstrip("v"):
        raise ValueError(
            "this installer installs k4all %s, and the cluster has %s: start "
            "the machine from the ISO of %s" % (found, wanted, wanted))
