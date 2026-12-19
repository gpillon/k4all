/*
 * The Tests tab: run a NetworkTest and read it. The newest tests are
 * listed; the chosen one shows who reached whom as a node × node table
 * (each cell: reachable, loss, round trip, MTU, the peer's MAC), the extra
 * targets, and the operator's own summary. A running test fills in live.
 */

import { Icon } from '@iconify/react';
import {
  alpha,
  Box,
  Button,
  IconButton,
  List,
  ListItemButton,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableRow,
  Tooltip,
  Typography,
  useTheme,
} from '@mui/material';
import React from 'react';
import { Tone } from '../../model/components';
import {
  CellState,
  isTestDone,
  MatrixCell,
  sortTests,
  testMatrix,
  testSubject,
  testTargets,
  testView,
} from '../../model/networkTests';
import { NetworkTestObject } from '../../model/networkTypes';
import { agoText } from '../common/live';
import { Mono, Panel, toneColor, TonePill } from '../common/ui';
import { useTick } from './ConfirmBanner';
import { NetworkActions, NetworkPageData } from './pageData';
import { TabIntro } from './parts';

const CELL: Record<CellState, { tone: Tone; icon: string; word: string }> = {
  self: { tone: 'neutral', icon: 'mdi:minus', word: '' },
  ok: { tone: 'success', icon: 'mdi:check-circle-outline', word: 'reachable' },
  degraded: { tone: 'warning', icon: 'mdi:alert-outline', word: 'reachable, with a problem' },
  fail: { tone: 'error', icon: 'mdi:close-circle-outline', word: 'not reachable' },
  pending: { tone: 'neutral', icon: 'mdi:timer-outline', word: 'no result yet' },
};

function ResultCell(props: { cell: MatrixCell }) {
  const theme = useTheme();
  const { cell } = props;
  const look = CELL[cell.state];
  if (cell.state === 'self') {
    return <TableCell sx={{ backgroundColor: 'action.hover' }} aria-label="the node itself" />;
  }
  const color = toneColor(theme, look.tone);
  return (
    <Tooltip title={cell.title}>
      <TableCell
        aria-label={cell.title}
        sx={{
          whiteSpace: 'nowrap',
          backgroundColor:
            look.tone === 'neutral'
              ? undefined
              : alpha(color, theme.palette.mode === 'dark' ? 0.16 : 0.08),
        }}
      >
        <Stack direction="row" spacing={0.5} alignItems="center">
          <Box sx={{ display: 'flex', color }}>
            <Icon icon={look.icon} width={16} height={16} />
          </Box>
          <Typography variant="body2">{cell.text}</Typography>
        </Stack>
        {cell.result?.mac && (
          <Typography variant="caption" color="text.secondary" sx={{ fontFamily: 'monospace' }}>
            {cell.result.mac}
          </Typography>
        )}
      </TableCell>
    </Tooltip>
  );
}

