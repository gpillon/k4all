import { Icon } from '@iconify/react';
import { Alert, Box, Stack, Switch, TextField, Typography } from '@mui/material';
import React from 'react';
import { FIELDS } from '../../model/fields';
import { setIn } from '../../model/objects';
import {
  effectiveIngress,
  INGRESS_DOCS_URL,
  INGRESS_LABEL,
  IngressController,
  ingressExposure,
  isCilium,
  setTraefik,
} from '../../model/settings';
import { ApplyBadge, Mono, Panel, SettingRow } from '../common/ui';
import { FieldMessages, firstError, isChanged, SectionProps } from './common';

/**
 * A text field that edits locally and commits on every keystroke, so
 * validation and the "changed" marker follow typing.
 */
function AddressField(props: {
  id: string;
  value: string;
  onChange: (value: string) => void;
  disabled: boolean;
  error?: string;
  label: string;
  placeholder?: string;
}) {
  return (
    <TextField
      id={props.id}
      size="small"
      value={props.value}
      placeholder={props.placeholder ?? 'node address'}
      disabled={props.disabled}
      error={!!props.error}
      onChange={e => props.onChange(e.target.value.trim())}
      inputProps={{
        'aria-label': props.label,
        spellCheck: false,
        style: { fontFamily: 'monospace' },
      }}
      sx={{ width: 260 }}
    />
  );
}

