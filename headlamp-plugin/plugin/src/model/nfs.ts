/*
 * NFS StorageClasses (k4all v2.7.2, k4all-operator v0.7.0, capability nfs):
 * the entries of spec.features.nfs.classes as the dialogs edit them, the
 * CRD's rules checked before the dry run, the probe results in words, the
 * nfs-probe annotation ("Probe now"), the default StorageClass
 * (spec.storage.defaultClass) and the operator's messages about them. The
 * operator's side is api/v1alpha1/nfs_types.go and
 * internal/controller/hooks/nfs_*.go (release-v0.7.0).
 *
 * The addon reads no Secret: an entry's mount-options Secret is named only.
 */

import type { ChangeItem } from './changes';
import { componentNotice, HOOK_FAILED, Tone } from './components';
import { getIn, jsonEqual, setPruned } from './objects';
import { CEPHFS_STORAGE_CLASS } from './rookSettings';
import { Draft } from './settings';
import {
  ClusterConfigObject,
  ClusterConfigSpec,
  COMPONENT_LABEL,
  ComponentStatus,
  DEFAULT_CLASS_ANNOTATION,
  NFS_CLASS_ANNOTATION,
  NFS_PROBE_ANNOTATION,
  NFSClass,
  NFSClassStatus,
  NFSProbeStatus,
  NFSVersion,
  ReleaseManifestObject,
  StorageClassLike,
} from './types';
import { Issue } from './validation';

export const NFS_COMPONENT = 'csi-driver-nfs';
export const NFS_DRIVER = 'nfs.csi.k8s.io';
/** Where csi-driver-nfs runs, with the entries' mount-options Secrets. */
export const NFS_NAMESPACE = 'csi-nfs';
export const NFS_ENABLED_PATH = ['features', 'nfs', 'enabled'];
export const NFS_CLASSES_PATH = ['features', 'nfs', 'classes'];
export const DEFAULT_CLASS_PATH = ['storage', 'defaultClass'];
export const TOPOLVM_CLASS = 'topolvm-provisioner';
export const CEPH_RBD_CLASS = 'ceph-rbd';
/** k4all's other StorageClasses: an entry may not take their names. */
export const RESERVED_CLASS_NAMES = [TOPOLVM_CLASS, CEPH_RBD_CLASS, CEPHFS_STORAGE_CLASS];
export const MAX_NFS_CLASSES = 32;
export const MAX_MOUNT_OPTIONS = 32;
export const NFS_DOCS_URL = 'https://github.com/gpillon/k4all/blob/main/docs/nfs.md';

export const NFS_VERSIONS: NFSVersion[] = ['4.1', '4.2', '4.0'];
export const RECLAIM_POLICIES = ['Delete', 'Retain'];
export const ON_DELETE = ['delete', 'retain', 'archive'];
export const CLONE_STRATEGIES = ['', 'copy', 'csi-clone'];

/** The operator's defaults of an entry (no CRD defaults: absent is this). */
export const NFS_DEFAULTS = {
  nfsVersion: '4.1',
  reclaimPolicy: 'Delete',
  onDelete: 'delete',
  mountPermissions: '0',
} as const;

/** The subDir variables csi-driver-nfs fills in (plain strings, not templates). */
export const PV_NAME = '${pv.metadata.name}';
export const PVC_NAME = '${pvc.metadata.name}';
export const PVC_NAMESPACE = '${pvc.metadata.namespace}';
/**
 * What the add dialog offers for subDir: a folder per namespace, named after
 * the claim and its volume. Empty is the driver's own: one folder per
 * volume, named after its PersistentVolume (pvc-<uid>).
 */
export const SUGGESTED_SUB_DIR = `${PVC_NAMESPACE}/${PVC_NAME}-${PV_NAME}`;

/** The entries of the spec, none without NFS. */
export function nfsClasses(spec: ClusterConfigSpec): NFSClass[] {
  return spec.features?.nfs?.classes ?? [];
}

export function setNfsClasses(draft: Draft, classes: NFSClass[]): Draft {
  return setPruned(draft, NFS_CLASSES_PATH, classes.length > 0 ? classes : undefined);
}

/** The status of each class, by name (removed entries with volumes included). */
export function nfsStatuses(
  status: { features?: { nfs?: { classes?: NFSClassStatus[] } } } | undefined
): NFSClassStatus[] {
  return status?.features?.nfs?.classes ?? [];
}

export function secretName(entry: string): string {
  return `${entry}-mount-options`;
}

export function exportOf(e: Pick<NFSClass, 'server' | 'share'>): string {
  return `${e.server}:${e.share}`;
}

// --------------------------------------------------------------- the form

