/*
 * Velero backups (features.velero, the k4all-operator that brings it): what
 * the Backups page edits and shows. k4all owns Velero's install: the node
 * agent, the plugins and the server's defaults. Cellar, Velero's console,
 * owns every Velero object (storage locations, schedules, backups,
 * restores) and the ConfigMaps Velero reads; this addon only links to it.
 *
 * features.velero is a pointer in the operator's API: the draft never keeps
 * an empty `velero: {}` (setPruned), and a field left at its default is
 * absent, so the release default keeps applying.
 */

import { setPruned } from './objects';
import type { ConditionView } from './rookSettings';
import { Draft } from './settings';
import { ClusterConfigSpec, Condition, VeleroVolumeMethod } from './types';
import type { Issue } from './validation';

export const VELERO_COMPONENT = 'velero';
/** Cellar's roles, from Cellar's GitHub release (gate velero too). */
export const CELLAR_COMPONENT = 'cellar';

export const VELERO_NODE_AGENT_PATH = ['features', 'velero', 'nodeAgent'];
export const VELERO_VOLUME_METHOD_PATH = ['features', 'velero', 'defaults', 'volumeMethod'];
export const VELERO_BACKUP_TTL_PATH = ['features', 'velero', 'defaults', 'backupTTL'];

// ------------------------------------------------------------- node agent

/** The node agent runs unless nodeAgent is false (absent: on). */
export function nodeAgentOn(spec: ClusterConfigSpec): boolean {
  return spec.features?.velero?.nodeAgent !== false;
}

/**
 * Off is written false; on goes back to absent (the default), unless the
 * saved spec says true, which stays.
 */
export function setNodeAgent(draft: Draft, base: Draft, on: boolean): Draft {
  const saved = base.features?.velero?.nodeAgent;
  return setPruned(draft, VELERO_NODE_AGENT_PATH, on ? (saved === true ? true : undefined) : false);
}

// ----------------------------------------------------------- volume method

export const VOLUME_METHODS: VeleroVolumeMethod[] = ['SnapshotAndCopy', 'Snapshot', 'FileCopy'];

/** A volume method or 'default' (absent: the release default). */
export type VolumeMethodChoice = VeleroVolumeMethod | 'default';

export const VOLUME_METHOD_LABEL: Record<VeleroVolumeMethod, string> = {
  SnapshotAndCopy: 'Snapshot, then copy out of the cluster',
  Snapshot: 'Snapshot only',
  FileCopy: 'File copy',
};

/** Each method in plain words: what it keeps, and where. */
export const VOLUME_METHOD_TEXT: Record<VeleroVolumeMethod, string> = {
  SnapshotAndCopy:
    'A real backup. Velero takes a CSI snapshot of each volume, then the node agent copies the ' +
    "snapshot's data to the storage location and deletes the snapshot. The copy is consistent at " +
    'the moment of the snapshot, and it outlives the cluster and its disks.',
  Snapshot:
    "Fast, and quick to restore, but it stays in the cluster's storage: a CSI snapshot of each " +
    'volume, kept where the volume is (a TopoLVM snapshot on the same node and volume group, a ' +
    'ceph-rbd snapshot in the same Ceph pool). Only the Kubernetes objects go to the storage ' +
    'location. Lose that disk or pool and the snapshot goes with it: on its own it is not a backup.',
  FileCopy:
    'The node agent reads the files of each volume through the pod that mounts it, and copies ' +
    'them to the storage location, without a snapshot: for storage that has no snapshots. The ' +
    'files are read while the apps write, so the copy is not of one point in time; a volume no ' +
    'running pod mounts is skipped, and block volumes (VM disks) cannot be copied this way.',
};

/** The method the draft sets; 'default' when absent (or a value this addon does not know). */
export function volumeMethodChoice(spec: ClusterConfigSpec): VolumeMethodChoice {
  const v = spec.features?.velero?.defaults?.volumeMethod;
  return (VOLUME_METHODS as string[]).includes(v ?? '') ? (v as VeleroVolumeMethod) : 'default';
}

/**
 * The method the backups get: the one set, else SnapshotAndCopy with the
 * node agent and Snapshot without it (the operator's EffectiveVolumeMethod).
 */
export function effectiveVolumeMethod(spec: ClusterConfigSpec): VeleroVolumeMethod {
  const choice = volumeMethodChoice(spec);
  if (choice !== 'default') {
    return choice;
  }
  return nodeAgentOn(spec) ? 'SnapshotAndCopy' : 'Snapshot';
}

export function setVolumeMethod(draft: Draft, choice: VolumeMethodChoice): Draft {
  return setPruned(draft, VELERO_VOLUME_METHOD_PATH, choice === 'default' ? undefined : choice);
}

