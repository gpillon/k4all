---
versions: ">=2.8.0 <=2.8.2"
page: networking
action: notice
title: "Rules of an nginx Ingress that keep clients out have to be checked"
---
Traefik serves the Ingresses of the class `nginx`, and does not follow all of their annotations that keep clients out.
Nothing on the cluster says so:
[An Ingress of the class nginx](https://github.com/gpillon/k4all/blob/main/docs/networking.md#an-ingress-of-the-class-nginx) has the list, and a command that finds them.
