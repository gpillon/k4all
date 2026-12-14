/*
 * The parts of /k4all/settings/backup: Velero's install settings
 * (features.velero: the node agent, the volume method and how long backups
 * are kept), the way to Cellar, and what turning Velero off does. Everything
 * else about backups (storage locations, schedules, backups, restores) is
 * Cellar's: this page reads and writes only the ClusterConfig.
 */

import { Icon } from '@iconify/react';
import {
  Alert,
  Box,
  Button,
  MenuItem,
  Select,
  Stack,
  Switch,
  TextField,
  Typography,
} from '@mui/material';
import React from 'react';
import { FIELDS } from '../../model/fields';
import {
  backupTTL,
  effectiveVolumeMethod,
  formatLifetime,
  needsNodeAgent,
  nodeAgentOn,
  parseGoDuration,
  setBackupTTL,
  setNodeAgent,
  setVolumeMethod,
  VELERO_DEFAULT_TTL,
  VOLUME_METHOD_LABEL,
  VOLUME_METHOD_TEXT,
  VOLUME_METHODS,
  VolumeMethodChoice,
  volumeMethodChoice,
} from '../../model/velero';
import { ApplyBadge, CapabilityChip, Mono, Panel, SettingRow } from '../common/ui';
import { FieldMessages, isChanged, SectionProps } from '../settings/common';

/** A badge for a features.velero field: Live, or which operator brings it. */
function Badge(props: { has: boolean }) {
  return props.has ? <ApplyBadge mode="live" /> : <CapabilityChip id="velero" />;
}

/** Under Velero's switch: Cellar, and the way to it while Headlamp has its plugin. */
export function CellarNote(props: { enabled: boolean; cellarURL: string | null }) {
  if (props.cellarURL) {
    return (
      <Stack direction="row" spacing={1} alignItems="center" sx={{ mt: 1.5 }}>
        <Typography variant="body2" color="text.secondary" sx={{ flex: 1 }}>
          Storage locations, schedules, backups and restores are managed in Cellar.
        </Typography>
        <Button size="small" href={props.cellarURL} startIcon={<Icon icon="mdi:open-in-new" />}>
          Open Cellar
        </Button>
      </Stack>
    );
  }
  if (!props.enabled) {
    return null;
  }
  return (
    <Typography variant="body2" color="text.secondary" sx={{ mt: 1.5 }}>
      Cellar, the backup console, comes with Velero. Once Headlamp has loaded its plugin (reload the
      page after the install), Open Cellar shows here.
    </Typography>
  );
}

/** What turning Velero off does, and what it never does. */
export function VeleroOffPanel() {
  return (
    <Panel title="Turning Velero off" icon="mdi:information-outline">
      <Stack component="ul" spacing={0.75} sx={{ m: 0, pl: 2.5 }}>
        <Typography component="li" variant="body2">
          k4all-operator refuses while a backup or a restore runs: the switch says so, and Velero
          goes once it has ended. Cellar goes with it.
        </Typography>
        <Typography component="li" variant="body2">
          Velero&apos;s CRDs stay, with what Cellar made: storage locations, schedules, backups.
        </Typography>
        <Typography component="li" variant="body2">
          Every backup in the storage locations stays. Turned on again, Velero finds them.
        </Typography>
      </Stack>
    </Panel>
  );
}

const METHOD_OPTIONS = (agent: boolean): { value: VolumeMethodChoice; label: string }[] => [
  {
    value: 'default',
    label: `Not set: ${VOLUME_METHOD_LABEL[agent ? 'SnapshotAndCopy' : 'Snapshot'].toLowerCase()}`,
  },
  ...VOLUME_METHODS.map(m => ({ value: m, label: VOLUME_METHOD_LABEL[m] })),
];

/** The three methods in plain words, the one backups get marked. */
function MethodList(props: { effective: string; agent: boolean }) {
  return (
    <Stack spacing={1} sx={{ maxWidth: 760 }}>
      {VOLUME_METHODS.map(m => {
        const chosen = m === props.effective;
        const unavailable = needsNodeAgent(m) && !props.agent;
        return (
          <Box
            key={m}
            sx={theme => ({
              pl: 1.25,
              borderLeft: `2px solid ${
                chosen ? theme.palette.primary.main : theme.palette.divider
              }`,
            })}
          >
            <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap>
              <Typography variant="body2" sx={{ fontWeight: 600 }}>
                {VOLUME_METHOD_LABEL[m]}
              </Typography>
              {chosen && (
                <Typography variant="caption" color="primary">
                  what backups get
                </Typography>
              )}
              {unavailable && (
                <Typography variant="caption" color="text.secondary">
                  needs the node agent
                </Typography>
              )}
            </Stack>
            <Typography variant="body2" color="text.secondary">
              {VOLUME_METHOD_TEXT[m]}
            </Typography>
          </Box>
        );
      })}
    </Stack>
  );
}

