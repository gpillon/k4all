/*
 * The Interfaces, Bridges and Networks tabs of the Network page: tables of
 * what the cluster has, with the buttons that open the page's dialogs.
 */

import { Icon } from '@iconify/react';
import {
  Box,
  Button,
  Checkbox,
  Chip,
  FormControl,
  FormControlLabel,
  IconButton,
  InputLabel,
  MenuItem,
  Select,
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
import { heldMessage } from '../../model/bridgeUse';
import {
  bridgeRows,
  canAddMainBridge,
  INTERFACE_TYPE_LABEL,
  isFreeNic,
  isInstalledMainBridge,
  isMainInterface,
  neighborText,
  networkColors,
  networkRows,
  speedText,
} from '../../model/network';
import { Mono, Panel, TonePill } from '../common/ui';
import { NetworkActions, NetworkPageData } from './pageData';
import { PhasePill, RolloutNote, TabIntro } from './parts';

function RowActions(props: {
  name: string;
  what: string;
  disabled: boolean;
  onEdit?: () => void;
  onDelete?: () => void;
  onTest?: () => void;
  testDisabled?: boolean;
  onUse?: () => void;
}) {
  return (
    <Stack direction="row" spacing={0.25} justifyContent="flex-end">
      {props.onUse && (
        <Tooltip title="How to attach a VM or a pod">
          <IconButton
            size="small"
            onClick={props.onUse}
            aria-label={`How to attach to ${props.name}`}
          >
            <Icon icon="mdi:code-braces" />
          </IconButton>
        </Tooltip>
      )}
      {props.onTest && (
        <Tooltip title="Test">
          <span>
            <IconButton
              size="small"
              onClick={props.onTest}
              disabled={props.testDisabled}
              aria-label={`Test ${props.what} ${props.name}`}
            >
              <Icon icon="mdi:test-tube" />
            </IconButton>
          </span>
        </Tooltip>
      )}
      {props.onEdit && (
        <Tooltip title="Edit">
          <span>
            <IconButton
              size="small"
              onClick={props.onEdit}
              disabled={props.disabled}
              aria-label={`Edit ${props.what} ${props.name}`}
            >
              <Icon icon="mdi:pencil-outline" />
            </IconButton>
          </span>
        </Tooltip>
      )}
      {props.onDelete && (
        <Tooltip title="Delete">
          <span>
            <IconButton
              size="small"
              onClick={props.onDelete}
              disabled={props.disabled}
              aria-label={`Delete ${props.what} ${props.name}`}
            >
              <Icon icon="mdi:delete-outline" />
            </IconButton>
          </span>
        </Tooltip>
      )}
    </Stack>
  );
}

function Empty(props: { children: React.ReactNode }) {
  return (
    <Typography variant="body2" color="text.secondary" sx={{ py: 4, textAlign: 'center' }}>
      {props.children}
    </Typography>
  );
}

export function NetworksTab(props: { data: NetworkPageData; actions: NetworkActions }) {
  const { data, actions } = props;
  const rows = networkRows(data.networks);
  const colors = networkColors(data.networks.map(n => n.metadata.name));
  return (
    <Box>
      <TabIntro
        action={
          <Button
            variant="contained"
            startIcon={<Icon icon="mdi:plus" />}
            disabled={!data.canEdit}
            onClick={() => actions.newNetwork()}
          >
            New network
          </Button>
        }
      >
        A network is a VLAN, or the untagged network, on a bridge: what a port group is on a
        virtualizer. Nodes can have an address on it, and VMs and pods can attach to it.
      </TabIntro>
      <Panel dense>
        {rows.length === 0 ? (
          <Empty>
            No network yet.{' '}
            {data.bridges.length === 0 && data.inventory.length > 0
              ? 'A network goes on a bridge: make a bridge first, in the Bridges tab.'
              : 'Start with New network.'}
          </Empty>
        ) : (
          <Box sx={{ overflowX: 'auto' }}>
            <Table size="small" aria-label="Networks">
              <TableHead>
                <TableRow>
                  <TableCell>Name</TableCell>
                  <TableCell>Bridge</TableCell>
                  <TableCell>VLAN</TableCell>
                  <TableCell>Subnet</TableCell>
                  <TableCell>Roles</TableCell>
                  <TableCell>Node access</TableCell>
                  <TableCell>VMs and pods</TableCell>
                  <TableCell>State</TableCell>
                  <TableCell />
                </TableRow>
              </TableHead>
              <TableBody>
                {rows.map(r => (
                  <TableRow key={r.name} hover>
                    <TableCell>
                      <Stack direction="row" spacing={1} alignItems="center">
                        <Box
                          aria-hidden
                          sx={{
                            width: 4,
                            height: 22,
                            borderRadius: 2,
                            backgroundColor: colors[r.name],
                          }}
                        />
                        <Box>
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
                        </Box>
                      </Stack>
                    </TableCell>
                    <TableCell>
                      <Mono>{r.bridge}</Mono>
                    </TableCell>
                    <TableCell>
                      <Chip size="small" variant="outlined" label={r.vlan} />
                    </TableCell>
                    <TableCell>{r.cidr ?? '—'}</TableCell>
                    <TableCell>
                      <Stack direction="row" spacing={0.5} flexWrap="wrap" useFlexGap>
                        {r.roles.length === 0
                          ? '—'
                          : r.roles.map(role => <Chip key={role} size="small" label={role} />)}
                      </Stack>
                    </TableCell>
                    <TableCell>{r.nodeAccess}</TableCell>
                    <TableCell>
                      {r.attachments.length === 0
                        ? 'no'
                        : r.attachments.map(a => (
                            <Box key={a}>
                              <Mono>{a}</Mono>
                            </Box>
                          ))}
                    </TableCell>
                    <TableCell sx={{ maxWidth: 320 }}>
                      {heldMessage(r.object) ? (
                        <TonePill tone="warning" label="In use, not removed" />
                      ) : (
                        <PhasePill view={r.view} />
                      )}
                      <RolloutNote
                        rollout={r.rollout}
                        message={
                          r.view.state === 'up' || heldMessage(r.object) ? undefined : r.message
                        }
                      />
                    </TableCell>
                    <TableCell>
                      <RowActions
                        name={r.name}
                        what="network"
                        disabled={!data.canEdit || !!heldMessage(r.object)}
                        onUse={r.workloadAccess ? () => actions.useNetwork(r.name) : undefined}
                        onTest={() => actions.newTest({ network: r.name })}
                        testDisabled={!data.canTest}
                        onEdit={() => actions.editNetwork(r.name)}
                        onDelete={() => actions.deleteNetwork(r.name)}
                      />
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </Box>
        )}
      </Panel>
    </Box>
  );
}

export function BridgesTab(props: { data: NetworkPageData; actions: NetworkActions }) {
  const { data, actions } = props;
  const rows = bridgeRows(data.bridges, data.networks, data.inventory, data.nodeInfos);
  return (
    <Box>
      <TabIntro
        action={
          <Stack direction="row" spacing={1}>
            {data.inventory.length > 0 && canAddMainBridge(rows) && (
              <Button
                variant="outlined"
                startIcon={<Icon icon="mdi:bridge" />}
                disabled={!data.canEdit}
                onClick={actions.addMainBridge}
              >
                Add the bridge on the main interface
              </Button>
            )}
            <Button
              variant="contained"
              startIcon={<Icon icon="mdi:plus" />}
              disabled={!data.canEdit}
              onClick={() => actions.newBridge()}
            >
              New bridge
            </Button>
          </Stack>
        }
      >
        A bridge is an Open vSwitch bridge on the nodes: what a virtual switch is on a virtualizer.
        It goes on every node or on the nodes you choose; its uplink is a NIC, a bond of NICs, or
        nothing. Bridges k4all did not make are listed as adopted and are not changed here.
      </TabIntro>
      <Panel dense>
        {rows.length === 0 ? (
          <Empty>No bridge yet. Start with New bridge, or pick a free NIC in the topology.</Empty>
        ) : (
          <Box sx={{ overflowX: 'auto' }}>
            <Table size="small" aria-label="Bridges">
              <TableHead>
                <TableRow>
                  <TableCell>Name</TableCell>
                  <TableCell>Uplink</TableCell>
                  <TableCell>MTU</TableCell>
                  <TableCell>Main address</TableCell>
                  <TableCell>Networks</TableCell>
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
                      <Typography variant="caption" color="text.secondary">
                        {isInstalledMainBridge(r.name, r.object)
                          ? 'Main bridge, made by the installation: it cannot be changed or removed in this version'
                          : r.main
                          ? "Main bridge, on the nodes' main interface"
                          : r.managed
                          ? r.description
                          : 'Found on the nodes; no NetworkBridge describes it'}
                      </Typography>
                    </TableCell>
                    <TableCell>
                      {r.uplinks.map(u => (
                        <Box key={u}>{u}</Box>
                      ))}
                      {r.where ? (
                        <Typography variant="caption" color="text.secondary">
                          only on {r.where}
                        </Typography>
                      ) : (
                        r.nodes.length > 0 &&
                        r.nodes.length < data.nodes.length && (
                          <Typography variant="caption" color="text.secondary">
                            on {r.nodes.join(', ')}
                          </Typography>
                        )
                      )}
                    </TableCell>
                    <TableCell>{r.mtu ?? '—'}</TableCell>
                    <TableCell>
                      {r.carriesNodeAddress.length === 0 ? (
                        'no'
                      ) : (
                        <Tooltip
                          title={`The node's main address is on this bridge on ${r.carriesNodeAddress.join(
                            ', '
                          )}.`}
                        >
                          <Chip
                            size="small"
                            color="primary"
                            icon={<Icon icon="mdi:shield-check-outline" />}
                            label={
                              r.carriesNodeAddress.length === data.nodes.length
                                ? 'carries it'
                                : `on ${r.carriesNodeAddress.length} of ${data.nodes.length}`
                            }
                          />
                        </Tooltip>
                      )}
                    </TableCell>
                    <TableCell>{r.networks.length === 0 ? '—' : r.networks.join(', ')}</TableCell>
                    <TableCell sx={{ maxWidth: 320 }}>
                      {r.managed ? (
                        <>
                          {r.deleting ? (
                            <TonePill
                              tone="warning"
                              label={
                                heldMessage(r.object!) ? 'In use, not removed' : 'Being removed'
                              }
                            />
                          ) : (
                            <PhasePill view={r.view} />
                          )}
                          <RolloutNote
                            rollout={r.rollout}
                            message={!r.deleting && r.view.state === 'up' ? undefined : r.message}
                          />
                        </>
                      ) : (
                        <PhasePill
                          view={r.view}
                          title="k4all did not make this bridge and does not change it. Networks can go on it."
                        />
                      )}
                    </TableCell>
                    <TableCell>
                      {r.managed ? (
                        <RowActions
                          name={r.name}
                          what="bridge"
                          disabled={!data.canEdit || r.deleting}
                          onTest={() => actions.newTest({ bridge: r.name })}
                          testDisabled={!data.canTest}
                          onEdit={
                            isInstalledMainBridge(r.name, r.object)
                              ? undefined
                              : () => actions.editBridge(r.name)
                          }
                          onDelete={() => actions.deleteBridge(r.name)}
                        />
                      ) : (
                        <RowActions
                          name={r.name}
                          what="bridge"
                          disabled
                          onTest={() => actions.newTest({ bridge: r.name })}
                          testDisabled={!data.canTest}
                        />
                      )}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </Box>
        )}
      </Panel>
    </Box>
  );
}

/** Every interface of every node, as the inventory has it. */
export function InterfacesTab(props: { data: NetworkPageData }) {
  const { data } = props;
  const [node, setNode] = React.useState('all');
  const [type, setType] = React.useState('all');
  const [onlyFree, setOnlyFree] = React.useState(false);
  const all = data.inventory.flatMap(inv => inv.interfaces.map(iface => ({ inv, iface })));
  const types = [...new Set(all.map(x => x.iface.type))].sort();
  const rows = all.filter(
    x =>
      (node === 'all' || x.inv.node === node) &&
      (type === 'all' || x.iface.type === type) &&
      (!onlyFree || isFreeNic(x.inv, x.iface))
  );
  return (
    <Box>
      <TabIntro>
        Every interface of every node as nmstate reports it, without the ones the CNI makes for
        pods.
        {data.fromNmstate &&
          ' Read here from NodeNetworkState: the installed k4all-operator does not write the inventory yet.'}
      </TabIntro>
      <Stack
        direction="row"
        spacing={2}
        alignItems="center"
        flexWrap="wrap"
        useFlexGap
        sx={{ mb: 2 }}
      >
        <FormControl size="small" sx={{ minWidth: 160 }}>
          <InputLabel id="k4all-if-node">Node</InputLabel>
          <Select
            labelId="k4all-if-node"
            label="Node"
            value={node}
            onChange={e => setNode(e.target.value)}
          >
            <MenuItem value="all">All nodes</MenuItem>
            {data.inventory.map(inv => (
              <MenuItem key={inv.node} value={inv.node}>
                {inv.node}
              </MenuItem>
            ))}
          </Select>
        </FormControl>
        <FormControl size="small" sx={{ minWidth: 160 }}>
          <InputLabel id="k4all-if-type">Type</InputLabel>
          <Select
            labelId="k4all-if-type"
            label="Type"
            value={type}
            onChange={e => setType(e.target.value)}
          >
            <MenuItem value="all">All types</MenuItem>
            {types.map(t => (
              <MenuItem key={t} value={t}>
                {INTERFACE_TYPE_LABEL[t] ?? t}
              </MenuItem>
            ))}
          </Select>
        </FormControl>
        <FormControlLabel
          control={<Checkbox size="small" checked={onlyFree} onChange={(_, v) => setOnlyFree(v)} />}
          label="Free NICs only"
        />
        <Typography variant="body2" color="text.secondary">
          {rows.length} of {all.length}
        </Typography>
      </Stack>
      <Panel dense>
        {rows.length === 0 ? (
          <Empty>No interface matches.</Empty>
        ) : (
          <Box sx={{ overflowX: 'auto' }}>
            <Table size="small" aria-label="Interfaces">
              <TableHead>
                <TableRow>
                  <TableCell>Node</TableCell>
                  <TableCell>Interface</TableCell>
                  <TableCell>Type</TableCell>
                  <TableCell>Link</TableCell>
                  <TableCell>MAC</TableCell>
                  <TableCell>MTU</TableCell>
                  <TableCell>Addresses</TableCell>
                  <TableCell>Port of</TableCell>
                  <TableCell>VLAN</TableCell>
                  <TableCell>Switch port (LLDP)</TableCell>
                  <TableCell>Used for</TableCell>
                </TableRow>
              </TableHead>
              <TableBody>
                {rows.map(({ inv, iface: i }) => {
                  const free = isFreeNic(inv, i);
                  return (
                    <TableRow key={`${inv.node}/${i.type}/${i.name}`} hover>
                      <TableCell>{inv.node}</TableCell>
                      <TableCell>
                        <Mono>{i.name}</Mono>
                      </TableCell>
                      <TableCell>{INTERFACE_TYPE_LABEL[i.type] ?? i.type}</TableCell>
                      <TableCell sx={{ whiteSpace: 'nowrap' }}>
                        <TonePill
                          tone={i.state === 'up' ? 'success' : 'neutral'}
                          label={i.state === 'up' ? speedText(i.speedMbps) || 'up' : 'down'}
                        />
                      </TableCell>
                      <TableCell sx={{ fontFamily: 'monospace', fontSize: '0.8rem' }}>
                        {i.mac ?? ''}
                      </TableCell>
                      <TableCell>{i.mtu ?? ''}</TableCell>
                      <TableCell>
                        {(i.addresses ?? []).join(', ')}
                        {i.dhcp ? ' (DHCP)' : ''}
                      </TableCell>
                      <TableCell>{i.controller ?? ''}</TableCell>
                      <TableCell>{i.vlan ?? ''}</TableCell>
                      <TableCell>
                        {neighborText(i.neighbor)}
                        {(i.neighbor?.vlans ?? []).length > 0 && (
                          <Typography variant="caption" color="text.secondary" component="div">
                            VLANs {i.neighbor!.vlans!.join(', ')}
                          </Typography>
                        )}
                      </TableCell>
                      <TableCell>
                        <Stack direction="row" spacing={0.5} flexWrap="wrap" useFlexGap>
                          {isMainInterface(inv, i) && (
                            <Chip size="small" color="primary" label="main interface" />
                          )}
                          {free && <Chip size="small" variant="outlined" label="free" />}
                          {i.network && <Chip size="small" label={`network ${i.network}`} />}
                          {i.bridge && i.type !== 'ovs-bridge' && (
                            <Chip size="small" variant="outlined" label={`bridge ${i.bridge}`} />
                          )}
                        </Stack>
                      </TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          </Box>
        )}
      </Panel>
    </Box>
  );
}
