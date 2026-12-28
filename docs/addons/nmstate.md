# nmstate

nmstate sets the network of the nodes from inside the cluster: you describe how a node's interfaces should be, and it makes
them so. When the node is cut off by a change, it takes the change back.

It is always installed, in the namespace `nmstate`. k4all uses it for the bridges and networks of the page
**k4all → Network**, one node after the other, and for the bridge on the main interface. Use that page instead of
policies of your own: a policy for an interface that k4all manages works against it.

To see the policies, and the network of each node:

```bash
kubectl get nodenetworkconfigurationpolicies
kubectl get nodenetworkstates
```

[Network](../headlamp-plugin.md#network-v277) explains the page. Its own documentation:
[nmstate.io](https://nmstate.io/kubernetes-nmstate/).