/** An entry as the add and edit dialogs hold it: every field shown, defaults filled in. */
export interface NfsForm {
  name: string;
  server: string;
  share: string;
  nfsVersion: string;
  /** One option per line. */
  mountOptions: string;
  subDir: string;
  reclaimPolicy: string;
  onDelete: string;
  mountPermissions: string;
  defaultForVMs: boolean;
  cloneStrategy: string;
}

export type NfsField = keyof NfsForm;

/** A new entry: the defaults shown, and the suggested subDir. */
export function newForm(): NfsForm {
  return {
    name: '',
    server: '',
    share: '',
    nfsVersion: NFS_DEFAULTS.nfsVersion,
    mountOptions: '',
    subDir: SUGGESTED_SUB_DIR,
    reclaimPolicy: NFS_DEFAULTS.reclaimPolicy,
    onDelete: NFS_DEFAULTS.onDelete,
    mountPermissions: NFS_DEFAULTS.mountPermissions,
    defaultForVMs: false,
    cloneStrategy: '',
  };
}

/** An entry as the form shows it: an absent field reads as the operator's default. */
export function formOf(e: NFSClass): NfsForm {
  return {
    name: e.name ?? '',
    server: e.server ?? '',
    share: e.share ?? '',
    nfsVersion: e.nfsVersion || NFS_DEFAULTS.nfsVersion,
    mountOptions: (e.mountOptions ?? []).join('\n'),
    subDir: e.subDir ?? '',
    reclaimPolicy: e.reclaimPolicy || NFS_DEFAULTS.reclaimPolicy,
    onDelete: e.onDelete || NFS_DEFAULTS.onDelete,
    mountPermissions: e.mountPermissions || NFS_DEFAULTS.mountPermissions,
    defaultForVMs: e.defaultForVMs === true,
    cloneStrategy: e.cloneStrategy ?? '',
  };
}

/** The lines of the mount options field, trimmed, empty ones left out. */
export function parseMountOptions(text: string): string[] {
  return text
    .split('\n')
    .map(l => l.trim())
    .filter(l => l !== '');
}

/** The value of a form field as the entry stores it; undefined leaves the field out. */
function fieldValue(form: NfsForm, field: NfsField): unknown {
  switch (field) {
    case 'mountOptions': {
      const list = parseMountOptions(form.mountOptions);
      return list.length ? list : undefined;
    }
    case 'defaultForVMs':
      return form.defaultForVMs ? true : undefined;
    case 'subDir':
    case 'cloneStrategy':
      return form[field].trim() || undefined;
    default:
      return (form[field] as string).trim();
  }
}

const FORM_FIELDS: NfsField[] = [
  'name',
  'server',
  'share',
  'nfsVersion',
  'mountOptions',
  'subDir',
  'reclaimPolicy',
  'onDelete',
  'mountPermissions',
  'defaultForVMs',
  'cloneStrategy',
];

/**
 * The entry the form makes. A new one gets every field shown, the defaults
 * included, so the ClusterConfig says what the class is; an edit changes
 * only the fields the user changed, so a field left absent (an entry made
 * with kubectl) stays absent.
 */
export function entryFromForm(form: NfsForm, original?: NFSClass): NFSClass {
  const out: Record<string, unknown> = original ? { ...original } : {};
  const shown = original ? formOf(original) : undefined;
  for (const field of FORM_FIELDS) {
    if (shown && jsonEqual(fieldValue(shown, field), fieldValue(form, field))) {
      continue;
    }
    const value = fieldValue(form, field);
    if (value === undefined) {
      delete out[field];
    } else {
      out[field] = value;
    }
  }
  return out as unknown as NFSClass;
}

// ------------------------------------------------------- the CRD's rules

export interface FieldProblem {
  field: NfsField;
  message: string;
}

const DNS_LABEL = /^[a-z0-9]([-a-z0-9]*[a-z0-9])?$/;
const OCTAL_MODE = /^[0-7]{1,4}$/;

/** The CRD's refusals of one mount option, as its CEL messages say them. */
export function mountOptionProblem(option: string): string | undefined {
  if (option.length > 256) {
    return `"${option.slice(0, 40)}…": at most 256 characters.`;
  }
  if (option.includes(',')) {
    return `"${option}": one mount option per line, no comma.`;
  }
  if (option.startsWith('nfsvers=') || option.startsWith('vers=')) {
    return `"${option}": nfsvers= and vers= are set by the NFS version.`;
  }
  if (option.startsWith('sec=') && option.includes('krb5')) {
    return `"${option}": Kerberos (sec=krb5, krb5i, krb5p) is not supported.`;
  }
  if (option.startsWith('context=')) {
    return `"${option}": context= is not supported (it does not work through the driver).`;
  }
  return undefined;
}

