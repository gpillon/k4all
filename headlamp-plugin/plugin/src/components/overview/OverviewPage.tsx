import { Icon } from '@iconify/react';
import { Router, Utils } from '@kinvolk/headlamp-plugin/lib';
import { Link } from '@kinvolk/headlamp-plugin/lib/CommonComponents';
import {
  Alert,
  AlertTitle,
  Box,
  Button,
  Chip,
  Grid,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableRow,
  Typography,
} from '@mui/material';
import React from 'react';
import { useHistory } from 'react-router-dom';
import { useK4allData, useNow } from '../../api/hooks';
import { Capabilities, capabilities } from '../../model/capabilities';
import {
  activeCNI,
  activeCNILabel,
  installedWithMainBridge,
  secondaryNetworksOn,
  specAsRuns,
} from '../../model/cni';
import {
  buildRows,
  ComponentRow,
  installedVersionText,
  installedView,
  RELEASE_NOT_SEEN,
  releaseNotSeen,
  releaseVersion,
  summarize,
  Tone,
} from '../../model/components';
import {
  clusterHealth,
  findCondition,
  HealthLevel,
  kubeletVersions,
  nodeRows,
} from '../../model/health';
import { nginxClassIngresses } from '../../model/ingressMigration';
import {
  activeIngress,
  effectiveIngress,
  INGRESS_LABEL,
  IngressController,
} from '../../model/settings';
import {
  ClusterConfigObject,
  CONDITION_ROOK_READY,
  CONDITION_VELERO_READY,
} from '../../model/types';
import { hostPhaseLabel } from '../../model/upgrades';
import { LiveStatusBar } from '../common/live';
import { CAIRN_URL, clusterURL, HANGAR_URL, useCellarURL } from '../common/nav';
import { K4allGate } from '../common/states';
import { Metric, Mono, PageHeader, Panel, SegmentBar, TonePill } from '../common/ui';
import { ConfirmNotice } from '../network/ConfirmBanner';
import { useIngresses } from '../settings/NginxIngresses';
import { UpgradesCard } from '../upgrades/UpgradesCard';

const LEVEL_TONE: Record<HealthLevel, Tone> = {
  healthy: 'success',
  progressing: 'info',
  upgrading: 'info',
  degraded: 'error',
  unknown: 'neutral',
};

function settingsURL(tab: string): string {
  return `${Router.createRouteURL('k4all-settings')}?tab=${tab}`;
}

function FeatureLine(props: {
  icon: string;
  label: string;
  enabled: boolean;
  ready?: boolean;
  note?: string;
  /** The console of the feature (Hangar, Cairn, Cellar), linked while it is on. */
  console?: { label: string; href: string };
}) {
  const tone: Tone = !props.enabled ? 'neutral' : props.ready === false ? 'info' : 'success';
  const label = !props.enabled ? 'Off' : props.ready === false ? 'Installing' : 'On';
  return (
    <Stack direction="row" alignItems="center" justifyContent="space-between" sx={{ py: 0.75 }}>
      <Stack direction="row" spacing={1.25} alignItems="center">
        <Icon icon={props.icon} width={20} height={20} style={{ flexShrink: 0 }} />
        <Box>
          <Typography variant="body2" sx={{ fontWeight: 500 }}>
            {props.label}
          </Typography>
          {props.note && (
            <Typography variant="caption" color="text.secondary">
              {props.note}
            </Typography>
          )}
          {props.console && props.enabled && (
            <Typography variant="caption" sx={{ display: 'block' }}>
              <a href={props.console.href}>{props.console.label}</a>
            </Typography>
          )}
        </Box>
      </Stack>
      <TonePill tone={tone} label={label} busy={props.enabled && props.ready === false} />
    </Stack>
  );
}

/** "2 NFS servers, default class nas". */
function nfsNote(classes: { name: string }[], defaultClass: string | undefined): string {
  const count = `${classes.length} NFS server${classes.length === 1 ? '' : 's'}`;
  return defaultClass && classes.some(c => c.name === defaultClass)
    ? `${count}, default class ${defaultClass}`
    : count;
}

