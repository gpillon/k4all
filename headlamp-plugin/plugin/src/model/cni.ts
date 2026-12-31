/*
 * The CNI of a running cluster, as k4all-operator v0.8.0 reports it: what
 * runs (status.activeCNI), a change it refuses (condition CNISwitch), and,
 * on an operator that has it, the cold switch (status.cniSwitch) with its
 * approval. And two refusals of the same form: features.ovsBridge.enabled
 * (condition MainBridge) and features.ovsCni.enabled (SecondaryNetworks).
 */

import { Capabilities } from './capabilities';
import { ChangeContext } from './changes';
import { setIn } from './objects';
import {
  ClusterConfigObject,
  ClusterConfigSpec,
  CNISwitchStatus,
  Condition,
  CONDITION_CNI_SWITCH,
  CONDITION_MAIN_BRIDGE,
  CONDITION_SECONDARY_NETWORKS,
  Finding,
  OVS_BRIDGE_INSTALLED_ANNOTATION,
  REASON_REFUSED,
  REASON_REMOVING,
} from './types';

/** The CNIs k4all installs. */
export const CNI_TYPES = ['calico', 'cilium'] as const;

function isCNI(value: string | undefined): value is (typeof CNI_TYPES)[number] {
  return (CNI_TYPES as readonly string[]).includes(value ?? '');
}

/**
 * status.activeCNI, when it is what runs. An operator before v0.8.0 copies
 * the spec there, so it says nothing about the cluster.
 */
export function activeCNI(
  cc: ClusterConfigObject | null | undefined,
  caps: Capabilities
): string | undefined {
  return caps.activeCNI ? cc?.status?.activeCNI || undefined : undefined;
}

/** The CNI whose options apply: the one that runs, else the spec's. */
export function effectiveCNI(
  cc: ClusterConfigObject | null | undefined,
  caps: Capabilities
): string | undefined {
  const active = activeCNI(cc, caps);
  return isCNI(active) ? active : cc?.spec?.networking?.cni?.type;
}

/** status.activeCNI in words. */
export function activeCNILabel(active: string): string {
  switch (active) {
    case 'none':
      return 'none yet';
    case 'mixed':
      return 'parts of calico and of cilium';
    default:
      return active;
  }
}

/** A condition of an older generation may be about another edit: it counts for nothing. */
function falseCondition(
  cc: ClusterConfigObject | null | undefined,
  type: string,
  reason = REASON_REFUSED
) {
  const generation = cc?.metadata.generation;
  return cc?.status?.conditions?.find(
    (c: Condition) =>
      c.type === type &&
      c.status === 'False' &&
      c.reason === reason &&
      (generation === undefined ||
        c.observedGeneration === undefined ||
        c.observedGeneration >= generation)
  );
}

export interface Refusal<T> {
  message: string;
  /** The value of the field that ends the refusal; absent when no value does. */
  putBack?: T;
}

/**
 * The change of the CNI that the operator refuses; null when there is none,
 * or when the type is what runs.
 */
export function cniRefusal(cc: ClusterConfigObject | null | undefined): Refusal<string> | null {
  const c = falseCondition(cc, CONDITION_CNI_SWITCH);
  if (!c) {
    return null;
  }
  const active = cc?.status?.activeCNI;
  const putBack = isCNI(active) ? active : undefined;
  if (putBack && cc?.spec?.networking?.cni?.type === putBack) {
    return null;
  }
  return { message: c.message || 'k4all-operator does not change the CNI.', putBack };
}

/**
 * The edit of features.ovsBridge.enabled that the operator refuses. The
 * field has two values, so the one that is refused gives the other.
 */
export function mainBridgeRefusal(
  cc: ClusterConfigObject | null | undefined
): Refusal<boolean> | null {
  const c = falseCondition(cc, CONDITION_MAIN_BRIDGE);
  if (!c) {
    return null;
  }
  return {
    message: c.message || 'features.ovsBridge.enabled only says what the install started with.',
    putBack: cc?.spec?.features?.ovsBridge?.enabled !== true,
  };
}

