/*
 * NodeJoinRequest (k4all-operator v0.9.0): the cluster is open for one new
 * node, for a limited time. The operator makes a code and puts it into one
 * Secret; this file says when the page may ask for that Secret, what an
 * admin types on the new node, and how a request is described.
 */

import yaml from 'js-yaml';
import { atLeast } from './capabilities';
import { Tone } from './components';
import type { NodeNetwork, NodeProfile } from './nodeFile';
import { compareSemver, parseSemver } from './semver';
import { ClusterUpgradeStatus, K4ALL_GROUP_VERSION, ObjectMeta } from './types';

export type JoinRole = 'worker' | 'control';

/** spec.machine: a machine that waits in Cloister (model/machineJoin.ts). */
export interface NodeJoinMachine {
  /** The Host, and its status.start as the admin saw it. */
  host: string;
  start: string;
  /** The disk that is erased, copied from the inventory of the Host. */
  disk: { path: string; serial?: string; size: string | number };
  name?: string;
  network?: NodeNetwork;
  user: { sshKeys: string[] };
  /** The machine did not start from a boot media in somebody's hands, and may join all the same. */
  allowNetworkStart?: boolean;
}

export interface NodeJoinRequestObject {
  metadata: ObjectMeta;
  spec: {
    role: JoinRole | string;
    ttl?: string;
    /** command (also when it is missing), profile: a file for the new machine, or machine. */
    form?: string;
    profile?: NodeProfile;
    machine?: NodeJoinMachine;
  };
  status?: {
    /** Pending, Ready, Joined, Expired or Failed; nothing before the operator's first look. */
    phase?: string;
    message?: string;
    expiresAt?: string;
    secretRef?: { namespace: string; name: string };
    nodeName?: string;
    /** More nodes that used the same code: an alarm. */
    otherNodeNames?: string[];
    nodeReady?: boolean;
    /** How far a machine of Cloister is. */
    machine?: {
      /** Refused, Accepted, Installing, Installed or Failed; nothing before Cloister's first look. */
      phase?: string;
      message?: string;
      progress?: number;
      /** The machine got the join data. Until then nothing was erased. */
      fetchedAt?: string;
      installedAt?: string;
      /** The machine must have begun before. The rest of the join is for the installation. */
      beginBefore?: string;
      /** The machine as its Host had it: that can be gone. */
      serialNumber?: string;
      manufacturer?: string;
      product?: string;
    };
    completionTime?: string;
  };
}

export const JOIN_SCRIPT = 'sudo /var/opt/k4all/bin/join_cluster.sh';
/** From this release of the node's image the script asks for the code. */
export const JOIN_ASKS_SINCE = 'v2.8.3';
export const ADD_NODE_DOCS_URL =
  'https://github.com/gpillon/k4all/blob/main/docs/add-and-remove-nodes.md';
export const KUBE_VIP_DOCS_URL = 'https://github.com/gpillon/k4all/blob/main/docs/kube-vip.md';

/** What a request makes: a code to type, or a file that installs the machine too. */
export type JoinForm = 'command' | 'profile';

/** A file is open for longer: the installation and the first start of the machine have to fit. */
export const DEFAULT_TTL: Record<JoinForm, string> = { command: '30m', profile: '1h' };
const TTLS: { value: string; label: string; control: boolean; file: boolean }[] = [
  { value: '15m', label: '15 minutes', control: true, file: false },
  { value: '30m', label: '30 minutes', control: true, file: false },
  { value: '1h', label: '1 hour', control: true, file: true },
  { value: '2h', label: '2 hours', control: true, file: true },
  { value: '8h', label: '8 hours', control: false, file: true },
  { value: '24h', label: '24 hours', control: false, file: true },
];

/** How long a join can be open: the operator takes at most 2 hours for a control plane. */
export function ttlChoices(
  role: JoinRole,
  form: JoinForm = 'command'
): { value: string; label: string }[] {
  return TTLS.filter(t => (role === 'worker' || t.control) && (form === 'command' || t.file));
}

