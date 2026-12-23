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


def edit_crd(case, change, render=NEW + "/manifests.yaml", name=CRD):
    path = case / "facts" / render
    docs = list(yaml.load_all(path.read_text(), Loader=yaml.BaseLoader))
    [crd] = [doc for doc in docs if doc["metadata"]["name"] == name]
    change(crd["spec"])
    path.write_text(yaml.safe_dump_all(docs).replace("'true'", "true").replace("'false'", "false"))


def plan(case, *args):
    proc = run("chart-pins", "plan", "--old", case / "old.yaml", "--new", case / "new.yaml",
               *args)
    if proc.returncode == 0:
        (case / "plan.json").write_text(proc.stdout)
    return proc


def check(case, *args):
    # without the library the tests of the check skip, but never in CI
    if os.environ.get("CI") != "true":
        pytest.importorskip("referencing")
    proc = plan(case, *args)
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


def test_no_pin_changed_is_green_with_nothing_to_fetch(case):
    # a value, and the version of a binary: no pin with CRDs
    shutil.copy(case / "old.yaml", case / "new.yaml")
    edit_manifest(case, "old.yaml", lambda c: c["raw"].update(type="binary"))
    edit_manifest(case, "new.yaml", lambda c: (c["raw"].update(type="binary", version="v2.0.0"),
                                               c["widgets"]["values"].update(extra=1)))
    assert json.loads(plan(case).stdout) == {"changes": [], "renders": []}
    shutil.rmtree(case / "facts")
    (case / "facts").mkdir()
    proc = check(case)
    assert red(proc) == []
    assert "No chart or manifest version changed" in proc.stdout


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
    # every pin of the real manifest counts as new against one without them
    real = os.path.join(REPO, "bootc", "overlay", "usr", "local", "share", "k4all-release.yaml")
    edit_manifest(case, "old.yaml", lambda c: c.clear())
    shutil.copy(real, case / "new.yaml")
    proc = plan(case)
    assert proc.returncode == 0, proc.stderr
    renders = json.loads(proc.stdout)["renders"]
    assert {"cilium", "cert-manager", "traefik", "rook-ceph", "calico", "kubevirt",
            "k4all-operator"} <= {each["component"] for each in renders}
    for each in renders:
        assert "{{" not in " ".join(each.get("urls", []))
        # its CRDs could not be compared
        assert all("{{ version }}" in source for source in each.get("sources", []))
        assert each.get("patchedCrds", []) == []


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


