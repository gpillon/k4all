/*
 * The review of a change on the Network page, the same steps as a settings
 * change (server dry run, what changes in words, the YAML diff), plus what
 * a network change needs: how risky it is for the nodes' own connection,
 * what protects the cluster, and "undo automatically unless I confirm".
 *
 *   form --dry run--> review --apply--> saved (the page then asks to keep it)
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
  MenuItem,
  Select,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableRow,
  Typography,
} from '@mui/material';
import { useSnackbar } from 'notistack';
import React from 'react';
import { sendNetworkChange, SentChange, StoredObject } from '../../api/networkApi';
import { ChangeItem } from '../../model/changes';
import { ClassifiedError, classifyError } from '../../model/errors';
import {
  buildNetworkPatch,
  CONFIRM_TIMEOUTS,
  ConfirmTimeout,
  DEFAULT_CONFIRM_TIMEOUT,
  isConfirmTimeout,
  newNetworkObject,
} from '../../model/networkConfirm';
import {
  BridgeNodeStep,
  CILIUM_DEVICE_LINE,
  CILIUM_UNMANAGED_LINE,
  PROTECTIONS,
  Risk,
} from '../../model/networkRisk';
import { NETWORK_API_VERSION, NETWORK_KIND, NetworkResource } from '../../model/networkTypes';
import { VipNotice } from '../../model/networkVip';
import { Issue } from '../../model/validation';
import { ChangeList } from '../review/ReviewDialog';
import { YamlDiff } from '../review/YamlDiff';

type Stored = {
  metadata: {
    name: string;
    generation?: number;
    resourceVersion?: string;
    annotations?: Record<string, string>;
  };
  spec?: unknown;
};

export interface ChangeRequest {
  resource: NetworkResource;
  name: string;
  /** The object as it is; null for a new one. */
  base: Stored | null;
  /** The spec wanted. */
  spec: unknown;
  /** The dialog's title: "Create bridge br-data". */
  title: string;
  items: ChangeItem[];
  /** Bridges and networks: how risky, and the confirm option. Absent: no confirm option. */
  risk?: Risk;
  /** The cluster's CNI is Cilium, and whether k4all manages it. */
  cilium?: 'managed' | 'unmanaged';
  /** What happens to the API address on the control planes whose main address moves. */
  vip?: VipNotice[];
  warnings?: Issue[];
  /** A bridge: what happens on each node. */
  nodes?: BridgeNodeStep[];
}

export type ReviewPhase =
  | { kind: 'idle' }
  | { kind: 'dryRun'; request: ChangeRequest }
  | { kind: 'review'; request: ChangeRequest; result: Stored; current?: StoredObject }
  | { kind: 'applying'; request: ChangeRequest; result: Stored; current?: StoredObject }
  | { kind: 'error'; request: ChangeRequest; error: ClassifiedError };

export interface NetworkSaveFlow {
  phase: ReviewPhase;
  /** Dry-runs the change and opens the review. */
  review: (request: ChangeRequest) => void;
  /** Sends the change; timeout null: no confirmation asked. */
  apply: (timeout: string | null) => void;
  close: () => void;
}

function send(
  request: ChangeRequest,
  timeout: string | null,
  dryRun: boolean
): Promise<SentChange<Stored> | null> {
  return sendNetworkChange<Stored>(
    request.resource,
    request.name,
    request.base,
    request.spec,
    timeout,
    dryRun
  );
}

/** Nothing to send: the spec does not change. */
function isNoop(request: ChangeRequest): boolean {
  return !!request.base && buildNetworkPatch(request.base, request.spec, null).length === 0;
}

/**
 * What is sent, for the review's last panel: built on the object as the dry
 * run read it, as the apply builds it again on its own read.
 */
export function payloadOf(
  request: ChangeRequest,
  timeout: string | null,
  current?: StoredObject
): unknown {
  return request.base
    ? buildNetworkPatch(request.base, request.spec, timeout, current ?? request.base)
    : newNetworkObject(
        NETWORK_API_VERSION,
        NETWORK_KIND[request.resource],
        request.name,
        request.spec,
        timeout
      );
}

