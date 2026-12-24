/*
 * Create or edit a NetworkBridge, in three steps on one page:
 *
 *   Where    All nodes, Chosen nodes, or By label
 *   Uplink   free NICs (the recommended way: it leaves the nodes' main
 *            interface alone), the node's main interface (for nodes with
 *            one NIC; the node keeps its address, which moves onto the
 *            bridge), or none
 *   Map      one row per node: its NICs as ports, the picked ones wired
 *            into the bond and the bridge; the same NICs on every node, or
 *            different per node
 *
 * The form, its spec, the rows of the map and the checks are the model's
 * (bridgeForm.ts, bridgeMap.ts, nodeSelection.ts); this file only draws
 * them and passes clicks back.
 */

import { Icon } from '@iconify/react';
import {
  Alert,
  Box,
  Button,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  Divider,
  FormControl,
  FormControlLabel,
  InputLabel,
  MenuItem,
  Radio,
  RadioGroup,
  Select,
  Stack,
  TextField,
  Typography,
} from '@mui/material';
import React from 'react';
import { useHistory } from 'react-router-dom';
import {
  anyFreeNic,
  bondModesOf,
  BridgeForm,
  bridgeFormOf,
  bridgeSpecOf,
  copyNicsToAll,
  mainBridgeForm,
  newBridgeForm,
  setNoUplink,
  setPerNode,
  toggleChosenNode,
  toggleNic,
  UplinkMode,
  validateBridgeForm,
} from '../../model/bridgeForm';
import { bridgeMapRows } from '../../model/bridgeMap';
import { BOND_MODE_HELP } from '../../model/network';
import { describeBridgeChange } from '../../model/networkChanges';
import { BRIDGE_NAME_MAX } from '../../model/networkFields';
import { bridgeNodePlan, bridgeRisk, RISK_LINE } from '../../model/networkRisk';
import { BOND_MODES, NetworkBridgeObject } from '../../model/networkTypes';
import { vipNotices, vipRefusal } from '../../model/networkVip';
import { hasErrors } from '../../model/validation';
import { clusterURL } from '../common/nav';
import { FieldMessages, firstError } from '../settings/common';
import { BridgeMap } from './BridgeMap';
import { ChangeRequest } from './NetworkReview';
import { NodeTargetPicker } from './NodePicker';
import { NetworkPageData } from './pageData';

const UPLINK_CHOICES: { mode: UplinkMode; label: string; help: string }[] = [
  {
    mode: 'interfaces',
    label: 'Choose NICs',
    help: "Recommended. A bridge on free NICs does not touch the nodes' main interface. Two or more NICs make a bond.",
  },
  {
    mode: 'defaultRoute',
    label: "The node's main interface",
    help: 'For nodes with a single NIC. The node keeps its address; it moves onto the bridge.',
  },
  {
    mode: 'none',
    label: 'No uplink (internal)',
    help: 'A network inside each node: VMs and pods of one node talk to each other, nothing leaves the node.',
  },
];

function Step(props: { n: number; title: string; children: React.ReactNode }) {
  return (
    <Stack direction="row" spacing={1.5} alignItems="flex-start">
      <Box
        aria-hidden
        sx={theme => ({
          flexShrink: 0,
          width: 24,
          height: 24,
          mt: 0.25,
          borderRadius: '50%',
          display: 'grid',
          placeItems: 'center',
          fontSize: '0.78rem',
          fontWeight: 700,
          color: theme.palette.primary.contrastText,
          backgroundColor: theme.palette.primary.main,
        })}
      >
        {props.n}
      </Box>
      <Box sx={{ flex: 1, minWidth: 0 }}>
        <Typography sx={{ fontWeight: 600, mb: 0.5 }}>{props.title}</Typography>
        {props.children}
      </Box>
    </Stack>
  );
}

