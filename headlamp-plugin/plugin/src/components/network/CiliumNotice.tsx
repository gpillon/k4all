/*
 * A bridge that waits for a Cilium k4all does not manage: the bridge is to
 * take the nodes' address, and Cilium must name it among its devices
 * first. k4all cannot do that here, so the notice says how, and the admin
 * says it is done with "I added it to Cilium's devices", after a dialog
 * that says what is declared. The operator then moves the address.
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
  Typography,
} from '@mui/material';
import { useSnackbar } from 'notistack';
import React from 'react';
import { declareCiliumDevice } from '../../api/networkApi';
import { classifyError } from '../../model/errors';
import { ciliumSteps, CiliumWait, ciliumWaits } from '../../model/networkCilium';
import { NetworkPageData } from './pageData';
import { CopyBlock } from './parts';

function listText(items: string[]): string {
  return items.length < 2
    ? items.join('')
    : `${items.slice(0, -1).join(', ')} and ${items[items.length - 1]}`;
}

/** The confirmation: what the admin declares, and what follows. */
function DeclareDialog(props: {
  wait: CiliumWait;
  namespace: string;
  busy: boolean;
  onCancel: () => void;
  onConfirm: () => void;
}) {
  const { wait } = props;
  return (
    <Dialog open onClose={props.busy ? undefined : props.onCancel} maxWidth="sm" fullWidth>
      <DialogTitle>Cilium names {wait.bridge} among its devices?</DialogTitle>
      <DialogContent dividers>
        <Stack spacing={1.5}>
          <Typography variant="body2">You declare that:</Typography>
          <Stack component="ul" spacing={0.5} sx={{ m: 0, pl: 2.5 }}>
            <Typography component="li" variant="body2">
              the devices of Cilium ({props.namespace}/cilium-config) name {wait.bridge};
            </Typography>
            <Typography component="li" variant="body2">
              the Cilium agent of every node restarted after that, on {listText(wait.nodes)} too.
            </Typography>
          </Stack>
          <Typography variant="body2">
            k4all-operator checks what it can read of this (cilium-config, and when the agents
            started), then moves the node's address onto {wait.bridge}, one node at a time.
          </Typography>
          <Alert severity="warning" icon={<Icon icon="mdi:alert-outline" />}>
            If Cilium does not know the bridge, its agent on the node finds no device at its next
            restart and stops: the pods there lose their network until {wait.bridge} is among
            Cilium's devices.
          </Alert>
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={props.onCancel} disabled={props.busy}>
          Cancel
        </Button>
        <Button
          variant="contained"
          onClick={props.onConfirm}
          disabled={props.busy}
          startIcon={props.busy ? <CircularProgress size={16} color="inherit" /> : undefined}
        >
          It is among Cilium's devices
        </Button>
      </DialogActions>
    </Dialog>
  );
}

function WaitNotice(props: {
  wait: CiliumWait;
  namespace: string;
  canEdit: boolean;
  onDone: () => void;
}) {
  const { wait } = props;
  const { enqueueSnackbar } = useSnackbar();
  const [asking, setAsking] = React.useState(false);
  const [busy, setBusy] = React.useState(false);
  const declare = () => {
    setBusy(true);
    declareCiliumDevice(wait.bridge)
      .then(
        () => {
          enqueueSnackbar(
            `Bridge ${wait.bridge}: said. k4all-operator checks it, then moves the nodes' address.`,
            { variant: 'success' }
          );
          setAsking(false);
        },
        err =>
          enqueueSnackbar(`Bridge ${wait.bridge}: ${classifyError(err).message}`, {
            variant: 'error',
          })
      )
      .then(() => {
        setBusy(false);
        props.onDone();
      });
  };
  return (
    <Alert
      severity="info"
      icon={<Icon icon="mdi:timer-sand" />}
      sx={{ '& .MuiAlert-message': { flex: 1, minWidth: 0 } }}
      role="region"
      aria-label={`Bridge ${wait.bridge} waits for Cilium`}
    >
      <AlertTitle>
        Bridge {wait.bridge} waits for Cilium on {listText(wait.nodes)}
      </AlertTitle>
      {wait.declared ? (
        <Typography variant="body2">
          You said that Cilium names {wait.bridge} among its devices. k4all-operator moves the
          node's address onto it when it finds nothing against that; while the bridge waits, its
          message says what is missing.
        </Typography>
      ) : (
        <Stack spacing={1}>
          <Typography variant="body2">
            The bridge is to take the node's address, and Cilium must name it among its devices
            first. k4all does not manage Cilium on this cluster, so it cannot add the bridge itself:
            the node keeps its address where it is until you do it.
          </Typography>
          <Stack component="ol" spacing={1} sx={{ m: 0, pl: 2.5 }}>
            {ciliumSteps(wait.bridge, props.namespace).map(step => (
              <Box component="li" key={step.text}>
                <Typography variant="body2">{step.text}</Typography>
                {step.command && (
                  <Box sx={{ mt: 0.5 }}>
                    <CopyBlock label="Command" text={step.command} />
                  </Box>
                )}
              </Box>
            ))}
          </Stack>
          <Box>
            <Button
              variant="outlined"
              size="small"
              disabled={!props.canEdit}
              onClick={() => setAsking(true)}
              startIcon={<Icon icon="mdi:check" />}
            >
              I added it to Cilium's devices
            </Button>
          </Box>
        </Stack>
      )}
      {wait.message && (
        <Typography
          variant="caption"
          color="text.secondary"
          component="div"
          sx={{ mt: 1, wordBreak: 'break-word' }}
        >
          k4all-operator: {wait.message}
        </Typography>
      )}
      {asking && (
        <DeclareDialog
          wait={wait}
          namespace={props.namespace}
          busy={busy}
          onCancel={() => setAsking(false)}
          onConfirm={declare}
        />
      )}
    </Alert>
  );
}

/** One notice per bridge that waits for a Cilium k4all does not manage; nothing otherwise. */
export function CiliumNotice(props: { data: NetworkPageData }) {
  const { data } = props;
  const waits = ciliumWaits(data.bridges, data.cilium);
  if (waits.length === 0 || !data.cilium) {
    return null;
  }
  return (
    <Stack spacing={1.5} sx={{ mb: 2 }}>
      {waits.map(wait => (
        <WaitNotice
          key={wait.bridge}
          wait={wait}
          namespace={data.cilium!.namespace}
          canEdit={data.canEdit}
          onDone={data.refresh}
        />
      ))}
    </Stack>
  );
}
