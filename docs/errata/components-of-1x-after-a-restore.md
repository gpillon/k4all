---
versions: ">=2.8.3 <2.8.5"
page: upgrade-reinstall
section: "A restore that fails (from v2.8.0)"
action: notice
title: "After a restore of a k4all 1.x backup, Cilium and ingress-nginx need a hand"
---
- **The Cilium of k4all 1.x does not start** on the kernel of the ISO, and the first boot waits. Upgrade it on the restored
  node: [the command](https://github.com/gpillon/k4all/blob/main/docs/networking.md#where-cilium-is-unmanaged).
- **Traefik stays `Failed`**, and cluster patches wait for it, because the ingress-nginx of k4all 1.x has the IngressClass
  `nginx`. To change over, uninstall that one, as root. Until Traefik is Installed, some minutes later, no Ingress answers:

  ```bash
  KUBECONFIG=/etc/kubernetes/admin.conf helm -n ingress-nginx uninstall ingress-nginx
  ```
