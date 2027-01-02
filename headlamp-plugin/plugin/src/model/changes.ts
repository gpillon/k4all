/*
 * Turns a settings diff into the list the review dialog shows: what changes,
 * in words, and what it does to the cluster.
 */

import { Capabilities, CAPABILITY_RELEASE, CAPABILITY_SINCE } from './capabilities';
import { belongsTo, componentActivation, Feature, FEATURE_LABEL } from './components';
import { fieldForPath, FIELDS } from './fields';
import { wantedGates } from './gates';
import { formatDefaultClass, nfsClassChanges } from './nfs';
import {
  actionFor,
  changedNodeFields,
  clearedKubeletValue,
  KubeletPrior,
  NodeAction,
} from './nodeSettings';
import { dottedPath, getIn, isPlainObject, jsonEqual, Path } from './objects';
import { catalogEntry, DEFAULT_MODE } from './readiness';
import { formatLabels, formatStorageNodes } from './rookSettings';
import { effectiveTraefik } from './settings';
import { ClusterConfigSpec, ComponentSpec, NFSClassStatus } from './types';
import { formatBackupTTL, VOLUME_METHOD_LABEL } from './velero';

export type ChangeSeverity = 'info' | 'warning' | 'danger';

export interface ChangeItem {
  key: string;
  label: string;
  from: string;
  to: string;
  severity: ChangeSeverity;
  consequence?: string;
}

export function formatValue(value: unknown, fallback = 'not set'): string {
  if (value === undefined || value === null || value === '') {
    return fallback;
  }
  if (typeof value === 'boolean') {
    return value ? 'on' : 'off';
  }
  if (Array.isArray(value)) {
    return value.length ? value.join(', ') : 'none';
  }
  if (typeof value === 'object') {
    return JSON.stringify(value);
  }
  return String(value);
}

/**
 * Components of the feature that the change installs (enabled) or removes:
 * active on one side only, from the ReleaseManifest. A component another
 * feature keeps (the snapshot controller with virt or Rook) is not named.
 */
function componentsOf(
  feature: Feature,
  components: Record<string, ComponentSpec>,
  before: ClusterConfigSpec,
  after: ClusterConfigSpec
): string[] {
  return Object.entries(components)
    .filter(([name, spec]) => {
      const a = componentActivation(name, spec, before);
      const b = componentActivation(name, spec, after);
      return (belongsTo(a, feature) || belongsTo(b, feature)) && a.active !== b.active;
    })
    .map(([name]) => name)
    .sort();
}

const FEATURE_OFF: Record<string, string> = {
  argocd:
    'Argo CD stops syncing. Applications it deployed keep running but are no longer reconciled.',
  rook:
    'k4all-operator keeps them installed while a CephCluster exists, and the Storage page says so: ' +
    'delete what lives on Ceph and the CephCluster first (Cairn). k4all never wipes disks: before ' +
    'turning Rook on again, wipe /var/lib/rook and the OSD disks by hand.',
  nfs:
    'k4all-operator keeps csi-driver-nfs installed while PersistentVolumes or ' +
    "VolumeSnapshotContents of nfs.csi.k8s.io exist, k4all's classes or not, and the switch shows " +
    'them: delete those volumes first. Then it deletes the StorageClasses of the NFS servers, ' +
    'their Secrets and the VolumeSnapshotClass nfs; the entries stay in the ClusterConfig, and ' +
    'StorageClasses k4all did not make stay. Nothing on the servers is deleted.',
  velero:
    'k4all-operator keeps Velero installed while a backup or a restore runs, and this switch says ' +
    "so: wait for it to end. Velero's CRDs stay, with what Cellar made (storage locations, " +
    'schedules, backups), and so does every backup in the storage locations: turned on again, ' +
    'Velero finds them.',
  cloister:
    'k4all-operator keeps Cloister and its engine installed while a hosted cluster exists, or a ' +
    'Cluster of Cluster API or a TenantControlPlane of Kamaji, and this switch says so: remove ' +
    'the hosted clusters first. The CRDs of Cloister and of its engine stay, with ' +
    "Cloister's settings, node providers and machines, and cloister-system stays while a Host " +
    'or a boot medium is in it. Headlamp restarts without the Cloister console.',
  galleria:
    'Headlamp restarts without Galleria. What was installed with it stays and keeps running: ' +
    'applications, operators, Argo CD applications, its hub and OLM. Turned on again, Galleria ' +
    'finds them.',
};

/** What turning the feature on does, where it is not "installs its components". */
const FEATURE_ON: Partial<Record<Feature, string>> = {
  galleria: 'Headlamp restarts with Galleria, the application store: this page reloads.',
};

