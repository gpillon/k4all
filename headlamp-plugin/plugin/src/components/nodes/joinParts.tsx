/*
 * The parts of the Add node page: the code with what to type on the new
 * node, the time that is left, the alarm for a code that several machines
 * used, and the list of requests.
 */

import { Icon } from '@iconify/react';
import { Link } from '@kinvolk/headlamp-plugin/lib/CommonComponents';
import {
  Alert,
  AlertTitle,
  Box,
  Button,
  CircularProgress,
  FormControl,
  FormControlLabel,
  FormLabel,
  Radio,
  RadioGroup,
  Stack,
  Typography,
} from '@mui/material';
import React from 'react';
import { useNow } from '../../api/clock';
import { readJoinCode, useNodeGone } from '../../api/nodeJoinApi';
import { hasBegun } from '../../model/machineJoin';
import { keyOf } from '../../model/nodeFile';
import {
  ADD_NODE_DOCS_URL,
  asksForCode,
  CLOSED_SHOWN,
  codeSecret,
  isoName,
  isOpen,
  JOIN_ASKS_SINCE,
  JOIN_SCRIPT,
  joinLine,
  NodeJoinRequestObject,
  nodesOfSharedCode,
  phaseView,
  roleName,
  sortRequests,
  timeLeft,
} from '../../model/nodeJoin';
import { NodeLike } from '../../model/types';
import { Mono, Panel, TonePill } from '../common/ui';
import { ForNode } from './joinFile';
import { MachineRequest } from './machineJoin';

export function NodeLinks(props: { names: string[] }) {
  return (
    <>
      {props.names.map((name, i) => (
        <React.Fragment key={name}>
          {i > 0 && ', '}
          <Link routeName="node" params={{ name }}>
            {name}
          </Link>
        </React.Fragment>
      ))}
    </>
  );
}

/** The time that is left, every second. Not read out: a screen reader finds it when it asks. */
export function TimeLeft(props: { expiresAt?: string }) {
  const left = timeLeft(props.expiresAt, useNow(1000));
  return (
    <Box component="span" role="timer" aria-live="off" sx={{ fontVariantNumeric: 'tabular-nums' }}>
      {left ? `Open for another ${left}` : 'The time is over, the join closes now'}
    </Box>
  );
}

/**
 * Copies the text of a node on the page. Without the clipboard API (a
 * console served over plain http has none) the text is selected and copied
 * the old way; when that fails too, it stays selected for Ctrl+C.
 */
async function copyText(el: HTMLElement): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(el.textContent ?? '');
    return true;
  } catch {
    const range = document.createRange();
    range.selectNodeContents(el);
    const selection = window.getSelection();
    selection?.removeAllRanges();
    selection?.addRange(range);
    try {
      return document.execCommand('copy');
    } catch {
      return false;
    }
  }
}

function CopyLine(props: { label: string; what: string; text: string }) {
  const ref = React.useRef<HTMLElement>(null);
  const [said, setSaid] = React.useState('');
  const copy = async () => {
    const ok = !!ref.current && (await copyText(ref.current));
    setSaid(ok ? 'Copied.' : 'Your browser did not copy it. It is selected: press Ctrl+C.');
  };
  return (
    <Box sx={{ my: 1 }}>
      <Stack direction={{ xs: 'column', sm: 'row' }} spacing={1} alignItems="flex-start">
        <Box
          component="code"
          ref={ref}
          tabIndex={0}
          role="group"
          aria-label={props.label}
          sx={{
            flex: 1,
            minWidth: 0,
            width: { xs: '100%', sm: 'auto' },
            p: 1.25,
            borderRadius: 1,
            border: '1px solid',
            borderColor: 'divider',
            backgroundColor: 'action.hover',
            fontFamily: 'monospace',
            fontSize: '0.85rem',
            wordBreak: 'break-all',
          }}
        >
          {props.text}
        </Box>
        <Button
          variant="outlined"
          onClick={copy}
          startIcon={<Icon icon="mdi:content-copy" />}
          sx={{ flexShrink: 0 }}
        >
          Copy {props.what}
        </Button>
      </Stack>
      <Typography role="status" variant="body2" color="text.secondary" sx={{ minHeight: '1.5em' }}>
        {said}
      </Typography>
    </Box>
  );
}

/** Which ISO the new machine has to be installed with, before it can use a code. */
export function InstallFirst(props: { role: string; releases: string[] }) {
  const [oldest, ...newer] = props.releases;
  return (
    <Typography>
      Install the new machine first, with the ISO <b>{isoName(props.role)}</b> of{' '}
      {oldest ? (
        <>
          <b>{oldest}</b>, the {newer.length > 0 && 'oldest '}release that your nodes run.
        </>
      ) : (
        'the release that your nodes run.'
      )}
    </Typography>
  );
}

/** Why the page asks for the release of the ISO by itself. */
function WhyAsked({ releases }: { releases: string[] }) {
  return (
    <Typography sx={{ mt: 1 }}>
      {releases.length > 0
        ? `Your nodes run different releases, from ${releases[0]} to ${
            releases[releases.length - 1]
          }.`
        : 'This page does not know which release your nodes run.'}{' '}
      Until you choose, it shows the line that works with every release.
    </Typography>
  );
}

