/*
 * Test fixtures shaped like real k4all clusters: the installer's default
 * ClusterConfig and a subset of k4all-release.yaml, for a v2.6.0 cluster
 * (Traefik, as from v2.4.0; its operator kept at v0.3.0, so the
 * compatibility paths for older operators stay covered) and a v2.4.0
 * cluster that kept ingress-nginx (operator v0.5.0).
 */

import {
  AttachmentDefinitionObject,
  ClusterNetworkObject,
  FirewallRuleObject,
  NetworkBridgeObject,
  NetworkTestObject,
  NmstatePolicyObject,
  NodeNetworkStateObject,
} from './networkTypes';
import {
  CephClusterLike,
  ClusterConfigObject,
  ClusterUpgradeObject,
  ClusterUpgradeStatus,
  Finding,
  KubeVirtLike,
  NFSClass,
  NodeConfigObject,
  NodeInterface,
  NodeLike,
  ObjectRef,
  ReleaseInfo,
  ReleaseManifestObject,
  StorageClassLike,
  VeleroConfig,
} from './types';

export function defaultClusterConfig(): ClusterConfigObject {
  return {
    apiVersion: 'k4all.magesgate.com/v1alpha1',
    kind: 'ClusterConfig',
    metadata: { name: 'k4all-cluster-config', generation: 3, resourceVersion: '4711' },
    spec: {
      networking: { cni: { type: 'calico' }, firewalld: { enabled: false } },
      features: {
        virt: { enabled: false, emulation: 'auto' },
        argocd: { enabled: false },
        ovsCni: { enabled: false },
        ovsBridge: { enabled: true },
      },
      cluster: {
        apiEndPointUseHostName: false,
        customApiEndPoint: '',
        podNetwork: '10.100.0.1/18',
        serviceNetwork: '10.96.0.0/16',
        ha: {
          interface: 'auto',
          type: 'none',
          apiControlEndpoint: '',
          apiControlEndpointSubnetSize: '',
        },
      },
      ingress: { traefik: { dedicatedIP: '', isDefault: true }, cilium: { dedicatedIP: '' } },
      proxy: { httpProxy: '', httpsProxy: '', noProxy: '' },
      componentOverrides: {},
    },
    status: {
      observedGeneration: 3,
      activeCNI: 'calico',
      lastReconcileTime: '2026-11-17T10:00:00Z',
      conditions: [{ type: 'Reconciled', status: 'True', reason: 'Synced' }],
    },
  };
}

export function releaseManifest(): ReleaseManifestObject {
  return {
    apiVersion: 'k4all.magesgate.com/v1alpha1',
    kind: 'ReleaseManifest',
    metadata: { name: 'k4all', generation: 7, resourceVersion: '900' },
    spec: {
      osImage: {
        name: 'k4all-bootc',
        repository: 'ghcr.io/gpillon/k4all-bootc',
        imageTag: 'v2.6.0-amd64',
      },
      components: {
        calico: { type: 'manifest', version: 'v3.33.1', upgradePath: [{ version: 'v3.32.4' }] },
        cilium: { type: 'helm-oci', version: '1.20.4', dependsOn: ['gateway-api'] },
        'cilium-cli': { type: 'binary', version: 'v0.20.3', dependsOn: ['cilium'] },
        metallb: { type: 'manifest', version: 'v0.16.2', dependsOn: ['calico', 'cilium'] },
        'gateway-api': { type: 'manifest', version: 'v1.6.3' },
        'kube-vip': { type: 'static-pod', version: 'v1.3.1' },
        'ingress-nginx': {
          type: 'helm',
          version: '4.14.3',
          management: 'Removed',
          dependsOn: ['cert-manager', 'metallb'],
        },
        traefik: { type: 'helm', version: '42.4.0', dependsOn: ['cert-manager', 'metallb'] },
        'cert-manager': {
          type: 'helm',
          version: 'v1.21.3',
          dependsOn: ['calico', 'cilium'],
          upgradePath: [
            { version: 'v1.15.5' },
            { version: 'v1.16.5' },
            { version: 'v1.17.4' },
            { version: 'v1.18.6' },
            { version: 'v1.19.6' },
            { version: 'v1.20.5' },
          ],
        },
        headlamp: { type: 'helm', version: '0.46.0', dependsOn: ['cert-manager', 'traefik'] },
        kubevirt: { type: 'manifest', version: 'v1.9.1', featureGate: 'virt' },
        virtctl: {
          type: 'binary',
          version: 'v1.9.1',
          featureGate: 'virt',
          dependsOn: ['kubevirt'],
        },
        cdi: { type: 'manifest', version: 'v1.66.1', featureGate: 'virt', dependsOn: ['kubevirt'] },
        hangar: {
          type: 'manifest',
          version: 'v0.1.1',
          featureGate: 'virt',
          dependsOn: ['kubevirt', 'cdi'],
        },
        'hangar-node-agent': {
          type: 'manifest',
          version: 'v0.1.1',
          featureGate: 'virt',
          dependsOn: ['kubevirt'],
        },
        'kubevirt-manager': {
          type: 'manifest',
          management: 'Removed',
          version: 'v1.5.4',
          featureGate: 'virt',
        },
        cairn: { type: 'manifest', version: 'v0.1.1', featureGate: 'rook' },
        argocd: {
          type: 'helm',
          version: '10.18.0',
          featureGate: 'argocd',
          dependsOn: ['calico', 'cilium', 'traefik'],
        },
        'multus-cni': {
          type: 'manifest',
          version: 'v4.3.2',
          featureGate: 'ovsCni',
          dependsOn: ['calico', 'cilium'],
        },
        'ovs-cni': {
          type: 'manifest',
          version: 'v0.40.0',
          featureGate: 'ovsCni',
          dependsOn: ['multus-cni'],
        },
        'k4all-operator': { type: 'manifest', version: 'v0.3.0' },
      },
    },
    status: {
      conditions: [
        {
          type: 'Ready',
          status: 'True',
          reason: 'AllComponentsReconciled',
          message: '9/9 components installed',
        },
      ],
      components: {
        calico: { state: 'Installed', installedVersion: 'v3.33.1' },
        metallb: { state: 'Installed', installedVersion: 'v0.16.2' },
        'gateway-api': { state: 'Installed', installedVersion: 'v1.6.3' },
        'ingress-nginx': { state: 'Removed' },
        traefik: { state: 'Installed', installedVersion: '42.4.0' },
        'cert-manager': { state: 'Upgrading', installedVersion: 'v1.17.4' },
        headlamp: { state: 'Installed', installedVersion: '0.46.0' },
        kubevirt: { state: 'Skipped' },
        'k4all-operator': { state: 'Installed', installedVersion: 'v0.3.0' },
      },
    },
  };
}

export function node(
  name: string,
  extra: Partial<NodeLike['metadata']> = {},
  ip = '192.168.1.10'
): NodeLike {
  return {
    metadata: { name, labels: { 'node-role.kubernetes.io/control-plane': '' }, ...extra },
    status: {
      addresses: [{ type: 'InternalIP', address: ip }],
      conditions: [{ type: 'Ready', status: 'True' }],
      nodeInfo: {
        kubeletVersion: 'v1.36.2',
        osImage: 'Fedora Linux 45',
        containerRuntimeVersion: 'cri-o://1.36.0',
      },
    },
  };
}

/**
 * A v2.4.0 cluster that still runs ingress-nginx: its ReleaseManifest was
 * changed by hand to keep it, without Traefik (k4all's own has Traefik and
 * ingress-nginx Removed from v2.4.0, the first release with the plugin). The
 * ClusterConfig has spec.ingress.nginx only, as on clusters installed before
 * v2.4.0. Operator v0.5.0, as v2.4.0 pins it.
 */
export function clusterConfigNginx(): ClusterConfigObject {
  const cc = defaultClusterConfig();
  cc.spec!.ingress = { nginx: { dedicatedIP: '', isDefault: true }, cilium: { dedicatedIP: '' } };
  return cc;
}

export function releaseManifestNginx(): ReleaseManifestObject {
  const rm = releaseManifest();
  const components = rm.spec!.components!;
  delete components.traefik;
  components['ingress-nginx'] = {
    type: 'helm',
    version: '4.14.3',
    dependsOn: ['cert-manager', 'metallb'],
  };
  components['k4all-operator'] = { type: 'manifest', version: 'v0.5.0' };
  rm.spec!.osImage!.imageTag = 'v2.4.0-amd64';
  const status = rm.status!.components!;
  delete status.traefik;
  status['ingress-nginx'] = { state: 'Installed', installedVersion: '4.14.3' };
  status['k4all-operator'] = { state: 'Installed', installedVersion: 'v0.5.0' };
  return rm;
}

/** The ReleaseManifest as k4all v2.4.0 leaves it: Traefik, ingress-nginx Removed, operator v0.5.0. */
export function releaseManifestV240(): ReleaseManifestObject {
  const rm = releaseManifest();
  rm.spec!.osImage!.imageTag = 'v2.4.0-amd64';
  rm.spec!.components!['k4all-operator'] = { type: 'manifest', version: 'v0.5.0' };
  rm.status!.components!['k4all-operator'] = { state: 'Installed', installedVersion: 'v0.5.0' };
  return rm;
}