/** Why subDir is refused, as the CRD checks it; undefined when it is fine (empty included). */
export function subDirProblem(subDir: string | undefined): string | undefined {
  if (!subDir) {
    return undefined;
  }
  if (subDir.length > 512) {
    return 'subDir: at most 512 characters.';
  }
  // CEL's replace replaces every occurrence.
  const rest = [PVC_NAMESPACE, PVC_NAME, PV_NAME].reduce(
    (text, v) => text.split(v).join(''),
    subDir
  );
  if (rest.includes('${')) {
    return `subDir knows only ${PVC_NAMESPACE}, ${PVC_NAME} and ${PV_NAME}.`;
  }
  if (!subDir.includes(PV_NAME) && !(subDir.includes(PVC_NAMESPACE) && subDir.includes(PVC_NAME))) {
    return `subDir must hold ${PV_NAME}, or both ${PVC_NAMESPACE} and ${PVC_NAME}: one folder per volume.`;
  }
  return undefined;
}

/**
 * What the CRD would refuse in an entry, per field, so the dialog says it
 * before the dry run: others are the other entries, original the saved
 * entry of the same name (an edit).
 */
export function entryProblems(
  e: NFSClass,
  ctx: { others: NFSClass[]; original?: NFSClass }
): FieldProblem[] {
  const out: FieldProblem[] = [];
  const add = (field: NfsField, message: string) => out.push({ field, message });
  const name = e.name ?? '';
  if (name === '') {
    add('name', 'Name the class: it becomes the StorageClass name.');
  } else if (name.length > 63) {
    add('name', 'At most 63 characters.');
  } else if (!DNS_LABEL.test(name)) {
    add(
      'name',
      `"${name}" is not a DNS-1123 label: lowercase letters, digits and "-", starting and ending with a letter or digit.`
    );
  } else if (RESERVED_CLASS_NAMES.includes(name)) {
    add('name', "topolvm-provisioner, ceph-rbd and ceph-cephfs are k4all's other classes.");
  } else if (ctx.others.some(o => o.name === name)) {
    add('name', `Another entry is named ${name}.`);
  }

  const server = e.server ?? '';
  if (server === '') {
    add('server', 'The server is missing: an IP address or a name the nodes resolve.');
  } else if (/\s/.test(server)) {
    add('server', 'No spaces: one IP address or name the nodes resolve.');
  } else if (server.length > 253) {
    add('server', 'At most 253 characters.');
  }
  const share = e.share ?? '';
  if (!share.startsWith('/')) {
    add('share', 'The export path on the server starts with /.');
  } else if (share.length > 1024) {
    add('share', 'At most 1024 characters.');
  }
  if (ctx.original && (ctx.original.server !== e.server || ctx.original.share !== e.share)) {
    add('server', 'server and share cannot change: add a new entry.');
  }

  if (e.nfsVersion !== undefined && !NFS_VERSIONS.includes(e.nfsVersion as NFSVersion)) {
    add('nfsVersion', `NFS version ${e.nfsVersion}: 4.1, 4.2 or 4.0.`);
  }
  const options = e.mountOptions ?? [];
  if (options.length > MAX_MOUNT_OPTIONS) {
    add('mountOptions', `At most ${MAX_MOUNT_OPTIONS} mount options.`);
  }
  for (const o of options) {
    const problem = mountOptionProblem(o);
    if (problem) {
      add('mountOptions', problem);
    }
  }
  const sub = subDirProblem(e.subDir);
  if (sub) {
    add('subDir', sub);
  }
  if (e.reclaimPolicy !== undefined && !RECLAIM_POLICIES.includes(e.reclaimPolicy)) {
    add('reclaimPolicy', `Reclaim policy ${e.reclaimPolicy}: Delete or Retain.`);
  }
  if (e.onDelete !== undefined && !ON_DELETE.includes(e.onDelete)) {
    add('onDelete', `On delete ${e.onDelete}: delete, retain or archive.`);
  }
  if (e.mountPermissions !== undefined && !OCTAL_MODE.test(e.mountPermissions)) {
    add(
      'mountPermissions',
      'An octal mode of 1 to 4 digits from 0 to 7, such as 0 (as the server makes it), 0777 or 2775.'
    );
  }
  if (e.cloneStrategy !== undefined && !CLONE_STRATEGIES.includes(e.cloneStrategy)) {
    add('cloneStrategy', `Clone strategy ${e.cloneStrategy}: copy or csi-clone.`);
  }
  const otherVMDefault = ctx.others.find(o => o.defaultForVMs === true);
  if (e.defaultForVMs === true && otherVMDefault) {
    add(
      'defaultForVMs',
      `At most one class can be the default for VMs: ${otherVMDefault.name} is already.`
    );
  }
  return out;
}