export function FeaturesPanel(props: { cc: ClusterConfigObject; caps: Capabilities }) {
  const history = useHistory();
  const spec = props.cc.spec ?? {};
  const status = props.cc.status?.features ?? {};
  const rookReady = findCondition(props.cc.status?.conditions, CONDITION_ROOK_READY);
  const veleroReady = findCondition(props.cc.status?.conditions, CONDITION_VELERO_READY);
  const veleroOn = !!spec.features?.velero?.enabled;
  const cellarURL = useCellarURL();
  return (
    <Panel
      title="Features"
      icon="mdi:puzzle-outline"
      action={
        <Button size="small" onClick={() => history.push(settingsURL('features'))}>
          Change
        </Button>
      }
    >
      <FeatureLine
        icon="mdi:monitor-multiple"
        label="Virtualization"
        enabled={!!spec.features?.virt?.enabled}
        ready={status.virtReady}
        note={
          spec.features?.virt?.enabled
            ? `emulation: ${spec.features?.virt?.emulation || 'auto'}`
            : undefined
        }
        console={
          props.caps.virtSettings
            ? { label: 'Hangar, the VM console', href: clusterURL(HANGAR_URL) }
            : undefined
        }
      />
      {(props.caps.rookStorage || spec.features?.rook) && (
        <FeatureLine
          icon="mdi:database-outline"
          label="Rook/Ceph storage"
          enabled={!!spec.features?.rook?.enabled}
          ready={rookReady ? rookReady.status === 'True' : undefined}
          note={
            spec.features?.rook?.enabled && rookReady?.status !== 'True'
              ? rookReady?.reason
              : undefined
          }
          console={{ label: 'Cairn, the Ceph console', href: clusterURL(CAIRN_URL) }}
        />
      )}
      {(props.caps.nfs || spec.features?.nfs) && (
        <FeatureLine
          icon="mdi:nas"
          label="NFS storage"
          enabled={!!spec.features?.nfs?.enabled}
          note={nfsNote(spec.features?.nfs?.classes ?? [], spec.storage?.defaultClass)}
        />
      )}
      {(props.caps.velero || spec.features?.velero) && (
        <FeatureLine
          icon="mdi:backup-restore"
          label="Velero backups"
          enabled={veleroOn}
          ready={veleroReady?.reason === 'VeleroInstalling' ? false : undefined}
          note={
            veleroOn && veleroReady && veleroReady.status !== 'True'
              ? veleroReady.reason
              : undefined
          }
          console={cellarURL ? { label: 'Cellar, the backup console', href: cellarURL } : undefined}
        />
      )}
      <FeatureLine
        icon="mdi:source-branch-sync"
        label="Argo CD"
        enabled={!!spec.features?.argocd?.enabled}
        ready={status.argocdReady}
      />
      <FeatureLine
        icon="mdi:lan"
        label="OVS secondary networks"
        enabled={secondaryNetworksOn(props.cc)}
        ready={status.ovsCniReady}
        note={
          secondaryNetworksOn(props.cc) && !spec.features?.ovsCni?.enabled
            ? props.caps.ovsCniOff
              ? 'not turned off yet: Settings says what needs it'
              : 'turning off refused: set it back to on in Settings'
            : undefined
        }
      />
      <FeatureLine
        icon="mdi:bridge"
        label="OVS bridge"
        enabled={installedWithMainBridge(props.cc)}
        note="set at installation"
      />
    </Panel>
  );
}

/** On Traefik releases: how many Ingresses still use the nginx class, with a way to move them. */
function NginxIngressNote() {
  const history = useHistory();
  const { items } = useIngresses();
  const count = nginxClassIngresses(items ?? []).length;
  if (count === 0) {
    return null;
  }
  return (
    <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap>
      <TonePill
        tone="warning"
        label={`${count} Ingress${count === 1 ? '' : 'es'} still on the nginx class`}
      />
      <Button size="small" onClick={() => history.push(settingsURL('ingress'))}>
        Move to traefik
      </Button>
    </Stack>
  );
}

