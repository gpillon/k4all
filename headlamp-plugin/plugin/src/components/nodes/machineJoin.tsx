/*
 * A machine that waits in Cloister becomes a node of this cluster: the form
 * (what it is for, the disk, the name, the network, the SSH key, the time),
 * the question before its disk is erased, one more before it becomes a
 * control plane, and how far it is, in the list of the requests. The rules are in model/machineJoin.ts.
 *
 * The form is for the start of the machine that the admin looked at. When
 * the machine started again since, its disks can be others: the form says
 * so and sends nothing.
 */

import {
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
  FormControl,
  FormControlLabel,
  FormHelperText,
  FormLabel,
  LinearProgress,
  Link as MuiLink,
  MenuItem,
  Radio,
  RadioGroup,
  Stack,
  TextField,
  Typography,
} from '@mui/material';
import React from 'react';
import { useNow } from '../../api/clock';
import { createMachineRequest, useEtcdPods } from '../../api/nodeJoinApi';
import { readHost } from '../../api/waitingHostsApi';
import { classifyError } from '../../model/errors';
import {
  afterwards,
  answersFor,
  beginsUntil,
  cardChoices,
  changeOf,
  ControlPlaneFacts,
  ControlPlaneNo,
  countWords,
  diskChoices,
  hasBegun,
  MACHINE_TTL,
  MACHINE_TTLS,
  MachineAnswers,
  machineErrors,
  machineOf,
  machineTtl,
  machineWords,
  networkStart,
  newAnswers,
  whyNoControlPlane,
} from '../../model/machineJoin';
import { isOpen, JoinRole, NodeJoinRequestObject, roleName, timeLeft } from '../../model/nodeJoin';
import { NodeLike } from '../../model/types';
import {
  diskWords,
  HostDisk,
  HostObject,
  hostPath,
  lastSeen,
  machineModel,
  nicWords,
} from '../../model/waitingHosts';
import { clusterURL } from '../common/nav';
import { Mono } from '../common/ui';
import { fieldId, FileFields, focusError, RoleChoice, SharedAddressLink } from './joinFile';

export function Facts(props: { label: string; values: string[] }) {
  return (
    <Typography variant="body2" sx={{ wordBreak: 'break-word' }}>
      <Box component="span" sx={{ color: 'text.secondary' }}>
        {props.label}:
      </Box>{' '}
      {props.values.join('; ') || 'not reported'}
    </Typography>
  );
}

const nameOf = (h: HostObject) => machineModel(h) || h.metadata.name;
const serialOf = (h: HostObject) =>
  h.status?.inventory?.serialNumber ? [h.status.inventory.serialNumber] : [];

/** What tells a machine from the others. */
export function MachineFacts(props: {
  host: HostObject;
  now: number;
  disks?: boolean;
  /** Also how it started, when that was not from a boot media in somebody's hands. */
  start?: boolean;
}) {
  const { host: h } = props;
  const inventory = h.status?.inventory;
  const over = props.start && networkStart(h);
  return (
    <>
      <b>{nameOf(h)}</b>
      <Facts label="Serial number" values={serialOf(h)} />
      <Facts label="Network cards" values={(inventory?.nics ?? []).map(nicWords)} />
      {props.disks && <Facts label="Disks" values={(inventory?.disks ?? []).map(diskWords)} />}
      <Facts label="Last seen" values={[lastSeen(h, props.now)]} />
      {over && <Facts label="Started" values={[over]} />}
    </>
  );
}

const FORM = 'join-machine';
const diskSerial = (d: HostDisk) => (d.serial ? `serial number ${d.serial}` : 'no serial number');

function DiskChoiceField(props: {
  host: HostObject;
  path: string;
  error?: string;
  onChange: (path: string) => void;
}) {
  const disks = diskChoices(props.host);
  const first = disks.findIndex(c => c.path);
  return (
    <FormControl error={!!props.error}>
      <FormLabel id={fieldId(FORM, 'disks')}>Disk to erase</FormLabel>
      <RadioGroup
        aria-labelledby={fieldId(FORM, 'disks')}
        value={props.path}
        onChange={e => props.onChange(e.target.value)}
      >
        {disks.map((c, i) => (
          <FormControlLabel
            key={c.path ?? `none-${i}`}
            value={c.path ?? `none-${i}`}
            disabled={!c.path}
            control={<Radio inputProps={i === first ? { id: fieldId(FORM, 'disk') } : undefined} />}
            label={
              <Box sx={{ wordBreak: 'break-word', py: 0.5 }}>
                {diskWords(c.disk)}, {diskSerial(c.disk)}
                {c.disk.removable && ', removable'}
                {c.disk.hasData && ', holds data'}
                <Typography variant="body2" color="text.secondary">
                  {!c.path ? (
                    'It cannot be chosen: it has no name that leads to it alone after the next start.'
                  ) : c.twin ? (
                    <>
                      Another disk has the same size and serial number. This one is known by its
                      place in the machine: <Mono>{c.path}</Mono>
                    </>
                  ) : (
                    <Mono>{c.path}</Mono>
                  )}
                </Typography>
              </Box>
            }
          />
        ))}
      </RadioGroup>
      {props.error && <FormHelperText>{props.error}</FormHelperText>}
    </FormControl>
  );
}

