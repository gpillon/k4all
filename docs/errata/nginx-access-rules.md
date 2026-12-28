---
versions: ">=2.8.0 <=2.8.2"
page: upgrades
section: "Ingress: Traefik (v2.4.0)"
action: notice
title: "Rules of an nginx Ingress that keep clients out have to be checked"
---
Traefik serves the Ingresses of the class `nginx`, and does not follow all of their annotations that
keep clients out. Nothing on the cluster says so:

- `denylist-source-range`, `auth-tls-match-cn`, `auth-tls-verify-depth` and the
  ModSecurity annotations have no effect. Use `whitelist-source-range`, your
  firewall, or a CA that signs only the clients you want.
- An Ingress with a snippet, a missing `auth-secret` or a wrong address range is
  left out. Another Ingress of the same host can then answer in its place.
- `whitelist-source-range`, `auth-type`, `auth-url` and `auth-tls-secret` work.
  With the class `traefik` they do not: make a Traefik Middleware for each first.

This lists the Ingresses to look at. No line means that there is none:

```bash
kubectl get ingress -A -o json | jq -r '.items[]
  | select((.spec.ingressClassName // .metadata.annotations["kubernetes.io/ingress.class"]) == "nginx")
  | [.metadata.annotations // {} | keys[] | select(test("denylist|match-cn|verify-depth|modsecurity|owasp|snippet|auth-secret|whitelist"))] as $a
  | select($a != []) | "\(.metadata.namespace)/\(.metadata.name): \($a | join(", "))"'
```