export function useNetworkSave(onSaved?: (request: ChangeRequest) => void): NetworkSaveFlow {
  const [phase, setPhaseState] = React.useState<ReviewPhase>({ kind: 'idle' });
  const { enqueueSnackbar } = useSnackbar();
  // Results that arrive after the dialog was closed are dropped.
  const session = React.useRef(0);

  const review = (request: ChangeRequest) => {
    const id = ++session.current;
    const set = (next: ReviewPhase) => {
      if (id === session.current) {
        setPhaseState(next);
      }
    };
    if (isNoop(request)) {
      setPhaseState({ kind: 'idle' });
      enqueueSnackbar('Nothing to save: nothing changed.', { variant: 'info' });
      return;
    }
    set({ kind: 'dryRun', request });
    send(request, request.risk ? DEFAULT_CONFIRM_TIMEOUT : null, true).then(
      sent =>
        sent
          ? set({ kind: 'review', request, result: sent.result, current: sent.current })
          : set({ kind: 'idle' }),
      err => set({ kind: 'error', request, error: classifyError(err) })
    );
  };

  const apply = (timeout: string | null) => {
    if (phase.kind !== 'review') {
      return;
    }
    const id = session.current;
    const { request, result, current } = phase;
    setPhaseState({ kind: 'applying', request, result, current });
    // Read again and built on that read: the review may have been open a while.
    send(request, timeout, false).then(
      () => {
        // The write happened: say so even if the dialog is gone.
        enqueueSnackbar(
          timeout
            ? `${request.name} saved. You will be asked to keep the change when it is on the nodes.`
            : `${request.name} saved. k4all-operator is applying it.`,
          { variant: 'success' }
        );
        onSaved?.(request);
        if (id === session.current) {
          setPhaseState({ kind: 'idle' });
        }
      },
      err => {
        if (id === session.current) {
          setPhaseState({ kind: 'error', request, error: classifyError(err) });
        }
      }
    );
  };

  const close = () => {
    session.current += 1;
    setPhaseState({ kind: 'idle' });
  };

  return { phase, review, apply, close };
}

/** What happens to the cluster's API address, one alert per notice; nothing without any. */
export function VipNotices(props: { notices?: VipNotice[] }) {
  return (
    <>
      {(props.notices ?? []).map(n => (
        <Alert key={n.text} severity={n.severity} icon={<Icon icon="mdi:ip-network-outline" />}>
          <AlertTitle sx={{ mb: 0.5 }}>The cluster's API address</AlertTitle>
          {n.text}
        </Alert>
      ))}
    </>
  );
}

/**
 * The risk line, the Cilium line when the node address moves, the API
 * address of the control planes, and the three protections.
 */
export function SafetyNotes(props: {
  risk: Risk;
  cilium?: ChangeRequest['cilium'];
  vip?: VipNotice[];
}) {
  const { risk } = props;
  return (
    <Stack spacing={1.5}>
      <Alert
        severity={risk.risky ? 'warning' : 'success'}
        icon={<Icon icon={risk.risky ? 'mdi:shield-alert-outline' : 'mdi:shield-check-outline'} />}
      >
        <AlertTitle sx={{ mb: risk.detail ? 0.5 : 0 }}>{risk.line}</AlertTitle>
        {risk.detail && (
          <Typography variant="body2" sx={{ wordBreak: 'break-word' }}>
            {risk.detail.charAt(0).toUpperCase() + risk.detail.slice(1)}
          </Typography>
        )}
        {props.cilium && risk.movesNodeAddress && (
          <Typography variant="body2" sx={{ mt: 0.5 }}>
            {props.cilium === 'unmanaged' ? CILIUM_UNMANAGED_LINE : CILIUM_DEVICE_LINE}
          </Typography>
        )}
      </Alert>
      <VipNotices notices={props.vip} />
      <Box>
        <Typography variant="overline" color="text.secondary">
          What protects the cluster
        </Typography>
        <Stack component="ol" spacing={0.75} sx={{ m: 0, pl: 2.5 }}>
          {PROTECTIONS.map(p => (
            <Typography component="li" variant="body2" key={p.title}>
              <Box component="span" sx={{ fontWeight: 600 }}>
                {p.title}.
              </Box>{' '}
              {p.text}
            </Typography>
          ))}
        </Stack>
      </Box>
    </Stack>
  );
}