/**
 * The ReleaseManifest of k4all v2.7.0 (operator v0.6.0): Hangar and Cairn,
 * Rook/Ceph behind the rook gate, the snapshot controller, the metadata
 * service, kubevirt-manager Removed.
 */
export function releaseManifestV270(): ReleaseManifestObject {
  const rm = releaseManifest();
  rm.spec!.osImage!.imageTag = 'v2.7.0-amd64';
  const components = rm.spec!.components!;
  components['rook-ceph'] = {
    type: 'helm',
    version: '1.21.2',
    featureGate: 'rook',
    dependsOn: ['calico', 'cilium'],
  };
  components['ceph-csi-drivers'] = {
    type: 'helm',
    version: '1.1.0',
    featureGate: 'rook',
    dependsOn: ['rook-ceph'],
  };
  components['snapshot-controller'] = {
    type: 'manifest',
    version: 'v8.4.0',
    featureGate: 'snapshots',
    dependsOn: ['calico', 'cilium'],
  };
  components['k4all-metadata'] = {
    type: 'manifest',
    version: 'v0.6.0',
    featureGate: 'virtMetadata',
    dependsOn: ['kubevirt'],
  };
  components['k4all-operator'] = { type: 'manifest', version: 'v0.6.0' };
  rm.status!.components!['k4all-operator'] = { state: 'Installed', installedVersion: 'v0.6.0' };
  return rm;
}

/** A k4all v2.7.0 ClusterConfig after the hop from v2.6.x: virt on, none of the new fields set. */
export function clusterConfigV270(): ClusterConfigObject {
  const cc = defaultClusterConfig();
  cc.spec!.features!.virt = { enabled: true, emulation: 'auto' };
  return cc;
}

/** A Node with capacity: cpus logical CPUs, memory in GiB. */
export function nodeWithCapacity(
  name: string,
  cpus: number,
  memoryGi: number,
  opts: { worker?: boolean; type?: string; hugepages1Gi?: string } = {}
): NodeLike {
  const n = node(
    name,
    {
      labels: opts.worker ? {} : { 'node-role.kubernetes.io/control-plane': '' },
      annotations: opts.type ? { 'k4all.magesgate.com/node-type': opts.type } : undefined,
    },
    '192.168.1.' + (10 + name.length)
  );
  n.status!.capacity = {
    cpu: String(cpus),
    memory: `${memoryGi * 1024 * 1024}Ki`,
    'hugepages-1Gi': opts.hugepages1Gi ?? '0',
    'hugepages-2Mi': '0',
    pods: '110',
  };
  return n;
}

/** The KubeVirt CR of a cluster running KubeVirt version (developerConfiguration lists, k4all annotations). */
export function kubevirtCR(
  version = 'v1.9.1',
  opts: {
    featureGates?: string[];
    disabledFeatureGates?: string[];
    k4allOn?: string;
    k4allOff?: string;
    vmStateStorageClass?: string;
  } = {}
): KubeVirtLike {
  const annotations: Record<string, string> = {};
  if (opts.k4allOn !== undefined) {
    annotations['k4all.magesgate.com/feature-gates'] = opts.k4allOn;
  }
  if (opts.k4allOff !== undefined) {
    annotations['k4all.magesgate.com/disabled-feature-gates'] = opts.k4allOff;
  }
  return {
    metadata: { name: 'kubevirt', namespace: 'kubevirt', annotations },
    spec: {
      configuration: {
        developerConfiguration: {
          featureGates: opts.featureGates,
          disabledFeatureGates: opts.disabledFeatureGates,
        },
        vmStateStorageClass: opts.vmStateStorageClass,
      },
    },
    status: { observedKubeVirtVersion: version, phase: 'Deployed' },
  };
}

/** The fixture graph: a linear ladder, every release one hop after the previous one. */
const LADDER: ReleaseInfo[] = [
  {
    version: 'v2.4.0',
    kind: 'minor',
    minFrom: 'v2.3.0',
    kubernetes: '1.35.10',
    crio: '1.35',
    fedora: 43,
  },
  {
    version: 'v2.4.1',
    kind: 'patch',
    minFrom: 'v2.4.0',
    kubernetes: '1.35.10',
    crio: '1.35',
    fedora: 43,
    notes: 'Fixes.',
  },
  {
    version: 'v2.5.0',
    kind: 'minor',
    minFrom: 'v2.4.1',
    kubernetes: '1.35.10',
    crio: '1.35',
    fedora: 45,
    notes: 'Fedora 45.',
  },
  {
    version: 'v2.6.0',
    kind: 'minor',
    minFrom: 'v2.5.0',
    kubernetes: '1.36.4',
    crio: '1.36',
    fedora: 45,
    notes: 'Kubernetes 1.36.',
  },
  {
    version: 'v2.7.0',
    kind: 'minor',
    minFrom: 'v2.6.0',
    kubernetes: '1.36.4',
    crio: '1.36',
    fedora: 45,
    notes: 'Unattended join.',
  },
];

/** The releases newer than current, as the operator lists them (oldest first, with their path). */
export function availableReleases(current = 'v2.4.0'): ReleaseInfo[] {
  const start = LADDER.findIndex(r => r.version === current);
  return LADDER.slice(start + 1).map((r, i, newer) => ({
    ...r,
    path: newer.slice(0, i + 1).map(h => h.version),
  }));
}

export function releaseInfo(version: string): ReleaseInfo {
  return { ...LADDER.find(r => r.version === version)! };
}

/** The ClusterUpgrade as the operator keeps it on an idle three-node v2.4.0 cluster. */
export function clusterUpgrade(extra: Partial<ClusterUpgradeObject> = {}): ClusterUpgradeObject {
  return {
    apiVersion: 'k4all.magesgate.com/v1alpha1',
    kind: 'ClusterUpgrade',
    metadata: { name: 'k4all', generation: 1, resourceVersion: '50' },
    spec: { drain: { timeoutMinutes: 30 } },
    status: {
      phase: 'Idle',
      currentRelease: 'v2.4.0',
      currentReleaseInfo: releaseInfo('v2.4.0'),
      availableReleases: availableReleases('v2.4.0'),
      nodes: [
        { name: 'cp-1', role: 'bootstrap', release: 'v2.4.0', phase: 'Done' },
        { name: 'cp-2', role: 'control', release: 'v2.4.0', phase: 'Done' },
        { name: 'w-1', role: 'worker', release: 'v2.4.0', phase: 'Done' },
      ],
      graphUrl: 'https://github.com/gpillon/k4all/releases/latest/download/upgrade-graph.json',
      observedGeneration: 1,
      conditions: [
        {
          type: 'GraphAvailable',
          status: 'True',
          reason: 'Read',
          message: 'https://github.com/gpillon/k4all/releases/latest/download/upgrade-graph.json',
        },
        { type: 'Progressing', status: 'False', reason: 'Idle' },
        { type: 'Succeeded', status: 'False', reason: 'Idle' },
        { type: 'Failed', status: 'False', reason: 'Idle' },
      ],
    },
    ...extra,
  };
}

/** The same cluster upgrading to v2.6.0: hop v2.5.0 in progress, cp-2 draining. */
export function clusterUpgradeInProgress(): ClusterUpgradeObject {
  const cu = clusterUpgrade();
  cu.metadata.generation = 2;
  cu.spec = { targetRelease: 'v2.6.0', drain: { timeoutMinutes: 30 } };
  cu.status = {
    ...cu.status,
    phase: 'Progressing',
    message: 'v2.5.0: draining cp-2, 3 pods left',
    currentHop: 'v2.5.0',
    path: [
      {
        release: 'v2.4.1',
        kind: 'patch',
        phase: 'Done',
        startedAt: '2026-11-17T09:00:00Z',
        completedAt: '2026-11-17T09:27:00Z',
      },
      { release: 'v2.5.0', kind: 'minor', phase: 'InProgress', startedAt: '2026-11-17T09:30:00Z' },
      { release: 'v2.6.0', kind: 'minor', phase: 'Pending' },
    ],
    currentRelease: 'v2.4.1',
    currentReleaseInfo: releaseInfo('v2.4.1'),
    availableReleases: availableReleases('v2.4.1'),
    nodes: [
      {
        name: 'cp-1',
        role: 'bootstrap',
        release: 'v2.5.0',
        phase: 'Done',
        startedAt: '2026-11-17T09:30:00Z',
        completedAt: '2026-11-17T09:41:00Z',
      },
      {
        name: 'cp-2',
        role: 'control',
        release: 'v2.4.1',
        phase: 'Draining',
        message: '3 pods left',
        drainStartedAt: '2026-11-17T10:00:00Z',
        startedAt: '2026-11-17T10:00:00Z',
      },
      {
        name: 'w-1',
        role: 'worker',
        release: 'v2.4.1',
        phase: 'Pending',
        startedAt: '2026-11-17T09:15:00Z',
        completedAt: '2026-11-17T09:27:00Z',
      },
    ],
    observedGeneration: 2,
    conditions: [
      {
        type: 'GraphAvailable',
        status: 'True',
        reason: 'Read',
        message: 'https://example/graph.json',
      },
      {
        type: 'Progressing',
        status: 'True',
        reason: 'Progressing',
        message: 'v2.5.0: draining cp-2, 3 pods left',
      },
      { type: 'Succeeded', status: 'False', reason: 'Progressing' },
      { type: 'Failed', status: 'False', reason: 'Progressing' },
    ],
  };
  return cu;
}

