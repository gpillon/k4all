/*
 * /k4all/add-node: one new node joins the cluster (NodeJoinRequest,
 * k4all-operator v0.9.0). The admin chooses the role, the way and the time.
 * The operator makes a code, and the page shows what to type on the new
 * machine; or it makes a file, with which the machine installs itself
 * (joinFile.tsx). Then the page shows the time that is left, and the node
 * when it is there. Below are the machines that wait in Cloister
 * (WaitingMachines.tsx): one of them becomes a worker with nothing to type
 * and no file (machineJoin.tsx).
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
  useNodeGone,
  useServedForms,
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
  FileAnswers,
  fileErrors,
  fileWorks,
  hasFile,
  keyOf,
  NO_ANSWERS,
  NodeProfile,
  profileOf,
} from '../../model/nodeFile';
import {
  ADD_NODE_DOCS_URL,
  codeSecret,
  isOpen,
  JoinForm,
  JoinRole,
  KUBE_VIP_DOCS_URL,
  machineMessage,
  NodeJoinRequestObject,
  nodeReleases,
  SharedAddress,
  timeLeft,
  ttlChoices,
  ttlFor,
} from '../../model/nodeJoin';
import { ClusterConfigObject, NodeLike, ReleaseManifestObject } from '../../model/types';
import { Centered, K4allGate } from '../common/states';
import { Mono, PageHeader, Panel, TonePill } from '../common/ui';
import { FileFields, FileLater, FileWaits, focusError, JoinFile, WayChoice } from './joinFile';
import {
  aNode,
  InstallFirst,
  JoinCode,
  NodeGone,
  NodeLinks,
  RequestList,
  SharedCodeAlarm,
  TimeLeft,
} from './joinParts';
import { WaitingMachines } from './WaitingMachines';

export function AddNodePage() {
  const data = useK4allData();
  const { cu } = useClusterUpgrade();
  return (
    <Box sx={{ p: { xs: 1, md: 3 }, pb: 12, maxWidth: 1100 }}>
      <K4allGate data={data}>
        <AddNodeView
          operator={operatorVersion(data.rm)}
          releases={nodeReleases(cu?.status)}
          nodes={data.nodes}
          cc={data.cc}
          rm={data.rm}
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

/** What a code or a file for a control plane can do, before there is one. */
function ControlPlaneDialog(props: {
  what: string;
  ttl: string;
  onClose: () => void;
  onConfirm: () => void;
}) {
  const { what } = props;
  const time = ttlChoices('control').find(t => t.value === props.ttl)?.label;
  return (
    <Dialog open onClose={props.onClose} maxWidth="sm" fullWidth aria-labelledby="join-control">
      <DialogTitle id="join-control">Make a {what} for a control plane?</DialogTitle>
      <DialogContent dividers>
        <Stack spacing={2}>
          <Alert severity="warning">
            <AlertTitle>Whoever gets this {what} can take over the whole cluster</AlertTitle>
            It opens the certificates of the cluster. Somebody who uses it in the next {time} has
            full control of everything that runs here, and keeps it after the {what} has ended.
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
          I understand, make the {what}
        </Button>
      </DialogActions>
    </Dialog>
  );
}

