/*
 * /k4all/add-node: one new node joins the cluster (NodeJoinRequest,
 * k4all-operator v0.9.0). The admin chooses the role and the time, the
 * operator makes a code, and the page shows what to type on the new
 * machine, the time that is left, and the node when it is there.
 *
 * The code opens the cluster. Only JoinCode (joinParts.tsx) has it, while it
 * is on the page. Which request is shown is state of this page too, not part
 * of the address: a reload shows no code before somebody asks for it.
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
  FormControl,
  FormControlLabel,
  FormLabel,
  MenuItem,
  Radio,
  RadioGroup,
  Stack,
  TextField,
  Typography,
} from '@mui/material';
import { useSnackbar } from 'notistack';
import React from 'react';
import { OPERATOR_NAMESPACE } from '../../api/clusterObjects';
import { useClusterUpgrade, useK4allData } from '../../api/hooks';
import {
  createJoinRequest,
  deleteJoinRequest,
  useJoinRequests,
  useJoinRights,
  useSharedAddress,
} from '../../api/nodeJoinApi';
import {
  atLeast,
  CAPABILITY_RELEASE,
  CAPABILITY_SINCE,
  operatorVersion,
} from '../../model/capabilities';
import { classifyError } from '../../model/errors';
import {
  ADD_NODE_DOCS_URL,
  codeSecret,
  DEFAULT_TTL,
  isOpen,
  JoinRole,
  KUBE_VIP_DOCS_URL,
  machineMessage,
  NodeJoinRequestObject,
  SharedAddress,
  timeLeft,
  ttlChoices,
  ttlFor,
} from '../../model/nodeJoin';
import { Centered, K4allGate } from '../common/states';
import { Mono, PageHeader, Panel, TonePill } from '../common/ui';
import {
  aNode,
  InstallFirst,
  JoinCode,
  NodeLinks,
  RequestList,
  SharedCodeAlarm,
  TimeLeft,
} from './joinParts';

export function AddNodePage() {
  const data = useK4allData();
  const { cu } = useClusterUpgrade();
  return (
    <Box sx={{ p: { xs: 1, md: 3 }, pb: 12, maxWidth: 1100 }}>
      <K4allGate data={data}>
        <AddNodeView
          operator={operatorVersion(data.rm)}
          release={cu?.status?.nodeRelease ?? cu?.status?.currentRelease ?? null}
        />
      </K4allGate>
    </Box>
  );
}

function DocsLink(props: { children: React.ReactNode }) {
  return (
    <a
      href={`${ADD_NODE_DOCS_URL}#add-a-node-without-the-console`}
      target="_blank"
      rel="noreferrer"
    >
      {props.children}
    </a>
  );
}

/** The operator has no NodeJoinRequest. */
function NotServed({ operator }: { operator: string | null }) {
  const since = CAPABILITY_SINCE.nodeJoin;
  return atLeast(operator, since) ? (
    <Centered icon="mdi:package-variant-closed-remove" title="This page cannot work yet">
      k4all-operator {operator} brings what this page needs, the kind <Mono>NodeJoinRequest</Mono>,
      but the cluster does not have it. If this stays so after an upgrade, look at the operator:{' '}
      <Mono>kubectl -n {OPERATOR_NAMESPACE} get pods</Mono>. Meanwhile you can{' '}
      <DocsLink>add a node with two commands</DocsLink>.
    </Centered>
  ) : (
    <Centered
      icon="mdi:timer-sand"
      title={`Adding a node from here comes with k4all ${CAPABILITY_RELEASE.nodeJoin}`}
    >
      It needs k4all-operator {since}, and this cluster runs {operator ?? 'an unknown version'}.
      Upgrade the cluster on the Upgrades page, or{' '}
      <DocsLink>add the node with two commands</DocsLink>.
    </Centered>
  );
}

