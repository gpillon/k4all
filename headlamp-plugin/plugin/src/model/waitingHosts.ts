/*
 * The machines that wait in Cloister, for the Add node page: what the page
 * says of Cloister's boot server (features.cloister.bootServer and the
 * condition CloisterBootServerReady of k4all-operator, BootServerReady of
 * Cloister's own settings), and which Hosts wait for an approval.
 */

import { parseQuantity } from './nodeSettings';
import { isPlainObject } from './objects';
import { ClusterConfigObject, Condition, ObjectMeta, ReleaseManifestObject } from './types';
import { formatDuration } from './upgrades';

export const CLOISTER_GROUP_VERSION = 'cloister.magesgate.com/v1alpha1';
export const CLOISTER_NAMESPACE = 'cloister-system';
/** The component of the ReleaseManifest that runs the boot server. */
const BOOT_COMPONENT = 'cloister-boot';
const READY_CONDITION = 'CloisterBootServerReady';
const CLOISTER_CONDITION = 'BootServerReady';

/** Cloister's page of one machine, where it is approved, and its boot media. */
export const hostPath = (name: string) => `/cloister/hosts/host/${encodeURIComponent(name)}`;
export const MEDIA_PATH = '/cloister/hosts/media';

export interface HostDisk {
  name: string;
  size?: string | number;
  model?: string;
  /** NVMe, SSD, HDD or Virtual. */
  kind?: string;
  /** Its name under /dev/disk/by-id, and the others there and under /dev/disk/by-path. */
  byID?: string;
  aliases?: string[];
  serial?: string;
  removable?: boolean;
  /** It has partitions or a file system. */
  hasData?: boolean;
}

export interface HostNic {
  name: string;
  mac?: string;
  addresses?: string[];
  /** The machine reached Cloister through this card. */
  uplink?: boolean;
}

/** Cloister's Host, as far as the page reads it. */
export interface HostObject {
  metadata: ObjectMeta;
  spec?: { approved?: boolean };
  status?: {
    phase?: string;
    lastSeen?: string;
    claimedBy?: object;
    /** The machine becomes a node of this cluster, or is one. */
    k4all?: { step?: string };
    /** Names this start of the machine: every start has another one. */
    start?: string;
    /** Media, Network or Baseboard. */
    startedFrom?: string;
    inventory?: {
      manufacturer?: string;
      product?: string;
      serialNumber?: string;
      disks?: HostDisk[];
      nics?: HostNic[];
    };
  };
}

export interface CloisterConfigObject {
  metadata: ObjectMeta;
  status?: { conditions?: Condition[] };
}

/** Whether the v1alpha1 of a CustomResourceDefinition has a field. */
function servesField(crd: unknown, path: string[]): boolean {
  const versions = isPlainObject(crd) && isPlainObject(crd.spec) ? crd.spec.versions : null;
  return (
    Array.isArray(versions) &&
    versions.some(v => {
      let schema = v?.name === 'v1alpha1' ? v.schema?.openAPIV3Schema : undefined;
      for (const field of path) {
        schema = schema?.properties?.[field];
      }
      return !!schema;
    })
  );
}

/** Whether the served ClusterConfig has features.cloister.bootServer: older operators have no such setting. */
export const servesBootServer = (crd: unknown) =>
  servesField(crd, ['spec', 'features', 'cloister', 'bootServer']);

/**
 * Whether Cloister's page of a boot media has the values for a DHCP server:
 * they came with the field that says what a machine asked for last.
 */
export const servesNetworkStart = (crd: unknown) => servesField(crd, ['status', 'networkStart']);

const conditionOf = (o: { status?: { conditions?: Condition[] } } | null, type: string) =>
  o?.status?.conditions?.find(c => c.type === type);

/** Hosted clusters are on. Their Cloister may have a boot server that an admin added. */
export const hostedClusters = (cc: ClusterConfigObject | null) =>
  cc?.spec?.features?.cloister?.enabled === true;

const settingOn = (cc: ClusterConfigObject | null) =>
  cc?.spec?.features?.cloister?.bootServer?.enabled === true;

/** The ClusterConfig itself shows that the operator has the setting: nobody has to ask. */
export const showsBootServer = (cc: ClusterConfigObject | null) =>
  !!cc?.spec?.features?.cloister?.bootServer || !!conditionOf(cc, READY_CONDITION);

