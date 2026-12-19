/*
 * Create or edit a NetworkBridge. The uplink comes first: free NICs (the
 * recommended way: it leaves the nodes' main interface alone), the node's
 * main interface (for nodes with one NIC; the node keeps its address, which
 * moves onto the bridge), or none. NICs are picked in a table of NIC names
 * by node, for every node at once or node by node.
 */

import { Icon } from '@iconify/react';
import {
  Alert,
  Box,
  Button,
  Checkbox,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  FormControl,
  FormControlLabel,
  InputLabel,
  MenuItem,
  Radio,
  RadioGroup,
  Select,
  Stack,
  Switch,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableRow,
  TextField,
  Typography,
} from '@mui/material';
import React from 'react';
import { NodeInventory } from '../../model/network';
import {
  anyFreeNic,
  BOND_MODE_HELP,
  BRIDGE_NAME_MAX,
  BridgeForm,
  bridgeFormOf,
  bridgeRisk,
  bridgeSpecOf,
  describeBridgeChange,
  formNicsOn,
  newBridgeForm,
  NicChoice,
  nicChoices,
  RISK_LINE,
  UplinkMode,
  validateBridgeForm,
} from '../../model/networkForms';
import { BOND_MODES, NetworkBridgeObject } from '../../model/networkTypes';
import { hasErrors } from '../../model/validation';
import { ChangeRequest } from './NetworkReview';
import { NetworkPageData } from './pageData';
import { fieldError, FieldNotes } from './parts';

function cellText(c: NicChoice | undefined): { text: string; sub: string } {
  if (!c) {
    return { text: '—', sub: '' };
  }
  const link = c.up ? c.speed || 'link up' : 'no link';
  const text = c.usedBy ? c.usedBy : c.management ? 'main interface' : c.free ? 'free' : 'in use';
  return { text: `${text} · ${link}`, sub: c.neighbor };
}

