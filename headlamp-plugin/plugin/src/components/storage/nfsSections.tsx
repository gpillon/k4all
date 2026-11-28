/*
 * The NFS parts of /k4all/settings/storage (k4all v2.7.2, k4all-operator
 * v0.7.0, capability nfs): the NFS storage switch, the "NFS servers" table
 * (features.nfs.classes, the operator's status and probe results in words,
 * Probe now), its add / edit / remove dialogs, and the "Default storage
 * class" picker (spec.storage.defaultClass). Entries and the default edit
 * the settings draft; Probe now sets the ClusterConfig's nfs-probe
 * annotation at once. A viewer sees no buttons; with an older operator the
 * section says what it needs and writes nothing.
 */

import { Icon } from '@iconify/react';
import {
  Alert,
  AlertTitle,
  Box,
  Button,
  Chip,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  FormControlLabel,
  IconButton,
  MenuItem,
  Select,
  Stack,
  Switch,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableRow,
  TextField,
  Tooltip,
  Typography,
} from '@mui/material';
import React from 'react';
import { CAPABILITY_RELEASE, CAPABILITY_SINCE } from '../../model/capabilities';
import { FEATURE_LABEL } from '../../model/components';
import { FIELDS } from '../../model/fields';
import {
  CLONE_STRATEGIES,
  defaultClassOptions,
  defaultClassWait,
  entryFromForm,
  entryProblems,
  exportOf,
  FieldProblem,
  foreignNfsClasses,
  formOf,
  isK4allClass,
  isK4allNfsClass,
  liveDefaults,
  newForm,
  NFS_COMPONENT,
  NFS_DEFAULTS,
  NFS_DOCS_URL,
  NFS_DRIVER,
  NFS_NAMESPACE,
  NFS_VERSIONS,
  nfsClasses,
  NfsField,
  NfsForm,
  NfsRow,
  nfsRows,
  NOTES,
  ON_DELETE,
  pickerValue,
  probeAsked,
  ProbeView,
  probeView,
  PV_NAME,
  PVC_NAME,
  PVC_NAMESPACE,
  RECLAIM_POLICIES,
  removalCheck,
  secretName,
  setDefaultClass,
  setNfsClasses,
  skippedEntries,
  SUGGESTED_SUB_DIR,
  volumesText,
} from '../../model/nfs';
import {
  ClusterConfigObject,
  DEFAULT_CLASS_ANNOTATION,
  NFSClass,
  NFSClassStatus,
  ReleaseManifestObject,
  StorageClassLike,
} from '../../model/types';
import { formatDuration } from '../../model/upgrades';
import { ApplyBadge, CapabilityChip, Mono, Panel, SettingRow, TonePill } from '../common/ui';
import { FieldMessages, isChanged, SectionProps } from '../settings/common';
import { FeatureDef } from '../settings/FeaturesSection';

export const NFS_FEATURE: FeatureDef = {
  key: 'nfs',
  icon: 'mdi:nas',
  label: FEATURE_LABEL.nfs,
  help: FIELDS.nfsEnabled.help,
};

/** What the NFS switch adds under itself: the snapshot controller it brings along. */
export function NfsFeatureNote(props: Pick<SectionProps, 'draft' | 'base'>) {
  const { draft, base } = props;
  const others = draft.features?.virt?.enabled === true || draft.features?.rook?.enabled === true;
  if (base.features?.nfs?.enabled === true || others) {
    return null;
  }
  return (
    <Typography variant="body2" color="text.secondary" sx={{ mt: 1.5 }}>
      With neither Virtualization nor Rook/Ceph on, turning NFS storage on also installs the
      snapshot controller (<Mono>snapshot-controller</Mono>), for the volume snapshots of the NFS
      classes.
    </Typography>
  );
}

/** "NFS servers need k4all v2.7.2", for an operator that would prune the fields. */
export function NfsCapabilityNotice(props: { operatorVersion: string | null }) {
  return (
    <Alert severity="info" icon={<Icon icon="mdi:timer-sand" />}>
      <AlertTitle>NFS servers need k4all {CAPABILITY_RELEASE.nfs}</AlertTitle>
      This cluster runs k4all-operator {props.operatorVersion ?? 'of an unknown version'}, whose
      ClusterConfig has no NFS fields (they come with {CAPABILITY_SINCE.nfs}): nothing is written
      here. Upgrade the cluster from the Upgrades page to {CAPABILITY_RELEASE.nfs} or later.
    </Alert>
  );
}

