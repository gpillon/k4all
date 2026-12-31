/*
 * ReleaseManifest components as the UI shows them. componentActivation is a
 * port of shouldInstall/FilterActiveComponents (k4all-operator
 * internal/engine/deps.go, v0.4.0): keep the two in sync.
 */

import { Capabilities } from './capabilities';
import { isKeepalived } from './networkVip';
import { compareSemver, parseSemver, sameVersion } from './semver';
import {
  ClusterConfigSpec,
  ComponentSpec,
  ComponentStatus,
  FORCE_RESYNC_ANNOTATION,
  ReleaseManifestObject,
} from './types';

/** The ClusterConfig features that install components (the operator's feature gates). */
export type Feature =
  | 'virt'
  | 'argocd'
  | 'ovsCni'
  | 'rook'
  | 'nfs'
  | 'velero'
  | 'cloister'
  | 'galleria';

export const FEATURES: Feature[] = [
  'virt',
  'argocd',
  'ovsCni',
  'rook',
  'nfs',
  'velero',
  'cloister',
  'galleria',
];

export interface Activation {
  active: boolean;
  /** Why an inactive component is not installed. */
  reason?: string;
  /** The ClusterConfig feature that turns it on, when there is one. */
  feature?: Feature;
  /** Any of these features turns it on (the snapshot controller: virt, Rook, NFS or Velero). */
  anyOf?: Feature[];
  /**
   * The cluster's settings leave it out whatever its management: Off, never
   * Unmanaged (kube-vip without HA kube-vip, which the release sets to
   * Unmanaged, k4all#190).
   */
  notUsed?: boolean;
  /**
   * The release sets it Unmanaged by design (UNMANAGED_REASON): an info
   * pill, never "Needs attention" (kube-vip with HA kube-vip, k4all#190).
   */
  byDesign?: boolean;
}

export const FEATURE_LABEL: Record<Feature, string> = {
  virt: 'Virtualization',
  argocd: 'Argo CD',
  ovsCni: 'OVS secondary networks',
  rook: 'Rook/Ceph storage',
  nfs: 'NFS storage',
  velero: 'Velero backups',
  cloister: 'Hosted clusters (Cloister)',
  galleria: 'Application store (Galleria)',
};

/** Where the plugin turns each feature on and off. */
const FEATURE_PLACE: Record<Feature, string> = {
  virt: 'Settings',
  argocd: 'Settings',
  ovsCni: 'Settings',
  rook: 'Settings > Storage',
  nfs: 'Settings > Storage',
  velero: 'Settings > Backups',
  cloister: 'Settings',
  galleria: 'Settings',
};

export function featureEnabled(feature: string, config: ClusterConfigSpec): boolean {
  switch (feature) {
    case 'virt':
      return config.features?.virt?.enabled === true;
    case 'argocd':
      return config.features?.argocd?.enabled === true;
    case 'ovsCni':
      return config.features?.ovsCni?.enabled === true;
    case 'rook':
      // features.rook exists from operator v0.6.0 (k4all v2.7.0); older CRDs prune it.
      return config.features?.rook?.enabled === true;
    case 'nfs':
      // features.nfs exists from operator v0.7.0 (k4all v2.7.2); older CRDs prune it.
      return config.features?.nfs?.enabled === true;
    case 'velero':
      // features.velero exists from the operator that brings Velero; older CRDs prune it.
      return config.features?.velero?.enabled === true;
    case 'cloister':
      // features.cloister and .galleria exist from operator v0.7.4; older CRDs prune them.
      return config.features?.cloister?.enabled === true;
    case 'galleria':
      return config.features?.galleria?.enabled === true;
  }
  return false;
}

/**
 * Gates that are not a ClusterConfig feature of their own
 * (engine.FeatureEnabled): snapshots (the CSI snapshot controller) is on
 * with virt or Rook (operator v0.6.0), or NFS (v0.7.0: csi-driver-nfs's
 * snapshotter needs the API), or Velero (its backups start from CSI
 * snapshots); virtMetadata (k4all-metadata) is virt plus
 * features.virt.metadata.enabled.
 */