export function IngressSection(props: SectionProps & { controller?: IngressController }) {
  const { draft, base, update, disabled, issues } = props;
  const controller = props.controller ?? 'traefik';
  const name = INGRESS_LABEL[controller];
  const isTraefik = controller === 'traefik';
  const current = effectiveIngress(draft, controller);
  const before = effectiveIngress(base, controller);
  // Before the operator migrates the key (v0.4.2 and later, in the v2.4.0
  // sync), Traefik runs on the values it inherited; the first change saves
  // them to spec.ingress.traefik.
  // The cluster is on them until a change is saved, so this asks `base`.
  const inherited = isTraefik && before.source === 'nginx';
  // The key that k4all v2.9.0 takes out of the ClusterConfig, while it is there.
  const oldKey = isTraefik && !!base.ingress?.nginx;
  // Kubernetes does not change the class of a Service, and kube-vip needs one.
  const newService = inherited && base.cluster?.ha?.type === 'kubevip' && !!before.dedicatedIP;
  const exposure = ingressExposure(draft, controller);
  const ciliumIP = draft.ingress?.cilium?.dedicatedIP ?? '';
  const set = (change: { dedicatedIP?: string; isDefault?: boolean }) =>
    update(d => setTraefik(d, change));
  // spec.ingress.nginx is only shown: k4all v2.9.0 has no such key.
  const locked = disabled || !isTraefik;

  return (
    <Stack spacing={2}>
      {inherited && (
        <Alert severity="warning">
          Traefik still runs on the old key <Mono>spec.ingress.nginx</Mono>. The ClusterConfig of
          k4all v2.9.0 does not have it any more.{' '}
          {newService ? (
            <>
              With kube-vip and a dedicated IP, the change to <Mono>spec.ingress.traefik</Mono>{' '}
              needs a new Service of Traefik, and the ingress is away for a short time. The update to
              v2.9.0 stops until that is done.{' '}
              <a href={INGRESS_DOCS_URL} target="_blank" rel="noreferrer">
                How to do it
              </a>
              .
            </>
          ) : (
            <>
              A change here saves the settings to <Mono>spec.ingress.traefik</Mono>, and so does the
              update to v2.9.0.
            </>
          )}{' '}
          If your ClusterConfig comes from a file, for example in Git, change the key there before
          the update to v2.9.0.
        </Alert>
      )}
      {oldKey && !inherited && (
        <Alert severity="warning">
          The ClusterConfig also has the old key <Mono>spec.ingress.nginx</Mono>. Traefik does not
          use it, and the update to k4all v2.9.0 takes it out. If your ClusterConfig comes from a
          file, for example in Git, take the key out there before that update.
        </Alert>
      )}
      {!isTraefik && (
        <Alert severity="info">
          This cluster runs ingress-nginx, configured by <Mono>spec.ingress.nginx</Mono>, which you
          cannot change here. From k4all v2.4.0 the release replaces it with Traefik, which takes
          over these settings and keeps serving the Ingresses of class <Mono>nginx</Mono>.
        </Alert>
      )}

      <Panel
        title={name}
        icon={isTraefik ? 'mdi:traffic-light-outline' : 'mdi:routes'}
        action={<Mono>{isTraefik ? 'spec.ingress.traefik' : 'spec.ingress.nginx'}</Mono>}
      >
        <SettingRow
          label={FIELDS.traefikIP.label}
          htmlFor="k4all-ingress-ip"
          help={`A LoadBalancer address for ${name}. ${FIELDS.traefikIP.help}`}
          badge={<ApplyBadge mode="live" />}
          changed={before.dedicatedIP !== current.dedicatedIP}
          control={
            <AddressField
              id="k4all-ingress-ip"
              label={`${name} dedicated IP`}
              value={current.dedicatedIP}
              disabled={locked}
              error={firstError(issues, 'traefikIP')}
              onChange={ip => set({ dedicatedIP: ip })}
            />
          }
          messages={<FieldMessages issues={issues} field="traefikIP" />}
        />
        {(props.caps.ingressDomain || draft.ingress?.domain) && (
          <SettingRow
            label={FIELDS.ingressDomain.label}
            htmlFor="k4all-ingress-domain"
            help={FIELDS.ingressDomain.help}
            badge={<ApplyBadge mode="live" />}
            changed={isChanged(props, FIELDS.ingressDomain.path)}
            control={
              <AddressField
                id="k4all-ingress-domain"
                label={FIELDS.ingressDomain.label}
                placeholder={FIELDS.ingressDomain.fallback}
                value={draft.ingress?.domain ?? ''}
                disabled={disabled}
                error={firstError(issues, 'ingressDomain')}
                onChange={domain =>
                  update(d => setIn(d, FIELDS.ingressDomain.path, domain || undefined))
                }
              />
            }
            messages={<FieldMessages issues={issues} field="ingressDomain" />}
          />
        )}
        <SettingRow
          label={FIELDS.traefikDefault.label}
          htmlFor="k4all-ingress-default"
          help={`Ingresses without an ingressClassName are served by ${name}.`}
          badge={<ApplyBadge mode="live" />}
          changed={before.isDefault !== current.isDefault}
          last
          control={
            <Switch
              id="k4all-ingress-default"
              checked={current.isDefault}
              disabled={locked}
              onChange={(_, checked) => set({ isDefault: checked })}
              inputProps={{ 'aria-label': `${name} is the default IngressClass` }}
            />
          }
        />
        <Stack
          direction="row"
          spacing={1}
          alignItems="center"
          sx={{ mt: 1.5, color: 'text.secondary' }}
        >
          <Icon icon="mdi:information-outline" width={18} height={18} />
          <Typography variant="body2">
            Result: {exposure.summary}
            {isTraefik &&
              ' Traefik serves Ingresses of class nginx too, but understands only a part of their nginx annotations: check the rules that keep clients out.'}
          </Typography>
        </Stack>
      </Panel>

      <Panel title="Cilium ingress" icon="mdi:hexagon-outline">
        {!isCilium(draft) && ciliumIP === '' ? (
          <Typography variant="body2" color="text.secondary">
            Only used with the Cilium CNI; this cluster runs{' '}
            {draft.networking?.cni?.type ?? 'another CNI'}.
          </Typography>
        ) : (
          <SettingRow
            label={FIELDS.ciliumIngressIP.label}
            htmlFor="k4all-cilium-ip"
            help={FIELDS.ciliumIngressIP.help}
            badge={<ApplyBadge mode="live" />}
            changed={isChanged(props, FIELDS.ciliumIngressIP.path)}
            last
            control={
              <AddressField
                id="k4all-cilium-ip"
                label="Cilium ingress dedicated IP"
                value={ciliumIP}
                disabled={disabled}
                error={firstError(issues, 'ciliumIngressIP')}
                onChange={ip => update(d => setIn(d, FIELDS.ciliumIngressIP.path, ip))}
              />
            }
            messages={<FieldMessages issues={issues} field="ciliumIngressIP" />}
          />
        )}
      </Panel>
      <Box />
    </Stack>
  );
}