/**
 * What turning the feature off does to its components (list), with the
 * installed operator: from v0.5.7 k4all-operator keeps virtualization while
 * VMs and their disks exist, before it deleted it from under them. It names
 * kubevirt-manager only where the release still installs it (k4all v2.6.x;
 * v2.7.0 removes it).
 */
export function featureOffConsequence(feature: Feature, list: string, caps?: Capabilities): string {
  if (feature === 'galleria') {
    return FEATURE_OFF.galleria;
  }
  if (feature === 'ovsCni') {
    if (caps?.ovsCniOff) {
      return (
        `Uninstalls ${list} and takes Multus's CNI configuration off the nodes, one node after ` +
        'the other; while a pod, a VM or a network attachment made by hand still uses a secondary ' +
        'network, k4all-operator keeps them installed and this switch says why.'
      );
    }
    return caps?.ovsCniOffGuard
      ? 'k4all-operator refuses this once Multus is installed: secondary networks cannot be turned ' +
          'off on a running cluster yet. Multus stays installed, and this switch says so.'
      : `Do not do this on a running cluster. It uninstalls ${list}, but Multus's CNI ` +
          'configuration stays on every node, and then no new pod starts. k4all-operator ' +
          `${CAPABILITY_SINCE.ovsCniOffGuard} (k4all ${CAPABILITY_RELEASE.ovsCniOffGuard}) and ` +
          'later refuse it.';
  }
  if (feature !== 'virt') {
    return `Uninstalls ${list}. ${FEATURE_OFF[feature]}`;
  }
  if (caps?.virtUninstallGuard) {
    const kept = list.split(', ').includes('kubevirt-manager')
      ? 'KubeVirt and kubevirt-manager'
      : 'KubeVirt';
    return (
      `Uninstalls ${list} once nothing runs on them: k4all-operator keeps ${kept} ` +
      'while VirtualMachines or VirtualMachineInstances exist, and CDI while ' +
      'DataVolumes or PVCs made by CDI exist, and this switch shows what is left. Back up the VM ' +
      'disks you need, then delete the VMs and DataVolumes.'
    );
  }
  return (
    `Uninstalls ${list} at once, even while VMs run: KubeVirt and CDI are deleted from under ` +
    'them, and the VMs and DataVolumes are left with nothing to manage them. Back up the VM disks ' +
    'you need and delete the VMs and DataVolumes first, or upgrade to k4all-operator ' +
    `${CAPABILITY_SINCE.virtUninstallGuard} (k4all ${CAPABILITY_RELEASE.virtUninstallGuard}) ` +
    'first: it keeps them while VMs and their disks exist.'
  );
}

function featureChange(
  feature: Feature,
  label: string,
  enabled: boolean,
  components: Record<string, ComponentSpec>,
  base: ClusterConfigSpec,
  draft: ClusterConfigSpec,
  caps?: Capabilities
): ChangeItem {
  const names = componentsOf(feature, components, base, draft);
  const list = names.length ? names.join(', ') : 'its components';
  return {
    key: `features.${feature}.enabled`,
    label,
    from: enabled ? 'off' : 'on',
    to: enabled ? 'on' : 'off',
    severity: enabled ? 'info' : feature === 'galleria' ? 'warning' : 'danger',
    consequence: enabled
      ? FEATURE_ON[feature] ?? `Installs ${list}. This takes a few minutes.`
      : featureOffConsequence(feature, list, caps),
  };
}

/** Leaf paths where base and draft differ, descending into objects added or removed whole. */
export function leafChanges(base: unknown, draft: unknown, path: Path = []): Path[] {
  if (jsonEqual(base, draft)) {
    return [];
  }
  const bObj = isPlainObject(base) || base === undefined;
  const dObj = isPlainObject(draft) || draft === undefined;
  if (bObj && dObj && (isPlainObject(base) || isPlainObject(draft))) {
    const b = (base ?? {}) as Record<string, unknown>;
    const d = (draft ?? {}) as Record<string, unknown>;
    const keys = [...new Set([...Object.keys(b), ...Object.keys(d)])].sort();
    const out: Path[] = [];
    for (const key of keys) {
      out.push(...leafChanges(b[key], d[key], [...path, key]));
    }
    return out;
  }
  return [path];
}

