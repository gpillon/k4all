/*
 * The way of the Add node page with a file: what the installer has to know
 * of the new machine, the download, and what to do with the file.
 *
 * The file is worth what the code is worth. It is read from its Secret when
 * the button is pressed, goes straight to the browser's downloads, and is
 * in no state of the page.
 */

import { Icon } from '@iconify/react';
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
  TextField,
  Typography,
} from '@mui/material';
import React from 'react';
import { readJoinFile } from '../../api/nodeJoinApi';
import {
  FILE_DOCS_URL,
  FILE_ISO,
  FILE_SINCE,
  FileAnswers,
  FileErrors,
  FileField,
  fileName,
  fileRelease,
  nameUse,
} from '../../model/nodeFile';
import { JoinForm, JoinRole, KUBE_VIP_DOCS_URL, NodeJoinRequestObject } from '../../model/nodeJoin';
import { NodeLike } from '../../model/types';
import { Mono } from '../common/ui';

function FileDocs(props: { section: string; children: React.ReactNode }) {
  return (
    <a href={`${FILE_DOCS_URL}#${props.section}`} target="_blank" rel="noreferrer">
      {props.children}
    </a>
  );
}

/** What the new node is for: here, and for a machine that waits. id names the question. */
export function RoleChoice(props: {
  id: string;
  role: JoinRole;
  onChange: (role: JoinRole) => void;
}) {
  return (
    <FormControl>
      <FormLabel id={props.id}>What it is for</FormLabel>
      <RadioGroup
        aria-labelledby={props.id}
        value={props.role}
        onChange={e => props.onChange(e.target.value as JoinRole)}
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
  );
}

export const SharedAddressLink = () => (
  <a href={KUBE_VIP_DOCS_URL} target="_blank" rel="noreferrer">
    how k4all does it
  </a>
);

/** The two ways to join. Only when both work: see FileLater. */
export function WayChoice(props: { way: JoinForm; onChange: (way: JoinForm) => void }) {
  return (
    <FormControl>
      <FormLabel id="join-way">How it joins</FormLabel>
      <RadioGroup
        aria-labelledby="join-way"
        value={props.way}
        onChange={e => props.onChange(e.target.value as JoinForm)}
      >
        <FormControlLabel
          value="profile"
          control={<Radio />}
          label="Download a file: the machine installs itself and joins"
        />
        <FormControlLabel
          value="command"
          control={<Radio />}
          label="Type a command: on a machine that you have installed"
        />
      </RadioGroup>
    </FormControl>
  );
}

/** Why there is no choice. */
export function FileLater() {
  return (
    <Typography variant="body2" color="text.secondary">
      When all your nodes run k4all {FILE_SINCE} or later, this page can also make a file with which
      the new machine installs itself and joins.
    </Typography>
  );
}

/** The two forms of the page are there at the same time: each has ids of its own. */
export const fieldId = (form: string, field: string) => `${form}-${field}`;

/** Brings the keyboard to the first field with an error. */
export function focusError(errors: object, form = 'join-file') {
  document.getElementById(fieldId(form, Object.keys(errors)[0]))?.focus();
}

export function FileFields(props: {
  answers: FileAnswers;
  errors: FileErrors;
  /** The admin pressed the button: an empty field is an error too. */
  tried: boolean;
  /** The nodes that the cluster has. */
  nodes: NodeLike[];
  onChange: (answers: FileAnswers) => void;
  /** Another form than the one of the file. It has a question of its own for the disk. */
  form?: string;
  /** The question for the network card, for a fixed address. */
  card?: React.ReactNode;
}) {
  const { answers: a, form = 'join-file' } = props;
  const [left, setLeft] = React.useState<Partial<Record<FileField, boolean>>>({});
  const field = (name: FileField, label: string, help: React.ReactNode, example?: string) => {
    const error = (props.tried || (left[name] && a[name].trim())) && props.errors[name];
    return (
      <TextField
        id={fieldId(form, name)}
        label={label}
        value={a[name]}
        onChange={e => props.onChange({ ...a, [name]: e.target.value })}
        onBlur={() => setLeft(l => ({ ...l, [name]: true }))}
        error={!!error}
        helperText={error || help}
        placeholder={example}
        size="small"
        fullWidth
        inputProps={{ spellCheck: false, autoCapitalize: 'none', autoComplete: 'off' }}
        {...(name === 'sshKeys' ? { multiline: true, minRows: 2, maxRows: 6 } : {})}
      />
    );
  };
  return (
    <Stack spacing={2.5} sx={{ width: '100%', maxWidth: 640 }}>
      {field(
        'name',
        'Name (optional)',
        nameUse(a.name.trim(), props.nodes)
          ? 'The cluster has a node with this name, and it is not Ready. Take the name only for the same machine, installed again.'
          : 'How the node is called in the cluster. Without one, k4all makes it.',
        'worker-7'
      )}
      {!props.form &&
        field(
          'disk',
          'Disk to erase',
          <>
            In a virtual machine with one disk: /dev/sda (SCSI, SATA) or /dev/vda (VirtIO). On a
            real machine: its name below /dev/disk/by-id/ (
            <FileDocs section="what-is-erased">how to find it</FileDocs>). When it is not there, the
            installer lists the disks of the machine and erases nothing.
          </>,
          '/dev/sda'
        )}
      <FormControl>
        <FormLabel id={fieldId(form, 'network')}>Network</FormLabel>
        <RadioGroup
          aria-labelledby={fieldId(form, 'network')}
          value={a.fixed ? 'fixed' : 'dhcp'}
          onChange={e => props.onChange({ ...a, fixed: e.target.value === 'fixed' })}
        >
          <FormControlLabel
            value="dhcp"
            control={<Radio />}
            label="The network gives the address (DHCP)"
          />
          <FormControlLabel value="fixed" control={<Radio />} label="A fixed address" />
        </RadioGroup>
      </FormControl>
      {a.fixed && (
        <>
          {props.card}
          {field('address', 'Address', 'IPv4 with the prefix of the network.', '192.0.2.20/24')}
          {field('gateway', 'Gateway', 'The router of that network.', '192.0.2.1')}
          {field('dns', 'DNS servers', 'One to three, with a comma between them.', '192.0.2.1')}
        </>
      )}
      {field(
        'sshKeys',
        'Your public SSH key',
        <>
          You log in to the new machine with it, as the user core. It is the line in a file such as{' '}
          ~/.ssh/id_ed25519.pub.
        </>,
        'ssh-ed25519 AAAA... you@laptop'
      )}
    </Stack>
  );
}

