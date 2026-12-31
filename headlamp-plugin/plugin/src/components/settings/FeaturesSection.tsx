import { Icon } from '@iconify/react';
import { Router } from '@kinvolk/headlamp-plugin/lib';
import {
  Alert,
  AlertTitle,
  alpha,
  Box,
  Button,
  Card,
  CardContent,
  Chip,
  FormControl,
  Grid,
  InputLabel,
  Link,
  MenuItem,
  Select,
  Stack,
  Switch,
  Typography,
  useTheme,
} from '@mui/material';
import React from 'react';
import { useHistory } from 'react-router-dom';
import { CapabilityId } from '../../model/capabilities';
import { featureOffConsequence } from '../../model/changes';
import {
  installedWithMainBridge,
  mainBridgeRefusal,
  Refusal,
  secondaryNetworksRefusal,
  secondaryNetworksRemoving,
} from '../../model/cni';
import {
  belongsTo,
  componentActivation,
  ComponentNotice,
  componentNotice,
  Feature,
  FEATURE_LABEL,
  groupNotices,
} from '../../model/components';
import { FIELDS } from '../../model/fields';
import { isInstalledMainBridge } from '../../model/network';
import { MAIN_BRIDGE_NAME, NetworkBridgeObject } from '../../model/networkTypes';
import { getIn, Path, setIn, setPruned } from '../../model/objects';
import { emulationMode } from '../../model/settings';
import { ComponentSpec, ComponentStatus } from '../../model/types';
import { CapabilityChip, Mono, TonePill } from '../common/ui';
import { isChanged, SectionProps } from './common';

export interface FeatureDef {
  key: Feature;
  icon: string;
  label: string;
  help: string;
  /** status.features key; features without one pass `ready` to the card. */
  readyKey?: 'virtReady' | 'argocdReady' | 'ovsCniReady';
  /** The operator capability the switch needs; without it the switch is off and says why. */
  capability?: CapabilityId;
  /** A Headlamp plugin and nothing else: on is "On", never "Installing". */
  pluginOnly?: boolean;
}

export const ROOK_FEATURE: FeatureDef = {
  key: 'rook',
  icon: 'mdi:database-outline',
  label: FEATURE_LABEL.rook,
  help: FIELDS.rookEnabled.help,
};

export const VELERO_FEATURE: FeatureDef = {
  key: 'velero',
  icon: 'mdi:backup-restore',
  label: FEATURE_LABEL.velero,
  help: FIELDS.veleroEnabled.help,
};

export const CLOISTER_FEATURE: FeatureDef = {
  key: 'cloister',
  icon: 'mdi:server-network',
  label: FEATURE_LABEL.cloister,
  help: FIELDS.cloisterEnabled.help,
  capability: 'cloister',
};

export const GALLERIA_FEATURE: FeatureDef = {
  key: 'galleria',
  icon: 'mdi:package-variant',
  label: FEATURE_LABEL.galleria,
  help: FIELDS.galleriaEnabled.help,
  capability: 'galleria',
  pluginOnly: true,
};

export const FEATURES: FeatureDef[] = [
  {
    key: 'virt',
    icon: 'mdi:monitor-multiple',
    label: FIELDS.virtEnabled.label,
    help: FIELDS.virtEnabled.help,
    readyKey: 'virtReady',
  },
  {
    key: 'argocd',
    icon: 'mdi:source-branch-sync',
    label: FIELDS.argocdEnabled.label,
    help: FIELDS.argocdEnabled.help,
    readyKey: 'argocdReady',
  },
  {
    key: 'ovsCni',
    icon: 'mdi:lan',
    label: FIELDS.ovsCniEnabled.label,
    help: FIELDS.ovsCniEnabled.help,
    readyKey: 'ovsCniReady',
  },
];

function componentsFor(feature: Feature, components: Record<string, ComponentSpec>): string[] {
  return Object.entries(components)
    .filter(
      ([name, spec]) =>
        spec.management !== 'Removed' && belongsTo(componentActivation(name, spec, {}), feature)
    )
    .map(([name]) => name)
    .sort();
}