/** Cluster state the change texts can use when the page has it. */
export interface ChangeContext {
  /** What each kubelet field had before k4all wrote it (kube-system/kubelet-config's record). */
  kubeletPrior?: KubeletPrior | null;
  /** status.features.nfs.classes: the volumes of an NFS class that is removed. */
  nfsStatuses?: NFSClassStatus[];
  /** status.activeCNI, when the operator reports what runs. */
  activeCNI?: string;
  /** The operator has the CNI switch, and none is in work. */
  cniSwitch?: boolean;
  /** features.ovsBridge.enabled as the operator asks to set it back (condition MainBridge). */
  mainBridgePutBack?: boolean;
  /** true: the operator refused to turn features.ovsCni off (condition SecondaryNetworks). */
  ovsCniPutBack?: boolean;
  /** true: the cluster has one node, which is cordoned and never drained. */
  singleNode?: boolean;
}

/** The two install fields whose change the cluster's state explains (model/cni.ts). */
function installFieldEffect(
  key: string,
  after: unknown,
  ctx: ChangeContext
): Pick<ChangeItem, 'severity' | 'consequence'> | undefined {
  if (key === 'networking.cni.type') {
    if (after !== undefined && after === ctx.activeCNI) {
      return {
        severity: 'info',
        consequence: `The cluster runs ${after}: this takes the request for the other CNI back.`,
      };
    }
    if (ctx.cniSwitch) {
      return {
        severity: 'warning',
        consequence:
          'This asks k4all-operator for a switch, and stops nothing by itself. The operator answers ' +
          'with a report here in Settings. The switch stops the whole cluster, and starts only when ' +
          'you approve it.',
      };
    }
  }
  if (key === 'features.ovsBridge.enabled' && after === ctx.mainBridgePutBack) {
    return {
      severity: 'info',
      consequence: 'The field says again what the cluster has. Nothing changes on the nodes.',
    };
  }
  return undefined;
}