/** The upgrade that a file waits for: the operator makes it for one release. */
export function FileWaits({ releases }: { releases: string[] }) {
  return releases.length > 1 ? (
    <Alert severity="info">
      Your nodes run more than one release ({releases.join(', ')}). The file is made when the
      upgrade is over.
    </Alert>
  ) : null;
}

/** How long the browser has to take the file, before its address is let go. */
const RELEASE_MS = 10000;

/** Hands the file to the browser. Its address is of this page only, and is let go. */
function save(file: Uint8Array, name: string) {
  const url = URL.createObjectURL(new Blob([file], { type: 'application/octet-stream' }));
  const link = document.createElement('a');
  link.href = url;
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), RELEASE_MS);
}

/** An open join with a file: the download, and what to do with it. */
export function JoinFile(props: {
  request: NodeJoinRequestObject;
  secret: { namespace: string; name: string };
  releases: string[];
}) {
  const { request: r } = props;
  const [busy, setBusy] = React.useState(false);
  const [said, setSaid] = React.useState('');
  const [error, setError] = React.useState<string | null>(null);
  const gone = React.useRef(false);
  React.useEffect(() => {
    gone.current = false;
    return () => {
      gone.current = true;
    };
  }, []);
  const name = fileName(r);
  const release = fileRelease(r, props.releases);
  const download = async () => {
    setBusy(true);
    setSaid('');
    setError(null);
    try {
      const file = await readJoinFile(props.secret);
      // the join closed meanwhile: the file is worth nothing
      if (!gone.current) {
        save(file, name);
        setSaid(`Your browser saves it as ${name}. If it holds the file back, choose to keep it.`);
      }
    } catch (err) {
      setError((err as Error).message);
    }
    setBusy(false);
  };
  return (
    <>
      <Alert severity="error" icon={<Icon icon="mdi:harddisk" />}>
        <AlertTitle>
          The whole disk {r.spec.profile?.disk} of the new machine is erased, without a question
        </AlertTitle>
        Attach the file only to the machine that you want to add.
      </Alert>
      <Box component="ol" sx={{ pl: 2.5, m: 0, '& > li': { mb: 2 } }}>
        <li>
          <Button
            variant="contained"
            onClick={download}
            disabled={busy}
            startIcon={
              busy ? <CircularProgress size={16} color="inherit" /> : <Icon icon="mdi:download" />
            }
          >
            Download the file for the new machine
          </Button>
          <Typography
            role="status"
            variant="body2"
            color="text.secondary"
            sx={{ mt: 0.5, minHeight: '1.5em', wordBreak: 'break-word' }}
          >
            {said}
          </Typography>
          {error && <Alert severity="warning">{error}</Alert>}
        </li>
        <li>
          <Typography>
            Attach it to the new machine as a second disk or CD drive. For a real machine, write it
            to a USB stick of its own: <FileDocs section="make-the-volume">how to do it</FileDocs>.
          </Typography>
        </li>
        <li>
          <Typography>
            Start the machine from the ISO <b>{FILE_ISO}</b> of{' '}
            {release ? (
              <>
                <b>{release}</b>, the release of your nodes. Another release does not work.
              </>
            ) : (
              'exactly the release that your nodes run.'
            )}{' '}
            If it asks you something, it did not find the file.
          </Typography>
        </li>
        <li>
          <Typography>
            Wait here. The machine installs itself and restarts, and the node appears on this page
            when it has joined. That takes some minutes. Then delete the file, and erase the stick.
          </Typography>
        </li>
      </Box>
    </>
  );
}

/** For a screen reader and for the eyes: which machine a request is for. */
export function ForNode({ request: r }: { request: NodeJoinRequestObject }) {
  return r.spec.profile?.name && !r.status?.nodeName ? (
    <span>
      with a file for <Mono>{r.spec.profile.name}</Mono>
    </span>
  ) : null;
}
