#!/bin/bash
# second-address.sh NODE < pods.json
#
# One look at the pods of the kind cluster. An image that its registry refuses
# to send, and that has a second address (SECOND_ADDRESS in kind-e2e.py), is
# pulled from there into NODE, under the name that the pod asks for. It is the
# same image: the pull is by the sha256 that the registry named before it
# refused. The kubelet finds it at its next try.
#
# It ends no test: without the image the pod is not ready, and that is red.
set -uo pipefail
NODE=${1:?usage: second-address.sh NODE < pods.json}

python3 "$(dirname "$(readlink -f "$0")")/kind-e2e.py" second-address |
    while read -r image source; do
        if docker exec "$NODE" crictl pull "$source" </dev/null >/dev/null &&
            docker exec "$NODE" ctr -n k8s.io images tag --force "$source" "$image" </dev/null >/dev/null; then
            echo "::notice title=An image from its second address::$image: its registry refused the download, so the test took the same image from $source"
        else
            echo "$image: its registry refused the download, and $source did not work either"
        fi
    done
exit 0