/** Cloister runs, or is on its way: its objects can be asked for. */
export const cloisterWanted = (cc: ClusterConfigObject | null) =>
  settingOn(cc) || hostedClusters(cc);

export type BootServer =
  /** Off, and this release can turn it on. */
  | { state: 'off' }
  /** The k4all release has no component for it. */
  | { state: 'newer' }
  | { state: 'removing'; message?: string }
  /** On, and not ready: in the words of the operator, or of Cloister. */
  | { state: 'waits'; message?: string; failed: boolean }
  | { state: 'on' };

/**
 * The boot server, for an operator that has the setting. It runs for the
 * setting, or because an admin added it beside hosted clusters: Cloister's
 * condition is there only then. Turning on hosted clusters alone starts none.
 */
export function bootServer(
  cc: ClusterConfigObject | null,
  rm: ReleaseManifestObject | null,
  config: CloisterConfigObject | null
): BootServer {
  const operator = conditionOf(cc, READY_CONDITION);
  const cloister = conditionOf(config, CLOISTER_CONDITION);
  const noAddress: BootServer | null =
    cloister?.status === 'False'
      ? { state: 'waits', message: cloister.message, failed: true }
      : null;
  if (settingOn(cc)) {
    if (operator?.reason === 'NotInRelease') {
      return { state: 'newer' };
    }
    if (operator?.status === 'True') {
      return noAddress ?? { state: 'on' };
    }
    return {
      state: 'waits',
      message: operator?.message,
      failed: operator?.reason === 'InstallFailed' || operator?.reason === 'NotManaged',
    };
  }
  if (operator) {
    return { state: 'removing', message: operator.message };
  }
  if (hostedClusters(cc) && cloister) {
    return noAddress ?? { state: 'on' };
  }
  return rm && !rm.spec?.components?.[BOOT_COMPONENT] ? { state: 'newer' } : { state: 'off' };
}

/** Nobody approved the machine and nothing uses it. */
export const isWaiting = (h: HostObject) =>
  h.status?.phase === 'Discovered' &&
  !h.spec?.approved &&
  !h.status.claimedBy &&
  (!h.status.k4all || h.status.k4all.step === 'Failed') &&
  !h.metadata.deletionTimestamp;

/** The machines that wait, the one that came last first. */
export function waitingHosts(hosts: HostObject[]): HostObject[] {
  return hosts
    .filter(isWaiting)
    .sort(
      (a, b) =>
        (b.metadata.creationTimestamp ?? '').localeCompare(a.metadata.creationTimestamp ?? '') ||
        a.metadata.name.localeCompare(b.metadata.name)
    );
}

const GiB = 2 ** 30;

/** "nvme0n1: Samsung 980 PRO, 466 GiB NVMe". */
export function diskWords(d: HostDisk): string {
  const bytes = parseQuantity(d.size === undefined ? undefined : String(d.size));
  const size =
    bytes === null
      ? ''
      : bytes >= 1024 * GiB
      ? `${Math.round((bytes / (1024 * GiB)) * 10) / 10} TiB`
      : `${Math.round(bytes / GiB)} GiB`;
  const what = [d.model, [size, d.kind].filter(Boolean).join(' ')].filter(Boolean).join(', ');
  return what ? `${d.name}: ${what}` : d.name;
}

/** "eno1: a4:bb:6d:00:11:22, 10.0.0.23"; addresses that every card makes up are left out. */
export function nicWords(n: HostNic): string {
  const addresses = (n.addresses ?? [])
    .map(a => a.split('/')[0])
    .filter(a => !/^(fe80:|127\.|::1$)/i.test(a));
  const what = [n.mac, ...addresses].filter(Boolean).join(', ');
  return what ? `${n.name}: ${what}` : n.name;
}

/** "Dell Inc. OptiPlex 7060", or nothing. */
export const machineModel = (h: HostObject) =>
  [h.status?.inventory?.manufacturer, h.status?.inventory?.product].filter(Boolean).join(' ');

/** "12 s ago". */
export function lastSeen(h: HostObject, now: number): string {
  const at = Date.parse(h.status?.lastSeen ?? '');
  if (Number.isNaN(at)) {
    return 'not known';
  }
  return now - at < 5000 ? 'just now' : `${formatDuration(now - at)} ago`;
}