export function describeChanges(
  base: ClusterConfigSpec,
  draft: ClusterConfigSpec,
  components: Record<string, ComponentSpec> = {},
  /** What the installed k4all-operator can do; unknown: nothing optional. */
  caps?: Capabilities,
  ctx: ChangeContext = {}
): ChangeItem[] {
  const items: ChangeItem[] = [];
  const seen = new Set<string>();
  const add = (item: ChangeItem) => {
    if (!seen.has(item.key)) {
      seen.add(item.key);
      items.push(item);
    }
  };

  const features: [Feature, string][] = [
    ['virt', FIELDS.virtEnabled.label],
    ['argocd', FIELDS.argocdEnabled.label],
    ['ovsCni', FIELDS.ovsCniEnabled.label],
    ['rook', FEATURE_LABEL.rook],
    ['nfs', FEATURE_LABEL.nfs],
    ['velero', FEATURE_LABEL.velero],
    ['cloister', FEATURE_LABEL.cloister],
    ['galleria', FEATURE_LABEL.galleria],
  ];
  for (const [feature, label] of features) {
    const before = base.features?.[feature]?.enabled === true;
    const after = draft.features?.[feature]?.enabled === true;
    if (before !== after) {
      const item = featureChange(feature, label, after, components, base, draft, caps);
      add(
        feature === 'ovsCni' && after && ctx.ovsCniPutBack
          ? { ...item, consequence: 'Multus was never removed: the field says so again.' }
          : item
      );
    }
  }

  // KubeVirt gates k4all owns: one item per gate, from k4all's two lists.
  const gatesBefore = wantedGates(base);
  const gatesAfter = wantedGates(draft);
  const gateState = (l: typeof gatesBefore, g: string) =>
    l.featureGates.includes(g) ? 'on' : l.disabledFeatureGates.includes(g) ? 'off' : undefined;
  const gateNames = [
    ...new Set([
      ...gatesBefore.featureGates,
      ...gatesBefore.disabledFeatureGates,
      ...gatesAfter.featureGates,
      ...gatesAfter.disabledFeatureGates,
    ]),
  ].sort((a, b) => a.localeCompare(b));
  for (const gate of gateNames) {
    const from = gateState(gatesBefore, gate);
    const to = gateState(gatesAfter, gate);
    if (from !== to) {
      add({
        key: `features.virt.kubevirt.gates.${gate}`,
        label: `Feature gate ${gate}`,
        from: from ?? NOT_OWNED,
        to: to ?? NOT_OWNED,
        severity: to === 'off' ? 'warning' : 'info',
        consequence: GATE_EFFECT[to ?? 'none'](gate),
      });
    }
  }

  const nodeAction = actionFor(changedNodeFields(base.nodes, draft.nodes));

  // Traefik's only: the plugin does not write spec.ingress.nginx.
  const tBase = effectiveTraefik(base);
  const tDraft = effectiveTraefik(draft);
  if (tBase.dedicatedIP !== tDraft.dedicatedIP) {
    // The operator writes the dashboard's names from v0.9.0 on: the nip.io one
    // follows the ingress address, a domain of the admin's stays.
    const nipHost = `dashboard.${tDraft.dedicatedIP || '<ingress IP>'}.nip.io`;
    const domain = draft.ingress?.domain;
    add({
      key: 'ingress.traefik.dedicatedIP',
      label: 'Traefik address',
      from: tBase.dedicatedIP || 'node address',
      to: tDraft.dedicatedIP || 'node address',
      severity: 'warning',
      consequence:
        'Traefik is re-deployed on the new address: routes are down for a few seconds, and DNS records ' +
        'pointing at the old address must be updated' +
        (domain
          ? `, the one of dashboard.${domain} too. The dashboard also answers on ${nipHost}. `
          : `. The dashboard moves to ${nipHost}. `) +
        'If this page does not answer afterwards, reach Headlamp there or on NodePort 32323.',
    });
  }
  if (tBase.isDefault !== tDraft.isDefault) {
    add({
      key: 'ingress.traefik.isDefault',
      label: 'Traefik is the default IngressClass',
      from: tBase.isDefault ? 'yes' : 'no',
      to: tDraft.isDefault ? 'yes' : 'no',
      severity: 'warning',
      consequence: tDraft.isDefault
        ? 'Ingresses without an ingressClassName are served by Traefik.'
        : 'Ingresses without an ingressClassName are no longer served by Traefik.',
    });
  }
  if (tBase.source !== 'traefik' && tDraft.source === 'traefik') {
    // Kubernetes does not change the class of a Service, and kube-vip needs one.
    const newService =
      tBase.source === 'nginx' && base.cluster?.ha?.type === 'kubevip' && !!tDraft.dedicatedIP;
    add({
      key: 'ingress.traefik',
      label: 'Traefik settings',
      from: 'inherited',
      to: 'spec.ingress.traefik',
      severity: newService ? 'danger' : 'info',
      consequence: newService
        ? 'With kube-vip, Traefik needs a new Service for its dedicated IP: right after you save, delete ' +
          'the old one with "kubectl -n traefik delete service -l k4all-ingress=traefik". No Ingress ' +
          'answers on that address until the operator has made the new one, at most five minutes later.'
        : 'Traefik keeps the same values; from now on they are its own.',
    });
  }

  for (const path of leafChanges(base, draft)) {
    const leaf = dottedPath(path);
    if (
      leaf.startsWith('ingress.traefik') ||
      /^features\.(virt|argocd|ovsCni|rook|nfs|velero|cloister|galleria)\.enabled$/.test(leaf) ||
      /^features\.virt\.kubevirt\.(featureGates|disabledFeatureGates)$/.test(leaf)
    ) {
      continue; // described above
    }
    if (leaf === 'features.nfs.classes') {
      nfsClassChanges(base, draft, ctx.nfsStatuses).forEach(add);
      continue;
    }
    if (path[0] === 'upgrades' && path[1] === 'remediations' && path.length === 3) {
      add(remediationModeChange(String(path[2]), getIn(base, path), getIn(draft, path)));
      continue;
    }
    if (path[0] === 'componentOverrides') {
      const component = String(path[1]);
      add({
        key: `componentOverrides.${component}`,
        label: `Overrides of ${component}`,
        from: getIn(base, ['componentOverrides', component]) ? 'set' : 'none',
        to: getIn(draft, ['componentOverrides', component]) ? 'changed' : 'none',
        severity: 'warning',
        consequence: `${component} is applied again (helm upgrade) with the new values.`,
      });
      continue;
    }
    const info = fieldForPath(path);
    const before = getIn(base, info?.path ?? path);
    const after = getIn(draft, info?.path ?? path);
    if (jsonEqual(before, after)) {
      continue;
    }
    const isCilium = leaf.startsWith('networking.cni.cilium');
    const fieldKey = info ? dottedPath(info.path) : leaf;
    const fmt = (v: unknown) => FIELD_FORMAT[fieldKey]?.(v) ?? formatValue(v, info?.fallback);
    let effect =
      path[0] === 'nodes' && path[1] !== 'rollout' && nodeAction
        ? (ctx.singleNode ? SINGLE_NODE_ACTION_EFFECT : NODE_ACTION_EFFECT)[nodeAction]
        : FIELD_EFFECT[fieldKey]?.(after) ?? installFieldEffect(fieldKey, after, ctx);
    // A cleared kubelet field gets back what kubelet-config had before k4all.
    const cleared =
      effect && path[0] === 'nodes' && path[1] === 'kubelet' && after === undefined
        ? clearedKubeletValue(String(path[2]), ctx.kubeletPrior)
        : undefined;
    if (effect && cleared) {
      effect = { ...effect, consequence: `${cleared.text} ${effect.consequence}` };
    }
    if (effect) {
      add({
        key: fieldKey,
        label: info?.label ?? leaf,
        from: fmt(before),
        to: cleared ? cleared.label : fmt(after),
        ...effect,
      });
      continue;
    }
    add({
      key: fieldKey,
      label: info?.label ?? leaf,
      from: fmt(before),
      to: fmt(after),
      severity: info && info.mode !== 'live' ? 'danger' : isCilium ? 'warning' : 'info',
      consequence: isCilium
        ? 'Cilium is upgraded with the new options: its agents restart one node at a time, with a short network interruption on each.'
        : leaf === 'ingress.cilium.dedicatedIP'
        ? 'The MetalLB address pool is updated.'
        : leaf === 'features.virt.emulation'
        ? 'KubeVirt is reconfigured; running VMs keep their mode until they restart.'
        : info?.mode === 'install' || info?.mode === 'node'
        ? info.why
        : undefined,
    });
  }
  return items;
}

