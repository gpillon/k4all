# A cluster behind a proxy

An HTTP proxy is set in two places, with the same three fields, `spec.proxy`:

| Where | For what |
|---|---|
| the file `/etc/k4all-config.yaml` of **each node** | the services of that node: CRI-O, which downloads the container images, the kubelet, and the timer of the upgrades |
| the ClusterConfig, **once for the cluster**, from v2.8.6 | what runs in the cluster: the k4all-operator, which downloads the charts and manifests of the components; its Jobs, which download the programs `virtctl` and, with Cilium, `cilium`; and, with Virtualization on, CDI's imports of disk images |

A proxy that the [installation](#set-it-at-the-installation) of the first node gets is in both: k4all makes the
ClusterConfig from the file of that node. After that each place is changed by itself.

## What it does not reach

- **Your own pods, and the add-ons** do not get the proxy. Cloister's boot server has
  [a setting of its own](https://github.com/kalik1/cloister/blob/main/docs/bare-metal.md#room-and-downloads).
- **A machine that waits in Cloister** and becomes a node of this cluster gets none:
  it needs [a direct way to the registry](add-and-remove-nodes.md#make-a-machine-that-waits-a-node-of-this-cluster).
- **A command that you run in a shell** does not have the proxy either.

The other way is a direct one, for example a rule in the firewall that lets the nodes reach the addresses of the
downloads. They are the `repo:`, `source:` and `sources:` lines of `/usr/local/share/k4all-release.yaml` on a node.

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

At its first boot the node writes the proxy before it starts Kubernetes. From v2.8.5 this one also wins over the proxy of a
backup that you restore: see [the settings after a restore](upgrade-reinstall.md#the-settings-of-the-cluster-after-a-restore).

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

The file of a node needs all of them. In the ClusterConfig the operator adds what is missing of them: `localhost`, the names
and networks of the Services and the pods, the networks of the nodes (the /24 of each node's address) and the API endpoint.
A registry or a server of your own has to be in both.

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

The nodes read only their file. What runs in the cluster has [its own place](#set-or-change-it-for-the-cluster).

## Set or change it for the cluster

The proxy of the nodes comes first: without it no pod gets its image. Then, once for the cluster, with a `kubectl` that
has admin rights:

```bash
kubectl patch clusterconfig k4all-cluster-config --type merge -p '{"spec":{"proxy":{
  "httpProxy": "http://proxy.example.com:3128",
  "httpsProxy": "http://proxy.example.com:3128",
  "noProxy": ""}}}'
```

Nearly every download is `https`, so `httpsProxy` is the one that counts. Its value begins with `http://` with most proxies.
Nothing restarts, and no component is applied again for it, except CDI. To take the proxy away, set the three values to `""`.

A download that fails is in the message of its component, with the host of the proxy that it went through:

```bash
kubectl get releasemanifest k4all -o json |
  jq -r '.status.components | to_entries[] | select(.value.state == "Failed") | "\(.key): \(.value.message)"'
```

**The proxy has to be right before an update of k4all.** With one that does not work, or is not there any more, the
components of the new release are `Failed`, and the update stops in [HOLD](upgrade-stopped.md). What runs goes on. This shows
what the cluster has:

```bash
kubectl get clusterconfig k4all-cluster-config -o jsonpath='{.spec.proxy}{"\n"}'
```

### The imports of disk images

CDI imports a disk image in a pod of its own. The operator writes the proxy into CDI's setting for these pods,
`spec.config.importProxy` of the resource `cdi`. An import that already hangs does not get it: delete its DataVolume, and
create it again. An import from a registry with `pullMethod: node` goes through the proxy of the node, because CRI-O
downloads that image.

A proxy that you write there yourself stays, and the operator adds nothing to it. So the imports can have another proxy than
the rest:

```bash
kubectl patch cdi cdi --type merge -p '{"spec":{"config":{"importProxy":{
  "HTTPProxy": "http://proxy2.example.com:3128",
  "HTTPSProxy": "http://proxy2.example.com:3128",
  "noProxy": "127.0.0.1,localhost,.svc,.cluster.local,10.96.0.0/16,10.100.0.0/18,192.0.2.0/24"}}}}'
```

With `"importProxy":null` the operator writes the one of the ClusterConfig again.

### What you set by hand up to v2.8.5

Before v2.8.6 the operator does not read `spec.proxy` of the ClusterConfig, and the proxy of the operator and of CDI is set
by hand. After the update to v2.8.6:

- **The variables `HTTP_PROXY`, `HTTPS_PROXY` and `NO_PROXY` on the operator's Deployment** count only while the
  ClusterConfig has no proxy, and its Jobs do not get them. Set the proxy in the ClusterConfig, and then take them away:

  ```bash
  kubectl -n k4all-operator-system set env deployment/k4all-operator-controller-manager HTTP_PROXY- HTTPS_PROXY- NO_PROXY-
  ```

- **An `importProxy` of CDI** stays as you wrote it.
- **`virtctl` or `cilium-cli`, when you set it to `Unmanaged`** because its download had no proxy: give it back to the
  operator, and it installs the program.

  ```bash
  kubectl patch releasemanifest k4all --type merge -p '{"spec":{"components":{"virtctl":{"management":"Managed"}}}}'
  ```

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

`http://user:password@proxy.example.com:3128` works as a value, in both places. The password is no secret then:

| Where it stands | Who can read it |
|---|---|
| the files of a node | who can log in to the node |
| the ClusterConfig | who may read it |
| the Jobs of the operator and their pods, in `k4all-operator-system` | who may read Jobs or pods there |
| with Virtualization on, the resource `cdi` and the `CDIConfig` | **every account of the cluster, also the one that each pod has** |

CDI copies the proxy of its imports into the `CDIConfig`, and has no field for a Secret. So take an account that is only for
this proxy, never the one of a person. The component `cdi` in the ReleaseManifest says so as long as its proxy has a
password.

If nobody else may see the password, [write an `importProxy` yourself](#the-imports-of-disk-images) that has none, and import
from a registry with `pullMethod: node`: the node downloads the image then, with its own proxy.
