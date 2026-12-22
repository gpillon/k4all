/*
 * Run a NetworkTest: on a network that exists, or as a probe of a VLAN
 * before anything is configured (temporary interfaces only; nothing
 * stays). A test changes nothing on the nodes, so it is created at once,
 * without a review.
 */

import {
  Alert,
  Box,
  Button,
  Checkbox,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  FormControl,
  FormControlLabel,
  FormGroup,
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
import { createNetworkObject } from '../../api/networkApi';
import { classifyError } from '../../model/errors';
import { bridgeRows } from '../../model/network';
import {
  fitTestForm,
  newTestForm,
  TestForm,
  testNamePrefix,
  testNodesOf,
  testSpecOf,
  validateTestForm,
} from '../../model/networkTests';
import { NETWORK_API_VERSION, NetworkTestObject } from '../../model/networkTypes';
import { hasErrors } from '../../model/validation';
import { FieldMessages, firstError } from '../settings/common';
import { NetworkPageData } from './pageData';

export function TestDialog(props: {
  data: NetworkPageData;
  network?: string;
  bridge?: string;
  /** A probe on a NIC or bond that is in no bridge. */
  iface?: string;
  onClose: () => void;
  /** The test was created: its name. */
  onCreated: (name: string) => void;
}) {
  const { data } = props;
  const bridges = React.useMemo(
    () => bridgeRows(data.bridges, data.networks, data.inventory).map(b => b.name),
    [data.bridges, data.networks, data.inventory]
  );
  const networkNames = data.networks.map(n => n.metadata.name).sort();
  const [form, setFormState] = React.useState<TestForm>(() => {
    const net = data.networks.find(n => n.metadata.name === props.network);
    if (net) {
      return newTestForm(net);
    }
    if (props.iface) {
      return {
        ...newTestForm(undefined, bridges[0] ?? ''),
        probeOn: 'interface',
        interface: props.iface,
      };
    }
    if (props.bridge || networkNames.length === 0) {
      return newTestForm(undefined, props.bridge ?? bridges[0] ?? '');
    }
    return { ...newTestForm(undefined, bridges[0] ?? ''), mode: 'network' };
  });
  // Every change keeps the ticked nodes and the addresses to the nodes the test can run on.
  const setForm = (next: TestForm) => setFormState(fitTestForm(next, data));
  const testable = testNodesOf(form, data);
  const [touched, setTouched] = React.useState(false);
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);
  const issues = validateTestForm(form, {
    networks: networkNames,
    bridges,
    inventory: data.inventory,
  });
  const show = (field: string) => (touched ? firstError(issues, field) : undefined);
  const set = (patch: Partial<TestForm>) => setForm({ ...form, ...patch });

  const pickNetwork = (name: string) => {
    const net = data.networks.find(n => n.metadata.name === name);
    set({
      network: name,
      targets: net?.spec?.gateway ?? '',
      mtu: net?.spec?.mtu ? String(net.spec.mtu) : '',
    });
  };
  const toggleNode = (node: string) =>
    set({
      nodes: form.nodes.includes(node) ? form.nodes.filter(n => n !== node) : [...form.nodes, node],
    });

  const run = async () => {
    setTouched(true);
    if (hasErrors(issues)) {
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const created = await createNetworkObject<NetworkTestObject>(
        'networktests',
        {
          apiVersion: NETWORK_API_VERSION,
          kind: 'NetworkTest',
          metadata: { generateName: testNamePrefix(form) },
          spec: testSpecOf(form),
        },
        false
      );
      props.onCreated(created?.metadata?.name ?? '');
    } catch (err) {
      const c = classifyError(err);
      setError(`${c.hint} ${c.message}`);
      setBusy(false);
    }
  };

  return (
    <Dialog open onClose={busy ? undefined : props.onClose} maxWidth="sm" fullWidth>
      <DialogTitle>Test that the nodes talk</DialogTitle>
      <DialogContent dividers>
        <Stack spacing={2.5}>
          <Typography variant="body2" color="text.secondary">
            Every node pings every other node, and the extra targets, on the network. It takes a few
            seconds and leaves nothing on the nodes.
          </Typography>
          <RadioGroup
            value={form.mode}
            onChange={e => set({ mode: e.target.value as TestForm['mode'] })}
            aria-label="What to test"
          >
            <FormControlLabel
              value="network"
              control={<Radio />}
              disabled={networkNames.length === 0}
              label="A network that exists"
            />
            <FormControlLabel
              value="probe"
              control={<Radio />}
              label="A VLAN that is not configured yet (probe)"
            />
          </RadioGroup>

          {form.mode === 'network' ? (
            <FormControl error={!!show('network')}>
              <InputLabel id="k4all-test-network">Network</InputLabel>
              <Select
                labelId="k4all-test-network"
                label="Network"
                value={form.network}
                onChange={e => pickNetwork(e.target.value)}
              >
                {networkNames.map(n => (
                  <MenuItem key={n} value={n}>
                    {n}
                  </MenuItem>
                ))}
              </Select>
              <Typography
                variant="caption"
                color={show('network') ? 'error' : 'text.secondary'}
                sx={{ mx: 1.75, mt: 0.5 }}
              >
                {show('network') ??
                  'Nodes with an address on it ping from that address; the others get a temporary port.'}
              </Typography>
            </FormControl>
          ) : (
            <Stack spacing={2}>
              <RadioGroup
                row
                value={form.probeOn}
                onChange={e => set({ probeOn: e.target.value as TestForm['probeOn'] })}
                aria-label="Where the probe goes"
              >
                <FormControlLabel value="bridge" control={<Radio />} label="On a bridge" />
                <FormControlLabel
                  value="interface"
                  control={<Radio />}
                  label="On a NIC or bond that is in no bridge"
                />
              </RadioGroup>
              <Stack direction="row" spacing={2}>
                {form.probeOn === 'bridge' ? (
                  <FormControl sx={{ flex: 2 }} error={!!show('bridge')}>
                    <InputLabel id="k4all-test-bridge">Bridge</InputLabel>
                    <Select
                      labelId="k4all-test-bridge"
                      label="Bridge"
                      value={form.bridge}
                      onChange={e => set({ bridge: e.target.value })}
                    >
                      {bridges.map(b => (
                        <MenuItem key={b} value={b}>
                          {b}
                        </MenuItem>
                      ))}
                    </Select>
                    {show('bridge') && (
                      <Typography variant="caption" color="error" sx={{ mx: 1.75, mt: 0.5 }}>
                        {show('bridge')}
                      </Typography>
                    )}
                  </FormControl>
                ) : (
                  <TextField
                    label="Interface"
                    placeholder="eno4"
                    value={form.interface}
                    onChange={e => set({ interface: e.target.value })}
                    error={!!show('interface')}
                    helperText={show('interface') ?? 'The same name on every node tested.'}
                    inputProps={{ spellCheck: false }}
                    sx={{ flex: 2 }}
                  />
                )}
                <TextField
                  label="VLAN"
                  value={form.vlan}
                  onChange={e => set({ vlan: e.target.value })}
                  error={!!show('vlan')}
                  helperText={
                    show('vlan') ?? (form.probeOn === 'bridge' ? 'Empty: untagged.' : '1 to 4094.')
                  }
                  inputProps={{ inputMode: 'numeric' }}
                  sx={{ flex: 1 }}
                />
              </Stack>
              <Box>
                <Typography variant="body2" sx={{ fontWeight: 600 }}>
                  Temporary addresses (optional)
                </Typography>
                <Typography variant="body2" color="text.secondary" sx={{ mb: 1 }}>
                  Without them the nodes use link-local addresses, which is enough to see that the
                  VLAN passes. Targets answer only to an address in their subnet.
                </Typography>
                <Stack spacing={1}>
                  {(form.nodes.length > 0 ? form.nodes : testable).map(node => (
                    <TextField
                      key={node}
                      size="small"
                      label={node}
                      placeholder="address/prefix"
                      value={form.addresses[node] ?? ''}
                      onChange={e =>
                        set({ addresses: { ...form.addresses, [node]: e.target.value } })
                      }
                      error={!!show(`address:${node}`)}
                      helperText={show(`address:${node}`)}
                      inputProps={{
                        spellCheck: false,
                        'aria-label': `Temporary address of ${node}`,
                      }}
                    />
                  ))}
                </Stack>
              </Box>
            </Stack>
          )}

          {testable.length > 1 && (
            <Box>
              <Typography variant="body2" sx={{ fontWeight: 600 }}>
                Nodes
              </Typography>
              <Typography variant="body2" color="text.secondary">
                None ticked: every node the network or the bridge is on.
              </Typography>
              <FormGroup row>
                {testable.map(node => (
                  <FormControlLabel
                    key={node}
                    control={
                      <Checkbox
                        size="small"
                        checked={form.nodes.includes(node)}
                        onChange={() => toggleNode(node)}
                      />
                    }
                    label={node}
                  />
                ))}
              </FormGroup>
            </Box>
          )}

          <TextField
            label="Extra targets"
            value={form.targets}
            onChange={e => set({ targets: e.target.value })}
            error={!!show('targets')}
            helperText={
              show('targets') ??
              'Addresses every node pings too: the gateway, a NAS, a switch. Separated by commas.'
            }
            inputProps={{ spellCheck: false }}
          />
          <FieldMessages issues={issues} field="targets" withoutErrors />
          <TextField
            label="MTU check"
            value={form.mtu}
            onChange={e => set({ mtu: e.target.value })}
            error={!!show('mtu')}
            helperText={
              show('mtu') ??
              'Also checks that packets of this size pass whole (9000 for jumbo frames). Empty: no check.'
            }
            inputProps={{ inputMode: 'numeric' }}
            sx={{ maxWidth: 420 }}
          />
          {error && <Alert severity="error">{error}</Alert>}
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={props.onClose} disabled={busy}>
          Cancel
        </Button>
        <Button
          variant="contained"
          onClick={run}
          disabled={busy || (touched && hasErrors(issues))}
          startIcon={busy ? <CircularProgress size={16} color="inherit" /> : undefined}
        >
          Run test
        </Button>
      </DialogActions>
    </Dialog>
  );
}
