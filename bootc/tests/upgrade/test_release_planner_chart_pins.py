"""release-planner.py chart-pins: what a changed chart pin has to pass."""

import json
import os
import shutil

import pytest
import yaml

from conftest import REPO
from planner import DATA, run

FIXTURES = os.path.join(DATA, "chart-pins")
CRD = "widgets.example.com"
OLD = "widgets-old-1.4.0"
NEW = "widgets-new-1.4.1"


@pytest.fixture
def case(tmp_path):
    """A copy of the fixtures a test may break: two manifests, and the facts
    of the charts they pin."""
    path = tmp_path / "case"
    shutil.copytree(FIXTURES, path)
    return path


def edit_manifest(case, name, change):
    path = case / name
    doc = yaml.safe_load(path.read_text())
    change(doc["spec"]["components"])
    path.write_text(yaml.safe_dump(doc))


def edit_crd(case, change, render=NEW, name=CRD):
    path = case / "facts" / render / "manifests.yaml"
    docs = list(yaml.load_all(path.read_text(), Loader=yaml.BaseLoader))
    [crd] = [doc for doc in docs if doc["metadata"]["name"] == name]
    change(crd["spec"])
    path.write_text(yaml.safe_dump_all(docs).replace("'true'", "true").replace("'false'", "false"))


def plan(case):
    proc = run("chart-pins", "plan", "--old", case / "old.yaml", "--new", case / "new.yaml")
    if proc.returncode == 0:
        (case / "plan.json").write_text(proc.stdout)
    return proc


def check(case):
    # without the library the tests of the check skip, but never in CI
    if os.environ.get("CI") != "true":
        pytest.importorskip("referencing")
    proc = plan(case)
    assert proc.returncode == 0, proc.stderr
    return run("chart-pins", "check", "--plan", case / "plan.json", "--facts", case / "facts")


def red(proc):
    """The red reasons in the summary."""
    assert proc.stderr == "" or "error" in proc.stderr
    assert "Traceback" not in proc.stderr
    reasons = [line for line in proc.stdout.splitlines() if line.startswith("- **RED**")]
    assert proc.returncode == (1 if reasons else 0), proc.stdout + proc.stderr
    return reasons


# --- plan: which charts to fetch ---------------------------------------


def test_plan_names_both_sides_of_each_changed_pin(case):
    doc = json.loads(plan(case).stdout)
    assert [(each["component"], each["old"], each["new"]) for each in doc["changes"]] == [
        ("widgets", OLD, NEW), ("plain", "plain-old-0.9.1", "plain-new-0.9.2")]
    renders = {each["id"]: each for each in doc["renders"]}
    assert set(renders) == {OLD, NEW, "plain-old-0.9.1", "plain-new-0.9.2"}
    assert renders[NEW] == {
        "id": NEW, "component": "widgets", "namespace": "widgets-system",
        "repo": "https://charts.example.com", "chart": "widgets", "version": "1.4.1",
        "values": {"deployment": {"kind": "DaemonSet"}, "cache": {"enabled": False},
                   "limits": None, "crds": {"enabled": True}}}
    # an OCI chart has no repository apart
    assert renders["plain-new-0.9.2"]["repo"] == ""
    assert renders["plain-new-0.9.2"]["chart"] == "oci://registry.example.com/charts/plain"


def test_no_chart_pin_changed_is_green_with_nothing_to_fetch(case):
    # another component's version, and a value: not a chart pin
    shutil.copy(case / "old.yaml", case / "new.yaml")
    edit_manifest(case, "new.yaml", lambda c: (c["raw"].update(version="v2.0.0"),
                                               c["widgets"]["values"].update(extra=1)))
    assert json.loads(plan(case).stdout) == {"changes": [], "renders": []}
    shutil.rmtree(case / "facts")
    (case / "facts").mkdir()
    proc = check(case)
    assert red(proc) == []
    assert "No chart pin changed" in proc.stdout


def pairs(case):
    return [(each["old"], each["new"]) for each in json.loads(plan(case).stdout)["changes"]
            if each["component"] == "widgets"]


