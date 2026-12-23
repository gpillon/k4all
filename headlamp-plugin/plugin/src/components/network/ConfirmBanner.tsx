/*
 * "Keep the change, or it is undone": the banner on every tab of the
 * Network page (and, small, on the Overview) while a bridge or a network
 * waits for its confirmation. The countdown runs to the operator's
 * deadline; so it does when the rollout stopped before every node had the
 * change, and is undone unless it goes on. If the change cut the admin off from this dashboard, nobody can
 * click, and the operator undoes it: that is the point.
 */

import { Icon } from '@iconify/react';
import { Router } from '@kinvolk/headlamp-plugin/lib';
import { Alert, AlertTitle, Box, Button, CircularProgress, Stack, Typography } from '@mui/material';
import { useSnackbar } from 'notistack';
import React from 'react';
import { useHistory } from 'react-router-dom';
import { useNow } from '../../api/clock';
import {
  confirmNetworkChange,
  undoNetworkChange,
  useWaitingNetworkLists,
} from '../../api/networkApi';
import { classifyError } from '../../model/errors';
import {
  ciliumProgress,
  countdownText,
  PendingChange,
  pendingChanges,
  Rollout,
} from '../../model/network';
import { CiliumInfo } from '../../model/networkCilium';
import { ClusterNetworkObject, NetworkBridgeObject } from '../../model/networkTypes';

/**
 * What the rollout does with Cilium before a node's address moves. Where
 * k4all does not manage Cilium, what the bridge waits for is in
 * CiliumNotice, with the steps.
 */
function CiliumLines(props: { rollout: Rollout; cilium?: CiliumInfo }) {
  const { restarting, waits } = ciliumProgress(props.rollout);
  return (
    <>
      {restarting.length > 0 && (
        <Typography variant="body2">
          k4all restarts the Cilium agent of {restarting.join(', ')}, so that Cilium knows the
          bridge. The node's address moves once the agent is ready.
        </Typography>
      )}
      {props.cilium?.managed !== false &&
        waits.map(line => (
          <Typography key={line} variant="body2" sx={{ wordBreak: 'break-word' }}>
            {line}
          </Typography>
        ))}
    </>
  );
}

function ChangeBanner(props: {
  change: PendingChange;
  cilium?: CiliumInfo;
  canEdit: boolean;
  onDone: () => void;
}) {
  const { change } = props;
  const { enqueueSnackbar } = useSnackbar();
  const [busy, setBusy] = React.useState<'keep' | 'undo' | null>(null);
  const subject = `${change.what} ${change.name}`;

  const run = (kind: 'keep' | 'undo') => {
    setBusy(kind);
    const done =
      kind === 'keep'
        ? confirmNetworkChange(change.resource, change.name, change.generation ?? 0).then(
            () => `${subject}: the change is kept.`
          )
        : undoNetworkChange(change.resource, change.name).then(what =>
            what === 'deleted'
              ? `${subject} was never confirmed: it is deleted.`
              : what === 'restored'
              ? `${subject}: the last confirmed settings are back. k4all-operator is applying them.`
              : `${subject}: there was nothing to undo.`
          );
    done
      .then(
        message => enqueueSnackbar(message, { variant: 'success' }),
        err => enqueueSnackbar(`${subject}: ${classifyError(err).message}`, { variant: 'error' })
      )
      .then(() => {
        setBusy(null);
        props.onDone();
      });
  };

  if (change.state === 'Reverting') {
    return <RevertingBanner change={change} />;
  }
  // Rolling out: nothing to keep yet (the timer starts when the change is on
  // the nodes), but it can be undone at once.
  const rollingOut = change.state === 'Applying';
  const stopped = change.state === 'Stopped';
  const rollout = change.rollout;
  const left = change.remainingMs;
  return (
    <Alert
      severity={rollingOut ? 'info' : 'warning'}
      icon={
        rollingOut ? (
          <CircularProgress size={18} thickness={5} color="inherit" />
        ) : (
          <Icon icon="mdi:timer-sand" />
        )
      }
      sx={{ alignItems: 'center', '& .MuiAlert-message': { flex: 1 } }}
    >
      <Stack
        direction={{ xs: 'column', md: 'row' }}
        spacing={2}
        alignItems={{ md: 'center' }}
        justifyContent="space-between"
      >
        {rollingOut ? (
          <Box>
            <AlertTitle sx={{ mb: 0.25 }}>{subject}: the change is going to the nodes</AlertTitle>
            <Typography variant="body2">
              One node at a time. When it is on the nodes, this page asks you to keep it; the time
              to answer starts then.
            </Typography>
            {rollout && rollout.total > 0 && (
              <Typography variant="body2" color="text.secondary">
                {rollout.ready} of {rollout.total} nodes done
                {rollout.applying.length > 0 ? ` · now ${rollout.applying.join(', ')}` : ''}
                {rollout.failed.length > 0
                  ? ` · failed on ${rollout.failed.map(f => f.node).join(', ')}`
                  : ''}
              </Typography>
            )}
            {rollout && <CiliumLines rollout={rollout} cilium={props.cilium} />}
            {change.message && (
              <Typography variant="body2" sx={{ wordBreak: 'break-word' }}>
                {change.message}
              </Typography>
            )}
          </Box>
        ) : stopped ? (
          <Box sx={{ minWidth: 0 }}>
            <AlertTitle sx={{ mb: 0.25 }}>{subject}: the change is not on every node</AlertTitle>
            <Typography variant="body2" sx={{ wordBreak: 'break-word' }}>
              {change.message}
            </Typography>
            <Typography variant="body2">
              {change.neverConfirmed
                ? 'Undone, it is deleted.'
                : 'Undone, the last confirmed settings are back.'}{' '}
              Kept, it stays on the nodes that have it, and nothing undoes it any more.
            </Typography>
          </Box>
        ) : (
          <Box>
            <AlertTitle sx={{ mb: 0.25 }}>{subject}: keep this change?</AlertTitle>
            <Typography variant="body2">
              {change.phase === 'Failed' || change.phase === 'RolledBack'
                ? 'The change failed on a node. '
                : 'The change is on the nodes and this page still reaches the cluster. '}
              {change.neverConfirmed
                ? 'If nobody confirms in time, k4all-operator deletes it.'
                : 'If nobody confirms in time, k4all-operator puts the last confirmed settings back.'}
            </Typography>
          </Box>
        )}
        <Stack direction="row" spacing={1.5} alignItems="center" sx={{ flexShrink: 0 }}>
          {!rollingOut && left !== undefined && (
            <Box
              role="timer"
              aria-label={
                stopped
                  ? `${countdownText(left)} left before ${subject} is undone`
                  : `${countdownText(left)} left to confirm ${subject}`
              }
              sx={{
                fontFamily: 'monospace',
                fontSize: '1.5rem',
                fontWeight: 700,
                lineHeight: 1,
                minWidth: 64,
                textAlign: 'right',
              }}
            >
              {countdownText(left)}
            </Box>
          )}
          <Button
            variant="contained"
            color="warning"
            disabled={
              rollingOut || !props.canEdit || busy !== null || change.generation === undefined
            }
            onClick={() => run('keep')}
            startIcon={busy === 'keep' ? <CircularProgress size={16} color="inherit" /> : undefined}
          >
            Keep the change
          </Button>
          <Button
            color="inherit"
            disabled={!props.canEdit || busy !== null}
            onClick={() => run('undo')}
            startIcon={
              busy === 'undo' ? (
                <CircularProgress size={16} color="inherit" />
              ) : (
                <Icon icon="mdi:undo-variant" />
              )
            }
          >
            Undo now
          </Button>
        </Stack>
      </Stack>
    </Alert>
  );
}