function CardField(props: {
  host: HostObject;
  card: string;
  error?: string;
  onChange: (card: string) => void;
}) {
  const cards = cardChoices(props.host);
  return cards.length > 0 ? (
    <TextField
      select
      id={fieldId(FORM, 'card')}
      label="Network card"
      value={props.card}
      onChange={e => props.onChange(e.target.value)}
      error={!!props.error}
      helperText={props.error || 'The card that gets the address.'}
      size="small"
      fullWidth
    >
      {cards.map(c => (
        <MenuItem key={c.value} value={c.value}>
          {c.value === c.name ? c.name : `${c.name}: ${c.value}`}
          {c.uplink && ', through which it reached Cloister'}
        </MenuItem>
      ))}
    </TextField>
  ) : null;
}

/** Why a machine that started over the network needs a word of the admin. */
function NetworkStart(props: {
  how: string;
  trusted: boolean;
  error?: string;
  onChange: (trusted: boolean) => void;
}) {
  return (
    <Alert severity="warning">
      <AlertTitle>This machine started {props.how}</AlertTitle>
      Nobody can tell whether somebody on the way changed what it runs, and it gets the join data of
      this cluster. The safe way is to start it from a boot media that you made and wrote yourself.
      <FormControl error={!!props.error} sx={{ display: 'flex', mt: 1 }}>
        <FormControlLabel
          control={
            <Checkbox
              id={fieldId(FORM, 'trusted')}
              checked={props.trusted}
              onChange={e => props.onChange(e.target.checked)}
            />
          }
          label="I trust the network that it started from"
        />
        {props.error && <FormHelperText>{props.error}</FormHelperText>}
      </FormControl>
    </Alert>
  );
}

const NoControlPlane = ({ no }: { no: ControlPlaneNo }) => (
  <Alert severity="info">
    <AlertTitle>{no.title}</AlertTitle>
    {no.text}
    {no.address && (
      <>
        {' '}
        See <SharedAddressLink />. You can add the machine as a worker.
      </>
    )}
  </Alert>
);

/** What a control plane can reach: a question of its own, before the one about the disk. */
function ControlPlaneQuestion(props: {
  host: HostObject;
  nodes: NodeLike[];
  onClose: () => void;
  onConfirm: () => void;
}) {
  return (
    <Dialog open onClose={props.onClose} maxWidth="sm" fullWidth aria-labelledby="machine-control">
      <DialogTitle id="machine-control">Make this machine a control plane?</DialogTitle>
      <DialogContent dividers>
        <Stack spacing={2}>
          <Alert severity="warning">
            <AlertTitle>It can reach everything in this cluster</AlertTitle>
            It gets the certificates of the cluster and a copy of its database: all Secrets, all
            applications and their data, all nodes, and the hosted clusters. Whoever controls the
            machine controls the cluster, and keeps that also after you removed the node.
          </Alert>
          <Box>
            <Typography>This is the machine:</Typography>
            <b>{nameOf(props.host)}</b>
            <Facts label="Serial number" values={serialOf(props.host)} />
          </Box>
          <Typography>{countWords(props.nodes)}</Typography>
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={props.onClose}>Cancel</Button>
        <Button variant="contained" color="warning" onClick={props.onConfirm}>
          Yes, make it a control plane
        </Button>
      </DialogActions>
    </Dialog>
  );
}

function EraseDialog(props: {
  host: HostObject;
  role: JoinRole;
  disk: HostDisk;
  name: string;
  busy: boolean;
  onClose: () => void;
  onConfirm: () => void;
}) {
  const { host: h, disk } = props;
  return (
    <Dialog
      open
      onClose={props.busy ? undefined : props.onClose}
      maxWidth="sm"
      fullWidth
      aria-labelledby="erase-disk"
    >
      <DialogTitle id="erase-disk">Erase this disk?</DialogTitle>
      <DialogContent dividers>
        <Stack spacing={2}>
          <Alert severity="error">
            <AlertTitle>Everything on this disk is erased</AlertTitle>
            {diskWords(disk)}, {diskSerial(disk)}
          </Alert>
          <Box>
            <Typography>It is in this machine:</Typography>
            <b>{nameOf(h)}</b>
            <Facts label="Serial number" values={serialOf(h)} />
          </Box>
          <Typography>
            The machine then installs k4all, restarts, and joins this cluster as a{' '}
            {roleName(props.role)}
            {props.name && (
              <>
                {' '}
                with the name <b>{props.name}</b>
              </>
            )}
            . Nobody is asked again.
          </Typography>
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={props.onClose} disabled={props.busy}>
          Cancel
        </Button>
        <Button variant="contained" color="error" onClick={props.onConfirm} disabled={props.busy}>
          Erase the disk and add the machine
        </Button>
      </DialogActions>
    </Dialog>
  );
}

