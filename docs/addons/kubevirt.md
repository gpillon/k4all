# KubeVirt and CDI

KubeVirt runs virtual machines as objects of Kubernetes, next to the pods. CDI, the Containerized Data Importer, makes
their disks: from an image at a URL, from an upload, or as a clone. With them comes `virtctl`, the command for VMs.

They are optional: **k4all → Virtualization** in Headlamp, or `features.virt.enabled: true` in the ClusterConfig. The
console for the VMs is [Hangar](hangar.md), which comes with them.

The nodes should offer KVM, the virtualization of the CPU. Without it VMs run in software, and much slower:
`features.virt.emulation` decides. Feature gates and the storage for the state of VMs are on the same page of Headlamp.

```bash
kubectl get vms -A
```

[Virtualization](../virtualization.md) has the rest: who sets which setting, where disks can live, and what an upgrade does
with running VMs. Their own documentation: [KubeVirt's user guide](https://kubevirt.io/user-guide/) and
[CDI's documents](https://github.com/kubevirt/containerized-data-importer/tree/main/doc).
