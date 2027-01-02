# Before you leave an old release

For who runs a cluster on a release before v2.8.0: what to do by hand, and before which hop. A cluster on v2.8.0 or
later needs no step from this page. `k4all-upgrade status` says which release a node runs. A 2.x node without that
command is on v2.2.3 or older. A k4all 1.x cluster does not upgrade to 2.x: it is installed again, with a backup.

**These steps were not tried as a whole on clusters of those releases.** So first run `sudo k4all-backup.sh` on each
control plane, and copy the file from `/var/opt/k4all/backups/` to another machine. Only v2.0.0-beta1 has no such
script. Go one node at a time, and look after each step whether it worked. When something is not as this page says,
stop, and open an [issue](https://github.com/gpillon/k4all/issues).

## Stop before each step

**`k4all-upgrade run` asks once, and then does every hop up to the newest release.** It does not stop for the steps of
this page. And with the default settings the timer does the hops to a patch by itself, on Saturday at 02:30. So first
keep the timer away, on each node:

```bash
printf 'mode: manual\n' | sudo tee /etc/k4all-upgrade.yaml     # replaces the file; with settings of your own, change only "mode"
```

Then go in parts. `--to` stops at the end of a part. In Headlamp, choose that release as the target. All nodes finish
one part before the next part starts, the bootstrap node first in each one: see [From the command
line](upgrade-several-nodes.md#from-the-command-line). **After each part read the table below again**, with the release that
your nodes run then.

| From | Command | Before it |
|---|---|---|
| v2.0 to v2.2.3 | [the bridge](#the-bridge-from-v20-to-v223) | the steps for "at once" and for the bridge |
| v2.2.4 or v2.3.0 | `sudo k4all-upgrade run --to v2.4.0` | the steps for "each hop", v2.3.0 and v2.4.0 |
| v2.4.0 to v2.6.7 | `sudo k4all-upgrade run --to v2.7.0` | the steps for "each hop", for Cilium on the OVS bridge, and for the hop into v2.6.0 |
| v2.7.0 or v2.7.1 | `sudo k4all-upgrade run --to v2.7.8` | the steps for v2.7.2 |
| v2.7.2 to v2.7.8 | `sudo k4all-upgrade run` | the steps for v2.8.0 |

When a step of yours says **each hop**, go hop by hop: `sudo k4all-upgrade plan` shows the next release, and `run --to`
with that release goes there and not further.

Over SSH, start each part as a unit, with the same `--to`. A plain `run` from v2.7.8 or older stops when its session is
lost, and the node can stay NotReady:

```bash
sudo systemd-run --unit k4all-upgrade-run --collect /usr/local/bin/k4all-upgrade run --yes --to v2.4.0
journalctl -fu k4all-upgrade-run       # Ctrl-C ends the reading, not the hop
journalctl -u k4all-upgrade-resume     # after the reboot: "upgrade finished: ..."
```

**Without `--to` this command goes to the newest release and asks nothing.** The session is lost already? See [The
session was lost during a hop](#the-session-was-lost-during-a-hop).

Each hop leaves the images of the release before on the node. When the disk gets full, run `sudo crictl rmi --prune`
between two hops, while all pods are Running.

## The steps

Find your cluster in the first two columns. More than one line can be yours. What your cluster has, from a
control plane:

```bash
kubectl get clusterconfig k4all-cluster-config -o json | jq '.spec | {cni: .networking.cni.type, ha: .cluster.ha.type,
  virt: .features.virt.enabled, ovsBridge: .features.ovsBridge.enabled, ovsCni: .features.ovsCni.enabled}'
```

| You are on | And your cluster | Before | Do this |
|---|---|---|---|
| v2.0 to v2.3 | has kube-vip | **at once**, also before the bridge | [kube-vip on HA clusters](#kube-vip-on-ha-clusters) |
| before v2.7.4 | has Calico, firewalld on, and more than one node, and its pods do not reach each other | **at once** | [Calico with firewalld](#calico-with-firewalld-the-hop-into-v274) |
| v2.7.8 or older | had `features.ovsCni` on, and it was turned off | **at once**, before any reboot. After one most pods do not start, although the node says Ready | [Turned off: no new pod starts](networking.md#turned-off-no-new-pod-starts) |
| v2.7.2 to v2.7.8 | runs, and somebody changed its `networking.cni.type` | **at once**, before any reboot. No new pod starts | [A CNI change that stopped half way](networking.md#a-cni-change-that-stopped-half-way-on-v27x) |
| v2.7.1 or older | the same | **at once** | Do not reboot and do not upgrade. Open an [issue](https://github.com/gpillon/k4all/issues): the steps for v2.7.x do not work there |
| v2.6.5 or older | had Virtualization on, and it was turned off | **at once**, and before somebody turns it on again. The usual repair deletes the disks of the VMs | [issue 94](https://github.com/gpillon/k4all/issues/94), "Recovery" |
| v2.0 to v2.2.3 | any | any other release | [The bridge](#the-bridge-from-v20-to-v223) |
| v2.3.0 or older | has Cilium, also one of its own | the bridge. On v2.2.4 or v2.3.0 **at once** | [Cilium on Linux 7.3](#cilium-on-linux-73-the-bridge-into-v224) |
| v2.2.4 or older | has images without a registry in their name, such as `nginx:latest` | the hop into v2.3.0 | Write the registry into the name. From v2.3.0 a node looks for such an image only on docker.io |
| v2.3 or older | has a Service of its own on the NodePort 32323 | the hop into v2.4.0 | Delete it, or give it another port. Headlamp needs this one: see [Names and ports](networking.md#names-and-ports-the-components-take) |
| v2.3 or older | has Virtualization on, and you changed its StorageProfile | the hop into v2.4.0 | [Save the StorageProfile](#save-the-storageprofile-the-hop-into-v240) |
| v2.3 or older | any | the hop into v2.4.0 | Nothing. The routes are down for some minutes: [Traefik takes over](#traefik-takes-over-the-hop-into-v240) |
| before v2.6.4 | has KubeVirt, and one control plane with workers | **each hop**, and the bridge | [KubeVirt with one control plane](#kubevirt-with-one-control-plane-the-hop-into-v264) |
| v2.2.4 to v2.6.6 | is one node with VMs | **each hop** | Stop the VMs with `virtctl stop`, and start them after it. Each pod gets 30 seconds, then a VM is cut off as in a power cut |
| v2.4.0 to v2.6.6 | has pods that no controller owns | **each hop** with a ClusterUpgrade | Delete them, or make them again as a Deployment or a Job. The drain deletes them without a word |
| v2.2.4 or v2.3.0 | has a Cilium that k4all manages, and the OVS bridge | the hop into v2.4.0 | Look at the nodes after it: [Cilium on the OVS bridge](#cilium-on-the-ovs-bridge-the-hop-into-v264) |
| v2.4.0 or v2.5.0 | has a Cilium that k4all manages, and the OVS bridge | the next hop, also when all nodes are Ready | [Cilium on the OVS bridge](#cilium-on-the-ovs-bridge-the-hop-into-v264) |
| v2.6.0 to v2.6.3 | the same, and nodes that are not Ready after a reboot | the hop into v2.6.7 | [Cilium on the OVS bridge](#cilium-on-the-ovs-bridge-the-hop-into-v264) |
| v2.7.1 or older | any | the hop into v2.7.2, and each change of `spec.nodes`. From an older release stop on v2.7.0, and do it there | [kubelet's CRI endpoint](#kubelets-cri-endpoint-the-hop-into-v272) |
| v2.2.4 to v2.5.0 | has Cilium, and one control plane with workers | the hops into v2.3.0 and v2.6.0 | Look at the agents of the workers during it: [Cilium with one control plane](#cilium-with-one-control-plane-the-hop-into-v272) |
| v2.7.1 or older | has Cilium, and one control plane with workers | the hop into v2.7.2. Stop on v2.7.0, and do it there, not earlier | [Cilium with one control plane](#cilium-with-one-control-plane-the-hop-into-v272) |
| v2.7.6 or older | has a control plane with many pods that use a PVC | each hop that changes Kubernetes | Nothing. The hop can stop before its reboot, and nothing is lost: [etcd comes back too late](#etcd-comes-back-too-late-hops-into-v278-and-older) |
| v2.7.6 or older | has several control planes | each hop that changes Kubernetes, on the bootstrap node | Nothing. The hop can stop before its reboot, and nothing is lost: [another control plane answers](#another-control-plane-answers-hops-into-v278-and-older) |
| v2.7.8 or older | has keepalived | the hop into v2.8.0, when every node is on v2.7.8 | [keepalived](#keepalived-not-supported-from-v280) |
| v2.7.8 or older | has Cilium, MetalLB and a CiliumLoadBalancerIPPool | the hop into v2.8.0 | [Services without a class](#services-without-a-class-the-hop-into-v280) |
| v2.7.8 or older | any | the hop into v2.8.0 | "Before you upgrade" in the [notes of v2.8.0](release-notes/v2.8.0.md): a restore that failed in the past, a gate of KubeVirt, and more |

How a hop works: [upgrade-internals.md](upgrade-internals.md). When one stops: [upgrade-stopped.md](upgrade-stopped.md).

## The bridge: from v2.0 to v2.2.3

v2.0 to v2.2.3 have no `k4all-upgrade`. v2.2.4, the bridge, brings it. Go one node at a time: the bootstrap node, then
the other control planes, then the workers.

With Cilium, first do [Cilium on Linux 7.3](#cilium-on-linux-73-the-bridge-into-v224).

1. On the node, **before you drain it**:

   ```bash
   curl -fsSL https://github.com/gpillon/k4all/releases/latest/download/k4all-bridge.sh | sudo bash -s --
   ```

   It checks the node, and changes nothing when a check fails. Then it downloads the bridge for the next reboot. The
   pods go on. Typed twice, it says `a deployment is already staged` and changes nothing.

   The script of v2.8.2 and older stops on a control plane that is drained already, with `nodes not Ready: <node>`. Then
   run `kubectl uncordon <node>`, and start again. Do not use `--force` for it: that lets a node pass that is really not
   Ready.

2. Drain the node, from a control plane:

   ```bash
   kubectl drain <node> --ignore-daemonsets --delete-emptydir-data
   ```

3. On the node. The reboot waits until its last pods have ended, which can take some minutes:

   ```bash
   sudo systemctl reboot
   ```

4. Wait until `kubectl get nodes` says `Ready,SchedulingDisabled` for the node, and `sudo k4all-upgrade status` on it
   says `Release:   v2.2.4`. Then:

   ```bash
   kubectl uncordon <node>
   ```

5. Keep the timer away, on the node:

   ```bash
   printf 'mode: manual\n' | sudo tee /etc/k4all-upgrade.yaml
   ```

6. Go to the next node.

**On a single node** there is no drain. Run the command of step 1 with `--now` at its end, then do step 5. It stops the
pods and reboots at once. Each pod gets its own time to stop, between 30 and 300 seconds.

The operator can drive the hops from v2.4.0 on. When **every** node runs v2.4.0 or later, you can set `mode: managed` in
that file, and start the next upgrades in Headlamp.

## Cilium on Linux 7.3: the bridge into v2.2.4

v2.2.3 has Linux 7.0, and v2.2.4 has 7.3. Cilium 1.19.1, the one of v2.0 to v2.3.0, does not start there, and no older
one does. The pods of the node then have no network. [networking.md](networking.md#the-kernel-of-the-node-and-the-version-of-your-cilium)
says which versions start, and what of this was seen. So upgrade Cilium in the whole cluster **before the first node takes
the bridge**. From a control plane, look which version runs, and whether k4all manages it:

```bash
kubectl -n kube-system get ds cilium -o jsonpath='{.spec.template.spec.containers[?(@.name=="cilium-agent")].image}{"\n"}'
kubectl get releasemanifest k4all -o jsonpath='{.spec.components.cilium}{"\n"}'
```

- **The first line says `v1.17` or older**, as after a restore from k4all 1.4 to 1.7: go to 1.18 with the steps in
  [networking.md](networking.md#a-cilium-older-than-118-as-k4all-14-to-17-installed-it). 1.18.18 is enough for the bridge.
- **It says 1.18 or later, and the second line has `"management":"Unmanaged"`, or you installed Cilium yourself:** use the
  `helm` command of [networking.md](networking.md#the-kernel-of-the-node-and-the-version-of-your-cilium).
- **Otherwise k4all manages it.** Write the new version into the ReleaseManifest, and the operator upgrades Cilium. The hop
  into v2.4.0 goes on from there:

  ```bash
  kubectl patch releasemanifest k4all --type merge -p '{"spec":{"components":{"cilium":{"version":"1.19.8"}}}}'
  ```

Go on when the first command says the new version, `kubectl -n kube-system rollout status ds/cilium` ends without an
error, and all nodes are Ready. On a control plane `k4all-bridge.sh` checks the version too, in every namespace, and
stops before it changes anything when that Cilium does not start on Linux 7.3; on a worker it only says that it did not
check.

**The nodes are on v2.2.4 or v2.3.0 already, and Cilium does not start?** The operator can be without a network too. So,
when k4all manages Cilium, first run the `kubectl patch` above, and then in both cases the `helm` command. Without the
patch the operator would bring 1.19.1 back. A Cilium 1.17 or older cannot be repaired there.

Nobody has tried these steps on a cluster of these releases.

## kube-vip on HA clusters

On v2.0 to v2.3 the release manifest lists kube-vip as a component of the k4all-operator. When the operator applies it,
it writes `/etc/kubernetes/manifests/kube-vip.yaml` on one of the control planes, with the image alone and no settings.
kube-vip then exits, and the API address is gone. That happens about two minutes after the installation, and again with
each new version of kube-vip. So it has happened on most of these clusters.

**1. Keep the operator away from kube-vip**, on the bootstrap node. `--server` is for the case that the API address is
gone already:

```bash
sudo kubectl --kubeconfig /etc/kubernetes/admin.conf --server https://<bootstrap node IP>:6443 \
  patch releasemanifest k4all --type merge \
  -p '{"spec":{"components":{"kube-vip":{"management":"Unmanaged"}}}}'
```

It changes nothing where it is set already. The bridge sets it too, but not on a cluster that was installed with v2.2.4
or v2.3.0.

**2. Look at the file, on each control plane:**

```bash
sudo grep -c manager /etc/kubernetes/manifests/kube-vip.yaml
```

| It says | On v2.2.4 or v2.3.0 | On v2.2.3 or older |
|---|---|---|
| `0` | the operator wrote it: write it again, below | on the bootstrap node write it again, below. On another control plane delete it |
| `1` or more | it is right | it is right |
| `No such file` | write it, below | on the bootstrap node write it, below. On another control plane it is right: only the bootstrap node has kube-vip there |

**3. Write it again.** `<tag>` is the version of the image in the file that the operator wrote, such as `v1.0.1`. For a
node without the file, take the version from the control plane that has the operator's file. On v2.2.4 and v2.3.0 a
command writes the whole file, also while the API is away:

```bash
sudo k4all-upgrade kube-vip-manifest --write --version <tag>
```

On v2.2.3 or older write the file by hand, from the example. Fill in `ADDRESS` (`spec.cluster.ha.apiControlEndpoint` in
`/etc/k4all-config.yaml`), `INTERFACE` (`spec.cluster.ha.interface`; for `auto` the device of the default route,
`ip route show default`: `ovs-bridge` on a node with the OVS bridge) and `VERSION` (the tag). The kubelet starts
kube-vip as soon as the file changes. It takes one or two minutes.

**4. It worked** when this says `ok`:

```bash
curl -k https://<API address>:6443/readyz
```

The bridge stops on a node whose file is not right while the API address does not answer.

The example, for a bootstrap node:

```yaml
apiVersion: v1
kind: Pod
metadata:
  name: kube-vip
  namespace: kube-system
spec:
  containers:
  - name: kube-vip
    image: ghcr.io/kube-vip/kube-vip:VERSION
    imagePullPolicy: IfNotPresent
    args:
    - manager
    env:
    - name: vip_arp
      value: 'true'
    - name: port
      value: '6443'
    - name: vip_nodename
      valueFrom:
        fieldRef:
          fieldPath: spec.nodeName
    - name: vip_interface
      value: INTERFACE
    - name: vip_subnet
      value: '32'
    - name: dns_mode
      value: first
    - name: cp_enable
      value: 'true'
    - name: cp_namespace
      value: kube-system
    - name: svc_enable
      value: 'true'
    - name: lb_class_only
      value: 'true'
    - name: svc_leasename
      value: plndr-svcs-lock
    - name: vip_leaderelection
      value: 'true'
    - name: vip_leasename
      value: plndr-cp-lock
    - name: vip_leaseduration
      value: '15'
    - name: vip_renewdeadline
      value: '10'
    - name: vip_retryperiod
      value: '2'
    - name: address
      value: ADDRESS
    - name: prometheus_server
      value: :2112
    resources: {}
    securityContext:
      capabilities:
        add:
        - NET_ADMIN
        - NET_RAW
        drop:
        - ALL
    volumeMounts:
    - mountPath: /etc/kubernetes/admin.conf
      name: kubeconfig
  hostAliases:
  - hostnames:
    - kubernetes
    ip: 127.0.0.1
  hostNetwork: true
  volumes:
  - name: kubeconfig
    hostPath:
      path: /etc/kubernetes/super-admin.conf
```

A hop on v2.2.4 or v2.3.0 writes nothing here, and says so in `upgrade-message`: it does not know the version. What
k4all writes later, and when: [networking.md](networking.md#kube-vip-what-k4all-writes).

## Traefik takes over: the hop into v2.4.0

v2.4.0 replaces ingress-nginx with Traefik. During the manifest sync of that
hop the operator uninstalls ingress-nginx, then installs Traefik on the same
LoadBalancer IP (or the same host ports). The routes are down in between.
The operator (v0.5.0) removes ingress-nginx first, then goes through the
components in dependency order, one upgrade step each: Traefik comes after
the first step of the CNI and of cert-manager, and after MetalLB,
metrics-server, nmstate and TopoLVM. Plan for some minutes without routes.
The Traefik image ships with the node image, so Traefik does not wait on a
pull.

The settings move from `spec.ingress.nginx` to `spec.ingress.traefik`, with the
same values. On each node `k4all-migrate-config.sh` moves it in `/etc/k4all-config.yaml` at
the first boot of v2.4.0 (the file as it was stays in
`/etc/k4all-config.yaml.ingress-nginx.migrated`), and the k4all-operator
moves it in the ClusterConfig during the v2.4.0 sync. Until then Traefik
follows `spec.ingress.nginx`.

From v2.9.0 the ClusterConfig has no `spec.ingress.nginx`: see
[the settings of Traefik](networking.md#ingress-traefik).

## Save the StorageProfile: the hop into v2.4.0

The hop into v2.4.0 makes the class `topolvm-provisioner` again, and CDI then makes a new, empty StorageProfile. When
you changed the `spec` of that profile, save it before the hop. **Without this file there is no way back to your
settings.**

```bash
[ -s storageprofile-spec.json ] || \
  kubectl get storageprofile topolvm-provisioner -o json | jq '{spec}' > storageprofile-spec.json
cat storageprofile-spec.json      # your settings are in it. Empty? Do it again
```

After the hop, when the component `topolvm` is Installed and the class says `WaitForFirstConsumer`, put it back. Only
the `spec` goes back, not the whole object:

```bash
kubectl patch storageprofile topolvm-provisioner --type merge --patch-file storageprofile-spec.json
kubectl get storageprofile topolvm-provisioner -o jsonpath='{.spec}'      # shows them again
```

The clone strategy alone can also live on the class, where no
recreation loses it: CDI uses the class's annotation
`cdi.kubevirt.io/clone-strategy` (`copy`, `snapshot` or `csi-clone`)
when the profile's spec sets no `cloneStrategy`. Set it through
`componentOverrides.topolvm.values` after the v2.4.0 sync. The override's
`storageClasses` replaces the manifest's whole list, so build it from the
ReleaseManifest the cluster runs: a list copied from v2.3.0 would keep
the class Immediate. An annotation is changed in place, the class is not
recreated. The override then pins the list: compare it with the
ReleaseManifest's after a release that changes TopoLVM's
`storageClasses`.

```bash
kubectl get releasemanifest k4all -o json | jq '{spec:{componentOverrides:{topolvm:{values:{storageClasses:
  (.spec.components.topolvm.values.storageClasses
   | map(if .name == "topolvm-provisioner"
         then .storageClass.annotations["cdi.kubevirt.io/clone-strategy"] = "csi-clone" else . end))}}}}}' > topolvm-override.json
kubectl patch clusterconfig k4all-cluster-config --type merge --patch-file topolvm-override.json
```

## KubeVirt with one control plane: the hop into v2.6.4

Up to v2.6.3 KubeVirt's own pods run on control planes only, and their PodDisruptionBudgets let the last one of them not
go. So the drain of a cluster's only control plane never ends. That is the drain of the bridge too.

Let them run on workers. Do it **before each hop**, up to the one into v2.6.4 or later, and again after the hop into
v2.4.0, whose sync takes it back:

```bash
kubectl -n kubevirt patch deployment virt-operator --type strategic -p \
  '{"spec":{"template":{"spec":{"affinity":{"nodeAffinity":{"requiredDuringSchedulingIgnoredDuringExecution":null,"preferredDuringSchedulingIgnoredDuringExecution":[{"weight":100,"preference":{"matchExpressions":[{"key":"node-role.kubernetes.io/control-plane","operator":"Exists"}]}}]}}}}}}'
kubectl -n kubevirt patch kubevirt kubevirt --type merge -p \
  '{"spec":{"infra":{"nodePlacement":{"affinity":{"nodeAffinity":{"preferredDuringSchedulingIgnoredDuringExecution":[{"weight":100,"preference":{"matchExpressions":[{"key":"node-role.kubernetes.io/control-plane","operator":"Exists"}]}}]}}}}}}'
```

When you are too late, a hop from the command line stops in HOLD after 15 minutes, with the node cordoned. Run the two
commands, then `sudo k4all-upgrade clear-hold && sudo k4all-upgrade resume` on the control plane.

## Cilium on the OVS bridge: the hop into v2.6.4

The Cilium of v2.4.0 to v2.6.3 does not find the OVS bridge when its agent starts. An agent that started before the
bridge was there goes on, so the cluster looks healthy until the next reboot. Then the node is not Ready, and the agent
stops with `unable to determine direct routing device`.

- **On the way into v2.4.0** nobody has looked at this. The sync of that hop brings the new Cilium, and starts the
  agents again while the bridge is there. So look after the sync, before you go on to the next node:
  `kubectl get nodes`, and `kubectl -n kube-system get pods -l k8s-app=cilium`. When an agent stops with the line above,
  name the bridge at once.
- **On v2.4.0 or v2.5.0** the reboot of the next hop does that to a healthy node, and going back to the old image does
  not repair it. So name the bridge before that hop.
- **On v2.6.0 to v2.6.3** the hop into v2.6.7 repairs it by itself. But it does not start while a node is not Ready. So
  name the bridge when one is not.

On a control plane:

```bash
kubectl -n kube-system patch configmap cilium-config --type merge \
  -p '{"data":{"devices":"ovs-bridge","force-device-detection":"true"}}'
kubectl -n kube-system delete pod -l k8s-app=cilium
```

The second command restarts all agents at once: pods that run keep their network, and a new pod waits. It worked when
`kubectl get nodes` shows all nodes Ready.

## Cilium with one control plane: the hop into v2.7.2

Do this on v2.7.0 or v2.7.1, not earlier. On a cluster with Cilium, one
control plane and one or more workers, give Cilium the API server's endpoint before the hop into v2.7.2, whether a
ClusterUpgrade or `k4all-upgrade run` drives it. With kube-proxy
replacement on (k4all's default with Cilium) and no endpoint of their own,
the workers' Cilium agents lose the `kubernetes` Service whenever the only
API server restarts, and never find it again. Before the bootstrap node's
reboot the hop runs v2.7.1's tool and k4all-operator v0.6.1 (ADR-0004), so
nothing in v2.7.2 can heal it there. The hop can then hold in PRE_REBOOT:
`kubeadm upgrade apply` fails its preflight (`Job upgrade-health-check-…
did not complete in 1m0s`), because the Job's pod runs on a worker that
cannot reach the API server.

**The hops into v2.3.0 and v2.6.0 run kubeadm too**, and nobody has looked whether the same happens there. So look at
the agents of the workers during these hops: `kubectl -n kube-system get pods -o wide -l k8s-app=cilium`. When they stop
with `Kubernetes service is not ready`, reboot the workers.

On the bootstrap node of v2.7.0 or v2.7.1, as root, before the hop into v2.7.2:

```bash
# The API server's endpoint: kubeadm's controlPlaneEndpoint, else the server in admin.conf
EP=$(kubectl -n kube-system get configmap kubeadm-config -o jsonpath='{.data.ClusterConfiguration}' \
     | sed -n 's/^controlPlaneEndpoint: *//p' | tr -d "\"'")
[ -n "$EP" ] || EP=$(sed -n 's#^ *server: *https://##p' /etc/kubernetes/admin.conf | head -n 1)
HOST=${EP%:*}; PORT=${EP##*:}; [ "$HOST" != "$EP" ] || PORT=6443
HOST=${HOST#[}; HOST=${HOST%]}
echo "API server: $HOST, port $PORT"
for w in ds/cilium ds/cilium-envoy deploy/cilium-operator; do
  kubectl -n kube-system get "$w" >/dev/null 2>&1 || continue   # cilium-envoy only where it runs
  kubectl -n kube-system set env "$w" KUBERNETES_SERVICE_HOST="$HOST" KUBERNETES_SERVICE_PORT="$PORT"
  kubectl -n kube-system rollout status "$w" --timeout=10m
done
```

- `kubectl set env` changes every container of the pod template, the init
  containers too, and the Cilium pods roll once. Where the values are set
  already, it changes nothing.
- The values stay right through the hop: k4all-operator v0.7.0 sets the
  same through the chart (`k8sServiceHost` and `k8sServicePort`), and after the bootstrap node's reboot `k4all-upgrade`
  sets them where they are missing. Nothing to undo. At the sync the
  Cilium agents roll twice (the chart takes the values over, then Cilium
  1.20.5), cilium-envoy and cilium-operator once.
- **If the hop already holds** there (the workers' agents log `Kubernetes
  service is not ready`, their pods crash-loop): run the same commands, then
  `sudo k4all-upgrade clear-hold && sudo k4all-upgrade resume` on the
  bootstrap node. They work while the Service is down, because the kubelet
  does not use it. Rebooting the workers also brings the Service back.
- A single node, and a cluster with more than one control plane, do not
  need it.

## kubelet's CRI endpoint: the hop into v2.7.2

**Before the hop into v2.7.2, and before each change of `spec.nodes` on v2.7.0 or v2.7.1**, write this file on each
node, as root. It changes nothing where the file names the socket already, and needs no restart:

```bash
f=/var/lib/kubelet/instance-config.yaml
grep -qs '^containerRuntimeEndpoint: *"\?unix://' "$f" \
  || printf 'containerRuntimeEndpoint: "unix:///var/run/crio/crio.sock"\n' > "$f"
```

Nodes that were installed or joined from an ISO of v2.6.0 or later have the file
([#185](https://github.com/gpillon/k4all/issues/185)). On another node, for example one that was restored from 1.x, the
kubelet can fail to start after such a change, and on a single node the API server is down.

**When the kubelet of a node fails that way**, after a change of the node settings on v2.7.0 or v2.7.1 or a kubeadm run
of your own, on that node as root:

```bash
cp -pn /var/lib/kubelet/config.yaml /var/lib/kubelet/config.yaml.before-cri-fix
cp -pn /var/lib/kubelet/instance-config.yaml /var/lib/kubelet/instance-config.yaml.before-cri-fix
sed -i 's#^containerRuntimeEndpoint: ""$#containerRuntimeEndpoint: unix:///var/run/crio/crio.sock#' /var/lib/kubelet/config.yaml
printf 'containerRuntimeEndpoint: "unix:///var/run/crio/crio.sock"\n' > /var/lib/kubelet/instance-config.yaml
systemctl restart kubelet
```

The API server comes back within a minute. `cat /var/lib/kubelet/instance-config.yaml` then names the socket.

**Why.** kubeadm 1.36 keeps the node's CRI socket in
`/var/lib/kubelet/instance-config.yaml`, and patches it into
`/var/lib/kubelet/config.yaml` each time it writes that file: `kubeadm
upgrade apply`, `kubeadm upgrade node`, and the node-settings rollout's
`kubeadm upgrade node phase kubelet-config`. On a node without the file, a
node restored from 1.x for example, kubeadm makes it from
`--container-runtime-endpoint` in `/var/lib/kubelet/kubeadm-flags.env`.
Where that names none, it writes `containerRuntimeEndpoint: ""` into both
files. At its next start kubelet then looks for containerd's socket
(`validate CRI v1 runtime API for endpoint
"unix:///run/containerd/containerd.sock"`) and fails in a loop, while CRI-O
runs: no static pod starts, and on a single node the API server is down.

**What k4all does by itself:**

- **After the reboot.** From v2.7.2, `k4all-upgrade resume --boot` checks
  the endpoint first, at every boot of every node that has taken a hop
  (`k4all-upgrade-resume.service` runs wherever
  `/var/lib/k4all/upgrade/state.json` exists), whatever state the hop is in.
  When kubelet has none (neither in `config.yaml` nor as
  `--container-runtime-endpoint` in `kubeadm-flags.env`,
  `/etc/sysconfig/kubelet` or a drop-in of `kubelet.service`) and CRI-O's
  socket `/run/crio/crio.sock` exists, it writes
  `unix:///var/run/crio/crio.sock` into `config.yaml`, and into
  `instance-config.yaml` when that has no endpoint, then restarts kubelet.
  It copies each file it changes next to it first, as
  `<file>.before-cri-fix-<time>`. The journal of `k4all-upgrade-resume`
  says `kubelet CRI endpoint repaired: …`, or a `WARNING: kubelet CRI
  endpoint …` line when it could not; the boot's resume goes on either way.
  kubelet's own journal shows one failed start at that boot, just before the
  repair: that is the failure it repairs.
  This runs after the reboot, so the hop into v2.7.2 already has it
  (ADR-0004).
- **Before kubeadm.** From the tool of v2.7.2 (the hops that start from
  v2.7.2, and the node-settings rollout), `k4all-upgrade` writes
  `instance-config.yaml` where kubeadm would write an empty one: the file is
  missing and `kubeadm-flags.env` names no endpoint (where it names one,
  kubeadm moves it into the file itself), or the file's endpoint is empty.
  It writes the endpoint kubelet runs with, else CRI-O's socket, and logs
  `kubelet CRI endpoint: wrote /var/lib/kubelet/instance-config.yaml with …
  before kubeadm (…)`.

## Calico with firewalld: the hop into v2.7.4

Before v2.7.4 nothing puts Calico's interfaces into a zone of firewalld. On a cluster of more than one node, with
firewalld on, pods on different nodes then do not reach each other, the pods of a node without coredns have no DNS, and
Rook stays at `Configuring Ceph Mons`. Nobody has seen this with Cilium, and nobody has looked for it there.

The hop into v2.7.4 or later repairs a node. Two nodes reach each other's pods when both are repaired. To do it before,
on each node:

```bash
zone=$(sudo firewall-cmd --get-default-zone)
for i in cali+ vxlan.calico; do
  sudo firewall-cmd --permanent --zone="$zone" --add-interface="$i"
  sudo firewall-cmd --zone="$zone" --add-interface="$i"
done
```

It interrupts nothing. Back: the same with `--remove-interface`.

## etcd comes back too late: hops into v2.7.8 and older

On one node with many PVCs, a hop that changes Kubernetes can stop before its reboot. `sudo k4all-upgrade status` says:

```text
HOLD:      upgrade apply failed (rc 1, output in /var/lib/k4all/upgrade/logs/kubeadm-<time>.log): ... fatal error creating etcd client: error syncing endpoints with etcd: context deadline exceeded ...
```

**Nothing is lost.** etcd came back, only later than kubeadm waits. The node runs the old release with the old
Kubernetes. But when a ClusterUpgrade (Headlamp) started the hop, the node is still cordoned: a pod that is made again
stays Pending. In a hop of `k4all-upgrade run` or of the timer the node is not cordoned yet.

`clear-hold` and `resume` alone run the same kubeadm again, twice at most. That can work, and it can stop the same way.
Each try takes etcd, and so the API, away for about two minutes.

### Back to normal work first

When you cannot go on now, uncordon the node:

```bash
kubectl get nodes                # SchedulingDisabled: it is cordoned
kubectl uncordon <node>
```

On a single node you can leave it so. While the HOLD is there, nothing starts the hop again: not the timer, not the
k4all-operator. With more nodes give the hop up instead: a hop that goes on does not drain the node again.

To give the hop up, on the node:

1. Keep the timer away. In mode auto it starts the same hop again, at its next pass inside the window. Leave this out
   when `status` says `mode=managed`:

   ```bash
   printf 'mode: manual\n' | sudo tee /etc/k4all-upgrade.yaml     # replaces the file; with settings of your own, change only "mode"
   ```

2. Forget the hop. This does not uncordon the node. The downloaded image does no harm: a normal reboot does not boot it.

   ```bash
   sudo k4all-upgrade clear-hold --abandon
   ```

3. When a ClusterUpgrade started the hop, take its target away. **Stop** in Headlamp does the same. The k4all-operator
   then uncordons the node, if it had cordoned it:

   ```bash
   kubectl patch clusterupgrade k4all --type merge -p '{"spec":{"targetRelease":""}}'
   ```

4. `kubectl get nodes` says `Ready`, without `SchedulingDisabled`. If not, run `kubectl uncordon <node>`.

### Finish the upgrade

Two commands finish it: a kubeadm that leaves etcd alone, then the hop itself. **They are only for a hop in which etcd
keeps its version, after a run that has renewed etcd's certificates.** Look at both first, on the node:

```bash
V=$(sudo jq -r .hop.kubernetes /var/lib/k4all/upgrade/state.json)
echo "$V"        # the Kubernetes of the hop, such as 1.36.8. It is null after you gave the hop up: see below
K=/var/lib/k4all/upgrade/bin/kubeadm-$V

kubectl get --raw /readyz; echo
sudo grep 'image:' /etc/kubernetes/manifests/etcd.yaml                              # the etcd that runs
sudo "$K" config images list --kubernetes-version "v$V" | grep etcd                 # the etcd of the new Kubernetes
sudo "$K" certs check-expiration | grep '^etcd-'
```

When `V` is `null`, take the version from `sudo k4all-upgrade plan`. The line of the hop has it, for example
`Kubernetes 1.36.8`. Then type `V=1.36.8`, and the lines from `K=` on again.

| Look at | Go on when |
|---|---|
| `/readyz` | it says `ok` |
| the two lines with `etcd:` | both end with the same version, such as `3.6.8-0` |
| `etcd-server`, `etcd-peer` and `etcd-healthcheck-client` | each expires one year after the day of the HOLD. `etcd-ca` does not count |

**When one of them is not so, stop.** Go back to normal work as above, and open an
[issue](https://github.com/gpillon/k4all/issues).

**1. Make a backup**, and copy the file from `/var/opt/k4all/backups/` to another machine:

```bash
sudo k4all-backup.sh
```

**2. Run kubeadm without etcd.** The API goes away for a moment. It worked when kubeadm says `SUCCESS!`:

```bash
sudo "$K" upgrade apply "v$V" --yes --etcd-upgrade=false
```

When your session is lost, set `V` and `K` again, and run the same command again. When kubeadm fails, stop, and open an
issue with what it said.

**3. Go on with the hop. This reboots the node:**

```bash
sudo k4all-upgrade clear-hold
sudo systemd-run --unit k4all-upgrade-run --collect /usr/local/bin/k4all-upgrade resume
journalctl -fu k4all-upgrade-run       # Ctrl-C ends the reading, not the hop
```

The hop does not restart etcd again before its reboot. **`resume` also does the hops that `status` shows after
`Then:`.** Look for their steps on this page first.

**You gave the hop up, or the node was rebooted since the HOLD?** Then the hop has to start from its beginning, because
a reboot drops the downloaded image. In place of step 3:

```bash
sudo k4all-upgrade clear-hold --abandon      # only when the HOLD is still there
sudo systemd-run --unit k4all-upgrade-run --collect /usr/local/bin/k4all-upgrade run --yes --to v2.7.8
```

Or start it in Headlamp, instead of the second command. When the page says that the hop was abandoned, press **Retry**.

**What was tried:** step 2, then `clear-hold` and `resume` typed in the session, worked on one real node, alone in its
cluster, from v2.7.6 to v2.7.8, with the HOLD still there. Nobody has tried to give the hop up at this HOLD on a real
node, or to finish it after that. Nobody has tried the commands for another hop, or on a cluster with more than one
control plane.

### Look at it afterwards

```bash
sudo k4all-upgrade status                                     # Release: v2.7.8, and no HOLD
kubectl get nodes                                             # Ready, v1.36.8, no SchedulingDisabled
kubectl get pods -A --field-selector status.phase=Pending     # no pod stays here
kubectl -n kube-system get pods -l tier=control-plane \
  -o 'custom-columns=NAME:.metadata.name,IMAGE:.spec.containers[0].image'     # v1.36.8, and etcd as before
sudo kubeadm certs check-expiration                           # about one year for each certificate
```

If you changed the mode, put yours back in `/etc/k4all-upgrade.yaml`.

### Which hops can meet it

Each hop that changes Kubernetes, because kubeadm then restarts etcd:

| Hop | Kubernetes | etcd | The two commands |
|---|---|---|---|
| v2.2.4 to v2.3.0 | 1.35.6 to 1.35.10 | stays 3.6.6 | not tried |
| v2.5.0 to v2.6.0 | 1.35.10 to 1.36.6 | **3.6.6 to 3.6.8** | **not for this hop**: they would leave the old etcd. Open an [issue](https://github.com/gpillon/k4all/issues) |
| v2.7.0 or v2.7.1 to v2.7.2 | 1.36.6 to 1.36.7 | stays 3.6.8 | not tried. First do [kubelet's CRI endpoint](#kubelets-cri-endpoint-the-hop-into-v272) |
| v2.7.2 to v2.7.6, into v2.7.7 or v2.7.8 | 1.36.7 to 1.36.8 | stays 3.6.8 | worked from v2.7.6 to v2.7.8 |

A cluster on v2.7.7 or later does not meet it: all releases from v2.7.7 to v2.8.5 have Kubernetes 1.36.8, and from v2.8.5
the tool gives kubeadm 10 minutes for etcd.

**Why.** When the API server gets a new version, kubeadm renews etcd's certificates, restarts etcd, and waits two
minutes for it. The kubelet starts the new etcd only when the volumes of the old one are gone. Before that it asks the
API server about each PVC on the node, and the API server waits for etcd. With many PVCs this takes longer than two
minutes ([#544](https://github.com/gpillon/k4all/issues/544)).

## Another control plane answers: hops into v2.7.8 and older

On a cluster with several control planes, a hop that changes Kubernetes can stop on the bootstrap node, before its reboot.
`sudo k4all-upgrade status` says:

```text
HOLD:      apiserver reports 1.36.7 after kubeadm upgrade apply v1.36.8
```

**Nothing is wrong, and nothing is lost.** `kubeadm` ended well. The tool then asked the API address of the cluster for its
version. `kubeadm` had just restarted the API server of this node, so the address can be at another control plane, which
keeps the old version until its own hop. The other nodes are not touched. After a ClusterUpgrade the node is still
cordoned.

1. Look where the address is. The first command shows it, the second one the node that has it, with kube-vip:

   ```bash
   sudo grep server: /etc/kubernetes/admin.conf
   kubectl -n kube-system get lease plndr-cp-lock -o jsonpath='{.spec.holderIdentity}{"\n"}'
   ```

2. When it is the node with the HOLD, go on, on that node. `kubeadm` does not run again. **This reboots the node:**

   ```bash
   sudo k4all-upgrade clear-hold
   sudo systemd-run --unit k4all-upgrade-run --collect /usr/local/bin/k4all-upgrade resume
   journalctl -fu k4all-upgrade-run       # Ctrl-C ends the reading, not the hop
   ```

3. When it is another node, the hop would stop again at the same place, as often as you try. k4all has no command that
   moves the address. Go [back to normal work](#back-to-normal-work-first), and open an
   [issue](https://github.com/gpillon/k4all/issues) when the address stays there.

With a load balancer of your own in front of the control planes there is no lease, and each try can reach another one: do
step 2 again.

**What was tried:** the lab has seen the HOLD, from v2.7.6 to v2.7.7. That the hop goes on when the address is back comes
from the code: nobody has tried it on a real cluster.

The same hops as [above](#which-hops-can-meet-it) can meet it. A cluster on v2.7.7 or later does not: all releases from
v2.7.7 to v2.8.5 have Kubernetes 1.36.8, and from v2.8.5 the tool asks the API server of its own node.

## keepalived: not supported from v2.8.0

From v2.8.0 k4all has no keepalived: `spec.cluster.ha.type` is `none` or
`kubevip`. A cluster whose API address keepalived holds moves it to kube-vip
before its hop into v2.8.0:
<https://github.com/gpillon/k4all/wiki/Keepalived-to-kube-vip> has the steps.
They need every node on v2.7.7 or v2.7.8.

From v2.7.8 the preflight of a hop into v2.8.0 or a later release looks for
keepalived, and the hop does not start while the node finds it:

| Where | Read by |
|---|---|
| `spec.cluster.ha.type: keepalived` in the ClusterConfig | the bootstrap node and the control planes (it needs `admin.conf`) |
| the same key in the node's own `/etc/k4all-config.yaml` | every node |
| the `keepalived` unit, enabled or active (`systemctl is-enabled keepalived`, `systemctl is-active keepalived`) | every node |

`/etc/keepalived/keepalived.conf` is not read: the package ships one on every
node. Hops inside 2.7 are never stopped.

This is not a HOLD, and it needs no `clear-hold`. Nothing is downloaded and
nothing on the node changes. The reason, with what was found and the link, is
in `k4all-upgrade status` (`Waiting:`) and in the Node's `upgrade-message`
(`waiting: …`), next to `upgrade-phase: PREFLIGHT`. The node looks again at
every try, as for a hop that waits for another node (see
[From the command line](upgrade-several-nodes.md#from-the-command-line)): `k4all-upgrade run`
says why and exits with 3, the timer tries again inside the window, the agent
every minute. Once the ClusterConfig and the node's file no longer say
`keepalived` and the unit is disabled and stopped, the hop starts by itself.

- In a ClusterUpgrade the bootstrap node goes first, and the operator has
  cordoned and drained it before its agent looks. It waits in PREFLIGHT, still
  cordoned, and no other node starts. The Upgrades page says that the node is
  upgrading (`PREFLIGHT`); the reason is on the Node, and on its page in
  Headlamp. Once the API address is on kube-vip the upgrade goes on.
- A worker cannot read the ClusterConfig, and keepalived never ran on it: a
  worker whose own file does not say `keepalived` is not stopped by itself.
  The bootstrap node and the control planes are, and they go first: a
  ClusterUpgrade stops at the bootstrap node, and by hand you move them
  before the workers, as always.

What v2.8.0 does with what is left of keepalived:

- **The package is not in the image.** `/etc/keepalived/keepalived.conf` stays
  on a node where the install changed it (bootc keeps the changed files of
  `/etc`), and goes with the package where nobody did. Nothing reads it: you
  can delete it. A `keepalived.service` still enabled in `/etc/systemd/system`
  points at a unit that is gone: systemd skips it, and nothing holds the API
  address on that node but kube-vip.
- **A new install refuses it.** The installer does not offer keepalived, a
  kickstart with `--ha=keepalived` or `cluster.ha.type: keepalived` stops with
  a kickstart error, and a node whose `/etc/k4all-config.yaml` says it stops
  at its first boot, before `kubeadm init`, and says why at the login prompt
  (the log: `journalctl -u fck8s-k8s-setup-ph3`). A file that gets it after
  that step is refused by the one that creates the ClusterConfig
  (`fck8s-operator-deploy`).
- **A backup of a cluster with keepalived is not restored.** When the node
  config in the backup says `ha.type: keepalived`, the installer does not
  offer its restore, and the first boot restores nothing, makes no new
  cluster and says why at the login prompt. If the backup on this node is the
  only copy, first copy it to another place. Then restore it with the
  k4all v2.7.8 ISO, move the API address to kube-vip there and make a new
  backup. A `keepalived.conf` in the backup does not count: a cluster moved to
  kube-vip restores as usual, without that file. To install a new cluster
  instead, delete the archive in `/var/opt/k4all/restore` and reboot.

## Services without a class: the hop into v2.8.0

From v2.8.0 a Service of type LoadBalancer without a class is MetalLB's, while
k4all runs MetalLB: see
[LoadBalancer addresses](networking.md#loadbalancer-addresses-from-the-control-plane).

- **Before the upgrade, look for Services without a class that use a
  CiliumLoadBalancerIPPool.** They end with no address
  (`EXTERNAL-IP <pending>`). If the first command shows no pool, there is
  nothing to do. The second lists the Services without a class:

  ```bash
  kubectl get ciliumloadbalancerippools
  kubectl get svc -A -o json | jq -r '.items[] | select(.spec.type == "LoadBalancer" and .spec.loadBalancerClass == null) | "\(.metadata.namespace)/\(.metadata.name)"'
  ```

- Give such a Service a MetalLB IPAddressPool, with an L2Advertisement for
  it. `k4all-ingress-pool` does not do: it serves only Services that ask for
  its address. Or delete the Service and create it again with
  `loadBalancerClass: io.cilium/l2-announcer`, which needs
  `networking.cni.cilium.l2announcements: true` and works on the old release
  too. The class cannot be added to an existing LoadBalancer Service.
- If you missed one: it stays `<pending>` after the upgrade until you do one
  of the two. While MetalLB has no pool at all, no Event says why.

## What an older `k4all-upgrade` does otherwise

The pages about upgrades describe the tool of v2.8.0 and later. Up to the reboot of a hop, the tool of the release
that the node leaves does the work:

| The hop starts on | What is different |
|---|---|
| v2.7.8 or older | A lost SSH session stops it: see [below](#the-session-was-lost-during-a-hop). A HOLD of the checks before the hop does not end by itself: repair the cause, then `sudo k4all-upgrade clear-hold` and `sudo k4all-upgrade resume`. `status` does not say that a tool was stopped. No old image is removed after a hop: use `sudo crictl rmi --prune`, when all pods are Running |
| v2.7.1 or older | It does not look at the check of the k4all-operator, nor at a full thin pool under `/sysroot` or `/var`: look with `sudo lvs -a`. On the bootstrap node, after a HOLD in the step `PRE_REBOOT`, `resume` can leave out a `kubeadm` that did not end, because `kubeadm-config` names the new version already. No way around it was tried, so ask in an [issue](https://github.com/gpillon/k4all/issues) before you go on |
| v2.6.6 or older | Each pod gets 30 seconds before the reboot, whatever it asks for. A pod that no controller owns stops the hop only at the drain, when the node is cordoned already. With a ClusterUpgrade it is deleted |
| v2.6.5 or older | It does not look for a PodDisruptionBudget that allows no disruption, so a drain can go on until its timeout: see [Drains that never end](upgrade-drains.md#drains-that-never-end). Before a hop it does not compare a plan that it saved with the published graph |

## The session was lost during a hop

This is for a hop that starts on v2.7.8 or older, the hop into v2.8.0
included: the tool of the release the node leaves does the work before the
reboot, and it dies with the SSH session it was typed in. A hop started with
`systemd-run`, as [above](#stop-before-each-step), goes on without the session.

**1. Is the tool still running?** On the node, without `sudo`:

```bash
pgrep -af 'k4all-upgrade (run|resume)'
```

A line means that it runs: do nothing and look again later. No output means
that nothing runs. Do not look at the units with `systemctl is-active`: they
are `inactive` too while a hop typed in a terminal goes on well. This does not
see a hop that the timer or the k4all-operator started; those need no
session.

**2. Where did it stop?**

```bash
sudo k4all-upgrade status
sudo bootc status --json | jq .status.staged    # null: no downloaded image waits
```

A healthy hop also shows `phase REBOOT` for a while, so do step 1 first. A
staged image is an object with the new release (`"version"`) and
`"downloadOnly": true`. The node can still show Ready for about a minute after
the tool stopped.

| `status` shows | The staged image | Do this |
|---|---|---|
| a phase before REBOOT (`STAGE`, `PRE_REBOOT`...), no HOLD | any | A below |
| `phase REBOOT`, no HOLD, and the node is NotReady, or it soon will be | not `null` | B below |
| `HOLD: the node rebooted but is still on <old release>` | not `null`: the node did **not** reboot, the message is wrong | B below |
| the same HOLD, or `phase REBOOT` on the old release | `null`: the node was rebooted by hand, and that dropped the image | C below |

**A. Go on.** As a unit, so that this session does not matter either:

```bash
sudo systemd-run --unit k4all-upgrade-run --collect /usr/local/bin/k4all-upgrade resume
journalctl -fu k4all-upgrade-run
```

A download that was going on did not stop: bootc runs it in a unit of its own,
and `resume` waits for it.

**B. Do the reboot that the tool did not reach.** The kubelet is stopped, the
containers still run, and the new image is ready. Do not run `resume` here, and
do not use `systemctl reboot`: it drops the image.

```bash
sudo bootc upgrade --from-downloaded --apply
```

It prints `Staged deployment will now be applied on reboot`, and the node
reboots at once into the new release. `k4all-upgrade-resume` then ends the hop.
Follow it with `journalctl -fu k4all-upgrade-resume`, up to `upgrade finished:`
and the release. If `status` still shows the HOLD after the boot:

```bash
sudo k4all-upgrade clear-hold    # "cannot read Node ...: connection refused" does no harm here
sudo k4all-upgrade resume
```

With this command the shutdown stops the pods, not the tool, so they do not
get the order and the times of a normal hop. The tool's own reboot step also
resets the kubelet's CPU state when it must, and this command does not. That
matters only for a hop that changes Kubernetes, on a node with
[dedicated CPUs](node-settings.md#dedicated-cpus-for-vms). The hop from v2.7.8 to v2.8.0
does not change Kubernetes.

**C. Start the hop again.** The node is healthy on the old release:

```bash
sudo k4all-upgrade clear-hold --abandon
sudo k4all-upgrade plan          # offers the hop again
kubectl get nodes                # on a control plane
```

If the node shows `SchedulingDisabled`, the hop had drained it. Undo that
first, on a control plane:

```bash
kubectl uncordon <node>
kubectl label node <node> k4all.magesgate.com/draining-
```

Then start the hop as a unit, as [above](#stop-before-each-step). The second download is
short: most of the image is still on the disk.
