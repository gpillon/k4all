/*
 * "Keep the change, or it is undone": the banner on every tab of the
 * Network page (and, small, on the Overview) while a bridge or a network
 * waits for its confirmation. The countdown runs to the operator's
 * deadline. If the change cut the admin off from this dashboard, nobody can
 * click, and the operator undoes it: that is the point.
 */

import { Icon } from '@iconify/react';
import { Router } from '@kinvolk/headlamp-plugin/lib';
import { ApiProxy } from '@kinvolk/headlamp-plugin/lib';
import { Alert, AlertTitle, Box, Button, CircularProgress, Stack, Typography } from '@mui/material';
import { useSnackbar } from 'notistack';
import React from 'react';
import { useHistory } from 'react-router-dom';
import { Polled, usePolled } from '../../api/clusterObjects';
import { confirmNetworkChange, NETWORK_PATHS, undoNetworkChange } from '../../api/networkApi';
import { classifyError } from '../../model/errors';
import { countdownText, PendingChange, pendingChanges } from '../../model/network';
import { ClusterNetworkObject, NetworkBridgeObject } from '../../model/networkTypes';

export function useTick(ms: number): number {
  const [now, setNow] = React.useState(() => Date.now());
  React.useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), ms);
    return () => clearInterval(id);
  }, [ms]);
  return now;
}

function ChangeBanner(props: { change: PendingChange; canEdit: boolean; onDone: () => void }) {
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

  if (change.state === 'Applying') {
    return (
      <Alert severity="info" icon={<CircularProgress size={18} thickness={5} color="inherit" />}>
        <AlertTitle sx={{ mb: 0 }}>{subject}: the change is going to the nodes</AlertTitle>
        One node at a time. When it is on the nodes, this page asks you to keep it; the time to
        answer starts then.
      </Alert>
    );
  }
  const left = change.remainingMs;
  return (
    <Alert
      severity="warning"
      icon={<Icon icon="mdi:timer-sand" />}
      sx={{ alignItems: 'center', '& .MuiAlert-message': { flex: 1 } }}
    >
      <Stack
        direction={{ xs: 'column', md: 'row' }}
        spacing={2}
        alignItems={{ md: 'center' }}
        justifyContent="space-between"
      >
        <Box>
          <AlertTitle sx={{ mb: 0.25 }}>{subject}: keep this change?</AlertTitle>
          <Typography variant="body2">
            {change.phase === 'Failed' || change.phase === 'RolledBack'
              ? 'The change failed on a node. '
              : 'The change is on the nodes and this page still reaches the cluster. '}
            {left === undefined
              ? 'If nobody confirms, k4all-operator undoes it.'
              : change.neverConfirmed
              ? 'If nobody confirms in time, k4all-operator deletes it.'
              : 'If nobody confirms in time, k4all-operator puts the last confirmed settings back.'}
          </Typography>
        </Box>
        <Stack direction="row" spacing={1.5} alignItems="center" sx={{ flexShrink: 0 }}>
          {left !== undefined && (
            <Box
              role="timer"
              aria-label={`${countdownText(left)} left to confirm ${subject}`}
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
            disabled={!props.canEdit || busy !== null || change.generation === undefined}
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

/** The banners of the Network page: one per change that waits or is on its way. */
export function ConfirmBanner(props: {
  bridges: NetworkBridgeObject[];
  networks: ClusterNetworkObject[];
  canEdit: boolean;
  onDone: () => void;
  /** For tests: the time, instead of a clock that ticks. */
  now?: number;
}) {
  const tick = useTick(1000);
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
          canEdit={props.canEdit}
          onDone={props.onDone}
        />
      ))}
    </Stack>
  );
}

async function list<T>(path: string): Promise<T[]> {
  const body = (await ApiProxy.request(path)) as { items?: T[] };
  return body?.items ?? [];
}

/** The small notice of the Overview: a network change waits, with the way to the page. */
export function ConfirmNotice() {
  const history = useHistory();
  const bridges: Polled<NetworkBridgeObject[]> = usePolled(
    'network-notice-bridges',
    () => list<NetworkBridgeObject>(NETWORK_PATHS.networkbridges),
    [],
    10000
  );
  const networks: Polled<ClusterNetworkObject[]> = usePolled(
    'network-notice-networks',
    () => list<ClusterNetworkObject>(NETWORK_PATHS.clusternetworks),
    [],
    10000
  );
  const now = useTick(1000);
  const waiting = pendingChanges(bridges.value ?? [], networks.value ?? [], now).filter(
    p => p.state === 'Waiting'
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
