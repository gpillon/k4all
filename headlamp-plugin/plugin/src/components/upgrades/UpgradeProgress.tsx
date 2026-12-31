/*
 * Live progress of an upgrade: the hop trail, overall progress, the nodes
 * with their phase on the operator and on the node, the drain timer, and
 * what to do about a node that is stuck. Pause, resume, stop and retry.
 * With operator v0.7.0, what holds a node now (nodes[].blockers) with its
 * fixes: Apply fix and Accept; for a fix that failed, Retry and another fix
 * instead.
 */

import { Icon } from '@iconify/react';
import { Link } from '@kinvolk/headlamp-plugin/lib/CommonComponents';
import {
  Alert,
  Box,
  Button,
  Chip,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  LinearProgress,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableRow,
  Tooltip,
  Typography,
} from '@mui/material';
import React from 'react';
import { Tone } from '../../model/components';
import { findCondition } from '../../model/health';
import { cardRetry, upgradeBinding, waitingFixes } from '../../model/readiness';
import { ClusterUpgradeObject, NodeLike, NodeUpgradeStatus } from '../../model/types';
import {
  canRetry,
  ClusterStep,
  clusterStep,
  clusterStepGuidance,
  drainTimer,
  Guidance,
  HOST_PHASES,
  hostPhaseLabel,
  latestHop,
  NODE_PHASE,
  nodeGuidance,
  shownNodePhase,
  upgradeOrder,
  upgradeTitle,
  UpgradeView,
} from '../../model/upgrades';
import { Mono, Panel, TonePill } from '../common/ui';
import { ClusterPatchChip, DrainTimerBar, GuidanceAlert, HopTrail } from './parts';
import { NodeBlockers } from './readiness';
import { UpgradeFlow } from './useUpgradeFlow';

function nodeHealth(node: NodeLike | undefined): {
  label: string;
  tone: 'success' | 'warning' | 'error' | 'neutral';
} {
  if (!node) {
    return { label: 'unknown', tone: 'neutral' };
  }
  const ready = findCondition(node.status?.conditions, 'Ready')?.status === 'True';
  if (!ready) {
    return { label: 'Not ready', tone: 'error' };
  }
  return node.spec?.unschedulable
    ? { label: 'Ready, cordoned', tone: 'warning' }
    : { label: 'Ready', tone: 'success' };
}

/** The nodes in upgrade order with their state in the current hop. */
export function UpgradeNodesTable(props: {
  cu: ClusterUpgradeObject;
  nodes: NodeLike[];
  now: number;
  /**
   * The path is at its cluster step: no node drains or hops, so only what
   * the nodes are is shown.
   */
  clusterPatch?: boolean;
}) {
  const hops = !props.clusterPatch;
  const statusNodes = props.cu.status?.nodes ?? [];
  const byName = new Map(statusNodes.map(n => [n.name, n]));
  const k8s = new Map(props.nodes.map(n => [n.metadata.name, n]));
  const order = upgradeOrder(statusNodes, props.nodes);
  const drain = props.cu.spec?.drain;
  return (
    <Box sx={{ overflowX: 'auto' }}>
      <Table size="small" aria-label="Upgrade nodes">
        <TableHead>
          <TableRow>
            <TableCell>#</TableCell>
            <TableCell>Node</TableCell>
            <TableCell>Role</TableCell>
            <TableCell>Release</TableCell>
            {hops && <TableCell>Upgrade</TableCell>}
            {hops && <TableCell>On the node</TableCell>}
            <TableCell>Node status</TableCell>
            {hops && <TableCell>Latest hop</TableCell>}
            {hops && <TableCell sx={{ minWidth: 220 }}>Detail</TableCell>}
          </TableRow>
        </TableHead>
        <TableBody>
          {order.map((o, i) => {
            const st: NodeUpgradeStatus | undefined = byName.get(o.name);
            const hostPhase = st?.hostPhase;
            const took = st ? latestHop(st, props.now) : undefined;
            const shown = st ? shownNodePhase(st, props.cu) : undefined;
            const phase = shown ? NODE_PHASE[shown] ?? { label: shown, tone: 'neutral' } : null;
            const timer = st?.phase === 'Draining' && st ? drainTimer(st, drain, props.now) : null;
            const health = nodeHealth(k8s.get(o.name));
            return (
              <TableRow key={o.name}>
                <TableCell>{i + 1}</TableCell>
                <TableCell>
                  <Link routeName="node" params={{ name: o.name }}>
                    {o.name}
                  </Link>
                </TableCell>
                <TableCell sx={{ textTransform: 'capitalize' }}>{o.role}</TableCell>
                <TableCell sx={{ fontFamily: 'monospace' }}>
                  {st?.release ?? o.release ?? '—'}
                </TableCell>
                {hops && (
                  <TableCell>
                    {phase ? (
                      <TonePill tone={phase.tone} busy={phase.busy} label={phase.label} />
                    ) : (
                      <Typography variant="body2" color="text.secondary">
                        —
                      </Typography>
                    )}
                  </TableCell>
                )}
                {hops && (
                  <TableCell>
                    {hostPhase ? (
                      <Tooltip title={HOST_PHASES[hostPhase]?.detail ?? hostPhase}>
                        <Chip
                          size="small"
                          variant="outlined"
                          color={
                            hostPhase === 'HOLD' || hostPhase === 'ROLLBACK_REBOOT'
                              ? 'warning'
                              : hostPhase === 'ABANDONED'
                              ? 'error'
                              : 'default'
                          }
                          label={hostPhaseLabel(hostPhase)}
                        />
                      </Tooltip>
                    ) : (
                      <Typography variant="body2" color="text.secondary">
                        —
                      </Typography>
                    )}
                  </TableCell>
                )}
                <TableCell>
                  <TonePill tone={health.tone} label={health.label} />
                </TableCell>
                {hops && (
                  <TableCell sx={{ whiteSpace: 'nowrap' }}>
                    <Typography variant="body2" color="text.secondary">
                      {took ?? '—'}
                    </Typography>
                  </TableCell>
                )}
                {hops && (
                  <TableCell>
                    {timer ? (
                      <DrainTimerBar
                        timer={timer}
                        continueOnTimeout={drain?.continueOnTimeout === true}
                      />
                    ) : (
                      <Typography variant="body2" color="text.secondary" sx={{ maxWidth: 420 }}>
                        {st?.message ?? ''}
                      </Typography>
                    )}
                  </TableCell>
                )}
              </TableRow>
            );
          })}
        </TableBody>
      </Table>
    </Box>
  );
}

