/*
 * The topology tab: every node as a lane, and in it, from the wire to the
 * workloads, its NICs, bond, bridges, the networks on them and who uses
 * them, joined by lines. Hovering or focusing a box lights up its path on
 * the node and the same network on the other nodes; a click opens its
 * details and what can be done with it.
 *
 * The drawing is HTML boxes over an SVG of lines, placed by
 * model/networkTopology.ts (layoutNode), so text is real text (ellipsis,
 * screen readers, the theme's font) and every box is a button.
 */

import { Icon } from '@iconify/react';
import {
  alpha,
  Box,
  Button,
  ButtonBase,
  Chip,
  Collapse,
  Divider,
  FormControlLabel,
  IconButton,
  InputAdornment,
  Stack,
  Switch,
  TextField,
  Theme,
  Tooltip,
  Typography,
  useTheme,
} from '@mui/material';
import React from 'react';
import {
  BOND_MODE_HELP,
  INTERFACE_TYPE_LABEL,
  isInstalledMainBridge,
  neighborText,
  networkColors,
  phaseViewOf,
  speedText,
} from '../../model/network';
import { nodeFirewalls } from '../../model/networkFirewall';
import {
  Box as LayoutBox,
  buildTopology,
  COLUMN_TITLES,
  highlightOf,
  layoutNode,
  NodeTopology,
  sameAs,
  TopoElement,
} from '../../model/networkTopology';
import { Centered } from '../common/states';
import { toneColor } from '../common/ui';
import { NetworkActions, NetworkPageData } from './pageData';
import { MainBadge, PhasePill, SidePanel } from './parts';

const KIND_ICON: Record<string, string> = {
  nic: 'mdi:ethernet',
  bond: 'mdi:vector-link',
  bridge: 'mdi:bridge',
  network: 'mdi:lan',
  use: 'mdi:server-outline',
};
const KIND_LABEL: Record<string, string> = {
  nic: 'NIC',
  bond: 'Bond',
  bridge: 'Bridge',
  network: 'Network',
  use: 'Used by',
};

function iconOf(e: TopoElement): string {
  return e.kind === 'use' && e.use === 'workloads' ? 'mdi:cube-outline' : KIND_ICON[e.kind];
}

/** What a screen reader says for a box. */
export function elementLabel(node: string, e: TopoElement): string {
  return [
    `${KIND_LABEL[e.kind]} ${e.name} on ${node}`,
    e.view.label,
    e.management ? 'the main interface: the node reaches the cluster through it' : '',
    e.detail,
  ]
    .filter(Boolean)
    .join(', ');
}

function stateColor(theme: Theme, e: TopoElement): string {
  return e.view.tone === 'neutral' ? theme.palette.divider : toneColor(theme, e.view.tone);
}

interface Highlight {
  node: string;
  id: string;
}

