/*
 * Create or edit a ClusterNetwork. A new network starts from what it is
 * for (workload network, storage, replication, live migration, custom),
 * which sets its roles and who gets access; every field can still be
 * changed. Static node addresses are typed per node, for the nodes the
 * bridge is on, or filled in from a start address.
 */

import { Icon } from '@iconify/react';
import { Router } from '@kinvolk/headlamp-plugin/lib';
import {
  Alert,
  Autocomplete,
  Box,
  Button,
  Card,
  CardActionArea,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  FormControl,
  FormControlLabel,
  Grid,
  InputLabel,
  MenuItem,
  Radio,
  RadioGroup,
  Select,
  Stack,
  Switch,
  TextField,
  Typography,
} from '@mui/material';
import React from 'react';
import { useHistory } from 'react-router-dom';
import {
  autoFillAddresses,
  NETWORK_PRESETS,
  NetworkForm,
  networkFormOf,
  NetworkPreset,
  networkSpecOf,
  NodeAccessMode,
  podSnippet,
  presetForm,
  validateNetworkForm,
  vmSnippet,
} from '../../model/clusterNetworkForm';
import { attachmentNames, bridgeRows, nodesOfBridge } from '../../model/network';
import { describeNetworkChange } from '../../model/networkChanges';
import { networkRisk } from '../../model/networkRisk';
import { ClusterNetworkObject, KNOWN_ROLES } from '../../model/networkTypes';
import { natural } from '../../model/nodeSelection';
import { hasErrors } from '../../model/validation';
import { FieldMessages, firstError } from '../settings/common';
import { ChangeRequest } from './NetworkReview';
import { NetworkPageData } from './pageData';
import { CopyBlock } from './parts';

/** The first step of a new network: what it is for. */
function PresetChooser(props: { onPick: (preset: NetworkPreset) => void }) {
  return (
    <Grid container spacing={1.5}>
      {NETWORK_PRESETS.map(p => (
        <Grid item xs={12} sm={6} key={p.id}>
          <Card variant="outlined" sx={{ height: '100%', borderRadius: 2 }}>
            <CardActionArea onClick={() => props.onPick(p.id)} sx={{ p: 2, height: '100%' }}>
              <Stack direction="row" spacing={1.5} alignItems="flex-start">
                <Icon icon={p.icon} width={24} height={24} />
                <Box>
                  <Typography sx={{ fontWeight: 600 }}>{p.label}</Typography>
                  <Typography variant="body2" color="text.secondary">
                    {p.help}
                  </Typography>
                </Box>
              </Stack>
            </CardActionArea>
          </Card>
        </Grid>
      ))}
    </Grid>
  );
}

