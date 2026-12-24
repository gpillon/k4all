/*
 * The cold switch of the CNI (ClusterConfig status.cniSwitch): the report,
 * the approval, the progress. Shown only when a switch is asked for.
 */

import {
  Alert,
  AlertTitle,
  Box,
  Button,
  Checkbox,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  FormControlLabel,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableRow,
  Typography,
} from '@mui/material';
import React from 'react';
import { approveCniSwitch } from '../../api/k4allApi';
import {
  approvalCovers,
  canPutBack,
  findingsOf,
  kindsToAccept,
  parseSwitchApproval,
  SwitchApproval,
  switchMinutes,
  switchPhaseLabel,
  switchStage,
} from '../../model/cni';
import { Tone } from '../../model/components';
import { classifyError } from '../../model/errors';
import {
  ClusterConfigObject,
  CNI_SWITCH_APPROVED_ANNOTATION,
  CNISwitchStatus,
  Finding,
} from '../../model/types';
import { Mono, Panel, TonePill } from '../common/ui';

function objectName(f: Finding): string {
  const o = f.object;
  return o?.name ? `${o.kind} ${o.namespace ? `${o.namespace}/` : ''}${o.name}` : '';
}

function FindingText({ finding }: { finding: Finding }) {
  return (
    <Typography variant="body2" component="div">
      {[objectName(finding), finding.message].filter(Boolean).join(': ') || finding.kind}
    </Typography>
  );
}

function FindingGroup(props: { title: string; findings: Finding[] }) {
  if (props.findings.length === 0) {
    return null;
  }
  return (
    <Box>
      <Typography variant="body2" sx={{ fontWeight: 600 }}>
        {props.title}
      </Typography>
      {props.findings.map((f, i) => (
        <Stack key={i} direction="row" spacing={1} sx={{ mt: 0.5 }}>
          <Mono>{f.kind}</Mono>
          <FindingText finding={f} />
        </Stack>
      ))}
    </Box>
  );
}

/** What stops, and one box per kind of thing the switch disrupts. */
function ApproveDialog(props: {
  name: string;
  view: CNISwitchStatus;
  onClose: () => void;
  approve: (name: string, approval: SwitchApproval) => Promise<unknown>;
}) {
  const { view } = props;
  const kinds = kindsToAccept(view);
  const [accepted, setAccepted] = React.useState<string[]>([]);
  const [sending, setSending] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);
  const to = view.to ?? '';
  const send = async () => {
    setSending(true);
    setError(null);
    try {
      await props.approve(props.name, { to, accept: kinds });
      props.onClose();
    } catch (err) {
      setError(classifyError(err).message);
      setSending(false);
    }
  };
  return (
    <Dialog open onClose={sending ? undefined : props.onClose} maxWidth="sm" fullWidth>
      <DialogTitle>
        Stop the cluster and switch from {view.from} to {to}
      </DialogTitle>
      <DialogContent>
        <Alert severity="error" sx={{ mb: 2 }}>
          <AlertTitle>This stops the whole cluster</AlertTitle>
          <Box component="ul" sx={{ m: 0, pl: 2.5 }}>
            <li>Every pod stops and gets a new address.</li>
            <li>Every node is cleaned and rebooted.</li>
            <li>NetworkPolicy and Ingress do not work until the switch is done.</li>
            <li>This console stops too.</li>
            <li>
              Virtual machines that still run shut down with their node. Better: shut them down
              yourself first.
            </li>
          </Box>
        </Alert>
        <Stack spacing={1}>
          {kinds.map(kind => (
            <FormControlLabel
              key={kind}
              sx={{ alignItems: 'flex-start' }}
              control={
                <Checkbox
                  sx={{ pt: 0 }}
                  checked={accepted.includes(kind)}
                  disabled={sending}
                  onChange={(_, on) =>
                    setAccepted(list => (on ? [...list, kind] : list.filter(k => k !== kind)))
                  }
                  inputProps={{ 'aria-label': `Accept ${kind}` }}
                />
              }
              label={
                <Box>
                  <Mono>{kind}</Mono>
                  {findingsOf(view, 'Disrupts')
                    .filter(f => f.kind === kind)
                    .map((f, i) => (
                      <FindingText key={i} finding={f} />
                    ))}
                </Box>
              }
            />
          ))}
        </Stack>
        {error && (
          <Alert severity="error" sx={{ mt: 2 }}>
            {error}
          </Alert>
        )}
      </DialogContent>
      <DialogActions>
        <Button onClick={props.onClose} disabled={sending}>
          Cancel
        </Button>
        <Button
          color="error"
          variant="contained"
          disabled={sending || !to || !kinds.every(k => accepted.includes(k))}
          onClick={send}
        >
          Stop the cluster and switch
        </Button>
      </DialogActions>
    </Dialog>
  );
}