function ElementBox(props: {
  node: string;
  element: TopoElement;
  box: LayoutBox;
  color?: string;
  compact: boolean;
  dimmed: boolean;
  lit: boolean;
  onHover: (h: Highlight | null) => void;
  onOpen: () => void;
}) {
  const theme = useTheme();
  const { element: e, box } = props;
  const accent = props.color ?? stateColor(theme, e);
  const loud =
    e.view.state === 'failed' || e.view.state === 'rolledBack' || e.view.state === 'waiting';
  const tone = toneColor(theme, e.view.tone);
  const hover = { node: props.node, id: e.id };
  const badge = !!e.management && e.kind !== 'use';
  return (
    <ButtonBase
      focusRipple
      aria-label={elementLabel(props.node, e)}
      data-element={e.id}
      data-state={e.view.state}
      onClick={props.onOpen}
      onMouseEnter={() => props.onHover(hover)}
      onMouseLeave={() => props.onHover(null)}
      onFocus={() => props.onHover(hover)}
      onBlur={() => props.onHover(null)}
      sx={{
        position: 'absolute',
        left: box.x,
        top: box.y,
        width: box.w,
        height: box.h,
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'flex-start',
        gap: 0.75,
        pl: 1,
        pr: 0.75,
        textAlign: 'left',
        borderRadius: 1.5,
        border: `1px ${
          e.free || e.planned ? 'dashed' : e.view.state === 'adopted' ? 'dotted' : 'solid'
        } ${loud ? tone : props.lit ? accent : theme.palette.divider}`,
        borderLeft: `4px solid ${accent}`,
        backgroundColor: loud
          ? alpha(tone, theme.palette.mode === 'dark' ? 0.16 : 0.08)
          : theme.palette.background.paper,
        color: theme.palette.text.primary,
        opacity: props.dimmed ? 0.35 : 1,
        boxShadow: props.lit ? `0 0 0 2px ${alpha(accent, 0.35)}` : 'none',
        transition: 'opacity 120ms, box-shadow 120ms',
        '&.Mui-focusVisible': {
          outline: `2px solid ${theme.palette.primary.main}`,
          outlineOffset: 1,
        },
      }}
    >
      <Box sx={{ color: e.free ? 'text.disabled' : 'text.secondary', display: 'flex' }}>
        <Icon icon={iconOf(e)} width={props.compact ? 16 : 20} height={props.compact ? 16 : 20} />
      </Box>
      <Tooltip
        title={
          <Box sx={{ whiteSpace: 'pre-line' }}>
            {[e.name, e.free ? `${e.view.label} · ${e.detail}` : e.detail]
              .filter(Boolean)
              .join('\n')}
          </Box>
        }
        enterDelay={400}
        disableInteractive
      >
        <Box sx={{ minWidth: 0, flex: 1, lineHeight: 1.2 }}>
          {/* The name has the whole width (LAYOUT.boxChrome): the MGMT badge goes below. */}
          <Typography
            noWrap
            sx={{
              fontSize: '0.82rem',
              fontWeight: 600,
              fontFamily: e.kind === 'use' ? undefined : 'monospace',
            }}
          >
            {e.name}
          </Typography>
          {!props.compact && (
            <Stack direction="row" spacing={0.5} alignItems="center" sx={{ minWidth: 0 }}>
              {badge && <MainBadge explain />}
              <Typography noWrap sx={{ fontSize: '0.7rem', color: 'text.secondary' }}>
                {e.free ? `${e.view.label} · ${e.detail}` : e.detail}
              </Typography>
            </Stack>
          )}
        </Box>
      </Tooltip>
      {props.compact && badge && (
        // A compact row has no second line: the badge sits on the box's top edge.
        <Box
          component="span"
          data-testid="mgmt-on-edge"
          sx={{ position: 'absolute', top: -7, right: 26, display: 'flex' }}
        >
          <MainBadge explain />
        </Box>
      )}
      <Tooltip title={e.message ? `${e.view.label}: ${e.message}` : e.view.label}>
        <Box sx={{ display: 'flex', color: e.view.tone === 'neutral' ? 'text.disabled' : tone }}>
          <Icon icon={e.view.icon} width={16} height={16} />
        </Box>
      </Tooltip>
    </ButtonBase>
  );
}

function NodeDiagram(props: {
  topology: NodeTopology;
  colors: Record<string, string>;
  compact: boolean;
  lit: Set<string> | undefined;
  active: boolean;
  onHover: (h: Highlight | null) => void;
  onOpen: (id: string) => void;
}) {
  const theme = useTheme();
  const { topology } = props;
  const layout = React.useMemo(
    () => layoutNode(topology, { compact: props.compact }),
    [topology, props.compact]
  );
  const headH = 20;
  return (
    <Box sx={{ overflowX: 'auto', pb: 0.5 }}>
      <Box sx={{ position: 'relative', width: layout.width, height: layout.height + headH }}>
        {layout.columns.map((c, i) => (
          <Typography
            key={COLUMN_TITLES[i]}
            aria-hidden
            sx={{
              position: 'absolute',
              left: c.x,
              top: 0,
              width: c.w,
              fontSize: '0.66rem',
              letterSpacing: '0.08em',
              textTransform: 'uppercase',
              color: 'text.disabled',
            }}
          >
            {COLUMN_TITLES[i]}
          </Typography>
        ))}
        <Box sx={{ position: 'absolute', left: 0, top: headH }}>
          <svg
            width={layout.width}
            height={layout.height}
            role="img"
            aria-label={`Connections of ${topology.node}: ${topology.summary}`}
            style={{ position: 'absolute', left: 0, top: 0, pointerEvents: 'none' }}
          >
            {layout.edges.map(edge => {
              const lit = !!props.lit && props.lit.has(edge.from) && props.lit.has(edge.to);
              const dimmed = props.active && !lit;
              const color = edge.network
                ? props.colors[edge.network]
                : lit
                ? theme.palette.text.primary
                : theme.palette.text.disabled;
              return (
                <path
                  key={`${edge.from}>${edge.to}`}
                  d={edge.d}
                  fill="none"
                  stroke={color}
                  strokeWidth={lit ? 3 : 2}
                  strokeDasharray={edge.planned ? '5 4' : undefined}
                  strokeLinecap="round"
                  opacity={dimmed ? 0.2 : 1}
                />
              );
            })}
          </svg>
          {topology.elements.map(e => (
            <ElementBox
              key={e.id}
              node={topology.node}
              element={e}
              box={layout.boxes[e.id]}
              color={e.network ? props.colors[e.network] : undefined}
              compact={props.compact}
              lit={!!props.lit?.has(e.id)}
              dimmed={props.active && !props.lit?.has(e.id)}
              onHover={props.onHover}
              onOpen={() => props.onOpen(e.id)}
            />
          ))}
        </Box>
      </Box>
    </Box>
  );
}