export interface FeatureCardProps extends SectionProps {
  def: FeatureDef;
  components: Record<string, ComponentSpec>;
  /** The ReleaseManifest status of each component. */
  statuses?: Record<string, ComponentStatus>;
  /** Readiness for features without a status.features key (Rook: the RookReady condition). */
  ready?: boolean;
  /** More content under the switch. */
  children?: React.ReactNode;
}

type Notice = ComponentNotice & { name: string };

/** The operator's refusal of a changed on/off field, with the button that sets it back in the draft. */
function RefusedFlag(
  props: SectionProps & { refusal: Refusal<boolean>; path: Path; title: string; action: string }
) {
  const { draft, update, disabled, refusal, path } = props;
  const { putBack } = refusal;
  return (
    <Alert
      severity="warning"
      sx={{ mt: 1.5 }}
      action={
        putBack !== undefined && getIn(draft, path) !== putBack ? (
          <Button
            color="inherit"
            size="small"
            disabled={disabled}
            onClick={() => update(d => setIn(d, path, putBack))}
          >
            {props.action}
          </Button>
        ) : undefined
      }
    >
      <AlertTitle>{props.title}</AlertTitle>
      {refusal.message}
    </Alert>
  );
}

/** Features whose switch says what turning them off does (the operator guards their uninstall). */
const GUARDED: Feature[] = ['virt', 'ovsCni', 'rook', 'nfs', 'velero', 'cloister', 'galleria'];

