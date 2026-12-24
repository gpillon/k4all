import {
  Alert,
  AlertTitle,
  Autocomplete,
  Button,
  Chip,
  MenuItem,
  Select,
  Stack,
  Switch,
  TextField,
  Typography,
} from '@mui/material';
import React from 'react';
import {
  activeCNI,
  activeCNILabel,
  canAskForSwitch,
  CNI_TYPES,
  cniRefusal,
  effectiveCNI,
  switchStage,
} from '../../model/cni';
import { dedicatedIPs } from '../../model/components';
import { FieldId, FIELDS } from '../../model/fields';
import { setIn, setPruned } from '../../model/objects';
import { isCilium } from '../../model/settings';
import { NodeConfigObject } from '../../model/types';
import { ApplyBadge, CapabilityChip, Mono, Panel, SettingRow } from '../common/ui';
import { CniSwitchPanel } from './CniSwitch';
import { FieldMessages, isChanged, SectionProps } from './common';

const TOGGLES: { id: FieldId; key: 'l2announcements' | 'hubble' | 'gatewayAPI' }[] = [
  { id: 'ciliumL2', key: 'l2announcements' },
  { id: 'ciliumHubble', key: 'hubble' },
  { id: 'ciliumGatewayAPI', key: 'gatewayAPI' },
];

/** Interface names the nodes reported (NodeConfig status), as suggestions. */
export function interfaceSuggestions(nodeConfigs: NodeConfigObject[]): string[] {
  const names = new Set<string>();
  for (const nc of nodeConfigs) {
    for (const iface of nc.status?.availableInterfaces ?? []) {
      if (iface.name && iface.name !== 'lo') {
        names.add(iface.name);
      }
    }
  }
  return [...names].sort();
}

/**
 * The CNI: what runs, and a change that the operator refuses. The type is a
 * control only when the operator has the switch (status.cniSwitch) and none
 * is in work; then choosing the other one asks for a report and stops nothing.
 */
function CniPanel(props: SectionProps) {
  const { draft, update, disabled, caps, cc } = props;
  const info = FIELDS.cniType;
  const type = draft.networking?.cni?.type ?? 'unknown';
  const active = activeCNI(cc, caps);
  const view = cc?.status?.cniSwitch;
  const canAsk = canAskForSwitch(view);
  // The report says the same as the condition, with more.
  const refusal = view?.phase === 'Refused' ? null : cniRefusal(cc);
  const setType = (next: string) => update(d => setIn(d, info.path, next));
  const { putBack } = refusal ?? {};
  return (
    <Stack spacing={2}>
      <Panel title="CNI" icon="mdi:lan-connect">
        <SettingRow
          label={active ? 'Running' : info.label}
          help={canAsk ? info.help : `${info.help} ${info.why}`}
          badge={canAsk ? undefined : <ApplyBadge mode="install" />}
          changed={!canAsk && isChanged(props, info.path)}
          last={!canAsk}
          control={
            <Typography sx={{ fontWeight: 600, fontFamily: 'monospace' }}>
              {active ? activeCNILabel(active) : type}
            </Typography>
          }
          messages={
            refusal && (
              <Alert
                severity="warning"
                action={
                  putBack && type !== putBack ? (
                    <Button
                      color="inherit"
                      size="small"
                      disabled={disabled}
                      onClick={() => setType(putBack)}
                    >
                      Put the type back to {putBack}
                    </Button>
                  ) : undefined
                }
              >
                <AlertTitle>
                  {active === 'mixed'
                    ? 'The cluster has parts of two CNIs'
                    : 'The change of the CNI is refused'}
                </AlertTitle>
                {refusal.message}
              </Alert>
            )
          }
        />
        {canAsk && (
          <SettingRow
            label="Switch to the other CNI"
            htmlFor="k4all-cni-type"
            help="A switch stops the whole cluster: every node is cleaned and rebooted, and every pod gets a new address. Saving the other type only asks for it: k4all-operator answers with a report, and nothing stops until you approve that."
            changed={isChanged(props, info.path)}
            last
            control={
              <Select
                id="k4all-cni-type"
                size="small"
                value={type}
                disabled={disabled}
                onChange={e => setType(e.target.value)}
                inputProps={{ 'aria-label': 'CNI' }}
                sx={{ minWidth: 180 }}
              >
                {CNI_TYPES.map(t => (
                  <MenuItem key={t} value={t}>
                    {t}
                  </MenuItem>
                ))}
              </Select>
            }
          />
        )}
      </Panel>
      {cc && view && switchStage(view.phase) !== 'idle' && (
        <CniSwitchPanel
          cc={cc}
          view={view}
          disabled={disabled}
          onPutBack={type === view.from ? undefined : setType}
        />
      )}
    </Stack>
  );
}

/** MetalLB runs with Calico, and with Cilium only for dedicated ingress IPs. */
export function runsMetalLB(spec: Parameters<typeof dedicatedIPs>[0]): boolean {
  return !isCilium(spec) || dedicatedIPs(spec).length > 0;
}