/** What a code for a control plane can do, before there is one. */
function ControlPlaneDialog(props: { ttl: string; onClose: () => void; onConfirm: () => void }) {
  const time = ttlChoices('control').find(t => t.value === props.ttl)?.label;
  return (
    <Dialog open onClose={props.onClose} maxWidth="sm" fullWidth aria-labelledby="join-control">
      <DialogTitle id="join-control">Make a code for a control plane?</DialogTitle>
      <DialogContent dividers>
        <Stack spacing={2}>
          <Alert severity="warning">
            <AlertTitle>Whoever gets this code can take over the whole cluster</AlertTitle>
            It opens the certificates of the cluster. Somebody who uses it in the next {time} has
            full control of everything that runs here, and keeps it after the code has ended.
          </Alert>
          <Typography>
            Give it only to the new machine. Do not send it in a chat or an e-mail, and do not leave
            it on a shared screen.
          </Typography>
          <Typography>
            Have one control plane or three, not two: with two, the cluster stops each time one of
            them is away.
          </Typography>
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={props.onClose}>Cancel</Button>
        <Button variant="contained" color="warning" onClick={props.onConfirm}>
          I understand, make the code
        </Button>
      </DialogActions>
    </Dialog>
  );
}

function NewJoin(props: {
  release: string | null;
  shared: SharedAddress;
  readCode: boolean;
  busy: boolean;
  error: string | null;
  onCreate: (role: JoinRole, ttl: string) => void;
}) {
  const [role, setRole] = React.useState<JoinRole>('worker');
  const [ttl, setTtl] = React.useState(DEFAULT_TTL);
  const [confirm, setConfirm] = React.useState(false);
  const refused = role === 'control' && props.shared === 'no';
  return (
    <Panel title="A new node" icon="mdi:server-network">
      <Stack spacing={2.5} alignItems="flex-start">
        <FormControl>
          <FormLabel id="join-role">What it is for</FormLabel>
          <RadioGroup
            aria-labelledby="join-role"
            value={role}
            onChange={e => {
              const next = e.target.value as JoinRole;
              setRole(next);
              setTtl(t => ttlFor(next, t));
            }}
          >
            <FormControlLabel
              value="worker"
              control={<Radio />}
              label="Worker: runs your applications"
            />
            <FormControlLabel
              value="control"
              control={<Radio />}
              label="Control plane: also runs the API and the database of the cluster"
            />
          </RadioGroup>
        </FormControl>
        {refused ? (
          <Alert severity="info">
            <AlertTitle>This cluster cannot take another control plane</AlertTitle>
            Its API address belongs to one node. Control planes need an address that they share,
            from kube-vip or from a load balancer of your own:{' '}
            <a href={KUBE_VIP_DOCS_URL} target="_blank" rel="noreferrer">
              how k4all does it
            </a>
            . You can add workers.
          </Alert>
        ) : (
          <InstallFirst role={role} release={props.release} />
        )}
        {!refused && (
          <TextField
            select
            label="How long a machine can join"
            value={ttl}
            onChange={e => setTtl(e.target.value)}
            helperText="After that the code is worth nothing."
            size="small"
            sx={{ minWidth: { sm: 320 } }}
          >
            {ttlChoices(role).map(t => (
              <MenuItem key={t.value} value={t.value}>
                {t.label}
              </MenuItem>
            ))}
          </TextField>
        )}
        {!props.readCode && (
          <Alert severity="warning">
            Your user may not read Secrets in <Mono>{OPERATOR_NAMESPACE}</Mono>, so this page could
            not show you the code. Ask an administrator of the cluster to add the node.
          </Alert>
        )}
        {props.error && <Alert severity="error">{props.error}</Alert>}
        <Button
          variant="contained"
          disabled={props.busy || refused || !props.readCode}
          onClick={() => (role === 'control' ? setConfirm(true) : props.onCreate(role, ttl))}
          startIcon={
            props.busy ? (
              <CircularProgress size={16} color="inherit" />
            ) : (
              <Icon icon="mdi:plus-circle-outline" />
            )
          }
        >
          Make the code
        </Button>
      </Stack>
      {confirm && (
        <ControlPlaneDialog
          ttl={ttl}
          onClose={() => setConfirm(false)}
          onConfirm={() => {
            setConfirm(false);
            props.onCreate(role, ttl);
          }}
        />
      )}
    </Panel>
  );
}

