# SPDX-License-Identifier: GPL-3.0-or-later
"""The home page of k4all, and the places of the status pages below it: releases/ has them, and
the addresses that they had before lead there."""

import json
import re

import pytest

import planner      # noqa: F401 - finds release_planner
from release_planner import home_html, site
from status_facts import Status, all_green
from test_release_planner_status_page import Parsed, policy_of

NAMES = ("cloister", "hangar", "cellar", "galleria", "cairn")


@pytest.fixture(name="made")
def _made(tmp_path):
    status = Status(tmp_path)
    all_green(status)
    status.make()
    return status


def test_the_home_page_has_the_release_and_needs_nothing_from_elsewhere(made):
    text = (made.path / "page" / "index.html").read_text()
    parsed = Parsed(text)
    assert made.state["latest"]["version"] in parsed.text and "with Kubernetes 1." in parsed.text
    assert parsed.tags.count("h1") == 1 and parsed.tags.count("main") == 1 and len(text) < 150_000
    assert not {name for _, name, _ in parsed.attributes} & {"src", "srcset", "style", "action"}
    assert "@import" not in text and re.findall(r"url\([^)]{0,22}", text) == ["url(data:font/woff2;base64"]
    policy = policy_of(text)
    assert policy["default-src"] == "'none'" and "unsafe" not in str(policy)
    assert parsed.tags.count("script") == 1
    ids = {value for _, name, value in parsed.attributes if name == "id"}
    for link in parsed.links:
        assert link[1:] in ids if link.startswith("#") else link.startswith(("docs/latest/", "https://github.com/")) \
            or link in ("releases/", "./", "data:,"), link
    for name in NAMES:
        assert {"#" + name, "docs/latest/addons/%s/" % name, "https://github.com/kalik1/" + name} <= set(parsed.links)


def test_the_home_page_is_there_when_no_release_is_known(made):
    text = home_html.page({"latest": None, "candidate": None}, {"lang": "en", "months": ()})
    assert "The current release</p>" not in text and "docs/latest/install/" in text


def test_the_old_addresses_lead_to_the_new_ones(made):
    root = made.path / "page"
    names = {path.name for path in (root / "releases").iterdir()}
    assert {"index.html", "releases.html", "components.html", "automation.html", "history.html"} <= names
    for name in names - {"index.html"}:
        text = (root / name).read_text()
        # with the anchor of the address
        assert 'location.replace("releases/%s"+location.search+location.hash)' % name in text
        assert 'content="0; url=releases/%s"' % name in text
    assert re.search(r"red\|orange\|yellow\|upcoming.*\n.*releases/\" \+ location.hash", (root / "index.html").read_text())
    # programs, and the next run, read these where they were
    assert json.loads((root / "status.json").read_text()) and json.loads((root / "history.json").read_text())


def test_the_status_is_there_without_the_home_page(tmp_path, monkeypatch):
    monkeypatch.setattr(home_html, "page", lambda *_: 1 / 0)
    status = Status(tmp_path)
    all_green(status)
    status.make()
    assert 'url=releases/"' in (tmp_path / "page" / "index.html").read_text()
    assert "<h1>Release status</h1>" in (tmp_path / "page" / "releases" / "index.html").read_text()
    assert site.FOLDER == "releases"