/** The time that counts: the chosen one, or the default when there is none or it is not allowed. */
export function ttlFor(role: JoinRole, chosen: string | null, form: JoinForm = 'command'): string {
  return ttlChoices(role, form).find(t => t.value === chosen)?.value ?? DEFAULT_TTL[form];
}

/** With a profile the operator makes a file. Without one the request is as every v0.9.0 knows it. */
export function newJoinRequest(role: JoinRole, ttl: string, profile?: NodeProfile) {
  return {
    apiVersion: K4ALL_GROUP_VERSION,
    kind: 'NodeJoinRequest',
    metadata: { generateName: `join-${role}-` },
    spec: { role, ttl, ...(profile ? { form: 'profile', profile } : {}) },
  };
}

/** A machine that waits in Cloister becomes a node. */
export function newMachineRequest(role: JoinRole, ttl: string, machine: NodeJoinMachine) {
  const request = newJoinRequest(role, ttl);
  return { ...request, spec: { ...request.spec, form: 'machine', machine } };
}

export function roleName(role: string): string {
  return role === 'control' ? 'control plane' : role;
}

/** The ISO that installs a machine of this role with no questions. */
export function isoName(role: string): string {
  return role === 'control' ? 'k4all-control' : 'k4all-worker';
}

/**
 * The Secret with the code (and the file), only while the join is open: the phase
 * is Ready and nobody deleted the request.
 */
export function codeSecret(
  r: NodeJoinRequestObject | null
): { namespace: string; name: string } | null {
  return r?.status?.phase === 'Ready' && !r.metadata.deletionTimestamp
    ? r.status.secretRef ?? null
    : null;
}

/**
 * What the operator says of a machine that used the code while the join is
 * still open: its certificate waits for something. The rest of the time the
 * message tells how to use the code with kubectl, which this page does itself.
 */
export function machineMessage(r: NodeJoinRequestObject): string | null {
  const message = r.status?.message ?? '';
  return codeSecret(r) && message.startsWith('The node ') ? message : null;
}

/** The join is open, or will be: it has not ended. */
export function isOpen(r: NodeJoinRequestObject): boolean {
  return !['Joined', 'Expired', 'Failed'].includes(r.status?.phase ?? '');
}

/**
 * The code of a Secret's data. It goes into a root shell, so anything but
 * base64 is refused, and the error does not repeat what was read.
 */
export function decodeCode(data: string | undefined): string {
  let code = '';
  try {
    code = atob(data ?? '').replace(/\s/g, '');
  } catch {
    // no base64: the same answer as an empty one
  }
  if (!/^[A-Za-z0-9+/]{16,}={0,2}$/.test(code)) {
    throw new Error('The Secret has no code that a node can use.');
  }
  return code;
}

/** What to type for a machine whose release does not ask for the code. */
export function joinLine(code: string): string {
  return `${JOIN_SCRIPT} '${code}'`;
}

/**
 * The releases that the nodes run, each once, the oldest first; empty when
 * none is known. Not currentRelease: that is the cluster's, and a cluster
 * patch changes it without the nodes.
 */
export function nodeReleases(status: ClusterUpgradeStatus | undefined): string[] {
  const all = [status?.nodeRelease, ...(status?.nodes ?? []).map(n => n.release)];
  return Array.from(new Set(all))
    .filter((r): r is string => !!parseSemver(r))
    .sort((a, b) => compareSemver(parseSemver(a)!, parseSemver(b)!));
}

/**
 * Whether the script of these releases asks for the code. null: it cannot be
 * told, because there is no release or because they do not all do the same.
 */
export function asksForCode(releases: string[]): boolean | null {
  const answers = new Set(releases.map(r => atLeast(r, JOIN_ASKS_SINCE)));
  return answers.size === 1 ? answers.has(true) : null;
}

