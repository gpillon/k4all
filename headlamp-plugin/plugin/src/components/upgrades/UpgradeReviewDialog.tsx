/*
 * Review of an upgrade before it starts: with k4all-operator v0.7.0 first
 * "Before you upgrade" (the readiness report, with the fixes to pre-approve
 * for the release being started), then the planned path hop by hop, what
 * each hop changes, the node order, the drain behaviour (editable), the
 * reboots and downtime to expect, then the server dry run of the patch.
 * Also reviews a change of the upgrade settings.
 */

import { Icon } from '@iconify/react';
import {
  Accordion,
  AccordionDetails,
  AccordionSummary,
  Alert,
  AlertTitle,
  Box,
  Button,
  Checkbox,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  FormControlLabel,
  Stack,
  Switch,
  TextField,
  Typography,
} from '@mui/material';
import React from 'react';
import {
  approvalKey,
  Choice,
  clusterOnlyReport,
  initialSelection,
  mergePreApproval,
  readinessView,
  safeSelection,
  Selection,
  selectionAnswers,
  shownOptions,
} from '../../model/readiness';
import {
  NodeConfigObject,
  NodeLike,
  ReadinessReport,
  RemediationApproval,
} from '../../model/types';
import {
  changesKubernetesMinor,
  DEFAULT_DRAIN_TIMEOUT_MINUTES,
  drainBehaviour,
  estimate,
  isClusterOnly,
  nodeHops,
  normalizeRelease,
  Plan,
  ReleaseFacts,
  releasePlan,
  upgradeOrder,
} from '../../model/upgrades';
import { Mono } from '../common/ui';
import { ChangeList } from '../review/ReviewDialog';
import { YamlDiff } from '../review/YamlDiff';
import { NodeOrder, PlanTimeline } from './parts';
import { ReadinessBody, ReadinessHeader, selectControls } from './readiness';
import { UpgradeFlow, UpgradeReviewData } from './useUpgradeFlow';

function Section(props: { icon: string; title: string; children: React.ReactNode }) {
  return (
    <Box>
      <Stack direction="row" spacing={1} alignItems="center" sx={{ mb: 1 }}>
        <Icon icon={props.icon} width={18} height={18} />
        <Typography variant="overline" color="text.secondary" sx={{ lineHeight: 1.5 }}>
          {props.title}
        </Typography>
      </Stack>
      {props.children}
    </Box>
  );
}

/** "Kubernetes 1.35.10, CRI-O 1.35, Fedora 43" from what is known. */
function describeFacts(f: ReleaseFacts): string {
  return [
    f.kubernetes ? `Kubernetes ${f.kubernetes.replace(/^v/, '')}` : '',
    f.crio ? `CRI-O ${f.crio}` : '',
    f.fedora ? `Fedora ${f.fedora}` : '',
  ]
    .filter(Boolean)
    .join(', ');
}

interface StartPlanProps {
  data: UpgradeReviewData;
  nodes: NodeLike[];
  nodeConfigs: NodeConfigObject[];
  timeout: string;
  setTimeout: (v: string) => void;
  cont: boolean;
  setCont: (v: boolean) => void;
  /** Operator v0.7.0: spec.drain.confirmDisruptions, shown when set. */
  confirm?: { value: boolean; set: (v: boolean) => void };
  timeoutError?: string;
  plan: Plan;
}