/**
 * The old and the new way to give the code, with the code in it. An
 * argument stays in the journal of the machine, what one types at a question
 * does not (gpillon/k4all#372).
 */
function TypeOnNode(props: { code: string; asks: boolean }) {
  return props.asks ? (
    <>
      <Typography>Log in to it and run:</Typography>
      <CopyLine label="Command for the new machine" what="command" text={JOIN_SCRIPT} />
      <Typography>When it asks for the code, paste this and press Enter:</Typography>
      <CopyLine label="Code" what="code" text={props.code} />
      <Typography variant="body2" color="text.secondary">
        You paste the code apart from the command, so that it does not stay in the logs of the
        machine.
      </Typography>
    </>
  ) : (
    <>
      <Typography>Log in to it and run this line:</Typography>
      <CopyLine label="Line for the new machine" what="line" text={joinLine(props.code)} />
    </>
  );
}

/**
 * The code of an open join. It is read when this is shown, lives in this
 * component only, and goes with it: the caller shows it only while the
 * request has a code (codeSecret).
 */
export function JoinCode(props: {
  secret: { namespace: string; name: string };
  role: string;
  releases: string[];
}) {
  const { namespace, name } = props.secret;
  const [code, setCode] = React.useState<string | null>(null);
  const [error, setError] = React.useState<string | null>(null);
  const [attempt, setAttempt] = React.useState(0);
  /** What the nodes say, and what the admin says instead while the question is open. */
  const known = asksForCode(props.releases);
  const [other, setOther] = React.useState(false);
  const [choice, setChoice] = React.useState<boolean | null>(null);
  const asks = choice ?? known;
  React.useEffect(() => {
    let gone = false;
    setCode(null);
    setError(null);
    readJoinCode({ namespace, name }).then(
      c => !gone && setCode(c),
      err => !gone && setError((err as Error).message)
    );
    return () => {
      gone = true;
    };
  }, [namespace, name, attempt]);
  return (
    <Box component="ol" sx={{ pl: 2.5, m: 0, '& > li': { mb: 2 } }}>
      <li>
        <InstallFirst role={props.role} releases={props.releases} />
        {known === null ? (
          <WhyAsked releases={props.releases} />
        ) : (
          <Button
            size="small"
            aria-expanded={other}
            onClick={() => {
              setOther(!other);
              setChoice(null);
            }}
            endIcon={<Icon icon={other ? 'mdi:chevron-up' : 'mdi:chevron-down'} />}
            sx={{ display: 'flex', ml: -0.5 }}
          >
            My ISO has another release
          </Button>
        )}
        {(known === null || other) && (
          <FormControl sx={{ mt: 1 }}>
            <FormLabel id="join-iso-release">The release of your ISO is</FormLabel>
            <RadioGroup
              row
              aria-labelledby="join-iso-release"
              value={asks === null ? '' : asks ? 'new' : 'old'}
              onChange={e => {
                // stays when the nodes' release becomes known meanwhile
                setOther(true);
                setChoice(e.target.value === 'new');
              }}
            >
              <FormControlLabel
                value="new"
                control={<Radio size="small" />}
                label={`${JOIN_ASKS_SINCE} or later`}
              />
              <FormControlLabel
                value="old"
                control={<Radio size="small" />}
                label={`before ${JOIN_ASKS_SINCE}`}
              />
            </RadioGroup>
          </FormControl>
        )}
      </li>
      <li>
        {error ? (
          <Alert
            severity="warning"
            action={
              <Button color="inherit" size="small" onClick={() => setAttempt(n => n + 1)}>
                Try again
              </Button>
            }
          >
            {error}
          </Alert>
        ) : code === null ? (
          <CircularProgress size={20} aria-label="Reading the code" />
        ) : (
          <TypeOnNode code={code} asks={asks ?? false} />
        )}
      </li>
      <li>
        <Typography>
          Wait here. The node appears on this page when it has joined, some seconds later.
        </Typography>
      </li>
    </Box>
  );
}

/** More than one machine used one code. At the top of the page, until the request is deleted. */
export function SharedCodeAlarm(props: { requests: NodeJoinRequestObject[] }) {
  const hit = props.requests.filter(r => nodesOfSharedCode(r).length > 0);
  if (hit.length === 0) {
    return null;
  }
  return (
    <Stack spacing={2} sx={{ mb: 3 }}>
      {hit.map(r => (
        <Alert
          key={r.metadata.uid ?? r.metadata.name}
          severity="error"
          sx={{ border: '2px solid', borderColor: 'error.main', fontSize: '1rem' }}
        >
          <AlertTitle sx={{ fontWeight: 700 }}>
            More than one machine joined with the same {keyOf(r)}
          </AlertTitle>
          <Typography>
            Nodes: <NodeLinks names={nodesOfSharedCode(r)} />
          </Typography>
          <Typography sx={{ mt: 1 }}>
            A {keyOf(r)} is for one machine. If you do not know one of these nodes, somebody else
            has used yours:{' '}
            <a href={`${ADD_NODE_DOCS_URL}#remove-a-node`} target="_blank" rel="noreferrer">
              remove that node
            </a>{' '}
            now.
            {r.spec.role === 'control' &&
              ` This ${keyOf(
                r
              )} also opened the certificates of the cluster: whoever has them keeps control of it, also when the node is gone.`}
          </Typography>
          <Typography variant="body2" sx={{ mt: 1 }}>
            This warning stays until you delete the request {r.metadata.name} below.
          </Typography>
        </Alert>
      ))}
    </Stack>
  );
}

