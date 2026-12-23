/*
 * The Firewall tab: what firewalld does on every node (read only), and the
 * FirewallRules, which open ports on the nodes. k4all only opens ports
 * here; it never closes one. Rules a console made (Cairn, Hangar) are
 * shown with their owner and are not changed here.
 */

import { Icon } from '@iconify/react';
import {
  Alert,
  Box,
  Button,
  Chip,
  Grid,
  IconButton,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableRow,
  Tooltip,
  Typography,
} from '@mui/material';
import React from 'react';
import {
  FIREWALL_REASON_VIEW,
  firewallRows,
  nodeFirewalls,
  NodeFirewallView,
} from '../../model/networkFirewall';
import { Mono, Panel, TonePill } from '../common/ui';
import { NetworkPageData } from './pageData';
import { ReasonMark, TabIntro } from './parts';

function NodeFirewallCard(props: { view: NodeFirewallView }) {
  const { view } = props;
  const fw = view.firewall;
  const zones = (fw?.zones ?? []).filter(
    z => (z.interfaces ?? []).length + (z.ports ?? []).length + (z.services ?? []).length > 0
  );
  return (
    <Panel
      dense
      title={view.node}
      icon={view.running ? 'mdi:shield-lock-outline' : 'mdi:shield-off-outline'}
      action={
        <TonePill
          tone={view.running ? 'success' : 'neutral'}
          label={
            view.running
              ? 'firewalld runs'
              : view.running === false
              ? 'no firewalld'
              : 'not reported'
          }
        />
      }
    >
      <Typography variant="body2" color="text.secondary" sx={{ mb: zones.length ? 1.5 : 0 }}>
        {view.text}.
      </Typography>
      {view.running &&
        zones.map(z => (
          <Box key={z.name} sx={{ mb: 1.5 }}>
            <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap>
              <Typography variant="body2" sx={{ fontWeight: 600 }}>
                Zone {z.name}
              </Typography>
              {z.name === fw?.defaultZone && (
                <Chip size="small" variant="outlined" label="default" />
              )}
              <Typography variant="caption" color="text.secondary">
                {(z.interfaces ?? []).length ? (z.interfaces ?? []).join(', ') : 'no interface'}
              </Typography>
            </Stack>
            <Stack direction="row" spacing={0.5} flexWrap="wrap" useFlexGap sx={{ mt: 0.5 }}>
              {(z.services ?? []).map(s => (
                <Chip key={`s-${s}`} size="small" label={s} />
              ))}
              {(z.ports ?? []).map(p => (
                <Chip key={`p-${p}`} size="small" variant="outlined" label={p} />
              ))}
              {(z.services ?? []).length + (z.ports ?? []).length === 0 && (
                <Typography variant="caption" color="text.secondary">
                  nothing open
                </Typography>
              )}
            </Stack>
          </Box>
        ))}
      {view.running && (fw?.k4allPorts ?? []).length > 0 && (
        <Typography variant="caption" color="text.secondary" component="div">
          Opened by k4all rules: {(fw?.k4allPorts ?? []).join(', ')}
        </Typography>
      )}
    </Panel>
  );
}