function StartPlan(props: StartPlanProps) {
  const { data } = props;
  const status = data.base.status ?? {};
  const current = status.currentRelease ?? '';
  const target = data.desired.targetRelease ?? '';
  const facts: ReleaseFacts = status.currentReleaseInfo ?? {};
  const plan = props.plan;
  const order = upgradeOrder(status.nodes, props.nodes, props.nodeConfigs);
  const hops = nodeHops(plan).length;
  const clusterOnly = isClusterOnly(plan);
  // The cluster step a path ends with, after hops of the nodes.
  const lastStep = !clusterOnly ? plan.hops.find(h => h.clusterPatch)?.release : undefined;
  const est = estimate(hops, order, data.desired.drain);
  const last = plan.hops[plan.hops.length - 1]?.release;
  const k8sMinor = plan.hops.some(h => h.changes.some(changesKubernetesMinor));

  return (
    <Stack spacing={3}>
      <Box>
        <Typography variant="h3" sx={{ fontSize: '1.15rem', fontWeight: 600 }}>
          {current} → {target}
          {plan.hops.length > 0 && (
            <Typography component="span" color="text.secondary" sx={{ ml: 1 }}>
              {clusterOnly
                ? 'cluster patch, no reboot'
                : `in ${hops} hop${hops === 1 ? '' : 's'}${lastStep ? ' and a cluster patch' : ''}`}
            </Typography>
          )}
        </Typography>
        <Typography variant="body2" color="text.secondary">
          {!clusterOnly && describeFacts(facts) && last
            ? `From ${describeFacts(facts)} to ${describeFacts({
                kubernetes: last.kubernetes ?? facts.kubernetes,
                crio: last.crio ?? facts.crio,
                fedora: last.fedora ?? facts.fedora,
              })}. `
            : ''}
          {clusterOnly
            ? 'The operator and the components of the cluster update. The nodes keep their OS image: none is drained or rebooted.'
            : 'Every node finishes a hop before any node starts the next.'}
          {lastStep &&
            ` The nodes reboot for ${nodeHops(plan)
              .map(h => h.release.version)
              .join(', ')}. The last step, ${
              lastStep.version
            }, changes only the cluster's components, with no reboot.`}
        </Typography>
      </Box>

      {plan.error && (
        <Alert severity="error">
          <AlertTitle>No way to this release</AlertTitle>
          {plan.error}
        </Alert>
      )}

      {plan.hops.length > 0 && (
        <Section icon="mdi:map-marker-path" title="Path">
          <PlanTimeline hops={plan.hops} nodes={est.nodes} />
          {!clusterOnly && (
            <Typography variant="caption" color="text.secondary" sx={{ display: 'block', mt: 1 }}>
              The hops k4all-operator plans on the upgrade graph: every minor release is a stop, and
              a release line's latest patch comes before the next minor.
            </Typography>
          )}
        </Section>
      )}

      {clusterOnly ? (
        <ClusterPatchSection />
      ) : (
        <NodesPlan {...props} order={order} est={est} k8sMinor={k8sMinor} />
      )}
    </Stack>
  );
}

/** What a cluster patch alone does: nothing to the nodes, so no order and no drain. */
function ClusterPatchSection() {
  return (
    <Section icon="mdi:package-variant-closed" title="What happens">
      <Stack spacing={0.75}>
        <Typography variant="body2">
          One control plane (the bootstrap node, where there is one) applies the manifest of this
          release: k4all-operator first, then the other components. It starts when every node is
          Ready and no other large change is in work, and waits until then.
        </Typography>
        <Typography variant="body2" color="text.secondary">
          The pods of the components that change restart, so this page can go away for a moment.
          There is no rollback: if the sync fails it stops and waits for you.
        </Typography>
      </Stack>
    </Section>
  );
}

/** What the hops do to the nodes: their order, the drain with its options, the reboots. */
function NodesPlan(
  props: StartPlanProps & {
    order: ReturnType<typeof upgradeOrder>;
    est: ReturnType<typeof estimate>;
    k8sMinor: boolean;
  }
) {
  const { order, est, k8sMinor } = props;
  return (
    <>
      <Section icon="mdi:server-outline" title="Node order">
        <NodeOrder order={order} />
        <Typography variant="body2" color="text.secondary" sx={{ mt: 1 }}>
          One node at a time: the bootstrap node, then the other control planes, then the workers.
        </Typography>
      </Section>

      <Section icon="mdi:tray-arrow-down" title="Drain">
        <Typography variant="body2">{drainBehaviour(est)}</Typography>
        {!est.singleNode && (
          <Stack
            direction={{ xs: 'column', sm: 'row' }}
            spacing={2}
            alignItems={{ sm: 'center' }}
            sx={{ mt: 1.5 }}
          >
            <TextField
              size="small"
              type="number"
              label="Drain timeout (minutes)"
              value={props.timeout}
              onChange={e => props.setTimeout(e.target.value)}
              error={!!props.timeoutError}
              helperText={props.timeoutError}
              inputProps={{ min: 1, 'aria-label': 'Drain timeout in minutes' }}
              sx={{ width: 220 }}
            />
            <FormControlLabel
              control={
                <Switch checked={props.cont} onChange={(_, checked) => props.setCont(checked)} />
              }
              label="Continue when the drain times out"
            />
            {props.confirm && (
              <FormControlLabel
                control={
                  <Switch
                    checked={props.confirm.value}
                    onChange={(_, checked) => props.confirm?.set(checked)}
                  />
                }
                label="Ask also for disruptions"
              />
            )}
          </Stack>
        )}
      </Section>

      {props.plan.hops.length > 0 && (
        <Section icon="mdi:restart" title="Reboots and downtime">
          <Stack spacing={0.75}>
            <Typography variant="body2">
              <b>
                {est.reboots} reboot{est.reboots === 1 ? '' : 's'}
              </b>{' '}
              in total ({est.hops} hop{est.hops === 1 ? '' : 's'} × {est.nodes} node
              {est.nodes === 1 ? '' : 's'}). Expect roughly {est.minutes[0]}–{est.minutes[1]}{' '}
              minutes
              {est.singleNode ? '' : ', plus the drains'}; the image download speed decides most of
              it.
            </Typography>
            {est.notes.map(n => (
              <Typography key={n} variant="body2" color="text.secondary">
                {n}
              </Typography>
            ))}
            <Typography variant="body2" color="text.secondary">
              This page loses its connection while the node that runs Headlamp reboots; it comes
              back by itself, or reload it.
              {k8sMinor &&
                ' Hops that change the Kubernetes minor run kubeadm upgrade on each node before its reboot.'}
            </Typography>
          </Stack>
        </Section>
      )}
    </>
  );
}