function ago(at: string | undefined, now: number): string | undefined {
  const t = at ? Date.parse(at) : NaN;
  if (Number.isNaN(t)) {
    return undefined;
  }
  const ms = Math.max(0, now - t);
  return ms < 3000 ? 'just now' : `${formatDuration(ms)} ago`;
}

/** A probe result in words: the pill, the sentences, the operator's message and the age. */
export function ProbeResult(props: { view: ProbeView; now: number }) {
  const { view } = props;
  const age = ago(view.at, props.now);
  return (
    <Stack spacing={0.5} sx={{ minWidth: 220, maxWidth: 420 }}>
      <Box>
        <TonePill tone={view.tone} busy={view.busy} label={view.label} />
      </Box>
      {view.lines.map(l => (
        <Typography
          key={l.text}
          variant="body2"
          color={
            l.severity === 'error'
              ? 'error'
              : l.severity === 'warning'
              ? 'warning.main'
              : l.severity === 'success'
              ? 'text.primary'
              : 'text.secondary'
          }
        >
          {l.text}
          {l.docs && (
            <>
              {' '}
              <a href={NFS_DOCS_URL} target="_blank" rel="noreferrer">
                How to set up the server
              </a>
            </>
          )}
        </Typography>
      ))}
      {view.detail && (
        <Typography variant="caption" color="text.secondary" sx={{ display: 'block' }}>
          k4all-operator: {view.detail}
        </Typography>
      )}
      {age && (
        <Typography variant="caption" color="text.secondary">
          {view.state === 'running' || view.state === 'asked' ? 'Started' : 'Probed'} {age}
        </Typography>
      )}
    </Stack>
  );
}

// ---------------------------------------------------------------- the table

export interface NfsServersPanelProps extends SectionProps {
  /** null until read. */
  storageClasses: StorageClassLike[] | null;
  rm: ReleaseManifestObject | null;
  /** The ClusterConfig as read, for the nfs-probe annotation. */
  cc: ClusterConfigObject | null;
  /** Sets the nfs-probe annotation for the entry; rejects with the error to show. */
  onProbe: (entry: string) => Promise<void>;
  /** For the probe ages; Date.now() by default. */
  now?: number;
}

type Editing = { mode: 'add' } | { mode: 'edit'; name: string } | null;