const STEP_STATE: Record<ClusterStep['state'], { label: string; tone: Tone; busy?: boolean }> = {
  waiting: { label: 'Waiting', tone: 'warning' },
  syncing: { label: 'Syncing', tone: 'info', busy: true },
  held: { label: 'On hold', tone: 'warning' },
  rejected: { label: 'Refused', tone: 'warning' },
  stopped: { label: 'Stopped', tone: 'error' },
};

/** Whether the step changed something, and what it starts after. */
function stepOutlook(step: ClusterStep, paused?: boolean): string {
  if (step.state === 'stopped') {
    return 'What it already changed stays. ';
  }
  if (step.state !== 'waiting') {
    return '';
  }
  if (step.needs === 'restore') {
    return 'Nothing changed yet; it does not start until the failed fix is put back. ';
  }
  if (step.needs === 'answer') {
    return `Nothing changed yet; it starts after your answer${paused ? ' and Resume' : ''}. `;
  }
  return paused
    ? 'Nothing changed yet; it starts after you resume. '
    : 'Nothing changed yet; it starts by itself. ';
}

/** The cluster step: the sync on one node, or why it waits. Nothing per node. */
export function ClusterStepBox(props: { step: ClusterStep; paused?: boolean }) {
  const { step } = props;
  const state = STEP_STATE[step.state];
  return (
    <Box
      sx={{ border: 1, borderColor: 'divider', borderRadius: 2, p: 1.75 }}
      role="region"
      aria-label={`Cluster patch ${step.release}`}
    >
      <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap>
        <Typography sx={{ fontWeight: 600 }}>
          Cluster patch <Mono>{step.release}</Mono>
        </Typography>
        <TonePill
          tone={step.needs === 'restore' ? 'error' : state.tone}
          busy={state.busy}
          label={state.label}
        />
        {step.node && (
          <Typography variant="body2" color="text.secondary">
            on <Mono>{step.node}</Mono>
          </Typography>
        )}
      </Stack>
      <Typography variant="body2" sx={{ mt: 0.75 }}>
        {step.state === 'waiting'
          ? step.message
            ? `Waiting: ${step.message}`
            : 'Waiting to start.'
          : step.state === 'syncing'
          ? step.message ||
            'Applying the release manifest to the cluster and waiting for the components.'
          : step.message || (step.state === 'stopped' ? 'It stopped before it was done.' : '')}
      </Typography>
      <Typography variant="body2" color="text.secondary" sx={{ mt: 0.5 }}>
        {stepOutlook(step, props.paused)}
        No node is drained or rebooted for it.
      </Typography>
    </Box>
  );
}