/** "Before you upgrade", the review's first step: the report, and the fixes to pre-approve. */
function PreApproveSection(props: {
  report: ReadinessReport;
  release: string;
  /** The approvals there: those of another release are named, not chosen. */
  approvals?: RemediationApproval[];
  selection: Selection;
  setSelection: (s: Selection) => void;
  headlampNode?: string;
  headlampUnknown?: boolean;
  now: number;
  onCheck: () => void;
  checking: boolean;
  /** The release is a cluster patch alone: no fix to choose, only the cluster's findings. */
  clusterOnly: boolean;
}) {
  const view = readinessView(props.report, {
    release: props.release,
    headlampNode: props.headlampNode,
    clusterOnly: props.clusterOnly,
  });
  const setChoice = (key: string, choice: Choice) =>
    props.setSelection({ ...props.selection, [key]: choice });
  const hasSafe =
    JSON.stringify(safeSelection(props.report, props.selection)) !==
    JSON.stringify(props.selection);
  return (
    <Section icon="mdi:clipboard-list-outline" title="Before you upgrade">
      <Stack spacing={1.5}>
        <ReadinessHeader
          view={view}
          now={props.now}
          onCheck={props.onCheck}
          checking={props.checking}
        />
        {!props.clusterOnly && (
          <Stack
            direction={{ xs: 'column', sm: 'row' }}
            spacing={1.5}
            alignItems={{ sm: 'center' }}
          >
            <Typography variant="body2" color="text.secondary" sx={{ flex: 1 }}>
              Choose a fix for what stops a drain, or fix it yourself before its node; pick fixes
              for what would disrupt. They are written as approvals for {props.release}, with the
              upgrade. A fix in mode auto needs no answer; the modes are in Settings → Upgrades.
            </Typography>
            <Button
              size="small"
              variant="outlined"
              disabled={!hasSafe}
              onClick={() => props.setSelection(safeSelection(props.report, props.selection))}
            >
              Approve all safe fixes
            </Button>
          </Stack>
        )}
        <ReadinessBody
          view={view}
          controls={selectControls(props.selection, setChoice)}
          approvals={props.approvals}
          binding={props.release ? { release: props.release } : undefined}
          headlampUnknown={props.headlampUnknown}
          release={props.release}
          onCheck={props.onCheck}
        />
      </Stack>
    </Section>
  );
}

export interface UpgradeReviewDialogProps {
  flow: UpgradeFlow;
  nodes: NodeLike[];
  nodeConfigs: NodeConfigObject[];
  /** The operator has upgrade readiness (v0.7.0): the first step and confirmDisruptions. */
  readiness?: boolean;
  /** The live report (the review's base is the object of its dry run). */
  report?: ReadinessReport | null;
  headlampNode?: string;
  headlampUnknown?: boolean;
  now?: number;
}