const ANY_OF_GATE: Record<string, Feature[]> = {
  snapshots: ['virt', 'rook', 'nfs', 'velero'],
};

/** "a", "a or b", "a, b or c". */
function orList(items: string[]): string {
  return items.length <= 1
    ? items.join('')
    : `${items.slice(0, -1).join(', ')} or ${items[items.length - 1]}`;
}
const VIRT_METADATA_GATE = 'virtMetadata';

/** Hangar's node agent: the operator leaves it out by name when nodeAgent is false (D6). */
const HANGAR_NODE_AGENT = 'hangar-node-agent';
/** Hangar's guest bridge (operator v0.7.0): left out by name when guestBridge is false. */
export const HANGAR_GUEST_BRIDGE = 'hangar-guest-bridge';

/** Why a component the release set to Removed is gone, and what its removal keeps. */
export const REMOVED_REASON: Record<string, string> = {
  // k4all v2.7.0 (operator v0.6.0, its Remover hook, spec §10.3). The operator
  // only logs what it kept (D25); the component page checks which are left.
  'kubevirt-manager':
    'Removed: replaced by Hangar. k4all removed its console and roles; it keeps the ' +
    'PriorityClasses vm-standard and vm-preemptible while VMs or pods name them, the image ' +
    'catalog CRD images.kubevirt-manager.io while it holds images, and the namespace ' +
    'kubevirt-manager while your objects are in it. VMs are untouched.',
};

/**
 * Why a component the release sets to Unmanaged is left to something else, in
 * place of the operator's "lifecycle not managed by operator".
 */
export const UNMANAGED_REASON: Record<string, string> = {
  // k4all-release.yaml, from v2.4.0: the operator's static-pod type writes the
  // image alone, without kube-vip's settings, and the API VIP goes away.
  'kube-vip':
    "Unmanaged by design: each control plane writes kube-vip's static pod with its " +
    'settings, at install and at each hop; k4all releases keep it Unmanaged ' +
    '(docs/upgrades.md, kube-vip on HA clusters).',
};

/**
 * The start of the message of a component k4all-operator keeps installed
 * though it should go (its feature off, or management Removed), because its
 * uninstall would break what runs on it (v0.5.7: KubeVirt while VMs exist).
 */
export const UNINSTALL_REFUSED = 'uninstall refused: ';

/**
 * The start of the message of a component that waits for something before
 * the operator goes on (v0.6.0, D23): Rook below 3 nodes with smallCluster
 * Refuse, a feature group held by one of its members. Neutral, not a failure.
 */
export const WAITING = 'waiting: ';

/** Why k4all-operator refuses to uninstall the component, if it does. */
export function uninstallRefusal(status: ComponentStatus | undefined): string | undefined {
  const message = status?.message;
  return message?.startsWith(UNINSTALL_REFUSED)
    ? message.slice(UNINSTALL_REFUSED.length)
    : undefined;
}

/** The text as a sentence: with a full stop at its end. */
function sentence(text: string): string {
  return /[.!?]$/.test(text) ? text : `${text}.`;
}

/**
 * Why k4all-operator did not uninstall a component set to Removed, as a
 * sentence; undefined when it did not refuse. From operator v0.7.1 it
 * refuses the removal of a component it does not manage (its state stays
 * Unmanaged, gpillon/k4all-operator#104); from v0.5.7 one whose uninstall
 * would break what runs on it.
 */
export function removalRefusal(
  row: Pick<ComponentRow, 'management' | 'status'>
): string | undefined {
  const refused = row.management === 'Removed' ? uninstallRefusal(row.status) : undefined;
  return refused === undefined ? undefined : sentence(refused);
}

/**
 * The start of the message of an installed component whose hook failed
 * (its PostInstall or Sync), e.g. the guest bridge's APIService unavailable
 * for more than 10 minutes (operator v0.7.0).
 */
export const HOOK_FAILED = 'installed but hook failed: ';