function IngressPanel(props: {
  cc: ClusterConfigObject;
  controller: IngressController;
  caps: Capabilities;
}) {
  const history = useHistory();
  const spec = props.cc.spec ?? {};
  const traefik = effectiveIngress(spec, props.controller);
  const ciliumIP = spec.ingress?.cilium?.dedicatedIP;
  const active = activeCNI(props.cc, props.caps);
  return (
    <Panel
      title="Ingress"
      icon="mdi:routes"
      action={
        <Button size="small" onClick={() => history.push(settingsURL('ingress'))}>
          Change
        </Button>
      }
    >
      <Stack spacing={1.25}>
        <Box>
          <Typography variant="caption" color="text.secondary">
            {INGRESS_LABEL[props.controller]} address
          </Typography>
          <Typography sx={{ fontFamily: 'monospace', fontSize: '1.05rem' }}>
            {traefik.dedicatedIP || 'node address'}
          </Typography>
        </Box>
        {spec.ingress?.domain && (
          <Box>
            <Typography variant="caption" color="text.secondary">
              Ingress domain
            </Typography>
            <Typography sx={{ fontFamily: 'monospace' }}>{spec.ingress.domain}</Typography>
          </Box>
        )}
        <Stack direction="row" spacing={1} flexWrap="wrap" useFlexGap>
          <TonePill
            tone={traefik.isDefault ? 'success' : 'neutral'}
            label={traefik.isDefault ? 'Default IngressClass' : 'Not the default class'}
          />
          <Chip
            size="small"
            variant="outlined"
            label={`CNI: ${
              active ? activeCNILabel(active) : spec.networking?.cni?.type ?? 'unknown'
            }`}
          />
        </Stack>
        {props.controller === 'traefik' && <NginxIngressNote />}
        {ciliumIP && (
          <Box>
            <Typography variant="caption" color="text.secondary">
              Cilium ingress address
            </Typography>
            <Typography sx={{ fontFamily: 'monospace' }}>{ciliumIP}</Typography>
          </Box>
        )}
      </Stack>
    </Panel>
  );
}

function ComponentsPanel(props: { rows: ComponentRow[]; notSeen: boolean }) {
  const history = useHistory();
  const s = summarize(props.rows);
  const attention = props.rows.filter(
    r => r.state.tone === 'error' || r.upgrade || (r.state.busy && r.activation.active)
  );
  return (
    <Panel
      title="Components"
      icon="mdi:package-variant-closed"
      action={
        <Button
          size="small"
          onClick={() => history.push(Router.createRouteURL('k4all-components'))}
        >
          View all
        </Button>
      }
    >
      <Stack spacing={2}>
        {props.notSeen ? (
          <Typography variant="body2">{RELEASE_NOT_SEEN}.</Typography>
        ) : (
          <>
            <Metric
              value={`${s.installed}/${s.active}`}
              caption="active components installed"
              tone={s.failed ? 'error' : s.installed === s.active ? 'success' : 'info'}
            />
            <SegmentBar
              segments={[
                { label: 'installed', value: s.installed, tone: 'success' },
                { label: 'in progress', value: s.busy, tone: 'info' },
                { label: 'failed', value: s.failed, tone: 'error' },
                { label: 'unmanaged', value: s.unmanaged, tone: 'warning' },
                { label: 'off', value: s.off, tone: 'neutral' },
              ]}
            />
          </>
        )}
        {attention.length > 0 && (
          <Stack spacing={0.75}>
            {attention.slice(0, 5).map(r => (
              <Stack
                key={r.name}
                direction="row"
                spacing={1}
                alignItems="center"
                justifyContent="space-between"
              >
                <Link routeName="k4all-component" params={{ name: r.name }}>
                  {r.name}
                </Link>
                <TonePill
                  tone={r.state.tone}
                  busy={r.state.busy}
                  label={
                    r.upgrade
                      ? `→ ${r.upgrade.next}${
                          r.upgrade.remaining.length > 1
                            ? ` (+${r.upgrade.remaining.length - 1})`
                            : ''
                        }`
                      : r.state.label
                  }
                  title={r.status?.message}
                />
              </Stack>
            ))}
          </Stack>
        )}
      </Stack>
    </Panel>
  );
}