export function UpgradeReviewDialog({
  flow,
  nodes,
  nodeConfigs,
  readiness,
  report: liveReport,
  headlampNode,
  headlampUnknown,
  now = Date.now(),
}: UpgradeReviewDialogProps) {
  const { phase } = flow;
  const open = phase.kind !== 'idle';
  const data = phase.kind === 'review' || phase.kind === 'applying' ? phase.data : null;
  const isStart =
    data?.intent.kind === 'start' || (phase.kind === 'dryRun' && phase.intent.kind === 'start');
  const [ack, setAck] = React.useState(false);
  const [timeout, setTimeoutText] = React.useState('');
  const [cont, setCont] = React.useState(false);
  const [confirmD, setConfirmD] = React.useState(false);
  const [selection, setSelection] = React.useState<Selection>({});
  const release = data?.desired.targetRelease ?? '';
  const plan =
    data?.intent.kind === 'start' ? releasePlan(data.base, data.desired.targetRelease ?? '') : null;
  const clusterOnly = isClusterOnly(plan);
  const fullReport =
    readiness && data?.intent.kind === 'start'
      ? liveReport ?? data.base.status?.readiness ?? null
      : null;
  // No answer is written for what a node's drain would do: nothing drains.
  const report = fullReport && clusterOnly ? clusterOnlyReport(fullReport, release) : fullReport;

  React.useEffect(() => {
    if (data) {
      setTimeoutText(String(data.desired.drain?.timeoutMinutes || DEFAULT_DRAIN_TIMEOUT_MINUTES));
      setCont(data.desired.drain?.continueOnTimeout === true);
      setConfirmD(data.desired.drain?.confirmDisruptions === true);
      // The answers of the release as the review would write them: the
      // approvals there already, and what was chosen before a new dry run.
      setSelection(
        initialSelection(
          liveReport ?? data.base.status?.readiness ?? undefined,
          data.desired.approvals,
          { release: data.desired.targetRelease ?? '' }
        )
      );
    }
    if (phase.kind === 'dryRun') {
      setAck(false);
    }
    // Reset the inputs when a new review arrives, not on every render.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [phase.kind, data?.ops]);

  // A newer report (Check again) can bring findings the selection has not
  // seen: they start from the approvals there, the choices made stay.
  React.useEffect(() => {
    if (data && report) {
      setSelection(prev => ({
        ...initialSelection(report, data.desired.approvals, { release }),
        ...prev,
      }));
    }
    // Only when the report changes, not on every render.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [report?.checkedAt]);

  const timeoutNumber = Number(timeout);
  const timeoutError =
    timeout.trim() === '' || !Number.isInteger(timeoutNumber) || timeoutNumber < 1
      ? 'A whole number of minutes, 1 or more.'
      : undefined;
  const preApproval = report
    ? { answers: selectionAnswers(report, selection), shown: shownOptions(report) }
    : undefined;
  const approvalsChanged =
    !!data &&
    !!preApproval &&
    (() => {
      const keys = (l: RemediationApproval[] | undefined) =>
        JSON.stringify((l ?? []).map(approvalKey).sort());
      return (
        keys(mergePreApproval(data.desired.approvals, { ...preApproval, release })) !==
        keys(data.desired.approvals)
      );
    })();
  const optionsChanged =
    !!data &&
    data.intent.kind === 'start' &&
    (timeoutNumber !== (data.desired.drain?.timeoutMinutes || DEFAULT_DRAIN_TIMEOUT_MINUTES) ||
      cont !== (data.desired.drain?.continueOnTimeout === true) ||
      (!!readiness && confirmD !== (data.desired.drain?.confirmDisruptions === true)) ||
      approvalsChanged);

  const checkAgain = () => {
    if (data?.intent.kind === 'start') {
      flow.review({
        kind: 'start',
        target: data.intent.target,
        drain: {
          timeoutMinutes: timeoutNumber,
          continueOnTimeout: cont,
          ...(readiness ? { confirmDisruptions: confirmD } : {}),
        },
        ...(preApproval ? { approvals: preApproval } : {}),
      });
    }
  };

  const intent =
    phase.kind === 'review' || phase.kind === 'applying'
      ? phase.data.intent
      : phase.kind === 'dryRun' || phase.kind === 'error'
      ? phase.intent
      : null;
  const title =
    intent?.kind === 'start' ? `Upgrade to ${normalizeRelease(intent.target)}` : 'Upgrade settings';

  return (
    <Dialog
      open={open}
      onClose={phase.kind === 'applying' ? undefined : flow.close}
      maxWidth="md"
      fullWidth
      aria-labelledby="k4all-upgrade-review-title"
    >
      <DialogTitle id="k4all-upgrade-review-title">{title}</DialogTitle>
      <DialogContent dividers>
        {phase.kind === 'dryRun' && (
          <Stack
            direction="row"
            spacing={2}
            alignItems="center"
            sx={{ py: 4, justifyContent: 'center' }}
          >
            <CircularProgress size={24} />
            <Typography>Checking the change with the API server (dry run)…</Typography>
          </Stack>
        )}

        {phase.kind === 'error' && (
          <Alert severity="error">
            <AlertTitle>{phase.error.hint}</AlertTitle>
            <Typography variant="body2" sx={{ wordBreak: 'break-word' }}>
              {phase.error.message}
            </Typography>
          </Alert>
        )}

        {data && (
          <Stack spacing={3}>
            {data.changedMeanwhile && (
              <Alert severity="info">
                The upgrade changed while you were choosing (someone else, or k4all-operator). This
                review is built on the newest version: check it again.
              </Alert>
            )}
            {data.base.spec?.targetRelease &&
              data.intent.kind === 'start' &&
              ['Progressing', 'Paused', 'Failed'].includes(data.base.status?.phase ?? '') && (
                <Alert severity="warning">
                  An upgrade to <Mono>{data.base.spec.targetRelease}</Mono> is already set. This
                  replaces its target; a node in the middle of a hop finishes it first.
                </Alert>
              )}
            {data.intent.kind === 'start' && fullReport && (
              <PreApproveSection
                report={fullReport}
                clusterOnly={clusterOnly}
                release={release}
                approvals={data.desired.approvals}
                selection={selection}
                setSelection={setSelection}
                headlampNode={headlampNode}
                headlampUnknown={headlampUnknown}
                now={now}
                onCheck={() => flow.checkReadiness()}
                checking={flow.checking}
              />
            )}
            {data.intent.kind === 'start' && (
              <StartPlan
                data={data}
                nodes={nodes}
                nodeConfigs={nodeConfigs}
                timeout={timeout}
                setTimeout={setTimeoutText}
                cont={cont}
                setCont={setCont}
                confirm={readiness ? { value: confirmD, set: setConfirmD } : undefined}
                timeoutError={timeoutError}
                plan={plan ?? { hops: [] }}
              />
            )}
            <Box>
              <Typography variant="overline" color="text.secondary">
                {data.items.length} change{data.items.length === 1 ? '' : 's'} to the ClusterUpgrade
              </Typography>
              <ChangeList items={data.items} />
            </Box>
            <Accordion disableGutters variant="outlined">
              <AccordionSummary expandIcon={<Icon icon="mdi:chevron-down" />}>
                <Typography sx={{ fontWeight: 600 }}>Resulting spec (server dry run)</Typography>
              </AccordionSummary>
              <AccordionDetails>
                <YamlDiff before={data.base.spec} after={data.result.spec} />
              </AccordionDetails>
            </Accordion>
            <Accordion disableGutters variant="outlined">
              <AccordionSummary expandIcon={<Icon icon="mdi:chevron-down" />}>
                <Typography sx={{ fontWeight: 600 }}>JSON Patch sent to the API server</Typography>
              </AccordionSummary>
              <AccordionDetails>
                <Box
                  component="pre"
                  sx={{ m: 0, fontSize: '0.8rem', overflow: 'auto', maxHeight: 260 }}
                >
                  {JSON.stringify(data.ops, null, 2)}
                </Box>
              </AccordionDetails>
            </Accordion>
            {isStart && !optionsChanged && (
              <FormControlLabel
                control={<Checkbox checked={ack} onChange={e => setAck(e.target.checked)} />}
                label={
                  clusterOnly
                    ? "I understand that the cluster's components update, that their pods restart, and that there is no rollback."
                    : 'I understand that every node reboots once per hop and that workloads are interrupted as described.'
                }
              />
            )}
          </Stack>
        )}
      </DialogContent>
      <DialogActions>
        {phase.kind === 'error' ? (
          <>
            <Button onClick={flow.close}>Close</Button>
            <Button
              variant="contained"
              onClick={phase.error.kind === 'forbidden' ? flow.close : phase.retry}
            >
              {phase.error.kind === 'forbidden' ? 'OK' : 'Try again'}
            </Button>
          </>
        ) : (
          <>
            <Button onClick={flow.close} disabled={phase.kind === 'applying'}>
              Cancel
            </Button>
            {optionsChanged ? (
              <Button variant="contained" onClick={checkAgain} disabled={!!timeoutError}>
                Check again with these options
              </Button>
            ) : (
              <Button
                variant="contained"
                color={isStart ? 'warning' : 'primary'}
                onClick={flow.apply}
                disabled={
                  !data || phase.kind === 'applying' || (isStart && (!ack || !!plan?.error))
                }
                startIcon={
                  phase.kind === 'applying' ? (
                    <CircularProgress size={16} color="inherit" />
                  ) : isStart ? (
                    <Icon icon="mdi:rocket-launch-outline" />
                  ) : undefined
                }
              >
                {isStart ? 'Start upgrade' : 'Save settings'}
              </Button>
            )}
          </>
        )}
      </DialogActions>
    </Dialog>
  );
}