/** Why the component's hook failed, if it did. */
export function hookFailure(status: ComponentStatus | undefined): string | undefined {
  const message = status?.message;
  return message?.startsWith(HOOK_FAILED) ? message.slice(HOOK_FAILED.length) : undefined;
}

/**
 * The start of the message of a component whose uninstall waits for another
 * member of its group to go first (operator v0.6.0, #96): it is uninstalling.
 */
export const UNINSTALL_QUEUED = 'uninstall queued: ';

export interface ComponentNotice {
  kind: 'refused' | 'waiting' | 'queued';
  /** The operator's message after the prefix, as written. */
  text: string;
  /**
   * A refusal of a component whose state is Unmanaged: the operator does
   * not manage it and removes nothing (operator v0.7.1,
   * gpillon/k4all-operator#104). It waits on a change of its management,
   * not on what runs on it.
   */
  notManaged?: boolean;
}

/** A refused uninstall or a wait, from the component's status message. */
export function componentNotice(status: ComponentStatus | undefined): ComponentNotice | undefined {
  const refused = uninstallRefusal(status);
  if (refused !== undefined) {
    return status?.state === 'Unmanaged'
      ? { kind: 'refused', text: refused, notManaged: true }
      : { kind: 'refused', text: refused };
  }
  const message = status?.message;
  if (message?.startsWith(UNINSTALL_QUEUED)) {
    return { kind: 'queued', text: message.slice(UNINSTALL_QUEUED.length) };
  }
  return message?.startsWith(WAITING)
    ? { kind: 'waiting', text: message.slice(WAITING.length) }
    : undefined;
}

export interface NoticeGroup {
  kind: ComponentNotice['kind'];
  /** The components that carry this message, by name. */
  names: string[];
  text: string;
  /** The text, prefixed with the names unless it already names one ("kubevirt: …"). */
  label: string;
}

/**
 * Notices grouped by message: every member of a feature group the operator
 * holds (#96) carries the same "uninstall refused: <member>: <reason>; …".
 */
export function groupNotices(notices: (ComponentNotice & { name: string })[]): NoticeGroup[] {
  const groups: NoticeGroup[] = [];
  for (const n of notices) {
    const g = groups.find(x => x.kind === n.kind && x.text === n.text);
    if (g) {
      g.names.push(n.name);
    } else {
      groups.push({ kind: n.kind, names: [n.name], text: n.text, label: n.text });
    }
  }
  for (const g of groups) {
    g.names.sort();
    const named = g.names.some(name => g.text.startsWith(`${name}: `));
    g.label = named ? g.text : `${g.names.join(', ')}: ${g.text}`;
  }
  return groups;
}

/** Every component with a refused uninstall or a wait, by name. */
export function componentNotices(
  rm: ReleaseManifestObject | null | undefined
): (ComponentNotice & { name: string })[] {
  return Object.entries(rm?.status?.components ?? {})
    .map(([name, status]) => ({ name, notice: componentNotice(status) }))
    .filter((e): e is { name: string; notice: ComponentNotice } => !!e.notice)
    .map(e => ({ name: e.name, ...e.notice }))
    .sort((a, b) => a.name.localeCompare(b.name));
}

/** The feature that gates a component: its featureGate, or the operator's name-based fallback. */
export function componentFeature(name: string, spec: ComponentSpec): Feature | undefined {
  if (spec.featureGate) {
    return (FEATURES as string[]).includes(spec.featureGate)
      ? (spec.featureGate as Feature)
      : undefined;
  }
  switch (name) {
    case 'kubevirt':
    case 'virtctl':
    case 'cdi':
    case 'kubevirt-manager':
      return 'virt';
    case 'argocd':
      return 'argocd';
    case 'multus-cni':
    case 'ovs-cni':
      return 'ovsCni';
  }
  return undefined;
}

/**
 * The LoadBalancer IPs the ingress controllers ask for, each once: Traefik's,
 * NGINX's, then Cilium's (IngressConfig.DedicatedIPs, operator v0.4.0).
 */
