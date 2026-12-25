"""The Rook chart, rendered with the release's values.

Needs helm (K4ALL_TEST_HELM or PATH; GitHub's runners have it) and the chart's
repository. Without helm the test is skipped, and so it is when the chart
cannot be downloaded, except on GitHub, where that is a failure.
"""

import os
import shutil
import subprocess

import pytest
import yaml

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))
MANIFEST = os.path.join(REPO, "bootc", "overlay", "usr", "local", "share",
                        "k4all-release.yaml")
HELM = os.environ.get("K4ALL_TEST_HELM") or shutil.which("helm")

# The subchart's version is not its image's: the chart of Rook 1.21.5 bundles
# ceph-csi-operator 1.1.1 and still runs the image v1.1.0. When a bump of Rook
# changes the image, change it here and in the manifest's comment.
CSI_OPERATOR_IMAGE = "quay.io/cephcsi/ceph-csi-operator:v1.1.0"


@pytest.mark.skipif(HELM is None, reason="needs helm (K4ALL_TEST_HELM or PATH)")
def test_the_ceph_csi_operator_image_is_the_one_the_manifest_names(tmp_path):
    with open(MANIFEST, encoding="utf-8") as stream:
        rook = yaml.safe_load(stream)["spec"]["components"]["rook-ceph"]
    values = tmp_path / "values.yaml"
    values.write_text(yaml.safe_dump(rook["values"]))
    env = dict(os.environ, HELM_CACHE_HOME=str(tmp_path / "cache"),
               HELM_CONFIG_HOME=str(tmp_path / "config"), HELM_DATA_HOME=str(tmp_path / "data"))
    pull = [HELM, "pull", rook["chart"], "--repo", rook["repo"], "--version",
            rook["version"], "--untar", "--untardir", str(tmp_path / "chart")]
    for _ in range(3):
        done = subprocess.run(pull, env=env, capture_output=True, text=True, check=False)
        if done.returncode == 0:
            break
        shutil.rmtree(tmp_path / "chart", ignore_errors=True)
    else:
        message = "cannot download the Rook chart: %s" % done.stderr.strip()
        if os.environ.get("GITHUB_ACTIONS") == "true":
            pytest.fail(message)
        pytest.skip(message)
    out = subprocess.run(
        [HELM, "template", "rook-ceph", str(tmp_path / "chart" / rook["chart"]),
         "--namespace", rook["namespace"], "--values", str(values)],
        env=env, capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    images = {container["image"]
              for doc in yaml.safe_load_all(out.stdout) if doc and doc["kind"] == "Deployment"
              for container in doc["spec"]["template"]["spec"]["containers"]}
    assert images == {CSI_OPERATOR_IMAGE, "docker.io/rook/ceph:v" + rook["version"]}