export function TestResult(props: { test: NetworkTestObject }) {
  const { test } = props;
  const view = testView(test);
  const matrix = testMatrix(test);
  const targets = testTargets(test, matrix.nodes);
  const unable = matrix.nodes.filter(n => matrix.sources[n]?.message);
  // One node pings no other node: its node-to-node matrix would be a single empty cell.
  const pairs = matrix.nodes.length > 1;
  const alone = matrix.nodes.length === 1 ? matrix.nodes[0] : undefined;
  return (
    <Stack spacing={2}>
      <Stack direction="row" spacing={1.5} alignItems="center" flexWrap="wrap" useFlexGap>
        <Typography sx={{ fontWeight: 600 }}>{testSubject(test)}</Typography>
        <TonePill tone={view.tone} label={view.label} busy={view.busy} />
        {view.counts && (
          <Typography variant="body2" color="text.secondary">
            {view.counts}
          </Typography>
        )}
        {test.spec?.mtu && (
          <Typography variant="body2" color="text.secondary">
            MTU {test.spec.mtu} checked
          </Typography>
        )}
      </Stack>
      {test.status?.message && (
        <Typography variant="body2" sx={{ wordBreak: 'break-word' }}>
          {test.status.message}
        </Typography>
      )}
      {unable.map(n => (
        <Typography key={n} variant="body2" color="error">
          {n} could not take part: {matrix.sources[n].message}
        </Typography>
      ))}
      {matrix.nodes.length === 0 ? (
        <Typography variant="body2" color="text.secondary">
          {isTestDone(test)
            ? 'The test has no result.'
            : 'Waiting for the nodes to start the test…'}
        </Typography>
      ) : !pairs ? (
        <Typography variant="body2" color="text.secondary">
          {alone} is the only node in the test, so no node pings another
          {targets.length > 0 ? ': only the extra targets are checked' : ''}.
          {alone && matrix.sources[alone]?.address
            ? ` It tested from ${matrix.sources[alone].address}${
                matrix.sources[alone].interface ? ` on ${matrix.sources[alone].interface}` : ''
              }.`
            : ''}
        </Typography>
      ) : (
        <Box sx={{ overflowX: 'auto' }}>
          <Table size="small" aria-label="Who reached whom">
            <TableHead>
              <TableRow>
                <TableCell>From ↓ to →</TableCell>
                {matrix.nodes.map(n => (
                  <TableCell key={n}>{n}</TableCell>
                ))}
              </TableRow>
            </TableHead>
            <TableBody>
              {matrix.nodes.map(from => (
                <TableRow key={from}>
                  <TableCell component="th" scope="row">
                    <Typography variant="body2" sx={{ fontWeight: 600 }}>
                      {from}
                    </Typography>
                    {matrix.sources[from]?.address && (
                      <Typography variant="caption" color="text.secondary">
                        {matrix.sources[from].address}
                        {matrix.sources[from].interface
                          ? ` on ${matrix.sources[from].interface}`
                          : ''}
                      </Typography>
                    )}
                  </TableCell>
                  {matrix.nodes.map(to => (
                    <ResultCell key={to} cell={matrix.cells[from][to]} />
                  ))}
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </Box>
      )}
      {targets.length > 0 && (
        <Box sx={{ overflowX: 'auto' }}>
          <Table size="small" aria-label="Extra targets">
            <TableHead>
              <TableRow>
                <TableCell>Target</TableCell>
                {matrix.nodes.map(n => (
                  <TableCell key={n}>from {n}</TableCell>
                ))}
              </TableRow>
            </TableHead>
            <TableBody>
              {targets.map(t => (
                <TableRow key={t.target}>
                  <TableCell component="th" scope="row">
                    <Mono>{t.target}</Mono>
                  </TableCell>
                  {t.cells.map(c => (
                    <ResultCell key={c.node} cell={c.cell} />
                  ))}
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </Box>
      )}
      {(pairs || targets.length > 0) && (
        <Typography variant="caption" color="text.secondary">
          {pairs
            ? 'Each cell is one node pinging another'
            : 'Each cell is the node pinging a target'}
          . A MAC address means the peer answered ARP: with "no ping, ARP ok" it is on the VLAN but
          drops pings
          {pairs
            ? ', and two nodes that see the same MAC for different peers point to an address used twice'
            : ''}
          .
        </Typography>
      )}
    </Stack>
  );
}

export function TestsTab(props: {
  data: NetworkPageData;
  actions: NetworkActions;
  selected: string | null;
  onSelect: (name: string) => void;
  onDelete: (name: string) => void;
}) {
  const { data, actions } = props;
  const now = useTick(5000);
  const tests = sortTests(data.tests);
  const current = tests.find(t => t.metadata.name === props.selected) ?? tests[0];
  return (
    <Box>
      <TabIntro
        action={
          <Button
            variant="contained"
            startIcon={<Icon icon="mdi:test-tube" />}
            disabled={!data.canTest}
            onClick={() => actions.newTest()}
          >
            Run a test
          </Button>
        }
      >
        A test checks that the nodes really talk on a network: every node pings every other one, and
        the targets you name. It can also probe a VLAN before anything is configured on it.
      </TabIntro>
      {!data.support.tests ? (
        <Typography variant="body2" color="text.secondary" sx={{ py: 4, textAlign: 'center' }}>
          The installed k4all-operator does not serve NetworkTest.
        </Typography>
      ) : tests.length === 0 ? (
        <Typography variant="body2" color="text.secondary" sx={{ py: 4, textAlign: 'center' }}>
          No test was run yet.
        </Typography>
      ) : (
        <Stack direction={{ xs: 'column', lg: 'row' }} spacing={2} alignItems="flex-start">
          <Box sx={{ width: { xs: '100%', lg: 320 }, flexShrink: 0 }}>
            <Panel title="Recent tests" icon="mdi:history" dense>
              <List dense disablePadding aria-label="Recent tests">
                {tests.slice(0, 20).map(t => {
                  const view = testView(t);
                  const name = t.metadata.name ?? '';
                  const created = Date.parse(t.metadata.creationTimestamp ?? '');
                  return (
                    <ListItemButton
                      key={name}
                      selected={current?.metadata.name === name}
                      onClick={() => props.onSelect(name)}
                      sx={{ borderRadius: 1, alignItems: 'flex-start' }}
                    >
                      <Box sx={{ flex: 1, minWidth: 0 }}>
                        <Typography variant="body2" noWrap sx={{ fontWeight: 600 }}>
                          {testSubject(t)}
                        </Typography>
                        <Typography variant="caption" color="text.secondary" noWrap component="div">
                          {Number.isNaN(created) ? name : agoText(created, now)}
                        </Typography>
                        <Box sx={{ mt: 0.5 }}>
                          <TonePill tone={view.tone} label={view.label} busy={view.busy} />
                        </Box>
                      </Box>
                      <Tooltip title="Delete this test">
                        <span>
                          <IconButton
                            size="small"
                            disabled={!data.canTest}
                            aria-label={`Delete test ${name}`}
                            onClick={e => {
                              e.stopPropagation();
                              props.onDelete(name);
                            }}
                          >
                            <Icon icon="mdi:delete-outline" />
                          </IconButton>
                        </span>
                      </Tooltip>
                    </ListItemButton>
                  );
                })}
              </List>
            </Panel>
          </Box>
          <Box sx={{ flex: 1, minWidth: 0, width: '100%' }}>
            {current && (
              <Panel title={current.metadata.name} icon="mdi:test-tube" dense>
                <TestResult test={current} />
              </Panel>
            )}
          </Box>
        </Stack>
      )}
    </Box>
  );
}