/** How the shown request ended, or what it waits for. The open join itself is JoinCode. */
function JoinState({ request: r }: { request: NodeJoinRequestObject }) {
  const status = r.status ?? {};
  switch (status.phase) {
    case 'Joined':
      return (
        <Alert severity={status.nodeReady ? 'success' : 'info'}>
          <AlertTitle>
            {status.nodeName ? <NodeLinks names={[status.nodeName]} /> : 'The node'}{' '}
            {status.nodeReady ? 'has joined and is Ready' : 'has joined, and is not Ready yet'}
          </AlertTitle>
          {status.nodeReady
            ? `It is ${aNode(r.spec.role)} of this cluster. The code does not work any more.`
            : status.message}
        </Alert>
      );
    case 'Expired':
      return (
        <Alert severity="info">
          <AlertTitle>No machine used the code in time</AlertTitle>
          The code does not work any more. The new machine did not change: make another code, and go
          on with it.
        </Alert>
      );
    case 'Failed':
      return (
        <Alert severity="error">
          <AlertTitle>The join failed</AlertTitle>
          {status.message}
        </Alert>
      );
    default:
      return (
        <Typography>
          {status.message ||
            `k4all-operator makes the code. This takes some seconds. If nothing happens, look whether it runs: kubectl -n ${OPERATOR_NAMESPACE} get pods`}
        </Typography>
      );
  }
}

/** Read out when it changes; the seconds are not in it. */
function spoken(r: NodeJoinRequestObject): string {
  switch (r.status?.phase) {
    case 'Ready':
      return `The code for ${aNode(r.spec.role)} is on the page.`;
    case 'Joined':
    case 'Expired':
    case 'Failed':
      return ''; // an alert, which is read out by itself
    default:
      return 'The code is being made.';
  }
}

function ShownJoin(props: {
  request: NodeJoinRequestObject;
  release: string | null;
  readCode: boolean;
  mayDelete: boolean;
  busy: boolean;
  /** The last look at the requests failed: the phase is an old one. */
  unsure: boolean;
  onClose: () => void;
  onAgain: () => void;
}) {
  const { request: r } = props;
  const secret = codeSecret(r);
  const open = isOpen(r);
  const over = props.unsure && !!secret && !timeLeft(r.status?.expiresAt, Date.now());
  const machine = machineMessage(r);
  return (
    <Panel title={`Add ${aNode(r.spec.role)}`} icon="mdi:server-network">
      <Stack spacing={2}>
        <Box role="status" sx={{ position: 'absolute', clip: 'rect(0 0 0 0)', overflow: 'hidden' }}>
          {spoken(r)}
        </Box>
        {over ? (
          <Typography>The cluster does not answer, and the time of this code is over.</Typography>
        ) : secret ? (
          <>
            <Box>
              <TonePill tone="info" label={<TimeLeft expiresAt={r.status?.expiresAt} />} />
            </Box>
            <Alert severity="warning">
              {r.spec.role === 'control'
                ? 'Whoever has this code can take over the whole cluster, for good. Give it only to the new machine.'
                : 'Whoever has this code can put a machine into your cluster while the join is open. Give it only to the new machine.'}
            </Alert>
            {props.readCode ? (
              <JoinCode
                key={r.metadata.uid}
                secret={secret}
                role={r.spec.role}
                release={props.release}
              />
            ) : (
              <Typography>
                Your user may not read Secrets in {OPERATOR_NAMESPACE}, so this page cannot show the
                code.
              </Typography>
            )}
          </>
        ) : (
          <JoinState request={r} />
        )}
        {machine && <Alert severity="info">{machine}</Alert>}
        <Stack direction="row" spacing={1} flexWrap="wrap" useFlexGap>
          {open && props.mayDelete && (
            <Button variant="outlined" color="error" onClick={props.onClose} disabled={props.busy}>
              Cancel: close the join
            </Button>
          )}
          <Button variant={open ? 'text' : 'contained'} onClick={props.onAgain}>
            {r.status?.phase === 'Expired' || r.status?.phase === 'Failed'
              ? 'Make another code'
              : 'Add another node'}
          </Button>
        </Stack>
      </Stack>
    </Panel>
  );
}