/** The methods that copy data out of the volume: they need the node agent. */
export function needsNodeAgent(method: VeleroVolumeMethod): boolean {
  return method !== 'Snapshot';
}

// ----------------------------------------------------------- backup lifetime

const UNIT_MS: Record<string, number> = {
  ns: 1e-6,
  us: 1e-3,
  µs: 1e-3,
  μs: 1e-3,
  ms: 1,
  s: 1000,
  m: 60_000,
  h: 3_600_000,
};

/**
 * A Go duration (time.ParseDuration, what metav1.Duration reads) in
 * milliseconds: "720h", "1h30m", "90m", "1.5h". Null when Go refuses it:
 * there is no "d" unit.
 */
export function parseGoDuration(text: string): number | null {
  const s = text.trim();
  if (s === '' || s === '+' || s === '-') {
    return null;
  }
  if (s === '0' || s === '+0' || s === '-0') {
    return 0;
  }
  const sign = s.startsWith('-') ? -1 : 1;
  const body = s.replace(/^[+-]/, '');
  const re = /(\d+\.?\d*|\.\d+)(ns|us|µs|μs|ms|s|m|h)/gy;
  let total = 0;
  let at = 0;
  let m: RegExpExecArray | null;
  while ((m = re.exec(body)) !== null) {
    total += parseFloat(m[1]) * UNIT_MS[m[2]];
    at = re.lastIndex;
  }
  return at === body.length && at > 0 ? sign * total : null;
}

const MINUTE = 60_000;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;

/** A lifetime in words: "30 days", "1 week", "12 hours", "1 day and 6 hours". */
export function formatLifetime(ms: number): string {
  const plural = (n: number, unit: string) => `${n} ${unit}${n === 1 ? '' : 's'}`;
  if (ms >= DAY) {
    const days = Math.floor(ms / DAY);
    const hours = Math.round((ms - days * DAY) / HOUR);
    if (hours === 0 && days % 7 === 0 && days < 28) {
      return plural(days / 7, 'week');
    }
    return hours ? `${plural(days, 'day')} and ${plural(hours, 'hour')}` : plural(days, 'day');
  }
  if (ms >= HOUR) {
    const hours = Math.floor(ms / HOUR);
    const minutes = Math.round((ms - hours * HOUR) / MINUTE);
    return minutes
      ? `${plural(hours, 'hour')} and ${plural(minutes, 'minute')}`
      : plural(hours, 'hour');
  }
  return plural(Math.round(ms / MINUTE), 'minute');
}

/** Velero's own default: 30 days. */
export const VELERO_DEFAULT_TTL = '720h';

export function backupTTL(spec: ClusterConfigSpec): string | undefined {
  return spec.features?.velero?.defaults?.backupTTL;
}

/** An empty text goes back to Velero's 30 days (absent). */
export function setBackupTTL(draft: Draft, text: string): Draft {
  const t = text.trim();
  return setPruned(draft, VELERO_BACKUP_TTL_PATH, t === '' ? undefined : t);
}

/** "720h (30 days)", or Velero's default when absent. */
export function formatBackupTTL(value: unknown): string {
  if (value === undefined || value === null || value === '') {
    return "Velero's 30 days";
  }
  const ms = parseGoDuration(String(value));
  return ms === null ? String(value) : `${String(value)} (${formatLifetime(ms)})`;
}

// ------------------------------------------------------------- validation

/** Problems of features.velero: errors block saving (the operator's CEL refuses them too). */
export function veleroIssues(spec: ClusterConfigSpec): Issue[] {
  const velero = spec.features?.velero;
  if (!velero) {
    return [];
  }
  const issues: Issue[] = [];
  const method = volumeMethodChoice(spec);
  if (method !== 'default' && needsNodeAgent(method) && !nodeAgentOn(spec)) {
    issues.push({
      field: 'veleroVolumeMethod',
      severity: 'error',
      message:
        `${VOLUME_METHOD_LABEL[method]} needs the node agent: turn the node agent on, or choose ` +
        `${VOLUME_METHOD_LABEL.Snapshot}.`,
    });
  }
  const raw = velero.defaults?.volumeMethod;
  if (raw !== undefined && method === 'default') {
    issues.push({
      field: 'veleroVolumeMethod',
      severity: 'error',
      message: `"${raw}" is not a volume method: SnapshotAndCopy, Snapshot or FileCopy.`,
    });
  }
  const ttl = velero.defaults?.backupTTL;
  if (ttl !== undefined) {
    const ms = parseGoDuration(ttl);
    if (ms === null) {
      issues.push({
        field: 'veleroBackupTTL',
        severity: 'error',
        message:
          `"${ttl}" is not a duration: write hours and minutes, such as 720h for 30 days or ` +
          '168h for a week (there is no unit for days).',
      });
    } else if (ms < MINUTE) {
      issues.push({
        field: 'veleroBackupTTL',
        severity: 'error',
        message: 'A backup is kept at least 1 minute (1m).',
      });
    } else if (ms < DAY) {
      issues.push({
        field: 'veleroBackupTTL',
        severity: 'warning',
        message:
          `Backups that set no lifetime are deleted after ${formatLifetime(ms)}, with their data ` +
          'in the storage location.',
      });
    }
  }
  return issues;
}

