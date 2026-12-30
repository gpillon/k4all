# Headlamp

Headlamp is the web page of the cluster. It is always installed, in the namespace `headlamp`, and shows every object of
Kubernetes. k4all adds a section of its own, to upgrade the cluster and to change its settings, and the consoles of
the features that are on: [Hangar](hangar.md), [Cairn](cairn.md), [Cellar](cellar.md), [Cloister](cloister.md) and
[Galleria](galleria.md).

It answers on `dashboard.<name of the node>`, on `dashboard.<IP>.nip.io`, and on port 32323 of each node, and with an
[ingress domain of your own](../networking.md#ingress-traefik) on `dashboard.<ingress domain>`. The token to sign in:

```bash
kubectl get secret headlamp-admin-token -n headlamp -o jsonpath='{.data.token}' | base64 -d
```

Your own values for its chart, more plugins for example, go into `componentOverrides.headlamp.values`. k4all keeps its own
plugins next to them.

[The k4all pages in Headlamp](../headlamp-plugin.md) explains each page, and the roles for users who are not admin.
Headlamp's own documentation: [headlamp.dev/docs](https://headlamp.dev/docs/latest/).