// ------------------------------------------ Cluster patches (operator v0.8.0)

const V280: ReleaseInfo = {
  version: 'v2.8.0',
  kind: 'minor',
  minFrom: 'v2.7.8',
  kubernetes: '1.36.4',
  crio: '1.36',
  fedora: 45,
};

/** A cluster patch of v2.8.0, as the operator lists it (gpillon/k4all#300). */
export function clusterPatchInfo(version: string, path = [version]): ReleaseInfo {
  return {
    version,
    kind: 'patch',
    clusterPatch: true,
    kubernetes: '1.36.4',
    crio: '1.36',
    fedora: 45,
    notes: `operator for ${version}`,
    path,
  };
}

/**
 * A cluster of three nodes on v2.8.0 that synced the cluster patch v2.8.1,
 * with v2.8.2 (a cluster patch) and v2.8.3 (a node patch) ahead.
 */
export function clusterUpgradeOnClusterPatch(): ClusterUpgradeObject {
  const cu = clusterUpgrade();
  cu.status = {
    ...cu.status,
    currentRelease: 'v2.8.1',
    nodeRelease: 'v2.8.0',
    currentReleaseInfo: { ...clusterPatchInfo('v2.8.1'), path: undefined },
    availableReleases: [
      clusterPatchInfo('v2.8.2'),
      { ...V280, version: 'v2.8.3', kind: 'patch', minFrom: 'v2.8.0', path: ['v2.8.3'] },
    ],
    nodes: cu.status!.nodes!.map(n => ({ ...n, release: 'v2.8.0' })),
  };
  return cu;
}

/** Nodes on v2.7.8, with the cluster patch v2.8.1 two steps ahead: a hop, then the cluster step. */
export function clusterUpgradeToClusterPatch(): ClusterUpgradeObject {
  const cu = clusterUpgrade();
  cu.status = {
    ...cu.status,
    currentRelease: 'v2.7.8',
    nodeRelease: 'v2.7.8',
    currentReleaseInfo: { ...V280, version: 'v2.7.8', kind: 'patch' },
    availableReleases: [
      { ...V280, path: ['v2.8.0'] },
      clusterPatchInfo('v2.8.1', ['v2.8.0', 'v2.8.1']),
    ],
    nodes: cu.status!.nodes!.map(n => ({ ...n, release: 'v2.7.8' })),
  };
  return cu;
}

/**
 * The same upgrade at its cluster step: every node hopped to v2.8.0. The
 * bootstrap node says nothing yet, so the step waits; node sets what it says.
 */
export function clusterUpgradeAtClusterStep(
  sync: Partial<NonNullable<ClusterUpgradeStatus['nodes']>[number]> = {},
  message = ''
): ClusterUpgradeObject {
  const cu = clusterUpgradeToClusterPatch();
  cu.metadata.generation = 2;
  cu.spec = { targetRelease: 'v2.8.1', drain: { timeoutMinutes: 30 } };
  cu.status = {
    ...cu.status,
    phase: 'Progressing',
    message,
    observedGeneration: 2,
    currentRelease: 'v2.8.0',
    nodeRelease: 'v2.8.0',
    currentHop: 'v2.8.1',
    path: [
      {
        release: 'v2.8.0',
        kind: 'minor',
        phase: 'Done',
        startedAt: '2026-11-17T09:00:00Z',
        completedAt: '2026-11-17T09:40:00Z',
      },
      {
        release: 'v2.8.1',
        kind: 'patch',
        clusterPatch: true,
        phase: 'InProgress',
        startedAt: '2026-11-17T09:41:00Z',
      },
    ],
    availableReleases: [clusterPatchInfo('v2.8.1')],
    nodes: cu.status!.nodes!.map(n => ({
      ...n,
      release: 'v2.8.0',
      ...(n.role === 'bootstrap' ? sync : {}),
    })),
  };
  return cu;
}

/** Marks the in-progress fixture Failed, with the Failed condition the operator sets. */
export function failWith(
  cu: ClusterUpgradeObject,
  reason: string,
  message: string
): ClusterUpgradeObject {
  cu.status!.phase = 'Failed';
  cu.status!.message = message;
  cu.status!.conditions = (cu.status!.conditions ?? []).map(c =>
    c.type === 'Failed'
      ? { ...c, status: 'True', reason, message }
      : c.type === 'Progressing'
      ? { ...c, status: 'False', reason: 'Failed' }
      : c
  );
  return cu;
}

// ------------------------------------------ Upgrade readiness (operator v0.7.0)

/** The ReleaseManifest of k4all v2.7.2: k4all-operator v0.7.0 (upgrade readiness). */
export function releaseManifestV272(): ReleaseManifestObject {
  const rm = releaseManifestV270();
  rm.spec!.osImage!.imageTag = 'v2.7.2-amd64';
  rm.spec!.components!['hangar-guest-bridge'] = {
    type: 'manifest',
    version: 'v0.2.0',
    featureGate: 'virt',
    dependsOn: ['kubevirt'],
  };
  rm.spec!.components!['k4all-operator'] = { type: 'manifest', version: 'v0.7.0' };
  rm.status!.components!['k4all-operator'] = { state: 'Installed', installedVersion: 'v0.7.0' };
  return rm;
}

const CNPG = (name: string): ObjectRef => ({
  group: 'postgresql.cnpg.io',
  kind: 'Cluster',
  namespace: 'db',
  name,
});
const VM = (name: string): ObjectRef => ({
  group: 'kubevirt.io',
  kind: 'VirtualMachine',
  namespace: 'lab',
  name,
});

/** A single-instance CloudNativePG cluster: it blocks, with its three fixes. */
export function cnpgFinding(name = 'app-pg'): Finding {
  return {
    severity: 'Blocks',
    kind: 'CNPGSingleInstance',
    object: CNPG(name),
    message: `single-instance CloudNativePG primary ${name}-1: PDB ${name}-primary allows no disruption; its volume is on TopoLVM on this node`,
    remediations: [
      {
        remediation: 'cnpg-disable-pdb',
        target: CNPG(name),
        mode: 'ask',
        risk: 'Downtime',
        summary:
          'enablePDB false for the hop; the database is down until the node is back (its volume is on this node)',
      },
      {
        remediation: 'cnpg-maintenance-window',
        target: CNPG(name),
        mode: 'ask',
        risk: 'Downtime',
        summary: 'maintenance window for the hop, the pod waits for its node and volume',
      },
      {
        remediation: 'cnpg-add-replica',
        target: CNPG(name),
        mode: 'ask',
        risk: 'None',
        summary:
          'instances 1 -> 2 before the hop, back to 1 after: no downtime, needs room for a second volume',
      },
    ],
  };
}

/** A VM with evictionStrategy None: it shuts down with the drain. */
export function vmShutdownFinding(name = 'gpu-01', canMove = false): Finding {
  return {
    severity: 'Disrupts',
    kind: 'VMShutdown',
    object: VM(name),
    message: canMove
      ? 'evictionStrategy None: shuts down; it can move live to w-1'
      : `evictionStrategy None: shuts down; starts again only when this node is back (disk ${name}-rootdisk on TopoLVM here)`,
    remediations: [
      ...(canMove
        ? [
            {
              remediation: 'vm-migrate-first',
              target: VM(name),
              mode: 'ask',
              risk: 'None',
              summary: `move ${name} live to w-1 before the drain`,
            },
          ]
        : []),
      {
        remediation: 'vm-stop-start',
        target: VM(name),
        mode: 'ask',
        risk: 'Downtime',
        summary: 'clean stop before the drain, start after the hop',
      },
    ],
  };
}

/** A pod that declares no controller: it blocks, Accept (acknowledge) deletes it with the drain. */
export function barePodFinding(): Finding {
  const pod: ObjectRef = { kind: 'Pod', namespace: 'default', name: 'debug' };
  return {
    severity: 'Blocks',
    kind: 'BarePod',
    object: pod,
    message: 'pod default/debug declares no controller: the drain would delete it for good',
    remediations: [{ remediation: 'acknowledge', target: pod, mode: 'ask', risk: 'Downtime' }],
  };
}

