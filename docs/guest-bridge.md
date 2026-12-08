# Hangar's guest bridge

From k4all v2.7.2 Hangar 0.2.0 has two new tabs on a VM's page: **Guest**,
with everything the VM's QEMU guest agent reports, and **Files**, the files
inside the VM next to the files of your PC. Both go through Hangar's guest
bridge, the component `hangar-guest-bridge`, which k4all installs with
Virtualization.

From k4all v2.7.3 Hangar 0.3.0 adds the **remote desktop (RDP) console**,
which goes through the bridge too: see [The remote desktop](#the-remote-desktop).

KubeVirt shows a little of what the guest agent knows (the OS, the users,
the filesystems). The bridge gives the rest, and the files, to the users
RBAC allows. Without it the Guest tab shows KubeVirt's part and says what
the bridge adds, and the Files tab says it needs the bridge.

## What it is

- One pod per node, a DaemonSet in `hangar-system` (image
  `ghcr.io/kalik1/hangar-guest-bridge`, amd64 and arm64). Each pod reaches
  the VMs of its node through their launcher pods' libvirt sockets, under
  the kubelet's `/var/lib/kubelet/pods`, mounted read-only. A call for a VM
  on another node goes to the bridge pod of that node. A remote desktop
  session (`rdp`, `rdpprobe`) is served by any bridge pod, which dials the
  VM's RDP port over the cluster network.
- An aggregated API, `subresources.hangar.magesgate.com/v1alpha1` (the
  APIService `v1alpha1.subresources.hangar.magesgate.com`), with these
  subresources of KubeVirt's `virtualmachineinstances`: `guestinfo` and
  `guestfiles`, and from Hangar 0.3.0 `guestsetup`, `rdp` and `rdpprobe`.
  The bridge reads the VMIs and, from 0.3.0, the VMs (their remote desktop
  settings).
- The API server checks each call against the user's RBAC on the
  subresource, as for KubeVirt's own (`virtualmachineinstances/vnc`), and the
  bridge checks it again. The bridge builds every guest command itself and
  runs no command a user sends. It never uses `pods/exec`.
- The pod runs as root with only the `DAC_OVERRIDE` capability, as `spc_t`
  under SELinux, with the runtime's default seccomp profile, not privileged.
  It requests 10m CPU and 64 MiB of memory (limit 128 MiB).
- It makes its own CA and serving certificate (the Secret
  `hangar-system/hangar-guest-bridge-tls`, renewed by the holder of the Lease
  `hangar-guest-bridge`) and sets the APIService's `caBundle`. It needs no
  cert-manager.
- From Hangar 0.3.0 the bundle also has the FlowSchema and the
  PriorityLevelConfiguration `hangar-remote-desktop`. Each remote desktop
  session holds one of the API server's request seats for its whole life;
  in a priority level of their own the sessions compete only with each
  other, not with the cluster's other calls.

## On, off

The bridge is installed with Virtualization, unless
`features.virt.hangar.guestBridge` is `false`. The addon's Virtualization
page has the switch, **Hangar guest bridge**, next to the node agent's.

```yaml
spec:
  features:
    virt:
      hangar:
        guestBridge: false    # absent: installed with Virtualization
```

Turned off, k4all removes the APIService first (an APIService without its
server leaves the cluster's API discovery incomplete), then the rest of the
bundle (the FlowSchema and PriorityLevelConfiguration included), then the
Secret and the Lease the bridge made, and the namespace `hangar-system`
once the node agent is gone too. Without the bridge Hangar offers no remote
desktop.

When the APIService has not been available for 10 minutes, the component
says so (`installed but hook failed: APIService … unavailable for …`, with
the API server's reason), and so does the switch.

```bash
kubectl get apiservice v1alpha1.subresources.hangar.magesgate.com
kubectl -n hangar-system get pods -l app.kubernetes.io/name=hangar-guest-bridge -o wide
```

## The Guest tab

It reads the guest agent again every 30 seconds while it is open:

- **System**: the OS, kernel, host name, time zone, the guest's clock
  against the host's, the agent's version and its commands;
- **CPU and memory**: the CPUs online, their times, the load, the memory
  blocks;
- **Disks and filesystems**: the guest's disks matched to the VM's, the
  partitions, usage and counters;
- **Network**: the guest's interfaces matched to the VM's adapters by MAC,
  with addresses, counters and routes;
- **Users** logged in, and the **SSH keys** of root, of the VM's cloud-init
  users (from its inline user data) and of the users logged in, read only;
- on Windows, the **devices and drivers**.

The VM's Summary shows the short version: kernel, agent, addresses, users,
filesystems at 85 % or more, the load, and a clock more than 5 seconds off.

Each section says where its data comes from and when, and why a part is
missing: no bridge, no permission, the agent not installed (with the line
that installs it), the agent not responding (with the line that restarts
it), a command the guest blocks, or a command too new for the agent's
version.

**Commands the guest blocks.** RHEL, Rocky, CentOS, AlmaLinux and Oracle
Linux start their agent with an allow-list (`FILTER_RPC_ARGS` in
`/etc/sysconfig/qemu-ga`), which leaves out some of what the tab reads. The
tab lists what is blocked, with two ways to open it, to run in the guest as
a sudoer: add those commands to the allow-list, or turn the allow-list off
with the change of [Writing everywhere](#writing-everywhere-the-guest-side-change).

## The Files tab

- In Chromium-based browsers and Headlamp's desktop app, the VM's folders sit
  next to a folder of your PC: copy both ways, with the buttons or by
  dragging, make folders, rename, delete, and see a file's SHA-256.
- **Edit on this PC**: a VM's file opens on your PC, and each save is
  written back, after a check that the VM's copy did not change meanwhile.
- In Firefox and Safari, the VM's side only: upload and download.
- Uploads go in 1 MiB pieces and downloads in 3 MiB pieces; a piece that
  fails is sent again, also across a live migration. Above 200 MB the tab
  warns that this channel is slow: put disk images in Storage instead.
- On Linux, what Hangar creates gets the owner of its folder, root, or one
  you type.

What the agent reaches depends on the guest:

| Guest | The agent runs as | It reaches |
|---|---|---|
| Debian, Ubuntu and other Linux without SELinux | root | every file |
| Fedora, RHEL and the RHEL family | root, confined by SELinux (`virt_qemu_ga_t`) | part of the guest: it writes in `/tmp` and `/var/tmp` only, and a listing leaves out what it cannot see. The tab says when a listing is partial |
| Windows | SYSTEM | every file |

### Writing everywhere: the guest-side change

On Fedora and the RHEL family the Files tab offers the change that lets the
agent read and write every file: a systemd drop-in that turns every agent
command on, and a small SELinux module that puts the agent's domain among
the domains that may use every file, with chown, fowner and fsetid. SELinux
stays enforcing for everything else. Hangar cannot make the change through
the agent, because the agent runs confined too: the guest's administrator
runs it from the console or over SSH, as a sudoer.

```bash
# Hangar: let the QEMU guest agent read and write every file (run in the guest, as a sudoer)
sudo mkdir -p /etc/hangar /etc/systemd/system/qemu-guest-agent.service.d
printf '[Service]\nEnvironmentFile=-/etc/hangar/qemu-ga.env\n' | sudo tee /etc/systemd/system/qemu-guest-agent.service.d/50-hangar.conf >/dev/null
echo 'FILTER_RPC_ARGS=' | sudo tee /etc/hangar/qemu-ga.env >/dev/null
printf '(typeattributeset files_unconfined_type (virt_qemu_ga_t))\n(allow virt_qemu_ga_t self (capability (chown fowner fsetid)))\n' | sudo tee /etc/hangar/hangar_qemu_ga.cil >/dev/null
if command -v selinuxenabled >/dev/null && selinuxenabled; then sudo semodule -i /etc/hangar/hangar_qemu_ga.cil; fi
sudo systemctl daemon-reload && sudo systemctl restart qemu-guest-agent
```

To undo it:

```bash
# Hangar: undo it (run in the guest, as a sudoer)
if command -v selinuxenabled >/dev/null && selinuxenabled; then sudo semodule -r hangar_qemu_ga; fi
sudo rm -rf /etc/hangar /etc/systemd/system/qemu-guest-agent.service.d/50-hangar.conf
sudo systemctl daemon-reload && sudo systemctl restart qemu-guest-agent
```

- On the RHEL family the drop-in also turns the vendor's allow-list off,
  `FILTER_RPC_ARGS` of `/etc/sysconfig/qemu-ga`, including one the guest's
  administrator set to block `guest-exec` on purpose. The vendor file itself
  is not changed.
- The agent restarts, so the tabs may say it is not connected for a moment.
- For a new VM, the New VM wizard's option **Let the guest agent reach the
  whole guest** (Linux guests, off by default) writes the same files at the
  first boot, through cloud-init. It is not offered with your own
  cloud-config, which Hangar passes on unchanged.

**With the change, `hangar-guest-admin` on that VM is the same as root on
its files.** Whoever may call `guestfiles` on the VM can read and change
every file in it as root. Bind the role as strictly as you would give root
SSH into that guest. On Debian, Ubuntu and Windows that holds without any
change, since their agent runs as root or SYSTEM.

## The roles

Hangar 0.3.0's roles, which k4all installs with Hangar:

| Role | Subresource | Verbs | Gives |
|---|---|---|---|
| `hangar-viewer` (and the roles that include it) | `virtualmachineinstances/guestinfo` | get | the Guest tab and the Summary's guest panel |
| `hangar-viewer` (and the roles that include it) | `virtualmachineinstances/rdpprobe` | get | whether the VM answers remote desktop (0.3.0) |
| `hangar-vm-operator` (and `hangar-vm-admin`) | `virtualmachineinstances/rdp` | get (a websocket) | the remote desktop console (0.3.0) |
| `hangar-guest-admin` | `virtualmachineinstances/guestfiles` | get, create, update, delete | the Files tab: list, read, write, create, rename, change owners, delete |
| `hangar-guest-admin` | `virtualmachineinstances/guestsetup` | get, update, delete | Remote Desktop in Windows: its state, turn on, undo (0.3.0) |

`hangar-guest-admin` is not part of `hangar-vm-admin` or any other role:
bind it on its own, next to `hangar-viewer`, which the Files tab also needs.
Bind it for a folder (namespace) with a RoleBinding:

```bash
kubectl -n team-a create rolebinding guest-files --clusterrole=hangar-guest-admin --user=<user>
```

or for some VMs only, with a Role of your own that names them:

```yaml
apiVersion: rbac.authorization.k8s.io/v1
kind: Role
metadata:
  name: guest-files-web-1
  namespace: team-a
rules:
  - apiGroups: [subresources.hangar.magesgate.com]
    resources: [virtualmachineinstances/guestfiles]
    resourceNames: [web-1]          # the VM's name
    verbs: [get, create, update, delete]
```

Hangar checks each verb for the VM by name, so a binding with
`resourceNames` counts. Without `get` the Files tab says it needs
`hangar-guest-admin`; without update, create or delete, those actions are
off and say why.

Each file the bridge changes gets an Event on the VMI, with the user, the
path and the size; an upload is one Event.

## The remote desktop

From Hangar 0.3.0 (k4all v2.7.3) a VM's console has a third type, **Remote
desktop (RDP)**: an RDP client in the browser (IronRDP's web client, which
Hangar loads the first time one opens). It reaches the VM through the
cluster API only: the bridge's `rdp` subresource tunnels the session to the
VM's RDP port (3389 unless the VM sets another) at its pod address with
the default NAT adapter, or else at the first address its guest agent
reports. Nothing of the VM is published
outside the cluster.

- You sign in with an account of the guest. The sign-in runs between your
  browser and the guest; the bridge never sees it, and no role reads a
  credential. The password is never stored.
- Before you sign in, the console asks the bridge whether the VM answers
  RDP (`rdpprobe`, no sign-in) and, when it does not, says why.
- Each VM's **Configure → Remote desktop (RDP)** sets it, as annotations of
  the VirtualMachine: `hangar.magesgate.com/rdp` (`auto`, the default: on
  for Windows guests; `on`; `off`, and then the bridge never connects to
  the VM), `hangar.magesgate.com/rdp-port`, and the console's defaults.
- **In Windows** (Pro, Enterprise, Education or Server; Home has no RDP
  server), the same section turns Remote Desktop on, with Network Level
  Authentication and Windows' firewall rules for it, and lifts remote
  sessions to 60 frames per second, through the guest agent
  (`guestsetup`). Each action says what it changes before you confirm, and
  can be undone.
- Linux guests work on a best-effort basis, with RDP on in Configure and an
  RDP server that speaks TLS (gnome-remote-desktop, or xrdp with
  `security_layer=tls`).
- Each session leaves the Events `RDPSessionStarted` and `RDPSessionEnded`
  on the VMI (who, how long, the bytes each way), and each Windows change
  `GuestSetupApplied`, `GuestSetupUndone` or `GuestSetupFailed`. What is
  typed or shown is never logged.
- Each bridge pod serves up to 64 sessions at once.

Hangar's own documentation has the console's options and the details of the
Windows setup: [Remote desktop (RDP)](https://github.com/kalik1/hangar#remote-desktop-rdp).

## The libvirt write limit

The bridge writes at most 128 KiB per call to the guest agent, and reads
1 MiB per call. libvirt mishandles larger agent writes. The bug is reported
upstream (https://gitlab.com/libvirt/libvirt/-/work_items/960), and the
limit stays until a fixed libvirt reaches KubeVirt. Uploads are therefore
slower than downloads, and the Files tab is for files, not disk images.

## Not in this release

- **Windows guests were not tested.** The Guest and Files tabs, and the
  console resize, have not run against a Windows guest in k4all v2.7.2; their
  test follows ([kalik1/hangar#19](https://github.com/kalik1/hangar/issues/19)).
  Until then the New VM wizard does not give Windows VMs the VirtIO video
  card by default.
- The Files tab cannot act as a chosen user in the guest, rename on the
  PC's side, or take folders dropped from the OS's file manager (copy them
  from the PC pane).

Hangar's own documentation, for installs outside k4all and for removing the
bridge by hand:
[Guest agent (guest bridge)](https://github.com/kalik1/hangar#guest-agent-guest-bridge).
