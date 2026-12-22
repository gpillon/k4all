/*
 * The bridge dialog's mapping editor: one row per node, its NICs as ports
 * in a line, and from the picked ones a wire into the bond (two or more
 * NICs) and on into the bridge. Clicking a port picks or drops the NIC: on
 * every node while "Same NICs on every node" is on, on that node alone
 * otherwise. A NIC something else uses is drawn locked and says why on
 * hover and to a screen reader; one without link carries a warning mark.
 * Everything shown comes from model/bridgeMap.ts: this file only draws.
 */

import { Icon } from '@iconify/react';
import {
  alpha,
  Box,
  Button,
  ButtonBase,
  Checkbox,
  Chip,
  FormControlLabel,
  IconButton,
  InputAdornment,
  Stack,
  Switch,
  TextField,
  Theme,
  ToggleButton,
  ToggleButtonGroup,
  Tooltip,
  Typography,
  useTheme,
} from '@mui/material';
import React from 'react';
import {
  filterMapRows,
  foldableRows,
  MapPort,
  MapRow,
  mapRowLayout,
  PortTone,
} from '../../model/bridgeMap';
import { BOND_MODE_HELP } from '../../model/networkForms';

function toneOf(theme: Theme, tone: PortTone): string {
  switch (tone) {
    case 'picked':
    case 'main':
      return theme.palette.primary.main;
    case 'error':
      return theme.palette.error.main;
    case 'warning':
      return theme.palette.warning.main;
    default:
      return theme.palette.divider;
  }
}

function Port(props: {
  port: MapPort;
  box: { x: number; y: number; w: number; h: number };
  onToggle: () => void;
}) {
  const theme = useTheme();
  const { port: p, box } = props;
  const accent = toneOf(theme, p.tone);
  const locked = p.tone === 'blocked';
  const hatch = alpha(theme.palette.text.primary, theme.palette.mode === 'dark' ? 0.08 : 0.05);
  return (
    <Tooltip
      title={<Box sx={{ whiteSpace: 'pre-line' }}>{p.title || p.nic}</Box>}
      enterDelay={300}
      disableInteractive
    >
      <ButtonBase
        focusRipple={p.clickable}
        aria-pressed={p.picked}
        aria-disabled={!p.clickable}
        aria-label={p.label}
        data-port={p.nic}
        data-tone={p.tone}
        onClick={() => p.clickable && props.onToggle()}
        sx={{
          position: 'absolute',
          left: box.x,
          top: box.y,
          width: box.w,
          height: box.h,
          display: 'flex',
          alignItems: 'center',
          gap: 0.75,
          pl: 0.75,
          pr: 0.5,
          textAlign: 'left',
          borderRadius: 1.5,
          cursor: p.clickable ? 'pointer' : 'not-allowed',
          border: `1px ${p.missing ? 'dashed' : 'solid'} ${
            p.picked ? accent : theme.palette.divider
          }`,
          borderLeft: `4px solid ${
            p.picked ? accent : locked ? theme.palette.divider : 'transparent'
          }`,
          color: 'text.primary',
          backgroundColor: p.picked
            ? alpha(accent, theme.palette.mode === 'dark' ? 0.18 : 0.08)
            : theme.palette.background.paper,
          backgroundImage: locked
            ? `repeating-linear-gradient(135deg, ${hatch} 0 6px, transparent 6px 12px)`
            : undefined,
          opacity: locked ? 0.75 : 1,
          transition: 'background-color 120ms, border-color 120ms',
          '&:hover': p.clickable
            ? {
                borderColor:
                  accent === theme.palette.divider ? theme.palette.text.secondary : accent,
              }
            : undefined,
          '&.Mui-focusVisible': {
            outline: `2px solid ${theme.palette.primary.main}`,
            outlineOffset: 1,
          },
        }}
      >
        <Box
          sx={{
            display: 'flex',
            color: p.picked ? accent : locked ? 'text.disabled' : 'text.secondary',
          }}
        >
          <Icon
            icon={
              p.missing
                ? 'mdi:help-rhombus-outline'
                : locked
                ? 'mdi:lock-outline'
                : p.picked
                ? 'mdi:check-circle'
                : 'mdi:ethernet'
            }
            width={18}
            height={18}
          />
        </Box>
        <Box sx={{ minWidth: 0, flex: 1, lineHeight: 1.15 }}>
          <Typography noWrap sx={{ fontSize: '0.8rem', fontWeight: 600, fontFamily: 'monospace' }}>
            {p.nic}
          </Typography>
          <Stack direction="row" spacing={0.5} alignItems="center" sx={{ minWidth: 0 }}>
            {p.management && (
              <Box
                component="span"
                sx={{
                  flexShrink: 0,
                  px: 0.5,
                  borderRadius: 0.75,
                  fontSize: '0.6rem',
                  fontWeight: 700,
                  letterSpacing: '0.04em',
                  lineHeight: 1.5,
                  color: theme.palette.primary.contrastText,
                  backgroundColor: theme.palette.primary.main,
                }}
              >
                MGMT
              </Box>
            )}
            {!p.up && !p.missing && (
              <Box sx={{ display: 'flex', flexShrink: 0, color: 'warning.main' }} aria-hidden>
                <Icon icon="mdi:alert-outline" width={12} height={12} />
              </Box>
            )}
            <Typography
              noWrap
              sx={{
                fontSize: '0.68rem',
                color: p.tone === 'error' ? 'error.main' : 'text.secondary',
              }}
            >
              {p.detail}
            </Typography>
          </Stack>
        </Box>
      </ButtonBase>
    </Tooltip>
  );
}

