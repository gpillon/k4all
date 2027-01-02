#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""The upstream versions of the pinned components, for `release-planner.py bump`.

    release-planner.py bump-sources | fetch-upstream.py > upstream.json
    fetch-upstream.py --url URL       prints the file at URL, for chart-facts.sh

The network side of bump detection: it applies no rule. It writes
{"fetchedAt": DATE, "sources": {SOURCE: ENTRY}}, where ENTRY is
{"error": TEXT}, or {"versions": [...]} with every version it found:

    version     as the source writes it (a tag, a chart version)
    date        UTC, to the second; null when the source gives none
    appVersion  Helm repositories: the version of the application
    prerelease  GitHub
    url         GitHub and PyPI: the page of the release
    digest      registries: what the tag points to

Sources: helm:REPOSITORY_URL#CHART, github:OWNER/REPO (releases, no drafts;
GH_TOKEN is used when set), oci:quay.io/REPOSITORY (the date is the last
push of the tag) and oci:ghcr.io/REPOSITORY (it tells no push date: the date
is the one its publisher wrote in the image; only for the tags from the
oldest version asked for up, as each one takes a few requests), pypi:PACKAGE
(without the versions that were withdrawn). A rate limit
is waited out (github_api.py). A source that fails becomes an error in the
file: the planner reports it as "could not check". Exit 1 only without any
file.
"""

import datetime
import email.utils
import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

import github_api

ATTEMPTS = 3
GITHUB_API = "https://api.github.com"
VERSION_TAG = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$")
MANIFEST_TYPES = ", ".join((
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
    "application/vnd.oci.image.manifest.v1+json",
    "application/vnd.docker.distribution.manifest.v2+json"))


class SameServerRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect keeps the token on the same server and nowhere else. GitHub
    redirects a repository that was renamed: without the token that request
    counts against the 60 an hour of the runner's address, which it shares."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new and urllib.parse.urlsplit(new.full_url)[:2] == \
                urllib.parse.urlsplit(req.full_url)[:2]:
            for name, value in req.unredirected_hdrs.items():
                new.add_unredirected_header(name, value)
        return new


OPENER = urllib.request.build_opener(SameServerRedirect)


def rate_limit(exc):
    """The seconds to wait when the HTTPError is a rate limit, or None."""
    headers = {name.lower(): value for name, value in exc.headers.items()}
    body = exc.read(10000).decode("utf-8", "replace") if exc.code == 403 else ""
    return github_api.limit_wait(exc.code, headers, body)


def get(url, headers=None):
    headers = dict(headers or {})
    token = os.environ.get("GH_TOKEN")
    if token and url.startswith(GITHUB_API + "/"):
        headers["Authorization"] = "Bearer " + token
    request = urllib.request.Request(url, headers={"User-Agent": "k4all-release-watch"})
    for name, value in headers.items():
        # unredirected: a token never follows a redirect to another host
        request.add_unredirected_header(name, value)
    failures = 0
    while True:
        try:
            with OPENER.open(request, timeout=60) as answer:
                return answer.read()
        except OSError as exc:      # HTTPError and URLError are OSErrors
            answered = isinstance(exc, urllib.error.HTTPError)
            seconds = rate_limit(exc) if answered else None
            if seconds is not None:
                github_api.patience.wait(seconds)       # RateLimited when it is too long
                continue
            failures += 1
            if (answered and exc.code < 500) or failures == ATTEMPTS:
                raise
            time.sleep(5 * failures)


def utc(date):
    """A date for the file. Without a time zone it is UTC."""
    if date.tzinfo is None:
        date = date.replace(tzinfo=datetime.timezone.utc)
    return date.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def rfc3339(value):
    """A date of a Helm index or an image config, often with nanoseconds."""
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
    return [{"version": row["version"], "date": rfc3339(row.get("created")),
             "appVersion": row.get("appVersion")} for row in index["entries"][chart]]


def without_v(tag):
    """argo-cd-v1.2.3 and v1.2.3 without the v."""
    return re.sub(r"(^|-)v(?=\d)", r"\1", tag)


def github(repo, wanted, get):
    """Newest first, so it stops at the page that has the last wanted one."""
    versions, missing, page = [], set(wanted), 1
    while True:
        rows = json.loads(get(GITHUB_API + "/repos/%s/releases?per_page=100&page=%d"
                              % (repo, page)))
        versions += [{"version": row["tag_name"], "date": row["published_at"],
                      "prerelease": row["prerelease"], "url": row["html_url"]}
                     for row in rows if not row["draft"]]
        missing -= {without_v(row["tag_name"]) for row in rows}
        if not rows or (wanted and not missing):
            return versions
        page += 1


def quay(path, wanted, get):
    versions, page, more = [], 1, True
    while more:
        doc = json.loads(get("https://quay.io/api/v1/repository/%s/tag/"
                             "?onlyActiveTags=true&limit=100&page=%d" % (path, page)))
        versions += [{"version": row["name"],
                      "date": utc(email.utils.parsedate_to_datetime(row["last_modified"])),
                      "digest": row["manifest_digest"]}
                     for row in doc["tags"]]
        page, more = page + 1, doc.get("has_additional")
    return versions


def version_key(tag):
    match = VERSION_TAG.match(tag)
    return tuple(int(part) for part in match.groups()) if match else None


def ghcr(path, wanted, get):
    api = "https://ghcr.io/v2/%s/" % path
    token = json.loads(get("https://ghcr.io/token?scope=repository:%s:pull" % path))["token"]
    headers = {"Authorization": "Bearer " + token, "Accept": MANIFEST_TYPES}

    def read(what):
        return get(api + what, headers)

    tags, page = [], json.loads(read("tags/list?n=1000"))["tags"]
    while page:
        tags += page
        page = json.loads(read("tags/list?n=1000&last=" + page[-1]))["tags"]
    oldest = min(filter(None, map(version_key, wanted)), default=(0, 0, 0))
    versions = []
    for tag in sorted((tag for tag in tags if (version_key(tag) or ()) >= oldest),
                      key=version_key):
        body = read("manifests/" + tag)
        manifest = json.loads(body)
        if "manifests" in manifest:
            [child] = [row["digest"] for row in manifest["manifests"]
                       if row.get("platform") == {"os": "linux", "architecture": "amd64"}]
            manifest = json.loads(read("manifests/" + child))
        config = json.loads(read("blobs/" + manifest["config"]["digest"]))
        versions.append({"version": tag, "date": rfc3339(config.get("created")),
                         "digest": "sha256:" + hashlib.sha256(body).hexdigest()})
    return versions


REGISTRIES = {"quay.io": quay, "ghcr.io": ghcr}


def oci(repo, wanted, get):
    host, _, path = repo.partition("/")
    if host not in REGISTRIES:
        raise ValueError("no way to read the dates of %s yet" % host)
    return REGISTRIES[host](path, wanted, get)


def pypi(package, wanted, get):
    releases = json.loads(get("https://pypi.org/pypi/%s/json" % package))["releases"]
    return [{"version": version, "date": rfc3339(files[0]["upload_time_iso_8601"]),
             "url": "https://pypi.org/project/%s/%s/" % (package, version)}
            for version, files in releases.items() if files and not files[0]["yanked"]]


KINDS = {"helm": helm, "github": github, "oci": oci, "pypi": pypi}


def reason(exc):
    """One short line, the same each time the same thing fails."""
    if isinstance(exc, urllib.error.HTTPError):
        return "HTTP %d" % exc.code
    if isinstance(exc, github_api.RateLimited):
        return str(exc)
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


def print_file(url):
    try:
        body = get(url)
    except (OSError, ValueError, github_api.ApiError) as exc:
        print("%s: %s" % (url, reason(exc)), file=sys.stderr)
        return 1
    sys.stdout.buffer.write(body)
    return 0


def main():
    if sys.argv[1:2] == ["--url"]:
        return print_file(*sys.argv[2:])
    sources = json.load(sys.stdin)["sources"]
    json.dump({"fetchedAt": utc(datetime.datetime.now(datetime.timezone.utc)),
               "sources": fetch_all(sources, get)}, sys.stdout, indent=1)
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