/** A change of one remediation's mode (spec.upgrades.remediations, operator v0.7.0). */
function remediationModeChange(id: string, before: unknown, after: unknown): ChangeItem {
  const entry = catalogEntry(id);
  const mode = (v: unknown) => (v === undefined ? `${DEFAULT_MODE} (default)` : String(v));
  const to = after === undefined ? DEFAULT_MODE : String(after);
  const consequence: Record<string, string> = {
    auto:
      'k4all applies it by itself, without asking, on every drain that offers it (upgrades and the ' +
      `node-settings rollout).${entry ? ` Risk: ${entry.riskText}` : ''}`,
    ask: 'k4all applies it once you approve it for the object (Upgrades page).',
    off:
      'k4all only reports it. A finding that stops a drain still holds the node until you fix it ' +
      'or accept; one that only disrupts does not wait.',
  };
  return {
    key: `upgrades.remediations.${id}`,
    label: `Mode of ${entry?.title ?? id}`,
    from: mode(before),
    to: mode(after),
    severity: to === 'auto' && entry?.risk === 'Downtime' ? 'warning' : 'info',
    consequence: consequence[to] ?? (entry ? undefined : 'An id this addon does not know.'),
  };
}

/** How a gate, a field, k4all does not own reads in the review. */
const NOT_OWNED = 'not set by k4all';

const GATE_EFFECT: Record<'on' | 'off' | 'none', (gate: string) => string> = {
  on: gate =>
    `k4all-operator adds ${gate} to the featureGates of the KubeVirt CR; KubeVirt reconfigures ` +
    'its components, running VMs keep running.',
  off: gate =>
    `k4all-operator removes ${gate} from the featureGates of the KubeVirt CR and, on KubeVirt 1.8 ` +
    'and later, lists it in disabledFeatureGates, even where Hangar or an admin set it.',
  none: gate =>
    `k4all stops owning ${gate}: the operator removes only the entry it added, and a value set ` +
    'in Hangar or by an admin stays.',
};

interface Effect {
  severity: ChangeSeverity;
  consequence: string;
}

/** What the nodes do, by the strongest action of the node settings that change. */
const NODE_ACTION_EFFECT: Record<NodeAction, Effect> = {
  restart: {
    severity: 'warning',
    consequence:
      'kubelet restarts on every node, one at a time, without a drain: running pods keep running.',
  },
  'drain-restart': {
    severity: 'danger',
    consequence:
      'Every node, one at a time, is drained and its kubelet restarts. The plan above lists the ' +
      'order.',
  },
  'drain-reboot': {
    severity: 'danger',
    consequence:
      'Every node, one at a time, is drained and reboots with the new kernel arguments. The plan ' +
      'above lists the order.',
  },
};

/** The same on a cluster of one node, which is cordoned and not drained. */
const SINGLE_NODE_ACTION_EFFECT: Record<NodeAction, Effect> = {
  restart: {
    severity: 'warning',
    consequence: 'kubelet restarts, without a cordon: running pods keep running.',
  },
  'drain-restart': {
    severity: 'warning',
    consequence:
      'The node is cordoned and its kubelet restarts: running pods keep running, and settings that ' +
      'they do not fit are refused.',
  },
  'drain-reboot': {
    severity: 'danger',
    consequence:
      'The node is cordoned and reboots with the new kernel arguments: the workloads stop.',
  },
};