export function AddNodeView(props: { operator: string | null; release: string | null }) {
  const { enqueueSnackbar } = useSnackbar();
  const [fast, setFast] = React.useState(false);
  const list = useJoinRequests(fast);
  const rights = useJoinRights();
  const shared = useSharedAddress();
  /** The request on the page: the one that was made or asked for here. */
  const [shown, setShown] = React.useState<NodeJoinRequestObject | null>(null);
  const seen = React.useRef(new Set<string>());
  const [busyUid, setBusyUid] = React.useState<string | null>(null);
  const [creating, setCreating] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);
  const main = React.useRef<HTMLDivElement>(null);

  const requests = list.value ?? [];
  requests.forEach(r => r.metadata.uid && seen.current.add(r.metadata.uid));
  const shownUid = shown?.metadata.uid ?? null;
  const live = requests.find(r => r.metadata.uid === shownUid) ?? null;
  // The answer to the create stands in until the list has the request. After that, not in the list is deleted.
  const current = live ?? (shownUid && !seen.current.has(shownUid) ? shown : null);

  const moving =
    (!!shownUid && !live) ||
    requests.some(r => isOpen(r) || (r.status?.phase === 'Joined' && !r.status.nodeReady));
  React.useEffect(() => setFast(moving), [moving]);

  /** Shows a request, or the form, and brings the keyboard there: the button that was pressed is gone. */
  const go = (r: NodeJoinRequestObject | null) => {
    setShown(r);
    setError(null);
    setTimeout(() => main.current?.focus(), 0);
  };
  const create = async (role: JoinRole, ttl: string) => {
    setCreating(true);
    setError(null);
    try {
      go(await createJoinRequest(role, ttl));
      list.refresh();
    } catch (err) {
      const c = classifyError(err);
      setError(`${c.hint} ${c.message}`);
    }
    setCreating(false);
  };
  const remove = async (r: NodeJoinRequestObject) => {
    setBusyUid(r.metadata.uid ?? null);
    try {
      await deleteJoinRequest(r);
      enqueueSnackbar(
        isOpen(r) ? 'The join is closed. Its code stops working in some seconds.' : 'Deleted.',
        { variant: 'success' }
      );
      if (r.metadata.uid === shownUid) {
        go(null);
      } else {
        main.current?.focus();
      }
      list.refresh();
    } catch (err) {
      const c = classifyError(err);
      enqueueSnackbar(`${c.hint} ${c.message}`, { variant: 'error' });
    }
    setBusyUid(null);
  };

  const header = (
    <PageHeader
      icon="mdi:plus"
      title="Add node"
      subtitle="Let one new machine join this cluster, with a code that works for a limited time"
    />
  );
  if (list.missing) {
    return (
      <>
        {header}
        <NotServed operator={props.operator} />
      </>
    );
  }
  if (rights.checking || (list.value === null && !list.error)) {
    return (
      <>
        {header}
        <Stack alignItems="center" sx={{ py: 10 }}>
          <CircularProgress aria-label="Loading" />
        </Stack>
      </>
    );
  }
  if (!rights.create || list.error?.status === 403) {
    return (
      <>
        {header}
        <SharedCodeAlarm requests={requests} />
        <Centered
          icon="mdi:shield-lock-outline"
          title="Only a cluster administrator can add a node"
        >
          A new node gets a part of the cluster, so your user may not open the cluster for one. Ask
          an administrator to do it on this page.
        </Centered>
      </>
    );
  }
  if (list.value === null) {
    return (
      <>
        {header}
        <Alert severity="warning">
          The cluster does not answer. This page asks again every few seconds.
        </Alert>
      </>
    );
  }
  return (
    <>
      {header}
      <SharedCodeAlarm requests={requests} />
      <Stack spacing={3}>
        <Box ref={main} tabIndex={-1} role="region" aria-label="Add node" sx={{ outline: 'none' }}>
          {current ? (
            <ShownJoin
              request={current}
              release={props.release}
              readCode={rights.readCode}
              mayDelete={rights.delete}
              busy={busyUid === current.metadata.uid}
              unsure={!!list.error}
              onClose={() => remove(current)}
              onAgain={() => go(null)}
            />
          ) : (
            <>
              {shown && (
                <Alert severity="info" sx={{ mb: 2 }}>
                  The request for {aNode(shown.spec.role)} was deleted. Its code does not work any
                  more.
                </Alert>
              )}
              <NewJoin
                release={props.release}
                shared={shared}
                readCode={rights.readCode}
                busy={creating}
                error={error}
                onCreate={create}
              />
            </>
          )}
        </Box>
        <RequestList
          requests={requests}
          shownUid={current ? shownUid : null}
          busyUid={busyUid}
          mayDelete={rights.delete}
          onShow={go}
          onDelete={remove}
        />
      </Stack>
    </>
  );
}
