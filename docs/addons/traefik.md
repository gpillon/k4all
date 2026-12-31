# Traefik

Traefik is the ingress controller: it takes HTTP and HTTPS from outside, and passes it on to the Service that an Ingress
names. It is always installed, and serves Headlamp, Argo CD and the uploads of VM disks as well.

Use the class `traefik`, which is the default one. It also serves Ingresses of the class `nginx`, from the time of
ingress-nginx, and follows only a part of their annotations. Check above all the rules that keep clients out.

The settings are in Headlamp under **k4all → Settings**, or in the ClusterConfig:

| Field | What it does |
|---|---|
| `ingress.traefik.dedicatedIP` | an address of its own. Without one, Traefik listens on ports 80 and 443 of the control planes |
| `ingress.traefik.isDefault` | whether `traefik` is the default class |

To send HTTP to HTTPS, give the Ingress this annotation:

```yaml
traefik.ingress.kubernetes.io/router.middlewares: traefik-redirect-https@kubernetescrd
```

[Ingresses still on the nginx class](../headlamp-plugin.md#ingresses-still-on-the-nginx-class) shows how to move them. Its
own documentation: [doc.traefik.io](https://doc.traefik.io/traefik/).