export function dedicatedIPs(config: ClusterConfigSpec): string[] {
  const ingress = config.ingress ?? {};
  const ips: string[] = [];
  for (const ip of [
    ingress.traefik?.dedicatedIP,
    ingress.nginx?.dedicatedIP,
    ingress.cilium?.dedicatedIP,
  ]) {
    if (ip && !ips.includes(ip)) {
      ips.push(ip);
    }
  }
  return ips;
}

export function componentActivation(
  name: string,
  spec: ComponentSpec,
  config: ClusterConfigSpec
): Activation {
  // Before the management: the release sets kube-vip to Unmanaged, also on
  // the clusters that do not use it (k4all#190).
  if (name === 'kube-vip' && config.cluster?.ha?.type !== 'kubevip') {
    return {
      active: false,
      notUsed: true,
      reason: isKeepalived(config.cluster?.ha)
        ? 'Not used: control plane HA is keepalived, which is not supported from k4all v2.8.0.'
        : `Not used: control plane HA is ${config.cluster?.ha?.type || 'none'}.`,
    };
  }
  if (spec.management === 'Unmanaged') {
    return UNMANAGED_REASON[name]
      ? { active: false, byDesign: true, reason: UNMANAGED_REASON[name] }
      : { active: false, reason: 'Unmanaged: the operator leaves it alone.' };
  }
  if (spec.management === 'Removed') {
    return {
      active: false,
      reason: REMOVED_REASON[name] ?? 'Removed: the operator uninstalls it.',
    };
  }
  const cni = config.networking?.cni?.type ?? '';
  switch (name) {
    case 'calico':
      return cni === 'calico'
        ? { active: true }
        : { active: false, reason: `Not used: the CNI is ${cni || 'unset'}.` };
    case 'cilium':
    case 'cilium-cli':
      return cni === 'cilium'
        ? { active: true }
        : { active: false, reason: `Not used: the CNI is ${cni || 'unset'}.` };
    case 'metallb': {
      if (cni === 'cilium' && dedicatedIPs(config).length === 0) {
        return {
          active: false,
          reason: 'Not used: Cilium handles LoadBalancer addresses and no dedicated IP is set.',
        };
      }
      break;
    }
  }
  const gate = spec.featureGate;
  const anyOf = gate ? ANY_OF_GATE[gate] : undefined;
  if (anyOf) {
    return anyOf.some(f => featureEnabled(f, config))
      ? { active: true, anyOf }
      : {
          active: false,
          anyOf,
          reason: `Needs ${orList(anyOf.map(f => FEATURE_LABEL[f]))}.`,
        };
  }
  const feature = gate === VIRT_METADATA_GATE ? 'virt' : componentFeature(name, spec);
  if (gate && !feature) {
    return { active: false, reason: `Unknown feature gate "${gate}".` };
  }
  if (feature && !featureEnabled(feature, config)) {
    return { active: false, feature, reason: `${FEATURE_LABEL[feature]} is off.` };
  }
  if (gate === VIRT_METADATA_GATE && config.features?.virt?.metadata?.enabled !== true) {
    return {
      active: false,
      feature,
      reason: 'The metadata service is off (features.virt.metadata.enabled).',
    };
  }
  // By name, whatever the gate, as engine.shouldInstall does.
  if (name === HANGAR_NODE_AGENT && config.features?.virt?.hangar?.nodeAgent === false) {
    return {
      active: false,
      ...(feature ? { feature } : {}),
      reason: "Hangar's node agent is turned off (features.virt.hangar.nodeAgent: false).",
    };
  }
  if (name === HANGAR_GUEST_BRIDGE && config.features?.virt?.hangar?.guestBridge === false) {
    return {
      active: false,
      ...(feature ? { feature } : {}),
      reason: "Hangar's guest bridge is turned off (features.virt.hangar.guestBridge: false).",
    };
  }
  return feature ? { active: true, feature } : { active: true };
}

