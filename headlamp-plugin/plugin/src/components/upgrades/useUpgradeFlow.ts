/*
 * Writes to the ClusterUpgrade "k4all", with the same machinery as the
 * settings: a JSON Patch guarded by metadata.generation, fieldManager
 * k4all-headlamp, strict field validation.
 *
 *   start / settings:  dry run --> review --apply--> saved
 *                                     |
 *                                     +-- conflict: re-read, rebuild the patch from the
 *                                         same intent, dry run again, review again
 *   pause / resume / stop: applied at once; a conflict is retried once on the newer object
 *   retry: the retry annotation (merge patch on that key)
 *   check again, put back now: the check-readiness and restore annotations (operator v0.7.0)
 *   apply fix / accept: one approval appended to spec.approvals, at once (operator v0.7.0)
 *   another fix instead of a failed one: its approvals withdrawn, the new one appended
 *
 * The patch is rebuilt from the user's intent ("target v2.7.0") instead of
 * rebasing a draft: the intent is what the user confirmed, and the review
 * shows again when the object changed underneath it.
 */

import { useSnackbar } from 'notistack';
import React from 'react';
import {
  addClusterUpgradeApproval,
  checkClusterUpgradeReadiness,
  getClusterUpgrade,
  patchClusterUpgrade,
  replaceClusterUpgradeApproval,
  restoreRemediation,
  retryClusterUpgrade,
  retryRemediation,
} from '../../api/k4allApi';
import { ChangeItem } from '../../model/changes';
import { ClassifiedError, classifyError } from '../../model/errors';
import { JsonPatchOp } from '../../model/patch';
import { Answer, FixRef, refText, remediationTitle, toApproval } from '../../model/readiness';
import {
  CHECK_READINESS_ANNOTATION,
  ClusterUpgradeObject,
  ClusterUpgradeSpec,
  RemediationApproval,
} from '../../model/types';
import {
  activeClusterPatch,
  describeUpgradeChanges,
  desiredSpec,
  intentOps,
  releasePlan,
  UpgradeIntent,
} from '../../model/upgrades';

export type ReviewIntent = Extract<UpgradeIntent, { kind: 'start' | 'settings' }>;
export type ActionIntent = Extract<UpgradeIntent, { kind: 'pause' | 'resume' | 'stop' }>;

export interface UpgradeReviewData {
  intent: ReviewIntent;
  base: ClusterUpgradeObject;
  desired: ClusterUpgradeSpec;
  ops: JsonPatchOp[];
  /** The object the API server would store (dry run). */
  result: ClusterUpgradeObject;
  items: ChangeItem[];
  /** The ClusterUpgrade changed after the user chose; the review was rebuilt on the newer one. */
  changedMeanwhile?: boolean;
}

export type UpgradeFlowPhase =
  | { kind: 'idle' }
  | { kind: 'dryRun'; intent: ReviewIntent }
  | { kind: 'review'; data: UpgradeReviewData }
  | { kind: 'applying'; data: UpgradeReviewData }
  | { kind: 'error'; intent: ReviewIntent; error: ClassifiedError; retry: () => void };

export interface UpgradeFlow {
  phase: UpgradeFlowPhase;
  /** Dry-runs a start or settings change and opens the review. */
  review: (intent: ReviewIntent) => void;
  apply: () => void;
  close: () => void;
  /** Pause, resume or stop. Resolves true when written. */
  act: (intent: ActionIntent) => Promise<boolean>;
  /** Sets the retry annotation; done is the message once written. Resolves true when written. */
  retry: (done?: string) => Promise<boolean>;
  /**
   * Retries one failed fix: its record id in the retry-remediation
   * annotation (operator v0.7.1, gpillon/k4all-operator#100).
   */
  retryRemediation: (id: string) => Promise<boolean>;
  /** Asks for a new readiness check (check-readiness annotation). */
  checkReadiness: () => Promise<boolean>;
  /** A check was asked for and the report has not changed since (or the annotation is still there). */
  checking: boolean;
  /** Adds one answer for spec.targetRelease to spec.approvals. */
  approve: (answer: Answer) => Promise<boolean>;
  /**
   * Another fix instead of one that failed on node: withdraws the failed
   * fix's approvals for spec.targetRelease and adds this one.
   */
  approveInstead: (failed: FixRef, node: string, answer: Answer) => Promise<boolean>;
  /** Puts a remediation record back now (restore annotation). */
  restore: (id: string) => Promise<boolean>;
  /** The action in flight, to disable its button. */
  busy: ActionIntent['kind'] | 'retry' | 'check' | 'approve' | 'restore' | null;
}

/** How many times a conflict is rebuilt on a newer object before giving up. */
const MAX_CONFLICT_REBUILDS = 2;

const ACTION_DONE: Record<ActionIntent['kind'], string> = {
  pause: 'Upgrade paused: no new node starts its hop.',
  resume: 'Upgrade resumed.',
  stop: 'Upgrade stopped: it ends after the node in progress.',
};