/** NIC names by node: one tick per name for every node, or one per node. */
export function NicPicker(props: {
  inventory: NodeInventory[];
  form: BridgeForm;
  editing?: string;
  onChange: (form: BridgeForm) => void;
}) {
  const { inventory, form } = props;
  const byNode = React.useMemo(
    () => new Map(inventory.map(inv => [inv.node, nicChoices(inv, props.editing)])),
    [inventory, props.editing]
  );
  const names = [...new Set([...byNode.values()].flatMap(list => list.map(c => c.name)))].sort(
    (a, b) => a.localeCompare(b, undefined, { numeric: true })
  );
  const choice = (node: string, name: string) => byNode.get(node)?.find(c => c.name === name);
  const pickable = (c: NicChoice | undefined) => !!c && !c.usedBy;

  const toggleAll = (name: string) =>
    props.onChange({
      ...form,
      interfaces: form.interfaces.includes(name)
        ? form.interfaces.filter(n => n !== name)
        : [...form.interfaces, name],
    });
  const toggleNode = (node: string, name: string) => {
    const current = formNicsOn(form, node);
    const next = current.includes(name) ? current.filter(n => n !== name) : [...current, name];
    props.onChange({ ...form, nodeInterfaces: { ...form.nodeInterfaces, [node]: next } });
  };
  const setPerNode = (perNode: boolean) =>
    props.onChange({
      ...form,
      perNode,
      // Each node starts from the common choice, where it has those NICs.
      nodeInterfaces: perNode
        ? Object.fromEntries(
            inventory.map(inv => [
              inv.node,
              form.nodeInterfaces[inv.node]?.length
                ? form.nodeInterfaces[inv.node]
                : form.interfaces.filter(n => pickable(choice(inv.node, n))),
            ])
          )
        : form.nodeInterfaces,
    });

  if (names.length === 0) {
    return <Alert severity="info">The nodes have not reported their NICs yet.</Alert>;
  }
  return (
    <Box>
      {inventory.length > 1 && (
        <FormControlLabel
          control={
            <Switch size="small" checked={form.perNode} onChange={(_, v) => setPerNode(v)} />
          }
          label={<Typography variant="body2">Different NICs per node</Typography>}
        />
      )}
      <Box sx={{ overflowX: 'auto' }}>
        <Table size="small" aria-label="NICs of the nodes">
          <TableHead>
            <TableRow>
              <TableCell>NIC</TableCell>
              {inventory.map(inv => (
                <TableCell key={inv.node}>{inv.node}</TableCell>
              ))}
            </TableRow>
          </TableHead>
          <TableBody>
            {names.map(name => {
              const anyPickable = inventory.some(inv => pickable(choice(inv.node, name)));
              return (
                <TableRow key={name}>
                  <TableCell sx={{ whiteSpace: 'nowrap' }}>
                    {form.perNode ? (
                      <Box component="span" sx={{ fontFamily: 'monospace' }}>
                        {name}
                      </Box>
                    ) : (
                      <FormControlLabel
                        sx={{ mr: 0 }}
                        control={
                          <Checkbox
                            size="small"
                            checked={form.interfaces.includes(name)}
                            disabled={!anyPickable && !form.interfaces.includes(name)}
                            onChange={() => toggleAll(name)}
                          />
                        }
                        label={
                          <Box component="span" sx={{ fontFamily: 'monospace' }}>
                            {name}
                          </Box>
                        }
                      />
                    )}
                  </TableCell>
                  {inventory.map(inv => {
                    const c = choice(inv.node, name);
                    const { text, sub } = cellText(c);
                    const picked = formNicsOn(form, inv.node).includes(name);
                    return (
                      <TableCell key={inv.node} sx={{ opacity: pickable(c) ? 1 : 0.6 }}>
                        <Stack direction="row" alignItems="center" spacing={0.5}>
                          {form.perNode && (
                            <Checkbox
                              size="small"
                              checked={picked}
                              disabled={!pickable(c) && !picked}
                              onChange={() => toggleNode(inv.node, name)}
                              inputProps={{ 'aria-label': `${name} on ${inv.node}` }}
                            />
                          )}
                          <Box>
                            <Typography variant="body2" sx={{ whiteSpace: 'nowrap' }}>
                              {text}
                            </Typography>
                            {sub && (
                              <Typography
                                variant="caption"
                                color="text.secondary"
                                sx={{ whiteSpace: 'nowrap' }}
                              >
                                {sub}
                              </Typography>
                            )}
                          </Box>
                        </Stack>
                      </TableCell>
                    );
                  })}
                </TableRow>
              );
            })}
          </TableBody>
        </Table>
      </Box>
    </Box>
  );
}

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