NOT_ADDITIVE = pytest.mark.parametrize("change, said", [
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


@NOT_ADDITIVE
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


# --- components of type manifest (k4all#284) -----------------------------

RAW_OLD = "raw-old-v1.0.0"
RAW_NEW = "raw-new-v1.0.1"
RAW_URL = "https://example.com/%s/raw.yaml"


@pytest.fixture
def raw(case):
    """The fixtures with a new version of `raw` alone, whose one source has
    the CRDs of the widgets chart."""
    shutil.copy(case / "old.yaml", case / "new.yaml")
    edit_raw(case, version="v1.0.1")
    for render, chart in ((RAW_OLD, OLD), (RAW_NEW, NEW)):
        (case / "facts" / render).mkdir()
        shutil.copy(case / "facts" / chart / "manifests.yaml",
                    case / "facts" / render / "source-0.yaml")
    return case


def edit_raw(case, name="new.yaml", **fields):
    edit_manifest(case, name, lambda c: c["raw"].update(fields))


def test_the_sources_are_filled_with_the_old_and_the_new_version(raw):
    sources = ["https://example.com/{{ version }}/{{ arch }}/a-{{ version }}.yaml",
               "https://example.com/{{ version }}/b.yaml"]
    # the operator reads `source` only without `sources`
    edit_raw(raw, sources=sources)
    doc = json.loads(plan(raw).stdout)
    assert doc["changes"] == [{"component": "raw", "old": RAW_OLD, "new": RAW_NEW}]
    assert {each["id"]: each["urls"] for each in doc["renders"]} == {
        RAW_OLD: [RAW_URL % "v1.0.0"],
        RAW_NEW: ["https://example.com/v1.0.1/amd64/a-v1.0.1.yaml",
                  "https://example.com/v1.0.1/b.yaml"]}


def test_a_moved_source_is_a_changed_pin(raw):
    edit_raw(raw, version="v1.0.0", source="https://new.example.com/{{ version }}/raw.yaml")
    [change] = json.loads(plan(raw).stdout)["changes"]
    assert (change["old"], change["new"]) == (RAW_OLD, "raw-new-v1.0.0")


def test_a_step_of_a_manifest_is_compared_with_the_step_of_its_line(raw):
    edit_raw(raw, "old.yaml", version="v1.1.0", upgradePath=[{"version": "v1.0.0"}])
    edit_raw(raw, version="v1.1.0", upgradePath=[{"version": "v1.0.1"}])
    [change] = json.loads(plan(raw).stdout)["changes"]
    assert (change["old"], change["new"]) == (RAW_OLD, RAW_NEW)


def test_additive_crd_changes_of_a_manifest_are_green(raw):
    proc = check(raw)
    assert red(proc) == []
    assert "raw v1.0.0 -> v1.0.1" in proc.stdout
    assert "gadgets.example.com" in proc.stdout
    assert "values schema" not in proc.stdout       # a manifest has no values


@NOT_ADDITIVE
def test_a_change_of_a_manifest_that_is_not_additive_is_red(raw, change, said):
    edit_crd(raw, change, RAW_NEW + "/source-0.yaml")
    [reason] = red(check(raw))
    for text in ["raw v1.0.0 -> v1.0.1", CRD] + said:
        assert text in reason


def test_a_crd_may_move_to_another_source(raw):
    edit_raw(raw, sources=["https://example.com/{{ version }}/%s.yaml" % name for name in "ab"])
    facts = raw / "facts" / RAW_NEW
    shutil.move(facts / "source-0.yaml", facts / "source-1.yaml")
    (facts / "source-0.yaml").write_text("kind: Namespace\nmetadata: {name: raw}\n")
    assert red(check(raw)) == []
    edit_crd(raw, lambda c: spec_of(c)["properties"].pop("color"), RAW_NEW + "/source-1.yaml")
    assert len(red(check(raw))) == 1


@pytest.mark.parametrize("fields", [{}, {"source": None}])
def test_a_manifest_without_crds_passes_with_a_note(raw, fields):
    # without sources, as k4all-metadata: the operator makes its objects
    for name in ("old.yaml", "new.yaml"):
        edit_raw(raw, name, **fields)
    for render in (RAW_OLD, RAW_NEW):
        (raw / "facts" / render / "source-0.yaml").write_text("kind: Namespace\n---\n")
    proc = check(raw)
    assert red(proc) == []
    assert "no CRD in its manifests" in proc.stdout


@pytest.mark.parametrize("render", [RAW_OLD, RAW_NEW])
def test_a_source_that_was_not_fetched_is_red(raw, render):
    (raw / "facts" / render / "source-0.yaml").unlink()
    [reason] = red(check(raw))
    assert "could not check" in reason and RAW_URL % render.rpartition("-")[2] in reason


@pytest.mark.parametrize("text", [
    "", "a: [", "<html><body>Not here</body></html>", "Not Found", "- a list", "a: 1",
    "kind: CustomResourceDefinition\nmetadata: {name: x}\n"])
def test_a_source_that_is_no_manifest_is_red(raw, text):
    (raw / "facts" / RAW_NEW / "source-0.yaml").write_text(text)
    [reason] = red(check(raw))
    assert "could not check" in reason and "raw" in reason


@pytest.mark.parametrize("name", ["old.yaml", "new.yaml"])
def test_a_source_without_the_version_is_red(raw, name):
    # it is the same file for both versions: a comparison would tell nothing
    edit_raw(raw, name, source="https://example.com/latest/raw.yaml")
    [reason] = red(check(raw))
    assert "could not check" in reason and "https://example.com/latest/raw.yaml" in reason


def crd_text(case, render, change=lambda crd: None):
    path = case / "facts" / render / "source-0.yaml"
    edit_crd(case, change, "%s/source-0.yaml" % render)
    text = path.read_text()
    path.write_text("kind: Namespace\n")
    return text


def test_the_crds_of_inline_manifests_are_compared_too(raw):
    edit_raw(raw, "old.yaml", inlineManifests=[crd_text(raw, RAW_OLD)])
    edit_raw(raw, inlineManifests=["kind: Namespace\n", crd_text(
        raw, RAW_NEW, lambda c: spec_of(c)["properties"].pop("color"))])
    [reason] = red(check(raw))
    assert CRD in reason and ".spec.color" in reason


def test_an_inline_manifest_that_cannot_be_read_is_red(raw):
    edit_raw(raw, inlineManifests=["a: ["])
    [reason] = red(check(raw))
    assert "could not check" in reason and "inline manifest" in reason


def test_a_patch_of_a_crd_is_red(raw):
    # patches are not applied here
    patch = {"target": {"apiVersion": "apps/v1", "kind": "Deployment", "name": "raw"}}
    edit_raw(raw, patches=[patch])
    assert red(check(raw)) == []
    edit_raw(raw, patches=[patch, {"target": {"kind": "CustomResourceDefinition", "name": CRD}}])
    [reason] = red(check(raw))
    assert "could not check" in reason and CRD in reason


def test_a_manifest_new_to_the_release_has_nothing_to_compare(raw):
    edit_manifest(raw, "old.yaml", lambda c: c.pop("raw"))
    proc = check(raw)
    assert red(proc) == []
    assert "nothing to compare" in proc.stdout


def test_a_manifest_that_becomes_a_chart_is_compared(raw):
    edit_manifest(raw, "new.yaml", lambda c: c.update(
        raw={"type": "helm", "version": "1.0.1", "repo": "https://example.com", "chart": "raw"}))
    shutil.copytree(raw / "facts" / "plain-new-0.9.2", raw / "facts" / "raw-new-1.0.1")
    reasons = red(check(raw))
    assert any(CRD in reason and "removed" in reason for reason in reasons)


@pytest.mark.parametrize("fields, said", [
    ({"version": "latest"}, "latest"), ({"sources": "text"}, "sources"),
    ({"sources": [5]}, "sources"), ({"inlineManifests": [{}]}, "inlineManifests"),
    ({"patches": ["text"]}, "patches"),
])
def test_a_manifest_the_planner_cannot_read_is_red(raw, fields, said):
    edit_raw(raw, **fields)
    proc = plan(raw)
    assert proc.returncode == 1
    assert "raw" in proc.stderr and said in proc.stderr and "Traceback" not in proc.stderr


# --- an image that must be the chart's own (k4all#285) --------------------

SIDECAR = "example.com/widgets"
DIGESTS = ["@sha256:" + letter * 64 for letter in "abc"]
OLD_IMAGE = SIDECAR + ":v1.4.0" + DIGESTS[0]
NEW_IMAGE = SIDECAR + ":v1.4.1" + DIGESTS[1]


def set_image(case, name, image):
    """The image that k4all's values give to a container next to the chart's."""
    edit_manifest(case, name, lambda c: c["widgets"]["values"].update(
        initContainers=[{"name": "wait", "image": image}]))


def render_images(case, render, *images):
    """What the chart renders: a pod with these images."""
    path = case / "facts" / render / "manifests.yaml"
    path.write_text(path.read_text() + "---\n" + yaml.safe_dump({
        "kind": "DaemonSet", "metadata": {"name": "widgets"},
        "spec": {"template": {"spec": {"containers": [{"image": each} for each in images]}}}}))


@pytest.fixture
def sidecar(case):
    """The widgets chart moves with the image of its own that k4all's values
    name too, as the policy says."""
    path = case / "repo" / "bootc" / "upgrade" / "bump-policy.yaml"
    path.parent.mkdir(parents=True)
    path.write_text(yaml.safe_dump({"components": {"widgets": {
        "source": "helm:https://charts.example.com#widgets", "releases": "github:x/widgets",
        "line": "chart", "pins": ["widgets.version"], "appPins": [SIDECAR]}}}))
    set_image(case, "old.yaml", OLD_IMAGE)
    set_image(case, "new.yaml", NEW_IMAGE)
    return case


def check_image(case):
    return check(case, "--repo", case / "repo")


def test_the_image_of_the_new_chart_is_green(sidecar):
    render_images(sidecar, NEW, NEW_IMAGE, NEW_IMAGE)       # the chart's, k4all's
    proc = check_image(sidecar)
    assert red(proc) == []
    assert NEW_IMAGE in proc.stdout


@pytest.mark.parametrize("image", [
    pytest.param(OLD_IMAGE, id="the old chart's"),
    pytest.param(SIDECAR + ":v1.4.0" + DIGESTS[1], id="another tag"),
    pytest.param(SIDECAR + ":v1.4.1" + DIGESTS[2], id="another digest"),
    pytest.param(SIDECAR + ":v1.4.1", id="no digest"),
])
def test_an_image_that_is_not_the_charts_is_red(sidecar, image):
    set_image(sidecar, "new.yaml", image)
    render_images(sidecar, NEW, NEW_IMAGE, NEW_IMAGE, image)
    [reason] = red(check_image(sidecar))
    assert "widgets 1.4.1" in reason and image in reason and NEW_IMAGE in reason


def test_a_chart_that_does_not_use_the_image_cannot_say_which_is_right(sidecar):
    render_images(sidecar, NEW, NEW_IMAGE)                  # only k4all's
    [reason] = red(check_image(sidecar))
    assert "could not check" in reason and SIDECAR in reason


@pytest.mark.parametrize("image, count", [
    (NEW_IMAGE, 0), (SIDECAR + ":v1.4.1" + DIGESTS[2], 1), (SIDECAR + ":v1.4.2" + DIGESTS[1], 1)])
def test_an_image_that_changes_without_its_chart_is_checked_too(sidecar, image, count):
    shutil.copy(sidecar / "new.yaml", sidecar / "old.yaml")
    set_image(sidecar, "new.yaml", image)
    shutil.copytree(sidecar / "facts" / NEW, sidecar / "facts" / "widgets-old-1.4.1")
    render_images(sidecar, NEW, NEW_IMAGE, image)
    reasons = red(check_image(sidecar))
    assert len(reasons) == count
    assert all(image in reason and NEW_IMAGE in reason for reason in reasons)


def test_a_policy_that_cannot_be_read_is_red(sidecar):
    (sidecar / "repo" / "bootc" / "upgrade" / "bump-policy.yaml").write_text("a: [")
    proc = plan(sidecar, "--repo", sidecar / "repo")
    assert proc.returncode == 1
    assert "bump-policy.yaml" in proc.stderr and "Traceback" not in proc.stderr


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