/** features.nfs.classes: one row per entry, its status and probe, with add, edit, remove and Probe now. */
export function NfsServersPanel(props: NfsServersPanelProps) {
  const { draft, base, update, caps } = props;
  const [editing, setEditing] = React.useState<Editing>(null);
  const [removing, setRemoving] = React.useState<string | null>(null);
  // Probe now clicked here: the entry and its probe.at then, "probing" until it changes.
  const [pending, setPending] = React.useState<Record<string, string | null>>({});
  const [probeError, setProbeError] = React.useState<string | null>(null);
  const now = props.now ?? Date.now();
  const editable = !props.disabled && caps.nfs;
  const statuses = props.status?.features?.nfs?.classes ?? [];
  const rows = nfsRows(draft, base, statuses);
  const entries = nfsClasses(draft);
  const savedOn = base.features?.nfs?.enabled === true;
  const draftOn = draft.features?.nfs?.enabled === true;
  const asked = probeAsked(props.cc);
  const skipped = skippedFrom(props.rm);
  const classes = props.storageClasses ?? [];
  const foreign = foreignNfsClasses(classes);
  const write = (next: NFSClass[]) => update(d => setNfsClasses(d, next));

  if (!caps.nfs) {
    return (
      <Panel title="NFS servers" icon="mdi:nas" id="nfs">
        <NfsCapabilityNotice operatorVersion={caps.operatorVersion} />
      </Panel>
    );
  }

  const probeNow = async (name: string, at: string | null) => {
    setProbeError(null);
    setPending(p => ({ ...p, [name]: at }));
    try {
      await props.onProbe(name);
    } catch (err) {
      setPending(p => {
        const next = { ...p };
        delete next[name];
        return next;
      });
      setProbeError(
        `Probe now for ${name} failed: ${(err as { message?: string })?.message ?? String(err)}`
      );
    }
  };

  const editEntry =
    editing?.mode === 'edit' ? entries.find(e => e.name === editing.name) : undefined;
  const removeEntry = removing ? entries.find(e => e.name === removing) : undefined;
  const removeStatus = removing ? statuses.find(s => s.name === removing) : undefined;

  return (
    <Panel
      title="NFS servers"
      icon="mdi:nas"
      id="nfs"
      action={
        editable ? (
          <Button
            size="small"
            variant="outlined"
            startIcon={<Icon icon="mdi:plus" />}
            onClick={() => setEditing({ mode: 'add' })}
          >
            Add an NFS server
          </Button>
        ) : undefined
      }
    >
      <Stack spacing={1.5}>
        <Typography variant="body2" color="text.secondary">
          Each entry becomes a StorageClass of <Mono>{NFS_DRIVER}</Mono>, named after it: shared
          (ReadWriteMany) filesystem volumes on one export of one server. VMs on them live-migrate,
          and Hangar offers them as shared datastores. k4all checks each server through its class (a
          probe) and says what it finds.
        </Typography>
        {!draftOn && entries.length > 0 && (
          <Alert severity="info" sx={{ py: 0 }}>
            NFS storage is off: turn it on to make these StorageClasses.
          </Alert>
        )}
        {probeError && (
          <Alert severity="error" onClose={() => setProbeError(null)}>
            {probeError}
          </Alert>
        )}
        {rows.length === 0 ? (
          <Typography variant="body2" color="text.secondary">
            No NFS server yet.
            {editable ? ' Add one: k4all makes its StorageClass and probes the server.' : ''}
          </Typography>
        ) : (
          <Box sx={{ overflowX: 'auto' }}>
            <Table size="small" aria-label="NFS servers">
              <TableHead>
                <TableRow>
                  <TableCell>Name</TableCell>
                  <TableCell>Server:share</TableCell>
                  <TableCell>NFS version</TableCell>
                  <TableCell>Reclaim policy</TableCell>
                  <TableCell>On delete</TableCell>
                  <TableCell>Default for VMs</TableCell>
                  <TableCell>Volumes</TableCell>
                  <TableCell>Probe</TableCell>
                  {editable && (
                    <TableCell>
                      <Box component="span" sx={visuallyHidden}>
                        Actions
                      </Box>
                    </TableCell>
                  )}
                </TableRow>
              </TableHead>
              <TableBody>
                {rows.map(row => (
                  <NfsTableRow
                    key={`${row.kind}:${row.name}`}
                    row={row}
                    now={now}
                    editable={editable}
                    savedOn={savedOn}
                    asked={
                      asked.includes(row.name) ||
                      (row.name in pending && pending[row.name] === (row.status?.probe?.at ?? null))
                    }
                    skipped={skipped[row.name]}
                    isDefault={(draft.storage?.defaultClass ?? '') === row.name}
                    onEdit={() => setEditing({ mode: 'edit', name: row.name })}
                    onRemove={() => {
                      const entry = row.entry!;
                      const check = removalCheck(entry, row.status, draft);
                      if (check.blocked) {
                        return;
                      }
                      if (check.confirm) {
                        setRemoving(entry.name);
                      } else {
                        write(entries.filter(e => e.name !== entry.name));
                      }
                    }}
                    onUndo={() => write([...entries, row.saved!])}
                    onProbe={() => probeNow(row.name, row.status?.probe?.at ?? null)}
                    draftSpec={draft}
                  />
                ))}
              </TableBody>
            </Table>
          </Box>
        )}
        <FieldMessages issues={props.issues} field="nfsClasses" />
        {rows.some(r => r.kind !== 'leftover') && (
          <Typography variant="body2" color="text.secondary">
            k4all owns every field of these StorageClasses and of their Secrets{' '}
            <Mono>{NFS_NAMESPACE}/&lt;name&gt;-mount-options</Mono> (the label{' '}
            <Mono>k4all.magesgate.com/component: csi-driver-nfs</Mono> and the annotation{' '}
            <Mono>k4all.magesgate.com/nfs-class</Mono> mark them): a change made elsewhere is put
            back, and other consoles show them read-only. Change them here.
          </Typography>
        )}
        {foreign.length > 0 && (
          <Alert severity="info">
            StorageClasses of <Mono>{NFS_DRIVER}</Mono> that k4all did not make:{' '}
            {foreign.map((c, i) => (
              <React.Fragment key={c.metadata.name}>
                {i > 0 && ', '}
                <Mono>{c.metadata.name}</Mono>
              </React.Fragment>
            ))}
            . k4all leaves them alone; their volumes also keep csi-driver-nfs installed while they
            exist.
          </Alert>
        )}
      </Stack>
      {editing && (
        <NfsClassDialog
          original={editEntry}
          others={entries.filter(e => e.name !== editEntry?.name)}
          storageClasses={classes}
          onClose={() => setEditing(null)}
          onSave={entry => {
            write(
              editEntry
                ? entries.map(e => (e.name === editEntry.name ? entry : e))
                : [...entries, entry]
            );
            setEditing(null);
          }}
        />
      )}
      <RemoveNfsDialog
        entry={removeEntry}
        status={removeStatus}
        draft={draft}
        onClose={() => setRemoving(null)}
        onRemove={() => {
          write(entries.filter(e => e.name !== removing));
          setRemoving(null);
        }}
      />
    </Panel>
  );
}

