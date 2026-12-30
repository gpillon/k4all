---
versions: ">=2.8.0 <=2.8.2"
action: take
from: main
pages: [install, add-and-remove-nodes, join-volume, networking, kube-vip, keepalived-to-kube-vip, metallb, proxy, virtualization, topolvm, node-settings, velero, headlamp-plugin]
---
The new pages were compared with the scripts of the node, the installer and the k4all-operator of v2.8.0, v2.8.1, v2.8.2
and `main`. One thing differs, and the page says so: up to v2.8.2 `join_cluster.sh` takes the code as its argument.
`networking`, `virtualization`, `topolvm` and `node-settings` say in their text from which release something is so.