/** A VM that no VirtualMachine makes again: it blocks from operator v0.9.0, which writes its uid. */
export function lostVmFinding(uid = 'u-1'): Finding {
  const vmi: ObjectRef = {
    group: 'kubevirt.io',
    kind: 'VirtualMachineInstance',
    namespace: 'default',
    name: 'ci',
  };
  return {
    severity: 'Blocks',
    kind: 'VMShutdown',
    object: vmi,
    uid,
    message:
      'a drain would shut the VM down for good: no VirtualMachine and no other controller makes it again; ' +
      'migrate it live, stop it yourself, or accept that it is lost',
    remediations: [{ remediation: 'acknowledge', target: vmi, mode: 'ask', risk: 'Downtime' }],
  };
}

/**
 * Ceph not healthy: it blocks every node; its one option is the gate
 * ceph-wait-health, which the operator writes in mode ask because the API
 * needs a mode.
 */
export function cephNotHealthyFinding(): Finding {
  const ceph: ObjectRef = {
    group: 'ceph.rook.io',
    kind: 'CephCluster',
    namespace: 'rook-ceph',
    name: 'rook-ceph',
  };
  return {
    severity: 'Blocks',
    kind: 'CephNotHealthy',
    object: ceph,
    message: 'HEALTH_WARN: OSD_NEARFULL (1 nearfull osd(s))',
    remediations: [
      {
        remediation: 'ceph-wait-health',
        target: ceph,
        mode: 'ask',
        risk: 'None',
        summary:
          'no node is drained until Ceph is HEALTH_OK (warnings a reboot cannot make worse aside)',
      },
    ],
  };
}

/**
 * A ClusterUpgrade idle on v2.4.0 with the readiness report for its newest
 * release, v2.7.0, four hops away (operator v0.7.0).
 */
export function clusterUpgradeWithReadiness(): ClusterUpgradeObject {
  const cu = clusterUpgrade();
  cu.status!.readiness = {
    checkedAt: '2026-11-17T09:00:00Z',
    release: 'v2.7.0',
    hops: 4,
    dryRun: true,
    summary: { blocks: 1, disrupts: 3, info: 3, vmShutdowns: 2, vmsDownUntilNodeBack: 1 },
    message:
      '1 thing will stop the upgrade; 2 VMs will shut down per hop, 1 of them until their node is back',
    cluster: [
      {
        severity: 'Info',
        kind: 'CephHealthy',
        object: {
          group: 'ceph.rook.io',
          kind: 'CephCluster',
          namespace: 'rook-ceph',
          name: 'rook-ceph',
        },
        message: 'HEALTH_OK',
      },
    ],
    nodes: [
      {
        name: 'cp-1',
        summary: { blocks: 1, disrupts: 2, info: 2, vmShutdowns: 1, vmsDownUntilNodeBack: 1 },
        findings: [
          vmShutdownFinding('gpu-01'),
          cnpgFinding(),
          {
            severity: 'Disrupts',
            kind: 'PinnedToNode',
            object: { kind: 'Pod', namespace: 'shop', name: 'cache-0' },
            message: 'nodeSelector admits only cp-1',
            remediations: [
              {
                remediation: 'acknowledge',
                target: { kind: 'Pod', namespace: 'shop', name: 'cache-0' },
                mode: 'ask',
                risk: 'Downtime',
              },
            ],
          },
          {
            severity: 'Info',
            kind: 'EmptyDir',
            object: { kind: 'Pod', namespace: 'shop', name: 'web-1' },
            message: '3 pods lose emptyDir volumes',
            count: 3,
          },
          {
            severity: 'Info',
            kind: 'CephDaemonsHere',
            object: { kind: 'Node', name: 'cp-1' },
            message: 'mon-a, osd-0 stop until cp-1 is back',
          },
        ],
        truncated: 0,
      },
      {
        name: 'cp-2',
        summary: { disrupts: 1, vmShutdowns: 1 },
        findings: [vmShutdownFinding('web-01', true)],
      },
      {
        name: 'w-1',
        summary: { info: 1 },
        findings: [
          {
            severity: 'Info',
            kind: 'OperatorHere',
            object: {
              kind: 'Pod',
              namespace: 'k4all-operator-system',
              name: 'k4all-operator-controller-manager-0',
            },
            message: 'k4all-operator runs here: it moves itself off last',
          },
        ],
        truncated: 2,
      },
    ],
  };
  return cu;
}

/** The in-progress upgrade with cp-2 held before its cordon, and a record of cp-1's hop (operator v0.7.0). */
export function clusterUpgradeBlocked(): ClusterUpgradeObject {
  const cu = clusterUpgradeInProgress();
  const cp2 = cu.status!.nodes!.find(n => n.name === 'cp-2')!;
  cp2.phase = 'Pending';
  cp2.reason = 'WaitingForApproval';
  cp2.message = 'waiting for an answer to cnpg-disable-pdb for db/app-pg';
  delete cp2.drainStartedAt;
  cp2.blockers = [cnpgFinding(), barePodFinding()];
  cu.status!.message = 'v2.5.0: cp-2 waits for an answer';
  cu.status!.conditions = [
    ...(cu.status!.conditions ?? []),
    {
      type: 'Blocked',
      status: 'True',
      reason: 'WaitingForApproval',
      message: 'cp-2 waits for an answer to cnpg-disable-pdb for db/app-pg',
    },
  ];
  cu.status!.remediations = [
    {
      id: 'rm-4c1f9a',
      remediation: 'vm-stop-start',
      target: VM('gpu-01'),
      node: 'cp-1',
      hop: 'v2.5.0',
      by: 'approval',
      phase: 'Applied',
      appliedAt: '2026-11-17T09:31:00Z',
      message: 'set spec.runStrategy Halted (was Always)',
    },
    {
      id: 'rm-77d0e2',
      remediation: 'vm-migrate-first',
      target: VM('web-01'),
      node: 'cp-1',
      hop: 'v2.5.0',
      by: 'auto',
      phase: 'Restored',
      appliedAt: '2026-11-17T09:30:30Z',
      message: 'migrated web-01 to w-1',
    },
  ];
  return cu;
}

const shopRef = (kind: 'Deployment' | 'PodDisruptionBudget', name: string): ObjectRef => ({
  group: kind === 'Deployment' ? 'apps' : 'policy',
  kind,
  namespace: 'shop',
  name,
});
const WEB_DEPLOYMENT: ObjectRef = shopRef('Deployment', 'web');

/** A budget that never allows a disruption: one replica more (on the Deployment), or relax it. */
export function pdbFinding(name = 'web'): Finding {
  const budget = shopRef('PodDisruptionBudget', name);
  return {
    severity: 'Blocks',
    kind: 'PDBNeverAllows',
    object: budget,
    message: `allows no disruption of pod shop/${name}-1 (1 of 1 pods healthy, 1 needed)`,
    remediations: [
      {
        remediation: 'pdb-scale-up',
        target: shopRef('Deployment', name),
        mode: 'ask',
        risk: 'None',
        summary: 'spec.replicas + 1 before the drain, the saved count back after the hop',
      },
      {
        remediation: 'pdb-relax-for-node',
        target: budget,
        mode: 'ask',
        risk: 'Downtime',
        summary: "the budget's guarantee is off for the hop; its saved spec back after",
      },
    ],
  };
}

/** The RemediationFailed finding k4all-operator writes for pdb-scale-up that never got ready. */
export function remediationFailedFinding(name = 'web'): Finding {
  return {
    severity: 'Blocks',
    kind: 'RemediationFailed',
    object: shopRef('Deployment', name),
    message:
      'pdb-scale-up failed: not ready after 10 minutes (readyWhen: pdbs.all(b, b.allowed > 0))',
    remediations: [pdbFinding(name).remediations![0]],
  };
}

/**
 * The blocked upgrade with cp-2 held by a fix that failed: pdb-scale-up,
 * approved for v2.6.0, was not ready in time and was put back.
 */
export function clusterUpgradeFixFailed(): ClusterUpgradeObject {
  const cu = clusterUpgradeBlocked();
  cu.spec!.approvals = [
    { remediation: 'pdb-scale-up', target: WEB_DEPLOYMENT, decision: 'Apply', release: 'v2.6.0' },
  ];
  const cp2 = cu.status!.nodes!.find(n => n.name === 'cp-2')!;
  cp2.reason = 'DrainBlocked';
  cp2.message = remediationFailedFinding().message;
  cp2.blockers = [remediationFailedFinding()];
  cu.status!.remediations = [
    ...(cu.status!.remediations ?? []),
    {
      id: 'rm-5be03c',
      remediation: 'pdb-scale-up',
      target: WEB_DEPLOYMENT,
      node: 'cp-2',
      hop: 'v2.5.0',
      by: 'approval',
      phase: 'Failed',
      appliedAt: '2026-11-17T09:50:00Z',
      message: 'apply failed: not ready after 10 minutes (readyWhen: pdbs.all(b, b.allowed > 0))',
    },
  ];
  cu.status!.readiness = {
    checkedAt: '2026-11-17T10:00:00Z',
    release: 'v2.6.0',
    hops: 2,
    dryRun: true,
    summary: { blocks: 1 },
    nodes: [
      { name: 'cp-1', findings: [] },
      { name: 'cp-2', summary: { blocks: 1 }, findings: [pdbFinding()] },
      { name: 'w-1', findings: [] },
    ],
  };
  return cu;
}