const visuallyHidden = {
  position: 'absolute',
  width: 1,
  height: 1,
  overflow: 'hidden',
  clip: 'rect(0 0 0 0)',
  whiteSpace: 'nowrap',
} as const;

/** The entries csi-driver-nfs's hook skips (a class of that name k4all did not make). */
function skippedFrom(rm: ReleaseManifestObject | null): Record<string, string> {
  return skippedEntries(rm?.status?.components?.[NFS_COMPONENT]);
}

function NfsTableRow(props: {
  row: NfsRow;
  now: number;
  editable: boolean;
  /** NFS was on in the saved settings: the operator makes the classes. */
  savedOn: boolean;
  asked: boolean;
  skipped?: string;
  isDefault: boolean;
  draftSpec: SectionProps['draft'];
  onEdit: () => void;
  onRemove: () => void;
  onUndo: () => void;
  onProbe: () => void;
}) {
  const { row } = props;
  const e = row.entry ?? row.saved;
  const status: NFSClassStatus | undefined = row.status;
  const view = probeView(status?.probe, props.asked);
  const made = !!status?.storageClass;
  const removal = row.entry ? removalCheck(row.entry, status, props.draftSpec) : {};
  const canProbe =
    props.editable &&
    row.kind === 'entry' &&
    !!row.saved &&
    props.savedOn &&
    made &&
    view.state !== 'running' &&
    view.state !== 'asked';

  let classNote: React.ReactNode = null;
  if (row.kind === 'leftover') {
    classNote = `Removed; ${volumesText(status)} still use${
      (status?.persistentVolumes ?? 0) === 1 ? 's' : ''
    } it.`;
  } else if (row.kind === 'removing') {
    classNote = 'Removed from the settings: saved with Review changes.';
  } else if (row.isNew) {
    classNote = 'New: made once saved.';
  } else if (!props.savedOn) {
    classNote = 'No StorageClass while NFS storage is off.';
  } else if (props.skipped) {
    classNote = null; // the alert below says it
  } else if (made) {
    // The operator reports a class only when it carries k4all's marks.
    classNote = 'Managed by k4all';
  } else {
    classNote = 'StorageClass not made yet.';
  }

  return (
    <>
      <TableRow
        sx={{
          verticalAlign: 'top',
          opacity: row.kind === 'removing' ? 0.6 : 1,
          '& td': props.skipped ? { borderBottom: 'none' } : undefined,
        }}
      >
        <TableCell>
          <Stack spacing={0.5}>
            <Stack direction="row" spacing={0.75} alignItems="center" flexWrap="wrap" useFlexGap>
              <Box component="span" sx={{ whiteSpace: 'nowrap' }}>
                <Mono>{row.name}</Mono>
              </Box>
              {row.isNew && <Chip size="small" color="primary" label="new" sx={chipSx} />}
              {row.kind === 'entry' && row.changed && (
                <Chip size="small" color="primary" label="changed" sx={chipSx} />
              )}
              {row.kind === 'removing' && (
                <Chip size="small" color="warning" label="will be removed" sx={chipSx} />
              )}
              {props.isDefault && (
                <Chip size="small" variant="outlined" label="default class" sx={chipSx} />
              )}
            </Stack>
            {classNote && (
              <Typography variant="caption" color="text.secondary">
                {classNote}
              </Typography>
            )}
          </Stack>
        </TableCell>
        <TableCell sx={{ whiteSpace: 'nowrap' }}>{e ? <Mono>{exportOf(e)}</Mono> : '—'}</TableCell>
        <TableCell>{e ? e.nfsVersion || `${NFS_DEFAULTS.nfsVersion}` : '—'}</TableCell>
        <TableCell>{e ? e.reclaimPolicy || NFS_DEFAULTS.reclaimPolicy : '—'}</TableCell>
        <TableCell>{e ? e.onDelete || NFS_DEFAULTS.onDelete : '—'}</TableCell>
        <TableCell>{e?.defaultForVMs ? 'yes' : '—'}</TableCell>
        <TableCell>{row.isNew ? '—' : volumesText(status)}</TableCell>
        <TableCell>
          {row.kind === 'entry' && !row.isNew && props.savedOn ? (
            <ProbeResult view={view} now={props.now} />
          ) : (
            '—'
          )}
        </TableCell>
        {props.editable && (
          <TableCell align="right" sx={{ whiteSpace: 'nowrap' }}>
            {row.kind === 'entry' && (
              <>
                {canProbe && (
                  <Button size="small" onClick={props.onProbe} aria-label={`Probe ${row.name} now`}>
                    Probe now
                  </Button>
                )}
                <Tooltip title={`Edit ${row.name}`}>
                  <IconButton size="small" aria-label={`Edit ${row.name}`} onClick={props.onEdit}>
                    <Icon icon="mdi:pencil-outline" />
                  </IconButton>
                </Tooltip>
                <Tooltip title={removal.blocked ?? `Remove ${row.name}`}>
                  <span>
                    <IconButton
                      size="small"
                      aria-label={`Remove ${row.name}`}
                      disabled={!!removal.blocked}
                      onClick={props.onRemove}
                    >
                      <Icon icon="mdi:delete-outline" />
                    </IconButton>
                  </span>
                </Tooltip>
              </>
            )}
            {row.kind === 'removing' && (
              <Button size="small" onClick={props.onUndo} aria-label={`Keep ${row.name}`}>
                Keep
              </Button>
            )}
          </TableCell>
        )}
      </TableRow>
      {props.skipped && (
        <TableRow>
          <TableCell colSpan={props.editable ? 9 : 8} sx={{ pt: 0 }}>
            <Alert severity="warning" sx={{ py: 0 }}>
              {props.skipped}
            </Alert>
          </TableCell>
        </TableRow>
      )}
    </>
  );
}

