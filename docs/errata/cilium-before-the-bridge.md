---
versions: ">=2.8.3 <2.8.5"
page: old-releases
section: "The bridge: from v2.0 to v2.2.3"
action: notice
title: "With Cilium, upgrade Cilium before the bridge"
---
v2.2.4 has Linux 7.3. Cilium 1.19.1, the one of v2.0 to v2.3.0, and an older one of your own do not start there, and the node
has no network for its pods. So before the first node takes the bridge:

- **A Cilium of your own:** [the command](https://github.com/gpillon/k4all/blob/main/docs/networking.md#where-cilium-is-unmanaged).
- **A Cilium that k4all manages:** write the new version into the ReleaseManifest, and the operator upgrades it. Nobody has
  tried this on a cluster of these releases.

  ```bash
  kubectl patch releasemanifest k4all --type merge -p '{"spec":{"components":{"cilium":{"version":"1.19.8"}}}}'
  ```

On a node that has v2.2.4 or v2.3.0 already, a Cilium that k4all manages needs both, first the patch.
