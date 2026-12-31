---
versions: ">=2.8.0 <=2.8.2"
action: take
from: v2.8.3
pages:
  - addons/cloister
  - addons/hangar
  - addons/cellar
  - addons/galleria
  - addons/cairn
  - addons/argocd
  - addons/calico
  - addons/cilium
  - addons/cert-manager
  - addons/gateway-api
  - addons/headlamp
  - addons/kube-vip
  - addons/kubevirt
  - addons/kubevirt-manager
  - addons/metallb
  - addons/metrics-server
  - addons/multus-cni
  - addons/csi-driver-nfs
  - addons/nmstate
  - addons/ovs-cni
  - addons/rook-ceph
  - addons/snapshot-controller
  - addons/topolvm
  - addons/traefik
  - addons/velero
---
The release manifests of v2.8.0, v2.8.1, v2.8.2 and v2.8.3 were compared. They have the same components
with the same features, and the same Cloister, Hangar, Cellar, Galleria and Cairn. Other components
differ in patch versions, and cert-manager and Headlamp in a minor; the pages name none of them. Which
component is installed when was compared in the k4all-operator of v2.8.0 and of v2.8.2: it is the same.
The links lead to headings that all these releases have.