export function MachineForm(props: {
  /** The machine as it was when the admin pressed its button. */
  host: HostObject;
  /** The same one in the last list; null when it is not there. */
  live: HostObject | null;
  /** The operator can also make a control plane of it. */
  control: boolean;
  facts: Omit<ControlPlaneFacts, 'etcd'>;
  releases: string[];
  onClose: () => void;
  onSent: () => void;
}) {
  const { nodes } = props.facts;
  const now = useNow(10000);
  const [host, setHost] = React.useState(props.host);
  const [answers, setAnswers] = React.useState<MachineAnswers>(() => newAnswers(props.host));
  const [chosenRole, setRole] = React.useState<JoinRole>('worker');
  const [chosenTtl, setTtl] = React.useState(MACHINE_TTL);
  const [tried, setTried] = React.useState(false);
  /** The question on the page. For a control plane there are two, one after the other. */
  const [ask, setAsk] = React.useState<'control' | 'disk' | null>(null);
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);
  /** What Cloister said just before the request, until the list is newer. */
  const [asked, setAsked] = React.useState<HostObject | null | undefined>(undefined);
  React.useEffect(() => setAsked(undefined), [props.live]);
  const latest = asked === undefined ? props.live : asked;
  const change = changeOf(host, latest);

  const role = props.control ? chosenRole : 'worker';
  const ttl = machineTtl(role, chosenTtl);
  const etcd = useEtcdPods(role === 'control');
  const reasons = role === 'control' ? whyNoControlPlane(host, { ...props.facts, etcd }) : [];
  const refused = reasons.length > 0;
  /** A question that went away does not come back by itself. */
  React.useEffect(() => {
    if (refused) {
      setAsk(null);
    }
  }, [refused]);

  const errors = machineErrors(host, answers, nodes);
  const chosen = diskChoices(host).find(c => c.path && c.path === answers.disk)?.disk;
  const set = (more: Partial<MachineAnswers>) => setAnswers(a => ({ ...a, ...more }));
  const over = networkStart(host);

  const submit = () => {
    setTried(true);
    setError(null);
    if (Object.keys(errors).length > 0) {
      focusError(errors, FORM);
    } else {
      setAsk(role === 'control' ? 'control' : 'disk');
    }
  };
  const send = async () => {
    setBusy(true);
    try {
      const fresh = await readHost(host.metadata.name);
      if (changeOf(host, fresh)) {
        setAsked(fresh);
      } else {
        await createMachineRequest(role, ttl, machineOf(host, answers));
        props.onSent();
        return;
      }
    } catch (err) {
      const c = classifyError(err);
      setError(`${c.hint} ${c.message}`);
    }
    setAsk(null);
    setBusy(false);
  };
  const lookAgain = () => {
    if (latest) {
      setHost(latest);
      set(answersFor(latest));
      setTried(false);
      setError(null);
    }
  };

  return (
    <Stack spacing={2.5} alignItems="flex-start">
      <Box>
        <Typography sx={{ mb: 1 }}>
          This machine becomes a {roleName(role)} of this cluster:
        </Typography>
        <MachineFacts host={host} now={now} start />
      </Box>
      {change === 'again' ? (
        <Alert severity="warning">
          <AlertTitle>The machine started again since you opened this form</AlertTitle>
          Its disks can be others now, so nothing is sent. Look at the machine again, and choose the
          disk again.
        </Alert>
      ) : change === 'gone' ? (
        <Alert severity="warning">
          <AlertTitle>This machine does not wait any more</AlertTitle>
          It is off, or somebody approved it or took it out of Cloister. Nothing is sent.
        </Alert>
      ) : (
        <>
          {props.control && (
            <RoleChoice id={fieldId(FORM, 'role')} role={role} onChange={setRole} />
          )}
          {refused ? (
            reasons.map(no => <NoControlPlane key={no.text} no={no} />)
          ) : over ? (
            <NetworkStart
              how={over}
              trusted={answers.trusted}
              error={tried ? errors.trusted : undefined}
              onChange={trusted => set({ trusted })}
            />
          ) : (
            <Typography variant="body2" color="text.secondary">
              Go on only when you made its boot media and wrote it yourself: what runs on the
              machine gets the join data of this cluster.
            </Typography>
          )}
          {props.releases.length > 1 && (
            <Alert severity="info">
              Your nodes run more than one release ({props.releases.join(', ')}). The machine is
              installed when the upgrade is over.
            </Alert>
          )}
          <DiskChoiceField
            host={host}
            path={answers.disk}
            error={tried ? errors.disk : undefined}
            onChange={disk => set({ disk })}
          />
          <FileFields
            form={FORM}
            answers={answers}
            errors={errors}
            tried={tried}
            nodes={nodes}
            onChange={set}
            card={
              <CardField
                host={host}
                card={answers.card}
                error={tried ? errors.card : undefined}
                onChange={card => set({ card })}
              />
            }
          />
          {role === 'control' ? (
            <Typography variant="body2" color="text.secondary">
              For a control plane the join is open for 2 hours, no more and no less. The end of this
              time is for the installation, and the machine has to begin before. The request says
              until when.
            </Typography>
          ) : (
            <TextField
              select
              label="How long the join is open"
              value={ttl}
              onChange={e => setTtl(e.target.value)}
              helperText="The end of this time is for the installation, and the machine has to begin before. The request says until when."
              size="small"
              sx={{ minWidth: { sm: 320 } }}
            >
              {MACHINE_TTLS.map(t => (
                <MenuItem key={t.value} value={t.value}>
                  {t.label}
                </MenuItem>
              ))}
            </TextField>
          )}
        </>
      )}
      {error && <Alert severity="error">{error}</Alert>}
      <Stack direction="row" spacing={1}>
        {change === 'again' ? (
          <Button variant="contained" onClick={lookAgain}>
            Look at it again
          </Button>
        ) : (
          !change && (
            <Button
              variant="contained"
              onClick={submit}
              disabled={busy || refused}
              startIcon={busy ? <CircularProgress size={16} color="inherit" /> : undefined}
            >
              Add the machine
            </Button>
          )
        )}
        <Button onClick={props.onClose} disabled={busy}>
          Back to the machines
        </Button>
      </Stack>
      {ask === 'control' && !change && !refused && (
        <ControlPlaneQuestion
          host={host}
          nodes={nodes}
          onClose={() => setAsk(null)}
          onConfirm={() => setAsk('disk')}
        />
      )}
      {ask === 'disk' && !change && !refused && chosen && (
        <EraseDialog
          host={host}
          role={role}
          disk={chosen}
          name={answers.name.trim()}
          busy={busy}
          onClose={() => setAsk(null)}
          onConfirm={send}
        />
      )}
    </Stack>
  );
}