/** The default StorageClass of the spec as written; "" when absent. */
export function defaultClassOf(spec: ClusterConfigSpec): string {
  return spec.storage?.defaultClass ?? '';
}

/** The class the spec makes the default: TopoLVM when absent or empty. */
export function effectiveDefaultClass(spec: ClusterConfigSpec): string {
  return defaultClassOf(spec) || TOPOLVM_CLASS;
}

/**
 * Settings issues of NFS and the default class, for the page and the
 * review: the entry rules (an entry made with kubectl too), and what the
 * CRD's rule on defaultClass refuses.
 */
export function nfsIssues(draft: ClusterConfigSpec, base: ClusterConfigSpec): Issue[] {
  const issues: Issue[] = [];
  const seen = new Set<string>();
  const add = (field: string, severity: Issue['severity'], message: string) => {
    if (!seen.has(message)) {
      seen.add(message);
      issues.push({ field, severity, message });
    }
  };
  const entries = nfsClasses(draft);
  const saved = nfsClasses(base);
  if (entries.length > MAX_NFS_CLASSES) {
    add('nfsClasses', 'error', `At most ${MAX_NFS_CLASSES} NFS servers.`);
  }
  entries.forEach((e, i) => {
    const others = entries.filter((_, j) => j !== i);
    const original = saved.find(s => s.name === e.name);
    for (const p of entryProblems(e, { others, original })) {
      // One message for the two entries that are both the default for VMs.
      const message =
        p.field === 'defaultForVMs'
          ? 'At most one class can be the default for VMs.'
          : `${e.name || `Entry ${i + 1}`}: ${p.message}`;
      add('nfsClasses', 'error', message);
    }
  });

  const target = defaultClassOf(draft);
  if (target && target !== TOPOLVM_CLASS && target !== CEPH_RBD_CLASS) {
    if (!entries.some(e => e.name === target)) {
      add(
        'storageDefaultClass',
        'error',
        saved.some(e => e.name === target)
          ? `${target} is the default StorageClass: pick another default first, then remove it.`
          : `The default StorageClass is topolvm-provisioner, ceph-rbd or an NFS server of the list: ${target} is none of them.`
      );
    } else if (draft.features?.nfs?.enabled !== true) {
      add(
        'storageDefaultClass',
        'warning',
        `NFS storage is off, so the class ${target} is not made: the default stays where it is until it exists.`
      );
    }
  }
  if (target === CEPH_RBD_CLASS && draft.features?.rook?.enabled !== true) {
    add(
      'storageDefaultClass',
      'warning',
      'Rook/Ceph is off, so ceph-rbd may not exist: the default stays where it is until it does.'
    );
  }
  return issues;
}

// ------------------------------------------------------------ the probe

/** The start of the message of a probe that runs (owners empty, at = its start). */
export const PROBE_RUNNING = 'probe running: ';

/** The probe results in words (k4all#128). */
export const PROBE_TEXT = {
  unreachable:
    'The server does not answer on port 2049 (NFS). Check the address, the firewall, and that NFSv4 is on.',
  numeric: 'Owners are numeric.',
  names:
    'The server sends user names instead of numeric owners: files read as nobody and chown fails. ' +
    "Set the server's NFSv4 ownership to numeric IDs (knfsd does this by default).",
  squashed:
    'Root is squashed: apps running as root cannot change owners, and files they create belong to ' +
    "nobody. Turn root squash off for the cluster's nodes on the server.",
  broken: 'The check failed:',
  labeled:
    'The server exports SELinux labels: volumes shared by several pods break: each new pod ' +
    'relabels the volume and the others lose access. Use NFS 4.1.',
  notRetried: 'k4all does not try again until the entry changes: fix the server, then Probe now.',
} as const;

export type ProbeState =
  | 'none'
  | 'asked'
  | 'running'
  | 'unreachable'
  | 'numeric'
  | 'names'
  | 'squashed'
  | 'broken'
  | 'unknown';

export interface ProbeLine {
  severity: 'success' | 'info' | 'warning' | 'error';
  text: string;
  /** Link docs/nfs.md after the text. */
  docs?: boolean;
}

export interface ProbeView {
  state: ProbeState;
  tone: Tone;
  /** The short label of the pill. */
  label: string;
  busy: boolean;
  lines: ProbeLine[];
  /** The operator's own message, when the lines do not carry it already. */
  detail?: string;
  /** When the probe ended, or started while it runs. */
  at?: string;
}

const TONE_RANK: Tone[] = ['neutral', 'success', 'info', 'warning', 'error'];
const worse = (a: Tone, b: Tone) => (TONE_RANK.indexOf(b) > TONE_RANK.indexOf(a) ? b : a);

