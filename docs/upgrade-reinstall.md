# A node that is installed again

A node that is installed again gets its place back from a backup, or joins the cluster as a new one. This page is for the
moment when one of the two stops. The reason is at the login prompt of the console, at SSH logins, and in
`sudo k4all-upgrade status`, as `Install:   STOPPED: …`.

## The backup during the installation (from v2.8.3)

The installer copies the backups of all disks into its memory, the newest first,
because their disk may be formatted. Its page offers a restore only for a
backup that it could copy whole. For another one it says why not, for example
that there is not enough free memory. When the chosen backup cannot be copied to
the new system at the end, the installer says so and asks whether to go on. The
copy in memory may then be the only one, and it is gone when the machine
restarts: the message says where it is, so that you can save it before you
answer. The node has to be installed again to restore it.

Before v2.8.3 the installer said nothing in these cases, and the node was set up
as a new one ([#427](https://github.com/gpillon/k4all/issues/427)). Keep a copy
of the backup on another machine or on a USB stick before you install a node
again. From v2.8.5 only root can read a backup, so `scp` as the user `core` is
refused. Copy it from your machine with
`ssh core@NODE sudo cat /var/opt/k4all/backups/FILE > FILE`.

That is so for older backups too. Every boot sets the ones in k4all's own folders
(`/var/opt/k4all/backups`, `/var/opt/k4all/restore` and
`/var/lib/k4all/upgrade/backup`) to root and the mode 0600, and `k4all-backup.sh`
does it for the ones in the folder that it writes to, also when that is one of
your own. Only files named `k4all-backup-*.tar.gz` change. The installer's copy
on the new node is readable by root only as well; the file on the stick or the
disk that it came from stays as it is.

## Which ISO to restore with

Take the ISO of the minor release that the backup is from, in its newest patch, and upgrade from there:

| The backup is from | Install with the ISO of | Why |
| --- | --- | --- |
| v2.8 | v2.8.5 or later of v2.8 | an older one [takes the settings back](#the-settings-of-the-cluster-after-a-restore) |
| an older 2.x | the newest patch of the same minor, and do [the steps before the backup](#the-settings-of-the-cluster-after-a-restore) | a newer ISO jumps over the minor releases in between, and each of them changes something. A cluster of v2.3 with the ISO of v2.8.5, for example, keeps the ingress-nginx that v2.4.0 takes out, next to Traefik |
| k4all 1.x | v2.8.5 or later | an older one does not read [the settings of 1.x](#the-settings-of-a-backup-of-k4all-1x) |

**Kubernetes does not go forward in a restore.** The control plane comes from the backup and keeps its version, the kubelet has
the one of the ISO: v2.2.4 to v2.5.0 have Kubernetes 1.35, the releases from v2.6.0 have 1.36. `kubectl version` on the old
cluster shows what the backup has, k4all 1.8.2 for example 1.35.

- **One minor apart**, as with a backup of 1.35 and the ISO of v2.8.5: the cluster runs, but Kubernetes does not support a kubelet
  that is newer than the API server. From v2.8.5 the next upgrade to a node release brings the control plane up, and until then
  `sudo k4all-upgrade status` has a `Warning:`. No command does it at once. More is in [When an upgrade
  stops](upgrade-stopped.md), under "The control plane is older than the kubelet".
- **Two minors apart or more:** do not restore with that ISO. No upgrade can bring that control plane up.

## A restore that fails (from v2.8.0)

A restore that fails for any reason stops the first boot: the bootstrap node
does not make a new cluster, and a control plane or a worker does not join by
itself. The reason and what to do are at the console's login prompt, at SSH
logins and in `k4all-upgrade status` (`Install:   STOPPED: …`); the log is
`journalctl -u fck8s-restore`.

- If the backup on this node is the only copy, first copy it to another place: a
  new installation clears the disk. The message names the file.
- The restore runs again at every boot until it succeeds. Fix the cause and
  reboot, or install the node again.
- Delete the archive and reboot only when the message says "Nothing was
  restored", as for a refused backup. The node then restores the next backup
  that it finds, and is a new install when there is none. After a
  restore that stopped halfway the node has the backup's config, hostname and
  certificates. Before v2.8.3 it would make a new cluster with them when the
  archive is gone.
- From v2.8.3 the node waits after a stop: it takes no role, no proxy and no
  firewall settings from the installer, and the setup does not reboot it. Fix the
  cause, or put a good copy in the place of the file, and reboot: the restore
  then starts from the beginning. Before v2.8.3 the firewall, proxy and role
  settings of the installer could stay on the node
  ([#431](https://github.com/gpillon/k4all/issues/431)): there, install the node
  again with a good copy of the backup.
- A node that waits tries the restore again every few seconds, because kubelet
  starts it. From v2.8.3 it reboots by itself when such a try succeeds, for example
  after you put a good copy in the place of the file. The rest of the setup and
  the network of the backup come after that reboot. When you take the file away
  and put none in its place, the node waits: only a reboot makes it a new install.
- From v2.8.3 no such try touches a node that is set up already. The one at the
  boot still does: see the end of this section.
- From v2.8.3 a node with a part of a backup on it does not become a new node when
  the archive is gone: the first boot stops again and says so. A node that is
  already set up goes on as it is.
- From v2.8.5 a node whose first boot is stopped takes no automatic update, with
  every `mode` of the updates: neither the timer nor the k4all-operator starts one,
  so the node does not reboot for it. `k4all-upgrade status` and the login say so,
  and `sudo k4all-upgrade run` still works. The node at the end of this section,
  whose first boot is long over, takes updates. Before v2.8.5 a stopped node can
  take one, and reboot, in the upgrade window
  ([#451](https://github.com/gpillon/k4all/issues/451)).
- A backup of k4all 1.x: see
  [its settings](#the-settings-of-a-backup-of-k4all-1x).
- From v2.8.3 a restored node keeps the `/etc/k8s-config.yaml` of its backup, with
  the cluster's networks and the names in `certSANs`. Before v2.8.3 it got the
  template of a new node
  ([#432](https://github.com/gpillon/k4all/issues/432)). To repair such a node,
  take the file from the backup:
  `tar -xzf BACKUP -O ./config/k8s-config.yaml`. Compare it with the one on the
  node first, and keep a copy of that one. A file in the format `v1beta3` (k4all
  up to 1.7) is converted: the old one stays as `/etc/k8s-config.yaml.v1beta3.bak`.
- From v2.8.3, a file with a backup's name (`k4all-backup-*.tar.gz`) that is
  cut, damaged or no k4all backup stops the first boot too. Before v2.8.3 the
  node was set up as a new one, and the only sign was the line "No backup
  archive found" in the log. That could happen with a good backup too
  ([#423](https://github.com/gpillon/k4all/issues/423)).
- The node looks for a backup in `/var/opt/k4all/restore`, where the installer
  puts the one you chose, and then in `/var/opt/k4all/backups`. The first
  folder with such a file decides, and in it the last path by name: of one
  node's backups next to each other the newest. When that file is not good, the
  node takes no other one by itself, also not from the next folder. It does not
  look on USB drives and data partitions: choose a backup that is there in the
  installer, under **K4All Storage & Backup**. Before v2.8.5 `k4all-backup.sh`
  names both as places where the node finds it by itself: it does not
  ([#429](https://github.com/gpillon/k4all/issues/429)).
- From v2.8.5 a file gets a backup's name only when it is whole. When the disk is
  full or the script is stopped, `k4all-backup.sh` ends with
  `No backup was made` and the reason, and leaves no such file. A file
  `k4all-backup.*.part` is what a power loss left: the next backup in that folder
  deletes it when it is an hour old. Before v2.8.5 a cut file with a backup's name
  stays, and the first boot takes it for the newest one: delete it. `gzip -t FILE`
  tells whether a file is whole
  ([#428](https://github.com/gpillon/k4all/issues/428)).

**Before the hop into v2.8.0**, look for a node that was set up although its
restore failed, which releases before v2.8.0 allowed. Its restore still runs,
and fails, at every boot:

```bash
systemctl is-failed fck8s-restore
```

Where a node in the cluster says `failed`, tell it that there is nothing to
restore:

```bash
sudo touch /opt/k4all/restore.done
```

Otherwise, from v2.8.0, the units that need the restore fail with it at every
boot; on the bootstrap node the one that refreshes the dashboard's routes is
among them. From v2.8.3 the role dispatcher is too: the node then keeps the
scripts of the older image. Do not only move the archive out of `/var/opt/k4all/restore`: the
next boot would then restore the newest of the node's own backups in
`/var/opt/k4all/backups`, over the running node.

## The settings of the cluster after a restore

A restore of the bootstrap node brings back the whole cluster, with its ClusterConfig and its release. What the first
boot then does with them depends on the release of the ISO that you install with, not on the one of the backup.

**From v2.8.5 the cluster stays as it was in the backup**
([#562](https://github.com/gpillon/k4all/issues/562)):

- **Its settings** are those of its ClusterConfig. The node's `/etc/k4all-config.yaml` is not applied to the cluster,
  also when you edited that file before the backup. It is for the node: its setup and its proxy. The settings of a
  cluster that runs change only in the ClusterConfig, so you need none of the commands below.
- **The proxy of the node** is the one that you give for the new installation, in its
  [kickstart](proxy.md#set-it-at-the-installation). A value of it that you leave out there is the one of the backup.
  Before v2.8.5 all of it is the backup's.
- **Its release** stays when it is the one of the ISO, or a newer one such as a cluster patch. With a newer ISO the
  components go forward to that release, but [Kubernetes does not](#which-iso-to-restore-with).
  `journalctl -u fck8s-operator-deploy` says which of the two was done.
- **The settings of the ingress controller** come with a backup from before v2.4.0 too, also when the ISO is of v2.9.0 or
  later: the first boot writes the ones of `spec.ingress.nginx` to `spec.ingress.traefik` of the ClusterConfig, and that
  journal names them.

A backup of k4all 1.x has no ClusterConfig: the first boot makes it, from the settings below.

**Before v2.8.5** the first boot applies two files of the node to the cluster: its `/etc/k4all-config.yaml`, and the
release of its image. A cluster that has changed since its installation goes back in two things:

- **Its settings.** What you changed later, in Headlamp or in the ClusterConfig, has the value of the installation again.
  An add-on that you turned on later is removed. The operator refuses that while something of yours needs the add-on,
  such as VMs, their disks or a Ceph cluster.
- **Its release**, when it is on a cluster patch that is newer than the image. An older k4all-operator runs then, and
  components are `Failed` with `not downgrading`. `k4all-upgrade status` shows the older release and no error. The patch
  comes back in the next maintenance window.

So restore a cluster of v2.8 with the ISO of v2.8.5 or later. For [an older ISO](#which-iso-to-restore-with), write the
cluster's settings into the file that the backup takes along, **before the backup**. On the bootstrap node:

```bash
sudo -i
export KUBECONFIG=/etc/kubernetes/admin.conf
umask 077
kubectl get clusterconfig k4all-cluster-config -o json |
  jq '{apiVersion, kind, metadata: {name: .metadata.name}, spec}' | yq -p json -o yaml > /root/k4all-config.yaml
diff /etc/k4all-config.yaml /root/k4all-config.yaml
```

Look at the differences. The proxy is a setting of each node: when you changed it in the node's file, write the same
values into the new one. Then put it in place, and make the backup:

```bash
cat /root/k4all-config.yaml > /etc/k4all-config.yaml
k4all-backup.sh
```

**After the restore**, also only with an ISO before v2.8.5, wait until `/opt/k4all/operator-deployed.done` exists, and
take the patch again without waiting for the maintenance window. It is the update that the window would install, so it can
also be a newer one, with a reboot:

```bash
sudo k4all-upgrade run --yes
```

When the backup was made without the first step, set again what you had changed, in Headlamp or in the ClusterConfig.
An add-on that was removed is installed again when you turn it on.

## The settings of a backup of k4all 1.x

k4all 1.x keeps the settings of a node in `/etc/k4all-config.json`. From v2.8.5 the restore writes them into the node's
`/etc/k4all-config.yaml`, over the ones that you chose in the installer
([#452](https://github.com/gpillon/k4all/issues/452)). `journalctl -u fck8s-restore` names each of them:

| Settings | From |
| --- | --- |
| The CNI, the firewall, Virtualization, Argo CD, the API address and its high availability | the backup. One that the backup does not have is what 1.x did without it |
| The proxy | the [kickstart](proxy.md#set-it-at-the-installation) of the new installation. What you leave out there is the one of the backup |
| The networks of the pods and the Services | the backup's `/etc/k8s-config.yaml`, where 1.x has them |
| What 1.x has no setting for, such as the ingress, Rook and NFS | the new installation. Two defaults for new clusters are not applied to the cluster: `maxPods: 250` and the metadata service of the VMs |
| The CNI of a control plane or a worker that joins | nowhere: it is the bootstrap node's choice |

- **Left out, and named in the log:** what 2.x has no setting for, such as `disk`, `networking.iface` and
  `features.gateway`, and a value that 2.x does not know, such as `short` for `apiEndPointUseHostName`. The restore goes on.
  The disk is the one of the new installation, and the network comes from the backup's NetworkManager connections.
- **`autoJoin` is left out too:** join the node with `join_cluster.sh` and a new code.
- **A `k4all-config.json` that cannot be read** leaves the settings of the installer, with a `WARNING` in the log.
- **Kubernetes stays the one of the backup** until [the next upgrade](#which-iso-to-restore-with).
- The components that the cluster already runs stay `Unmanaged`: the operator does not touch them. Two of them need a hand:
  [below](#components-of-k4all-1x-that-need-a-hand).

Before v2.8.5 the choices of the installer win. Choose there what the old node had:
`tar -xzf BACKUP -O ./config/k4all-config.json` shows it.

**The backup script is not on a node of k4all 1.x.** Take the one of k4all 2.x, on the old node:

```bash
curl -fLO https://raw.githubusercontent.com/gpillon/k4all/main/bootc/overlay/usr/local/bin/k4all-backup.sh
sudo bash k4all-backup.sh
```

### Components of k4all 1.x that need a hand

**Cilium 1.19.1, the one of k4all 1.8.2, does not start on Linux 7.2 or later**, and every ISO from v2.2.4 on has Linux 7.3:
see [the versions that start](networking.md#the-kernel-of-the-node-and-the-version-of-your-cilium). Its log says
`failed to probe helper`, and the first boot waits: `No node is Ready and schedulable`. Cilium 1.19.8 starts. On the restored
node:

```bash
sudo -i
export KUBECONFIG=/etc/kubernetes/admin.conf
helm -n kube-system upgrade cilium cilium --repo https://helm.cilium.io/ --version 1.19.8 --reset-then-reuse-values
```

The first boot then goes on by itself. With `--reuse-values` the old image stays.

**Cilium 1.16.1, the one of k4all 1.4 to 1.7, cannot be repaired there**, because 1.17 does not start on that Linux either.
Bring it to 1.18 on the old cluster, before the backup: the commands are in
[networking.md](networking.md#a-cilium-older-than-118-as-k4all-14-to-17-installed-it).

**The ingress-nginx of k4all 1.x keeps serving, and Traefik stays `Failed`** with `IngressClass "nginx" ... exists`. A cluster
patch waits for Traefik too. k4all does not uninstall ingress-nginx by itself. From v2.8.5 `sudo k4all-upgrade status` has a
`Warning:` with the command as long as it is so, and `journalctl -u fck8s-operator-deploy` has it too. To change over,
uninstall ingress-nginx. Within some minutes the operator installs [Traefik](addons/traefik.md), which also serves Ingresses
of the class `nginx`. Until then no Ingress answers:

```bash
helm -n ingress-nginx uninstall ingress-nginx
```

## The operator is not set up (from v2.8.0)

The last step of the bootstrap node's first boot, `fck8s-operator-deploy`,
installs the k4all-operator and creates the ClusterConfig and the
ReleaseManifest from the node's files. When it fails, for example because the
API server refuses a value of `/etc/k4all-config.yaml`, the node has a cluster
in which nothing is installed. The reason, in the API server's words, is at
the login prompt, at SSH logins and in `k4all-upgrade status`. Fix the cause
and run `sudo systemctl restart fck8s-operator-deploy`; a reboot tries again too.

The steps before it say the same way that they do not go on:

- `kubeadm init` (`fck8s-k8s-setup-init`) failed. It is tried again every 30
  seconds, at most ten times in ten minutes, and at every boot. A try that stopped halfway leaves
  files that the next one refuses; the message has the command to start over.
- No node is Ready and schedulable after 10 minutes
  (`fck8s-node-ready-and-schedulable`). The step waits on, and the first boot
  goes on by itself.
- The join of a node that joins by itself failed: from v2.8.6 one with a join
  volume (`k4all-join`), before it a k4all 1.x install with `autoJoin`
  (`fck8s-auto-join`). It is tried again by itself, except on a control plane
  whose join stopped halfway (below). When the join is over, the
  message says so: a new code for `join_cluster.sh` goes on from there. On
  every other node the join is run with `join_cluster.sh`, by hand or by the
  tool that installs the node.

A message goes away when its step succeeds.

## A join that fails before it changes anything

`join_cluster.sh` says so, with what to do, on a control plane and on a
worker. A usual cause is a join command that has expired: a control plane's
after 2 hours, a worker's after a day. With an expired token kubeadm waits
half a minute (five minutes on a node before v2.8.6) without a word after
`[preflight] Running pre-flight checks`, then fails. Make a new command on a control plane, with
`sudo /var/opt/k4all/bin/generate_join.sh control` (or `worker`), and use it on
the node as below. That join changed nothing on the node, so it does not need to
be installed again.

## The join code is a secret

It has the join token (valid for a day) and, for a control plane, the key to the
cluster's certificates (valid for 2 hours). `sudo` writes each command line to the
journal of the node, and a journal can end in a log server or in a bug report.

- From v2.8.3, run `sudo /var/opt/k4all/bin/join_cluster.sh` without an argument
  and paste the code, on one line, when it asks. A program gives it on standard
  input. `sudo` then writes nothing of the code to the journal.
- Before v2.8.3, and when the code is an argument, the journal of the new node has
  it. When others can read that journal and no join is under way, delete the
  tokens on a control plane: `sudo kubeadm token list`, then for each one
  `sudo kubeadm token delete <its first six characters>`. The key of the
  certificates stops working after 2 hours by itself; to end it at once, delete the
  Secret: `kubectl -n kube-system delete secret kubeadm-certs`.
- Before v2.8.6, the automatic join of a k4all 1.x install (`autoJoin`) leaves the
  code in the journal: not in the text of the lines, but in their field `_CMDLINE`,
  which `journalctl -o json` shows. A node with a join volume writes nothing of its
  join data to the journal.

## A control plane whose join stopped halfway

`kubeadm join` of a control plane first checks, then writes certificates and
manifests on the node, then adds the node to the cluster's etcd. A join that
fails in the checks (the endpoint, an expired token) changed nothing and is
tried again. One that fails later is not: kubeadm refuses to start on what is
left, and the node may have an etcd member that does not run. While such a
member votes, a cluster that went from one control plane to two has no quorum
without it. The node says so at the login prompt, also after a reboot.

**First look whether the node is joined after all.** On a control plane that
works, run `kubectl get nodes`. If the node is `Ready` with the role
`control-plane`, do not reset it. k4all checks the same at each boot, on the
node's own API server, and then takes the message away; it cannot while that
API server does not answer. On the node:

```bash
sudo rm -f /opt/k4all/control-join.state
sudo k4all-upgrade kube-vip-manifest --write --save-ha
sudo reboot
```

The second command is what a plain `kubeadm join` leaves out and
`join_cluster.sh` does: in a cluster with kube-vip this node then holds the
API address too. It changes nothing in a cluster without kube-vip. A plain
`kubeadm join` also leaves the node's control-plane taint, which k4all removes
(`kubectl taint nodes <name> node-role.kubernetes.io/control-plane:NoSchedule-`),
and no kubeconfig for `root` and `core`.

If it is not joined, clean up in this order: `kubeadm reset` removes the etcd member only when it
can read the node's data from the cluster, and it wipes the node's etcd data
in any case.

**1. Remove the etcd member**, from a control plane that works:

```bash
kubectl -n kube-system get pods -l component=etcd -o wide
kubectl -n kube-system exec <etcd-pod> -- etcdctl \
  --cacert /etc/kubernetes/pki/etcd/ca.crt --cert /etc/kubernetes/pki/etcd/peer.crt \
  --key /etc/kubernetes/pki/etcd/peer.key member list
kubectl -n kube-system exec <etcd-pod> -- etcdctl \
  --cacert /etc/kubernetes/pki/etcd/ca.crt --cert /etc/kubernetes/pki/etcd/peer.crt \
  --key /etc/kubernetes/pki/etcd/peer.key member remove <member-id>
```

`<etcd-pod>` is the etcd pod of a control plane that works. The member of the
node that failed is the line with that node's address; it may have no name
(`unstarted`). No such line: there is nothing to remove. When the API does not
answer, etcd has lost its quorum: start the failed node again, with its kubelet
and its etcd, before anything else, and do not reset it.

**2. Clean the node that failed:** `sudo kubeadm reset --force`.

**3. Join again.** On the control plane that works, `kubectl delete node
<name>` if the node is listed. It can print `deleted` and then wait for about
5 minutes: the Node has the finalizer `topolvm.io/node`, and TopoLVM's
controller has to run to take it off. When it ran on the node that failed, it
has to start on another node first. Do not interrupt the command. Go on only
when `kubectl get nodes` no longer lists the node: a join while the old Node is
still being deleted was never tried. Then make a new join command, with
`sudo /var/opt/k4all/bin/generate_join.sh control`. Without `sudo` it shows an
error and still prints a code: do not use that one. On the node, run
`sudo /var/opt/k4all/bin/join_cluster.sh` and paste the code (before v2.8.3 the
code is its argument).