function ReleasePanel(props: {
  rows: ComponentRow[];
  rmReady?: string;
  lastReconcile?: string;
  observed?: number;
  generation?: number;
}) {
  const operator = props.rows.find(r => r.name === 'k4all-operator');
  return (
    <Panel title="Release" icon="mdi:tag-outline">
      <Stack spacing={1.25}>
        <Box>
          <Typography variant="caption" color="text.secondary">
            k4all-operator
          </Typography>
          <Typography sx={{ fontFamily: 'monospace' }}>
            {operator && installedView(operator).kind === 'untracked'
              ? installedVersionText(installedView(operator))
              : operator?.installedVersion ?? operator?.spec.version ?? 'unknown'}
          </Typography>
        </Box>
        {props.rmReady && (
          <Box>
            <Typography variant="caption" color="text.secondary">
              Operator status
            </Typography>
            <Typography variant="body2">{props.rmReady}</Typography>
          </Box>
        )}
        {props.lastReconcile && (
          <Box>
            <Typography variant="caption" color="text.secondary">
              Last reconcile
            </Typography>
            <Typography variant="body2">{Utils.timeAgo(props.lastReconcile)} ago</Typography>
          </Box>
        )}
        {props.generation !== undefined && (
          <Typography variant="caption" color="text.secondary">
            Settings generation {props.generation}
            {props.observed !== undefined && props.observed < props.generation
              ? `, applied ${props.observed}`
              : ', applied'}
          </Typography>
        )}
      </Stack>
    </Panel>
  );
}

export function OverviewPage() {
  const data = useK4allData();
  const now = useNow();
  return (
    <Box sx={{ p: { xs: 1, md: 3 } }}>
      <K4allGate data={data} needReleaseManifest>
        {data.cc && data.rm && <OverviewContent data={data} now={now} />}
      </K4allGate>
    </Box>
  );
}

/** Where a banner's button goes. */
const BANNER_TARGET: Record<string, { route: string; label: string }> = {
  nodeSettings: { route: 'k4all-settings-nodes', label: 'Node settings' },
  refused: { route: 'k4all-components', label: 'Components' },
  waiting: { route: 'k4all-components', label: 'Components' },
  queued: { route: 'k4all-components', label: 'Components' },
};