/** "Waiting for the probe's volume." from "probe running: waiting for the probe's volume". */
function runningWords(message: string): string {
  const words = message.slice(PROBE_RUNNING.length).trim();
  return words ? `${words.charAt(0).toUpperCase()}${words.slice(1)}.` : 'The probe runs.';
}

/**
 * The probe of a class in words. asked: a probe was asked for (the
 * nfs-probe annotation names the entry, or Probe now was clicked here and
 * probe.at has not changed since).
 */
export function probeView(probe: NFSProbeStatus | undefined, asked = false): ProbeView {
  // The operator joins its result and its notes with "; ": a numeric result
  // with a note starts with one.
  const message = (probe?.message ?? '').replace(/^;\s*/, '');
  const running = !!probe && !probe.owners && message.startsWith(PROBE_RUNNING);
  if (running) {
    return {
      state: 'running',
      tone: 'info',
      label: 'Probing',
      busy: true,
      lines: [{ severity: 'info', text: runningWords(message) }],
      at: probe?.at,
    };
  }
  if (asked) {
    return {
      state: 'asked',
      tone: 'info',
      label: 'Probing',
      busy: true,
      lines: [
        { severity: 'info', text: 'Probe asked: k4all-operator starts it at its next pass.' },
      ],
      at: probe?.at,
    };
  }
  if (!probe) {
    return {
      state: 'none',
      tone: 'neutral',
      label: 'Not probed yet',
      busy: false,
      lines: [
        {
          severity: 'info',
          text: 'k4all probes the server through the class once the StorageClass exists.',
        },
      ],
    };
  }
  const at = probe.at;
  if (probe.reachable !== true) {
    return {
      state: 'unreachable',
      tone: 'error',
      label: 'Unreachable',
      busy: false,
      lines: [
        { severity: 'error', text: PROBE_TEXT.unreachable },
        { severity: 'info', text: PROBE_TEXT.notRetried },
      ],
      detail: message || undefined,
      at,
    };
  }
  let view: ProbeView;
  switch (probe.owners) {
    case 'numeric':
      view = {
        state: 'numeric',
        tone: 'success',
        label: 'Numeric owners',
        busy: false,
        lines: [{ severity: 'success', text: PROBE_TEXT.numeric }],
        detail: message || undefined,
        at,
      };
      break;
    case 'names':
      view = {
        state: 'names',
        tone: 'warning',
        label: 'User names',
        busy: false,
        lines: [{ severity: 'warning', text: PROBE_TEXT.names, docs: true }],
        detail: message || undefined,
        at,
      };
      break;
    case 'squashed':
      view = {
        state: 'squashed',
        tone: 'warning',
        label: 'Root squashed',
        busy: false,
        lines: [{ severity: 'warning', text: PROBE_TEXT.squashed }],
        detail: message || undefined,
        at,
      };
      break;
    case 'broken':
      view = {
        state: 'broken',
        tone: 'error',
        label: 'Check failed',
        busy: false,
        lines: [
          {
            severity: 'error',
            text: `${PROBE_TEXT.broken} ${message || 'the probe gave no reason.'}`,
          },
        ],
        at,
      };
      break;
    default:
      view = {
        state: 'unknown',
        tone: 'neutral',
        label: 'No result',
        busy: false,
        lines: [{ severity: 'info', text: message || 'The probe gave no result.' }],
        at,
      };
  }
  if (probe.labeledNFS) {
    view.lines.push({ severity: 'warning', text: PROBE_TEXT.labeled });
    view.tone = worse(view.tone, 'warning');
    view.label = `${view.label}, SELinux labels`;
  }
  return view;
}

/** The entries the ClusterConfig's nfs-probe annotation asks to probe. */
export function probeAsked(cc: Pick<ClusterConfigObject, 'metadata'> | null | undefined): string[] {
  const value = cc?.metadata.annotations?.[NFS_PROBE_ANNOTATION] ?? '';
  return value
    .split(',')
    .map(s => s.trim())
    .filter(s => s !== '');
}

/** The annotation's value once entry is asked for too: the names, each once, comma-separated. */
export function withProbe(value: string | undefined, entry: string): string {
  const names = (value ?? '')
    .split(',')
    .map(s => s.trim())
    .filter(s => s !== '');
  if (!names.includes(entry)) {
    names.push(entry);
  }
  return names.join(',');
}

// ------------------------------------------------- the operator's messages

const SKIPPED =
  /(StorageClass|Secret) (\S+) exists and k4all did not make it: entry (\S+) is skipped \(([^)]*)\)/;

/**
 * The entries csi-driver-nfs's hook skips, from its "installed but hook
 * failed: " message: a StorageClass or Secret of the entry's name that
 * k4all did not make is never taken over. Entry name to the sentence.
 */
