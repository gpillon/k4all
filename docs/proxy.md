# A node behind a proxy

`spec.proxy` in `/etc/k4all-config.yaml` gives the services of a node an HTTP proxy: CRI-O, which downloads the
container images, the kubelet, and the timer of the upgrades. It is a setting of each node.

## What it does not reach

**The pods do not get the proxy**, and the k4all-operator is one of them. It downloads the charts and the manifests of the
components from the internet, among others from GitHub. When a proxy is the only way out of your network, the nodes get
their images, and the operator still cannot install the components. k4all has no setting for that. The nodes then need a
direct way to these addresses, for example a rule in the firewall. The addresses are the `repo:` and `source:` lines of
`/usr/local/share/k4all-release.yaml` on a node.

A command that you run in a shell does not have the proxy either.

## Set it at the installation

The installer has no field for it. It goes into the body of the k4all section of a
[kickstart](install.md#with-a-kickstart), for each node:

```
%addon com_k4all_installer --role=bootstrap
{
  "proxy": {
    "httpProxy": "http://proxy.example.com:3128",
    "httpsProxy": "http://proxy.example.com:3128",
    "noProxy": "127.0.0.1,localhost,.svc,.cluster.local,10.96.0.0/16,10.100.0.0/18,192.0.2.0/24"
  }
}
%end
```

At its first boot the node writes the proxy before it starts Kubernetes.

### What belongs into `noProxy`

`noProxy` is a list with commas and without spaces, of names, domains such as `.example.com`, and networks. What is
missing there goes to the proxy, also the traffic inside the cluster. So it needs:

| Entry | Why |
|---|---|
| `127.0.0.1,localhost` | the node itself |
| `.svc,.cluster.local` | the names of Services |
| `10.96.0.0/16` | the Services, `spec.cluster.serviceNetwork` |
| `10.100.0.0/18` | the pods, `spec.cluster.podNetwork` |
| the network of the nodes, here `192.0.2.0/24` | the nodes, and the API address |
| the API endpoint, when it is a name | the kubelet asks it all the time |
| a registry or a server of your own | when it is not behind the proxy |

The networks above are k4all's defaults. If you chose others at the installation, write those.

## Set or change it on a node that runs

On each node, one after the other:

1. Write the values into the node's file:

   ```bash
   sudo yq -i '.spec.proxy.httpProxy = "http://proxy.example.com:3128"
     | .spec.proxy.httpsProxy = "http://proxy.example.com:3128"
     | .spec.proxy.noProxy = "127.0.0.1,localhost,.svc,.cluster.local,10.96.0.0/16,10.100.0.0/18,192.0.2.0/24"' /etc/k4all-config.yaml
   ```

2. Apply them. This restarts the network services of the node, not Kubernetes:

   ```bash
   sudo rm -f /opt/k4all/setup-proxy.done
   sudo /usr/local/bin/setup-proxy.sh
   ```

3. Restart what has to know it. The containers go on running:

   ```bash
   sudo systemctl restart crio kubelet
   ```

To take the proxy away, set the three values to `""` in step 1, and do steps 2 and 3.

The same fields in the ClusterConfig of the running cluster change nothing: k4all reads the file of the node.

## Look whether it works

The file that k4all writes has a line for each value, in capitals and in small letters:

```bash
sudo cat /etc/systemd/system.conf.d/proxy.conf
```

What CRI-O really has. No line means that it was not restarted since the change:

```bash
sudo cat /proc/$(pgrep -xo crio)/environ | tr '\0' '\n' | grep -i proxy
```

And a download through it:

```bash
sudo crictl pull docker.io/library/busybox:latest
```

## A proxy with a password

`http://user:password@proxy.example.com:3128` works as a value. The password is then readable for everybody who can log
in to the node. Use an account that can do nothing else.
