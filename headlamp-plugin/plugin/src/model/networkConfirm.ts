/*
 * Confirm or undo: the confirm-timeout annotation and its values, the
 * patch that sends a change with it, Keep the change, and Undo now.
 */

import {
  CILIUM_DEVICE_ADDED_ANNOTATION,
  CILIUM_DEVICE_ADDED_VALUE,
  CONFIRM_TIMEOUT_ANNOTATION,
  CONFIRMED_GENERATION_ANNOTATION,
  LAST_CONFIRMED_SPEC_ANNOTATION,
} from './networkTypes';
import {
  Annotatable,
  annotationMergePatch,
  annotationOps,
  diffToOps,
  JsonPatchOp,
  precondition,
} from './patch';

// ---------------------------------------------------------- confirm, undo

/**
 * The confirm timeouts the page writes: Go durations inside the operator's
 * bounds (30s to 30m, network_confirm.go). Nothing else is ever written:
 * the operator fails a change whose timeout is no duration.
 */
export const CONFIRM_TIMEOUTS = [
  { value: '1m', label: '1 min' },
  { value: '2m', label: '2 min' },
  { value: '5m', label: '5 min' },
  { value: '10m', label: '10 min' },
] as const;
export type ConfirmTimeout = (typeof CONFIRM_TIMEOUTS)[number]['value'];
export const DEFAULT_CONFIRM_TIMEOUT: ConfirmTimeout = '2m';

export function isConfirmTimeout(value: string): value is ConfirmTimeout {
  return CONFIRM_TIMEOUTS.some(t => t.value === value);
}

type Stored = Annotatable & {
  metadata: { generation?: number; resourceVersion?: string; uid?: string };
  spec?: unknown;
};

/**
 * The operations that set (or, with null, remove) the confirm timeout on an
 * object, that key only (annotationOps): obj is the object as just read.
 */
export function timeoutOps(obj: Annotatable, timeout: string | null): JsonPatchOp[] {
  return annotationOps(obj, { [CONFIRM_TIMEOUT_ANNOTATION]: timeout });
}

/**
 * The JSON Patch of a spec change, with the confirm timeout written in the
 * same request (null: no timeout, the change is confirmed at once). Empty
 * when the spec does not change. The spec change and its generation test
 * come from base, the object the user edited; the annotation from current,
 * the object as read just before sending (by default base), so that the
 * annotations written since (the operator's last-confirmed-spec) are kept.
 */
export function buildNetworkPatch(
  base: Stored,
  desiredSpec: unknown,
  timeout: string | null,
  current: Stored = base
): JsonPatchOp[] {
  const changes =
    base.spec === undefined
      ? [{ op: 'add' as const, path: '/spec', value: desiredSpec }]
      : diffToOps(base.spec, desiredSpec, ['spec']);
  if (changes.length === 0) {
    return [];
  }
  return [precondition(base), ...changes, ...timeoutOps(current, timeout)];
}

/** The object a create sends. */
export function newNetworkObject<S>(
  apiVersion: string,
  kind: string,
  name: string,
  spec: S,
  timeout: string | null
): { apiVersion: string; kind: string; metadata: Record<string, unknown>; spec: S } {
  return {
    apiVersion,
    kind,
    metadata: {
      name,
      ...(timeout ? { annotations: { [CONFIRM_TIMEOUT_ANNOTATION]: timeout } } : {}),
    },
    spec,
  };
}

/**
 * "Keep the change": the generation is confirmed, in a merge patch on that
 * one annotation. The operator then drops the timeout itself
 * (network_confirm.go). The timeout is not removed here: without one the
 * operator confirms whatever generation is current, which may be a newer
 * change than the one the user kept.
 */
export function confirmPatch(generation: number): Record<string, unknown> {
  return annotationMergePatch(CONFIRMED_GENERATION_ANNOTATION, String(generation));
}

/**
 * "I added it to Cilium's devices": the admin's word on a bridge that
 * waits for a Cilium k4all does not manage, in a merge patch on that one
 * annotation, like Keep the change.
 */
export function ciliumDevicePatch(): Record<string, unknown> {
  return annotationMergePatch(CILIUM_DEVICE_ADDED_ANNOTATION, CILIUM_DEVICE_ADDED_VALUE);
}

export type UndoPlan =
  | { kind: 'delete'; preconditions: { uid?: string; resourceVersion?: string } }
  | { kind: 'patch'; ops: JsonPatchOp[] }
  | { kind: 'none'; reason: string };

/**
 * "Undo now": what the operator does at the deadline, done at once. obj is
 * the object as just read: whether it goes back or goes away is decided on
 * it, never on an older copy. The last confirmed spec (the operator keeps it
 * in an annotation) is written back without a timeout, which the operator
 * takes as confirmed; an object that was never confirmed is deleted, on
 * condition that it is still the object read (a confirmation recorded
 * since makes the delete fail instead). Without a timeout there is nothing
 * to undo: the change was kept or undone already.
 */
export function undoPlan(obj: Stored): UndoPlan {
  const annotations = obj.metadata.annotations ?? {};
  if (!(CONFIRM_TIMEOUT_ANNOTATION in annotations)) {
    return { kind: 'none', reason: 'The change was kept or undone already.' };
  }
  const last = annotations[LAST_CONFIRMED_SPEC_ANNOTATION];
  if (!last) {
    return {
      kind: 'delete',
      preconditions: { uid: obj.metadata.uid, resourceVersion: obj.metadata.resourceVersion },
    };
  }
  let spec: unknown;
  try {
    spec = JSON.parse(last);
  } catch {
    return { kind: 'none', reason: 'The last confirmed settings cannot be read.' };
  }
  if (spec === null || typeof spec !== 'object') {
    return { kind: 'none', reason: 'The last confirmed settings cannot be read.' };
  }
  const changes = obj.spec === undefined ? [] : diffToOps(obj.spec, spec, ['spec']);
  const ops = [...changes, ...timeoutOps(obj, null)];
  if (ops.length === 0) {
    return { kind: 'none', reason: 'The settings are the last confirmed ones already.' };
  }
  return { kind: 'patch', ops: [precondition(obj), ...ops] };
}