const NEXT_START = 'Applies to the VM pods created from now on (VM starts and live migrations).';

const CREATION_INPUT =
  'Read once, when k4all creates the Ceph cluster; once the cluster exists it does nothing ' +
  '(manage the cluster in Cairn).';

/** How a field's value reads in the review, where formatValue would not do (lists of objects, maps). */
const FIELD_FORMAT: Record<string, (value: unknown) => string> = {
  'features.rook.storage.nodes': formatStorageNodes,
  'features.rook.monitoring.labels': formatLabels,
  'features.rook.csi.imageVariant': v => (v === undefined ? 'Auto' : String(v)),
  'features.rook.filesystem.enabled': v =>
    v === true ? 'on' : v === false ? 'off' : 'not set (with a new Ceph cluster)',
  'storage.defaultClass': formatDefaultClass,
  'features.velero.nodeAgent': v => (v === false ? 'off' : v === true ? 'on' : 'on (default)'),
  'features.velero.defaults.volumeMethod': v =>
    VOLUME_METHOD_LABEL[v as keyof typeof VOLUME_METHOD_LABEL] ??
    (v === undefined ? 'not set (Snapshot, then copy with the node agent)' : String(v)),
  'features.velero.defaults.backupTTL': formatBackupTTL,
  'networking.loadBalancer.announceFromControlPlane': formatAnnounce,
};

/** networking.loadBalancer.announceFromControlPlane, as the review says it. */
export function formatAnnounce(v: unknown): string {
  return v === true ? 'on' : v === false ? 'off' : 'automatic (on while no other node runs pods)';
}

/**
 * Without a volume method set, the node agent decides the default (Snapshot
 * and copy with it, Snapshot only without), which is a server flag.
 */
const VELERO_AGENT_DEFAULT =
  'With no volume method set, the default method changes with it, and the Velero server ' +
  'restarts: a backup or restore running at that moment fails.';

/** A change of the Velero server's flags restarts it (Velero fails what was running). */
const VELERO_RESTART =
  'The Velero server restarts with it: a backup or restore running at that moment fails, and ' +
  'has to be started again. Backups that set this themselves (Cellar can) keep their own.';

