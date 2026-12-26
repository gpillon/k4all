#!/bin/sh
# lab-cni-agents.sh, as root on the control plane of the lab's cluster (lab-cni.sh sends
# it): when an agent of Cilium goes away, make a pod on its node, as a user would who
# starts something there just then, and say how long it waited. Until the connection ends.
#
#   agent UID HOST TIME             the agent's pod is being deleted, or is gone: it has one
#                                   second to end, so nobody may see it go
#   waits UID HOST TIME             the pod made for it was not Ready yet, about every second
#   no-answer UID HOST TIME         in its place, when the API did not say how the pod is:
#                                   nobody knows whether it waits, but somebody looks
#   new-pod UID HOST MADE READY     of the pod made for it, by the API's own times; READY
#                                   is "never" when nobody saw it Ready for WAIT seconds
#   alive                           every second, else this would outlive its connection
#
# The pod has a controller: one without would stop the drain of a hop on that node.
export KUBECONFIG=/etc/kubernetes/admin.conf
NAMESPACE=k4all-lab-cni WAIT="${WAIT:-600}"
# What the connection before this one knew: an agent may go between the two.
KNOWN="${KNOWN:-/run/k4all-lab-cilium-agents}"
seen=" " known=$(cat "$KNOWN" 2>/dev/null)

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
        if states=$(kubectl -n "$NAMESPACE" get pods -l "new=$name" -o \
            'jsonpath={range .items[*].status.conditions[?(@.type=="Ready")]}{.status} {.lastTransitionTime}{"\n"}{end}'); then
            at=$(echo "$states" | sed -n 's/^True //p' | head -n 1)
            ready=${at:-never}
            [ -n "$at" ] || echo "waits $1 $2 $(date -u +%Y-%m-%dT%H:%M:%SZ)"
        else
            echo "no-answer $1 $2 $(date -u +%Y-%m-%dT%H:%M:%SZ)"
        fi
        [ "$ready" != never ] || sleep 1
    done
    echo "new-pod $1 $2 ${made:-not-made} $ready"
    # One that never got ready stays: its events say why.
    [ "$ready" = never ] || kubectl -n "$NAMESPACE" delete replicaset "$name" --wait=false >/dev/null
}

gone() { # UID HOST: once for each agent
    case "$seen" in *" $1 "*) return ;; esac
    seen="$seen$1 "
    echo "agent $1 $2 $(date -u +%Y-%m-%dT%H:%M:%SZ)"
    new_pod "$1" "$2" &
}

while echo alive; do
    # UID=HOST=TIME of its deletion. Without an answer nobody knows, and nothing is gone.
    now=$(kubectl -n kube-system get pods -l k8s-app=cilium -o \
        'jsonpath={range .items[*]}{.metadata.uid}={.spec.nodeName}={.metadata.deletionTimestamp} {end}')
    for agent in ${now:+$known}; do
        case " $now" in *" ${agent%%=*}="*) ;; *) host=${agent#*=}; gone "${agent%%=*}" "${host%%=*}" ;; esac
    done
    known=${now:-$known}
    echo "$known" >"$KNOWN"
    for agent in $now; do
        host=${agent#*=}
        [ -z "${host#*=}" ] || gone "${agent%%=*}" "${host%%=*}"
    done
    sleep 1
done
