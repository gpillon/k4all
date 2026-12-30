/*
 * The machines that wait in Cloister, on the Add node page: they started
 * from its boot media and nobody approved them yet. The approval is on
 * Cloister's own page. When the boot server is off, this part says what it
 * is for, and turns it on after a question. An operator without the setting
 * has no such part.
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
import React from 'react';
import { useNow } from '../../api/clock';
import { turnOnBootServer } from '../../api/k4allApi';
import {
  useBootServerServed,
  useCloisterConfig,
  useHosts,
  useMayTurnOn,
} from '../../api/waitingHostsApi';
import { classifyError } from '../../model/errors';
import { ClusterConfigObject, ReleaseManifestObject } from '../../model/types';
import {
  BootServer,
  bootServer,
  cloisterWanted,
  diskWords,
  hostedClusters,
  HostObject,
  hostPath,
  lastSeen,
  machineModel,
  MEDIA_PATH,
  nicWords,
  showsBootServer,
  waitingHosts,
} from '../../model/waitingHosts';
import { clusterURL } from '../common/nav';
import { Mono, Panel } from '../common/ui';

const PURPOSE =
  'With the boot server of Cloister, a new machine starts from one ISO or from the network, and ' +
  'waits here with its hardware until somebody approves it.';
/** Cloister has no other destination for a machine (gpillon/k4all#560 brings this cluster). */
const DESTINATION =
  'Cloister gives an approved machine to a hosted cluster. To add it to this cluster, use one of the ways above.';

/** What runs then, and what the machines need, before anything is turned on. */
function TurnOnDialog(props: {
  name: string;
  hosted: boolean;
  onClose: () => void;
  onDone: (cc: ClusterConfigObject) => void;
}) {
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);
  const turnOn = async () => {
    setBusy(true);
    setError(null);
    try {
      props.onDone(await turnOnBootServer(props.name));
    } catch (err) {
      const c = classifyError(err);
      setError(`${c.hint} ${c.message}`);
      setBusy(false);
    }
  };
  return (
    <Dialog
      open
      onClose={busy ? undefined : props.onClose}
      maxWidth="sm"
      fullWidth
      aria-labelledby="boot-server-on"
    >
      <DialogTitle id="boot-server-on">Turn on the boot server?</DialogTitle>
      <DialogContent dividers>
        <Stack spacing={2}>
          <Typography>
            {props.hosted
              ? 'k4all installs the boot server beside your hosted clusters, which do not change.'
              : 'k4all installs the boot server of Cloister, its list of machines and its page in this dashboard, which restarts for it. No hosted clusters, no Cluster API and no Kamaji.'}{' '}
            It keeps system images on a volume of 5 GiB, so the cluster needs a default
            StorageClass.
          </Typography>
          <Typography>
            New machines must reach the nodes of this cluster at port <Mono>30443</Mono>, and to
            start from the network at port <Mono>30080</Mono> too.
          </Typography>
          <Typography>
            Nothing is installed on a machine, and nothing on it is erased, before somebody approves
            it in Cloister. {DESTINATION}
          </Typography>
          {error && <Alert severity="error">{error}</Alert>}
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={props.onClose} disabled={busy}>
          Cancel
        </Button>
        <Button variant="contained" onClick={turnOn} disabled={busy}>
          Turn it on
        </Button>
      </DialogActions>
    </Dialog>
  );
}

function Facts(props: { label: string; values: string[] }) {
  return (
    <Typography variant="body2" sx={{ wordBreak: 'break-word' }}>
      <Box component="span" sx={{ color: 'text.secondary' }}>
        {props.label}:
      </Box>{' '}
      {props.values.join('; ') || 'not reported'}
    </Typography>
  );
}

function Machine({ host: h, now }: { host: HostObject; now: number }) {
  const inventory = h.status?.inventory;
  return (
    <Box
      component="li"
      sx={{ py: 1.5, borderTop: '1px solid', borderColor: 'divider', listStyle: 'none' }}
    >
      <Stack
        direction={{ xs: 'column', sm: 'row' }}
        spacing={1.5}
        alignItems={{ xs: 'flex-start', sm: 'center' }}
      >
        <Box sx={{ flex: 1, minWidth: 0 }}>
          <b>{machineModel(h) || h.metadata.name}</b>
          <Facts
            label="Serial number"
            values={inventory?.serialNumber ? [inventory.serialNumber] : []}
          />
          <Facts label="Network cards" values={(inventory?.nics ?? []).map(nicWords)} />
          <Facts label="Disks" values={(inventory?.disks ?? []).map(diskWords)} />
          <Facts label="Last seen" values={[lastSeen(h, now)]} />
        </Box>
        <Button
          size="small"
          href={clusterURL(hostPath(h.metadata.name))}
          aria-label={`Review in Cloister: ${h.metadata.name}`}
        >
          Review in Cloister
        </Button>
      </Stack>
    </Box>
  );
}

function Machines({ hosts }: { hosts: HostObject[] }) {
  const now = useNow(10000);
  return (
    <Box component="ul" aria-label="Machines that wait" sx={{ m: 0, p: 0 }}>
      {hosts.map(h => (
        <Machine key={h.metadata.uid ?? h.metadata.name} host={h} now={now} />
      ))}
    </Box>
  );
}