/** features.velero's node agent, volume method and backup lifetime. */
export function VeleroSettingsPanel(props: SectionProps) {
  const { draft, base, update, disabled, caps } = props;
  const agentInfo = FIELDS.veleroNodeAgent;
  const methodInfo = FIELDS.veleroVolumeMethod;
  const ttlInfo = FIELDS.veleroBackupTTL;
  const agent = nodeAgentOn(draft);
  const choice = volumeMethodChoice(draft);
  const effective = effectiveVolumeMethod(draft);
  const ttl = backupTTL(draft) ?? '';
  const ttlMs = ttl ? parseGoDuration(ttl) : null;
  return (
    <Panel title="Velero" icon="mdi:tune-variant" id="velero">
      <SettingRow
        label={agentInfo.label}
        htmlFor="k4all-velero-node-agent"
        help={agentInfo.help}
        badge={<Badge has={caps.velero} />}
        changed={isChanged(props, agentInfo.path)}
        control={
          <Switch
            id="k4all-velero-node-agent"
            checked={agent}
            disabled={disabled}
            onChange={(_, checked) => update(d => setNodeAgent(d, base, checked))}
            inputProps={{ 'aria-label': agentInfo.label }}
          />
        }
        messages={
          agent ? undefined : (
            <Alert severity="info" sx={{ py: 0 }}>
              Without the node agent a backup can only keep snapshots inside the cluster&apos;s
              storage ({VOLUME_METHOD_LABEL.Snapshot.toLowerCase()}): nothing of the volumes&apos;
              data leaves the cluster.
            </Alert>
          )
        }
      />
      <SettingRow
        label={methodInfo.label}
        htmlFor="k4all-velero-volume-method"
        help={methodInfo.help}
        badge={<Badge has={caps.velero} />}
        changed={isChanged(props, methodInfo.path)}
        control={
          <Select
            id="k4all-velero-volume-method"
            size="small"
            value={choice}
            disabled={disabled}
            onChange={e => {
              const value = e.target.value as VolumeMethodChoice;
              update(d => setVolumeMethod(d, value));
            }}
            inputProps={{ 'aria-label': methodInfo.label }}
            sx={{ minWidth: 300 }}
          >
            {METHOD_OPTIONS(agent).map(o => (
              <MenuItem key={o.value} value={o.value}>
                {o.label}
              </MenuItem>
            ))}
          </Select>
        }
        messages={
          <Stack spacing={1.25}>
            <FieldMessages issues={props.issues} field="veleroVolumeMethod" />
            <MethodList effective={effective} agent={agent} />
            <Typography variant="body2" color="text.secondary">
              A snapshot needs a VolumeSnapshotClass of the volume&apos;s CSI driver: k4all makes
              one for TopoLVM, Ceph and NFS. Cellar shows which StorageClasses can be snapshotted,
              and can choose the method per backup and per volume.
            </Typography>
          </Stack>
        }
      />
      <SettingRow
        label={ttlInfo.label}
        htmlFor="k4all-velero-backup-ttl"
        help={ttlInfo.help}
        badge={<Badge has={caps.velero} />}
        changed={isChanged(props, ttlInfo.path)}
        last
        control={
          <TextField
            id="k4all-velero-backup-ttl"
            size="small"
            value={ttl}
            placeholder={VELERO_DEFAULT_TTL}
            disabled={disabled}
            onChange={e => {
              // Read now: the reducer runs the update later, after React reset the input.
              const value = e.target.value;
              update(d => setBackupTTL(d, value));
            }}
            inputProps={{ 'aria-label': ttlInfo.label }}
            sx={{ width: 160, '& input': { fontFamily: 'monospace' } }}
          />
        }
        messages={
          <Stack spacing={0.75}>
            <Typography variant="body2" color="text.secondary">
              {ttl === '' ? (
                <>
                  Not set: Velero keeps backups 30 days (<Mono>{VELERO_DEFAULT_TTL}</Mono>).
                </>
              ) : ttlMs !== null ? (
                <>Backups that set no lifetime are kept {formatLifetime(ttlMs)}.</>
              ) : null}
            </Typography>
            <FieldMessages issues={props.issues} field="veleroBackupTTL" />
          </Stack>
        }
      />
    </Panel>
  );
}
