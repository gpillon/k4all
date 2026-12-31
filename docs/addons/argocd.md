# Argo CD

Argo CD keeps applications in the cluster as a Git repository describes them. On k4all it is for your own applications:
k4all itself is not installed with it. [Galleria](galleria.md) can use it to install.

It is optional: **k4all → Settings → Features** in Headlamp, or `features.argocd.enabled: true` in the ClusterConfig. It
runs in the namespace `argocd`.

Its web page answers through Traefik on the name `argocd.example.com` until you set your own, in the ClusterConfig:

```yaml
spec:
  componentOverrides:
    argocd:
      values:
        global:
          domain: argocd.my-domain.lan
```

That name must lead to the address of the ingress. The first password of the user `admin`:

```bash
kubectl -n argocd get secret argocd-initial-admin-secret -o jsonpath='{.data.password}' | base64 -d
```

Its own documentation: [argo-cd.readthedocs.io](https://argo-cd.readthedocs.io/en/stable/).