export function skippedEntries(status: ComponentStatus | undefined): Record<string, string> {
  const message = status?.message ?? '';
  if (!message.startsWith(HOOK_FAILED)) {
    return {};
  }
  const out: Record<string, string> = {};
  const re = new RegExp(SKIPPED.source, 'g');
  for (let m = re.exec(message); m !== null; m = re.exec(message)) {
    out[
      m[3]
    ] = `${m[1]} ${m[2]} exists and k4all did not make it: entry ${m[3]} is skipped (${m[4]}).`;
  }
  return out;
}

/** The start of topolvm's wait while defaultClass names a class that does not exist yet. */
export const DEFAULT_CLASS_WAITING = 'the default StorageClass stays as it is until StorageClass ';

/** topolvm's "waiting: the default StorageClass stays as it is until …", after the prefix. */
export function defaultClassWait(rm: ReleaseManifestObject | null | undefined): string | undefined {
  const notice = componentNotice(rm?.status?.components?.topolvm);
  return notice?.kind === 'waiting' && notice.text.startsWith(DEFAULT_CLASS_WAITING)
    ? notice.text
    : undefined;
}

// --------------------------------------------------------- the classes

/** A StorageClass (or Secret) k4all made for an NFS entry: the label and the entry's annotation. */
export function isK4allNfsClass(
  sc: Pick<StorageClassLike, 'metadata'>,
  entry: string = sc.metadata.name
): boolean {
  return (
    sc.metadata.labels?.[COMPONENT_LABEL] === NFS_COMPONENT &&
    sc.metadata.annotations?.[NFS_CLASS_ANNOTATION] === entry
  );
}

/** One of k4all's StorageClasses: TopoLVM's, Rook's, or an NFS entry's. */
export function isK4allClass(sc: StorageClassLike): boolean {
  return RESERVED_CLASS_NAMES.includes(sc.metadata.name) || isK4allNfsClass(sc);
}

/** StorageClasses of nfs.csi.k8s.io that k4all did not make (a console's): left alone. */
export function foreignNfsClasses(classes: StorageClassLike[]): StorageClassLike[] {
  return classes
    .filter(sc => sc.provisioner === NFS_DRIVER && !isK4allNfsClass(sc))
    .sort((a, b) => a.metadata.name.localeCompare(b.metadata.name));
}

/** The StorageClasses annotated as the default, newest first (the one Kubernetes uses). */
export function liveDefaults(classes: StorageClassLike[]): StorageClassLike[] {
  return classes
    .filter(sc => sc.metadata.annotations?.[DEFAULT_CLASS_ANNOTATION] === 'true')
    .sort(
      (a, b) =>
        (b.metadata.creationTimestamp ?? '').localeCompare(a.metadata.creationTimestamp ?? '') ||
        a.metadata.name.localeCompare(b.metadata.name)
    );
}

export interface DefaultOption {
  /** "" is TopoLVM, k4all's default (the field absent). */
  value: string;
  label: string;
}

export const TOPOLVM_DEFAULT_LABEL = "TopoLVM (k4all's default)";

/** The value the picker shows: "" for TopoLVM, written or not. */
export function pickerValue(spec: ClusterConfigSpec): string {
  const v = defaultClassOf(spec);
  return v === TOPOLVM_CLASS ? '' : v;
}

/**
 * The picker's choices: TopoLVM, each NFS entry, ceph-rbd with Rook on,
 * and the current value when it is none of these (so it is shown as it is).
 */
export function defaultClassOptions(draft: ClusterConfigSpec): DefaultOption[] {
  const options: DefaultOption[] = [{ value: '', label: TOPOLVM_DEFAULT_LABEL }];
  for (const e of nfsClasses(draft)) {
    if (e.name) {
      options.push({ value: e.name, label: `${e.name} (NFS, ${exportOf(e)})` });
    }
  }
  const current = pickerValue(draft);
  if (draft.features?.rook?.enabled === true || current === CEPH_RBD_CLASS) {
    options.push({ value: CEPH_RBD_CLASS, label: 'ceph-rbd (Rook/Ceph)' });
  }
  if (current && !options.some(o => o.value === current)) {
    options.push({ value: current, label: `${current} (not a class of the list)` });
  }
  return options;
}

/**
 * Sets the default class: "" goes back to TopoLVM, as the field absent
 * (an explicit topolvm-provisioner already saved is kept as it is).
 */
export function setDefaultClass(draft: Draft, base: Draft, value: string): Draft {
  if (value === '' || value === TOPOLVM_CLASS) {
    const saved = defaultClassOf(base);
    return setPruned(draft, DEFAULT_CLASS_PATH, saved === TOPOLVM_CLASS ? saved : undefined);
  }
  return setPruned(draft, DEFAULT_CLASS_PATH, value);
}