function MayBegin(props: { until: string }) {
  const left = timeLeft(props.until, useNow(1000));
  return <>Nothing is erased yet.{left && ` The machine can begin for another ${left}.`}</>;
}

/** The machine of a request, in the list: which one, how far, and what one can still do. */
export function MachineRequest({ request: r }: { request: NodeJoinRequestObject }) {
  const m = r.spec.machine;
  if (!m) {
    return null;
  }
  const state = r.status?.machine;
  const until = beginsUntil(r);
  const words = machineWords(r);
  const next = afterwards(r);
  return (
    <>
      <Typography variant="body2" sx={{ wordBreak: 'break-word' }}>
        Machine{' '}
        <MuiLink href={clusterURL(hostPath(m.host))} underline="hover">
          {m.host}
        </MuiLink>
        {words && ` (${words})`}
        {m.name && !r.status?.nodeName && (
          <>
            {' '}
            as <Mono>{m.name}</Mono>
          </>
        )}
        , disk <Mono>{m.disk.path}</Mono>
        {m.disk.serial && `, serial number ${m.disk.serial}`}
      </Typography>
      {isOpen(r) && state?.phase === 'Installing' && (
        <LinearProgress
          variant="determinate"
          value={Math.min(100, Math.max(0, state.progress ?? 0))}
          aria-label={`Installation of ${m.host}`}
          sx={{ height: 6, borderRadius: 3, my: 0.75, maxWidth: 480 }}
        />
      )}
      {!r.metadata.deletionTimestamp && isOpen(r) && (hasBegun(r) || until) && (
        <Typography variant="body2" color="text.secondary">
          {hasBegun(r) ? (
            'It cannot be taken back any more: the machine has its data. To stop it, switch the machine off.'
          ) : (
            <MayBegin until={until!} />
          )}
        </Typography>
      )}
      {next && <Typography variant="body2">{next}</Typography>}
    </>
  );
}