/**
 * Two fixes of cp-2 failed, shop/web's and shop/api's, both approved for
 * v2.6.0. Retry on web's card: k4all-operator dropped its record, and web's
 * fix waits while api's failed fix holds the node, unanswered
 * (gpillon/k4all-operator#110, gpillon/k4all#204). The retry annotation is
 * gone already: the operator reads it at once.
 */
export function clusterUpgradeRetryWaits(): ClusterUpgradeObject {
  const cu = clusterUpgradeFixFailed();
  cu.spec!.approvals = [
    { remediation: 'pdb-scale-up', target: WEB_DEPLOYMENT, decision: 'Apply', release: 'v2.6.0' },
    {
      remediation: 'pdb-scale-up',
      target: shopRef('Deployment', 'api'),
      decision: 'Apply',
      release: 'v2.6.0',
    },
  ];
  const cp2 = cu.status!.nodes!.find(n => n.name === 'cp-2')!;
  cp2.message = `held: RemediationFailed shop/api: ${remediationFailedFinding('api').message}`;
  cp2.blockers = [remediationFailedFinding('api')];
  cu.status!.remediations = [
    ...(cu.status!.remediations ?? []).filter(r => r.id !== 'rm-5be03c'),
    {
      id: 'rm-a91e20',
      remediation: 'pdb-scale-up',
      target: shopRef('Deployment', 'api'),
      node: 'cp-2',
      hop: 'v2.5.0',
      by: 'approval',
      phase: 'Failed',
      appliedAt: '2026-11-17T09:50:00Z',
      message: 'apply failed: not ready after 10 minutes (readyWhen: pdbs.all(b, b.allowed > 0))',
    },
  ];
  cu.status!.readiness!.summary = { blocks: 2 };
  cu.status!.readiness!.nodes = [
    { name: 'cp-1', findings: [] },
    { name: 'cp-2', summary: { blocks: 2 }, findings: [pdbFinding('web'), pdbFinding('api')] },
    { name: 'w-1', findings: [] },
  ];
  return cu;
}

/**
 * The fixed upgrade just stopped (gpillon/k4all#203): spec.targetRelease
 * cleared while cp-2 waited for its fix. k4all-operator rebuilds the status
 * without a target: no path, no currentHop, every node Done (its default
 * when no hop is to run); it puts the fix back for cp-2 (reason Restoring)
 * and stays Progressing meanwhile. cp-1 hopped to v2.5.0; cp-2 and w-1 never
 * did.
 */
export function clusterUpgradeStopping(): ClusterUpgradeObject {
  const cu = clusterUpgradeFixFailed();
  cu.metadata.generation = 3;
  delete cu.spec!.targetRelease;
  const putBack = 'putting back what k4all changed: pdb-scale-up on Deployment shop/web for cp-2';
  cu.status = {
    ...cu.status,
    phase: 'Progressing',
    message: putBack,
    currentRelease: 'v2.4.1',
    currentReleaseInfo: releaseInfo('v2.4.1'),
    availableReleases: availableReleases('v2.4.1'),
    observedGeneration: 3,
    nodes: [
      {
        name: 'cp-1',
        role: 'bootstrap',
        release: 'v2.5.0',
        phase: 'Done',
        startedAt: '2026-11-17T09:30:00Z',
        completedAt: '2026-11-17T09:41:00Z',
      },
      {
        name: 'cp-2',
        role: 'control',
        release: 'v2.4.1',
        phase: 'Done',
        reason: 'Restoring',
        message: 'k4all is putting back what it changed for its drain',
      },
      {
        name: 'w-1',
        role: 'worker',
        release: 'v2.4.1',
        phase: 'Done',
        startedAt: '2026-11-17T09:15:00Z',
        completedAt: '2026-11-17T09:27:00Z',
      },
    ],
    remediations: [
      {
        id: 'rm-5be03c',
        remediation: 'pdb-scale-up',
        target: WEB_DEPLOYMENT,
        node: 'cp-2',
        hop: 'v2.5.0',
        by: 'approval',
        phase: 'Restoring',
        appliedAt: '2026-11-17T10:02:00Z',
        message: 'put back spec.replicas=1',
      },
    ],
    conditions: [
      {
        type: 'GraphAvailable',
        status: 'True',
        reason: 'Read',
        message: 'https://example/graph.json',
      },
      { type: 'Progressing', status: 'True', reason: 'Progressing', message: putBack },
      { type: 'Succeeded', status: 'False', reason: 'Progressing' },
      { type: 'Failed', status: 'False', reason: 'Progressing' },
      { type: 'Blocked', status: 'True', reason: 'Restoring', message: putBack },
    ],
  };
  delete cu.status.path;
  delete cu.status.currentHop;
  return cu;
}

/** The finding kinds of the seed set (gpillon/k4all-operator#58) and of its embedded rules. */
export const SEED_FINDING_KINDS = [
  'PDBNeverAllows',
  'CNPGSingleInstance',
  'CNPGSwitchover',
  'PDBExhausted',
  'PDBSequential',
  'VMNotMigratable',
  'VMShutdown',
  'VMLiveMigrates',
  'NodeBoundVolume',
  'PinnedToNode',
  'NoRoomElsewhere',
  'BarePod',
  'Capacity',
  'AllReplicasHere',
  'EmptyDir',
  'StopsAtReboot',
  'SingleNodeShortStop',
  'OperatorHere',
  'CephNotHealthy',
  'CephHealthy',
  'CephDaemonsHere',
  'RookOSDBudget',
  'RookMonBudget',
  'CephBelowMinSize',
  'CephNoRedundancy',
  'EtcdMemberAway',
  'RookUpdateStalls',
  'NodeNotReady',
  'PDBShort',
  'EvictionRefused',
  'RemediationFailed',
];

// ------------------------------------------- Rook settings of k4all v2.7.2

/** A Node of arch, with the x86-64 level k4all-upgrade publishes (none: a release before v2.7.2). */
export function nodeWithLevel(name: string, level?: string, arch = 'amd64'): NodeLike {
  const n = node(name, {
    annotations: level ? { 'k4all.magesgate.com/x86-64-level': level } : undefined,
  });
  n.status!.nodeInfo!.architecture = arch;
  return n;
}

/**
 * The CephCluster k4all created (rook-ceph/rook-ceph), with its crash
 * collector as crash (null: not in the spec) and the field manager that
 * last wrote spec.crashCollector.disable.
 */
export function cephClusterK4all(
  crash: { disable?: boolean; daysToRetain?: number } | null = {
    disable: false,
    daysToRetain: 30,
  },
  manager = 'k4all-operator-seed'
): CephClusterLike {
  return {
    apiVersion: 'ceph.rook.io/v1',
    kind: 'CephCluster',
    metadata: {
      name: 'rook-ceph',
      namespace: 'rook-ceph',
      generation: 4,
      resourceVersion: '81234',
      managedFields: crash
        ? [
            {
              manager,
              operation: manager === 'k4all-operator-seed' ? 'Apply' : 'Update',
              fieldsV1: { 'f:spec': { 'f:crashCollector': { 'f:disable': {} } } },
            },
            {
              manager: 'rook',
              operation: 'Update',
              subresource: 'status',
              fieldsV1: { 'f:status': {} },
            },
          ]
        : [],
    },
    spec: {
      ...(crash ? { crashCollector: crash } : {}),
      storage: { useAllNodes: true, useAllDevices: true },
    },
    status: { phase: 'Ready', ceph: { health: 'HEALTH_OK' } },
  };
}

// ------------------------------------------- NFS StorageClasses of k4all v2.7.2

/** k4all v2.7.2's ReleaseManifest with csi-driver-nfs (gate nfs, namespace csi-nfs). */
export function releaseManifestV272Nfs(): ReleaseManifestObject {
  const rm = releaseManifestV272();
  rm.spec!.components!['csi-driver-nfs'] = {
    type: 'helm',
    version: '4.13.6',
    namespace: 'csi-nfs',
    featureGate: 'nfs',
    dependsOn: ['calico', 'cilium'],
  };
  return rm;
}

/** An entry on the test server nas.example.lan, as the add dialog writes one. */
export function nfsEntry(name: string, share: string, extra: Partial<NFSClass> = {}): NFSClass {
  return {
    name,
    server: 'nas.example.lan',
    share,
    nfsVersion: '4.1',
    subDir: '${pvc.metadata.namespace}/${pvc.metadata.name}-${pv.metadata.name}',
    reclaimPolicy: 'Delete',
    onDelete: 'delete',
    mountPermissions: '0',
    ...extra,
  };
}

/**
 * A k4all v2.7.2 ClusterConfig with NFS on and a test server with four
 * exports, one per probe result: numeric owners, user names, root squashed,
 * and SELinux labels over NFS 4.2; nas is the default for VMs. The status
 * also has a removed entry whose volumes still exist.
 */