export function FeatureCard(props: FeatureCardProps) {
  const theme = useTheme();
  const { def, draft, base, update, disabled } = props;
  const path = ['features', def.key, 'enabled'];
  const enabled = draft.features?.[def.key]?.enabled === true;
  const wasEnabled = base.features?.[def.key]?.enabled === true;
  const changed =
    isChanged(props, path) || (def.key === 'virt' && isChanged(props, FIELDS.virtEmulation.path));
  const ready = def.readyKey ? props.status?.features?.[def.readyKey] : props.ready;
  // An operator without the feature prunes it: the switch could not stay on.
  const missing = !!def.capability && !props.caps[def.capability] && !wasEnabled;
  // The operator refuses to turn secondary networks off: say it. Before v0.9.0 it
  // does so on every running cluster: do not offer it there.
  const refusal = def.key === 'ovsCni' ? secondaryNetworksRefusal(props.cc) : null;
  const removing = def.key === 'ovsCni' ? secondaryNetworksRemoving(props.cc) : null;
  const staysOn =
    def.key === 'ovsCni' &&
    props.caps.ovsCniOffGuard &&
    !props.caps.ovsCniOff &&
    wasEnabled &&
    enabled &&
    ready === true;
  const unguarded =
    (def.key === 'virt' && !props.caps.virtUninstallGuard) ||
    (def.key === 'ovsCni' && !props.caps.ovsCniOffGuard);
  const names = componentsFor(def.key, props.components);
  const id = `k4all-feature-${def.key}`;
  // Components k4all-operator keeps installed though the feature is off
  // ("uninstall refused: "), or that wait for something ("waiting: ").
  const notices = names
    .map(name => ({ name, notice: componentNotice(props.statuses?.[name]) }))
    .filter((r): r is { name: string; notice: ComponentNotice } => !!r.notice)
    .map((r): Notice => ({ name: r.name, ...r.notice }));
  // What turning it off removes: not what another feature keeps (the snapshot controller).
  const removed = names.filter(name => {
    const spec = props.components[name];
    return (
      componentActivation(name, spec, base).active && !componentActivation(name, spec, draft).active
    );
  });
  // A held group (#96) carries one message on every member: list it once.
  const refusals = groupNotices(notices.filter(n => n.kind === 'refused'));
  const waits = groupNotices(notices.filter(n => n.kind !== 'refused'));

  let status: React.ReactNode;
  if (refusal && enabled) {
    status = <TonePill tone="info" label="Stays installed" />;
  } else if (enabled !== wasEnabled) {
    status = (
      <TonePill
        tone="info"
        label={
          def.pluginOnly
            ? enabled
              ? 'Will be loaded'
              : 'Will be unloaded'
            : enabled
            ? 'Will be installed'
            : 'Will be removed'
        }
      />
    );
  } else if (!enabled && (refusal || refusals.length > 0)) {
    status = <TonePill tone="warning" label="Removal refused" />;
  } else if (!enabled && removing) {
    status = <TonePill tone="info" busy label="Removing" />;
  } else if (!enabled) {
    status = <TonePill tone="neutral" label="Off" />;
  } else if (def.pluginOnly) {
    status = <TonePill tone="success" label="On" />;
  } else {
    status = ready ? (
      <TonePill tone="success" label="Ready" />
    ) : (
      <TonePill tone="info" busy label="Installing" />
    );
  }

  return (
    <Card
      variant="outlined"
      sx={{
        height: '100%',
        borderRadius: 2,
        borderColor: changed ? 'primary.main' : undefined,
        backgroundColor: enabled
          ? alpha(theme.palette.primary.main, theme.palette.mode === 'dark' ? 0.08 : 0.03)
          : undefined,
        transition: 'background-color 150ms, border-color 150ms',
      }}
    >
      <CardContent>
        <Stack direction="row" justifyContent="space-between" alignItems="flex-start" spacing={1}>
          <Stack direction="row" spacing={1.5} alignItems="center">
            <Box
              sx={{
                width: 40,
                height: 40,
                borderRadius: 1.5,
                display: 'grid',
                placeItems: 'center',
                color: enabled ? 'primary.main' : 'text.secondary',
                backgroundColor: theme.palette.action.hover,
              }}
            >
              <Icon icon={def.icon} width={24} height={24} />
            </Box>
            <Box>
              <Typography component="label" htmlFor={id} sx={{ fontWeight: 600, display: 'block' }}>
                {def.label}
              </Typography>
              <Stack direction="row" spacing={0.5} alignItems="center">
                {status}
                {missing && <CapabilityChip id={def.capability!} />}
              </Stack>
            </Box>
          </Stack>
          <Switch
            id={id}
            checked={enabled}
            disabled={disabled || missing || staysOn}
            onChange={(_, checked) =>
              // Off where the spec had no value (features.rook on most clusters) leaves none.
              update(d =>
                checked || getIn(base, path) !== undefined
                  ? setIn(d, path, checked)
                  : setPruned(d, path, undefined)
              )
            }
            inputProps={{ 'aria-label': def.label }}
          />
        </Stack>
        <Typography variant="body2" color="text.secondary" sx={{ mt: 1.5 }}>
          {def.help}
          {staysOn && ' It cannot be turned off on a running cluster yet.'}
        </Typography>
        {refusal && (
          <RefusedFlag
            {...props}
            refusal={refusal}
            path={path}
            title={
              props.caps.ovsCniOff
                ? 'Not turned off yet: something still needs it'
                : 'Turning off refused: set it back to on'
            }
            action="Turn it back on"
          />
        )}
        {removing && (
          <Alert severity="info" sx={{ mt: 1.5 }}>
            {removing}
          </Alert>
        )}
        {GUARDED.includes(def.key) && wasEnabled && !enabled && (
          <Alert severity={unguarded ? 'error' : 'warning'} sx={{ mt: 1.5 }}>
            {featureOffConsequence(
              def.key,
              removed.length ? removed.join(', ') : 'its components',
              props.caps
            )}
          </Alert>
        )}
        {refusals.length > 0 && (
          <Alert severity="warning" sx={{ mt: 1.5 }}>
            <AlertTitle>k4all-operator keeps these installed</AlertTitle>
            <Stack component="ul" spacing={0.5} sx={{ m: 0, pl: 2 }}>
              {refusals.map(r => (
                <li key={r.text}>
                  <Mono>{r.names.join(', ')}</Mono>: <span>{r.text}</span>
                </li>
              ))}
            </Stack>
          </Alert>
        )}
        {waits.length > 0 && (
          <Alert severity="info" sx={{ mt: 1.5 }}>
            <AlertTitle>Waiting</AlertTitle>
            <Stack component="ul" spacing={0.5} sx={{ m: 0, pl: 2 }}>
              {waits.map(r => (
                <li key={`${r.kind}:${r.text}`}>
                  <Mono>{r.names.join(', ')}</Mono>:{' '}
                  <span>{r.kind === 'queued' ? `uninstall queued, ${r.text}` : r.text}</span>
                </li>
              ))}
            </Stack>
          </Alert>
        )}
        {names.length > 0 && (
          <Stack direction="row" spacing={0.5} flexWrap="wrap" useFlexGap sx={{ mt: 1.5 }}>
            {names.map(n => (
              <Chip key={n} size="small" variant="outlined" label={n} />
            ))}
          </Stack>
        )}
        {def.key === 'virt' && enabled && (
          <FormControl size="small" sx={{ mt: 2, minWidth: 220 }} disabled={disabled}>
            <InputLabel id="k4all-virt-emulation-label">{FIELDS.virtEmulation.label}</InputLabel>
            <Select
              labelId="k4all-virt-emulation-label"
              label={FIELDS.virtEmulation.label}
              value={emulationMode(draft)}
              onChange={e => {
                const mode = e.target.value;
                update(d => setIn(d, FIELDS.virtEmulation.path, mode));
              }}
            >
              <MenuItem value="auto">auto: use /dev/kvm when present</MenuItem>
              <MenuItem value="false">off: hardware virtualization only</MenuItem>
              <MenuItem value="true">on: always emulate (slow)</MenuItem>
            </Select>
          </FormControl>
        )}
        {props.children}
      </CardContent>
    </Card>
  );
}