def test_an_upgrade_path_step_is_compared_with_the_step_of_its_line(case):
    shutil.copy(case / "old.yaml", case / "new.yaml")
    edit_manifest(case, "new.yaml",
                  lambda c: c["widgets"].update(upgradePath=[{"version": "1.3.9"}]))
    assert pairs(case) == [("widgets-old-1.3.7", "widgets-new-1.3.9")]


def test_a_new_step_is_compared_with_the_pin_below_it(case):
    edit_manifest(case, "new.yaml", lambda c: c["widgets"].update(
        version="1.6.0", upgradePath=[{"version": "1.3.7"}, {"version": "1.5.2"}]))
    assert pairs(case) == [("widgets-old-1.4.0", "widgets-new-1.6.0"),
                           ("widgets-old-1.4.0", "widgets-new-1.5.2")]


def test_the_values_of_a_step_replace_the_components(case):
    edit_manifest(case, "new.yaml", lambda c: c["widgets"].update(
        upgradePath=[{"version": "1.3.9", "values": {"a": 1}, "helmArgs": []}]))
    [step] = [each for each in json.loads(plan(case).stdout)["renders"]
              if each["id"] == "widgets-new-1.3.9"]
    assert step["values"] == {"a": 1}


def test_a_moved_repository_is_a_changed_pin(case):
    shutil.copy(case / "old.yaml", case / "new.yaml")
    edit_manifest(case, "new.yaml", lambda c: c["widgets"].update(
        repo="https://new.example.com", upgradePath=[]))
    assert pairs(case) == [("widgets-old-1.4.0", "widgets-new-1.4.0")]


@pytest.mark.parametrize("arg, values", [
    ("--set a.b=1,c=x", {"a": {"b": 1}, "c": "x"}),
    ("--set=a.b=false", {"a": {"b": False}}),
    ("a=null", {"a": None}),
    ("--set a=", {"a": ""}),
    ("--set a=007", {"a": "007"}),
])
def test_helm_args_are_read_as_helm_reads_them(case, arg, values):
    edit_manifest(case, "new.yaml", lambda c: c["widgets"].update(values={}, helmArgs=[arg]))
    renders = json.loads(plan(case).stdout)["renders"]
    assert [each["values"] for each in renders if each["id"] == NEW] == [values]


@pytest.mark.parametrize("change, said", [
    ({"helmArgs": ["--set a[0]=x"]}, "a[0]=x"),
    ({"helmArgs": ["--set a={x,y}"]}, "a={x,y}"),
    ({"helmArgs": ["--set a.b"]}, "a.b"),
    ({"helmArgs": ["--set-string a=1"]}, "--set-string"),
    ({"version": "latest"}, "latest"),
    ({"version": "../../x"}, "../../x"),
    ({"repo": None}, "repo"),
    ({"upgradePath": [{"version": None}]}, "None"),
    ({"values": "text"}, "values"),
])
def test_a_pin_the_planner_cannot_read_is_red(case, change, said):
    edit_manifest(case, "new.yaml", lambda c: c["widgets"].update(change))
    proc = plan(case)
    assert proc.returncode == 1
    assert "widgets" in proc.stderr and said in proc.stderr
    assert "Traceback" not in proc.stderr


@pytest.mark.parametrize("text", ["", "a: [", "spec: {components: []}"])
def test_an_unreadable_manifest_is_red(case, text):
    (case / "old.yaml").write_text(text)
    proc = plan(case)
    assert proc.returncode == 1
    assert "old.yaml" in proc.stderr and "Traceback" not in proc.stderr


def test_the_release_manifest_can_be_read(case):
    # every chart of the real manifest counts as new against one without charts
    real = os.path.join(REPO, "bootc", "overlay", "usr", "local", "share", "k4all-release.yaml")
    edit_manifest(case, "old.yaml", lambda c: (c.pop("widgets"), c.pop("plain")))
    shutil.copy(real, case / "new.yaml")
    proc = plan(case)
    assert proc.returncode == 0, proc.stderr
    versions = {each["component"] for each in json.loads(proc.stdout)["renders"]}
    assert {"cilium", "cert-manager", "traefik", "rook-ceph"} <= versions