/** Effects of the k4all v2.7.0 fields, by their path; `after` is the new value. */
const FIELD_EFFECT: Record<string, (after: unknown) => Effect> = {
  'ingress.domain': after => ({
    severity: 'warning',
    consequence:
      `The dashboard moves to dashboard.${after || '<ingress IP>.nip.io'}. ` +
      'The consoles propose names under the new domain; routes that exist stay as they are. ' +
      (after
        ? `k4all does not check that *.${after} points at the ingress address: make the DNS record first. `
        : '') +
      'If this page does not answer afterwards, reach Headlamp through its FQDN route or NodePort 32323.',
  }),
  'features.virt.hangar.nodeAgent': after =>
    after === false
      ? {
          severity: 'warning',
          consequence:
            "Uninstalls hangar-node-agent: Hangar's Hardware tab and PCI passthrough stop working. " +
            'Devices already bound to vfio-pci stay bound.',
        }
      : {
          severity: 'info',
          consequence:
            'Installs hangar-node-agent, a privileged DaemonSet in hangar-system that only acts on ' +
            "what Hangar's passthrough ConfigMap asks.",
        },
  'features.virt.kubevirt.vmStateStorageClass': after =>
    after === undefined
      ? {
          severity: 'warning',
          consequence:
            'k4all stops owning it: the operator removes the value it wrote from the KubeVirt CR, and ' +
            'KubeVirt falls back to the default StorageClass (or what Hangar sets there).',
        }
      : {
          severity: 'info',
          consequence:
            'KubeVirt creates the persistent state of new VMs there; existing state volumes stay where they are.',
        },
  'features.virt.metadata.enabled': after =>
    after === true
      ? {
          severity: 'info',
          consequence:
            'Installs k4all-metadata: the VMs of the scope get 169.254.169.254 from their next start or migration.',
        }
      : {
          severity: 'warning',
          consequence:
            'Uninstalls k4all-metadata: 169.254.169.254 stops answering at once, running VMs included, and a VM ' +
            'that restarts gets no k4all MAC or metadata server. VMs without a cloud-init disk then boot without ' +
            'SSH keys or user-data.',
        },
  'features.virt.metadata.scope': after =>
    after === 'All'
      ? {
          severity: 'warning',
          consequence:
            'Every VM in a namespace whose PodSecurity allows it gets the metadata server at its next start, labelled or not.',
        }
      : { severity: 'info', consequence: NEXT_START },
  'features.virt.metadata.tokens.audiences': () => ({ severity: 'info', consequence: NEXT_START }),
  'features.virt.metadata.tokens.expirationSeconds': () => ({
    severity: 'info',
    consequence: NEXT_START,
  }),
  'features.virt.metadata.vendorDataConfigMap': () => ({
    severity: 'info',
    consequence: NEXT_START,
  }),
  'features.virt.hangar.guestBridge': after =>
    after === false
      ? {
          severity: 'warning',
          consequence:
            "Uninstalls hangar-guest-bridge, its APIService first: Hangar's Guest and Files tabs " +
            'stop working. The VMs and their guest agents are untouched.',
        }
      : {
          severity: 'info',
          consequence:
            'Installs hangar-guest-bridge: the API subresources.hangar.magesgate.com and one pod per ' +
            "node in hangar-system, for Hangar's Guest and Files tabs.",
        },
  'features.rook.storage.deviceFilter': () => ({ severity: 'info', consequence: CREATION_INPUT }),
  'features.rook.storage.nodes': () => ({
    severity: 'info',
    consequence: `${CREATION_INPUT} Only the named devices become OSDs, one each.`,
  }),
  'features.rook.csi.imageVariant': after =>
    after === 'Standard'
      ? {
          severity: 'warning',
          consequence:
            'Forces the standard cephcsi build: on a node below x86-64-v3 the Ceph CSI plugins cannot ' +
            'start, and the Ceph volumes of that node stop working. A different build restarts the ' +
            'plugins one node at a time; mounted volumes stay mounted.',
        }
      : after === 'OlderCPUs'
      ? {
          severity: 'info',
          consequence:
            'Forces the cephcsi build for older CPUs (the same ceph-csi version on Rocky Linux 9, which ' +
            'upstream tests less). A different build restarts the plugins one node at a time; mounted ' +
            'volumes stay mounted.',
        }
      : {
          severity: 'info',
          consequence:
            "k4all picks the cephcsi build from the nodes' CPUs (the RookCSIImage condition says which " +
            'and why). A different build restarts the plugins one node at a time; mounted volumes stay ' +
            'mounted.',
        },
  'features.rook.monitoring.enabled': after =>
    after === true
      ? {
          severity: 'info',
          consequence:
            "Turns on Rook's ServiceMonitors (mgr, ceph-exporter) and the PrometheusRule " +
            'rook-ceph/k4all-ceph-alerts. k4all then owns spec.monitoring and spec.labels.monitoring ' +
            'of the CephCluster (Cairn shows them read-only). Without a Prometheus Operator nothing is ' +
            'created.',
        }
      : {
          severity: 'info',
          consequence:
            'k4all deletes its PrometheusRule, turns the ServiceMonitors off and gives back the two ' +
            'CephCluster fields it owned.',
        },
  'features.rook.monitoring.labels': () => ({
    severity: 'info',
    consequence: 'The ServiceMonitors and the PrometheusRule get these labels.',
  }),
  'features.rook.filesystem.enabled': after =>
    after === true
      ? {
          severity: 'warning',
          consequence:
            'Creates CephFS now if it is missing: two pools, two MDS daemons (up to 1 GiB of memory ' +
            'each), the StorageClass ceph-cephfs and its snapshot class. Once created they are ' +
            "Cairn's.",
        }
      : after === false
      ? {
          severity: 'info',
          consequence:
            'k4all never creates CephFS; a filesystem that exists stays (k4all deletes none).',
        }
      : {
          severity: 'info',
          consequence:
            'Back to the default: CephFS comes with a Ceph cluster k4all creates; one that exists ' +
            'stays.',
        },
  'features.rook.smallCluster': after =>
    after === 'Allow'
      ? {
          severity: 'warning',
          consequence: `${CREATION_INPUT} Below 3 nodes the cluster has no redundancy.`,
        }
      : { severity: 'info', consequence: CREATION_INPUT },
  'storage.defaultClass': after => ({
    severity: 'warning',
    consequence:
      `New PersistentVolumeClaims that name no StorageClass get ${formatDefaultClass(after)}. ` +
      'k4all-operator annotates it as the default first, then removes the old default, so the ' +
      'cluster is never without one; existing volumes stay where they are. A class that does not ' +
      'exist yet (ceph-rbd before Rook makes it, an NFS class before NFS is on) leaves the default ' +
      'where it is until it does.',
  }),
  'features.velero.nodeAgent': after =>
    after === false
      ? {
          severity: 'warning',
          consequence:
            'Removes the node agent from every node: backups can no longer copy a snapshot out of ' +
            'the cluster or copy files, and restores of such backups wait for it. Snapshot-only ' +
            `backups go on. ${VELERO_AGENT_DEFAULT}`,
        }
      : {
          severity: 'info',
          consequence:
            'Installs the node agent: one privileged pod per node in the Velero namespace, which ' +
            `copies the data of volumes to the storage location. ${VELERO_AGENT_DEFAULT}`,
        },
  'features.velero.defaults.volumeMethod': after => ({
    severity: 'warning',
    consequence:
      (after === 'Snapshot'
        ? "Backups that set no method keep their volumes' data only in snapshots inside the " +
          "cluster's storage: lost with that disk or Ceph pool. "
        : '') + VELERO_RESTART,
  }),
  'features.velero.defaults.backupTTL': () => ({
    severity: 'warning',
    consequence: `Applies to the backups made from now on; existing ones keep their expiry. ${VELERO_RESTART}`,
  }),
  'nodes.rollout.paused': after =>
    after === true
      ? {
          severity: 'info',
          consequence: 'The rollout stops before the next node; the node in progress finishes.',
        }
      : { severity: 'info', consequence: 'The rollout goes on with the next node.' },
};