/**
 * A change nobody kept, or one that "Undo now" takes back by deleting its
 * object, being undone on the nodes: in progress, nothing to answer. The operator's message says what was undone and which nodes do
 * not have the configuration of before yet.
 */
function RevertingBanner(props: { change: PendingChange }) {
  const { change } = props;
  const subject = `${change.what} ${change.name}`;
  const rollout = change.rollout;
  const removed = change.neverConfirmed || change.deleted;
  return (
    <Alert
      severity="info"
      icon={<CircularProgress size={18} thickness={5} color="inherit" />}
      sx={{ alignItems: 'center', '& .MuiAlert-message': { flex: 1, minWidth: 0 } }}
    >
      <AlertTitle sx={{ mb: 0.25 }}>
        {subject}: {removed ? 'it is being removed' : 'the change is being undone'}
      </AlertTitle>
      <Typography variant="body2">
        {change.deleted
          ? 'The change is being taken back.'
          : change.stopped
          ? 'Its rollout stopped, and did not go on in time.'
          : 'Nobody kept it in time.'}{' '}
        {removed
          ? 'k4all-operator removes it from the nodes, one at a time.'
          : 'k4all-operator puts the last confirmed settings back on the nodes, one at a time.'}
      </Typography>
      {change.message && (
        <Typography variant="body2" color="text.secondary" sx={{ wordBreak: 'break-word' }}>
          {change.message}
        </Typography>
      )}
      {rollout && rollout.failed.length > 0 && (
        <Typography variant="body2" color="error" sx={{ wordBreak: 'break-word' }}>
          Failed on {rollout.failed.map(f => f.node).join(', ')}
        </Typography>
      )}
    </Alert>
  );
}

/** The banners of the Network page: one per change that waits, is on its way, or is being undone. */
export function ConfirmBanner(props: {
  bridges: NetworkBridgeObject[];
  networks: ClusterNetworkObject[];
  cilium?: CiliumInfo;
  canEdit: boolean;
  onDone: () => void;
  /** For tests: the time, instead of a clock that ticks. */
  now?: number;
}) {
  const tick = useNow(1000);
  const pending = pendingChanges(props.bridges, props.networks, props.now ?? tick);
  if (pending.length === 0) {
    return null;
  }
  return (
    <Stack spacing={1} sx={{ mb: 2 }} aria-live="polite">
      {pending.map(change => (
        <ChangeBanner
          key={`${change.resource}/${change.name}`}
          change={change}
          cilium={props.cilium}
          canEdit={props.canEdit}
          onDone={props.onDone}
        />
      ))}
    </Stack>
  );
}

/** The small notice of the Overview: a network change waits, with the way to the page. */
export function ConfirmNotice() {
  const history = useHistory();
  const { bridges, networks } = useWaitingNetworkLists();
  const now = useNow(1000);
  const waiting = pendingChanges(bridges, networks, now).filter(
    p => p.state === 'Waiting' || p.state === 'Stopped'
  );
  if (waiting.length === 0) {
    return null;
  }
  const first = waiting[0];
  return (
    <Alert
      severity="warning"
      icon={<Icon icon="mdi:timer-sand" />}
      action={
        <Button
          color="inherit"
          size="small"
          onClick={() => history.push(Router.createRouteURL('k4all-network'))}
        >
          Network
        </Button>
      }
    >
      {waiting.length === 1
        ? `${first.what} ${first.name}: a network change waits for your confirmation`
        : `${waiting.length} network changes wait for your confirmation`}
      {first.remainingMs !== undefined && ` (${countdownText(first.remainingMs)} left)`}. Without
      it, the change is undone.
    </Alert>
  );
}