const chipSx = { height: 20, fontSize: '0.7rem' };

// --------------------------------------------------------------- the dialog

export interface NfsClassDialogProps {
  /** The entry to edit; absent: a new one. */
  original?: NFSClass;
  /** The other entries (names and the default for VMs). */
  others: NFSClass[];
  storageClasses: StorageClassLike[];
  onClose: () => void;
  onSave: (entry: NFSClass) => void;
}

/** Add or edit an entry, checked as the CRD checks it before anything is sent. */
export function NfsClassDialog(props: NfsClassDialogProps) {
  const { original } = props;
  const editing = !!original;
  const [form, setForm] = React.useState<NfsForm>(() => (original ? formOf(original) : newForm()));
  const [touched, setTouched] = React.useState(false);
  const entry = entryFromForm(form, original);
  const problems = entryProblems(entry, { others: props.others, original });
  const set = <K extends NfsField>(field: K, value: NfsForm[K]) =>
    setForm(f => ({ ...f, [field]: value }));
  const problemOf = (field: NfsField) => problems.find(p => p.field === field)?.message;
  // Required fields say they are missing only once the user typed or tried to save.
  const shown = (field: NfsField) => {
    const p = problemOf(field);
    if (!p) {
      return undefined;
    }
    const empty = field === 'name' || field === 'server' || field === 'share';
    return touched || !empty || form[field] !== '' ? p : undefined;
  };
  const taken =
    !editing && form.name
      ? props.storageClasses.find(c => c.metadata.name === form.name && !isK4allNfsClass(c))
      : undefined;
  const save = () => {
    setTouched(true);
    if (problems.length === 0) {
      props.onSave(entry);
    }
  };
  const recreateNote = editing ? NOTES.recreate : undefined;
  const newVolumesNote = editing ? NOTES.newVolumes : undefined;
  const helper = (problem: string | undefined, ...notes: (string | undefined)[]) =>
    problem ?? (notes.filter(Boolean).join(' ') || undefined);

  return (
    <Dialog open onClose={props.onClose} maxWidth="md" fullWidth>
      <DialogTitle>
        {editing ? `Edit the NFS server ${original!.name}` : 'Add an NFS server'}
      </DialogTitle>
      <DialogContent dividers>
        <Stack spacing={2}>
          <TextField
            id="k4all-nfs-name"
            label="Name"
            size="small"
            value={form.name}
            disabled={editing}
            onChange={e => set('name', e.target.value.trim())}
            error={!!shown('name')}
            helperText={helper(
              shown('name'),
              editing
                ? 'The StorageClass name: to rename it, add a new entry.'
                : 'The StorageClass name, such as nas: lowercase letters, digits and "-".'
            )}
            inputProps={{ spellCheck: false }}
          />
          {taken && (
            <Alert severity="warning" sx={{ py: 0 }}>
              A StorageClass {taken.metadata.name} exists and k4all did not make it: k4all would
              skip this entry. Delete that StorageClass, or give the entry another name.
            </Alert>
          )}
          <Stack direction={{ xs: 'column', sm: 'row' }} spacing={2}>
            <TextField
              id="k4all-nfs-server"
              label="Server"
              size="small"
              value={form.server}
              disabled={editing}
              onChange={e => set('server', e.target.value.trim())}
              error={!!shown('server')}
              helperText={helper(
                shown('server'),
                editing ? NOTES.serverShare : 'An IP address or a name the nodes resolve.'
              )}
              placeholder="nas.example.lan"
              sx={{ flex: 1 }}
              inputProps={{ spellCheck: false }}
            />
            <TextField
              id="k4all-nfs-share"
              label="Share"
              size="small"
              value={form.share}
              disabled={editing}
              onChange={e => set('share', e.target.value.trim())}
              error={!!shown('share')}
              helperText={helper(
                shown('share'),
                editing ? NOTES.serverShare : 'The export path on the server.'
              )}
              placeholder="/mnt/tank/k8s"
              sx={{ flex: 1 }}
              inputProps={{ spellCheck: false }}
            />
          </Stack>
          {!editing && (
            <Typography variant="body2" color="text.secondary">
              Server and share cannot change later: volumes keep the export they were made on.
            </Typography>
          )}
          <TextField
            id="k4all-nfs-version"
            select
            label="NFS version"
            size="small"
            value={form.nfsVersion}
            onChange={e => set('nfsVersion', e.target.value)}
            helperText={helper(shown('nfsVersion'), newVolumesNote)}
            error={!!shown('nfsVersion')}
            sx={{ maxWidth: 260 }}
          >
            {NFS_VERSIONS.map(v => (
              <MenuItem key={v} value={v}>
                {v === NFS_DEFAULTS.nfsVersion ? `${v} (default)` : v}
              </MenuItem>
            ))}
          </TextField>
          {form.nfsVersion !== NFS_DEFAULTS.nfsVersion && (
            <Alert severity="warning" sx={{ py: 0 }}>
              {NOTES.version}
            </Alert>
          )}
          <TextField
            id="k4all-nfs-mount-options"
            label="Mount options, one per line"
            size="small"
            multiline
            minRows={2}
            value={form.mountOptions}
            onChange={e => set('mountOptions', e.target.value)}
            error={!!shown('mountOptions')}
            helperText={helper(
              problems
                .filter(p => p.field === 'mountOptions')
                .map(p => p.message)
                .join(' ') || undefined,
              `k4all mounts with nfsvers=${
                form.nfsVersion
              } and hard first; add others such as noatime or nconnect=4. They go to the Secret ${NFS_NAMESPACE}/${secretName(
                form.name || '<name>'
              )}, which k4all owns.`,
              newVolumesNote
            )}
            inputProps={{ spellCheck: false, style: { fontFamily: 'monospace' } }}
          />
          <TextField
            id="k4all-nfs-subdir"
            label="Folder of each volume (subDir)"
            size="small"
            value={form.subDir}
            onChange={e => set('subDir', e.target.value.trim())}
            error={!!shown('subDir')}
            helperText={helper(
              shown('subDir'),
              `Under the share, from ${PVC_NAMESPACE}, ${PVC_NAME} and ${PV_NAME}. Empty: one folder per volume, named after its PersistentVolume.`,
              recreateNote
            )}
            placeholder={SUGGESTED_SUB_DIR}
            inputProps={{ spellCheck: false, style: { fontFamily: 'monospace' } }}
          />
          <Stack direction={{ xs: 'column', sm: 'row' }} spacing={2}>
            <TextField
              id="k4all-nfs-reclaim"
              select
              label="Reclaim policy"
              size="small"
              value={form.reclaimPolicy}
              onChange={e => set('reclaimPolicy', e.target.value)}
              helperText={helper(
                shown('reclaimPolicy'),
                'What happens to a volume whose claim is deleted.',
                recreateNote
              )}
              sx={{ flex: 1 }}
            >
              {RECLAIM_POLICIES.map(v => (
                <MenuItem key={v} value={v}>
                  {v === NFS_DEFAULTS.reclaimPolicy ? `${v} (default)` : v}
                </MenuItem>
              ))}
            </TextField>
            <TextField
              id="k4all-nfs-on-delete"
              select
              label="On delete"
              size="small"
              value={form.onDelete}
              onChange={e => set('onDelete', e.target.value)}
              helperText={helper(
                shown('onDelete'),
                "What the driver does with a deleted volume's folder (archive renames it archived-<folder>).",
                recreateNote
              )}
              sx={{ flex: 1 }}
            >
              {ON_DELETE.map(v => (
                <MenuItem key={v} value={v}>
                  {v === NFS_DEFAULTS.onDelete ? `${v} (default)` : v}
                </MenuItem>
              ))}
            </TextField>
            <TextField
              id="k4all-nfs-mode"
              label="Mount permissions"
              size="small"
              value={form.mountPermissions}
              onChange={e => set('mountPermissions', e.target.value.trim())}
              error={!!shown('mountPermissions')}
              helperText={helper(
                shown('mountPermissions'),
                "The octal mode of a new volume's folder; 0 leaves it as the server makes it.",
                recreateNote
              )}
              sx={{ flex: 1 }}
              inputProps={{ spellCheck: false }}
            />
          </Stack>
          <Box>
            <FormControlLabel
              control={
                <Switch
                  checked={form.defaultForVMs}
                  onChange={(_, checked) => set('defaultForVMs', checked)}
                  inputProps={{ 'aria-label': 'Default for VMs' }}
                />
              }
              label="Default for VMs"
            />
            <Typography
              variant="body2"
              color={shown('defaultForVMs') ? 'error' : 'text.secondary'}
              sx={{ ml: 0.5 }}
            >
              {shown('defaultForVMs') ??
                "The default StorageClass of VM disks (KubeVirt's storageclass.kubevirt.io/is-default-virt-class). At most one class."}
            </Typography>
          </Box>
          <TextField
            id="k4all-nfs-clone"
            select
            label="Clone strategy"
            size="small"
            value={form.cloneStrategy}
            onChange={e => set('cloneStrategy', e.target.value)}
            helperText="How CDI clones volumes of this class (VM disks from an image)."
            sx={{ maxWidth: 320 }}
            SelectProps={{ displayEmpty: true }}
            InputLabelProps={{ shrink: true }}
          >
            {CLONE_STRATEGIES.map(v => (
              <MenuItem key={v || 'default'} value={v}>
                {v || "CDI's choice (default)"}
              </MenuItem>
            ))}
          </TextField>
          {touched && problems.length > 0 && (
            <Alert severity="error" sx={{ py: 0 }}>
              {problems.length === 1 ? 'One field needs' : `${problems.length} fields need`} a
              change: {problems.map((p: FieldProblem) => p.message).join(' ')}
            </Alert>
          )}
          <Typography variant="body2" color="text.secondary">
            This changes the settings below; nothing reaches the cluster until you review and apply
            them.
          </Typography>
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={props.onClose}>Cancel</Button>
        <Button variant="contained" onClick={save} disabled={touched && problems.length > 0}>
          {editing ? 'Done' : 'Add'}
        </Button>
      </DialogActions>
    </Dialog>
  );
}

