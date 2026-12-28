# cert-manager

cert-manager makes TLS certificates and renews them before they end. It is always installed, in the namespace
`cert-manager`: TopoLVM needs it, and so does the engine of [Cloister](cloister.md).

It is there for your own applications too. k4all makes no issuer for them, so first make an Issuer or a ClusterIssuer, for
example one for Let's Encrypt or for a CA of your own. An Ingress then gets a certificate with the annotation
`cert-manager.io/cluster-issuer`. [Hangar](hangar.md) and [Cairn](cairn.md) offer the issuers
that they find.

To see the certificates and whether they are ready:

```bash
kubectl get certificates -A
```

Its own documentation: [cert-manager.io/docs](https://cert-manager.io/docs/).