const STEP_LOOK: Record<BridgeNodeStep['kind'], { icon: string; word: string; color: string }> = {
  new: { icon: 'mdi:plus-circle-outline', word: 'Gets the bridge', color: 'success.main' },
  change: { icon: 'mdi:swap-horizontal', word: 'Uplink changes', color: 'warning.main' },
  same: { icon: 'mdi:check', word: 'Unchanged', color: 'text.secondary' },
  remove: { icon: 'mdi:minus-circle-outline', word: 'Bridge removed', color: 'warning.main' },
  untouched: { icon: 'mdi:minus', word: 'Not touched', color: 'text.disabled' },
};

/** What a bridge change does on each node: made, rebuilt, removed or not touched. */
export function NodeSteps(props: { steps: BridgeNodeStep[] }) {
  return (
    <Box sx={{ overflowX: 'auto' }}>
      <Table size="small" aria-label="On each node">
        <TableHead>
          <TableRow>
            <TableCell>Node</TableCell>
            <TableCell>Uplink now</TableCell>
            <TableCell>Uplink after</TableCell>
            <TableCell>What happens</TableCell>
          </TableRow>
        </TableHead>
        <TableBody>
          {props.steps.map(step => {
            const look = STEP_LOOK[step.kind];
            return (
              <TableRow
                key={step.node}
                sx={{ opacity: step.kind === 'untouched' ? 0.65 : 1, verticalAlign: 'top' }}
              >
                <TableCell sx={{ whiteSpace: 'nowrap', fontWeight: 600 }}>{step.node}</TableCell>
                <TableCell>{step.before ?? '—'}</TableCell>
                <TableCell>{step.after ?? '—'}</TableCell>
                <TableCell>
                  <Stack direction="row" spacing={0.75} alignItems="center">
                    <Box sx={{ display: 'flex', color: look.color }}>
                      <Icon icon={look.icon} width={16} height={16} />
                    </Box>
                    <Typography variant="body2" sx={{ fontWeight: 600 }}>
                      {look.word}
                    </Typography>
                  </Stack>
                  <Typography
                    variant="body2"
                    color={step.lost.length > 0 ? 'warning.main' : 'text.secondary'}
                  >
                    {step.text}
                  </Typography>
                </TableCell>
              </TableRow>
            );
          })}
        </TableBody>
      </Table>
    </Box>
  );
}