function Fact(props: { label: string; children: React.ReactNode }) {
  if (props.children === undefined || props.children === null || props.children === '') {
    return null;
  }
  return (
    <Stack direction="row" spacing={2} sx={{ py: 0.5 }}>
      <Typography variant="body2" color="text.secondary" sx={{ width: 120, flexShrink: 0 }}>
        {props.label}
      </Typography>
      <Typography variant="body2" sx={{ wordBreak: 'break-word', minWidth: 0 }}>
        {props.children}
      </Typography>
    </Stack>
  );
}

/** The details of one element: the inventory's facts, and what can be done. */
export function ElementDetails(props: {
  node: string;
  element: TopoElement;
  data: NetworkPageData;
  actions: NetworkActions;
  onClose: () => void;
}) {
  const { element: e, data, actions } = props;
  const i = e.iface;
  const act = (fn: () => void) => () => {
    props.onClose();
    fn();
  };
  const bridgeObject =
    e.kind === 'bridge' ? data.bridges.find(b => b.metadata.name === e.name) : undefined;
  const isOvsBridge = e.kind === 'bridge' && i?.type !== 'linux-bridge';
  return (
    <Box
      sx={{ width: { xs: 320, sm: 400 }, p: 2.5 }}
      role="dialog"
      aria-label={`${e.name} on ${props.node}`}
    >
      <Stack direction="row" alignItems="flex-start" justifyContent="space-between" spacing={1}>
        <Box sx={{ minWidth: 0 }}>
          <Typography variant="overline" color="text.secondary">
            {KIND_LABEL[e.kind]} on {props.node}
          </Typography>
          <Typography
            variant="h2"
            sx={{ fontSize: '1.2rem', fontWeight: 600, wordBreak: 'break-word' }}
          >
            {e.name}
          </Typography>
        </Box>
        <IconButton onClick={props.onClose} aria-label="Close details" size="small">
          <Icon icon="mdi:close" />
        </IconButton>
      </Stack>
      <Stack direction="row" spacing={1} flexWrap="wrap" useFlexGap sx={{ my: 1.5 }}>
        <PhasePill view={e.view} />
        {e.management && (
          <Chip
            size="small"
            color="primary"
            label="Main interface"
            icon={<Icon icon="mdi:shield-check-outline" />}
          />
        )}
        {e.kind === 'bridge' && !e.managed && (
          <Chip size="small" variant="outlined" label="Not made by k4all" />
        )}
      </Stack>
      {e.management && (
        <Typography variant="body2" color="text.secondary" sx={{ mb: 1.5 }}>
          The node reaches the cluster through this. A change here can cut the node off, so it is
          always made with "confirm or it is undone".
        </Typography>
      )}
      {e.message && (
        <Typography
          variant="body2"
          color={e.view.tone === 'error' ? 'error' : 'text.secondary'}
          sx={{ mb: 1.5, wordBreak: 'break-word' }}
        >
          {e.message}
        </Typography>
      )}
      <Divider sx={{ mb: 1 }} />
      <Fact label="What">{e.detail}</Fact>
      {i && (
        <>
          <Fact label="Type">{INTERFACE_TYPE_LABEL[i.type] ?? i.type}</Fact>
          <Fact label="Interface">{i.name}</Fact>
          <Fact label="Link">{i.state === 'up' ? 'up' : 'down'}</Fact>
          <Fact label="Speed">{speedText(i.speedMbps)}</Fact>
          <Fact label="MAC">{i.mac}</Fact>
          <Fact label="MTU">{i.mtu}</Fact>
          <Fact label="Addresses">
            {(i.addresses ?? []).length
              ? `${i.addresses!.join(', ')}${i.dhcp ? ' (DHCP)' : ''}`
              : undefined}
          </Fact>
          <Fact label="Port of">{i.controller}</Fact>
          <Fact label="Ports">{(i.ports ?? []).join(', ')}</Fact>
          <Fact label="Bond mode">
            {i.bondMode && (BOND_MODE_HELP[i.bondMode]?.label ?? i.bondMode)}
          </Fact>
          <Fact label="VLAN">{i.vlan}</Fact>
          <Fact label="On">{i.baseInterface}</Fact>
          <Fact label="Switch port">{neighborText(i.neighbor)}</Fact>
          <Fact label="Port says">{i.neighbor?.portDescription}</Fact>
          <Fact label="VLANs on the port">{(i.neighbor?.vlans ?? []).join(', ')}</Fact>
        </>
      )}
      {e.bridge && e.kind !== 'bridge' && <Fact label="Bridge">{e.bridge}</Fact>}
      {bridgeObject?.spec?.description && (
        <Fact label="Description">{bridgeObject.spec.description}</Fact>
      )}
      <Divider sx={{ my: 1.5 }} />
      <Stack spacing={1} alignItems="flex-start">
        {e.kind === 'nic' && e.free && (
          <>
            <Typography variant="body2" color="text.secondary">
              Nothing uses this NIC. A bridge on it does not touch the node's main interface.
            </Typography>
            <Button
              variant="contained"
              disabled={!data.canEdit}
              startIcon={<Icon icon="mdi:plus" />}
              onClick={act(() => actions.newBridge(e.name))}
            >
              Make a bridge on this NIC
            </Button>
            <Button
              disabled={!data.canTest}
              startIcon={<Icon icon="mdi:test-tube" />}
              onClick={act(() => actions.newTest({ iface: e.name }))}
            >
              Test a VLAN on this NIC first
            </Button>
          </>
        )}
        {e.kind === 'bridge' && isOvsBridge && (
          <>
            {e.managed &&
            !isInstalledMainBridge(
              e.name,
              data.bridges.find(b => b.metadata.name === e.name)
            ) ? (
              <Button
                variant="outlined"
                disabled={!data.canEdit}
                startIcon={<Icon icon="mdi:pencil-outline" />}
                onClick={act(() => actions.editBridge(e.name))}
              >
                Edit bridge
              </Button>
            ) : (
              <Typography variant="body2" color="text.secondary">
                {isInstalledMainBridge(e.name)
                  ? 'The installation made this bridge: it cannot be changed or removed in this version.'
                  : 'k4all did not make this bridge and does not change it.'}{' '}
                Networks can still go on it.
              </Typography>
            )}
            <Button
              variant="outlined"
              disabled={!data.canEdit}
              startIcon={<Icon icon="mdi:plus" />}
              onClick={act(() => actions.newNetwork(e.name))}
            >
              Add a network
            </Button>
            <Button
              disabled={!data.canTest}
              startIcon={<Icon icon="mdi:test-tube" />}
              onClick={act(() => actions.newTest({ bridge: e.name }))}
            >
              Test a VLAN on this bridge
            </Button>
          </>
        )}
        {e.kind === 'network' && e.network && (
          <>
            <Button
              variant="outlined"
              disabled={!data.canEdit}
              startIcon={<Icon icon="mdi:pencil-outline" />}
              onClick={act(() => actions.editNetwork(e.network!))}
            >
              Edit network
            </Button>
            <Button
              disabled={!data.canTest}
              startIcon={<Icon icon="mdi:test-tube" />}
              onClick={act(() => actions.newTest({ network: e.network }))}
            >
              Test this network
            </Button>
          </>
        )}
        {e.kind === 'use' && e.use === 'workloads' && e.network && (
          <Button
            variant="outlined"
            startIcon={<Icon icon="mdi:code-braces" />}
            onClick={act(() => actions.useNetwork(e.network!))}
          >
            How to attach a VM or a pod
          </Button>
        )}
      </Stack>
    </Box>
  );
}