const NoAnswer = () => (
  <Alert severity="warning">
    The cluster does not say which machines wait. This page asks again every few seconds.
  </Alert>
);

const NoRight = () => (
  <Alert severity="info">
    <AlertTitle>Your user may not see the machines that wait</AlertTitle>
    It has no right to read the objects of Cloister (<Mono>cloister.magesgate.com</Mono>), so this
    page does not know whether there are any. Ask an administrator of the cluster.
  </Alert>
);

function Off(props: { cc: ClusterConfigObject; onDone: (cc: ClusterConfigObject) => void }) {
  const may = useMayTurnOn(true);
  const [ask, setAsk] = React.useState(false);
  return (
    <Stack spacing={2} alignItems="flex-start">
      <Typography>{PURPOSE} It is off.</Typography>
      {may === false ? (
        <Typography color="text.secondary">
          Your user may not change the settings of the cluster: an administrator can turn it on.
        </Typography>
      ) : (
        <Button variant="outlined" onClick={() => setAsk(true)} disabled={may === null}>
          Turn on the boot server
        </Button>
      )}
      {ask && (
        <TurnOnDialog
          name={props.cc.metadata.name}
          hosted={hostedClusters(props.cc)}
          onClose={() => setAsk(false)}
          onDone={props.onDone}
        />
      )}
    </Stack>
  );
}

/** The boot server is not there, or not yet: why. */
function NotThere({ boot }: { boot: Exclude<BootServer, { state: 'on' | 'off' }> }) {
  if (boot.state === 'newer') {
    return (
      <Typography>
        {PURPOSE} It needs a newer k4all: the release of this cluster does not have it. Upgrade the
        cluster on the Upgrades page.
      </Typography>
    );
  }
  if (boot.state === 'removing') {
    return (
      <Alert severity="info">
        <AlertTitle>The boot server is being removed</AlertTitle>
        {boot.message}
      </Alert>
    );
  }
  return (
    <Alert severity={boot.failed ? 'warning' : 'info'}>
      <AlertTitle>The boot server is on, and not ready{boot.failed ? '' : ' yet'}</AlertTitle>
      {boot.message || 'k4all-operator installs it. This takes some minutes.'}
    </Alert>
  );
}

export function WaitingMachines(props: {
  cc: ClusterConfigObject | null;
  rm: ReleaseManifestObject | null;
}) {
  /** The answer to the change stands in until the live ClusterConfig has it. */
  const [made, setMade] = React.useState<ClusterConfigObject | null>(null);
  const part = React.useRef<HTMLDivElement>(null);
  const cc =
    made && (props.cc?.metadata.generation ?? 0) < (made.metadata.generation ?? 0)
      ? made
      : props.cc;
  const shown = showsBootServer(cc);
  const served = useBootServerServed(!!cc && !shown);
  const offered = shown || served;
  const config = useCloisterConfig(offered && cloisterWanted(cc));
  const boot = bootServer(cc, props.rm, config.value);
  const hosts = useHosts(offered && (boot.state === 'on' || boot.state === 'waits'));
  if (!cc || !offered) {
    return null;
  }
  const waiting = waitingHosts(hosts.value ?? []);

  let body: React.ReactNode;
  if (boot.state === 'off' && hostedClusters(cc) && !config.value && !config.missing) {
    // An admin may have added a boot server beside the hosted clusters: only Cloister knows.
    if (!config.error) {
      return null;
    }
    body = config.error.status === 403 ? <NoRight /> : <NoAnswer />;
  } else if (boot.state === 'off') {
    body = (
      <Off
        cc={cc}
        onDone={now => {
          setMade(now);
          setTimeout(() => part.current?.focus(), 0);
        }}
      />
    );
  } else if (boot.state !== 'on') {
    body = (
      <Stack spacing={2}>
        <NotThere boot={boot} />
        {waiting.length > 0 && <Machines hosts={waiting} />}
      </Stack>
    );
  } else if (hosts.missing) {
    return null; // a Cloister without the kind
  } else if (hosts.error?.status === 403) {
    body = <NoRight />;
  } else if (hosts.error && waiting.length === 0) {
    body = <NoAnswer />;
  } else if (hosts.value === null) {
    body = <CircularProgress size={24} aria-label="Looking for machines" />;
  } else {
    body = (
      <Stack spacing={2} alignItems="flex-start">
        {waiting.length > 0 ? (
          <Box sx={{ width: '100%' }}>
            <Machines hosts={waiting} />
          </Box>
        ) : (
          <Typography>
            No machine waits. Make a boot media in Cloister and start a machine from it, with 4 GiB
            of memory or more: it appears here by itself.
          </Typography>
        )}
        <Typography variant="body2" color="text.secondary">
          {DESTINATION}
        </Typography>
        <Button
          variant={waiting.length > 0 ? 'text' : 'outlined'}
          href={clusterURL(MEDIA_PATH)}
          startIcon={<Icon icon="mdi:open-in-new" />}
        >
          Boot media in Cloister
        </Button>
      </Stack>
    );
  }
  return (
    <Box
      ref={part}
      tabIndex={-1}
      role="region"
      aria-label="Machines that wait"
      sx={{ outline: 'none' }}
    >
      <Panel title="Machines that wait" icon="mdi:server-outline">
        {body}
      </Panel>
    </Box>
  );
}
