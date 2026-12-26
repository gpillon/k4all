#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Is a red test red only because downloads were refused? (k4all#398)

    refused.py download DOWNLOAD_FAILED
    refused.py jobs DIRECTORY --plan "REASON" --matrix JSON --attempt N

Such a test says nothing about the release: its failed jobs can start again. The
answer is the output `reason` of the test's workflow, one line that begins with
PREFIX, and a note in the run. In doubt there is none, and the failure is a real
one. So no reason for what does not exist (404, manifest unknown), for a host
name that nobody knows (it can be a wrong one), nor for a 401 or 403: a registry
says that of an image that does not exist too.

The text comes from outside, so a reason has only words of ANSWERS and an address
without any other character than SAFE.

download  what download.sh left when it gave up: it ends its step, so nothing
          else failed.
jobs      the jobs of a matrix. Each leaves DIRECTORY/*/why.json, also a green
          one: {"id", "result", "attempt", "reason"}. The file of a matrix with
          one job is DIRECTORY/why.json: download-artifact makes a directory for
          each artifact only when there are several. The reason of the workflow is
          there when each red job has one.
"""

import argparse
import glob
import json
import os
import re
import sys

PREFIX = "refused download: "
SAFE = re.compile(r"[^A-Za-z0-9._:/-]")
# What a registry, a web server, curl, gh, docker, containerd, Helm and the
# operator say. The first group is the HTTP status.
ANSWERS = (
    (None, r"(?:\bHTTP |unexpected status from (?:GET|HEAD) request to \S+: |returned error: "
           r"|HTTP status: |failed to fetch \S+ : )(429|5\d\d)\b"),
    ("HTTP 429", r"\btoomanyrequests\b"),
    ("API rate limit", r"API rate limit exceeded"),
    ("timeout", r"TLS handshake timeout|i/o timeout|Client\.Timeout exceeded|curl: \(28\)"),
    ("broken connection", r"connection reset by peer|curl: \((?:7|18|35|52|55|56|92)\)"),
)
# Next to one of them it is not the only failure.
OTHER = re.compile(r"\b40[134]\b(?!: API rate limit)|not found|manifest unknown|denied"
                   r"|unauthorized", re.I)
URL = re.compile(r"https?://([^\s\"'?]+)")


def refusal(address, said):
    """"ADDRESS (ANSWER)" when ``said`` is a refused download of ``address``, or None."""
    # An address can have a 404 in it.
    if not address or OTHER.search(said.replace(address, "")):
        return None
    for answer, pattern in ANSWERS:
        found = re.search(pattern, said)
        if found:
            address = SAFE.sub("", re.sub(r"^https?://|[?@].*", "", address))[:100]
            return "%s (%s)" % (address, answer or "HTTP " + found.group(1))
    return None


def of_url(said):
    """The refusal in ``said``, that names the URL itself, or None."""
    url = URL.search(said)
    return refusal(url.group(0).rstrip(":,"), said) if url else None


def of_download(text):
    """The refusal in the file of download.sh: the command, then what it said."""
    command, _, said = text.partition("\n")
    url = URL.search(command)
    if url:
        return refusal(url.group(0), said)
    if command.startswith("gh "):
        return refusal("github.com", said)
    image = re.match(r"docker (?:pull -q|buildx imagetools inspect) (\S+)", command)
    return refusal(image.group(1), said) if image else None


def reason(refusals):
    """The line for the output `reason`: "" when one of ``refusals`` is None."""
    if not refusals or not all(refusals):
        return ""
    found = sorted(set(refusals))
    more = ", and %d more" % (len(found) - 2) if len(found) > 2 else ""
    return PREFIX + ", ".join(found[:2]) + more


def of_jobs(directory, plan, matrix, attempt):
    """The reason of the workflow, from those of its jobs."""
    if plan:
        return plan
    left, jobs = [], sorted(job["id"] for job in matrix)
    for path in glob.glob(os.path.join(directory, "**", "why.json"), recursive=True):
        with open(path, encoding="utf-8") as fh:
            left.append(json.load(fh))
    # The run can have another VM test, with jobs of its own.
    left = [one for one in left if one["id"] in jobs]
    if sorted(one["id"] for one in left) != jobs:
        return ""       # a job that said nothing
    red = [one for one in left if one["result"] != "success"]
    # A new try runs the red jobs again. One that is red from the try before has
    # not said anything in this one.
    if not red or not all(one["result"] == "failure" and one["attempt"] == attempt
                          and one["reason"].startswith(PREFIX) for one in red):
        return ""
    return reason([one["reason"][len(PREFIX):] for one in red])


def tell(why):
    """Prints the reason, and puts it into the output and the summary of the step."""
    if not why:
        print("Not only refused downloads: look for the failure above.")
        return
    print("::error title=Only a refused download::%s. The test says nothing about the "
          "change: start the failed jobs again." % why)
    for name, text in (("GITHUB_OUTPUT", "reason=%s\n" % why),
                       ("GITHUB_STEP_SUMMARY", "Red only for a `%s`. The test says nothing about "
                                               "the change: start the failed jobs again.\n" % why)):
        if os.environ.get(name):
            with open(os.environ[name], "a", encoding="utf-8") as fh:
                fh.write(text)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    sub = parser.add_subparsers(dest="command", required=True)
    cmd = sub.add_parser("download")
    cmd.add_argument("file")
    cmd = sub.add_parser("jobs")
    cmd.add_argument("directory")
    cmd.add_argument("--plan", default="")
    cmd.add_argument("--matrix", default="")
    cmd.add_argument("--attempt", type=int, required=True)
    args = parser.parse_args(argv)
    if args.command == "download":
        try:
            with open(args.file, encoding="utf-8", errors="replace") as fh:
                tell(reason([of_download(fh.read())]))
        except FileNotFoundError:       # another step failed
            tell("")
    else:
        tell(of_jobs(args.directory, args.plan, json.loads(args.matrix or "[]"), args.attempt))
    return 0


if __name__ == "__main__":
    sys.exit(main())