export function clusterConfigNfs(): ClusterConfigObject {
  const cc = clusterConfigV270();
  cc.metadata.generation = 7;
  cc.spec!.features!.nfs = {
    enabled: true,
    classes: [
      nfsEntry('nas', '/srv/nfs/numeric', { defaultForVMs: true }),
      nfsEntry('nas-names', '/srv/nfs/names'),
      nfsEntry('nas-squash', '/srv/nfs/squash', { reclaimPolicy: 'Retain', onDelete: 'archive' }),
      nfsEntry('nas-labeled', '/srv/nfs/labeled', { nfsVersion: '4.2' }),
    ],
  };
  const at = '2026-11-24T02:20:00Z';
  cc.status = {
    ...cc.status,
    features: {
      virtReady: true,
      nfs: {
        classes: [
          {
            name: 'nas',
            storageClass: 'nas',
            inSpec: true,
            persistentVolumes: 12,
            persistentVolumesOtherOptions: 0,
            probe: { reachable: true, owners: 'numeric', labeledNFS: false, at },
          },
          {
            name: 'nas-names',
            storageClass: 'nas-names',
            inSpec: true,
            persistentVolumes: 0,
            persistentVolumesOtherOptions: 0,
            probe: {
              reachable: true,
              owners: 'names',
              labeledNFS: false,
              at,
              message:
                'chown to 4242:4243: Invalid argument: the server maps NFSv4 owners to names, and refuses numeric ones',
            },
          },
          {
            name: 'nas-squash',
            storageClass: 'nas-squash',
            inSpec: true,
            persistentVolumes: 3,
            persistentVolumesOtherOptions: 1,
            probe: {
              reachable: true,
              owners: 'squashed',
              labeledNFS: false,
              at,
              message:
                'root is squashed: chown to 4242:4243 is not permitted, and the file belongs to 65534:65534: apps running as root cannot chown',
            },
          },
          {
            name: 'nas-labeled',
            storageClass: 'nas-labeled',
            inSpec: true,
            persistentVolumes: 0,
            persistentVolumesOtherOptions: 0,
            probe: {
              reachable: true,
              owners: 'numeric',
              labeledNFS: true,
              at,
              message:
                '; the server exports SELinux labels (system_u:object_r:container_file_t:s0:c4,c7 on worker-2): volumes shared by several pods break there; use NFS 4.1',
            },
          },
          {
            name: 'old-nas',
            storageClass: '',
            inSpec: false,
            persistentVolumes: 2,
            persistentVolumesOtherOptions: 0,
          },
        ],
      },
    },
  };
  return cc;
}

/** A StorageClass of the fixtures: k4all's marks for an NFS entry, a default, a creation time. */
export function storageClass(
  name: string,
  opts: { provisioner?: string; nfsEntry?: boolean; isDefault?: boolean; created?: string } = {}
): StorageClassLike {
  const labels: Record<string, string> = {};
  const annotations: Record<string, string> = {};
  if (opts.nfsEntry) {
    labels['k4all.magesgate.com/component'] = 'csi-driver-nfs';
    annotations['k4all.magesgate.com/nfs-class'] = name;
  }
  if (opts.isDefault !== undefined) {
    annotations['storageclass.kubernetes.io/is-default-class'] = String(opts.isDefault);
  }
  return {
    metadata: {
      name,
      creationTimestamp: opts.created ?? '2026-11-20T10:00:00Z',
      ...(Object.keys(labels).length ? { labels } : {}),
      ...(Object.keys(annotations).length ? { annotations } : {}),
    },
    provisioner: opts.provisioner ?? 'nfs.csi.k8s.io',
  };
}

/** The StorageClasses of clusterConfigNfs: TopoLVM the default, the four NFS classes, a console's. */
export function nfsStorageClasses(): StorageClassLike[] {
  return [
    storageClass('topolvm-provisioner', {
      provisioner: 'topolvm.io',
      isDefault: true,
      created: '2026-11-01T08:00:00Z',
    }),
    ...['nas', 'nas-names', 'nas-squash', 'nas-labeled'].map(n =>
      storageClass(n, { nfsEntry: true, isDefault: false })
    ),
    storageClass('console-nfs'),
  ];
}

// ------------------------------------------------------------ Velero backups

/**
 * The ReleaseManifest with Velero (k4all-release.yaml's velero and cellar
 * components, gate velero) and the first operator that knows features.velero.
 */
export function releaseManifestVelero(): ReleaseManifestObject {
  const rm = releaseManifestV272();
  rm.spec!.components!.velero = {
    type: 'helm',
    version: '12.2.5',
    featureGate: 'velero',
    dependsOn: ['calico', 'cilium', 'snapshot-controller'],
  };
  rm.spec!.components!.cellar = {
    type: 'manifest',
    version: 'v0.1.0',
    featureGate: 'velero',
    dependsOn: ['velero'],
  };
  rm.spec!.components!['k4all-operator'] = { type: 'manifest', version: 'v0.7.3' };
  rm.status!.components!['k4all-operator'] = { state: 'Installed', installedVersion: 'v0.7.3' };
  return rm;
}

/** A ClusterConfig with Velero on (velero as given), and VeleroReady when reason is set. */
export function clusterConfigVelero(
  velero: VeleroConfig = { enabled: true },
  ready?: { status: string; reason: string; message?: string }
): ClusterConfigObject {
  const cc = clusterConfigV270();
  cc.spec!.features!.virt = { enabled: false };
  cc.spec!.features!.velero = velero;
  if (ready) {
    cc.status = {
      ...cc.status,
      conditions: [{ type: 'VeleroReady', message: '', ...ready }],
    };
  }
  return cc;
}

// ------------------------------------------------------------ node network

const K4ALL_API = 'k4all.magesgate.com/v1alpha1';

/** An up 10 Gb/s NIC of the network fixtures. */
export function nic(name: string, extra: Partial<NodeInterface> = {}): NodeInterface {
  return { name, type: 'ethernet', state: 'up', mtu: 1500, speedMbps: 10000, ...extra };
}

export function networkNodeConfig(
  nodeName: string,
  nodeType: string,
  interfaces: NodeInterface[],
  network: Partial<NonNullable<NonNullable<NodeConfigObject['status']>['network']>> = {},
  firewall?: NonNullable<NodeConfigObject['status']>['firewall']
): NodeConfigObject {
  return {
    metadata: { name: nodeName, resourceVersion: '1' },
    status: {
      nodeName,
      nodeType,
      network: {
        interfaces,
        dnsServers: ['192.168.1.1'],
        observedAt: '2026-12-19T10:00:00Z',
        ...network,
      },
      ...(firewall ? { firewall } : {}),
    },
  };
}

export interface NetworkFixture {
  nodes: NodeLike[];
  nodeConfigs: NodeConfigObject[];
  bridges: NetworkBridgeObject[];
  networks: ClusterNetworkObject[];
  tests: NetworkTestObject[];
  firewallRules: FirewallRuleObject[];
}

/**
 * The smallest cluster: one node with one NIC that carries its address, no
 * bridge, nothing configured, firewalld not running (the lab VM).
 */
export function networkSingleNode(): NetworkFixture {
  return {
    nodes: [node('k4all-1', {}, '192.168.6.200')],
    nodeConfigs: [
      networkNodeConfig(
        'k4all-1',
        'bootstrap',
        [
          nic('ens18', {
            mac: 'BC:24:11:00:00:01',
            addresses: ['192.168.6.200/24'],
            dhcp: true,
            management: true,
          }),
        ],
        { defaultRouteInterface: 'ens18', defaultGateway: '192.168.6.1' },
        { running: false }
      ),
    ],
    bridges: [],
    networks: [],
    tests: [],
    firewallRules: [],
  };
}

function labInterfaces(n: number, opts: { eno4Up?: boolean } = {}): NodeInterface[] {
  const mac = (i: number) => `3C:EC:EF:00:0${n}:0${i}`;
  const sw = (port: number) => ({
    neighbor: { systemName: 'sw-core-1', portID: `Te1/0/${(n - 1) * 4 + port}` },
  });
  return [
    {
      name: 'br-data',
      type: 'ovs-bridge',
      state: 'up',
      mtu: 9000,
      bridge: 'br-data',
      ports: ['bond-br-data', 'storage', 'migration'],
    },
    {
      name: 'bond-br-data',
      type: 'bond',
      state: 'up',
      mtu: 9000,
      bondMode: '802.3ad',
      controller: 'br-data',
      bridge: 'br-data',
      ports: ['eno2', 'eno3'],
    },
    {
      name: 'br-mgmt',
      type: 'ovs-bridge',
      state: 'up',
      mtu: 1500,
      bridge: 'br-mgmt',
      ports: ['br-mgmt', 'eno1'],
    },
    {
      name: 'br-mgmt',
      type: 'ovs-interface',
      state: 'up',
      mtu: 1500,
      mac: mac(1),
      addresses: [`192.168.1.1${n}/24`],
      controller: 'br-mgmt',
      bridge: 'br-mgmt',
      management: true,
    },
    nic('eno1', {
      mac: mac(1),
      speedMbps: 1000,
      controller: 'br-mgmt',
      bridge: 'br-mgmt',
      ...sw(1),
    }),
    nic('eno2', {
      mac: mac(2),
      mtu: 9000,
      controller: 'bond-br-data',
      bridge: 'br-data',
      ...sw(2),
    }),
    nic('eno3', {
      mac: mac(3),
      mtu: 9000,
      controller: 'bond-br-data',
      bridge: 'br-data',
      ...sw(3),
    }),
    opts.eno4Up === false
      ? nic('eno4', { mac: mac(4), state: 'down', speedMbps: 0 })
      : nic('eno4', { mac: mac(4), ...sw(4) }),
    {
      name: 'storage',
      type: 'ovs-interface',
      state: 'up',
      mtu: 9000,
      addresses: [`192.168.20.1${n}/24`],
      controller: 'br-data',
      vlan: 20,
      network: 'storage',
    },
  ];
}

