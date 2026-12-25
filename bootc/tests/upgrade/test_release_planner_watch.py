"""release-planner.py watch: the end-of-life check, and how checks add up."""

import json
import os
import shutil

import pytest

from planner import DATA, UPGRADE, run

FIXTURES = os.path.join(DATA, "watch")


@pytest.fixture
def facts(tmp_path):
    """A copy of the fixtures a test may break: the facts directory."""
    path = tmp_path / "facts"
    shutil.copytree(FIXTURES, path)
    return path


def watch(facts, today, *extra):
    """The process, and the verdict it wrote."""
    verdict = facts / "verdict.json"
    proc = run("watch", "--today", today, "--facts", facts,
               "--repo", facts / "repo", "--verdict", verdict, *extra)
    return proc, json.loads(verdict.read_text()) if verdict.exists() else None


def eol_red(verdict):
    """The red reasons about end of life: other checks add their own."""
    return [reason for reason in verdict["red"] if "end of life" in reason]


def set_eol(facts, product, cycle, value):
    path = facts / ("eol-%s.json" % product)
    doc = json.loads(path.read_text())
    for release in doc["result"]["releases"]:
        if release["name"] == cycle:
            release["eolFrom"] = value
    path.write_text(json.dumps(doc))


def test_no_end_of_life_within_four_months_is_not_red(facts):
    proc, verdict = watch(facts, "2027-02-27")
    assert eol_red(verdict) == []
    # the summary still says what was looked at
    assert "Kubernetes 1.36 reaches end of life on 2027-06-28" in proc.stdout
    assert "Fedora 45 reaches end of life on 2027-12-08" in proc.stdout


def test_a_kubernetes_minor_close_to_its_end_of_life_is_red(facts):
    # 2027-02-28 is exactly 4 months before 2027-06-28
    proc, verdict = watch(facts, "2027-02-28")
    assert proc.returncode == 1
    [reason] = eol_red(verdict)
    assert "Kubernetes 1.36" in reason and "2027-06-28" in reason
    assert reason in proc.stdout


def test_a_fedora_major_close_to_its_end_of_life_is_red(facts):
    set_eol(facts, "kubernetes", "1.36", "2029-01-01")
    assert eol_red(watch(facts, "2027-08-07")[1]) == []
    proc, verdict = watch(facts, "2027-08-08")
    assert proc.returncode == 1
    [reason] = eol_red(verdict)
    assert "Fedora 45" in reason and "2027-12-08" in reason


def test_both_can_be_red_and_a_past_date_stays_red(facts):
    _, verdict = watch(facts, "2028-01-10")
    assert len(eol_red(verdict)) == 2


def test_four_months_from_the_end_of_a_long_month(facts):
    # 31 October + 4 months is the last day of February
    set_eol(facts, "kubernetes", "1.36", "2027-02-28")
    assert len(eol_red(watch(facts, "2026-10-31")[1])) == 1
    set_eol(facts, "kubernetes", "1.36", "2027-03-01")
    assert eol_red(watch(facts, "2026-10-31")[1]) == []


@pytest.mark.parametrize("broken", [
    None,                                               # the fetch failed: no file
    "", "<html>502 Bad Gateway</html>", "[]", '{"result": null}',
    '{"result": {"releases": [{"name": "1.37", "eolFrom": "2027-10-28"}]}}',
    '{"result": {"releases": [{"name": "1.36"}]}}',
    '{"result": {"releases": [{"name": "1.36", "eolFrom": null}]}}',
    '{"result": {"releases": [{"name": "1.36", "eolFrom": "soon"}]}}',
])
def test_a_date_that_cannot_be_read_is_red_never_green(facts, broken):
    path = facts / "eol-kubernetes.json"
    if broken is None:
        path.unlink()
    else:
        path.write_text(broken)
    proc, verdict = watch(facts, "2026-12-22")
    assert proc.returncode == 1
    [reason] = eol_red(verdict)
    assert reason.startswith("could not check") and "Kubernetes 1.36" in reason
    # the other product is still checked
    assert "Fedora 45 reaches end of life on 2027-12-08" in proc.stdout


def test_a_pin_that_cannot_be_read_is_red(facts):
    (facts / "repo" / "bootc" / "Containerfile").write_text("ARG FEDORA_MAJOR=45\n")
    proc, verdict = watch(facts, "2026-12-22")
    assert proc.returncode == 1
    [reason] = eol_red(verdict)
    assert reason.startswith("could not check") and "KUBERNETES_VERSION" in reason


def test_an_empty_facts_directory_is_red(tmp_path):
    proc = run("watch", "--today", "2026-12-22", "--facts", tmp_path)
    assert proc.returncode == 1
    # by default it reads the pins of the image's Containerfile
    assert proc.stdout.count("could not check the end of life") == 2


def test_the_verdict_names_the_track(facts):
    assert watch(facts, "2026-12-22")[1]["track"] == "watch"


def load_watch():
    import sys
    from planner import UPGRADE
    if UPGRADE not in sys.path:
        sys.path.insert(0, UPGRADE)
    from release_planner.commands import watch as command
    return command


def test_a_check_that_crashes_is_red_and_the_others_still_report():
    command = load_watch()

    class Broken:
        TITLE = "Broken check"

        @staticmethod
        def check(facts):
            raise KeyError("boom")

    class Fine:
        TITLE = "Fine check"

        @staticmethod
        def check(facts):
            return ["it found something"], ["and looked at this"]

    sections = command.run_checks([Broken, Fine], None)
    assert [title for title, _, _ in sections] == ["Broken check", "Fine check"]
    assert "could not check" in sections[0][1][0] and "boom" in sections[0][1][0]
    assert sections[1][1:] == (["it found something"], ["and looked at this"])


def test_every_reason_is_one_line_wherever_it_comes_from(tmp_path, monkeypatch, capsys):
    # an upstream text or a file name can have a line break; in an annotation,
    # or in a list, the rest would be lost or pass for a line of its own
    monkeypatch.syspath_prepend(UPGRADE)
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    from release_planner import error, verdict, warning
    path = tmp_path / "verdict.json"
    sections = [("T", ["one\n::error::two"], ["three\n\n four"])]
    verdict.write(path, "watch", sections)
    doc = json.loads(path.read_text())
    assert doc["red"] == doc["sections"][0]["red"] == ["one ::error::two"]
    assert doc["sections"][0]["lines"] == ["three four"]
    assert "- **RED** one ::error::two\n- three four\n" in verdict.markdown(sections)
    path.write_text(json.dumps({"track": "watch", "red": ["one\ntwo"], "person": ["three\nfour"]}))
    assert verdict.read(path, "watch") == (["one two"], ["three four"])
    # the runner takes this for a command wherever it is in a line of the log
    assert "x ## [error]y" in verdict.markdown([("T", [], ["x ##[error]y"])])
    verdict.write(path, "watch", [("T", [], [])], ["a\nb"])
    assert verdict.read(path, "watch") == ([], ["a b"])
    error("one\ntwo")
    warning("T", "one\ntwo")
    assert capsys.readouterr().err == "::error::one two\n::warning title=T::one two\n"
