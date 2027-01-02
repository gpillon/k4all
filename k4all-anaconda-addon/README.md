# K4All Anaconda Addon

This is an Anaconda installer addon for configuring K4All Kubernetes cluster nodes during installation.

## Features

- **GUI Spoke**: Graphical configuration interface for Anaconda
- **TUI Spoke**: Text-based interface for headless installations
- **Kickstart Support**: Full support for automated installations via Kickstart

## Building

```bash
make
```

This produces `k4all_addon_updates.img` which can be used with Anaconda's `inst.updates=` boot parameter.

## Usage

### Interactive Installation

1. Host the `k4all_addon_updates.img` file on HTTP/NFS
2. Boot the installer with: `inst.updates=http://server/k4all_addon_updates.img`
3. The "K4All Kubernetes" spoke will appear in the installer

### Kickstart (Automated)

Add the following to your kickstart file:

```kickstart
%addon com_k4all_installer --role=bootstrap --cni=calico --ha=none
{
  "features": {
    "virt": { "enabled": false },
    "argocd": { "enabled": false },
    "ovsBridge": { "enabled": true }
  }
}
%end
```

#### Kickstart Options

| Option | Values | Default | Description |
|--------|--------|---------|-------------|
| `--role` | bootstrap, control, worker | none: the page asks for it | Node role in the cluster |
| `--cni` | calico, cilium | calico | The cluster's CNI: a bootstrap node only. A control plane or a worker joins the cluster's CNI and keeps none in its `/etc/k4all-config.yaml` |
| `--ha` | none, kubevip | none | High availability type. `keepalived` is refused from k4all v2.8.0: see [Keepalived to kube-vip](https://github.com/gpillon/k4all/wiki/Keepalived-to-kube-vip) |
| `--api-control-endpoint` | an address | none | The virtual IP of the control plane: a free address of the nodes' network. `--ha=kubevip` needs it |
| `--virt` | flag | off | Enable KubeVirt virtualization |
| `--argocd` | flag | off | Enable ArgoCD GitOps |
| `--firewalld` | flag | off | Enable firewalld (the CNI's ports open, and its interfaces go in the default zone, once the CNI runs on the node: `k4all-cni-firewalld`) |
| `--no-vg-data` | flag | off | Make no volume group `vg_data`: see [the disk](../docs/install.md#the-disk). On the `%addon` line of the kickstart itself, not in a file that it includes |

A cluster with more than one control plane needs a virtual IP. Its first node:

```kickstart
%addon com_k4all_installer --role=bootstrap --cni=calico --ha=kubevip --api-control-endpoint=192.0.2.10
%end
```

`--api-control-endpoint-subnet` is still accepted, and nothing uses it: kube-vip
announces the one address.

With `text --non-interactive` an option that is missing stops the install. The
installer names it on its screen, in its log and on a serial console that the
kernel's `console=` names: the
role, the address of `--ha=kubevip`, an ingress controller, or the addresses of
two ingress controllers.

A refused option or value is a kickstart error with the line of the `%addon`
section, before any disk step. From k4all v2.8.0 the `--ingress-nginx*`
options and `--ingress-default=nginx` are refused: use `--ingress-traefik`,
`--no-ingress-traefik`, `--ingress-traefik-ip` and `--ingress-default=traefik`.

The JSON body allows fine-grained configuration that will be merged with defaults.
It takes every field of the ClusterConfig of the k4all-operator the release
ships (from k4all v2.7.0: `features.virt.kubevirt`, `features.virt.hangar`,
`features.virt.metadata`, `features.rook`, `nodes`; from v2.7.2:
`features.rook.storage.nodes`, `features.rook.csi`, `features.rook.monitoring`,
`features.rook.filesystem`, `features.nfs`, `storage.defaultClass`,
`features.virt.hangar.guestBridge`, `upgrades.remediations`, and the Cilium
options `networking.cni.cilium`; from v2.7.5: `features.velero`; from v2.7.6:
`features.cloister`, `features.galleria` and
`networking.loadBalancer.announceFromControlPlane`; from v2.8.6:
`features.cloister.bootServer` and `ingress.domain`), checked at
install as the ClusterConfig CRD checks it: an unknown field, a wrong type, a value out of its range, enum or
pattern, or a broken rule (a gate both on and off, the static CPU manager
without `reservedSystemCPUs`, a hugepage size other than `1Gi`/`2Mi`, both
`deviceFilter` and `nodes`, a refused NFS mount option, a Velero
`backupTTL` that is not a duration of 1m or more, `SnapshotAndCopy` or
`FileCopy` with `nodeAgent: false`) stops the install
with the field in the message, instead of leaving the node with a
ClusterConfig its first boot cannot apply. Two fields of the CRD are refused
at install: `ingress.nginx` (deprecated: set `ingress.traefik`) and
`nodes.rollout.approvals` (answers to a running rollout: a kickstart sets the
modes, `upgrades.remediations`). Rook's disks and small-cluster policy belong
in the same body that turns Rook on: k4all creates the Ceph cluster once,
right after Rook is installed. In a YAML body, quote a remediation mode
`"off"`, an NFS version and mount permissions: unquoted, they read as a
boolean or a number.

`tests/test_clusterconfig_crd.py` checks the installer's fields and rules
against the ClusterConfig CRD in `tests/fixtures/`, and fails when the release
manifest pins a newer k4all-operator than that CRD's: copy the new CRD there
with the pin.

```kickstart
%addon com_k4all_installer --role=bootstrap --cni=cilium --virt
{
  "features": {
    "virt": { "enabled": true, "hangar": { "nodeAgent": true } },
    "rook": {
      "enabled": true,
      "storage": {
        "nodes": [
          { "name": "node-a", "devices": [ { "name": "/dev/vg_data/ceph0" } ] }
        ]
      }
    }
  },
  "nodes": {
    "kubelet": { "cpuManagerPolicy": "static", "reservedSystemCPUs": "0-1" },
    "hugepages": { "1Gi": 4 },
    "iommu": true
  }
}
%end
```

## Configuration Output

During installation, the addon writes:

- `/etc/k4all-config.yaml` - Full K4All ClusterConfig resource
- `/etc/node-type` - Node role (bootstrap/control/worker)

These files are used by K4All systemd services at first boot.

## Integration with bootc ISO

To include in the K4All bootc ISO:

```bash
make install-bootc
```

This copies the updates.img to `../bootc/iso/images/k4all_updates.img` for ISO remastering.

## Development

### Project Structure

```
com_k4all_installer/
├── __init__.py
├── constants.py          # D-Bus identifiers, defaults
├── storage_layout.py     # K4All disk layout (spokes and unattended %pre)
├── service/
│   ├── __init__.py
│   ├── __main__.py       # D-Bus service entry point
│   ├── k4all.py          # Main service class
│   ├── k4all_interface.py # D-Bus interface
│   ├── kickstart.py      # Kickstart parser
│   └── installation.py   # Installation tasks
├── categories/
│   ├── __init__.py
│   └── k4all.py          # Spoke category
├── gui/
│   ├── __init__.py
│   └── spokes/
│       ├── __init__.py
│       ├── k4all.py          # GUI spoke (node settings)
│       ├── k4all.glade
│       ├── k4all_storage.py  # GUI spoke (disk layout)
│       └── k4all_storage.glade
└── tui/
    ├── __init__.py
    └── spokes/
        ├── __init__.py
        ├── k4all.py          # TUI spoke (node settings)
        └── k4all_storage.py  # TUI spoke (disk layout)
data/
├── org.fedoraproject.Anaconda.Addons.K4All.{conf,service}  # D-Bus activation
└── 95-k4all-addon.conf   # Anaconda drop-in: bootc-image-builder ISOs list
                          # their modules explicitly; this adds K4All
```

### Testing

```bash
make test
```

This runs the pytest suite in `tests/` (constants, kickstart parsing, the
D-Bus service, the storage layout, packaging and the bootc contracts), then
compiles every module. `tests/Containerfile.test` runs the same tests against
a real Anaconda on Fedora.

## License

GPL-2.0-or-later
