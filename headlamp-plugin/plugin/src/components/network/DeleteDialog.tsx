/*
 * Delete a bridge, a network, a test or a firewall rule: what goes away,
 * how risky it is, and the request.
 */

import { Icon } from '@iconify/react';
import {
  Alert,
  AlertTitle,
  Box,
  Button,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  Stack,
  TextField,
  Typography,
} from '@mui/material';
import { useSnackbar } from 'notistack';
import React from 'react';
import { deleteNetworkObject } from '../../api/networkApi';
import { BridgeUse, isInUse } from '../../model/bridgeUse';
import { classifyError } from '../../model/errors';
import { Risk } from '../../model/networkRisk';
import { NetworkResource } from '../../model/networkTypes';
import { VipNotice } from '../../model/networkVip';
import { VipNotices } from './NetworkReview';

export interface DeleteRequest {
  resource: NetworkResource;
  name: string;
  what: 'bridge' | 'network' | 'test' | 'firewall rule';
  /** What deleting does, in sentences. */
  consequences: string[];
  risk?: Risk;
  /** What happens to the API address on the control planes. */
  vip?: VipNotice[];
  /** Why it cannot be deleted now. */
  blocked?: string;
  /** A bridge: what uses it, asked when the dialog opens and again before the delete is sent. */
  check?: () => Promise<BridgeUse>;
  /** The operator keeps a deleted bridge that something uses: a list the user may not read is no risk. */
  operatorHolds?: boolean;
  /** The name has to be typed to confirm. */
  typed?: boolean;
}

/** What uses the bridge, at most this many names of a kind. */
const NAMED = 10;

function UseList({ use }: { use: BridgeUse }) {
  const kinds: [string, string[]][] = [
    ['Networks', use.networks],
    ['NetworkAttachmentDefinitions that k4all did not make', use.attachments],
    ['Virtual machines', use.machines],
    ['Pods', use.pods],
  ];
  return (
    <Alert severity="warning">
      <AlertTitle>The bridge is in use</AlertTitle>
      Without it their interface is dead, and it does not come back with the bridge. Delete them, or
      take them off the bridge, first.
      <Box component="ul" sx={{ m: 0, mt: 1, pl: 2.5 }}>
        {kinds
          .filter(([, names]) => names.length > 0)
          .map(([kind, names]) => (
            <li key={kind}>
              {kind}: {names.slice(0, NAMED).join(', ')}
              {names.length > NAMED && ` and ${names.length - NAMED} more`}
            </li>
          ))}
      </Box>
    </Alert>
  );
}

export function DeleteDialog(props: {
  request: DeleteRequest;
  onClose: () => void;
  onDeleted: () => void;
}) {
  const { request } = props;
  const { enqueueSnackbar } = useSnackbar();
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);
  const [use, setUse] = React.useState<BridgeUse | null>(null);
  const [typed, setTyped] = React.useState('');
  const { check } = request;
  React.useEffect(() => {
    let gone = false;
    check?.().then(u => !gone && setUse(u));
    return () => {
      gone = true;
    };
    // the dialog is made anew for each request
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  /** Nothing uses it, as far as the lists say; one that could not be read stops only an operator that does not look itself. */
  const free = (u: BridgeUse) =>
    !isInUse(u) && (u.unread.length === 0 || request.operatorHolds === true);
  const stopped = !!request.blocked || (!!use && !free(use));
  const run = async () => {
    setBusy(true);
    setError(null);
    try {
      if (check) {
        const now = await check();
        setUse(now);
        if (!free(now)) {
          setBusy(false);
          return;
        }
      }
      await deleteNetworkObject(request.resource, request.name);
      enqueueSnackbar(`${request.name} is deleted.`, { variant: 'success' });
      props.onDeleted();
    } catch (err) {
      const c = classifyError(err);
      setError(`${c.hint} ${c.message}`);
      setBusy(false);
    }
  };
  return (
    <Dialog open onClose={busy ? undefined : props.onClose} maxWidth="sm" fullWidth>
      <DialogTitle>
        Delete {request.what} {request.name}?
      </DialogTitle>
      <DialogContent dividers>
        <Stack spacing={2}>
          {request.blocked && <Alert severity="info">{request.blocked}</Alert>}
          {use && isInUse(use) && <UseList use={use} />}
          {use && use.unread.length > 0 && (
            <Alert severity="warning">
              Could not read the {use.unread.join(' and the ')}, so what uses the bridge is not
              known.{' '}
              {request.operatorHolds
                ? 'k4all-operator looks itself, and keeps the bridge while something uses it.'
                : 'Ask someone who can read them to delete the bridge.'}
            </Alert>
          )}
          {!stopped && (
            <>
              {request.consequences.map(c => (
                <Typography variant="body2" key={c}>
                  {c}
                </Typography>
              ))}
              {request.risk && (
                <Alert
                  severity={request.risk.risky ? 'warning' : 'success'}
                  icon={
                    <Icon
                      icon={
                        request.risk.risky ? 'mdi:shield-alert-outline' : 'mdi:shield-check-outline'
                      }
                    />
                  }
                >
                  {request.risk.line}
                  {request.risk.risky &&
                    ' A delete cannot be undone by the confirmation timer: there is nothing left to put back. Each node still rolls itself back if it loses its gateway or the API server, and the nodes change one at a time.'}
                </Alert>
              )}
              <VipNotices notices={request.vip} />
              {request.typed && (
                <TextField
                  label={`Type ${request.name} to confirm`}
                  value={typed}
                  onChange={e => setTyped(e.target.value)}
                  inputProps={{ spellCheck: false, autoComplete: 'off' }}
                  size="small"
                />
              )}
            </>
          )}
          {error && <Alert severity="error">{error}</Alert>}
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={props.onClose} disabled={busy}>
          {stopped ? 'Close' : 'Cancel'}
        </Button>
        {!stopped && (
          <Button
            variant="contained"
            color="error"
            onClick={run}
            disabled={busy || (!!check && !use) || (request.typed && typed !== request.name)}
            startIcon={busy ? <CircularProgress size={16} color="inherit" /> : undefined}
          >
            Delete
          </Button>
        )}
      </DialogActions>
    </Dialog>
  );
}