export function NetworkDialog(props: {
  data: NetworkPageData;
  network?: ClusterNetworkObject;
  /** Creating on a bridge picked in the topology. */
  bridge?: string;
  onClose: () => void;
  onReview: (request: ChangeRequest) => void;
}) {
  const { data, network } = props;
  const editing = network?.metadata.name;
  const history = useHistory();
  const bridges = React.useMemo(
    () => bridgeRows(data.bridges, data.networks, data.inventory).map(b => b.name),
    [data.bridges, data.networks, data.inventory]
  );
  const [form, setForm] = React.useState<NetworkForm | null>(() =>
    network ? networkFormOf(network) : null
  );
  const [touched, setTouched] = React.useState(false);
  const [start, setStart] = React.useState('');
  const [fillError, setFillError] = React.useState<string | undefined>();

  if (!form) {
    return (
      <Dialog open onClose={props.onClose} maxWidth="md" fullWidth>
        <DialogTitle>New network: what is it for?</DialogTitle>
        <DialogContent dividers>
          <PresetChooser
            onPick={preset =>
              setForm(presetForm(preset, props.bridge ?? (bridges.length === 1 ? bridges[0] : '')))
            }
          />
        </DialogContent>
        <DialogActions>
          <Button onClick={props.onClose}>Cancel</Button>
        </DialogActions>
      </Dialog>
    );
  }

  // Node addresses only for the nodes the bridge is on.
  const onNodes = form.bridge
    ? nodesOfBridge(form.bridge, data.bridges, data.inventory, data.nodeInfos)
    : data.nodes;
  // And the nodes outside it that have an address already: kept, and shown so it can be cleared.
  const addressNodes = [
    ...new Set([...onNodes, ...Object.keys(form.addresses).filter(n => form.addresses[n]?.trim())]),
  ].sort(natural);
  const issues = validateNetworkForm(form, {
    bridges,
    networks: data.networks,
    nodes: onNodes,
    editing,
    attachmentsAvailable: data.attachmentsAvailable,
  });
  const spec = networkSpecOf(form);
  const risk = networkRisk(network ?? null, spec, data.inventory);
  const show = (field: string) => (touched || editing ? firstError(issues, field) : undefined);
  const set = (patch: Partial<NetworkForm>) => setForm({ ...form, ...patch });

  const fill = () => {
    const result = autoFillAddresses(start, onNodes, form.cidr);
    setFillError(result.error);
    if (!result.error) {
      set({ addresses: result.addresses });
    }
  };

  const review = () => {
    setTouched(true);
    if (hasErrors(issues)) {
      return;
    }
    props.onReview({
      resource: 'clusternetworks',
      name: form.name,
      base: network ?? null,
      spec,
      title: `${editing ? 'Change' : 'Create'} network ${form.name}`,
      items: describeNetworkChange(form.name, network?.spec, spec, risk),
      risk,
      warnings: issues.filter(i => i.severity === 'warning'),
    });
  };

  return (
    <Dialog open onClose={props.onClose} maxWidth="md" fullWidth>
      <DialogTitle>{editing ? `Edit network ${editing}` : 'New network'}</DialogTitle>
      <DialogContent dividers>
        <Stack spacing={2.5}>
          <Stack direction={{ xs: 'column', md: 'row' }} spacing={2}>
            <TextField
              label="Name"
              value={form.name}
              disabled={!!editing}
              onChange={e => set({ name: e.target.value })}
              onBlur={() => setTouched(true)}
              error={!!show('name')}
              helperText={show('name') ?? 'VMs and pods use this name to attach.'}
              inputProps={{ spellCheck: false }}
              sx={{ flex: 1 }}
            />
            <FormControl sx={{ flex: 1 }} error={!!show('bridge')} disabled={!!editing}>
              <InputLabel id="k4all-network-bridge">Bridge</InputLabel>
              <Select
                labelId="k4all-network-bridge"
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
              <Typography
                variant="caption"
                color={show('bridge') ? 'error' : 'text.secondary'}
                sx={{ mx: 1.75, mt: 0.5 }}
              >
                {show('bridge') ??
                  (editing
                    ? 'The bridge of a network cannot change: make a new network.'
                    : bridges.length === 0
                    ? 'There is no bridge yet: make one in the Bridges tab first.'
                    : 'The virtual switch the network is on.')}
              </Typography>
            </FormControl>
          </Stack>
          <Stack direction={{ xs: 'column', md: 'row' }} spacing={2}>
            <TextField
              label="VLAN"
              value={form.vlan}
              onChange={e => set({ vlan: e.target.value })}
              error={!!show('vlan')}
              helperText={show('vlan') ?? 'Empty: the untagged network of the bridge.'}
              inputProps={{ inputMode: 'numeric' }}
              sx={{ flex: 1 }}
            />
            <TextField
              label="MTU"
              value={form.mtu}
              onChange={e => set({ mtu: e.target.value })}
              error={!!show('mtu')}
              helperText={show('mtu') ?? "Empty: the bridge's."}
              inputProps={{ inputMode: 'numeric' }}
              sx={{ flex: 1 }}
            />
          </Stack>
          <FieldMessages issues={issues} field="vlan" withoutErrors />
          <Stack direction={{ xs: 'column', md: 'row' }} spacing={2}>
            <TextField
              label="Subnet (CIDR)"
              value={form.cidr}
              onChange={e => set({ cidr: e.target.value })}
              error={!!show('cidr')}
              helperText={show('cidr') ?? '192.168.7.0/24. Node addresses must be inside it.'}
              inputProps={{ spellCheck: false }}
              sx={{ flex: 1 }}
            />
            <TextField
              label="Gateway"
              value={form.gateway}
              onChange={e => set({ gateway: e.target.value })}
              error={!!show('gateway')}
              helperText={
                show('gateway') ?? "For tests and attachments. Never a node's default route."
              }
              inputProps={{ spellCheck: false }}
              sx={{ flex: 1 }}
            />
          </Stack>
          <Autocomplete
            multiple
            freeSolo
            options={[...KNOWN_ROLES]}
            value={form.roles}
            onChange={(_, roles) => set({ roles: roles.map(r => r.trim()).filter(Boolean) })}
            renderInput={params => (
              <TextField
                {...params}
                label="Roles"
                error={!!show('roles')}
                helperText={
                  show('roles') ??
                  'What the network is for. Consoles look a network up by its role; you can add your own.'
                }
              />
            )}
          />

          <Box>
            <Typography sx={{ fontWeight: 600 }} id="k4all-network-node-access">
              Node access
            </Typography>
            <Typography variant="body2" color="text.secondary">
              Give every node an interface with an address on the network (storage, migrations). It
              carries no default route and no DNS.
            </Typography>
            <RadioGroup
              row
              aria-labelledby="k4all-network-node-access"
              value={form.nodeAccess}
              onChange={e => set({ nodeAccess: e.target.value as NodeAccessMode })}
            >
              <FormControlLabel value="none" control={<Radio />} label="None" />
              <FormControlLabel value="Static" control={<Radio />} label="Static addresses" />
              <FormControlLabel value="DHCP" control={<Radio />} label="DHCP" />
            </RadioGroup>
            {form.nodeAccess === 'Static' && (
              <Stack spacing={1.5} sx={{ mt: 1 }}>
                <Stack direction="row" spacing={1} alignItems="flex-start">
                  <TextField
                    size="small"
                    label="Start address"
                    placeholder="192.168.7.11/24"
                    value={start}
                    onChange={e => setStart(e.target.value)}
                    error={!!fillError}
                    helperText={fillError ?? 'Fills every node, counting up from this address.'}
                    inputProps={{ spellCheck: false }}
                    sx={{ width: 320 }}
                  />
                  <Button
                    variant="outlined"
                    onClick={fill}
                    disabled={!start.trim()}
                    sx={{ mt: 0.25 }}
                  >
                    Fill
                  </Button>
                </Stack>
                {onNodes.length < data.nodes.length && (
                  <Typography variant="body2" color="text.secondary">
                    {form.bridge} is only on {onNodes.join(', ') || 'no node'}: only{' '}
                    {onNodes.length === 1 ? 'that node gets' : 'those nodes get'} an address.
                  </Typography>
                )}
                {addressNodes.map(node => {
                  const err =
                    touched || editing ? firstError(issues, `address:${node}`) : undefined;
                  const note = issues.find(
                    i => i.field === `address:${node}` && i.severity === 'warning'
                  );
                  const outside = !onNodes.includes(node);
                  return (
                    <TextField
                      key={node}
                      size="small"
                      label={node}
                      placeholder="address/prefix"
                      value={form.addresses[node] ?? ''}
                      onChange={e =>
                        set({ addresses: { ...form.addresses, [node]: e.target.value } })
                      }
                      error={!!err}
                      helperText={
                        err ??
                        note?.message ??
                        (outside
                          ? `${form.bridge} is not on ${node}: the address is kept but not used. Clear it to remove it.`
                          : undefined)
                      }
                      inputProps={{ spellCheck: false, 'aria-label': `Address of ${node}` }}
                      sx={{ maxWidth: 420 }}
                    />
                  );
                })}
                <FieldMessages
                  issues={issues}
                  field="addresses"
                  withoutErrors={!(touched || !!editing)}
                />
              </Stack>
            )}
          </Box>

          <Box>
            <FormControlLabel
              control={
                <Switch
                  checked={form.workloadAccess}
                  onChange={(_, v) => set({ workloadAccess: v })}
                />
              }
              label={<Typography sx={{ fontWeight: 600 }}>VMs and pods can attach</Typography>}
            />
            <Typography variant="body2" color="text.secondary">
              Makes a NetworkAttachmentDefinition named after the network, which a VM or a pod names
              to get an interface on it.
            </Typography>
            {form.workloadAccess && (
              <Stack spacing={1.5} sx={{ mt: 1.5 }}>
                {!data.attachmentsAvailable && (
                  <Alert
                    severity="warning"
                    action={
                      <Button
                        color="inherit"
                        size="small"
                        onClick={() =>
                          history.push(`${Router.createRouteURL('k4all-settings')}?tab=features`)
                        }
                      >
                        Settings → Features
                      </Button>
                    }
                  >
                    OVS secondary networks is off, so attachments cannot be made yet. Turn it on in
                    Settings → Features; the network can be saved now and gets its attachments then.
                  </Alert>
                )}
                <TextField
                  label="Namespaces"
                  value={form.namespaces}
                  onChange={e => set({ namespaces: e.target.value })}
                  error={!!show('namespaces')}
                  helperText={
                    show('namespaces') ??
                    `Empty: default, which every namespace can use as default/${
                      form.name || '<name>'
                    }. Or the namespaces that get their own, separated by commas.`
                  }
                  inputProps={{ spellCheck: false }}
                />
              </Stack>
            )}
          </Box>
          <FieldMessages issues={issues} field="access" withoutErrors />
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

/** How to use a network from a VM and from a pod, to copy. */
export function UseNetworkDialog(props: {
  network: ClusterNetworkObject;
  /** Shown right after the network was created. */
  created?: boolean;
  attachmentsAvailable: boolean;
  onClose: () => void;
}) {
  const { network } = props;
  const names = attachmentNames(network);
  const [chosen, setChosen] = React.useState(names[0] ?? '');
  const attachment = names.includes(chosen) ? chosen : names[0] ?? '';
  return (
    <Dialog open onClose={props.onClose} maxWidth="sm" fullWidth>
      <DialogTitle>
        {props.created
          ? `Network ${network.metadata.name} is saved`
          : `Attach to ${network.metadata.name}`}
      </DialogTitle>
      <DialogContent dividers>
        {names.length === 0 ? (
          <Typography variant="body2">
            VMs and pods cannot attach to this network: edit it and turn "VMs and pods can attach"
            on.
          </Typography>
        ) : (
          <Stack spacing={2}>
            <Typography variant="body2" color="text.secondary">
              {props.created ? 'k4all-operator is making it. ' : ''}A VM or a pod names the
              attachment to get an interface on the network. From another namespace, write it with
              its namespace, as below.
            </Typography>
            {!props.attachmentsAvailable && (
              <Alert severity="warning">
                OVS secondary networks is off: the attachment is made once it is turned on in
                Settings → Features.
              </Alert>
            )}
            {names.length > 1 && (
              <FormControl size="small">
                <InputLabel id="k4all-use-attachment">Attachment</InputLabel>
                <Select
                  labelId="k4all-use-attachment"
                  label="Attachment"
                  value={attachment}
                  onChange={e => setChosen(e.target.value)}
                >
                  {names.map(n => (
                    <MenuItem key={n} value={n}>
                      {n}
                    </MenuItem>
                  ))}
                </Select>
              </FormControl>
            )}
            <CopyBlock label="KubeVirt VirtualMachine" text={vmSnippet(attachment)} />
            <CopyBlock label="Pod annotation" text={podSnippet(attachment)} />
          </Stack>
        )}
      </DialogContent>
      <DialogActions>
        <Button onClick={props.onClose}>Close</Button>
      </DialogActions>
    </Dialog>
  );
}