/** Whether a component belongs to the feature (its gate, or one of the features that install it). */
export function belongsTo(activation: Activation, feature: Feature): boolean {
  return activation.feature === feature || !!activation.anyOf?.includes(feature);
}

// -------------------------------------------------------------- Categories

export const CATEGORIES: Record<string, string> = {
  calico: 'Networking',
  cilium: 'Networking',
  'cilium-cli': 'Networking',
  metallb: 'Networking',
  'gateway-api': 'Networking',
  nmstate: 'Networking',
  'multus-cni': 'Networking',
  'ovs-cni': 'Networking',
  'kube-vip': 'Control plane',
  'ingress-nginx': 'Ingress',
  traefik: 'Ingress',
  topolvm: 'Storage',
  'rook-ceph': 'Storage',
  'ceph-csi-drivers': 'Storage',
  'snapshot-controller': 'Storage',
  'csi-driver-nfs': 'Storage',
  'cert-manager': 'Security',
  headlamp: 'Dashboard',
  'metrics-server': 'Monitoring',
  kubevirt: 'Virtualization',
  virtctl: 'Virtualization',
  cdi: 'Virtualization',
  'kubevirt-manager': 'Virtualization',
  hangar: 'Virtualization',
  'hangar-node-agent': 'Virtualization',
  'hangar-guest-bridge': 'Virtualization',
  'k4all-metadata': 'Virtualization',
  cairn: 'Storage',
  velero: 'Backup',
  cellar: 'Backup',
  argocd: 'GitOps',
  'k4all-operator': 'Platform',
};

export function categoryOf(name: string): string {
  return CATEGORIES[name] ?? 'Other';
}

// ----------------------------------------------------------- Upgrade paths

export interface UpgradeProgress {
  /** Intermediate versions still to install, in order, then the target. */
  remaining: string[];
  /** The version the operator installs next. */
  next: string;
}

/**
 * Mirrors engine.UpgradeStep: the path versions strictly between installed
 * and target, in semver order. Null when the component is at its target or
 * the versions are not semver (fresh installs and downgrades go straight to
 * the target, which is also returned as the single remaining step).
 */
export function upgradeProgress(
  spec: ComponentSpec,
  installed: string | undefined
): UpgradeProgress | null {
  if (!installed || sameVersion(installed, spec.version)) {
    return null;
  }
  const from = parseSemver(installed);
  const to = parseSemver(spec.version);
  if (!from || !to || compareSemver(from, to) > 0) {
    return { remaining: [spec.version], next: spec.version };
  }
  const between = (spec.upgradePath ?? [])
    .map(step => ({ raw: step.version, v: parseSemver(step.version) }))
    .filter(
      (s): s is { raw: string; v: NonNullable<ReturnType<typeof parseSemver>> } =>
        s.v !== null && compareSemver(s.v, from) > 0 && compareSemver(s.v, to) < 0
    )
    .sort((a, b) => compareSemver(a.v, b.v))
    .map(s => s.raw);
  const remaining = [...between, spec.version];
  return { remaining, next: remaining[0] };
}

// ------------------------------------------------------------------- Rows

export type Tone = 'success' | 'info' | 'warning' | 'error' | 'neutral';

export interface DisplayState {
  label: string;
  tone: Tone;
  busy: boolean;
}

export function displayState(
  status: ComponentStatus | undefined,
  activation: Activation
): DisplayState {
  const state = status?.state;
  if (status?.message?.startsWith(UNINSTALL_QUEUED)) {
    return { label: 'Uninstall queued', tone: 'info', busy: true };
  }
  switch (state) {
    case 'Installed':
      return { label: 'Installed', tone: 'success', busy: false };
    case 'Failed':
      return { label: 'Failed', tone: 'error', busy: false };
    case 'Pending':
    case 'Installing':
    case 'Upgrading':
    case 'Uninstalling':
      return { label: state, tone: 'info', busy: true };
    case 'Skipped':
      return { label: 'Off', tone: 'neutral', busy: false };
    case 'Removed':
      return { label: 'Removed', tone: 'neutral', busy: false };
    case 'Unmanaged':
      if (activation.notUsed) {
        return { label: 'Off', tone: 'neutral', busy: false };
      }
      return { label: 'Unmanaged', tone: activation.byDesign ? 'info' : 'warning', busy: false };
  }
  if (!activation.active) {
    return { label: 'Off', tone: 'neutral', busy: false };
  }
  return { label: 'Not reconciled yet', tone: 'info', busy: true };
}