function UplinkBox(props: {
  box: { x: number; y: number; w: number; h: number };
  icon: string;
  name: string;
  detail: string;
  title: string;
  strong?: boolean;
}) {
  const theme = useTheme();
  return (
    <Tooltip title={props.title} enterDelay={300} disableInteractive>
      <Box
        sx={{
          position: 'absolute',
          left: props.box.x,
          top: props.box.y,
          width: props.box.w,
          height: props.box.h,
          display: 'flex',
          alignItems: 'center',
          gap: 0.75,
          px: 0.75,
          borderRadius: 1.5,
          border: `1px solid ${props.strong ? theme.palette.primary.main : theme.palette.divider}`,
          backgroundColor: props.strong
            ? alpha(theme.palette.primary.main, theme.palette.mode === 'dark' ? 0.2 : 0.1)
            : theme.palette.background.paper,
        }}
      >
        <Box sx={{ display: 'flex', color: 'text.secondary' }}>
          <Icon icon={props.icon} width={18} height={18} />
        </Box>
        <Box sx={{ minWidth: 0, lineHeight: 1.1 }}>
          <Typography noWrap sx={{ fontSize: '0.78rem', fontWeight: 600, fontFamily: 'monospace' }}>
            {props.name}
          </Typography>
          <Typography noWrap sx={{ fontSize: '0.66rem', color: 'text.secondary' }}>
            {props.detail}
          </Typography>
        </Box>
      </Box>
    </Tooltip>
  );
}

