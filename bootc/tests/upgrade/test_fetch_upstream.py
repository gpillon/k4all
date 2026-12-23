"""fetch-upstream.py: what it makes of the answers of Helm repositories,
GitHub, quay.io and ghcr.io, whose rows here are copied from real ones."""

import hashlib
import importlib.machinery
import importlib.util
import json
import os
import urllib.error

import pytest

from planner import UPGRADE

SCRIPT = os.path.join(UPGRADE, "fetch-upstream.py")
HELM = "helm:https://argoproj.github.io/argo-helm#argo-cd"
INDEX = "https://argoproj.github.io/argo-helm/index.yaml"
RELEASES = "https://api.github.com/repos/kalik1/hangar/releases?per_page=100&page=%d"
TAGS = ("https://quay.io/api/v1/repository/cilium/charts/cilium/tag/"
        "?onlyActiveTags=true&limit=100&page=%d")


def load():
    loader = importlib.machinery.SourceFileLoader("fetch_upstream", SCRIPT)
    spec = importlib.util.spec_from_loader("fetch_upstream", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def fetch(source, answers, wanted=()):
    """What the script writes for ``source``; ``answers`` is the network."""
    def get(url, headers=None):
        answer = answers.get(url, urllib.error.HTTPError(url, 404, "Not Found", {}, None))
        if isinstance(answer, Exception):
            raise answer
        return answer if isinstance(answer, bytes) else json.dumps(answer).encode()
    return load().fetch_all({source: list(wanted)}, get)[source]


def release(tag, date="2026-12-18T16:00:54Z", **extra):
    return dict({"tag_name": tag, "published_at": date, "prerelease": False, "draft": False,
                 "html_url": "https://github.com/kalik1/hangar/releases/tag/" + tag}, **extra)


def test_a_helm_repository_gives_dates_to_the_second_and_the_application_version():
    index = b"""
apiVersion: v1
entries:
  argo-cd:
    - {version: 10.20.12, appVersion: v3.6.6, created: "2026-12-14T13:44:36.123456789Z"}
    - version: 10.19.1
      appVersion: v3.6.3
      created: 2026-11-24T20:20:44.5+01:00
    - {version: 10.18.0}
  argo-events: []
"""
    assert fetch(HELM, {INDEX: index})["versions"] == [
        {"version": "10.20.12", "date": "2026-12-14T13:44:36Z", "appVersion": "v3.6.6"},
        {"version": "10.19.1", "date": "2026-11-24T19:20:44Z", "appVersion": "v3.6.3"},
        {"version": "10.18.0", "date": None, "appVersion": None}]


def test_a_chart_that_is_not_in_the_repository_is_an_error():
    assert "error" in fetch(HELM, {INDEX: b"entries: {}"})


def test_github_releases_without_the_drafts():
    page = [release("v0.4.0", None, draft=True), release("v0.3.1"),
            release("v0.3.0-rc.2", prerelease=True)]
    versions = fetch("github:kalik1/hangar", {RELEASES % 1: page, RELEASES % 2: []})["versions"]
    assert versions[0] == {
        "version": "v0.3.1", "date": "2026-12-18T16:00:54Z", "prerelease": False,
        "url": "https://github.com/kalik1/hangar/releases/tag/v0.3.1"}
    assert [(v["version"], v["prerelease"]) for v in versions[1:]] == [("v0.3.0-rc.2", True)]


@pytest.mark.parametrize("wanted, listed", [
    (["0.3.0"], ["v0.3.1", "v0.3.0"]),                      # found: no other page
    (["0.3.0", "0.2.0"], ["v0.3.1", "v0.3.0", "v0.2.0"]),
])
def test_github_pages_are_read_until_the_pinned_versions_are_there(wanted, listed):
    answers = {RELEASES % 1: [release("v0.3.1"), release("v0.3.0")],
               RELEASES % 2: [release("v0.2.0")], RELEASES % 3: []}
    doc = fetch("github:kalik1/hangar", answers, wanted)
    assert [v["version"] for v in doc["versions"]] == listed


def test_a_page_that_fails_makes_the_source_an_error():
    answers = {RELEASES % 1: [release("v0.3.1")]}
    assert fetch("github:kalik1/hangar", answers, ["0.1.0"]) == {"error": "HTTP 404"}


def test_every_page_of_quay_is_read_and_a_push_date_is_utc():
    # a rebuilt tag is pushed again, so the order says nothing
    answers = {
        TAGS % 1: {"has_additional": True, "tags": [
            {"name": "1.20.5", "last_modified": "Sun, 20 Dec 2026 10:00:00 -0000",
             "manifest_digest": "sha256:05"}]},
        TAGS % 2: {"has_additional": False, "tags": [
            {"name": "1.20.6", "last_modified": "Thu, 17 Dec 2026 11:09:22 -0000",
             "manifest_digest": "sha256:06"}]}}
    assert fetch("oci:quay.io/cilium/charts/cilium", answers, ["1.20.5"])["versions"] == [
        {"version": "1.20.5", "date": "2026-12-20T10:00:00Z", "digest": "sha256:05"},
        {"version": "1.20.6", "date": "2026-12-17T11:09:22Z", "digest": "sha256:06"}]


def test_ghcr_gives_the_build_date_and_the_digest_of_the_pinned_tag_and_newer_ones():
    # ghcr.io tells no push date: the date is the one in the image's config
    api = "https://ghcr.io/v2/gpillon/k4all-headlamp-plugin/"
    index = json.dumps({"manifests": [
        {"digest": "sha256:arm", "platform": {"os": "linux", "architecture": "arm64"}},
        {"digest": "sha256:amd", "platform": {"os": "linux", "architecture": "amd64"}}]}).encode()
    single = json.dumps({"config": {"digest": "sha256:cfg6"}}).encode()
    answers = {
        "https://ghcr.io/token?scope=repository:gpillon/k4all-headlamp-plugin:pull": {"token": "t"},
        api + "tags/list?n=1000": {"tags": ["0.4.0", "0.6.0", "0.6.0-rc.1", "0.5.0"]},
        api + "tags/list?n=1000&last=0.5.0": {"tags": None},
        api + "manifests/0.5.0": index,
        api + "manifests/sha256:amd": {"config": {"digest": "sha256:cfg5"}},
        api + "blobs/sha256:cfg5": {"created": "2026-12-18T10:11:12.123456789Z"},
        api + "manifests/0.6.0": single,
        api + "blobs/sha256:cfg6": {}}
    versions = fetch("oci:ghcr.io/gpillon/k4all-headlamp-plugin", answers, ["0.5.0"])["versions"]
    assert versions == [
        {"version": "0.5.0", "date": "2026-12-18T10:11:12Z",
         "digest": "sha256:" + hashlib.sha256(index).hexdigest()},
        {"version": "0.6.0", "date": None,
         "digest": "sha256:" + hashlib.sha256(single).hexdigest()}]


def test_a_registry_it_cannot_read_is_an_error():
    assert "docker.io" in fetch("oci:docker.io/velero/velero", {})["error"]


def test_one_source_that_fails_does_not_stop_the_others():
    def get(url, headers=None):
        if "hangar" in url:
            raise urllib.error.URLError("timed out")
        return b"[]"
    found = load().fetch_all({"github:kalik1/hangar": [], "github:kalik1/cairn": []}, get)
    assert "error" in found["github:kalik1/hangar"]
    assert found["github:kalik1/cairn"] == {"versions": []}