/** What the pages say while the operator has written no status for this release (releaseNotSeen). */
export const RELEASE_NOT_SEEN = 'The operator has not looked at this release yet';

/** The state of a component until the operator has looked at the release. */
export const NOT_SEEN_STATE: DisplayState = {
  label: 'Not looked at yet',
  tone: 'info',
  busy: false,
};

/**
 * The ReleaseManifest changed and its status is still that of the generation
 * before: the operator writes in its condition Ready which one it looked at.
 * A cluster patch with a new operator starts so, with the old operator's
 * status (gpillon/k4all-operator#216). False without the two numbers.
 */
export function releaseNotSeen(rm: ReleaseManifestObject | null | undefined): boolean {
  const generation = rm?.metadata.generation;
  const observed = rm?.status?.conditions?.find(c => c.type === 'Ready')?.observedGeneration;
  return generation !== undefined && observed !== undefined && observed < generation;
}

export interface ComponentRow {
  name: string;
  spec: ComponentSpec;
  status?: ComponentStatus;
  category: string;
  activation: Activation;
  state: DisplayState;
  management: 'Managed' | 'Removed' | 'Unmanaged';
  installedVersion?: string;
  upgrade: UpgradeProgress | null;
  dependsOn: string[];
  requiredBy: string[];
  hasOverride: boolean;
  /** A force-resync for this component (or "all") is pending. */
  resyncPending: boolean;
}

/**
 * Whether the Components page lists the row under "Needs attention": failed,
 * busy, upgrading, or Unmanaged where the cluster uses it and the release
 * does not keep it so by design.
 */
export function needsAttention(row: ComponentRow): boolean {
  return (
    row.state.tone === 'error' ||
    row.state.busy ||
    !!row.upgrade ||
    (row.management === 'Unmanaged' && !row.activation.notUsed && !row.activation.byDesign)
  );
}

/** The tooltip of a row's state: the operator's message, unless the component is not used. */
export function stateTitle(row: ComponentRow): string | undefined {
  if (row.state === NOT_SEEN_STATE) {
    return `${RELEASE_NOT_SEEN}.`;
  }
  return row.activation.notUsed
    ? row.activation.reason
    : row.status?.message || row.activation.reason;
}

export function managementOf(spec: ComponentSpec): ComponentRow['management'] {
  return spec.management === 'Removed' || spec.management === 'Unmanaged'
    ? spec.management
    : 'Managed';
}

export function buildRows(
  rm: ReleaseManifestObject | null | undefined,
  config: ClusterConfigSpec
): ComponentRow[] {
  const components = rm?.spec?.components ?? {};
  const statuses = rm?.status?.components ?? {};
  const notSeen = releaseNotSeen(rm);
  const resync = rm?.metadata.annotations?.[FORCE_RESYNC_ANNOTATION];
  const activations: Record<string, Activation> = {};
  for (const [name, spec] of Object.entries(components)) {
    activations[name] = componentActivation(name, spec, config);
  }
  const requiredBy: Record<string, string[]> = {};
  for (const [name, spec] of Object.entries(components)) {
    if (!activations[name].active) {
      continue;
    }
    for (const dep of spec.dependsOn ?? []) {
      (requiredBy[dep] = requiredBy[dep] ?? []).push(name);
    }
  }
  return Object.entries(components)
    .map(([name, spec]) => {
      // The message of a status for another release says nothing of this one.
      const status =
        notSeen && statuses[name] ? { ...statuses[name], message: undefined } : statuses[name];
      const refusal = removalRefusal({ management: managementOf(spec), status });
      // A removal k4all-operator refused: it did not uninstall the component.
      const activation = refusal
        ? { ...activations[name], reason: `Removed, but not uninstalled: ${refusal}` }
        : activations[name];
      const upgrade = activation.active ? upgradeProgress(spec, status?.installedVersion) : null;
      const state = displayState(status, activation);
      // Off and Unmanaged come from the spec, not from what the operator saw.
      const old =
        notSeen &&
        managementOf(spec) !== 'Unmanaged' &&
        (activation.active || state.tone !== 'neutral');
      return {
        name,
        spec,
        status,
        category: categoryOf(name),
        activation,
        state: old ? NOT_SEEN_STATE : state,
        management: managementOf(spec),
        installedVersion: status?.installedVersion,
        upgrade,
        // Dependencies on inactive components (calico vs cilium) are ignored by the operator.
        dependsOn: (spec.dependsOn ?? []).filter(dep => activations[dep]?.active),
        requiredBy: (requiredBy[name] ?? []).sort(),
        hasOverride: !!config.componentOverrides?.[name],
        resyncPending: resync === name || resync === 'all',
      };
    })
    .sort((a, b) => a.category.localeCompare(b.category) || a.name.localeCompare(b.name));
}

