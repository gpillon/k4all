"""The sync node: the one node that syncs a cluster patch (k4all#300, "The
sync node").

data/sync-node.json is shared by copy with the k4all-operator, whose
syncNode must give the same answers: the rule is one, on both sides. In
managed mode the operator chooses and the tool takes its request on any
control plane; the timer and `run` use this function.
"""

import json
import os

import pytest

from conftest import ku

DATA = os.path.join(os.path.dirname(__file__), "data", "sync-node.json")

with open(DATA, encoding="utf-8") as fh:
    CASES = json.load(fh)["cases"]


def node_object(spec):
    """The Node a row of the fixture describes."""
    meta = {"name": spec["name"], "annotations": {}, "labels": {}}
    if spec.get("nodeType"):
        meta["annotations"][ku.ANNOTATION_NODE_TYPE] = spec["nodeType"]
    if spec.get("controlPlaneLabel"):
        meta["labels"][ku.LABEL_CONTROL_PLANE] = ""
    if spec.get("deleting"):
        meta["deletionTimestamp"] = "2026-12-24T10:00:00Z"
    return {"metadata": meta, "status": {"conditions": [
        {"type": "Ready", "status": "True" if spec["ready"] else "False"}]}}


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_the_sync_node_of_the_shared_fixture(case):
    name, why = ku.sync_node([node_object(n) for n in case["nodes"]])
    assert name == case["syncNode"]
    # no sync node is a wait with its reason, never silence
    assert (why is None) == (name is not None)
    assert name is not None or why


def test_the_fixture_has_the_rows_both_sides_agreed_on():
    names = " | ".join(c["name"] for c in CASES)
    for row in ("one bootstrap Node, Ready", "is not Ready: it is not passed by",
                "no bootstrap Node", "no candidate is Ready",
                "two Nodes annotated bootstrap", "the label decides",
                "being deleted"):
        assert row in names


def test_the_order_of_the_node_list_does_not_matter():
    for case in CASES:
        nodes = [node_object(n) for n in case["nodes"]]
        assert ku.sync_node(nodes)[0] == ku.sync_node(nodes[::-1])[0]


def test_why_there_is_no_sync_node_names_the_nodes():
    nodes = [node_object({"name": "boot", "nodeType": "bootstrap", "ready": False}),
             node_object({"name": "cp-1", "nodeType": "control", "ready": True})]
    assert ku.sync_node(nodes) == (None, "no bootstrap node is Ready (boot)")
    assert ku.sync_node([]) == (None, "no Node of the cluster is a control plane")
    assert ku.sync_node(None)[0] is None