/**
 * The installation made the main bridge: the operator's note, or, with an
 * operator that writes none, the field.
 */
export function installedWithMainBridge(cc: ClusterConfigObject | null | undefined): boolean {
  const note = cc?.metadata.annotations?.[OVS_BRIDGE_INSTALLED_ANNOTATION];
  return note ? note === 'true' : cc?.spec?.features?.ovsBridge?.enabled === true;
}

/**
 * Turning features.ovsCni off, which the operator refuses: before v0.9.0 on
 * every running cluster, until the field is true again; from v0.9.0 while
 * something needs Multus.
 */
export function secondaryNetworksRefusal(
  cc: ClusterConfigObject | null | undefined
): Refusal<boolean> | null {
  const c = falseCondition(cc, CONDITION_SECONDARY_NETWORKS);
  if (!c || cc?.spec?.features?.ovsCni?.enabled === true) {
    return null;
  }
  return {
    message:
      c.message ||
      'Secondary networks cannot be turned off on a running cluster yet. Multus stays installed. ' +
        'Turn the switch back on.',
    putBack: true,
  };
}

/** What the operator says while it removes Multus: the nodes that are not done. */
export function secondaryNetworksRemoving(
  cc: ClusterConfigObject | null | undefined
): string | null {
  const c = falseCondition(cc, CONDITION_SECONDARY_NETWORKS, REASON_REMOVING);
  if (!c || cc?.spec?.features?.ovsCni?.enabled === true) {
    return null;
  }
  return c.message || 'Multus and OVS CNI are being removed.';
}

/**
 * Secondary networks as the cluster has them: on in the spec, or kept by the
 * operator, which refused to turn them off. status.features.ovsCniReady does
 * not tell: it stays true after an operator before v0.8.0 removed Multus.
 */
export function secondaryNetworksOn(cc: ClusterConfigObject | null | undefined): boolean {
  return (
    cc?.spec?.features?.ovsCni?.enabled === true || isRefusing(cc, CONDITION_SECONDARY_NETWORKS)
  );
}

/** The condition stands, of whatever generation: another edit does not carry the refused one out. */
function isRefusing(cc: ClusterConfigObject | null | undefined, type: string): boolean {
  return !!cc?.status?.conditions?.some(
    c => c.type === type && c.status === 'False' && c.reason === REASON_REFUSED
  );
}

/**
 * The spec as the cluster has it: with secondary networks on, the CNI that
 * runs and the main bridge of the installation where the operator refuses
 * their change. To show what runs; an edit starts from the spec itself.
 */
export function specAsRuns(cc: ClusterConfigObject | null | undefined): ClusterConfigSpec {
  let spec = cc?.spec ?? {};
  if (secondaryNetworksOn(cc)) {
    spec = setIn(spec, ['features', 'ovsCni', 'enabled'], true);
  }
  const active = cc?.status?.activeCNI;
  if (isRefusing(cc, CONDITION_CNI_SWITCH) && isCNI(active)) {
    spec = setIn(spec, ['networking', 'cni', 'type'], active);
  }
  const bridge = installedWithMainBridge(cc);
  return bridge === (spec.features?.ovsBridge?.enabled === true)
    ? spec
    : setIn(spec, ['features', 'ovsBridge', 'enabled'], bridge);
}

/** What the review says about these fields, from the cluster's state. */
export function cniChangeContext(
  cc: ClusterConfigObject | null | undefined,
  caps: Capabilities
): ChangeContext {
  return {
    activeCNI: activeCNI(cc, caps),
    cniSwitch: canAskForSwitch(cc?.status?.cniSwitch),
    mainBridgePutBack: mainBridgeRefusal(cc)?.putBack,
    ovsCniPutBack: secondaryNetworksRefusal(cc)?.putBack,
  };
}

// ---------------------------------------------------------------- The switch

export type SwitchStage = 'idle' | 'refused' | 'approval' | 'work' | 'done';