function StopDialog(props: {
  open: boolean;
  view: UpgradeView;
  onClose: () => void;
  onStop: () => void;
}) {
  return (
    <Dialog open={props.open} onClose={props.onClose} maxWidth="sm" fullWidth>
      <DialogTitle>Stop the upgrade?</DialogTitle>
      <DialogContent dividers>
        <Stack spacing={1.5}>
          {props.view.clusterStep ? (
            <Typography>
              This clears the target release. A cluster patch that has not started does not start.
              There is no rollback: what {props.view.clusterStep} has already changed stays.
            </Typography>
          ) : (
            <>
              <Typography>
                This clears the target release. A node in the middle of its hop finishes it; then no
                other node starts.
              </Typography>
              <Typography color="text.secondary">
                Nodes already upgraded stay on their release, so the cluster can run two releases
                side by side, one hop apart, until you start an upgrade again. Prefer Pause if you
                only need a break.
              </Typography>
            </>
          )}
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={props.onClose}>Cancel</Button>
        <Button color="error" variant="contained" onClick={props.onStop}>
          Stop upgrade
        </Button>
      </DialogActions>
    </Dialog>
  );
}

/** The upgrade under way: progress, nodes, guidance, actions. */
export function UpgradeProgressPanel(props: {
  cu: ClusterUpgradeObject;
  view: UpgradeView;
  nodes: NodeLike[];
  flow: UpgradeFlow;
  canPatch: boolean;
  now: number;
  /** The operator has upgrade readiness (v0.7.0): blockers with their fixes. */
  readiness?: boolean;
  /**
   * The operator retries one failed fix by its record (v0.7.1,
   * retryRemediation); without it a card's Retry is the wide retry.
   */
  retryRemediation?: boolean;
  /** An Accept keeps a fix in mode auto from being applied (v0.8.3, acceptStopsAuto). */
  acceptStopsAuto?: boolean;
}) {
  const { cu, view, flow, canPatch } = props;
  const [stopOpen, setStopOpen] = React.useState(false);
  const spec = cu.spec ?? {};
  const statusNodes = cu.status?.nodes ?? [];
  const step = clusterStep(cu, props.nodes);
  const hasClusterStep = view.path.some(h => h.clusterPatch);
  const guidance = statusNodes
    // At the cluster step no node hops: its guidance is the step's own.
    .map(n => ({ node: n, guidance: step ? null : nodeGuidance(n, spec) }))
    .filter(
      (g): g is { node: NodeUpgradeStatus; guidance: Guidance | null } =>
        g.guidance !== null || (!!props.readiness && !!g.node.blockers?.length)
    );
  const target = spec.targetRelease;
  const binding = upgradeBinding(cu, view.active);
  const answer = canPatch && props.readiness && target ? flow.approve : undefined;
  const retryable = canRetry(cu);
  const paused = view.stage === 'paused' || view.stage === 'pausing';
  // Stop cleared the target: nothing is left to pause or stop.
  const stopping = view.stage === 'stopping';
  const anyDone = view.path.some(h => h.phase === 'Done');
  const inProgress = statusNodes.find(n => n.phase === 'Draining' || n.phase === 'Upgrading');
  const disabledTitle = canPatch ? '' : 'Your user lacks patch permission on clusterupgrades.';

  return (
    <Panel
      title={upgradeTitle(cu, view)}
      icon="mdi:progress-upload"
      action={
        <Stack direction="row" spacing={1} flexWrap="wrap" useFlexGap justifyContent="flex-end">
          {retryable && (
            <Tooltip title={disabledTitle}>
              <span>
                <Button
                  size="small"
                  variant="contained"
                  color="error"
                  startIcon={<Icon icon="mdi:replay" />}
                  disabled={!canPatch || flow.busy !== null}
                  onClick={() => flow.retry()}
                >
                  Retry
                </Button>
              </span>
            </Tooltip>
          )}
          {!stopping && (
            <Tooltip title={disabledTitle}>
              <span>
                {paused ? (
                  <Button
                    size="small"
                    variant="outlined"
                    startIcon={<Icon icon="mdi:play" />}
                    disabled={!canPatch || flow.busy !== null}
                    onClick={() => flow.act({ kind: 'resume' })}
                  >
                    Resume
                  </Button>
                ) : (
                  <Button
                    size="small"
                    variant="outlined"
                    startIcon={<Icon icon="mdi:pause" />}
                    disabled={!canPatch || flow.busy !== null}
                    onClick={() => flow.act({ kind: 'pause' })}
                  >
                    Pause
                  </Button>
                )}
              </span>
            </Tooltip>
          )}
          {!stopping && (
            <Tooltip title={disabledTitle}>
              <span>
                <Button
                  size="small"
                  color="error"
                  startIcon={<Icon icon="mdi:stop" />}
                  disabled={!canPatch || flow.busy !== null}
                  onClick={() => setStopOpen(true)}
                >
                  Stop
                </Button>
              </span>
            </Tooltip>
          )}
        </Stack>
      }
    >
      <Stack spacing={2.5}>
        <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap>
          <TonePill tone={view.tone} busy={view.busy} label={view.label} />
          {view.hopIndex > 0 && (
            <Chip
              size="small"
              variant="outlined"
              label={`${hasClusterStep ? 'step' : 'hop'} ${view.hopIndex} of ${view.path.length}: ${
                cu.status?.currentHop ?? ''
              }`}
            />
          )}
          {step && <ClusterPatchChip />}
          {!step && view.nodesTotal > 0 && view.hopIndex > 0 && (
            <Chip
              size="small"
              variant="outlined"
              label={`${view.nodesDone} of ${view.nodesTotal} node${
                view.nodesTotal === 1 ? '' : 's'
              } done in this hop`}
            />
          )}
        </Stack>

        {view.path.length > 0 && (
          <HopTrail
            from={
              anyDone
                ? undefined
                : view.path[0].clusterPatch
                ? view.current
                : view.nodeRelease ?? view.current
            }
            path={view.path}
            now={props.now}
          />
        )}

        {/* No target (stopped): no hop left to measure. */}
        {view.target && (
          <Box>
            <LinearProgress
              variant="determinate"
              value={view.progress * 100}
              color={view.stage === 'failed' ? 'error' : paused ? 'warning' : 'primary'}
              aria-label="Upgrade progress"
              sx={{ height: 8, borderRadius: 4 }}
            />
            <Typography variant="caption" color="text.secondary">
              {Math.round(view.progress * 100)}% of the{' '}
              {hasClusterStep ? 'node hops and the cluster patch' : 'node hops'}
            </Typography>
          </Box>
        )}

        {step && <ClusterStepBox step={step} paused={paused} />}
        {/* The step says it already when it waits for the same reason. */}
        {cu.status?.message && cu.status.message !== step?.message && (
          <Stack
            direction="row"
            spacing={1}
            alignItems="flex-start"
            sx={{ color: 'text.secondary' }}
          >
            <Icon icon="mdi:information-outline" width={18} height={18} />
            <Typography variant="body2">{cu.status.message}</Typography>
          </Stack>
        )}
        {view.stage === 'pausing' && (
          <Alert severity="info">
            {step ? (
              'Pausing: the sync of the cluster patch finishes.'
            ) : (
              <>
                Pausing: {inProgress ? <Mono>{inProgress.name}</Mono> : 'the node in progress'}{' '}
                finishes its hop, then no other node starts until you resume.
              </>
            )}
          </Alert>
        )}

        {step &&
          clusterStepGuidance(cu, step).map(g => (
            <GuidanceAlert
              key={g.title}
              guidance={g}
              onRetry={canPatch ? () => flow.retry() : undefined}
              retryDisabled={flow.busy !== null}
            />
          ))}

        {guidance.map(({ node, guidance: g }) => (
          <Stack key={node.name} spacing={1}>
            {g && (
              <GuidanceAlert
                guidance={g}
                onRetry={canPatch ? () => flow.retry() : undefined}
                retryDisabled={flow.busy !== null}
              />
            )}
            {props.readiness && !!node.blockers?.length && (
              <NodeBlockers
                node={node.name}
                blockers={node.blockers}
                approvals={spec.approvals}
                binding={binding}
                onAnswer={answer}
                onInstead={answer ? flow.approveInstead : undefined}
                retry={
                  answer
                    ? {
                        of: (fix, n) => cardRetry(cu, fix, n, !!props.retryRemediation),
                        ask: r => {
                          if (r.kind === 'record') {
                            flow.retryRemediation(r.id);
                          } else if (r.kind === 'wide') {
                            flow.retry(
                              'Retry requested: k4all-operator applies the failed fix again.'
                            );
                          }
                        },
                      }
                    : undefined
                }
                context={{
                  records: cu.status?.remediations,
                  findings: cu.status?.readiness?.nodes?.find(n => n.name === node.name)?.findings,
                  acceptStopsAuto: props.acceptStopsAuto,
                }}
                busy={flow.busy !== null}
                waiting={waitingFixes(cu, node.name, props.acceptStopsAuto)}
              />
            )}
          </Stack>
        ))}

        <UpgradeNodesTable cu={cu} nodes={props.nodes} now={props.now} clusterPatch={!!step} />
      </Stack>
      <StopDialog
        open={stopOpen}
        view={view}
        onClose={() => setStopOpen(false)}
        onStop={() => {
          setStopOpen(false);
          flow.act({ kind: 'stop' });
        }}
      />
    </Panel>
  );
}
