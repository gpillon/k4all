#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""The upstream versions of the pinned components, for `release-planner.py bump`.

    release-planner.py bump-sources | fetch-upstream.py > upstream.json

The network side of bump detection: it applies no rule. It writes
{"fetchedAt": DATE, "sources": {SOURCE: ENTRY}}, where ENTRY is
{"error": TEXT}, or {"versions": [...]} with every version it found:

    version     as the source writes it (a tag, a chart version)
    date        UTC, to the second; null when the source gives none
    appVersion  Helm repositories: the version of the application
    prerelease  GitHub
    url         GitHub: the page of the release

Sources: helm:REPOSITORY_URL#CHART, oci:quay.io/REPOSITORY (the date is the
last push of the tag) and github:OWNER/REPO (releases, no drafts; GH_TOKEN
is used when set). A source that fails becomes an error in the file: the
planner reports it as "could not check". Exit 1 only without any file.
"""

import datetime
import email.utils
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

ATTEMPTS = 3


def get(url):
    request = urllib.request.Request(url, headers={"User-Agent": "k4all-release-watch"})
    token = os.environ.get("GH_TOKEN")
    if token and url.startswith("https://api.github.com/"):
        # unredirected: the token never follows a redirect to another host
        request.add_unredirected_header("Authorization", "Bearer " + token)
    for attempt in range(1, ATTEMPTS + 1):
        try:
            with urllib.request.urlopen(request, timeout=60) as answer:
                return answer.read()
        except OSError as exc:      # HTTPError and URLError are OSErrors
            lasting = isinstance(exc, urllib.error.HTTPError) and exc.code < 500
            if lasting or attempt == ATTEMPTS:
                raise
            time.sleep(5 * attempt)


def utc(date):
    """A date for the file. Without a time zone it is UTC."""
    if date.tzinfo is None:
        date = date.replace(tzinfo=datetime.timezone.utc)
    return date.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def helm_date(value):
    """The `created` of a Helm index: RFC 3339, often with nanoseconds."""
    if isinstance(value, datetime.datetime):
        return utc(value)
    text = re.sub(r"\.\d+", "", str(value or "")).replace("Z", "+00:00")
    try:
        return utc(datetime.datetime.fromisoformat(text))
    except ValueError:
        return None


def helm(ref, wanted, get):
    import yaml
    url, _, chart = ref.partition("#")
    index = yaml.load(get(url.rstrip("/") + "/index.yaml"),
                      Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader))
    return [{"version": row["version"], "date": helm_date(row.get("created")),
             "appVersion": row.get("appVersion")} for row in index["entries"][chart]]


def without_v(tag):
    """argo-cd-v1.2.3 and v1.2.3 without the v."""
    return re.sub(r"(^|-)v(?=\d)", r"\1", tag)


def github(repo, wanted, get):
    """Newest first, so it stops at the page that has the last wanted one."""
    versions, missing, page = [], set(wanted), 1
    while True:
        rows = json.loads(get("https://api.github.com/repos/%s/releases?per_page=100&page=%d"
                              % (repo, page)))
        versions += [{"version": row["tag_name"], "date": row["published_at"],
                      "prerelease": row["prerelease"], "url": row["html_url"]}
                     for row in rows if not row["draft"]]
        missing -= {without_v(row["tag_name"]) for row in rows}
        if not rows or (wanted and not missing):
            return versions
        page += 1


def oci(repo, wanted, get):
    host, _, path = repo.partition("/")
    if host != "quay.io":
        raise ValueError("no way to read the dates of %s yet" % host)
    versions, page, more = [], 1, True
    while more:
        doc = json.loads(get("https://quay.io/api/v1/repository/%s/tag/"
                             "?onlyActiveTags=true&limit=100&page=%d" % (path, page)))
        versions += [{"version": row["name"],
                      "date": utc(email.utils.parsedate_to_datetime(row["last_modified"]))}
                     for row in doc["tags"]]
        page, more = page + 1, doc.get("has_additional")
    return versions


KINDS = {"helm": helm, "github": github, "oci": oci}


def reason(exc):
    """One short line, the same each time the same thing fails."""
    if isinstance(exc, urllib.error.HTTPError):
        return "HTTP %d" % exc.code
    if isinstance(exc, OSError):
        return "no answer from the server"
    return "%s: %s" % (type(exc).__name__, " ".join(str(exc).split())[:200])


def fetch_all(sources, get):
    """{source: entry} of ``sources``, {source: [versions it must list]}."""
    found = {}
    for source, wanted in sources.items():
        kind, _, ref = source.partition(":")
        try:
            found[source] = {"versions": KINDS[kind](ref, wanted, get)}
        except Exception as exc:    # one broken source must not hide the others
            found[source] = {"error": reason(exc)}
            print("%s: %s" % (source, exc), file=sys.stderr)
    return found


def main():
    sources = json.load(sys.stdin)["sources"]
    json.dump({"fetchedAt": utc(datetime.datetime.now(datetime.timezone.utc)),
               "sources": fetch_all(sources, get)}, sys.stdout, indent=1)
    print()


if __name__ == "__main__":
    sys.exit(main())