/** Removing an entry with volumes: they keep working, new volumes cannot use the class. */
export function RemoveNfsDialog(props: {
  entry?: NFSClass;
  status?: NFSClassStatus;
  draft: SectionProps['draft'];
  onClose: () => void;
  onRemove: () => void;
}) {
  const check = props.entry ? removalCheck(props.entry, props.status, props.draft) : {};
  return (
    <Dialog open={!!props.entry && !!check.confirm} onClose={props.onClose} maxWidth="sm" fullWidth>
      <DialogTitle>Remove the NFS server {props.entry?.name}?</DialogTitle>
      <DialogContent dividers>
        <Typography>{check.confirm}</Typography>
      </DialogContent>
      <DialogActions>
        <Button onClick={props.onClose}>Cancel</Button>
        <Button variant="contained" color="warning" onClick={props.onRemove}>
          Remove
        </Button>
      </DialogActions>
    </Dialog>
  );
}

// ------------------------------------------------------- the default class

export interface DefaultClassPanelProps extends SectionProps {
  /** null until read. */
  storageClasses: StorageClassLike[] | null;
  rm: ReleaseManifestObject | null;
}

/** spec.storage.defaultClass: the picker, the live default, topolvm's wait, a foreign default. */
export function DefaultClassPanel(props: DefaultClassPanelProps) {
  const { draft, base, update, caps } = props;
  const info = FIELDS.storageDefaultClass;
  const options = defaultClassOptions(draft);
  const value = pickerValue(draft);
  const live = props.storageClasses ? liveDefaults(props.storageClasses) : null;
  const foreign = (live ?? []).filter(sc => !isK4allClass(sc));
  const wait = defaultClassWait(props.rm);
  const editable = !props.disabled && caps.nfs;
  return (
    <Panel title="Default storage class" icon="mdi:star-outline" id="default-class">
      <SettingRow
        label={info.label}
        htmlFor="k4all-default-class"
        help={info.help}
        badge={caps.nfs ? <ApplyBadge mode="live" /> : <CapabilityChip id="nfs" />}
        changed={isChanged(props, info.path)}
        last
        control={
          <Select
            id="k4all-default-class"
            size="small"
            value={value}
            displayEmpty
            disabled={!editable}
            onChange={e => update(d => setDefaultClass(d, base, e.target.value as string))}
            inputProps={{ 'aria-label': info.label }}
            sx={{ minWidth: 260 }}
          >
            {options.map(o => (
              <MenuItem key={o.value || 'topolvm'} value={o.value}>
                {o.label}
              </MenuItem>
            ))}
          </Select>
        }
        messages={
          <Stack spacing={1}>
            <FieldMessages issues={props.issues} field="storageDefaultClass" />
            {wait && (
              <Alert severity="info" sx={{ py: 0 }}>
                <Mono>topolvm</Mono>: {wait}
              </Alert>
            )}
            <Typography variant="body2" color="text.secondary" component="div">
              Now the default:{' '}
              {live === null ? (
                'checking…'
              ) : live.length === 0 ? (
                'none'
              ) : (
                <Stack
                  component="span"
                  direction="row"
                  spacing={0.75}
                  flexWrap="wrap"
                  useFlexGap
                  sx={{ display: 'inline-flex', verticalAlign: 'middle' }}
                  aria-label="The default StorageClasses now"
                >
                  {live.map(sc => (
                    <TonePill
                      key={sc.metadata.name}
                      tone={isK4allClass(sc) ? 'success' : 'warning'}
                      label={sc.metadata.name}
                    />
                  ))}
                </Stack>
              )}
            </Typography>
            {foreign.length > 0 && (
              <Alert severity="warning" sx={{ py: 0 }}>
                {foreign.map(sc => sc.metadata.name).join(', ')}{' '}
                {foreign.length === 1 ? 'is' : 'are'} also annotated as the default, and k4all did
                not make {foreign.length === 1 ? 'it' : 'them'}: two defaults exist, and Kubernetes
                gives a claim that names no class the newest ({live![0].metadata.name}). Remove the
                annotation <Mono>{DEFAULT_CLASS_ANNOTATION}</Mono> from{' '}
                {foreign.length === 1 ? 'it' : 'them'} to leave the choice to this setting.
              </Alert>
            )}
          </Stack>
        }
      />
    </Panel>
  );
}