const LEGEND = (
  ['up', 'down', 'free', 'applying', 'waiting', 'failed', 'rolledBack', 'adopted'] as const
).map(s => phaseViewOf(s));

function Legend(props: { colors: Record<string, string> }) {
  const theme = useTheme();
  const names = Object.keys(props.colors);
  return (
    <Stack
      direction="row"
      spacing={2}
      flexWrap="wrap"
      useFlexGap
      alignItems="center"
      sx={{ color: 'text.secondary' }}
    >
      {LEGEND.map(v => (
        <Stack key={v.state} direction="row" spacing={0.5} alignItems="center">
          <Box
            sx={{
              display: 'flex',
              color: v.tone === 'neutral' ? 'text.disabled' : toneColor(theme, v.tone),
            }}
          >
            <Icon icon={v.icon} width={14} height={14} />
          </Box>
          <Typography variant="caption">{v.state === 'waiting' ? 'Waiting' : v.label}</Typography>
        </Stack>
      ))}
      {names.map(n => (
        <Stack key={n} direction="row" spacing={0.5} alignItems="center">
          <Box sx={{ width: 14, height: 4, borderRadius: 2, backgroundColor: props.colors[n] }} />
          <Typography variant="caption">{n}</Typography>
        </Stack>
      ))}
    </Stack>
  );
}