/**
 * What the addon can say of the version a component runs:
 * - version: the one k4all-operator recorded (status.installedVersion);
 * - untracked: Unmanaged (its state, or its management before the operator
 *   writes the state). k4all-operator writes the Unmanaged status without
 *   installedVersion, and reads that empty field to tell a switch back to
 *   Managed, so it may run, at any version (gpillon/k4all#202);
 * - unrecorded: installed by k4all-operator, with no version recorded;
 * - none: not installed.
 */
export type InstalledView =
  | { kind: 'version'; version: string }
  | { kind: 'untracked' }
  | { kind: 'unrecorded' }
  | { kind: 'none' };

export function installedView(
  row: Pick<ComponentRow, 'installedVersion' | 'status' | 'management'>
): InstalledView {
  if (row.installedVersion) {
    return { kind: 'version', version: row.installedVersion };
  }
  if (row.status?.state === 'Unmanaged' || row.management === 'Unmanaged') {
    return { kind: 'untracked' };
  }
  if (row.status?.state === 'Installed' || row.status?.state === 'Upgrading') {
    return { kind: 'unrecorded' };
  }
  return { kind: 'none' };
}

/** Why an Unmanaged component has no installed version, for a tooltip. */
export const UNTRACKED_VERSION_TITLE =
  'k4all-operator does not record the version of a component it does not manage (Unmanaged): ' +
  'it may run, at any version. Set it back to Managed to have the release version applied and recorded.';

export function installedVersionText(view: InstalledView): string {
  switch (view.kind) {
    case 'version':
      return view.version;
    case 'untracked':
      return 'not tracked while Unmanaged';
    case 'unrecorded':
      return 'installed, version not recorded';
    case 'none':
      return 'not installed';
  }
}

/**
 * The rows the Components page lists: components with management Removed
 * (e.g. ingress-nginx from v2.4.0) are hidden unless asked for.
 */
export function visibleRows(rows: ComponentRow[], showRemoved: boolean): ComponentRow[] {
  return showRemoved ? rows : rows.filter(r => r.management !== 'Removed');
}

export interface Summary {
  total: number;
  active: number;
  installed: number;
  failed: number;
  busy: number;
  off: number;
  unmanaged: number;
  upgrading: number;
}

export function summarize(rows: ComponentRow[]): Summary {
  const s: Summary = {
    total: rows.length,
    active: 0,
    installed: 0,
    failed: 0,
    busy: 0,
    off: 0,
    unmanaged: 0,
    upgrading: 0,
  };
  for (const row of rows) {
    if (row.activation.active) {
      s.active++;
      // Not what waits to be uninstalled: it is Installed until its turn comes.
      if (row.status?.state === 'Installed' && row.state !== NOT_SEEN_STATE) {
        s.installed++;
      }
    }
    if (row.state.tone === 'error') {
      s.failed++;
    }
    if (row.state.busy) {
      s.busy++;
    }
    if (row.management === 'Unmanaged' && !row.activation.notUsed) {
      s.unmanaged++;
    } else if (!row.activation.active) {
      s.off++;
    }
    if (row.upgrade) {
      s.upgrading++;
    }
  }
  return s;
}