export function BridgeDialog(props: {
  data: NetworkPageData;
  /** Editing: the bridge. */
  bridge?: NetworkBridgeObject;
  /** Creating from a free NIC of the topology. */
  nic?: string;
  /** Adding the main bridge: its name and its uplink are fixed. */
  main?: boolean;
  onClose: () => void;
  onReview: (request: ChangeRequest) => void;
}) {
  const { data, bridge } = props;
  const history = useHistory();
  const nodes = data.nodeInfos;
  const [form, setForm] = React.useState<BridgeForm>(() =>
    bridge
      ? bridgeFormOf(bridge, nodes)
      : props.main
      ? mainBridgeForm(data.inventory)
      : newBridgeForm(data.inventory, props.nic)
  );
  const [touched, setTouched] = React.useState(false);
  const editing = bridge?.metadata.name;
  const ctx = { inventory: data.inventory, nodes, editing };
  const spec = bridgeSpecOf(form, bridge?.spec, nodes);
  const risk = bridgeRisk(bridge ?? null, spec, data.inventory, nodes);
  const ha = data.cc?.spec?.cluster?.ha;
  const refused = vipRefusal(risk, ha, data.nodeKinds);
  const issues = [
    ...validateBridgeForm(form, { ...ctx, existing: data.bridges.map(b => b.metadata.name) }),
    ...(refused ? [refused.issue] : []),
  ];
  const rows = bridgeMapRows(form, {
    ...ctx,
    nodeKinds: data.nodeKinds,
    bridge,
    more: refused?.rows,
  });
  const show = (field: string) => (touched || editing ? firstError(issues, field) : undefined);
  const maxNics = Math.max(0, ...rows.filter(r => r.included).map(r => r.picked.length));
  const free = anyFreeNic(data.inventory);
  const mixedModes = !form.bondModeSet && bondModesOf(bridge?.spec).length > 1;

  const review = () => {
    setTouched(true);
    if (hasErrors(issues)) {
      return;
    }
    const plan = bridgeNodePlan(bridge ?? null, spec, {
      nodes,
      networks: data.networks,
      name: form.name,
    });
    props.onReview({
      resource: 'networkbridges',
      name: form.name,
      base: bridge ?? null,
      spec,
      title: `${editing ? 'Change' : 'Create'} bridge ${form.name}`,
      items: describeBridgeChange(form.name, bridge?.spec, spec, risk, { nodes, plan }),
      risk,
      cilium: !data.cilium ? undefined : data.cilium.managed === false ? 'unmanaged' : 'managed',
      vip: vipNotices(risk, ha, data.nodeKinds),
      warnings: issues.filter(i => i.severity === 'warning'),
      nodes: plan,
    });
  };

  return (
    <Dialog open onClose={props.onClose} maxWidth="lg" fullWidth>
      <DialogTitle>
        {editing
          ? `Edit bridge ${editing}`
          : props.main
          ? 'Add the bridge on the main interface'
          : 'New bridge'}
      </DialogTitle>
      <DialogContent dividers>
        <Stack spacing={2.5}>
          <Typography variant="body2" color="text.secondary">
            A bridge is a virtual switch on the nodes (Open vSwitch), like a vSwitch or a Linux
            bridge on a virtualizer. Its uplink connects it to the physical network; networks, with
            or without a VLAN, go on it afterwards.
          </Typography>
          <Stack direction={{ xs: 'column', md: 'row' }} spacing={2}>
            <TextField
              label="Name"
              value={form.name}
              disabled={!!editing || props.main}
              onChange={e => setForm({ ...form, name: e.target.value })}
              onBlur={() => setTouched(true)}
              error={!!show('name')}
              helperText={
                show('name') ??
                `Also the interface name on the nodes: at most ${BRIDGE_NAME_MAX} characters.`
              }
              inputProps={{ maxLength: 32, spellCheck: false }}
              sx={{ flex: 1 }}
            />
            <TextField
              label="Description"
              value={form.description}
              onChange={e => setForm({ ...form, description: e.target.value })}
              error={!!show('description')}
              helperText={show('description') ?? 'What it is for, in a few words. Optional.'}
              sx={{ flex: 2 }}
            />
          </Stack>
          <FieldMessages issues={issues} field="name" withoutErrors />

          <Divider />

          <Step n={1} title="Where">
            <NodeTargetPicker
              title="Which nodes get the bridge"
              target={form.where}
              nodes={nodes}
              nodeKinds={data.nodeKinds}
              what="bridge"
              issues={issues}
              showErrors={touched || !!editing}
              yaml={
                editing
                  ? {
                      label: 'Open the bridge in Headlamp',
                      onOpen: () =>
                        history.push(
                          clusterURL(
                            `/customresources/networkbridges.k4all.magesgate.com/-/${editing}`
                          )
                        ),
                    }
                  : undefined
              }
              onChange={where => setForm({ ...form, where })}
            />
          </Step>

          <Step n={2} title="Uplink">
            <RadioGroup
              aria-label="Uplink"
              value={form.uplinkMode}
              onChange={e => setForm({ ...form, uplinkMode: e.target.value as UplinkMode })}
            >
              {UPLINK_CHOICES.filter(c => !props.main || c.mode === 'defaultRoute').map(c => (
                <FormControlLabel
                  key={c.mode}
                  value={c.mode}
                  control={<Radio />}
                  sx={{ alignItems: 'flex-start', py: 0.25 }}
                  label={
                    <Box sx={{ pt: 1 }}>
                      <Typography>{c.label}</Typography>
                      <Typography variant="body2" color="text.secondary">
                        {c.help}
                        {c.mode === 'interfaces' && !free && data.inventory.length > 0
                          ? ' No node has a free NIC now.'
                          : ''}
                      </Typography>
                    </Box>
                  }
                />
              ))}
            </RadioGroup>
            {form.uplinkMode === 'defaultRoute' && (
              <Alert severity="warning" icon={<Icon icon="mdi:shield-alert-outline" />}>
                {RISK_LINE} It is made with "confirm or it is undone": if the change cuts you off,
                k4all-operator puts the node back as it was.
              </Alert>
            )}
            <FieldMessages issues={issues} field="uplink" />
          </Step>

          <Step n={3} title="On each node">
            <Stack spacing={1.5}>
              {data.inventory.length === 0 && (
                <Alert severity="info">The nodes have not reported their NICs yet.</Alert>
              )}
              {rows.length > 0 && (
                <BridgeMap
                  rows={rows}
                  bridge={form.name || 'new bridge'}
                  picking={form.uplinkMode === 'interfaces'}
                  perNode={form.perNode}
                  onPerNode={perNode => setForm(setPerNode(form, perNode, ctx))}
                  onToggleNic={(node, nic) => setForm(toggleNic(form, node, nic))}
                  onToggleNode={node => setForm(toggleChosenNode(form, node))}
                  onCopy={node => setForm(copyNicsToAll(form, node, nodes))}
                  onNoUplink={(node, noUplink) => setForm(setNoUplink(form, node, noUplink))}
                />
              )}
              {form.uplinkMode === 'interfaces' && touched && (
                <FieldMessages issues={issues} field="interfaces" />
              )}
              {form.uplinkMode === 'interfaces' && risk.risky && (
                <Alert severity="warning" icon={<Icon icon="mdi:shield-alert-outline" />}>
                  {risk.line} {risk.detail}
                </Alert>
              )}
              {form.uplinkMode === 'interfaces' && maxNics >= 2 && (
                <Box>
                  <FormControl size="small" sx={{ minWidth: 260 }}>
                    <InputLabel id="k4all-bond-mode">Bond mode</InputLabel>
                    <Select
                      labelId="k4all-bond-mode"
                      label="Bond mode"
                      value={form.bondMode}
                      onChange={e =>
                        setForm({ ...form, bondMode: e.target.value, bondModeSet: true })
                      }
                    >
                      {BOND_MODES.map(mode => (
                        <MenuItem key={mode} value={mode}>
                          {BOND_MODE_HELP[mode].label}
                        </MenuItem>
                      ))}
                    </Select>
                  </FormControl>
                  <Typography variant="body2" color="text.secondary" sx={{ mt: 0.75 }}>
                    {mixedModes
                      ? `The bonds of this bridge use different modes (${bondModesOf(
                          bridge?.spec
                        ).join(', ')}). They stay so unless you choose one here for all.`
                      : BOND_MODE_HELP[form.bondMode]?.help}
                  </Typography>
                </Box>
              )}
            </Stack>
          </Step>

          <Divider />

          <TextField
            label="MTU"
            value={form.mtu}
            onChange={e => setForm({ ...form, mtu: e.target.value })}
            error={!!show('mtu')}
            helperText={
              show('mtu') ??
              "Leave empty to keep the uplink's. 9000 for jumbo frames, if the switches pass them."
            }
            inputProps={{ inputMode: 'numeric' }}
            sx={{ maxWidth: 420 }}
          />
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={props.onClose}>Cancel</Button>
        <Button variant="contained" onClick={review} disabled={touched && hasErrors(issues)}>
          Review
        </Button>
      </DialogActions>
    </Dialog>
  );
}