export function BridgeDialog(props: {
  data: NetworkPageData;
  /** Editing: the bridge. */
  bridge?: NetworkBridgeObject;
  /** Creating from a free NIC of the topology. */
  nic?: string;
  onClose: () => void;
  onReview: (request: ChangeRequest) => void;
}) {
  const { data, bridge } = props;
  const [form, setForm] = React.useState<BridgeForm>(() =>
    bridge ? bridgeFormOf(bridge) : newBridgeForm(data.inventory, props.nic)
  );
  const [touched, setTouched] = React.useState(false);
  const editing = bridge?.metadata.name;
  const issues = validateBridgeForm(form, {
    inventory: data.inventory,
    existing: data.bridges.map(b => b.metadata.name),
    editing,
  });
  const spec = bridgeSpecOf(form, bridge?.spec);
  const risk = bridgeRisk(bridge ?? null, spec, data.inventory);
  const show = (field: string) => (touched || editing ? fieldError(issues, field) : undefined);
  const maxNics = Math.max(
    form.interfaces.length,
    ...data.inventory.map(inv => formNicsOn(form, inv.node).length)
  );
  const free = anyFreeNic(data.inventory);

  const review = () => {
    setTouched(true);
    if (hasErrors(issues)) {
      return;
    }
    props.onReview({
      resource: 'networkbridges',
      name: form.name,
      base: bridge ?? null,
      spec,
      title: `${editing ? 'Change' : 'Create'} bridge ${form.name}`,
      items: describeBridgeChange(form.name, bridge?.spec, spec, risk),
      risk,
      cilium: data.cni === 'cilium',
      warnings: issues.filter(i => i.severity === 'warning'),
    });
  };

  return (
    <Dialog open onClose={props.onClose} maxWidth="md" fullWidth>
      <DialogTitle>{editing ? `Edit bridge ${editing}` : 'New bridge'}</DialogTitle>
      <DialogContent dividers>
        <Stack spacing={2.5}>
          <Typography variant="body2" color="text.secondary">
            A bridge is a virtual switch on every node (Open vSwitch). Its uplink connects it to the
            physical network; networks, with or without a VLAN, go on it afterwards.
          </Typography>
          <Stack direction={{ xs: 'column', md: 'row' }} spacing={2}>
            <TextField
              label="Name"
              value={form.name}
              disabled={!!editing}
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
          <FieldNotes issues={issues} field="name" />

          <Box>
            <Typography sx={{ fontWeight: 600, mb: 0.5 }} id="k4all-bridge-uplink">
              Uplink
            </Typography>
            <RadioGroup
              aria-labelledby="k4all-bridge-uplink"
              value={form.uplinkMode}
              onChange={e => setForm({ ...form, uplinkMode: e.target.value as UplinkMode })}
            >
              {UPLINK_CHOICES.map(c => (
                <FormControlLabel
                  key={c.mode}
                  value={c.mode}
                  control={<Radio />}
                  sx={{ alignItems: 'flex-start', py: 0.5 }}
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
          </Box>

          {form.uplinkMode === 'defaultRoute' && (
            <Alert severity="warning" icon={<Icon icon="mdi:shield-alert-outline" />}>
              {RISK_LINE} It is made with "confirm or it is undone": if the change cuts you off,
              k4all-operator puts the node back as it was.
            </Alert>
          )}

          {form.uplinkMode === 'interfaces' && (
            <Stack spacing={1.5}>
              <NicPicker
                inventory={data.inventory}
                form={form}
                editing={editing}
                onChange={setForm}
              />
              {touched && <FieldNotes issues={issues} field="interfaces" all />}
              {risk.risky && (
                <Alert severity="warning" icon={<Icon icon="mdi:shield-alert-outline" />}>
                  {RISK_LINE} {risk.detail}
                </Alert>
              )}
              {maxNics >= 2 && (
                <Box>
                  <FormControl size="small" sx={{ minWidth: 260 }}>
                    <InputLabel id="k4all-bond-mode">Bond mode</InputLabel>
                    <Select
                      labelId="k4all-bond-mode"
                      label="Bond mode"
                      value={form.bondMode}
                      onChange={e => setForm({ ...form, bondMode: e.target.value })}
                    >
                      {BOND_MODES.map(mode => (
                        <MenuItem key={mode} value={mode}>
                          {BOND_MODE_HELP[mode].label}
                        </MenuItem>
                      ))}
                    </Select>
                  </FormControl>
                  <Typography variant="body2" color="text.secondary" sx={{ mt: 0.75 }}>
                    {BOND_MODE_HELP[form.bondMode]?.help}
                  </Typography>
                </Box>
              )}
            </Stack>
          )}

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
          {bridge?.spec?.nodeSelector && Object.keys(bridge.spec.nodeSelector).length > 0 && (
            <Typography variant="body2" color="text.secondary">
              This bridge is only on nodes with{' '}
              {Object.entries(bridge.spec.nodeSelector)
                .map(([k, v]) => (v ? `${k}=${v}` : k))
                .join(', ')}
              . The node selector is kept as it is.
            </Typography>
          )}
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
