#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Reads GitHub's API for the fetch scripts, and waits out a rate limit.

    github_api.py PATH          prints the answer of `gh api PATH`

A rate limit says nothing about the source: the script waits for the reset
that the server names, or one minute, and asks again. All the scripts of a job
together wait MAX_WAIT seconds at most (the sum is kept in $RUNNER_TEMP); a
reset that is further away is not waited for. Then it fails, says "rate
limit", and leaves that in the file $RATE_LIMIT_NOTE, when set: for the fact
FILE the planner looks at FILE.rate-limit (release_planner/facts.py).

fetch-upstream.py uses the same rules for every server it reads.
"""

import math
import os
import re
import subprocess
import sys
import time

ATTEMPTS = 3
MAX_WAIT = 300
NO_RESET_NAMED = 60     # what GitHub asks for when it names no time


class ApiError(Exception):
    """No answer that can be used."""


class RateLimited(ApiError):
    def __init__(self):
        super().__init__("the rate limit of the server, not a broken source: it did not reset "
                         "within %d minutes" % (MAX_WAIT // 60))


def limit_wait(status, headers, body=""):
    """The seconds until a rate limit is over, or None when the answer is no
    rate limit. headers: a mapping whose names are lower case."""
    if status not in (403, 429):
        return None
    after, reset = headers.get("retry-after", ""), headers.get("x-ratelimit-reset", "")
    if after.isdigit():
        return int(after)
    if headers.get("x-ratelimit-remaining") == "0" and reset.isdigit():
        return max(0, math.ceil(int(reset) - time.time())) + 1
    if status == 429 or "rate limit" in body.lower():
        return NO_RESET_NAMED
    return None


class Patience:
    """The waiting that a job has left."""

    def __init__(self):
        self.waited = 0

    def _ledger(self):
        folder = os.environ.get("RUNNER_TEMP")
        return os.path.join(folder, "rate-limit-waited") if folder else None

    def wait(self, seconds):
        """Sleeps, or raises RateLimited when that is too long."""
        ledger, waited = self._ledger(), self.waited
        if ledger and os.path.exists(ledger):
            with open(ledger, encoding="utf-8") as fh:
                waited = int(fh.read())
        if waited + seconds > MAX_WAIT:
            raise RateLimited()
        self.waited = waited + seconds
        if ledger:
            with open(ledger, "w", encoding="utf-8") as fh:
                fh.write(str(self.waited))
        print("rate limit: waiting %d s for the reset" % seconds, file=sys.stderr)
        time.sleep(seconds)


patience = Patience()


def _answer(path):
    """(status, headers, body) of `gh api`; status 0 without an answer."""
    text = subprocess.run(("gh", "api", "--include", path), stdout=subprocess.PIPE,
                          check=False).stdout.decode("utf-8")
    head, _, body = text.replace("\r\n", "\n").partition("\n\n")
    first, *rows = head.split("\n")
    status = re.match(r"HTTP/\S+ (\d{3})\b", first)
    headers = {name.lower(): value.strip() for name, _, value in
               (row.partition(":") for row in rows)}
    return int(status.group(1)) if status else 0, headers, body


def gh_api(path, patience=None):
    """The body of the answer. ApiError; RateLimited after the last wait."""
    patience, failures = patience or globals()["patience"], 0
    while True:
        status, headers, body = _answer(path)
        if 200 <= status < 300:
            return body
        seconds = limit_wait(status, headers, body)
        if seconds is not None:
            patience.wait(seconds)
            continue
        failures += 1
        if 0 < status < 500 or failures == ATTEMPTS:
            raise ApiError("%s: %s" % (path, "HTTP %d" % status if status else "no answer"))
        time.sleep(5 * failures)


def leave_note(exc):
    """Tells the planner why the fact is missing."""
    note = os.environ.get("RATE_LIMIT_NOTE")
    if note and isinstance(exc, RateLimited):
        with open(note, "w", encoding="utf-8") as fh:
            fh.write("%s\n" % exc)


def main():
    if len(sys.argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    try:
        body = gh_api(sys.argv[1])
    except ApiError as exc:
        leave_note(exc)
        print("%s: %s" % (sys.argv[1], exc), file=sys.stderr)
        return 1
    sys.stdout.write(body)
    return 0


if __name__ == "__main__":
    sys.exit(main())
