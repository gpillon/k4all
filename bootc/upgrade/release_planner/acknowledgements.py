# SPDX-License-Identifier: GPL-3.0-or-later
"""The acknowledgements (bootc/upgrade/acknowledgements.yaml, which documents
its format): security advisories that do not matter for k4all."""

import collections
import re

from release_planner.entries import PUBLIC, load_entries, public_of

ACKNOWLEDGEMENTS = "bootc/upgrade/acknowledgements.yaml"
FIELDS = ("advisory", "reason", "decidedBy")
ADVISORY = re.compile(r"CVE-\d{4}-\d{4,}|GHSA(-[0-9a-z]{4}){3}|FEDORA-\d{4}-[0-9a-f]+")

# public: the sentence for the status page, or None
Acknowledgement = collections.namedtuple(
    "Acknowledgement", ("advisory", "reason", "decided_by", PUBLIC), defaults=(None,))


def _acknowledgement(fields, need):
    need(ADVISORY.fullmatch(fields["advisory"]),
         "advisory %s is not a CVE, GHSA or FEDORA identifier" % fields["advisory"])
    return Acknowledgement(fields["advisory"], " ".join(fields["reason"].split()),
                           " ".join(fields["decidedBy"].split()), public_of(fields))


def load_acknowledgements(path):
    """The acknowledgements. No file is no acknowledgement. EntryError."""
    return load_entries(path, FIELDS, _acknowledgement)
