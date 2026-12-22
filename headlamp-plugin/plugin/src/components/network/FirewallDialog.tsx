/*
 * Create or edit a FirewallRule: ports to open on the nodes, to whom, and
 * on which nodes. Presets fill the ports of common services. k4all only
 * opens ports; nothing here closes one.
 */

import {
  Alert,
  Box,
  Button,
  Chip,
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
  TextField,
  Typography,
} from '@mui/material';
import React from 'react';
import { useHistory } from 'react-router-dom';
import {
  describeFirewallChange,
  FIREWALL_PRESETS,
  FirewallForm,
  firewallFormOf,
  firewallSpecOf,
  newFirewallForm,
  SourceMode,
  validateFirewallForm,
  withSourceMode,
} from '../../model/networkFirewall';
import { FirewallRuleObject } from '../../model/networkTypes';
import { hasErrors } from '../../model/validation';
import { clusterURL } from '../common/nav';
import { FieldMessages, firstError } from '../settings/common';
import { ChangeRequest } from './NetworkReview';
import { NodeTargetPicker } from './NodePicker';
import { NetworkPageData } from './pageData';

export function FirewallDialog(props: {
  data: NetworkPageData;
  rule?: FirewallRuleObject;
  onClose: () => void;
  onReview: (request: ChangeRequest) => void;
}) {
  const { data, rule } = props;
  const editing = rule?.metadata.name;
  const history = useHistory();
  const [form, setForm] = React.useState<FirewallForm>(() =>
    rule ? firewallFormOf(rule, data.nodeInfos) : newFirewallForm()
  );
  const [touched, setTouched] = React.useState(false);
  const [preset, setPreset] = React.useState<string | null>(null);
  const issues = validateFirewallForm(form, {
    rules: data.firewallRules.map(r => r.metadata.name),
    networks: data.networks,
    editing,
    nodes: data.nodeInfos,
  });
  const show = (field: string) => (touched || editing ? firstError(issues, field) : undefined);
  const set = (patch: Partial<FirewallForm>) => setForm({ ...form, ...patch });
  const networks = data.networks.map(n => n.metadata.name).sort();

  const review = () => {
    setTouched(true);
    if (hasErrors(issues)) {
      return;
    }
    const spec = firewallSpecOf(form, rule?.spec, data.nodeInfos);
    props.onReview({
      resource: 'firewallrules',
      name: form.name,
      base: rule ?? null,
      spec,
      title: `${editing ? 'Change' : 'Create'} firewall rule ${form.name}`,
      items: describeFirewallChange(form.name, rule?.spec, spec, data.networks, data.nodeInfos),
      warnings: issues.filter(i => i.severity === 'warning'),
    });
  };

  return (
    <Dialog open onClose={props.onClose} maxWidth="sm" fullWidth>
      <DialogTitle>
        {editing ? `Edit firewall rule ${editing}` : 'Open ports on the nodes'}
      </DialogTitle>
      <DialogContent dividers>
        <Stack spacing={2.5}>
          <Typography variant="body2" color="text.secondary">
            k4all only opens ports here; it never closes one. A rule has an effect on nodes where
            firewalld runs.
          </Typography>
          {!editing && (
            <Stack direction="row" spacing={1} flexWrap="wrap" useFlexGap aria-label="Presets">
              {FIREWALL_PRESETS.map(p => (
                <Chip
                  key={p.id}
                  label={p.ports ? `${p.label} ${p.ports.replace(/\/tcp/g, '')}/tcp` : p.label}
                  color={preset === p.id ? 'primary' : 'default'}
                  variant={preset === p.id ? 'filled' : 'outlined'}
                  onClick={() => {
                    setPreset(p.id);
                    set({ ports: p.ports, name: form.name || p.name });
                  }}
                />
              ))}
            </Stack>
          )}
          <TextField
            label="Name"
            value={form.name}
            disabled={!!editing}
            onChange={e => set({ name: e.target.value })}
            onBlur={() => setTouched(true)}
            error={!!show('name')}
            helperText={show('name')}
            inputProps={{ spellCheck: false }}
          />
          <TextField
            label="Ports"
            value={form.ports}
            onChange={e => set({ ports: e.target.value })}
            error={!!show('ports')}
            helperText={
              show('ports') ??
              'Ports and ranges, separated by commas: 3300, 6800-7568, 53/udp. TCP unless you write /udp or /sctp.'
            }
            inputProps={{ spellCheck: false }}
          />
          <Box>
            <Typography sx={{ fontWeight: 600 }} id="k4all-firewall-source">
              Open to
            </Typography>
            <RadioGroup
              aria-labelledby="k4all-firewall-source"
              value={form.sourceMode}
              onChange={e => setForm(withSourceMode(form, e.target.value as SourceMode))}
            >
              <FormControlLabel value="anywhere" control={<Radio />} label="Anywhere" />
              <FormControlLabel
                value="network"
                control={<Radio />}
                disabled={networks.length === 0}
                label="A network (its subnet)"
              />
              <FormControlLabel value="addresses" control={<Radio />} label="Addresses (subnets)" />
            </RadioGroup>
            {form.sourceMode === 'network' && (
              <FormControl fullWidth error={!!show('network')} sx={{ mt: 1 }}>
                <InputLabel id="k4all-firewall-network">Network</InputLabel>
                <Select
                  labelId="k4all-firewall-network"
                  label="Network"
                  value={form.network}
                  onChange={e => set({ network: e.target.value })}
                >
                  {networks.map(n => {
                    const cidr = data.networks.find(x => x.metadata.name === n)?.spec?.cidr;
                    return (
                      <MenuItem key={n} value={n}>
                        {n}
                        {cidr ? ` (${cidr})` : ' (no CIDR)'}
                      </MenuItem>
                    );
                  })}
                </Select>
                <Typography
                  variant="caption"
                  color={show('network') ? 'error' : 'text.secondary'}
                  sx={{ mx: 1.75, mt: 0.5 }}
                >
                  {show('network') ?? 'The rule follows the CIDR of the network.'}
                </Typography>
              </FormControl>
            )}
            {form.sourceMode === 'addresses' && form.alsoNetwork && (
              <Alert severity="info" sx={{ mt: 1 }}>
                The rule also opens to the subnet of the network {form.alsoNetwork}, as its YAML
                says. Choosing another source drops it.
              </Alert>
            )}
            {form.sourceMode === 'addresses' && (
              <TextField
                fullWidth
                sx={{ mt: 1 }}
                label="Subnets"
                value={form.sources}
                onChange={e => set({ sources: e.target.value })}
                error={!!show('sources')}
                helperText={show('sources') ?? '192.168.7.0/24, 10.0.0.5/32. Separated by commas.'}
                inputProps={{ spellCheck: false }}
              />
            )}
            <Box sx={{ mt: 1 }}>
              <FieldMessages issues={issues} field="sources" withoutErrors />
            </Box>
          </Box>
          <NodeTargetPicker
            title="Nodes"
            target={form.where}
            nodes={data.nodeInfos}
            nodeKinds={data.nodeKinds}
            what="rule"
            chips
            issues={issues}
            showErrors={touched || !!editing}
            yaml={
              editing
                ? {
                    label: 'Open the rule in Headlamp',
                    onOpen: () =>
                      history.push(
                        clusterURL(
                          `/customresources/firewallrules.k4all.magesgate.com/-/${editing}`
                        )
                      ),
                  }
                : undefined
            }
            onChange={where => set({ where })}
          />
          <TextField
            label="Description"
            value={form.description}
            onChange={e => set({ description: e.target.value })}
            error={!!show('description')}
            helperText={show('description') ?? 'Optional.'}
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