/** "29 min 12 s", "1 h 05 min"; null when the time is over or not known. */
export function timeLeft(expiresAt: string | undefined, now: number): string | null {
  const seconds = Math.floor((Date.parse(expiresAt ?? '') - now) / 1000);
  if (!(seconds > 0)) {
    return null;
  }
  const two = (n: number) => String(n).padStart(2, '0');
  const h = Math.floor(seconds / 3600);
  const m = Math.floor(seconds / 60) % 60;
  if (h > 0) {
    return `${h} h ${two(m)} min`;
  }
  return m > 0 ? `${m} min ${two(seconds % 60)} s` : `${seconds} s`;
}

/**
 * Whether the control planes share an API address: controlPlaneEndpoint in
 * the ClusterConfiguration of kube-system/kubeadm-config, which is what the
 * operator looks at. unknown: the page could not read it, and the request
 * itself says it.
 */
export type SharedAddress = 'yes' | 'no' | 'unknown';

export function sharedAddress(clusterConfiguration: string | undefined): SharedAddress {
  try {
    const cfg = yaml.load(clusterConfiguration ?? '') as { controlPlaneEndpoint?: unknown } | null;
    if (!cfg || typeof cfg !== 'object') {
      return 'unknown';
    }
    return cfg.controlPlaneEndpoint ? 'yes' : 'no';
  } catch {
    return 'unknown';
  }
}

/** All the nodes that used a code which more than one node used. */
export function nodesOfSharedCode(r: NodeJoinRequestObject): string[] {
  const others = r.status?.otherNodeNames ?? [];
  return others.length === 0 ? [] : [r.status?.nodeName, ...others].filter((n): n is string => !!n);
}

/** How far the machine of an open request is, in the phases of Cloister. */
function machineView(phase: string | undefined): { label: string; tone: Tone; busy?: boolean } {
  switch (phase) {
    case undefined:
    case '':
      return { label: 'Waits for Cloister', tone: 'info', busy: true };
    case 'Refused':
      return { label: 'Refused for now', tone: 'warning' };
    case 'Installed':
      return { label: 'Installed, not joined yet', tone: 'info', busy: true };
    default:
      return { label: phase, tone: 'info', busy: true };
  }
}

/** gone: the Node of a machine that joined is not in the cluster any more. */
export function phaseView(
  r: NodeJoinRequestObject,
  gone = false
): {
  label: string;
  tone: Tone;
  busy?: boolean;
} {
  if (r.metadata.deletionTimestamp) {
    return { label: 'Closing', tone: 'neutral', busy: true };
  }
  switch (r.status?.phase) {
    case undefined:
    case '':
    case 'Pending':
      return { label: 'Getting ready', tone: 'info', busy: true };
    case 'Ready':
      return r.spec.machine
        ? machineView(r.status.machine?.phase)
        : { label: 'Open', tone: 'info' };
    case 'Joined':
      if (gone) {
        return { label: 'Joined, Node gone', tone: 'neutral' };
      }
      return r.status?.nodeReady
        ? { label: 'Joined, Ready', tone: 'success' }
        : { label: 'Joined, not Ready yet', tone: 'info', busy: true };
    case 'Expired':
      return { label: r.spec.machine ? 'Time is over' : 'Not used', tone: 'neutral' };
    case 'Failed':
      return { label: 'Failed', tone: 'error' };
    default:
      return { label: r.status!.phase!, tone: 'neutral' };
  }
}

/** Closed requests in the list before "Show all". */
export const CLOSED_SHOWN = 5;

/** Open requests first, then the closed ones; the newest first in both. */
export function sortRequests(list: NodeJoinRequestObject[]): {
  open: NodeJoinRequestObject[];
  closed: NodeJoinRequestObject[];
} {
  const at = (r: NodeJoinRequestObject) => Date.parse(r.metadata.creationTimestamp ?? '') || 0;
  const sorted = [...list].sort((a, b) => at(b) - at(a));
  return { open: sorted.filter(isOpen), closed: sorted.filter(r => !isOpen(r)) };
}