function RowDiagram(props: { row: MapRow; bridge: string; onToggleNic: (nic: string) => void }) {
  const theme = useTheme();
  const { row } = props;
  const layout = mapRowLayout(row);
  const bondMode = row.bondMode ?? '';
  const bondHelp = BOND_MODE_HELP[bondMode];
  return (
    <Box sx={{ overflowX: 'auto', pb: 0.5 }}>
      <Box sx={{ position: 'relative', width: layout.width, height: layout.height }}>
        <svg
          width={layout.width}
          height={layout.height}
          aria-hidden
          style={{ position: 'absolute', left: 0, top: 0, pointerEvents: 'none' }}
        >
          {layout.wires.map((w, i) => (
            <path
              key={`${w.from ?? 'bond'}-${i}`}
              d={w.d}
              fill="none"
              stroke={toneOf(theme, w.tone)}
              strokeWidth={2.5}
              strokeDasharray={w.dashed ? '5 4' : undefined}
              strokeLinecap="round"
            />
          ))}
          {layout.wires.length > 0 && (
            <path
              d={`M ${layout.bridge.x - 7} ${layout.busY - 5} L ${layout.bridge.x - 1} ${
                layout.busY
              } L ${layout.bridge.x - 7} ${layout.busY + 5}`}
              fill="none"
              stroke={toneOf(
                theme,
                layout.wires.some(w => w.tone === 'error') ? 'error' : 'picked'
              )}
              strokeWidth={2}
              strokeLinecap="round"
              strokeLinejoin="round"
            />
          )}
        </svg>
        {row.ports.map((p, i) => (
          <Port
            key={p.nic}
            port={p}
            box={layout.ports[i]}
            onToggle={() => props.onToggleNic(p.nic)}
          />
        ))}
        {layout.bond && (
          <UplinkBox
            box={layout.bond}
            icon="mdi:vector-link"
            name={row.bondName ?? 'bond'}
            detail={bondHelp?.short ?? bondMode}
            title={`The bond ${row.bondName ?? ''} of ${row.picked.join(' and ')}: ${
              bondHelp?.label ?? bondMode
            }. ${bondHelp?.help ?? ''}`}
          />
        )}
        <UplinkBox
          box={layout.bridge}
          icon="mdi:bridge"
          name={props.bridge}
          detail={row.mode === 'none' ? 'no uplink' : 'bridge'}
          title={`The bridge ${props.bridge} on ${row.node}: ${row.uplink}.`}
          strong
        />
      </Box>
    </Box>
  );
}

function RowHeader(props: {
  row: MapRow;
  perNode: boolean;
  onInclude: () => void;
  onCopy: () => void;
  onNoUplink: (noUplink: boolean) => void;
}) {
  const { row } = props;
  const problem = row.issues.find(i => i.severity === 'error') ?? row.issues[0];
  return (
    <Box sx={{ width: { xs: '100%', md: 200 }, flexShrink: 0, minWidth: 0 }}>
      <Stack direction="row" spacing={0.75} alignItems="center" sx={{ minWidth: 0 }}>
        {row.toggle ? (
          <Checkbox
            size="small"
            checked={row.included}
            onChange={props.onInclude}
            inputProps={{ 'aria-label': `${row.node} gets the bridge` }}
            sx={{ p: 0.25 }}
          />
        ) : (
          <Box sx={{ display: 'flex', color: 'text.secondary', pl: 0.25 }}>
            <Icon icon="mdi:server-outline" width={18} height={18} />
          </Box>
        )}
        <Typography noWrap sx={{ fontWeight: 600, fontSize: '0.9rem' }} title={row.node}>
          {row.node}
        </Typography>
        {row.nodeKind && (
          <Chip
            size="small"
            variant="outlined"
            label={row.nodeKind}
            sx={{ height: 18, fontSize: '0.66rem', flexShrink: 0 }}
          />
        )}
        {props.perNode && row.included && row.editable && (
          <Stack direction="row" sx={{ ml: 'auto !important' }}>
            <Tooltip
              title={
                row.noUplink
                  ? 'No uplink on this node. Click to give it the NICs picked for the others.'
                  : 'No uplink on this node: the bridge stays inside it.'
              }
            >
              <IconButton
                size="small"
                onClick={() => props.onNoUplink(!row.noUplink)}
                aria-label={`No uplink on ${row.node}`}
                aria-pressed={row.noUplink}
                color={row.noUplink ? 'primary' : 'default'}
              >
                <Icon icon="mdi:link-variant-off" width={16} height={16} />
              </IconButton>
            </Tooltip>
            {!row.noUplink && (
              <Tooltip title="Use these NICs on every node">
                <IconButton
                  size="small"
                  onClick={props.onCopy}
                  aria-label={`Use the NICs of ${row.node} on every node`}
                >
                  <Icon icon="mdi:content-copy" width={16} height={16} />
                </IconButton>
              </Tooltip>
            )}
          </Stack>
        )}
      </Stack>
      <Typography
        variant="caption"
        component="div"
        sx={{
          pl: 3.25,
          color: !row.included
            ? 'text.disabled'
            : row.worst === 'error'
            ? 'error.main'
            : row.worst === 'warning'
            ? 'warning.main'
            : 'text.secondary',
          wordBreak: 'break-word',
        }}
      >
        {!row.included
          ? 'Not on this bridge'
          : row.kept
          ? row.kept
          : problem
          ? problem.message.replace(`${row.node}: `, '')
          : row.unreported
          ? 'Has not reported its NICs'
          : `${row.uplink}${row.own ? ' · its own' : ''}`}
      </Typography>
    </Box>
  );
}