/**
 * Three nodes with four NICs each: eno1 under br-mgmt, the bridge of the main interface
 * (it carries the node's main address), eno2 + eno3 bonded (LACP) under
 * br-data, eno4 free (no link on node-3). On br-data: storage (VLAN 20,
 * node addresses), workloads (VLAN 30, a workload network that VMs and pods
 * attach to; its last change waits for a confirmation) and migration (VLAN
 * 40), whose rollout failed on node-2 and never reached node-3. firewalld
 * runs on the three nodes. node-1 and node-2 are in rack a, node-3 in rack
 * b; node-3's hostname label is node-3.lab, not its name.
 */
export function networkLab(): NetworkFixture {
  const names = ['node-1', 'node-2', 'node-3'];
  const types = ['bootstrap', 'control', 'worker'];
  const firewall = (n: number) => ({
    running: true,
    defaultZone: 'public',
    appliedHash: '9f2c41',
    observedAt: '2026-12-19T10:00:00Z',
    zones: [
      {
        name: 'public',
        interfaces: ['br-mgmt', 'storage'],
        services: ['ssh', 'dhcpv6-client'],
        ports: ['6443/tcp', '10250/tcp'],
      },
    ],
    k4allPorts:
      n === 3
        ? ['2049/tcp from 192.168.20.0/24']
        : ['2049/tcp from 192.168.20.0/24', '3300/tcp', '6789/tcp'],
  });
  return {
    nodes: names.map((name, i) =>
      node(
        name,
        {
          labels: {
            ...(i === 2
              ? { 'node-role.kubernetes.io/worker': '' }
              : { 'node-role.kubernetes.io/control-plane': '' }),
            'kubernetes.io/hostname': i === 2 ? 'node-3.lab' : name,
            rack: i === 2 ? 'b' : 'a',
          },
        },
        `192.168.1.1${i + 1}`
      )
    ),
    nodeConfigs: names.map((name, i) =>
      networkNodeConfig(
        name,
        types[i],
        labInterfaces(i + 1, { eno4Up: i !== 2 }),
        { defaultRouteInterface: 'br-mgmt', defaultGateway: '192.168.1.1' },
        firewall(i + 1)
      )
    ),
    bridges: [
      {
        apiVersion: K4ALL_API,
        kind: 'NetworkBridge',
        metadata: {
          name: 'br-mgmt',
          generation: 1,
          resourceVersion: '900',
          annotations: {
            'network.k4all.magesgate.com/confirmed-generation': '1',
            'network.k4all.magesgate.com/last-confirmed-spec': '{"uplink":{"defaultRoute":true}}',
          },
        },
        spec: { description: 'Management', uplink: { defaultRoute: true } },
        status: {
          observedGeneration: 1,
          phase: 'Ready',
          nodes: names.map(name => ({
            name,
            phase: 'Ready',
            uplink: ['eno1'],
            carriesNodeAddress: true,
          })),
          confirmation: { generation: 1, state: 'Confirmed' },
        },
      },
      {
        apiVersion: K4ALL_API,
        kind: 'NetworkBridge',
        metadata: { name: 'br-data', generation: 2, resourceVersion: '901' },
        spec: {
          description: 'Storage, VM and pod traffic',
          uplink: { interfaces: ['eno2', 'eno3'], bond: { mode: '802.3ad' } },
          mtu: 9000,
        },
        status: {
          observedGeneration: 2,
          phase: 'Ready',
          nodes: names.map(name => ({
            name,
            phase: 'Ready',
            uplink: ['eno2', 'eno3'],
            bond: 'bond-br-data',
          })),
        },
      },
    ],
    networks: [
      {
        apiVersion: K4ALL_API,
        kind: 'ClusterNetwork',
        metadata: { name: 'storage', generation: 1, resourceVersion: '910' },
        spec: {
          bridge: 'br-data',
          vlan: 20,
          mtu: 9000,
          roles: ['storage'],
          cidr: '192.168.20.0/24',
          gateway: '192.168.20.1',
          nodeAccess: {
            mode: 'Static',
            addresses: names.map((n, i) => ({ node: n, address: `192.168.20.1${i + 1}/24` })),
          },
        },
        status: {
          observedGeneration: 1,
          phase: 'Ready',
          interfaceName: 'storage',
          nodes: names.map((name, i) => ({
            name,
            phase: 'Ready',
            address: `192.168.20.1${i + 1}/24`,
          })),
        },
      },
      {
        apiVersion: K4ALL_API,
        kind: 'ClusterNetwork',
        metadata: {
          name: 'workloads',
          generation: 3,
          resourceVersion: '911',
          annotations: {
            'network.k4all.magesgate.com/confirm-timeout': '2m',
            'network.k4all.magesgate.com/last-confirmed-spec':
              '{"bridge":"br-data","vlan":31,"roles":["workload"],"workloadAccess":{"enabled":true}}',
          },
        },
        spec: {
          bridge: 'br-data',
          vlan: 30,
          roles: ['workload'],
          cidr: '192.168.30.0/24',
          workloadAccess: { enabled: true },
        },
        status: {
          observedGeneration: 3,
          phase: 'Ready',
          nodes: names.map(name => ({ name, phase: 'Ready' })),
          attachments: [{ namespace: 'default', name: 'workloads' }],
          confirmation: {
            generation: 3,
            state: 'Waiting',
            deadline: '2026-12-19T10:02:00Z',
            message: 'The change is on the nodes: confirm it, or it is undone.',
          },
        },
      },
      {
        apiVersion: K4ALL_API,
        kind: 'ClusterNetwork',
        metadata: { name: 'migration', generation: 1, resourceVersion: '912' },
        spec: {
          bridge: 'br-data',
          vlan: 40,
          roles: ['migration'],
          cidr: '192.168.40.0/24',
          nodeAccess: {
            mode: 'Static',
            addresses: names.map((n, i) => ({ node: n, address: `192.168.40.1${i + 1}/24` })),
          },
        },
        status: {
          observedGeneration: 1,
          phase: 'Failed',
          message: 'node-2 failed: the rollout stopped, node-3 was not touched',
          interfaceName: 'migration',
          nodes: [
            { name: 'node-1', phase: 'Ready', address: '192.168.40.11/24' },
            {
              name: 'node-2',
              phase: 'Failed',
              message:
                'nmstate rolled the node back: failed to verify the state, the API server did not answer',
            },
            { name: 'node-3', phase: 'Pending' },
          ],
        },
      },
    ],
    tests: [
      {
        apiVersion: K4ALL_API,
        kind: 'NetworkTest',
        metadata: {
          name: 'test-storage-x7k2p',
          creationTimestamp: '2026-12-19T09:50:00Z',
          resourceVersion: '920',
        },
        spec: { network: 'storage', targets: ['192.168.20.1'], mtu: 9000 },
        status: {
          phase: 'Failed',
          message:
            '2 of 3 nodes reach each other on storage; node-3 does not pass MTU 9000 to node-1',
          startTime: '2026-12-19T09:50:01Z',
          completionTime: '2026-12-19T09:50:14Z',
          nodes: names.map((name, i) => ({
            name,
            interface: 'storage',
            address: `192.168.20.1${i + 1}`,
          })),
          results: [
            ...names.flatMap((from, i) =>
              names
                .filter(to => to !== from)
                .map(to => ({
                  from,
                  to,
                  kind: 'node',
                  address: `192.168.20.1${names.indexOf(to) + 1}`,
                  reachable: true,
                  lossPercent: 0,
                  rtt: `0.${3 + i}1 ms`,
                  mtuOK: !(from === 'node-3' && to === 'node-1'),
                  mac: `3C:EC:EF:00:0${names.indexOf(to) + 1}:02`,
                }))
            ),
            ...names.map(from => ({
              from,
              to: '192.168.20.1',
              kind: 'target',
              address: '192.168.20.1',
              reachable: from !== 'node-2',
              lossPercent: from === 'node-2' ? 100 : 0,
              ...(from === 'node-2' ? { message: 'no answer' } : { rtt: '0.62 ms', mtuOK: true }),
            })),
          ],
        },
      },
      {
        apiVersion: K4ALL_API,
        kind: 'NetworkTest',
        metadata: {
          name: 'probe-br-data-vlan50-q9m4t',
          creationTimestamp: '2026-12-19T09:58:00Z',
          resourceVersion: '921',
        },
        spec: { probe: { bridge: 'br-data', vlan: 50 }, nodes: ['node-1', 'node-2'] },
        status: {
          phase: 'Running',
          startTime: '2026-12-19T09:58:01Z',
          nodes: [
            { name: 'node-1', interface: 'k4t50a', address: '169.254.77.1' },
            { name: 'node-2', interface: 'k4t50a', address: '169.254.77.2' },
          ],
          results: [
            {
              from: 'node-1',
              to: 'node-2',
              kind: 'node',
              address: '169.254.77.2',
              reachable: true,
              lossPercent: 0,
              rtt: '0.38 ms',
            },
          ],
        },
      },
    ],
    firewallRules: [
      {
        apiVersion: K4ALL_API,
        kind: 'FirewallRule',
        metadata: { name: 'nfs', generation: 1, resourceVersion: '930' },
        spec: {
          description: 'NFS exports of the nodes',
          ports: [{ port: 2049, protocol: 'TCP' }],
          network: 'storage',
        },
        status: {
          observedGeneration: 1,
          phase: 'Ready',
          nodes: names.map(name => ({ name, phase: 'Ready' })),
        },
      },
      {
        apiVersion: K4ALL_API,
        kind: 'FirewallRule',
        metadata: {
          name: 'cairn-ceph-mon',
          generation: 1,
          resourceVersion: '931',
          labels: { 'app.kubernetes.io/managed-by': 'cairn' },
        },
        spec: {
          description: 'Ceph monitors on the host network',
          nodeSelector: { matchLabels: { 'node-role.kubernetes.io/control-plane': '' } },
          ports: [
            { port: 3300, protocol: 'TCP' },
            { port: 6789, protocol: 'TCP' },
          ],
        },
        status: {
          observedGeneration: 1,
          phase: 'Ready',
          nodes: [
            { name: 'node-1', phase: 'Ready' },
            { name: 'node-2', phase: 'Ready' },
            { name: 'node-3', phase: 'Skipped' },
          ],
        },
      },
    ],
  };
}