function OverviewContent({ data, now }: { data: ReturnType<typeof useK4allData>; now: number }) {
  const history = useHistory();
  const cc = data.cc!;
  const rm = data.rm!;
  const rows = React.useMemo(() => buildRows(rm, specAsRuns(cc)), [rm, cc]);
  const health = clusterHealth({ rm, cc, rows, nodes: data.nodes, now });
  const nodes = nodeRows(data.nodes, data.nodeConfigs);
  const version = releaseVersion(rm);
  const kubelets = kubeletVersions(data.nodes);
  const ready = findCondition(rm.status?.conditions, 'Ready');
  const notSeen = releaseNotSeen(rm);

  return (
    <>
      <PageHeader
        icon="mdi:hexagon-multiple-outline"
        title="k4all"
        subtitle="Kubernetes for All: release, components and node upgrades"
        actions={
          <>
            {version && <Chip icon={<Icon icon="mdi:tag" />} label={`k4all ${version}`} />}
            {kubelets.length > 0 && (
              <Chip
                icon={<Icon icon="mdi:kubernetes" />}
                label={`Kubernetes ${kubelets.join(', ')}`}
              />
            )}
            <TonePill
              tone={LEVEL_TONE[health.level]}
              label={health.headline}
              busy={health.level === 'progressing' || health.level === 'upgrading'}
            />
          </>
        }
      />

      <LiveStatusBar />
      <Stack spacing={1.5} sx={{ mb: 2 }}>
        <ConfirmNotice />
        {health.banners.map(b => {
          const target = BANNER_TARGET[b.id];
          return (
            <Alert
              key={b.id}
              severity={b.severity}
              action={
                target ? (
                  <Button
                    color="inherit"
                    size="small"
                    onClick={() => history.push(Router.createRouteURL(target.route))}
                  >
                    {target.label}
                  </Button>
                ) : undefined
              }
            >
              <AlertTitle>{b.title}</AlertTitle>
              {b.detail}
            </Alert>
          );
        })}
      </Stack>

      <Grid container spacing={2}>
        <Grid item xs={12}>
          <UpgradesCard />
        </Grid>
        <Grid item xs={12} md={6} lg={3}>
          <ComponentsPanel rows={rows} notSeen={notSeen} />
        </Grid>
        <Grid item xs={12} md={6} lg={3}>
          <FeaturesPanel cc={cc} caps={capabilities(rm)} />
        </Grid>
        <Grid item xs={12} md={6} lg={3}>
          <IngressPanel
            cc={cc}
            controller={activeIngress(rm.spec?.components, cc.spec)}
            caps={capabilities(rm)}
          />
        </Grid>
        <Grid item xs={12} md={6} lg={3}>
          <ReleasePanel
            rows={rows}
            rmReady={notSeen ? RELEASE_NOT_SEEN : ready?.message || ready?.reason}
            lastReconcile={cc.status?.lastReconcileTime}
            observed={cc.status?.observedGeneration}
            generation={cc.metadata.generation}
          />
        </Grid>
        <Grid item xs={12}>
          <Panel title="Nodes" icon="mdi:server-outline" dense>
            <Box sx={{ overflowX: 'auto' }}>
              <Table size="small" aria-label="Nodes">
                <TableHead>
                  <TableRow>
                    <TableCell>Node</TableCell>
                    <TableCell>Role</TableCell>
                    <TableCell>Status</TableCell>
                    <TableCell>Kubernetes</TableCell>
                    <TableCell>OS image</TableCell>
                    <TableCell>Runtime</TableCell>
                    <TableCell>Address</TableCell>
                    <TableCell>k4all release</TableCell>
                    <TableCell>k4all upgrade</TableCell>
                  </TableRow>
                </TableHead>
                <TableBody>
                  {nodes.map(n => (
                    <TableRow key={n.name}>
                      <TableCell>
                        <Link routeName="node" params={{ name: n.name }}>
                          {n.name}
                        </Link>
                      </TableCell>
                      <TableCell sx={{ textTransform: 'capitalize' }}>{n.role}</TableCell>
                      <TableCell>
                        <TonePill
                          tone={n.ready ? (n.schedulable ? 'success' : 'warning') : 'error'}
                          label={
                            n.ready ? (n.schedulable ? 'Ready' : 'Ready, cordoned') : 'Not ready'
                          }
                        />
                      </TableCell>
                      <TableCell>{n.kubelet}</TableCell>
                      <TableCell>{n.osImage}</TableCell>
                      <TableCell>{n.runtime}</TableCell>
                      <TableCell sx={{ fontFamily: 'monospace' }}>{n.internalIP}</TableCell>
                      <TableCell sx={{ fontFamily: 'monospace' }}>{n.release ?? '—'}</TableCell>
                      <TableCell>
                        {n.hostPhase && !n.upgrade ? (
                          <TonePill
                            tone={
                              n.hostPhase === 'HOLD' || n.hostPhase === 'ABANDONED'
                                ? 'warning'
                                : 'info'
                            }
                            busy={n.hostPhase !== 'HOLD' && n.hostPhase !== 'ABANDONED'}
                            label={hostPhaseLabel(n.hostPhase) ?? n.hostPhase}
                          />
                        ) : n.upgrade ? (
                          <TonePill
                            tone="info"
                            busy
                            label={
                              n.upgrade.from && n.upgrade.to
                                ? `${n.upgrade.from} → ${n.upgrade.to}`
                                : n.upgrade.raw
                            }
                          />
                        ) : (
                          <Typography variant="body2" color="text.secondary">
                            idle
                          </Typography>
                        )}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </Box>
            <Typography variant="caption" color="text.secondary" sx={{ display: 'block', mt: 1 }}>
              Upgrade the nodes from the Upgrades page (k4all v2.4.0+), or on each node with{' '}
              <Mono>sudo k4all-upgrade status|plan|run</Mono>; k4all-operator pauses component
              changes while a node is mid-hop.
            </Typography>
          </Panel>
        </Grid>
      </Grid>
    </>
  );
}