/** The way with the file comes first: it is the one with nothing to type on the new machine. */
function NewJoin(props: {
  releases: string[];
  nodes: NodeLike[];
  /** The page can make a file (fileWorks). */
  file: boolean;
  shared: SharedAddress;
  readCode: boolean;
  busy: boolean;
  error: string | null;
  onCreate: (role: JoinRole, ttl: string, profile?: NodeProfile) => void;
}) {
  const [role, setRole] = React.useState<JoinRole>('worker');
  const [chosenWay, setWay] = React.useState<JoinForm>('profile');
  const [chosenTtl, setTtl] = React.useState<string | null>(null);
  const [answers, setAnswers] = React.useState<FileAnswers>(NO_ANSWERS);
  const [tried, setTried] = React.useState(false);
  const [confirm, setConfirm] = React.useState(false);
  const refused = role === 'control' && props.shared === 'no';
  const way: JoinForm = props.file ? chosenWay : 'command';
  const what = way === 'profile' ? 'file' : 'code';
  const ttl = ttlFor(role, chosenTtl, way);
  const errors = way === 'profile' ? fileErrors(answers, props.nodes) : {};
  const create = () =>
    props.onCreate(role, ttl, way === 'profile' ? profileOf(answers) : undefined);
  const submit = () => {
    setTried(true);
    if (Object.keys(errors).length > 0) {
      focusError(errors);
    } else if (role === 'control') {
      setConfirm(true);
    } else {
      create();
    }
  };
  return (
    <Panel title="A new node" icon="mdi:server-network">
      <Stack spacing={2.5} alignItems="flex-start">
        <FormControl>
          <FormLabel id="join-role">What it is for</FormLabel>
          <RadioGroup
            aria-labelledby="join-role"
            value={role}
            onChange={e => setRole(e.target.value as JoinRole)}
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
        ) : way === 'profile' ? (
          <>
            <WayChoice way={way} onChange={setWay} />
            <FileWaits releases={props.releases} />
            <FileFields
              answers={answers}
              errors={errors}
              tried={tried}
              nodes={props.nodes}
              onChange={setAnswers}
            />
          </>
        ) : (
          <>
            {props.file && <WayChoice way={way} onChange={setWay} />}
            <InstallFirst role={role} releases={props.releases} />
          </>
        )}
        {!refused && (
          <TextField
            select
            label="How long a machine can join"
            value={ttl}
            onChange={e => setTtl(e.target.value)}
            helperText={
              way === 'profile'
                ? 'The installation has to fit. After that the file is worth nothing.'
                : 'After that the code is worth nothing.'
            }
            size="small"
            sx={{ minWidth: { sm: 320 } }}
          >
            {ttlChoices(role, way).map(t => (
              <MenuItem key={t.value} value={t.value}>
                {t.label}
              </MenuItem>
            ))}
          </TextField>
        )}
        {!props.readCode && (
          <Alert severity="warning">
            Your user may not read Secrets in <Mono>{OPERATOR_NAMESPACE}</Mono>, so this page could
            not give you the {what}. Ask an administrator of the cluster to add the node.
          </Alert>
        )}
        {props.error && <Alert severity="error">{props.error}</Alert>}
        <Button
          variant="contained"
          disabled={props.busy || refused || !props.readCode}
          onClick={submit}
          startIcon={
            props.busy ? (
              <CircularProgress size={16} color="inherit" />
            ) : (
              <Icon icon="mdi:plus-circle-outline" />
            )
          }
        >
          Make the {what}
        </Button>
        {!props.file && !refused && <FileLater />}
      </Stack>
      {confirm && (
        <ControlPlaneDialog
          what={what}
          ttl={ttl}
          onClose={() => setConfirm(false)}
          onConfirm={() => {
            setConfirm(false);
            create();
          }}
        />
      )}
    </Panel>
  );
}

/** How the shown request ended, or what it waits for. The open join itself is JoinCode. */
function JoinState({ request: r, nodes }: { request: NodeJoinRequestObject; nodes: NodeLike[] }) {
  const gone = useNodeGone(r, nodes);
  const status = r.status ?? {};
  const what = keyOf(r);
  switch (status.phase) {
    case 'Joined':
      return gone ? (
        <Alert severity="info">
          <NodeGone name={status.nodeName} />
        </Alert>
      ) : (
        <Alert severity={status.nodeReady ? 'success' : 'info'}>
          <AlertTitle>
            {status.nodeName ? <NodeLinks names={[status.nodeName]} /> : 'The node'}{' '}
            {status.nodeReady ? 'has joined and is Ready' : 'has joined, and is not Ready yet'}
          </AlertTitle>
          {status.nodeReady
            ? `It is ${aNode(r.spec.role)} of this cluster. The ${what} does not work any more.${
                hasFile(r) ? ' Delete it, and erase the stick if you made one.' : ''
              }`
            : status.message}
        </Alert>
      );
    case 'Expired':
      return (
        <Alert severity="info">
          <AlertTitle>No machine used the {what} in time</AlertTitle>
          {hasFile(r)
            ? 'The file does not work any more. If the new machine is not installed yet, make another file. If it is, make a code, and type the command on it.'
            : 'The code does not work any more. The new machine did not change: make another code, and go on with it.'}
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
            `k4all-operator makes the ${what}. This takes some seconds. If nothing happens, look whether it runs: kubectl -n ${OPERATOR_NAMESPACE} get pods`}
        </Typography>
      );
  }
}

/** Read out when it changes; the seconds are not in it. */
function spoken(r: NodeJoinRequestObject): string {
  switch (r.status?.phase) {
    case 'Ready':
      return `The ${keyOf(r)} for ${aNode(r.spec.role)} is on the page.`;
    case 'Joined':
    case 'Expired':
    case 'Failed':
      return ''; // an alert, which is read out by itself
    default:
      return `The ${keyOf(r)} is being made.`;
  }
}