/** The same at the cluster step of a path, where no node hops. */
const CLUSTER_STEP_DONE: Record<ActionIntent['kind'], string> = {
  pause: 'Upgrade paused: a cluster patch that has not started waits.',
  resume: 'Upgrade resumed.',
  stop: 'Upgrade stopped: what the cluster patch has already changed stays.',
};

export function useUpgradeFlow(cu: ClusterUpgradeObject | null): UpgradeFlow {
  const [phase, setPhaseState] = React.useState<UpgradeFlowPhase>({ kind: 'idle' });
  const [busy, setBusy] = React.useState<UpgradeFlow['busy']>(null);
  // The report's check time when Check again was clicked: checking until it changes.
  const [checkFrom, setCheckFrom] = React.useState<{ at: string | undefined } | null>(null);
  const checkedAt = cu?.status?.readiness?.checkedAt;
  React.useEffect(() => {
    if (checkFrom && checkedAt !== checkFrom.at) {
      setCheckFrom(null);
    }
  }, [checkedAt, checkFrom]);
  const checking =
    (checkFrom !== null && checkedAt === checkFrom.at) ||
    cu?.metadata.annotations?.[CHECK_READINESS_ANNOTATION] !== undefined;
  const { enqueueSnackbar } = useSnackbar();
  // Like the settings flow: close() moves the session on, so late results are dropped.
  const session = React.useRef(0);
  // The newest watched object, for a "Try again" started from an older render.
  const latestCu = React.useRef(cu);
  latestCu.current = cu;
  const setPhase = (id: number, next: UpgradeFlowPhase) => {
    if (id === session.current) {
      setPhaseState(next);
    }
  };

  const dryRun = async (
    id: number,
    base: ClusterUpgradeObject,
    intent: ReviewIntent,
    conflicts = 0
  ): Promise<void> => {
    setPhase(id, { kind: 'dryRun', intent });
    const ops = intentOps(base, intent);
    if (ops.length === 0) {
      setPhase(id, { kind: 'idle' });
      enqueueSnackbar('Nothing to change.', { variant: 'info' });
      return;
    }
    try {
      const result = await patchClusterUpgrade(ops, true);
      const desired = desiredSpec(base, intent);
      setPhase(id, {
        kind: 'review',
        data: {
          intent,
          base,
          desired,
          ops,
          result,
          items: describeUpgradeChanges(
            base.spec ?? {},
            desired,
            intent.kind === 'start' ? releasePlan(base, intent.target) : undefined
          ),
          changedMeanwhile: conflicts > 0,
        },
      });
    } catch (err) {
      await onError(id, err, intent, conflicts);
    }
  };

  const onError = async (
    id: number,
    err: unknown,
    intent: ReviewIntent,
    conflicts = 0
  ): Promise<void> => {
    const classified = classifyError(err);
    const restart = () => start(intent);
    // A conflict is rebuilt on the newest object; one that keeps coming back
    // (someone writing in a loop) ends as an error instead of a loop.
    if (classified.kind !== 'conflict' || conflicts >= MAX_CONFLICT_REBUILDS) {
      setPhase(id, { kind: 'error', intent, error: classified, retry: restart });
      return;
    }
    let latest: ClusterUpgradeObject;
    try {
      latest = await getClusterUpgrade();
    } catch (fetchErr) {
      setPhase(id, { kind: 'error', intent, error: classifyError(fetchErr), retry: restart });
      return;
    }
    if (id === session.current) {
      await dryRun(id, latest, intent, conflicts + 1);
    }
  };

  const start = (intent: ReviewIntent) => {
    const base = latestCu.current;
    if (!base) {
      return;
    }
    session.current += 1;
    dryRun(session.current, base, intent);
  };

  const review = (intent: ReviewIntent) => start(intent);

  const apply = async () => {
    if (phase.kind !== 'review') {
      return;
    }
    const id = session.current;
    const data = phase.data;
    setPhase(id, { kind: 'applying', data });
    try {
      await patchClusterUpgrade(data.ops, false);
      setPhase(id, { kind: 'idle' });
      enqueueSnackbar(
        data.intent.kind === 'start'
          ? `Upgrade to ${data.desired.targetRelease} requested. k4all-operator takes it from here.`
          : 'Upgrade settings saved.',
        { variant: 'success' }
      );
    } catch (err) {
      await onError(id, err, data.intent);
    }
  };

  const close = () => {
    session.current += 1;
    setPhaseState({ kind: 'idle' });
  };

  const act = async (intent: ActionIntent): Promise<boolean> => {
    if (!latestCu.current) {
      return false;
    }
    setBusy(intent.kind);
    try {
      let base = latestCu.current;
      for (let attempt = 0; ; attempt++) {
        const ops = intentOps(base, intent);
        if (ops.length === 0) {
          return true;
        }
        try {
          await patchClusterUpgrade(ops, false);
          enqueueSnackbar(
            (activeClusterPatch(base) ? CLUSTER_STEP_DONE : ACTION_DONE)[intent.kind],
            { variant: 'success' }
          );
          return true;
        } catch (err) {
          const classified = classifyError(err);
          if (classified.kind === 'conflict' && attempt === 0) {
            base = await getClusterUpgrade();
            continue;
          }
          enqueueSnackbar(`${classified.hint} ${classified.message}`, { variant: 'error' });
          return false;
        }
      }
    } catch (err) {
      const classified = classifyError(err);
      enqueueSnackbar(`${classified.hint} ${classified.message}`, { variant: 'error' });
      return false;
    } finally {
      setBusy(null);
    }
  };

  const retry = async (done?: string): Promise<boolean> => {
    setBusy('retry');
    try {
      await retryClusterUpgrade();
      const clusterPatch = latestCu.current && activeClusterPatch(latestCu.current);
      enqueueSnackbar(
        done ??
          `Retry requested: k4all-operator tries ${
            clusterPatch ? 'what failed' : 'the failed nodes'
          } again.`,
        { variant: 'success' }
      );
      return true;
    } catch (err) {
      const classified = classifyError(err);
      enqueueSnackbar(`${classified.hint} ${classified.message}`, { variant: 'error' });
      return false;
    } finally {
      setBusy(null);
    }
  };

  /** Runs one write with its busy state and snackbars. */
  const write = async (
    kind: NonNullable<UpgradeFlow['busy']>,
    run: () => Promise<unknown>,
    done: string
  ): Promise<boolean> => {
    setBusy(kind);
    try {
      await run();
      enqueueSnackbar(done, { variant: 'success' });
      return true;
    } catch (err) {
      const classified = classifyError(err);
      enqueueSnackbar(`${classified.hint} ${classified.message}`, { variant: 'error' });
      return false;
    } finally {
      setBusy(null);
    }
  };

  const checkReadiness = async (): Promise<boolean> => {
    const from = { at: latestCu.current?.status?.readiness?.checkedAt };
    const ok = await write(
      'check',
      () => checkClusterUpgradeReadiness(),
      'Check requested: k4all-operator checks every node again, with dry-run evictions.'
    );
    if (ok) {
      setCheckFrom(from);
    }
    return ok;
  };

  const approve = async (answer: Answer): Promise<boolean> => {
    const release = latestCu.current?.spec?.targetRelease;
    if (!release) {
      enqueueSnackbar('No upgrade is running: choose the fixes when you start one.', {
        variant: 'info',
      });
      return false;
    }
    const approval = toApproval(answer, { release }) as RemediationApproval;
    const what = `${remediationTitle(answer.remediation)} for ${refText(answer.target)}`;
    const clusterPatch = latestCu.current && activeClusterPatch(latestCu.current);
    if (clusterPatch) {
      return write(
        'approve',
        () => addClusterUpgradeApproval(approval),
        answer.decision === 'Accept'
          ? `Accepted: the cluster patch ${clusterPatch} no longer waits for this (${what}).`
          : `Approved: ${what}. k4all-operator applies it before the cluster patch.`
      );
    }
    return write(
      'approve',
      () => addClusterUpgradeApproval(approval),
      answer.decision === 'Accept'
        ? `Accepted: the drain of ${answer.node ?? 'the node'} goes on without a fix (${what}).`
        : `Approved: ${what}. k4all-operator applies it before the drain.`
    );
  };

  const approveInstead = async (failed: FixRef, node: string, answer: Answer): Promise<boolean> => {
    const release = latestCu.current?.spec?.targetRelease;
    if (!release) {
      enqueueSnackbar('No upgrade is running: choose the fixes when you start one.', {
        variant: 'info',
      });
      return false;
    }
    const approval = toApproval(answer, { release }) as RemediationApproval;
    return write(
      'approve',
      () => replaceClusterUpgradeApproval(failed, node, approval),
      `Approved: ${remediationTitle(answer.remediation)} for ${refText(answer.target)}, ` +
        `instead of ${remediationTitle(
          failed.remediation
        )}. k4all-operator applies it before the drain.`
    );
  };

  const retryOne = (id: string): Promise<boolean> =>
    write(
      'retry',
      () => retryRemediation(id),
      'Retry requested: k4all-operator applies this fix again, and only this one.'
    );

  const restore = (id: string): Promise<boolean> =>
    write(
      'restore',
      () => restoreRemediation(id),
      `Put back requested: k4all-operator restores ${id} now.`
    );

  return {
    phase,
    review,
    apply,
    close,
    act,
    retry,
    retryRemediation: retryOne,
    checkReadiness,
    checking,
    approve,
    approveInstead,
    restore,
    busy,
  };
}