/**
 * The bridge on the main interface: one line, by what the cluster has. The
 * Network page changes it only where a NetworkBridge made it; the one of the
 * installation stays as it is. And, when someone changed
 * features.ovsBridge.enabled, the operator's refusal.
 */
function MainBridgeLine(props: SectionProps & { bridges: NetworkBridgeObject[] }) {
  const history = useHistory();
  const refusal = mainBridgeRefusal(props.cc);
  const bridge = props.bridges.find(b => b.metadata.name === MAIN_BRIDGE_NAME);
  const page = (
    <Link
      component="button"
      type="button"
      variant="body2"
      onClick={() => history?.push(Router.createRouteURL('k4all-network'))}
    >
      Network page
    </Link>
  );
  return (
    <Stack spacing={1}>
      {refusal && (
        <RefusedFlag
          {...props}
          refusal={refusal}
          path={FIELDS.ovsBridgeEnabled.path}
          title="The change of features.ovsBridge.enabled is refused"
          action={`Set it back to ${refusal.putBack}`}
        />
      )}
      <Typography variant="body2" color="text.secondary">
        {!bridge && installedWithMainBridge(props.cc) ? (
          "The bridge that the installation made on the nodes' main interface cannot be changed or removed in this version."
        ) : !bridge ? (
          <>The bridges of the nodes are on the {page}.</>
        ) : isInstalledMainBridge(MAIN_BRIDGE_NAME, bridge) ? (
          <>
            The bridge on the nodes&apos; main interface is shown on the {page}; it cannot be
            changed or removed in this version.
          </>
        ) : (
          <>
            The bridge on the nodes&apos; main interface is on the {page}, with every other bridge.
          </>
        )}
      </Typography>
    </Stack>
  );
}

export function FeaturesSection(
  props: SectionProps & {
    components: Record<string, ComponentSpec>;
    statuses?: Record<string, ComponentStatus>;
    /** The NetworkBridges; none where the operator does not serve them. */
    bridges?: NetworkBridgeObject[];
  }
) {
  return (
    <Grid container spacing={2}>
      {FEATURES.map(def => (
        <Grid item xs={12} md={6} xl={4} key={def.key}>
          <FeatureCard {...props} def={def} />
        </Grid>
      ))}
      <Grid item xs={12} md={6} xl={4}>
        <FeatureCard
          {...props}
          def={CLOISTER_FEATURE}
          ready={(() => {
            const names = componentsFor('cloister', props.components);
            return names.length > 0 && names.every(n => props.statuses?.[n]?.state === 'Installed');
          })()}
        />
      </Grid>
      <Grid item xs={12} md={6} xl={4}>
        <FeatureCard {...props} def={GALLERIA_FEATURE} />
      </Grid>
      <Grid item xs={12}>
        <MainBridgeLine {...props} bridges={props.bridges ?? []} />
      </Grid>
    </Grid>
  );
}
