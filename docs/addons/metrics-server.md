# metrics-server

metrics-server collects how much CPU and memory nodes and pods use now. It is always installed. Headlamp and
[Hangar](hangar.md) draw their charts from it, `kubectl top` reads it, and a HorizontalPodAutoscaler needs it.

```bash
kubectl top nodes
kubectl top pods -A
```

It keeps no history. For that, install a monitoring of your own, such as Prometheus: k4all brings none.

There is nothing to set. Its own documentation:
[github.com/kubernetes-sigs/metrics-server](https://github.com/kubernetes-sigs/metrics-server).