# --- check: the CRDs ----------------------------------------------------


def test_additive_crd_changes_are_green(case):
    proc = check(case)
    assert red(proc) == []
    assert "widgets 1.4.0 -> 1.4.1" in proc.stdout
    assert "gadgets.example.com" in proc.stdout     # the new CRD is named


def spec_of(crd):
    [version] = [v for v in crd["versions"] if v["name"] == "v1"]
    return version["schema"]["openAPIV3Schema"]["properties"]["spec"]


def version_of(crd, name):
    return next(v for v in crd["versions"] if v["name"] == name)


def swap_storage(crd):
    version_of(crd, "v1").update(storage="false")
    version_of(crd, "v2").update(storage="true")


@pytest.mark.parametrize("change, said", [
    pytest.param(lambda c: spec_of(c)["properties"].pop("color"),
                 ["v1", ".spec.color", "removed"], id="field removed"),
    pytest.param(lambda c: spec_of(c)["properties"]["parts"]["items"]["properties"].pop("weight"),
                 ["v1", ".spec.parts[*].weight", "removed"], id="field of a list item removed"),
    pytest.param(lambda c: spec_of(c)["properties"]["labels"].pop("additionalProperties"),
                 ["v1", ".spec.labels{*}", "removed"], id="free keys of a map removed"),
    pytest.param(lambda c: c["versions"].remove(version_of(c, "v1alpha1")),
                 ["v1alpha1", "removed"], id="version removed"),
    pytest.param(lambda c: version_of(c, "v1alpha1").update(served="false"),
                 ["v1alpha1", "no longer served"], id="version not served"),
    pytest.param(lambda c: spec_of(c)["properties"]["mode"]["enum"].remove("Slow"),
                 ["v1", ".spec.mode", '"Slow"', "removed"], id="enum value removed"),
    pytest.param(lambda c: spec_of(c)["properties"]["mode"].update(
                     allOf=[{"enum": ["Fast", "Slow", "="]}, {"enum": ["Fast", "="]}]),
                 ["v1", ".spec.mode", '"Slow"', "removed"], id="enum narrowed by allOf"),
    pytest.param(lambda c: spec_of(c)["properties"]["color"].update(enum=["Red"]),
                 ["v1", ".spec.color", "enum"], id="enum on a free field"),
    pytest.param(swap_storage, ["storage version", "v1", "v2"], id="storage version"),
    pytest.param(lambda c: spec_of(c)["required"].append("color"),
                 ["v1", ".spec.color", "required"], id="existing field required"),
    pytest.param(lambda c: spec_of(c)["required"].append("note"),
                 ["v1", ".spec.note", "required"], id="new field required"),
    pytest.param(lambda c: spec_of(c)["properties"]["parts"]["items"]["required"].append("weight"),
                 ["v1", ".spec.parts[*].weight", "required"], id="required in a list item"),
    pytest.param(lambda c: spec_of(c)["properties"]["size"].update(type="string"),
                 ["v1", ".spec.size", "integer", "string"], id="type"),
    pytest.param(lambda c: c.update(scope="Cluster"),
                 ["Namespaced", "Cluster"], id="scope"),
])
def test_a_change_that_is_not_additive_is_red(case, change, said):
    edit_crd(case, change)
    [reason] = red(check(case))
    for text in ["widgets", CRD] + said:
        assert text in reason


def test_a_removed_crd_is_red(case):
    edit_crd(case, lambda spec: None)
    path = case / "facts" / NEW / "manifests.yaml"
    docs = [doc for doc in yaml.safe_load_all(path.read_text().replace("- =", "- '='"))
            if doc["metadata"]["name"] != CRD]
    path.write_text(yaml.safe_dump_all(docs))
    [reason] = red(check(case))
    assert CRD in reason and "removed" in reason


def test_a_wider_type_is_additive(case):
    def widen(crd):
        size = spec_of(crd)["properties"]["size"]
        size.pop("type")
        size["x-kubernetes-int-or-string"] = "true"
    edit_crd(case, widen)
    assert red(check(case)) == []