function when(iso: string | undefined): string {
  return iso ? new Date(iso).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' }) : '';
}

/** In place of "It is Ready", which the operator said last. */
export function NodeGone({ name }: { name?: string }) {
  return (
    <>
      The machine joined as <Mono>{name}</Mono>, and its Node is not in the cluster any more.
    </>
  );
}

function RequestRow(props: {
  request: NodeJoinRequestObject;
  nodes: NodeLike[];
  shown: boolean;
  busy: boolean;
  mayDelete: boolean;
  onShow: () => void;
  onDelete: () => void;
}) {
  const { request: r } = props;
  const open = isOpen(r);
  const name = r.metadata.name;
  const machine = !!r.spec.machine;
  const close = machine ? 'Take back' : 'Close the join';
  const gone = useNodeGone(r, props.nodes);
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
          <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap>
            <b>{r.spec.role === 'control' ? 'Control plane' : 'Worker'}</b>
            <TonePill {...phaseView(r, gone)} />
            {r.status?.nodeName && !gone && <NodeLinks names={[r.status.nodeName]} />}
            <ForNode request={r} />
          </Stack>
          <Typography variant="body2" color="text.secondary" sx={{ wordBreak: 'break-word' }}>
            {name}, {when(r.metadata.creationTimestamp)}
            {codeSecret(r) && (
              <>
                . <TimeLeft expiresAt={r.status?.expiresAt} />.
              </>
            )}
          </Typography>
          <MachineRequest request={r} />
          {!props.shown && r.status?.message && !codeSecret(r) && (
            <Typography variant="body2" sx={{ wordBreak: 'break-word' }}>
              {gone ? <NodeGone name={r.status.nodeName} /> : r.status.message}
            </Typography>
          )}
        </Box>
        <Stack direction="row" spacing={1}>
          {open && !machine && !props.shown && !r.metadata.deletionTimestamp && (
            <Button
              size="small"
              onClick={props.onShow}
              aria-label={`Show the ${keyOf(r)} of ${name}`}
            >
              Show the {keyOf(r)}
            </Button>
          )}
          {props.mayDelete && !(machine && open && hasBegun(r)) && (
            <Button
              size="small"
              color={open ? 'error' : 'inherit'}
              onClick={props.onDelete}
              disabled={props.busy || !!r.metadata.deletionTimestamp}
              aria-label={open ? `${close} ${name}` : `Delete ${name} from the list`}
            >
              {open ? close : 'Delete'}
            </Button>
          )}
        </Stack>
      </Stack>
    </Box>
  );
}

export function RequestList(props: {
  requests: NodeJoinRequestObject[];
  nodes: NodeLike[];
  shownUid: string | null;
  busyUid: string | null;
  mayDelete: boolean;
  onShow: (r: NodeJoinRequestObject) => void;
  onDelete: (r: NodeJoinRequestObject) => void;
}) {
  const [all, setAll] = React.useState(false);
  const { open, closed } = sortRequests(props.requests);
  // One with an alarm is never behind "Show all": it has the button that ends the alarm.
  const visible = closed.filter(
    (r, i) => all || i < CLOSED_SHOWN || nodesOfSharedCode(r).length > 0
  );
  const hidden = closed.length - visible.length;
  return (
    <Panel title="Requests" icon="mdi:format-list-numbered">
      {props.requests.length === 0 ? (
        <Typography color="text.secondary">
          None yet. They stay here until you delete them.
        </Typography>
      ) : (
        <Box component="ul" aria-label="Requests" sx={{ m: 0, p: 0 }}>
          {[...open, ...visible].map(r => (
            <RequestRow
              key={r.metadata.uid ?? r.metadata.name}
              request={r}
              nodes={props.nodes}
              shown={r.metadata.uid === props.shownUid}
              busy={r.metadata.uid === props.busyUid}
              mayDelete={props.mayDelete}
              onShow={() => props.onShow(r)}
              onDelete={() => props.onDelete(r)}
            />
          ))}
        </Box>
      )}
      {hidden > 0 && (
        <Button size="small" onClick={() => setAll(true)} sx={{ mt: 1 }}>
          Show {hidden} older
        </Button>
      )}
    </Panel>
  );
}

/** "a worker", "a control plane". */
export const aNode = (role: string) => `a ${roleName(role)}`;