// ------------------------------------------------------------ the rows

export interface NfsRow {
  name: string;
  /** The entry in the draft; absent for a removed one. */
  entry?: NFSClass;
  /** The saved entry. */
  saved?: NFSClass;
  status?: NFSClassStatus;
  /**
   * entry: in the draft; removing: saved, gone from the draft; leftover:
   * removed earlier, its volumes still there (status inSpec false).
   */
  kind: 'entry' | 'removing' | 'leftover';
  /** In the draft, not saved yet. */
  isNew: boolean;
  /** Saved and changed in the draft. */
  changed: boolean;
}

/** The table's rows: the draft's entries, the saved ones it removes, then the leftovers. */
export function nfsRows(
  draft: ClusterConfigSpec,
  base: ClusterConfigSpec,
  statuses: NFSClassStatus[]
): NfsRow[] {
  const entries = nfsClasses(draft);
  const saved = nfsClasses(base);
  const statusOf = (name: string) => statuses.find(s => s.name === name);
  const rows: NfsRow[] = entries.map(e => {
    const s = saved.find(x => x.name === e.name);
    return {
      name: e.name,
      entry: e,
      saved: s,
      status: statusOf(e.name),
      kind: 'entry',
      isNew: !s,
      changed: !!s && !jsonEqual(s, e),
    };
  });
  for (const s of saved) {
    if (!entries.some(e => e.name === s.name)) {
      rows.push({
        name: s.name,
        saved: s,
        status: statusOf(s.name),
        kind: 'removing',
        isNew: false,
        changed: true,
      });
    }
  }
  for (const st of statuses) {
    if (st.inSpec === false && !rows.some(r => r.name === st.name)) {
      rows.push({ name: st.name, status: st, kind: 'leftover', isNew: false, changed: false });
    }
  }
  return rows;
}

/** "3 volumes, 1 with older mount options". */
export function volumesText(status: NFSClassStatus | undefined): string {
  const n = status?.persistentVolumes ?? 0;
  const other = status?.persistentVolumesOtherOptions ?? 0;
  const base = `${n} volume${n === 1 ? '' : 's'}`;
  return other > 0 ? `${base}, ${other} with older mount options` : base;
}

export interface RemovalCheck {
  /** Why the entry cannot be removed now. */
  blocked?: string;
  /** What to confirm first (its volumes). */
  confirm?: string;
}

/** Removing an entry: refused while it is the default class, confirmed while it has volumes. */
export function removalCheck(
  entry: NFSClass,
  status: NFSClassStatus | undefined,
  draft: ClusterConfigSpec
): RemovalCheck {
  if (defaultClassOf(draft) === entry.name) {
    return { blocked: `${entry.name} is the default StorageClass: pick another default first.` };
  }
  const n = status?.persistentVolumes ?? 0;
  if (n === 0) {
    return {};
  }
  return {
    confirm:
      `${n} volume${n === 1 ? ' uses' : 's use'} ${entry.name}. ${
        n === 1 ? 'It keeps' : 'They keep'
      } working: ${n === 1 ? 'its' : 'their'} pods keep mounting ${exportOf(entry)}, and ` +
      `k4all keeps csi-driver-nfs installed while ${n === 1 ? 'it exists' : 'they exist'}. New ` +
      `volumes can no longer use ${entry.name}: k4all deletes the StorageClass and its Secret ` +
      `${NFS_NAMESPACE}/${secretName(entry.name)}. The table keeps a row for it while its ` +
      'volumes exist.',
  };
}

// -------------------------------------------------- the dialogs' notes

export const NOTES = {
  version:
    'Against a server that exports SELinux labels, volumes shared by several pods break; 4.1 is the safe choice.',
  serverShare: 'To use another server or export, add a new entry.',
  recreate: 'Changing this recreates the StorageClass; existing volumes keep their settings.',
  newVolumes: 'New volumes only; existing volumes keep their options.',
} as const;

/** Fields whose change recreates the StorageClass (its parameters and reclaimPolicy). */
export const RECREATE_FIELDS: NfsField[] = [
  'subDir',
  'reclaimPolicy',
  'onDelete',
  'mountPermissions',
];
/** Fields whose change applies to new volumes only (the mount options). */
export const NEW_VOLUME_FIELDS: NfsField[] = ['nfsVersion', 'mountOptions'];

// ----------------------------------------------------------- the review

const FIELD_LABEL: Record<NfsField, string> = {
  name: 'name',
  server: 'server',
  share: 'share',
  nfsVersion: 'NFS version',
  mountOptions: 'mount options',
  subDir: 'subDir',
  reclaimPolicy: 'reclaim policy',
  onDelete: 'on delete',
  mountPermissions: 'mount permissions',
  defaultForVMs: 'default for VMs',
  cloneStrategy: 'clone strategy',
};