const ANNOUNCE_CHOICES = [
  { value: 'auto', label: 'Automatic', set: undefined },
  { value: 'on', label: 'On', set: true },
  { value: 'off', label: 'Off', set: false },
] as const;

/**
 * Whether MetalLB announces from control-plane nodes: automatic, on or off
 * (operator v0.7.4). Read-only with an older operator, whose CRD would drop it.
 */
function LoadBalancerPanel(props: SectionProps) {
  const { draft, update, disabled, caps } = props;
  const info = FIELDS.lbControlPlane;
  const value = draft.networking?.loadBalancer?.announceFromControlPlane;
  const current = value === true ? 'on' : value === false ? 'off' : 'auto';
  return (
    <Panel title="Load balancer (MetalLB)" icon="mdi:ip-network-outline">
      <SettingRow
        label={info.label}
        htmlFor={caps.lbControlPlane ? 'k4all-lbControlPlane' : undefined}
        help={info.help}
        badge={
          caps.lbControlPlane ? <ApplyBadge mode="live" /> : <CapabilityChip id="lbControlPlane" />
        }
        changed={isChanged(props, info.path)}
        last
        control={
          <Select
            id="k4all-lbControlPlane"
            size="small"
            value={current}
            disabled={disabled || !caps.lbControlPlane}
            onChange={e => {
              const choice = ANNOUNCE_CHOICES.find(c => c.value === e.target.value);
              update(d => setPruned(d, info.path, choice?.set));
            }}
            inputProps={{ 'aria-label': info.label }}
            sx={{ minWidth: 180 }}
          >
            {ANNOUNCE_CHOICES.map(c => (
              <MenuItem key={c.value} value={c.value}>
                {c.label}
              </MenuItem>
            ))}
          </Select>
        }
      />
    </Panel>
  );
}

export function NetworkingSection(props: SectionProps & { nodeConfigs: NodeConfigObject[] }) {
  const { draft, update, disabled, issues } = props;
  // The options of the CNI that runs, whatever type the spec asks for.
  const running = setIn(
    draft,
    FIELDS.cniType.path,
    effectiveCNI(props.cc, props.caps) ?? draft.networking?.cni?.type
  );

  if (!isCilium(running)) {
    return (
      <Stack spacing={2}>
        <CniPanel {...props} />
        {runsMetalLB(running) && <LoadBalancerPanel {...props} />}
        <Typography variant="body2" color="text.secondary">
          The Cilium options (L2 announcements, Hubble, Gateway API, devices) apply to Cilium
          clusters only.
        </Typography>
      </Stack>
    );
  }

  const devicesPath = FIELDS.ciliumDevices.path;
  const devices = draft.networking?.cni?.cilium?.additionalDevices ?? [];
  const suggestions = interfaceSuggestions(props.nodeConfigs);

  return (
    <Stack spacing={2}>
      <CniPanel {...props} />
      {runsMetalLB(running) && <LoadBalancerPanel {...props} />}
      <Alert severity="info">
        These options become Cilium Helm values. Saving a change upgrades Cilium: its agents restart
        one node at a time. Anything else can still be set in <Mono>componentOverrides.cilium</Mono>
        , from the Cilium component page.
      </Alert>
      <Panel title="Cilium" icon="mdi:hexagon-outline">
        {TOGGLES.map(({ id, key }) => {
          const info = FIELDS[id];
          return (
            <SettingRow
              key={id}
              label={info.label}
              htmlFor={`k4all-${id}`}
              help={info.help}
              badge={<ApplyBadge mode="live" />}
              changed={isChanged(props, info.path)}
              control={
                <Switch
                  id={`k4all-${id}`}
                  checked={draft.networking?.cni?.cilium?.[key] === true}
                  disabled={disabled}
                  onChange={(_, checked) => update(d => setIn(d, info.path, checked))}
                  inputProps={{ 'aria-label': info.label }}
                />
              }
            />
          );
        })}
        <SettingRow
          label={FIELDS.ciliumDevices.label}
          help={FIELDS.ciliumDevices.help}
          badge={<ApplyBadge mode="live" />}
          changed={isChanged(props, devicesPath)}
          last
          control={
            <Autocomplete
              multiple
              freeSolo
              size="small"
              disabled={disabled}
              options={suggestions}
              value={devices}
              onChange={(_, value) =>
                update(d =>
                  setIn(
                    d,
                    devicesPath,
                    value.length ? value.map(v => String(v).trim()).filter(Boolean) : undefined
                  )
                )
              }
              renderTags={(value, getTagProps) =>
                value.map((option, index) => {
                  const { key, ...tagProps } = getTagProps({ index });
                  return <Chip key={key} size="small" label={option} {...tagProps} />;
                })
              }
              renderInput={params => (
                <TextField
                  {...params}
                  placeholder={devices.length ? '' : 'auto-detect'}
                  inputProps={{ ...params.inputProps, 'aria-label': 'Cilium devices' }}
                />
              )}
              sx={{ width: 320 }}
            />
          }
          messages={<FieldMessages issues={issues} field="ciliumDevices" />}
        />
      </Panel>
    </Stack>
  );
}