export function needsAcknowledgement(items: ChangeItem[]): boolean {
  return items.some(i => i.severity === 'danger');
}

/**
 * The words of the box ticked to confirm a dangerous change. Turning a feature
 * off may delete its data; Velero's does not: its CRDs, Cellar's objects and
 * every backup stay. The OVS bridge has its own consequences, listed above.
 */
export function acknowledgementLabel(items: ChangeItem[]): string {
  const offs = items.filter(i => i.severity === 'danger' && /^features\.\w+\.enabled$/.test(i.key));
  if (!offs.length || items.some(i => i.key === 'features.ovsBridge.enabled')) {
    return 'I understand the consequences listed above.';
  }
  if (offs.every(i => i.key === 'features.velero.enabled')) {
    return 'I understand that this uninstalls Velero and Cellar; the backups and their storage locations stay.';
  }
  return 'I understand that this uninstalls components and can delete their data.';
}

export interface Adjustment {
  path: string;
  sent: unknown;
  stored: unknown;
}

/**
 * Where the API server's dry-run result differs from the draft that was sent:
 * CRD defaults it filled in, or fields it dropped (unknown to the installed
 * CRD version when strict validation is not available).
 */
export function serverAdjustments(
  sent: ClusterConfigSpec,
  stored: ClusterConfigSpec | undefined
): Adjustment[] {
  return leafChanges(sent, stored ?? {}).map(path => ({
    path: dottedPath(path),
    sent: getIn(sent, path),
    stored: getIn(stored, path),
  }));
}

/**
 * Components with an operator hook (internal/controller/hooks/registry.go):
 * their appliedHash includes the whole ClusterConfig spec except
 * componentOverrides, so any settings change re-applies them.
 */
export const HOOKED_COMPONENTS = [
  'calico',
  'cdi',
  'ceph-csi-drivers',
  'cilium',
  'csi-driver-nfs',
  'hangar-guest-bridge',
  'hangar-node-agent',
  'headlamp',
  'ingress-nginx',
  'k4all-metadata',
  'kubevirt',
  'kubevirt-manager',
  'metallb',
  'nmstate',
  'rook-ceph',
  'snapshot-controller',
  'topolvm',
  'traefik',
  'velero',
];

/** The installed components k4all-operator applies again after this change. */
export function reappliedComponents(
  base: ClusterConfigSpec,
  draft: ClusterConfigSpec,
  components: Record<string, ComponentSpec>
): string[] {
  const withoutOverrides = (spec: ClusterConfigSpec) => ({
    ...spec,
    componentOverrides: undefined,
  });
  const settingsChanged = leafChanges(withoutOverrides(base), withoutOverrides(draft)).length > 0;
  const names = new Set<string>();
  for (const [name, spec] of Object.entries(components)) {
    const activeBefore = componentActivation(name, spec, base).active;
    const activeAfter = componentActivation(name, spec, draft).active;
    if (!activeBefore || !activeAfter) {
      continue; // installs and removals are listed as changes already
    }
    if (settingsChanged && HOOKED_COMPONENTS.includes(name)) {
      names.add(name);
    }
    if (!jsonEqual(base.componentOverrides?.[name], draft.componentOverrides?.[name])) {
      names.add(name);
    }
  }
  return [...names].sort();
}
