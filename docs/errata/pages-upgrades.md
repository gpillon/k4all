---
versions: ">=2.8.0 <=2.8.2"
action: take
from: main
pages:
  - upgrades
  - upgrade-several-nodes
  - upgrade-stopped
  - upgrade-drains
  - upgrade-cluster-patches
  - upgrade-settings
  - upgrade-internals
  - upgrade-reinstall
  - upgrade-checks
  - old-releases
  - node-settings
---
The pages are the text of `upgrades` at these releases, in parts and in fewer words. What the tool or the k4all-operator
does only from v2.8.3 on is marked with "from v2.8.3". `node-settings` was a part of `upgrades` too. The parts of `upgrades`
about the network, virtual machines and TopoLVM are in `networking`, `virtualization` and `topolvm` on `main`: these
pages have to be taken as well.