export function NetworkReviewDialog({ flow }: { flow: NetworkSaveFlow }) {
  const { phase } = flow;
  const [confirm, setConfirm] = React.useState(true);
  const [timeout, setTimeoutValue] = React.useState<ConfirmTimeout>(DEFAULT_CONFIRM_TIMEOUT);
  const request = phase.kind === 'idle' ? null : phase.request;
  const reviewing = phase.kind === 'review' || phase.kind === 'applying' ? phase : null;
  const risk = request?.risk;

  React.useEffect(() => {
    if (phase.kind === 'dryRun') {
      setConfirm(true);
      setTimeoutValue(DEFAULT_CONFIRM_TIMEOUT);
    }
  }, [phase.kind]);

  // A risky change cannot go without the confirmation.
  const wantsConfirm = !!risk && (risk.risky || confirm);
  const chosen = wantsConfirm ? timeout : null;
  const minutes = CONFIRM_TIMEOUTS.find(t => t.value === timeout)?.label ?? timeout;

  return (
    <Dialog
      open={phase.kind !== 'idle'}
      onClose={phase.kind === 'applying' ? undefined : flow.close}
      maxWidth="md"
      fullWidth
    >
      <DialogTitle>{request?.title}</DialogTitle>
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
            <AlertTitle>
              {phase.error.kind === 'conflict'
                ? 'Someone changed this while you were editing. Close, open it again and repeat your change.'
                : phase.error.hint}
            </AlertTitle>
            <Typography variant="body2" sx={{ wordBreak: 'break-word' }}>
              {phase.error.message}
            </Typography>
          </Alert>
        )}
        {reviewing && request && (
          <Stack spacing={2.5}>
            {risk && <SafetyNotes risk={risk} cilium={request.cilium} vip={request.vip} />}
            {risk && (
              <Box
                sx={theme => ({
                  p: 1.5,
                  borderRadius: 1.5,
                  border: `1px solid ${theme.palette.divider}`,
                })}
              >
                <Stack direction="row" alignItems="center" flexWrap="wrap" useFlexGap spacing={1}>
                  <FormControlLabel
                    sx={{ mr: 0 }}
                    control={
                      <Checkbox
                        checked={wantsConfirm}
                        disabled={risk.risky || phase.kind === 'applying'}
                        onChange={e => setConfirm(e.target.checked)}
                      />
                    }
                    label="Undo automatically unless I confirm within"
                  />
                  <Select
                    size="small"
                    value={timeout}
                    disabled={!wantsConfirm || phase.kind === 'applying'}
                    onChange={e => {
                      if (isConfirmTimeout(e.target.value)) {
                        setTimeoutValue(e.target.value);
                      }
                    }}
                    inputProps={{ 'aria-label': 'Time to confirm' }}
                  >
                    {CONFIRM_TIMEOUTS.map(t => (
                      <MenuItem key={t.value} value={t.value}>
                        {t.label}
                      </MenuItem>
                    ))}
                  </Select>
                </Stack>
                <Typography variant="body2" color="text.secondary" sx={{ mt: 0.5 }}>
                  {wantsConfirm
                    ? `When the change is on the nodes, this page shows "Keep the change" for ${minutes}. If nobody clicks it, k4all-operator puts everything back as it was.`
                    : 'The change is kept as soon as it is on the nodes. Nothing undoes it if it cuts you off.'}
                  {risk.risky &&
                    " This cannot be turned off for a change that may touch the nodes' main interface."}
                </Typography>
              </Box>
            )}
            <Box>
              <Typography variant="overline" color="text.secondary">
                {request.items.length} change{request.items.length === 1 ? '' : 's'}
              </Typography>
              <ChangeList items={request.items} />
            </Box>
            {request.nodes && request.nodes.length > 0 && (
              <Accordion defaultExpanded disableGutters variant="outlined">
                <AccordionSummary expandIcon={<Icon icon="mdi:chevron-down" />}>
                  <Typography sx={{ fontWeight: 600 }}>
                    On each node ({request.nodes.filter(n => n.kind !== 'untouched').length} of{' '}
                    {request.nodes.length} concerned)
                  </Typography>
                </AccordionSummary>
                <AccordionDetails>
                  <NodeSteps steps={request.nodes} />
                </AccordionDetails>
              </Accordion>
            )}
            {(request.warnings ?? []).length > 0 && (
              <Alert severity="warning">
                {request.warnings!.map(w => (
                  <div key={w.field + w.message}>{w.message}</div>
                ))}
              </Alert>
            )}
            <Accordion defaultExpanded disableGutters variant="outlined">
              <AccordionSummary expandIcon={<Icon icon="mdi:chevron-down" />}>
                <Typography sx={{ fontWeight: 600 }}>Resulting spec (server dry run)</Typography>
              </AccordionSummary>
              <AccordionDetails>
                <YamlDiff before={request.base?.spec ?? {}} after={reviewing.result.spec ?? {}} />
              </AccordionDetails>
            </Accordion>
            <Accordion disableGutters variant="outlined">
              <AccordionSummary expandIcon={<Icon icon="mdi:chevron-down" />}>
                <Typography sx={{ fontWeight: 600 }}>
                  {request.base
                    ? 'JSON Patch sent to the API server'
                    : 'Object sent to the API server'}
                </Typography>
              </AccordionSummary>
              <AccordionDetails>
                <Box
                  component="pre"
                  sx={{ m: 0, fontSize: '0.8rem', overflow: 'auto', maxHeight: 260 }}
                >
                  {JSON.stringify(payloadOf(request, chosen, reviewing.current), null, 2)}
                </Box>
              </AccordionDetails>
            </Accordion>
          </Stack>
        )}
      </DialogContent>
      <DialogActions>
        {phase.kind === 'error' ? (
          <>
            <Button onClick={flow.close}>Close</Button>
            {phase.error.kind !== 'forbidden' && phase.error.kind !== 'conflict' && (
              <Button variant="contained" onClick={() => flow.review(phase.request)}>
                Try again
              </Button>
            )}
          </>
        ) : (
          <>
            <Button onClick={flow.close} disabled={phase.kind === 'applying'}>
              Cancel
            </Button>
            <Button
              variant="contained"
              onClick={() => flow.apply(chosen)}
              disabled={phase.kind !== 'review'}
              startIcon={
                phase.kind === 'applying' ? (
                  <CircularProgress size={16} color="inherit" />
                ) : undefined
              }
            >
              Apply changes
            </Button>
          </>
        )}
      </DialogActions>
    </Dialog>
  );
}