function toneOf(view: CNISwitchStatus): Tone {
  if (view.stalled) {
    return 'warning';
  }
  switch (switchStage(view.phase)) {
    case 'done':
      return 'success';
    case 'work':
      return 'info';
    default:
      return 'warning';
  }
}

export function CniSwitchPanel(props: {
  cc: ClusterConfigObject;
  view: CNISwitchStatus;
  disabled: boolean;
  /** Puts the type back in the draft; absent when the draft has it already. */
  onPutBack?: (type: string) => void;
  approve?: (name: string, approval: SwitchApproval) => Promise<unknown>;
}) {
  const { cc, view, disabled, onPutBack } = props;
  const [open, setOpen] = React.useState(false);
  const stage = switchStage(view.phase);
  const blocks = findingsOf(view, 'Blocks');
  const approved = approvalCovers(
    parseSwitchApproval(cc.metadata.annotations?.[CNI_SWITCH_APPROVED_ANNOTATION]),
    view
  );
  // The report of an older request: the operator has not looked at the new type yet.
  const current = cc.spec?.networking?.cni?.type === view.to;
  const canApprove = stage === 'approval' && current && blocks.length === 0;
  const minutes = switchMinutes(view);
  return (
    <Panel
      title={`CNI switch: ${view.from ?? '?'} to ${view.to ?? '?'}`}
      icon="mdi:swap-horizontal"
      action={
        <TonePill
          tone={toneOf(view)}
          busy={stage === 'work' && !view.stalled}
          label={switchPhaseLabel(view)}
        />
      }
    >
      <Stack spacing={1.5}>
        {view.stalled ? (
          <Alert severity="warning">
            <AlertTitle>The switch stands still{view.reason ? `: ${view.reason}` : ''}</AlertTitle>
            {view.message}
          </Alert>
        ) : (
          view.message && <Typography variant="body2">{view.message}</Typography>
        )}
        {stage === 'done' && minutes !== undefined && (
          <Typography variant="body2">
            It took {minutes} minute{minutes === 1 ? '' : 's'}.
          </Typography>
        )}
        {stage === 'work' && (
          <Typography variant="body2" color="text.secondary">
            This console stops with the cluster. To follow the switch then, run this on a control
            plane:{' '}
            <Mono>
              kubectl get clusterconfig {cc.metadata.name} -o jsonpath=&apos;
              {'{.status.cniSwitch}'}&apos;
            </Mono>
          </Typography>
        )}
        <FindingGroup title="It cannot start because of" findings={blocks} />
        <FindingGroup
          title={stage === 'done' ? 'What it disrupted' : 'What it disrupts'}
          findings={findingsOf(view, 'Disrupts')}
        />
        <FindingGroup title="Good to know" findings={findingsOf(view, 'Info')} />
        {(view.nodes ?? []).length > 0 && (
          <Table size="small" aria-label="Nodes of the CNI switch">
            <TableHead>
              <TableRow>
                <TableCell>Node</TableCell>
                <TableCell>Step</TableCell>
                <TableCell>Message</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {view.nodes!.map(n => (
                <TableRow key={n.name}>
                  <TableCell>{n.name}</TableCell>
                  <TableCell>{n.step}</TableCell>
                  <TableCell>{n.message}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
        {canApprove && approved && (
          <Alert severity="info">Approved. k4all-operator starts the switch.</Alert>
        )}
        <Stack direction="row" spacing={1}>
          {canPutBack(view) && onPutBack && (
            <Button
              variant="outlined"
              size="small"
              disabled={disabled}
              onClick={() => onPutBack(view.from!)}
            >
              Put the type back to {view.from}
            </Button>
          )}
          {canApprove && !approved && (
            <Button
              variant="contained"
              color="error"
              size="small"
              disabled={disabled}
              onClick={() => setOpen(true)}
            >
              Approve the switch…
            </Button>
          )}
        </Stack>
      </Stack>
      {open && canApprove && (
        <ApproveDialog
          name={cc.metadata.name}
          view={view}
          onClose={() => setOpen(false)}
          approve={props.approve ?? approveCniSwitch}
        />
      )}
    </Panel>
  );
}
