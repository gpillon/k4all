"""What unpacks an artifact in the workflows, and in which version.

A job with a token that writes unpacks what another job made, and that one can have
run other people's code: `bump` of the cluster track renders upstream's charts.
actions/download-artifact up to v6.0.0 takes `../` away only at the start of a name.
So a file `x/../../../k4all/k4all/bootc/upgrade/bot-pull-request.sh` replaced main's
script, and the next step ran it with the token of the release bot.

UNPACKERS has the commits that were tried with such archives. Nothing here has the
network, so a new version is tried by hand before it goes in:

  1. its commit is the one of its tag: git ls-remote --tags
     https://github.com/actions/download-artifact
  2. run its dist/index.js, with node, for an archive with these names: `../../x`,
     `x/../../../y`, the same name in the Unicode path field (0x7075), an absolute one;
     a link and a file behind it; and an answer that is no archive but a file with
     `../../x` in its Content-Disposition. Outside of `path` nothing may be new.

It sees only actions with "artifact" in their name. It does not see `gh run download`
(promote-facts.sh; gh leaves out a file that leads out), `unzip`, `tar`, another action
that unpacks, or a workflow of another repository: read those by hand.
"""

import glob
import os
import re

import pytest
import yaml

from conftest import REPO
from test_lab_workflow import WORKFLOWS

DOWNLOAD = "actions/download-artifact"
UNPACKERS = {"9000827ccba6bdab643e8b6fd33ac0654aef8333": "v8.0.2"}      # tried on 2026-12-26
# They only make an artifact. Its sub-action actions/upload-artifact/merge unpacks too.
MAKERS = {"actions/upload-artifact", "actions/upload-pages-artifact"}
USES = re.compile(r"""^[ \t]*(?:-[ \t]+)?["']?uses["']?[ \t]*:[ \t]*(.*?)[ \t]*$""", re.M)


def wrong_unpackers(texts):
    """[(workflow, what it uses)] of each action that unpacks an artifact and is not one
    of UNPACKERS, with its version beside it."""
    wrong = []
    for name, text in texts.items():
        steps = [step for job in yaml.safe_load(text)["jobs"].values() for step in job.get("steps", ())]
        lines = USES.findall(text)
        for used in [step["uses"] for step in steps if "uses" in step]:
            action, _, commit = used.partition("@")
            if "artifact" not in action.lower() or action in MAKERS:
                continue
            said = "%s  # %s" % (used, UNPACKERS.get(commit))
            if action != DOWNLOAD or commit not in UNPACKERS or said not in lines:
                wrong.append((name, used))
    return wrong


def test_what_unpacks_an_artifact_was_tried_with_an_archive_that_leads_out():
    assert wrong_unpackers(WORKFLOWS) == []
    assert sum(text.count(DOWNLOAD + "@") for text in WORKFLOWS.values()) >= 14
    # no action of our own, which this test would not see
    assert not glob.glob(os.path.join(REPO, ".github", "**", "action.y*ml"), recursive=True)


GOOD = next(iter(UNPACKERS))


@pytest.mark.parametrize("uses", [
    DOWNLOAD + "@v8", DOWNLOAD + "@v8.0.2", DOWNLOAD + "@main", DOWNLOAD,
    DOWNLOAD + "@d3f86a106a0bac45b974a628896c90dbdf5c8093  # v4.3.0",
    DOWNLOAD + "@634f93cb2916e3fdff6788551b99b062d0335ce0  # v5.0.0",
    DOWNLOAD + "@018cc2cf5baa6db3ef3c5f8a56943fffe632ef53  # v6.0.0",
    DOWNLOAD + "@" + GOOD, DOWNLOAD + "@" + GOOD + "  # v4.3.0", DOWNLOAD + "@" + GOOD[:12],
    "actions/upload-artifact/merge@v4", "dawidd6/action-download-artifact@" + GOOD + "  # v8.0.2",
])
def test_another_one_is_found(uses):
    text = "jobs:\n  x:\n    steps:\n      - uses: actions/upload-artifact@v4\n      - uses: %s\n" % uses
    assert wrong_unpackers({"new.yaml": text}) == [("new.yaml", uses.partition("  #")[0])]


def test_the_right_one_is_not():
    for step in ("- uses: %s@%s  # v8.0.2", "- name: x\n        uses: %s@%s  # v8.0.2"):
        text = "jobs:\n  x:\n    steps:\n      %s\n" % (step % (DOWNLOAD, GOOD))
        assert wrong_unpackers({"new.yaml": text}) == []


def test_a_job_that_may_write_unpacks_outside_of_its_checkout():
    """A second barrier: no file of another job beside the scripts that run with the
    token. Not in the two release jobs of build.yaml, `isos` and `assets`: a dozen steps
    of each name these folders."""
    seen = []
    for name, text in WORKFLOWS.items():
        doc = yaml.safe_load(text)
        for job_name, job in doc["jobs"].items():
            rights = job.get("permissions", doc.get("permissions"))
            writes = "write" in str(rights) or rights is None or "environment" in job
            if not writes or name == "build.yaml":
                continue
            for step in job.get("steps", ()):
                if DOWNLOAD in step.get("uses", ""):
                    seen.append((name, job_name))
                    assert step["with"]["path"].startswith("${{ runner.temp }}/"), seen[-1]
    assert {("cluster-track.yaml", "pull-request"), ("cluster-track.yaml", "report"),
            ("history.yaml", "write"), ("promotion.yaml", "report")} <= set(seen)


# Sorted: each part of the CI job must see the same tests in the same order (parts.py).
READ = [(name, job_name, position) for name, text in sorted(WORKFLOWS.items())
        for job_name, job in yaml.safe_load(text)["jobs"].items()
        for position, step in enumerate(job.get("steps", ())) if DOWNLOAD in step.get("uses", "")]


@pytest.mark.parametrize("name, job, position", READ)
def test_a_later_step_reads_the_folder_where_it_unpacked(name, job, position):
    """Two lines of a workflow that have to name the same folder. With another one a run
    can say nothing: a refused download would count as a real failure."""
    steps = yaml.safe_load(WORKFLOWS[name])["jobs"][job]["steps"]
    def in_a_shell(text):
        return text.replace("${{ runner.temp }}", "$RUNNER_TEMP").replace("${{ env.VM_DIR }}", "$VM_DIR")

    folder = in_a_shell(steps[position]["with"]["path"])
    reads = re.compile(r"(?<![\w/.-])%s(?![\w.-])" % re.escape(folder))
    assert any(reads.search(in_a_shell(str(text))) for step in steps[position + 1:]
               for text in [step.get("run", ""), *step.get("env", {}).values()]), folder


def test_the_report_of_the_lab_takes_what_the_lab_left():
    """By a pattern each artifact has a folder of its own name: `lab-NAME`."""
    doc = yaml.safe_load(WORKFLOWS["lab.yaml"])
    pattern, = [step["with"]["pattern"] for step in doc["jobs"]["report"]["steps"]
                if DOWNLOAD in step.get("uses", "")]
    assert pattern == "lab-*"
    assert "name: lab-${{ matrix.hop.name }}\n" in WORKFLOWS["lab.yaml"]
    assert '--result "result/lab-$name/result.json"' in WORKFLOWS["lab.yaml"]