function ShownJoin(props: {
  request: NodeJoinRequestObject;
  releases: string[];
  readCode: boolean;
  mayDelete: boolean;
  busy: boolean;
  nodes: NodeLike[];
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
  const what = keyOf(r);
  return (
    <Panel title={`Add ${aNode(r.spec.role)}`} icon="mdi:server-network">
      <Stack spacing={2}>
        <Box role="status" sx={{ position: 'absolute', clip: 'rect(0 0 0 0)', overflow: 'hidden' }}>
          {spoken(r)}
        </Box>
        {over ? (
          <Typography>The cluster does not answer, and the time of this {what} is over.</Typography>
        ) : secret ? (
          <>
            <Box>
              <TonePill tone="info" label={<TimeLeft expiresAt={r.status?.expiresAt} />} />
            </Box>
            <Alert severity="warning">
              {r.spec.role === 'control'
                ? `Whoever has this ${what} can take over the whole cluster, for good. Give it only to the new machine.`
                : `Whoever has this ${what} can put a machine into your cluster while the join is open. Give it only to the new machine.`}
            </Alert>
            {!props.readCode ? (
              <Typography>
                Your user may not read Secrets in {OPERATOR_NAMESPACE}, so this page cannot give you
                the {what}.
              </Typography>
            ) : hasFile(r) ? (
              <JoinFile
                key={r.metadata.uid}
                request={r}
                secret={secret}
                releases={props.releases}
              />
            ) : (
              <JoinCode
                key={r.metadata.uid}
                secret={secret}
                role={r.spec.role}
                releases={props.releases}
              />
            )}
          </>
        ) : (
          <JoinState request={r} nodes={props.nodes} />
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
              ? `Make another ${what}`
              : 'Add another node'}
          </Button>
        </Stack>
      </Stack>
    </Panel>
  );
}

export function AddNodeView(props: {
  operator: string | null;
  releases: string[];
  /** The nodes that the cluster has; empty also when they could not be read. */
  nodes: NodeLike[];
  cc: ClusterConfigObject | null;
  rm: ReleaseManifestObject | null;
}) {
  const { enqueueSnackbar } = useSnackbar();
  const [fast, setFast] = React.useState(false);
  const list = useJoinRequests(fast);
  const rights = useJoinRights();
  const shared = useSharedAddress();
  const served = useServedForms();
  const file = fileWorks(served.profile, props.releases);
  /** The request on the page: the one that was made or asked for here. */
  const [shown, setShown] = React.useState<NodeJoinRequestObject | null>(null);
  const seen = React.useRef(new Set<string>());
  const [busyUid, setBusyUid] = React.useState<string | null>(null);
  const [creating, setCreating] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);
  const main = React.useRef<HTMLDivElement>(null);
  const below = React.useRef<HTMLDivElement>(null);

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
  const create = async (role: JoinRole, ttl: string, profile?: NodeProfile) => {
    setCreating(true);
    setError(null);
    try {
      go(await createJoinRequest(role, ttl, profile));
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
        !isOpen(r)
          ? 'Deleted.'
          : r.spec.machine
          ? 'Taken back. If the machine shows the installer on its screen, it had begun already: switch it off.'
          : `The join is closed. Its ${keyOf(r)} stops working in some seconds.`,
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
      subtitle="Let one new machine join this cluster, for a limited time"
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
              nodes={props.nodes}
              releases={props.releases}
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
                  The request for {aNode(shown.spec.role)} was deleted. Its {keyOf(shown)} does not
                  work any more.
                </Alert>
              )}
              <NewJoin
                releases={props.releases}
                nodes={props.nodes}
                file={file}
                shared={shared}
                readCode={rights.readCode}
                busy={creating}
                error={error}
                onCreate={create}
              />
            </>
          )}
        </Box>
        <WaitingMachines
          cc={props.cc}
          rm={props.rm}
          machineServed={served.machine}
          releases={props.releases}
          nodes={props.nodes}
          requests={requests}
          onSent={() => {
            enqueueSnackbar('The request is made. The list of the requests shows how far it is.', {
              variant: 'success',
            });
            list.refresh();
            below.current?.focus();
          }}
        />
        <Box ref={below} tabIndex={-1} sx={{ outline: 'none' }}>
          <RequestList
            requests={requests}
            nodes={props.nodes}
            shownUid={current ? shownUid : null}
            busyUid={busyUid}
            mayDelete={rights.delete}
            onShow={go}
            onDelete={remove}
          />
        </Box>
      </Stack>
    </>
  );
}
