/*
 * Delete a bridge, a network, a test or a firewall rule: what goes away,
 * how risky it is, and the request.
 */

import { Icon } from '@iconify/react';
import {
  Alert,
  Button,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  Stack,
  Typography,
} from '@mui/material';
import { useSnackbar } from 'notistack';
import React from 'react';
import { deleteNetworkObject } from '../../api/networkApi';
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
  const run = async () => {
    setBusy(true);
    setError(null);
    try {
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
          {request.blocked ? (
            <Alert severity="info">{request.blocked}</Alert>
          ) : (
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
            </>
          )}
          {error && <Alert severity="error">{error}</Alert>}
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={props.onClose} disabled={busy}>
          {request.blocked ? 'Close' : 'Cancel'}
        </Button>
        {!request.blocked && (
          <Button
            variant="contained"
            color="error"
            onClick={run}
            disabled={busy}
            startIcon={busy ? <CircularProgress size={16} color="inherit" /> : undefined}
          >
            Delete
          </Button>
        )}
      </DialogActions>
    </Dialog>
  );
}