export function FirewallTab(props: {
  data: NetworkPageData;
  onNew: () => void;
  onEdit: (name: string) => void;
  onDelete: (name: string) => void;
}) {
  const { data } = props;
  const nodes = nodeFirewalls(data.nodeConfigs);
  const rows = firewallRows(data.firewallRules, data.networks, data.nodeInfos);
  const enabled = data.cc?.spec?.networking?.firewalld?.enabled;
  const noneRuns = nodes.length > 0 && nodes.every(n => n.running === false);
  return (
    <Box>
      <TabIntro
        action={
          <Button
            variant="contained"
            startIcon={<Icon icon="mdi:plus" />}
            disabled={!data.canFirewall}
            onClick={props.onNew}
          >
            Open ports
          </Button>
        }
      >
        The firewall of the nodes themselves (firewalld), for what listens on a node's own address:
        storage daemons, NFS, iSCSI. k4all only opens ports here; it never closes one. Whether
        firewalld runs is chosen at installation
        {enabled === undefined ? '' : ` (this cluster: ${enabled ? 'on' : 'off'})`} and is not
        changed here.
      </TabIntro>
      {noneRuns && (
        <Alert severity="info" sx={{ mb: 2 }}>
          firewalld is not running on any node: every port is open, and rules are kept but have
          nothing to do. That is not an error.
        </Alert>
      )}
      <Grid container spacing={2} sx={{ mb: 3 }}>
        {nodes.map(n => (
          <Grid item xs={12} md={6} xl={4} key={n.node}>
            <NodeFirewallCard view={n} />
          </Grid>
        ))}
        {nodes.length === 0 && (
          <Grid item xs={12}>
            <Typography variant="body2" color="text.secondary">
              No node has reported its firewall yet.
            </Typography>
          </Grid>
        )}
      </Grid>
      <Panel title="Rules" icon="mdi:shield-check-outline" dense>
        {rows.length === 0 ? (
          <Typography variant="body2" color="text.secondary" sx={{ py: 3, textAlign: 'center' }}>
            No rule yet. k4all and its consoles add one when something needs a port on the nodes.
          </Typography>
        ) : (
          <Box sx={{ overflowX: 'auto' }}>
            <Table size="small" aria-label="Firewall rules">
              <TableHead>
                <TableRow>
                  <TableCell>Name</TableCell>
                  <TableCell>Ports</TableCell>
                  <TableCell>Open to</TableCell>
                  <TableCell>Nodes</TableCell>
                  <TableCell>Made by</TableCell>
                  <TableCell>State</TableCell>
                  <TableCell />
                </TableRow>
              </TableHead>
              <TableBody>
                {rows.map(r => (
                  <TableRow key={r.name} hover>
                    <TableCell>
                      <Typography
                        sx={{ fontWeight: 600, fontFamily: 'monospace', fontSize: '0.875rem' }}
                      >
                        {r.name}
                      </Typography>
                      {r.object.spec?.description && (
                        <Typography variant="caption" color="text.secondary">
                          {r.object.spec.description}
                        </Typography>
                      )}
                    </TableCell>
                    <TableCell>
                      <Mono>{r.ports}</Mono>
                    </TableCell>
                    <TableCell>{r.source}</TableCell>
                    <TableCell>{r.nodes}</TableCell>
                    <TableCell>
                      {r.owner ? (
                        <Tooltip
                          title={`${r.owner} owns this rule and writes it again if it is changed. Change it in ${r.owner}.`}
                        >
                          <Chip
                            size="small"
                            icon={<Icon icon="mdi:lock-outline" />}
                            label={`made by ${r.owner}`}
                          />
                        </Tooltip>
                      ) : (
                        'you'
                      )}
                    </TableCell>
                    <TableCell sx={{ maxWidth: 300 }}>
                      <TonePill tone={r.view.tone} label={r.view.label} busy={r.view.busy} />
                      {r.progress && (
                        <Typography variant="caption" color="text.secondary" component="div">
                          {r.progress}
                        </Typography>
                      )}
                      {r.message && (
                        <Typography
                          variant="caption"
                          color={r.view.tone === 'error' ? 'error' : 'text.secondary'}
                          component="div"
                          sx={{ wordBreak: 'break-word' }}
                        >
                          {r.message}
                        </Typography>
                      )}
                      {r.failed.map(f => (
                        <Typography
                          key={f.node}
                          variant="caption"
                          color="error"
                          component="div"
                          sx={{ wordBreak: 'break-word' }}
                        >
                          <ReasonMark reason={f.reason} views={FIREWALL_REASON_VIEW} />
                          {f.node}: {f.message ?? 'failed'}
                        </Typography>
                      ))}
                      {r.notes.map(n => (
                        <Typography
                          key={n.node}
                          variant="caption"
                          color="text.secondary"
                          component="div"
                          sx={{ wordBreak: 'break-word' }}
                        >
                          <ReasonMark reason={n.reason} views={FIREWALL_REASON_VIEW} />
                          {n.node}: {n.message}
                        </Typography>
                      ))}
                    </TableCell>
                    <TableCell>
                      {r.owner ? (
                        <Typography variant="caption" color="text.secondary">
                          read only
                        </Typography>
                      ) : (
                        <Stack direction="row" spacing={0.25} justifyContent="flex-end">
                          <Tooltip title="Edit">
                            <span>
                              <IconButton
                                size="small"
                                disabled={!data.canFirewall}
                                onClick={() => props.onEdit(r.name)}
                                aria-label={`Edit firewall rule ${r.name}`}
                              >
                                <Icon icon="mdi:pencil-outline" />
                              </IconButton>
                            </span>
                          </Tooltip>
                          <Tooltip title="Delete">
                            <span>
                              <IconButton
                                size="small"
                                disabled={!data.canFirewall}
                                onClick={() => props.onDelete(r.name)}
                                aria-label={`Delete firewall rule ${r.name}`}
                              >
                                <Icon icon="mdi:delete-outline" />
                              </IconButton>
                            </span>
                          </Tooltip>
                        </Stack>
                      )}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </Box>
        )}
        {rows.some(r => r.owner) && (
          <Typography variant="caption" color="text.secondary" component="div" sx={{ mt: 1.5 }}>
            A rule made by a console belongs to it: the console opens the ports its services need
            and removes the rule when they go. It is shown here so you can see every opening in one
            place.
          </Typography>
        )}
      </Panel>
    </Box>
  );
}