/**
 * A NodeNetworkState as nmstate writes it, for a node where the legacy
 * bridge of features.ovsBridge took ens18, with a free ens19 and a CNI's
 * interfaces: cni is "calico" or "cilium".
 */
export function nodeNetworkState(
  name = 'k4all-1',
  cni: 'calico' | 'cilium' = 'calico'
): NodeNetworkStateObject {
  const cniInterfaces =
    cni === 'calico'
      ? [
          { name: 'cali3a1f0b2c4d5', type: 'veth', state: 'up' },
          { name: 'vxlan.calico', type: 'vxlan', state: 'up' },
          { name: 'tunl0', type: 'ip-tunnel', state: 'down' },
        ]
      : [
          { name: 'cilium_host', type: 'veth', state: 'up' },
          { name: 'cilium_net', type: 'veth', state: 'up' },
          { name: 'cilium_vxlan', type: 'vxlan', state: 'up' },
          { name: 'lxc1a2b3c4d5e6f', type: 'veth', state: 'up' },
          { name: 'lxc_health', type: 'ethernet', state: 'up' },
        ];
  return {
    metadata: { name, resourceVersion: '77' },
    status: {
      lastSuccessfulUpdateTime: '2026-12-19T10:00:00Z',
      currentState: {
        interfaces: [
          { name: 'lo', type: 'loopback', state: 'up' },
          {
            name: 'ens18',
            type: 'ethernet',
            state: 'up',
            'mac-address': 'BC:24:11:00:00:01',
            mtu: 1500,
            controller: 'ovs-bridge',
            ethernet: { speed: 10000 },
            ipv4: { enabled: false },
            lldp: {
              enabled: true,
              neighbors: [
                [
                  { type: 5, 'system-name': 'sw-lab' },
                  { type: 2, 'port-id': 'ge-0/0/7' },
                  {
                    type: 127,
                    'ieee-802-1-vlans': [
                      { name: 'lab', vid: 6 },
                      { name: 'workloads', vid: 30 },
                    ],
                  },
                ],
              ],
            },
          },
          {
            name: 'ens19',
            type: 'ethernet',
            state: 'down',
            'mac-address': 'BC:24:11:00:00:02',
            mtu: 1500,
            ethernet: { speed: -1 },
            ipv4: { enabled: false },
          },
          {
            name: 'ovs-bridge',
            type: 'ovs-bridge',
            state: 'up',
            bridge: { port: [{ name: 'ens18' }, { name: 'ovs-bridge' }] },
          },
          {
            name: 'ovs-bridge',
            type: 'ovs-interface',
            state: 'up',
            'mac-address': 'BC:24:11:00:00:01',
            mtu: 1500,
            ipv4: {
              enabled: true,
              dhcp: true,
              address: [{ ip: '192.168.6.200', 'prefix-length': 24 }],
            },
            ipv6: {
              enabled: true,
              address: [{ ip: 'fe80::be24:11ff:fe00:1', 'prefix-length': 64 }],
            },
          },
          { name: 'ovs-system', type: 'ovs-interface', state: 'down' },
          ...cniInterfaces,
        ],
        routes: {
          running: [
            { destination: '10.100.0.0/26', 'next-hop-interface': 'vxlan.calico' },
            {
              destination: '0.0.0.0/0',
              'next-hop-interface': 'ovs-bridge',
              'next-hop-address': '192.168.6.1',
            },
          ],
        },
        'dns-resolver': { running: { server: ['192.168.6.1'] } },
      },
    },
  };
}

/** The NNCP k4all makes for a node, a foreign one, and their enactments. */
export function nmstatePolicies(): {
  policies: NmstatePolicyObject[];
  enactments: NmstatePolicyObject[];
} {
  const available = { type: 'Available', status: 'True', reason: 'SuccessfullyConfigured' };
  return {
    policies: [
      {
        apiVersion: 'nmstate.io/v1',
        kind: 'NodeNetworkConfigurationPolicy',
        metadata: {
          name: 'k4all-network-node-1',
          labels: { 'network.k4all.magesgate.com/managed': 'true' },
        },
        spec: {
          nodeSelector: { 'kubernetes.io/hostname': 'node-1' },
          desiredState: { interfaces: [{ name: 'br-data', type: 'ovs-bridge', state: 'up' }] },
        },
        status: { conditions: [available] },
      },
      {
        apiVersion: 'nmstate.io/v1',
        kind: 'NodeNetworkConfigurationPolicy',
        metadata: { name: 'lab-dummy' },
        spec: { desiredState: { interfaces: [{ name: 'dummy0', type: 'dummy', state: 'up' }] } },
        status: {
          conditions: [
            {
              type: 'Degraded',
              status: 'True',
              reason: 'FailedToConfigure',
              message: '1/3 nodes failed to configure',
            },
          ],
        },
      },
    ],
    enactments: [
      {
        apiVersion: 'nmstate.io/v1beta1',
        kind: 'NodeNetworkConfigurationEnactment',
        metadata: {
          name: 'node-1.k4all-network-node-1',
          labels: { 'nmstate.io/policy': 'k4all-network-node-1', 'nmstate.io/node': 'node-1' },
        },
        status: { conditions: [available] },
      },
      {
        apiVersion: 'nmstate.io/v1beta1',
        kind: 'NodeNetworkConfigurationEnactment',
        metadata: {
          name: 'node-2.lab-dummy',
          labels: { 'nmstate.io/policy': 'lab-dummy', 'nmstate.io/node': 'node-2' },
        },
        status: {
          conditions: [
            {
              type: 'Failing',
              status: 'True',
              reason: 'FailedToConfigure',
              message: 'error reconciling NodeNetworkConfigurationPolicy: rolling back',
            },
          ],
        },
      },
    ],
  };
}

export function attachmentDefinitions(): AttachmentDefinitionObject[] {
  return [
    {
      apiVersion: 'k8s.cni.cncf.io/v1',
      kind: 'NetworkAttachmentDefinition',
      metadata: {
        name: 'workloads',
        namespace: 'default',
        labels: { 'network.k4all.magesgate.com/managed': 'true' },
        annotations: { 'k8s.v1.cni.cncf.io/resourceName': 'ovs-cni.network.kubevirt.io/br-data' },
      },
      spec: { config: '{"cniVersion":"0.4.0","type":"ovs","bridge":"br-data","vlan":30}' },
    },
    {
      apiVersion: 'k8s.cni.cncf.io/v1',
      kind: 'NetworkAttachmentDefinition',
      metadata: { name: 'legacy-net', namespace: 'tenant-a' },
      spec: { config: '{"cniVersion":"0.4.0","type":"ovs","bridge":"ovs-bridge"}' },
    },
  ];
}
