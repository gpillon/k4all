"""The history and the status page run after other workflows (`workflow_run`): which runs count,
and that one that has nothing to do does not push out one that has."""

import pytest
import yaml

from test_lab_workflow import WORKFLOWS
from test_workflow_rights import Context, value

DOCS = {name: yaml.safe_load(text) for name, text in WORKFLOWS.items()}
READERS = {"history.yaml": "events", "status-page.yaml": "page"}    # and its first job
MAIN = "refs/heads/main"
ENDS = ["success", "failure", "cancelled", "timed_out", "startup_failure"]
READER = pytest.mark.parametrize("file", READERS)


def after(conclusion, number=1, ref=MAIN):
    """What GitHub says to a run that the end of another one started. None: the clock did."""
    event = {} if conclusion is None else {"workflow_run": {"conclusion": conclusion}}
    return {"github": Context(ref=ref, run_id=number, event=event)}


def works(file, contexts):
    """Whether the run does anything."""
    return value(DOCS[file]["jobs"][READERS[file]]["if"], contexts)


def group(file, contexts):
    return value(DOCS[file]["concurrency"]["group"], contexts)


@READER
@pytest.mark.parametrize("conclusion", [*ENDS, None])
def test_each_run_that_did_something_counts(file, conclusion):
    assert works(file, after(conclusion)) is True
    assert group(file, after(conclusion)) == "%s-%s" % (file.removesuffix(".yaml"), MAIN)


@READER
def test_a_skipped_run_starts_no_job(file):
    # one for each push to main: "Lab test of the candidate" is skipped when no tag was built
    assert works(file, after("skipped")) is False
    # the other jobs need the first one, and what it hands on
    for name, job in DOCS[file]["jobs"].items():
        if name != READERS[file]:
            assert READERS[file] in job["needs"] and "always()" not in job["if"]
            assert "needs.%s." % READERS[file] in job["if"]


class Group:
    """GitHub's rule: one run of a group works, one waits, and the next one throws that out."""

    def __init__(self):
        self.works, self.waits, self.out = {}, {}, []

    def start(self, name, number):
        if name not in self.works:
            self.works[name] = number
        else:
            self.out += [self.waits[name]] if name in self.waits else []
            self.waits[name] = number


@READER
def test_a_run_that_does_nothing_throws_out_none_that_waits(file):
    # a build of main ends while a page is made: the page of that build waits, and a second
    # later the skipped lab test of the candidate ends
    groups = Group()
    for number, conclusion in enumerate(("success", "failure", "skipped", "skipped", "skipped"), 1):
        contexts = after(conclusion, number)
        groups.start(group(file, contexts), number)
    assert groups.out == [] and list(groups.waits.values()) == [2]
    # of two that have something to do the newer one is enough: it reads all again
    groups.start(group(file, after("success", 6)), 6)
    assert groups.out == [2] and list(groups.waits.values()) == [6]
    # another branch is a dry run
    assert group(file, after("success", ref="refs/heads/x")) != group(file, after("success"))


def test_no_chain_is_longer_than_github_allows():
    """Three levels of workflow_run after the first workflow. A fourth one does not start."""
    names = {doc["name"]: file for file, doc in DOCS.items()}

    def level(file, seen=()):
        assert file not in seen, "a circle: %s" % (seen,)
        on = DOCS[file].get(True, DOCS[file].get("on"))
        run = on.get("workflow_run") if isinstance(on, dict) else None
        return 1 + max(level(names[name], (*seen, file)) for name in run["workflows"]
                       if name in names) if run else 0
    levels = {file: level(file) for file in DOCS}
    assert max(levels.values()) == levels["status-page.yaml"] == 3
    assert levels["history.yaml"] == 2 and levels["lab-candidate.yaml"] == 1
