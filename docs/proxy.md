# A node behind a proxy

`spec.proxy` in `/etc/k4all-config.yaml` gives the services of a node an HTTP proxy: CRI-O, which downloads the
container images, the kubelet, and the timer of the upgrades. It is a setting of each node.

## What it does not reach

**The pods do not get the proxy**, and some of them download from the internet. When a proxy is the only way out of your
network, the nodes get their images, and these pods get nothing:

| What downloads | What is missing without it | Can it use a proxy? |
|---|---|---|
| the k4all-operator: the charts and manifests of the components, among others from GitHub | every component, and each update of one | yes, [by hand](#the-operator) |
| CDI: disk images for VMs, with Virtualization on | imports from a web server or a registry | yes, [by hand](#the-imports-of-disk-images) |
| a Job of the operator: the programs `virtctl` and, with Cilium, `cilium` | [these programs](#what-has-no-setting) on the node | no |

The other way is a direct one, for example a rule in the firewall that lets the nodes reach these addresses. They are
the `repo:`, `source:` and `sources:` lines of `/usr/local/share/k4all-release.yaml` on a node.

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

## The operator and CDI behind the proxy

The proxy of the nodes comes first: without it no pod gets its image. Then run the commands below once for the cluster,
with a `kubectl` that has admin rights. At a new installation, run those of the operator as soon as
`kubectl -n k4all-operator-system get deployment` shows it.

### The operator

1. Write the three variables on its Deployment. `NO_PROXY` is the whole list of [`noProxy`](#what-belongs-into-noproxy),
   with the network of the Services, of the pods and of the nodes:

   ```bash
   kubectl -n k4all-operator-system set env deployment/k4all-operator-controller-manager \
     HTTP_PROXY=http://proxy.example.com:3128 \
     HTTPS_PROXY=http://proxy.example.com:3128 \
     NO_PROXY=127.0.0.1,localhost,.svc,.cluster.local,10.96.0.0/16,10.100.0.0/18,192.0.2.0/24
   kubectl -n k4all-operator-system rollout status deployment/k4all-operator-controller-manager
   ```

   **Do not shorten the list.** The operator reaches the API server at its address in the network of the Services,
   `10.96.0.1`, so `.svc` and `.cluster.local` do not cover it. Without that network the operator asks the proxy for the
   API server, and does nothing any more. Its pod is `Running` and `Ready` all the same.

2. A minute later, look whether the new pod reaches the API server. This prints nothing when it does:

   ```bash
   kubectl -n k4all-operator-system logs deployment/k4all-operator-controller-manager | grep 'error retrieving lease'
   ```

3. Look at the components. The new pod tries again at once what failed before, and a download that still fails is in the
   message of its component:

   ```bash
   kubectl get releasemanifest k4all -o json |
     jq -r '.status.components | to_entries[] | select(.value.state == "Failed") | "\(.key): \(.value.message)"'
   ```

The variables stay when the operator updates itself. To take them away:

```bash
kubectl -n k4all-operator-system set env deployment/k4all-operator-controller-manager HTTP_PROXY- HTTPS_PROXY- NO_PROXY-
```

### The imports of disk images

CDI imports a disk image in a pod of its own, and has a setting for the proxy of these pods. Every account of the cluster
can read it, [a password in it too](#a-proxy-with-a-password):

```bash
kubectl patch cdi cdi --type merge -p '{"spec":{"config":{"importProxy":{
  "HTTPProxy": "http://proxy.example.com:3128",
  "HTTPSProxy": "http://proxy.example.com:3128",
  "noProxy": "127.0.0.1,localhost,.svc,.cluster.local,10.96.0.0/16,10.100.0.0/18,192.0.2.0/24"}}}}'
```

The operator keeps it when it updates CDI. An import that already hangs does not get it: delete its DataVolume, and
create it again. An import from a registry with `pullMethod: node` needs no setting, because CRI-O downloads that image.

To take it away:

```bash
kubectl patch cdi cdi --type merge -p '{"spec":{"config":{"importProxy":null}}}'
```

### What has no setting

The Job that downloads `virtctl`, and with Cilium the program `cilium`, asks for them without a proxy. With a proxy as
the only way out, that means:

- **The VMs and the network work.** The programs are missing on the node, or stay at their old version after an update.
  `virtctl` runs on any computer: download the version of KubeVirt that the cluster has from
  [its releases](https://github.com/kubevirt/kubevirt/releases).
- **The component `virtctl` or `cilium-cli` is `Failed`**, with a message like
  `job k4all-operator-system/k4all-binary-virtctl timed out after 5m0s`, and the ReleaseManifest is not `Ready`. An
  update of k4all that waits for its components stops in [HOLD](upgrade-stopped.md).
- **Other changes wait.** The operator tries again and again, and does nothing else for up to five minutes each time.

So tell the operator to leave the program alone. This is for `virtctl`, and the same works for `cilium-cli`:

```bash
kubectl patch releasemanifest k4all --type merge -p '{"spec":{"components":{"virtctl":{"management":"Unmanaged"}}}}'
```

This stays at an update of k4all. With `Managed` in its place the operator installs the program again.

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
in to the node, or read the operator's Deployment or the CDI resource in the cluster. Use an account that can do nothing
else.

**A password in `importProxy` works, and every account of the cluster can read it**, also the one that each pod has: CDI
copies the proxy into its `CDIConfig`, and has no field for a Secret. So take an account that is only for this proxy, never
the one of a person. If nobody else may see the password, leave it out of `importProxy`, and import from a registry with
`pullMethod: node`: the node downloads the image then, with its own proxy.