# --- check: the values --------------------------------------------------


def edit_values(case, change):
    edit_manifest(case, "new.yaml", lambda c: change(c["widgets"]["values"]))


@pytest.mark.parametrize("change, said", [
    pytest.param(lambda v: v["deployment"].update(kind="StatefulSet"),
                 [".deployment.kind", "StatefulSet"], id="value"),
    pytest.param(lambda v: v["deployment"].update(mode="x"),
                 [".deployment", "'mode'"], id="unknown key"),
    pytest.param(lambda v: v.update(limits={"cpu": None}),
                 [".limits", "'cpu'"], id="null removes the chart's value"),
    pytest.param(lambda v: v.update(store={"size": 5}),
                 [".store.size", "string"], id="subchart"),
    pytest.param(lambda v: v["cache"].update(enabled=True),
                 [".cache", "neverSet"], id="subchart turned on"),
])
def test_values_the_new_schema_refuses_are_red(case, change, said):
    edit_values(case, change)
    [reason] = red(check(case))
    for text in ["widgets 1.4.1"] + said:
        assert text in reason


def test_a_long_value_does_not_hide_the_reason(case):
    edit_values(case, lambda v: v["deployment"].update(replicas="x" * 5000))
    [reason] = red(check(case))
    assert "integer" in reason and len(reason) < 500


def test_a_chart_without_crds_or_schema_passes_with_a_note(case):
    proc = check(case)
    assert red(proc) == []
    section = proc.stdout.split("## plain")[1]
    assert "no CRD" in section and "no values schema" in section


def test_a_new_chart_has_nothing_to_compare(case):
    edit_manifest(case, "old.yaml", lambda c: c.pop("widgets"))
    edit_manifest(case, "new.yaml", lambda c: c["widgets"].pop("upgradePath"))
    proc = check(case)
    assert red(proc) == []
    assert "nothing to compare" in proc.stdout
    # its values are still checked
    edit_values(case, lambda v: v["deployment"].update(kind="StatefulSet"))
    assert len(red(check(case))) == 1


# --- check: what could not be fetched is never green --------------------


@pytest.mark.parametrize("lost", [
    "%s/manifests.yaml" % OLD, "%s/manifests.yaml" % NEW, "%s/chart" % NEW,
    "%s/chart/charts/store" % NEW])
def test_a_missing_fact_is_red(case, lost):
    path = case / "facts" / lost
    shutil.rmtree(path) if path.is_dir() else path.unlink()
    [reason] = red(check(case))
    assert "could not check" in reason and "widgets" in reason


@pytest.mark.parametrize("broken, text", [
    ("manifests.yaml", "a: ["), ("manifests.yaml", ""), ("chart/values.schema.json", "{"),
    ("chart/values.schema.json", '{"type": 5}'), ("chart/values.yaml", "a: ["),
    ("chart/values.schema.json", '{"$ref": "https://example.com/schema.json"}'),
    ("manifests.yaml", "kind: CustomResourceDefinition\nmetadata: {name: x}\n"),
])
def test_an_unreadable_fact_is_red(case, broken, text):
    (case / "facts" / NEW / broken).write_text(text)
    reasons = red(check(case))
    assert any("could not check" in reason for reason in reasons)


def test_a_failed_chart_does_not_hide_the_others(case):
    shutil.rmtree(case / "facts" / "plain-new-0.9.2")
    edit_crd(case, lambda c: spec_of(c)["properties"].pop("color"))
    reasons = red(check(case))
    assert any(".spec.color" in reason for reason in reasons)
    assert any("plain" in reason and "could not check" in reason for reason in reasons)


# --- the workflow ---------------------------------------------------------


def test_the_workflow_runs_on_every_pull_request():
    path = os.path.join(REPO, ".github", "workflows", "chart-pins.yaml")
    with open(path, encoding="utf-8") as fh:
        doc = yaml.load(fh, Loader=yaml.BaseLoader)
    # a filter or a condition would leave a required check without a result
    assert doc["on"] == {"pull_request": ""}
    [job] = doc["jobs"].values()
    assert job["name"] == "chart-pins"
    assert "if" not in job