export function TopologyView(props: { data: NetworkPageData; actions: NetworkActions }) {
  const { data, actions } = props;
  const theme = useTheme();
  const topologies = React.useMemo(
    () => buildTopology(data.inventory, data.bridges, data.networks, data.nodeInfos),
    [data.inventory, data.bridges, data.networks, data.nodeInfos]
  );
  const colors = React.useMemo(
    () => networkColors(data.networks.map(n => n.metadata.name)),
    [data.networks]
  );
  const twins = React.useMemo(() => sameAs(topologies), [topologies]);
  const firewalls = React.useMemo(() => nodeFirewalls(data.nodeConfigs), [data.nodeConfigs]);
  const many = topologies.length > 3;
  const [compact, setCompact] = React.useState(many);
  const [filter, setFilter] = React.useState('');
  const [onlyProblems, setOnlyProblems] = React.useState(false);
  // A node the user opened or closed stays so; the others follow the default.
  const [toggled, setToggled] = React.useState<Record<string, boolean>>({});
  const [hover, setHover] = React.useState<Highlight | null>(null);
  const [open, setOpen] = React.useState<Highlight | null>(null);

  const lit = React.useMemo(
    () => (hover ? highlightOf(topologies, hover.node, hover.id) : null),
    [topologies, hover]
  );
  const isOpen = (t: NodeTopology) =>
    toggled[t.node] ?? (!many || twins[t.node] === null || t.worst !== 'up');
  const shown = topologies.filter(
    t =>
      (!filter.trim() || t.node.toLowerCase().includes(filter.trim().toLowerCase())) &&
      (!onlyProblems || t.worst !== 'up')
  );
  const setAll = (value: boolean) =>
    setToggled(Object.fromEntries(topologies.map(t => [t.node, value])));

  if (topologies.length === 0) {
    return (
      <Centered icon="mdi:help-network-outline" title="No interfaces to show yet">
        {data.support.nmstateMissing
          ? "nmstate is not installed on this cluster, so nothing reports the nodes' interfaces."
          : 'The nodes have not reported their interfaces yet. This takes a minute after k4all-operator starts.'}
      </Centered>
    );
  }

  const openTopology = open ? topologies.find(t => t.node === open.node) : undefined;
  const openElement = openTopology?.elements.find(e => e.id === open?.id);

  return (
    <Box>
      <Stack
        direction={{ xs: 'column', lg: 'row' }}
        spacing={2}
        alignItems={{ lg: 'center' }}
        justifyContent="space-between"
        sx={{ mb: 2 }}
      >
        <Legend colors={colors} />
        <Stack direction="row" spacing={1.5} alignItems="center" flexWrap="wrap" useFlexGap>
          {topologies.length > 1 && (
            <TextField
              size="small"
              placeholder="Filter nodes"
              value={filter}
              onChange={e => setFilter(e.target.value)}
              inputProps={{ 'aria-label': 'Filter nodes' }}
              InputProps={{
                startAdornment: (
                  <InputAdornment position="start">
                    <Icon icon="mdi:magnify" />
                  </InputAdornment>
                ),
              }}
              sx={{ width: 180 }}
            />
          )}
          {topologies.length > 1 && (
            <FormControlLabel
              control={
                <Switch
                  size="small"
                  checked={onlyProblems}
                  onChange={(_, v) => setOnlyProblems(v)}
                />
              }
              label={<Typography variant="body2">Only nodes that need attention</Typography>}
            />
          )}
          <FormControlLabel
            control={<Switch size="small" checked={compact} onChange={(_, v) => setCompact(v)} />}
            label={<Typography variant="body2">Compact</Typography>}
          />
          {topologies.length > 1 && (
            <>
              <Tooltip title="Expand every node">
                <IconButton
                  size="small"
                  onClick={() => setAll(true)}
                  aria-label="Expand every node"
                >
                  <Icon icon="mdi:arrow-expand-vertical" />
                </IconButton>
              </Tooltip>
              <Tooltip title="Collapse every node">
                <IconButton
                  size="small"
                  onClick={() => setAll(false)}
                  aria-label="Collapse every node"
                >
                  <Icon icon="mdi:arrow-collapse-vertical" />
                </IconButton>
              </Tooltip>
            </>
          )}
        </Stack>
      </Stack>

      <Stack spacing={1.5}>
        {shown.map(t => {
          const expanded = isOpen(t);
          const worst = phaseViewOf(t.worst, t.worst === 'up' ? 'Ready' : undefined);
          const firewall = firewalls.find(f => f.node === t.node);
          const twin = twins[t.node];
          return (
            <Box
              key={t.node}
              component="section"
              aria-label={`Node ${t.node}`}
              sx={{
                border: `1px solid ${theme.palette.divider}`,
                borderRadius: 2,
                backgroundColor: alpha(
                  theme.palette.text.primary,
                  theme.palette.mode === 'dark' ? 0.03 : 0.015
                ),
              }}
            >
              <Stack direction="row" alignItems="center" spacing={1} sx={{ px: 1, py: 0.75 }}>
                <IconButton
                  size="small"
                  onClick={() => setToggled(prev => ({ ...prev, [t.node]: !expanded }))}
                  aria-expanded={expanded}
                  aria-label={`${expanded ? 'Collapse' : 'Expand'} ${t.node}`}
                >
                  <Icon icon={expanded ? 'mdi:chevron-down' : 'mdi:chevron-right'} />
                </IconButton>
                <Icon icon="mdi:server-outline" width={20} height={20} />
                <Typography sx={{ fontWeight: 600 }}>{t.node}</Typography>
                {data.nodeKinds[t.node] && (
                  <Chip
                    size="small"
                    variant="outlined"
                    label={data.nodeKinds[t.node]}
                    sx={{ height: 20, fontSize: '0.7rem' }}
                  />
                )}
                {firewall?.running && (
                  <Tooltip title={firewall.text}>
                    <Box
                      sx={{ display: 'flex', color: 'text.secondary' }}
                      aria-label={`${t.node}: ${firewall.text}`}
                      role="img"
                    >
                      <Icon icon="mdi:shield-lock-outline" width={18} height={18} />
                    </Box>
                  </Tooltip>
                )}
                <Typography
                  variant="body2"
                  color="text.secondary"
                  noWrap
                  sx={{ flex: 1, minWidth: 0 }}
                >
                  {t.summary}
                  {twin && !expanded ? ` · same layout as ${twin}` : ''}
                </Typography>
                <PhasePill view={worst} />
              </Stack>
              <Collapse in={expanded} unmountOnExit>
                <Box sx={{ px: 1, pb: 1 }}>
                  <NodeDiagram
                    topology={t}
                    colors={colors}
                    compact={compact}
                    lit={lit?.[t.node]}
                    active={lit !== null}
                    onHover={setHover}
                    onOpen={id => setOpen({ node: t.node, id })}
                  />
                </Box>
              </Collapse>
            </Box>
          );
        })}
        {shown.length === 0 && (
          <Typography variant="body2" color="text.secondary" sx={{ py: 4, textAlign: 'center' }}>
            No node matches.
          </Typography>
        )}
      </Stack>

      <SidePanel open={!!openElement} onClose={() => setOpen(null)}>
        {openElement && open && (
          <ElementDetails
            node={open.node}
            element={openElement}
            data={data}
            actions={actions}
            onClose={() => setOpen(null)}
          />
        )}
      </SidePanel>
    </Box>
  );
}