// -------------------------------------------------------------- Management

/** Components the plugin refuses to set to Removed. */
export const PROTECTED_COMPONENTS: Record<string, string> = {
  'k4all-operator': 'Removing it uninstalls the operator itself.',
  headlamp: 'Removing it uninstalls this dashboard.',
};

/** Reasons a component cannot be set to Removed; empty when it can. */
export function removalBlockers(
  row: ComponentRow,
  config: ClusterConfigSpec,
  /** What the installed operator can do; unknown: nothing. */
  caps?: Capabilities
): string[] {
  const blockers: string[] = [];
  if (PROTECTED_COMPONENTS[row.name]) {
    blockers.push(PROTECTED_COMPONENTS[row.name]);
  }
  const cni = config.networking?.cni?.type;
  if (row.name === cni) {
    blockers.push('It is the cluster CNI.');
  }
  if (row.activation.feature && row.management === 'Managed') {
    const f = row.activation.feature;
    blockers.push(
      f !== 'ovsCni' || caps?.ovsCniOff
        ? `Turn off ${FEATURE_LABEL[f]} in ${FEATURE_PLACE[f]} instead.`
        : caps?.ovsCniOffGuard
        ? 'It cannot be removed on a running cluster in this version: no new pod would start.'
        : 'It cannot be removed on a running cluster: no new pod would start. Do not turn ' +
          `${FEATURE_LABEL[f]} off in ${FEATURE_PLACE[f]} either, for the same reason.`
    );
  }
  if (row.requiredBy.length > 0) {
    blockers.push(`Required by ${row.requiredBy.join(', ')}.`);
  }
  const notManaged = notManagedBlocker(row);
  if (notManaged) {
    blockers.push(notManaged);
  }
  return blockers;
}

/**
 * Why a component whose state is Unmanaged cannot be set to Removed:
 * k4all-operator removes nothing it does not manage. From v0.7.1 it refuses
 * the removal (gpillon/k4all-operator#104); v0.7.0 and older marked the
 * component Removed and left it running. So the dialog never offers it,
 * whatever the operator's version.
 */
function notManagedBlocker(row: ComponentRow): string | undefined {
  if (row.status?.state !== 'Unmanaged' || row.management === 'Removed') {
    return undefined;
  }
  if (row.management === 'Unmanaged') {
    return (
      'k4all-operator does not manage it (its state is Unmanaged) and uninstalls nothing it ' +
      'does not manage: switch it to Managed first, then to Removed.'
    );
  }
  // Managed, and still Unmanaged in its state: a static pod whose manifest
  // the operator did not write (it leaves that manifest alone), or a
  // component the operator has not installed or adopted yet.
  return row.spec.type === 'static-pod'
    ? 'k4all-operator did not write its static pod manifest (its state is Unmanaged) and ' +
        'removes only what it wrote: delete the manifest on the nodes, then set it to Unmanaged.'
    : 'k4all-operator does not manage it yet (its state is still Unmanaged): wait until it ' +
        'installs or adopts it, then set it to Removed.';
}

/** Helm components accept value overrides; the others ignore them. */
export function acceptsValues(spec: ComponentSpec): boolean {
  return spec.type === 'helm' || spec.type === 'helm-oci';
}

/** "v2.6.0" from an osImage tag like "v2.6.0-amd64"; null for "latest" or empty. */
export function releaseVersion(rm: ReleaseManifestObject | null | undefined): string | null {
  const tag = rm?.status?.resolvedOSImageTag || rm?.spec?.osImage?.imageTag || '';
  const plain = tag.replace(/-(amd64|arm64)$/, '');
  return parseSemver(plain) ? (plain.startsWith('v') ? plain : `v${plain}`) : null;
}
