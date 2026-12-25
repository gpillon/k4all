#!/bin/sh
# lab-cni-agents.sh, as root on the control plane of the lab's cluster (lab-cni.sh sends
# it): when an agent of Cilium goes away, make a pod on its node, as a user would who
# starts something there just then, and say how long it waited. Until the connection ends.
#
#   agent UID HOST TIME             the agent's pod is being deleted
#   new-pod UID HOST MADE READY     of the pod made for it, by the API's own times; READY
#                                   is "never" after WAIT seconds
#   alive                           every second, else this would outlive its connection
#
# The pod has a controller: one without would stop the drain of a hop on that node.
export KUBECONFIG=/etc/kubernetes/admin.conf
NAMESPACE=k4all-lab-cni WAIT="${WAIT:-600}"
seen=" "

new_pod() { # UID HOST
    name=new-$(echo "$1" | cut -c1-8) ready=never made=
    end=$(($(date +%s) + WAIT))
    while [ "$ready" = never ] && [ "$(date +%s)" -lt "$end" ]; do
        [ -n "$made" ] || kubectl apply -f - >/dev/null <<YAML
apiVersion: apps/v1
kind: ReplicaSet
metadata: {name: $name, namespace: $NAMESPACE}
spec:
  selector: {matchLabels: {new: $name}}
  template:
    metadata: {labels: {new: $name}}
    spec:
      nodeSelector: {kubernetes.io/hostname: $2}
      tolerations: [{operator: Exists}]
      terminationGracePeriodSeconds: 1
      containers:
        - {name: pause, image: "registry.k8s.io/e2e-test-images/agnhost:2.53", args: [pause]}
YAML
        made=$(kubectl -n "$NAMESPACE" get replicaset "$name" -o 'jsonpath={.metadata.creationTimestamp}')
        at=$(kubectl -n "$NAMESPACE" get pods -l "new=$name" -o \
            'jsonpath={range .items[*].status.conditions[?(@.type=="Ready")]}{.status} {.lastTransitionTime}{"\n"}{end}' \
            | sed -n 's/^True //p' | head -n 1)
        if [ -n "$at" ]; then ready=$at; else sleep 1; fi
    done
    echo "new-pod $1 $2 ${made:-not-made} $ready"
    # One that never got ready stays: its events say why.
    [ "$ready" = never ] || kubectl -n "$NAMESPACE" delete replicaset "$name" --wait=false >/dev/null
}

while echo alive; do
    for agent in $(kubectl -n kube-system get pods -l k8s-app=cilium -o \
            'jsonpath={range .items[*]}{.metadata.uid}={.spec.nodeName}={.metadata.deletionTimestamp} {end}'); do
        uid=${agent%%=*} host=${agent#*=}
        gone=${host#*=} host=${host%%=*}
        [ -n "$gone" ] || continue
        case "$seen" in *" $uid "*) continue ;; esac
        seen="$seen$uid "
        echo "agent $uid $host $(date -u +%Y-%m-%dT%H:%M:%SZ)"
        new_pod "$uid" "$host" &
    done
    sleep 1
done