function formatField(form: NfsForm, field: NfsField): string {
  switch (field) {
    case 'mountOptions':
      return parseMountOptions(form.mountOptions).join(' ') || 'none';
    case 'subDir':
      return form.subDir || 'one folder per volume (the driver’s)';
    case 'defaultForVMs':
      return form.defaultForVMs ? 'yes' : 'no';
    case 'cloneStrategy':
      return form.cloneStrategy || "CDI's choice";
    default:
      return String(form[field]);
  }
}

/** The review's items for spec.features.nfs.classes: one per entry added, removed or changed. */
export function nfsClassChanges(
  base: ClusterConfigSpec,
  draft: ClusterConfigSpec,
  statuses: NFSClassStatus[] = []
): ChangeItem[] {
  const before = nfsClasses(base);
  const after = nfsClasses(draft);
  const on = draft.features?.nfs?.enabled === true;
  const items: ChangeItem[] = [];
  for (const e of after) {
    const old = before.find(b => b.name === e.name);
    const key = `features.nfs.classes.${e.name}`;
    if (!old) {
      items.push({
        key,
        label: `NFS server ${e.name}`,
        from: 'none',
        to: exportOf(e),
        severity: 'info',
        consequence:
          `k4all-operator creates the StorageClass ${e.name} (${NFS_DRIVER}, NFS ` +
          `${e.nfsVersion || NFS_DEFAULTS.nfsVersion}) and its Secret ${NFS_NAMESPACE}/` +
          `${secretName(e.name)}, then probes the server through the class` +
          (on ? '.' : ', once NFS storage is on.'),
      });
      continue;
    }
    if (jsonEqual(old, e)) {
      continue;
    }
    const a = formOf(old);
    const b = formOf(e);
    const fields = FORM_FIELDS.filter(f => !jsonEqual(fieldValue(a, f), fieldValue(b, f)));
    if (fields.length === 0) {
      continue; // an absent field written as its default: the same class
    }
    const effects: string[] = [];
    if (fields.some(f => RECREATE_FIELDS.includes(f))) {
      effects.push(
        `k4all-operator recreates the StorageClass ${e.name}, keeping its CDI StorageProfile; ` +
          'existing volumes keep their settings.'
      );
    }
    if (fields.some(f => NEW_VOLUME_FIELDS.includes(f))) {
      effects.push(
        'New volumes get the new mount options; existing volumes keep theirs (the table counts ' +
          'them as "with older mount options").'
      );
    }
    if (fields.includes('defaultForVMs')) {
      effects.push(
        b.defaultForVMs
          ? `${e.name} becomes the default class of VM disks (storageclass.kubevirt.io/is-default-virt-class).`
          : `${e.name} is no longer the default class of VM disks.`
      );
    }
    if (fields.includes('cloneStrategy')) {
      effects.push(`CDI clones volumes of ${e.name} with ${formatField(b, 'cloneStrategy')}.`);
    }
    if (fields.some(f => f !== 'defaultForVMs' && f !== 'cloneStrategy')) {
      effects.push('The probe runs again.');
    }
    items.push({
      key,
      label: `NFS server ${e.name}`,
      from: fields.map(f => `${FIELD_LABEL[f]} ${formatField(a, f)}`).join(', '),
      to: fields.map(f => `${FIELD_LABEL[f]} ${formatField(b, f)}`).join(', '),
      severity: fields.some(f => RECREATE_FIELDS.includes(f)) ? 'warning' : 'info',
      consequence: effects.join(' '),
    });
  }
  for (const old of before) {
    if (after.some(e => e.name === old.name)) {
      continue;
    }
    const n = statuses.find(s => s.name === old.name)?.persistentVolumes ?? 0;
    items.push({
      key: `features.nfs.classes.${old.name}`,
      label: `NFS server ${old.name}`,
      from: exportOf(old),
      to: 'removed',
      severity: 'warning',
      consequence:
        `k4all-operator deletes the StorageClass ${old.name} and its Secret: new volumes can no ` +
        'longer use it.' +
        (n > 0
          ? ` Its ${n} volume${
              n === 1 ? ' keeps' : 's keep'
            } working, and the table keeps a row for it.`
          : ''),
    });
  }
  return items;
}

/** How the review shows spec.storage.defaultClass. */
export function formatDefaultClass(value: unknown): string {
  return value === undefined || value === '' ? TOPOLVM_DEFAULT_LABEL : String(value);
}

/** The value of a path of the spec, for the components that read it. */
export function nfsEnabled(spec: ClusterConfigSpec): boolean {
  return getIn(spec, NFS_ENABLED_PATH) === true;
}