/**
 * An operator that has the switch always writes the view, with the phase
 * Idle while no switch is asked for. A phase this addon does not know counts
 * as in work: nothing is offered.
 */
export function switchStage(phase: string | undefined): SwitchStage {
  switch (phase) {
    case undefined:
    case '':
    case 'Idle':
      return 'idle';
    case 'Refused':
      return 'refused';
    case 'WaitingForApproval':
      return 'approval';
    case 'Done':
      return 'done';
    default:
      return 'work';
  }
}

export function switchPhaseLabel(s: CNISwitchStatus): string {
  switch (s.phase) {
    case 'Refused':
      return 'Refused';
    case 'WaitingForApproval':
      return 'Waits for your approval';
    case 'Preparing':
      return 'Preparing: nothing has stopped yet';
    case 'RemovingOld':
      return `Removing ${s.from ?? 'the old CNI'}`;
    case 'CleaningNodes':
      return 'Cleaning and rebooting the nodes';
    case 'InstallingNew':
      return `Installing ${s.to ?? 'the new CNI'}`;
    case 'Finishing':
      return 'Finishing';
    case 'Done':
      return 'Done';
    default:
      return s.phase || 'Unknown';
  }
}

/** The operator has the switch (its view is there) and none is in work. */
export function canAskForSwitch(s: CNISwitchStatus | undefined): boolean {
  return !!s && switchStage(s.phase) !== 'work';
}

/** Before anything is removed the type alone takes the switch back. */
export function canPutBack(s: CNISwitchStatus): boolean {
  return (
    isCNI(s.from) &&
    (s.phase === 'Refused' || s.phase === 'WaitingForApproval' || s.phase === 'Preparing')
  );
}

export function findingsOf(s: CNISwitchStatus, severity: string): Finding[] {
  return (s.findings ?? []).filter(f => f.severity === severity);
}

/** The kinds an approval has to name: every Disrupts of the report, once each. */
export function kindsToAccept(s: CNISwitchStatus): string[] {
  return [...new Set(findingsOf(s, 'Disrupts').map(f => f.kind))].sort();
}

export interface SwitchApproval {
  to: string;
  accept: string[];
}

/** The value of the annotation cni-switch-approved; null when it is not one. */
export function parseSwitchApproval(value: string | undefined): SwitchApproval | null {
  if (!value) {
    return null;
  }
  try {
    const v = JSON.parse(value);
    return typeof v?.to === 'string'
      ? { to: v.to, accept: Array.isArray(v.accept) ? v.accept.map(String) : [] }
      : null;
  } catch {
    return null;
  }
}

/** The approval covers the switch the report is about, and all it lists. */
export function approvalCovers(a: SwitchApproval | null, s: CNISwitchStatus): boolean {
  return !!a && a.to === s.to && kindsToAccept(s).every(k => a.accept.includes(k));
}

/**
 * Why this approval cannot be written on cc, or null: the switch it was
 * given for must still be the one asked for, and its report must list
 * nothing the admin has not accepted.
 */
export function approvalProblem(cc: ClusterConfigObject, a: SwitchApproval): string | null {
  const s = cc.status?.cniSwitch;
  if (!s || s.to !== a.to || cc.spec?.networking?.cni?.type !== a.to) {
    return `The cluster no longer asks for a switch to ${a.to}.`;
  }
  if (s.phase !== 'WaitingForApproval') {
    return 'The switch no longer waits for an approval.';
  }
  if (findingsOf(s, 'Blocks').length > 0 || !approvalCovers(a, s)) {
    return 'The report changed. Read it again before you approve.';
  }
  return null;
}

/** How long the switch took, in whole minutes; undefined without both times. */
export function switchMinutes(s: CNISwitchStatus): number | undefined {
  const ms = Date.parse(s.finishedAt ?? '') - Date.parse(s.startedAt ?? '');
  return Number.isNaN(ms) || ms < 0 ? undefined : Math.max(1, Math.round(ms / 60000));
}
