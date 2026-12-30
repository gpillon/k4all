# Install a node that joins by itself

A machine that starts from a k4all ISO can take all its answers from a small second volume, the **join volume**: which
disk to use, the network, the name, the login, and how to join the cluster. The installer asks nothing, and the node
joins at its first boot. The same join data can stand in a kickstart instead.

This needs k4all v2.8.6 or later on the ISO, and k4all-operator v0.9.0 or later to make the volume. Without a join volume
every ISO works as [the README](../README.md#which-iso) says.

**A join volume opens the cluster while its join is open.** Who has the one of a worker can put a machine into the
cluster. Who has the one of a control plane also has the key to the certificates of the cluster, and can take the cluster
over for good. Give it to nobody, and erase it after the installation.

## What is erased

**All of the disk that the volume names**, without a question. One thing stays, as with every k4all ISO: a volume group
`vg_data` of an earlier k4all, with the volumes of TopoLVM in it.

The node always gets a `vg_data`. The option `--no-vg-data` of the installer is for a kickstart.

The other disks are not touched. The installer stops before it writes anything when the disk is not in the machine, is
the join volume, or is the stick that the installer runs from. It also stops when **another disk has an old k4all system**
(a volume group `rootvg`), because LVM starts neither of two groups with one name. The message names both disks. Take the
other one out, or erase it: from a live system, `sudo vgremove rootvg`. A volume group `vg_data` on another disk may stay.

A name such as `/dev/sda` can mean another disk after the next start, also because of the sticks. On a real machine use a
name below `/dev/disk/by-id/`. A live system or an earlier installation shows them with `ls -l /dev/disk/by-id/`. In a
virtual machine with one disk, `/dev/sda` (SCSI, SATA) or `/dev/vda` (VirtIO) is enough.

## Make the volume

Make a `NodeJoinRequest` with the form `profile`:

```yaml
apiVersion: k4all.magesgate.com/v1alpha1
kind: NodeJoinRequest
metadata:
  name: worker-7
spec:
  role: worker          # or control
  ttl: 1h               # the join is open so long: installation and first boot must fit
  form: profile
  profile:
    name: worker-7      # optional
    disk: /dev/disk/by-id/ata-EXAMPLE_1234
    network:            # optional: without it, DHCP
      address: 192.0.2.20/24
      gateway: 192.0.2.1
      dns: [192.0.2.1]
    user:
      sshKeys: ["ssh-ed25519 AAAA... admin@example"]
```

The volume is in the Secret that the status names:

```bash
kubectl get nodejoinrequest worker-7 -o jsonpath='{.status.message}{"\n"}'     # the release of the ISO, and the Secret
umask 077
kubectl -n k4all-operator-system get secret NAME -o jsonpath='{.data.k4allnode\.iso}' | base64 -d > k4allnode.iso
```

`k4allnode.iso` is an image of 64 KiB: a filesystem with the label `K4ALLNODE` and the file `node.json`.

**On a USB stick** (all of the stick is overwritten). The installer's ISO needs a stick of its own:

```bash
sudo dd if=k4allnode.iso of=/dev/sdX bs=1M oflag=sync
```

On Windows, use Rufus in DD mode. A stick that you formatted yourself works too: give it the label `K4ALLNODE` and copy
`node.json` to it (the key `node.json` of the same Secret).

**In a virtual machine**, attach `k4allnode.iso` as a second CD drive, as you attach any ISO, or as a second disk (format
`raw`).

## Install

Start the machine from an ISO of the release that `status.message` names, with the join volume attached. Any of the four
ISOs does it: the role comes from the volume. The machine restarts by itself several times, and is a node of the cluster
after that.

**The disk stands before USB, CD and network in the boot order**, or you take both sticks out at the first restart. A
machine that starts from the ISO again installs nothing a second time with the same volume: the installer finds the mark
of this join on the installed system, and stops. A new volume (a new request) has another mark, so it erases the old
system. The installer finds the mark only when it can read the volume group `rootvg` of the old system: on a damaged disk,
and in a disk layout of your own without a `rootvg`, it finds none and installs again without a question.

When something is not right, the installer says so on the screen and on the serial console, under `K4ALL: THE INSTALLATION
STOPPED`, and does not go on. Nothing was written to a disk then. The reasons:

- the disk or the network card of the volume is not in the machine: the message lists the disks that are there;
- the ISO installs another release than the cluster has: the message names the one to take;
- a field is missing or not valid. A volume without the hash of the cluster's CA is refused;
- there is more than one join volume, or the kickstart has join data too;
- this machine was installed with this volume already: take the volume and the installer's medium out;
- another disk has an old k4all system.

An error after that, while the system is written, is shown with `The disk can be partly written`: install again.

**The clock of the machine stops nothing.** A PC that ran Windows often keeps local time in its clock, and the installer
reads it as UTC. When the join looks over by that clock, the installer shows a warning with both times and goes on. The
API server of the cluster decides at the first boot whether the join is still open.

## On the node

- The login is the user `core`, with the SSH keys or the password of the volume. The default password is not on the node.
- The name is the one of the volume, as it is. Without one the node is called `kube-worker-` or `kube-control-`, five
  characters, and the domain that the DHCP server gives.
- `k4all-join.service` joins the cluster. When it cannot, the login prompt and `k4all-upgrade status` say why, and it
  goes on trying, also at every boot.
- The message has the reason that kubeadm gave. When **the cluster has a node with this name already**, and that one is
  Ready, give this machine another name with `sudo hostnamectl set-hostname NAME`: the next try takes it. Before each try
  a worker takes away the first files of a join that stopped (`kubeadm reset`), but only when it was never in a cluster.
  When that is not certain, the message has the command.
- When the message says that **the join is over**, make a new request with the form `command`, or a code with
  `generate_join.sh`, and give the code to `join_cluster.sh` on the node:
  see [add-and-remove-nodes.md](add-and-remove-nodes.md). The node does not have to be installed again. The message comes
  after the first try, which takes half a minute for a join that is over.
- The join data is in `/etc/k4all/join.json`, for root only, until the node has joined, with this data or with a new
  code. Then the node deletes it, together with `/root/original-ks.cfg`, the copy of the kickstart that the installer
  leaves. A control plane whose join stopped halfway deletes both too.

The volume itself stays as it is: erase the stick, detach the disk from the virtual machine and delete the file.

## The same in a kickstart

A kickstart of your own can hold the join data in place of a volume, in the section of k4all, under `joinNode`. Start from
[`ks-worker.cfg`](../bootc/iso/ks/ks-worker.cfg):

```
user --name=core --groups=wheel --lock
sshkey --username=core "ssh-ed25519 AAAA... admin@example"
network --bootproto=dhcp --device=link --activate --onboot=on --hostname=worker-7

%addon com_k4all_installer --role=worker
{
  "networking": { "firewalld": { "enabled": false } },
  "joinNode": {
    "version": 1,
    "release": "vX.Y.Z",
    "join": {
      "endpoint": "ADDRESS:6443",
      "token": "TOKEN",
      "caCertHashes": ["sha256:HASH"],
      "expiresAt": "YYYY-MM-DDThh:mm:ssZ"
    }
  }
}
%end
```

- **The commands of the kickstart count** for everything that they can say: `ignoredisk`, `clearpart` and `part` for the
  disk, `network` for the network and the name, `user` and `sshkey` for the login, `--role` for the role. The same fields
  in `joinNode` are refused.
- The join data gets the same checks as on a volume, and takes the same way through the first boot. Anaconda shows a
  refused value on the console before it writes to a disk. The warning about the clock is only in its log.
- `release` can be left out. With it, the installer refuses to install another release.
- A kickstart with `joinNode` and a join volume in the same machine stop the installer: keep one.
- The same kickstart installs a machine once, as a volume does: a machine that starts from the network again keeps its
  node. To install it again, take a new token. That counts also after an installation that failed in its last steps.
  An old k4all system on another disk is not looked for.
- Keep `text --non-interactive` in it. Without that, an error waits at a question for ever.

**This kickstart is a secret for as long as the join is open.** Do not put it on a plain HTTP server, where everybody in
the network can read it, and do not keep it in a repository. The kernel's command line and the web server's log have its
address, so the address must not be enough to read it.

## The file `node.json`, version 1

JSON in UTF-8, at most 256 KiB. A field that is not in this list is refused, and so is another `version`.

| Field | | Meaning |
|---|---|---|
| `version` | required | `1` |
| `release` | required | The release of the OS image that the nodes of the cluster run, such as `v2.8.6`. The ISO must have the same |
| `role` | required | `worker` or `control` |
| `name` | | The name of the node: small letters, digits, `-` and `.`, at most 63 characters |
| `disk` | required | The disk that is erased: a path below `/dev/` |
| `network.interface` | | The network card, by name or MAC address. Without it, the first one with a link |
| `network.address` | | IPv4 with its prefix, such as `192.0.2.20/24`. Without it, DHCP |
| `network.gateway`, `network.dns` | with an address | The gateway, and a list of DNS servers |
| `user.sshKeys` | one of the two | A list of public SSH keys for `core` |
| `user.passwordHash` | one of the two | The hash of the password of `core`, as `mkpasswd` or `openssl passwd -6` writes it |
| `join.endpoint` | required | The API server of the cluster, `HOST:PORT` |
| `join.token` | required | The bootstrap token |
| `join.caCertHashes` | required | A list of hashes of the cluster's CA, `sha256:` and 64 hex digits |
| `join.certificateKey` | control plane only | The key of the uploaded certificates, 64 hex digits |
| `join.expiresAt` | | When the join ends, in UTC, such as `2030-01-31T12:00:00Z`. Only for the messages: k4all tries the join after it too |

`joinNode` in a kickstart has `version`, `release` and `join` of this table. Two whole examples are in
[`k4all-anaconda-addon/tests/fixtures/join-volume`](../k4all-anaconda-addon/tests/fixtures/join-volume).

The volume is any filesystem that Linux reads (ISO 9660, FAT, ext4), on a disk, a partition or a CD drive, with the label
`K4ALLNODE` and this file in its top folder.

k4all makes kubeadm's configuration of the checked fields. Nothing on the volume is run.