export function BridgeMap(props: {
  rows: MapRow[];
  bridge: string;
  /** NICs are picked: the "same or per node" switch shows. */
  picking: boolean;
  perNode: boolean;
  onPerNode: (perNode: boolean) => void;
  onToggleNic: (node: string, nic: string) => void;
  onToggleNode: (node: string) => void;
  onCopy: (node: string) => void;
  onNoUplink: (node: string, noUplink: boolean) => void;
}) {
  const { rows } = props;
  const theme = useTheme();
  const [filter, setFilter] = React.useState('');
  const [onlyProblems, setOnlyProblems] = React.useState(false);
  const many = rows.length > 6;
  const [compact, setCompact] = React.useState(many);
  const [opened, setOpened] = React.useState<string[]>([]);
  const shown = filterMapRows(rows, filter, onlyProblems);
  const folded = new Set(compact ? foldableRows(rows).filter(n => !opened.includes(n)) : []);
  const included = rows.filter(r => r.included).length;
  return (
    <Box>
      <Stack
        direction={{ xs: 'column', md: 'row' }}
        spacing={1.5}
        alignItems={{ md: 'center' }}
        justifyContent="space-between"
        sx={{ mb: 1 }}
      >
        <Box>
          <Typography sx={{ fontWeight: 600 }}>Nodes and NICs</Typography>
          <Typography variant="body2" color="text.secondary">
            {!props.picking
              ? 'Which nodes get the bridge, and what it connects to there.'
              : props.perNode
              ? 'Click a NIC to use it on that node only. Two or more NICs make a bond.'
              : 'Click a NIC to use it: the NIC of that name is picked on every node. Two or more NICs make a bond.'}
          </Typography>
        </Box>
        {props.picking && included > 1 && (
          <ToggleButtonGroup
            size="small"
            exclusive
            value={props.perNode ? 'node' : 'same'}
            onChange={(_, v) => v && props.onPerNode(v === 'node')}
            aria-label="NICs on the nodes"
          >
            <ToggleButton value="same" sx={{ textTransform: 'none', px: 1.5 }}>
              <Icon icon="mdi:link-variant" width={16} height={16} />
              <Box component="span" sx={{ ml: 0.75 }}>
                Same NICs on every node
              </Box>
            </ToggleButton>
            <ToggleButton value="node" sx={{ textTransform: 'none', px: 1.5 }}>
              <Icon icon="mdi:link-variant-off" width={16} height={16} />
              <Box component="span" sx={{ ml: 0.75 }}>
                Different per node
              </Box>
            </ToggleButton>
          </ToggleButtonGroup>
        )}
      </Stack>
      {many && (
        <Stack direction="row" spacing={1.5} alignItems="center" sx={{ mb: 1 }}>
          <TextField
            size="small"
            placeholder="Filter nodes"
            value={filter}
            onChange={e => setFilter(e.target.value)}
            inputProps={{ 'aria-label': 'Filter the nodes of the map' }}
            InputProps={{
              startAdornment: (
                <InputAdornment position="start">
                  <Icon icon="mdi:magnify" />
                </InputAdornment>
              ),
            }}
            sx={{ width: 200 }}
          />
          <FormControlLabel
            control={
              <Switch size="small" checked={onlyProblems} onChange={(_, v) => setOnlyProblems(v)} />
            }
            label={<Typography variant="body2">Only nodes with a problem</Typography>}
          />
          <FormControlLabel
            control={<Switch size="small" checked={compact} onChange={(_, v) => setCompact(v)} />}
            label={<Typography variant="body2">Compact</Typography>}
          />
          <Typography variant="body2" color="text.secondary">
            {included} of {rows.length} nodes get the bridge
          </Typography>
        </Stack>
      )}
      <Box
        role="list"
        aria-label="Nodes and NICs"
        sx={{
          border: `1px solid ${theme.palette.divider}`,
          borderRadius: 2,
          maxHeight: many ? 460 : undefined,
          overflowY: many ? 'auto' : undefined,
          backgroundColor: alpha(
            theme.palette.text.primary,
            theme.palette.mode === 'dark' ? 0.03 : 0.015
          ),
        }}
      >
        {shown.map((row, i) => (
          <Stack
            key={row.node}
            role="listitem"
            aria-label={`${row.node}: ${row.included ? row.uplink : 'not on this bridge'}`}
            direction={{ xs: 'column', md: 'row' }}
            spacing={1.5}
            alignItems={{ md: row.included && !folded.has(row.node) ? 'flex-start' : 'center' }}
            sx={{
              px: 1.25,
              py: row.included && !folded.has(row.node) ? 1.25 : 0.75,
              borderTop: i === 0 ? 'none' : `1px solid ${theme.palette.divider}`,
              opacity: row.included ? 1 : 0.7,
            }}
          >
            <RowHeader
              row={row}
              perNode={props.perNode}
              onInclude={() => props.onToggleNode(row.node)}
              onCopy={() => props.onCopy(row.node)}
              onNoUplink={noUplink => props.onNoUplink(row.node, noUplink)}
            />
            {row.included && folded.has(row.node) ? (
              <Stack direction="row" spacing={1} alignItems="center" sx={{ minWidth: 0 }}>
                <Typography variant="body2" color="text.secondary" noWrap>
                  {row.uplink} · like the others
                </Typography>
                <Button
                  size="small"
                  onClick={() => setOpened([...opened, row.node])}
                  aria-label={`Show the NICs of ${row.node}`}
                >
                  Show NICs
                </Button>
              </Stack>
            ) : (
              row.included &&
              (row.ports.length === 0 && row.mode === 'interfaces' ? (
                <Typography variant="body2" color="text.secondary" sx={{ pt: 0.5 }}>
                  {row.noUplink
                    ? 'No NICs reported: the node gets the bridge with no uplink.'
                    : 'No NICs reported: the node takes the NICs picked for the others.'}
                </Typography>
              ) : (
                <Box sx={{ minWidth: 0, flex: 1 }}>
                  <RowDiagram
                    row={row}
                    bridge={props.bridge}
                    onToggleNic={nic => props.onToggleNic(row.node, nic)}
                  />
                </Box>
              ))
            )}
          </Stack>
        ))}
        {shown.length === 0 && (
          <Typography variant="body2" color="text.secondary" sx={{ p: 2, textAlign: 'center' }}>
            No node matches.
          </Typography>
        )}
      </Box>
      {props.picking && (
        <Stack
          direction="row"
          spacing={2}
          flexWrap="wrap"
          useFlexGap
          sx={{ mt: 0.75, color: 'text.secondary' }}
          aria-hidden
        >
          {[
            { icon: 'mdi:check-circle', text: 'picked', color: 'primary.main' },
            { icon: 'mdi:ethernet', text: 'free: click to pick', color: 'text.secondary' },
            { icon: 'mdi:lock-outline', text: 'in use: hover for why', color: 'text.disabled' },
            { icon: 'mdi:alert-outline', text: 'no link', color: 'warning.main' },
          ].map(l => (
            <Stack key={l.text} direction="row" spacing={0.5} alignItems="center">
              <Box sx={{ display: 'flex', color: l.color }}>
                <Icon icon={l.icon} width={14} height={14} />
              </Box>
              <Typography variant="caption">{l.text}</Typography>
            </Stack>
          ))}
        </Stack>
      )}
    </Box>
  );
}