// --------------------------------------------------------------- VeleroReady

/** VeleroReady in words: the operator's reasons (velero_types.go), any other one as written. */
export function veleroReadyView(cond: Condition | undefined): ConditionView | null {
  if (!cond) {
    return null;
  }
  const message = cond.message;
  switch (cond.reason) {
    case 'Ready':
      return {
        title: 'Velero is ready: the server, the node agents and every storage location',
        severity: 'success',
        message,
      };
    case 'SomeStorageLocationsUnavailable':
      return {
        title: 'Backups go only to the storage locations that are available',
        severity: 'warning',
        message,
        hint: 'Check the others in Cellar: the bucket, its address and its credentials.',
      };
    case 'NoStorageLocation':
      return {
        title: 'Velero runs, and has no storage location yet',
        severity: 'info',
        message,
        hint:
          'Add one in Cellar: the S3 bucket where backups are kept. A bucket outside this cluster ' +
          'keeps them when the cluster is lost; one on its own Ceph does not.',
      };
    case 'StorageLocationsUnavailable':
      return {
        title: 'No storage location is available: backups cannot be made',
        severity: 'error',
        message,
        hint: 'Check the locations in Cellar: the bucket, its address and its credentials.',
      };
    case 'NodeAgentsNotReady':
      return {
        title: 'The node agent is not ready on every node',
        severity: 'warning',
        message,
        hint:
          'Copying a snapshot out of the cluster, and file copy, need the node agent on the node ' +
          'of the volume.',
      };
    case 'ServerUnavailable':
      return { title: 'The Velero server is not available', severity: 'error', message };
    case 'VeleroInstalling':
      return { title: 'Velero is being installed', severity: 'info', message };
    case 'InstallFailed':
      return {
        title: 'Velero could not be installed or upgraded',
        severity: 'error',
        message,
        hint: 'k4all-operator tries again, waiting longer each time; the message says what failed.',
      };
    case 'NotManaged':
      return {
        title: 'k4all-operator does not manage Velero on this cluster',
        severity: 'info',
        message,
        hint: "The release's velero component is Unmanaged or Removed: k4all neither installs nor checks it.",
      };
    case 'NotInRelease':
      return {
        title: "This cluster's release does not ship Velero",
        severity: 'warning',
        message,
        hint: 'Velero comes with a k4all release that lists it: upgrade the cluster from the Upgrades page.',
      };
    case 'CheckFailed':
      return {
        title: "k4all-operator could not read Velero's objects",
        severity: 'warning',
        message,
      };
    case 'UninstallRefused':
      return {
        title: 'Velero stays installed while a backup or a restore runs',
        severity: 'warning',
        message,
        hint:
          'It goes once they have ended. To turn Velero off sooner, delete them in Cellar, and pause ' +
          'the schedules there so that no new backup starts.',
      };
    case 'VeleroUninstalling':
      return { title: 'Velero is being uninstalled', severity: 'info', message };
  }
  return {
    title: `Velero: ${cond.reason || cond.status}`,
    severity: cond.status === 'True' ? 'success' : cond.status === 'False' ? 'warning' : 'info',
    message,
  };
}

// ------------------------------------------------------------------ Cellar

/** A route as Headlamp keeps it in its store (state.routes.routes, keyed by path). */
export interface StoreRoute {
  path?: string | string[];
  name?: string;
  useClusterURL?: boolean;
}

/** Cellar's one route, /backup with optional parameters (/backup/:view?/:a?/:b?/:c?). */
const CELLAR_ROUTE = /^\/backup\/?((\/:[A-Za-z0-9_]+\?)*)$/;

export const CELLAR_PATH = '/backup';

/**
 * The URL of Cellar's overview, when Headlamp has Cellar's route
 * registered; null otherwise: no route, no link, never a dead one (as
 * Hangar finds Cairn's routes).
 */
export function cellarURL(
  routes: Record<string, StoreRoute> | null | undefined,
  cluster: string | null | undefined
): string | null {
  for (const r of Object.values(routes ?? {})) {
    const paths = Array.isArray(r?.path) ? r.path : r?.path ? [r.path] : [];
    if (paths.some(p => CELLAR_ROUTE.test(p))) {
      return r.useClusterURL !== false && cluster
        ? `/c/${encodeURIComponent(cluster)}${CELLAR_PATH}`
        : CELLAR_PATH;
    }
  }
  return null;
}
