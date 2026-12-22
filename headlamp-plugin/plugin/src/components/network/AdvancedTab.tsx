/*
 * The Advanced tab: the objects behind bridges and networks, read only.
 * nmstate policies and what each node made of them, and the
 * NetworkAttachmentDefinitions; each marked as made by k4all or not.
 */

import { Icon } from '@iconify/react';
import {
  Box,
  Chip,
  IconButton,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableRow,
  Tooltip,
  Typography,
} from '@mui/material';
import React from 'react';
import { useHistory } from 'react-router-dom';
import { RawObjects, useRawObjects } from '../../api/networkApi';
import { Tone } from '../../model/components';
import { NETWORK_MANAGED_LABEL } from '../../model/networkTypes';
import { clusterURL } from '../common/nav';
import { Mono, Panel, TonePill } from '../common/ui';
import { TabIntro, YamlDialog } from './parts';

interface Raw {
  kind?: string;
  metadata: { name: string; namespace?: string; labels?: Record<string, string> };
  status?: { conditions?: { type?: string; status?: string; reason?: string; message?: string }[] };
}

/** The condition that says where an nmstate object is. */
export function nmstateState(obj: Raw): { label: string; tone: Tone; message?: string } {
  const on = (obj.status?.conditions ?? []).filter(c => c.status === 'True');
  const pick = (t: string) => on.find(c => c.type === t);
  const failing = pick('Failing') ?? pick('Degraded') ?? pick('Aborted');
  if (failing) {
    return { label: failing.type ?? 'Failing', tone: 'error', message: failing.message };
  }
  const moving = pick('Progressing') ?? pick('Pending');
  if (moving) {
    return { label: moving.type ?? 'Progressing', tone: 'info', message: moving.message };
  }
  const ok = pick('Available');
  return ok ? { label: 'Available', tone: 'success' } : { label: 'Unknown', tone: 'neutral' };
}

function Owner(props: { obj: Raw }) {
  return props.obj.metadata.labels?.[NETWORK_MANAGED_LABEL] !== undefined ? (
    <Chip size="small" color="primary" variant="outlined" label="made by k4all" />
  ) : (
    <Chip size="small" variant="outlined" label="not k4all's" />
  );
}

function RawTable(props: {
  label: string;
  items: Raw[];
  namespaced?: boolean;
  state?: boolean;
  crd: string;
  onYaml: (obj: Raw) => void;
}) {
  const history = useHistory();
  if (props.items.length === 0) {
    return (
      <Typography variant="body2" color="text.secondary">
        None.
      </Typography>
    );
  }
  return (
    <Box sx={{ overflowX: 'auto' }}>
      <Table size="small" aria-label={props.label}>
        <TableHead>
          <TableRow>
            {props.namespaced && <TableCell>Namespace</TableCell>}
            <TableCell>Name</TableCell>
            <TableCell>Owner</TableCell>
            {props.state && <TableCell>State</TableCell>}
            <TableCell />
          </TableRow>
        </TableHead>
        <TableBody>
          {props.items.map(obj => {
            const state = props.state ? nmstateState(obj) : null;
            const ns = obj.metadata.namespace;
            return (
              <TableRow key={`${ns ?? ''}/${obj.metadata.name}`} hover>
                {props.namespaced && <TableCell>{ns}</TableCell>}
                <TableCell>
                  <Mono>{obj.metadata.name}</Mono>
                </TableCell>
                <TableCell>
                  <Owner obj={obj} />
                </TableCell>
                {state && (
                  <TableCell sx={{ maxWidth: 420 }}>
                    <TonePill tone={state.tone} label={state.label} />
                    {state.message && (
                      <Typography
                        variant="caption"
                        color="text.secondary"
                        component="div"
                        sx={{ wordBreak: 'break-word' }}
                      >
                        {state.message}
                      </Typography>
                    )}
                  </TableCell>
                )}
                <TableCell align="right" sx={{ whiteSpace: 'nowrap' }}>
                  <Tooltip title="YAML">
                    <IconButton
                      size="small"
                      onClick={() => props.onYaml(obj)}
                      aria-label={`YAML of ${obj.metadata.name}`}
                    >
                      <Icon icon="mdi:code-braces" />
                    </IconButton>
                  </Tooltip>
                  <Tooltip title="Open in Headlamp">
                    <IconButton
                      size="small"
                      onClick={() =>
                        history.push(
                          clusterURL(
                            `/customresources/${props.crd}/${ns ?? '-'}/${obj.metadata.name}`
                          )
                        )
                      }
                      aria-label={`Open ${obj.metadata.name} in Headlamp`}
                    >
                      <Icon icon="mdi:open-in-new" />
                    </IconButton>
                  </Tooltip>
                </TableCell>
              </TableRow>
            );
          })}
        </TableBody>
      </Table>
    </Box>
  );
}

function missingText(list: { missing: boolean; error: { message?: string } | null }, what: string) {
  if (list.missing) {
    return `${what} is not installed on this cluster.`;
  }
  return list.error ? `Could not read: ${list.error.message ?? 'error'}` : null;
}

export function AdvancedView(props: { raw: RawObjects }) {
  const { raw } = props;
  const [yaml, setYaml] = React.useState<Raw | null>(null);
  const sections = [
    {
      title: 'Node network policies (nmstate)',
      icon: 'mdi:file-cog-outline',
      list: raw.policies,
      missing: 'nmstate',
      crd: 'nodenetworkconfigurationpolicies.nmstate.io',
      state: true,
    },
    {
      title: 'What each node made of them (enactments)',
      icon: 'mdi:server-outline',
      list: raw.enactments,
      missing: 'nmstate',
      crd: 'nodenetworkconfigurationenactments.nmstate.io',
      state: true,
    },
    {
      title: 'Network attachment definitions',
      icon: 'mdi:lan',
      list: raw.attachments,
      missing: 'Multus (OVS secondary networks)',
      crd: 'network-attachment-definitions.k8s.cni.cncf.io',
      namespaced: true,
    },
  ];
  return (
    <Box>
      <TabIntro>
        What k4all-operator writes for a bridge or a network: nmstate policies, which nmstate turns
        into the nodes' configuration, and attachment definitions for VMs and pods. Read only:
        change bridges and networks in their tabs. Objects k4all did not make are listed too and are
        never touched.
      </TabIntro>
      {sections.map(s => {
        const problem = missingText(s.list, s.missing);
        return (
          <Box key={s.title} sx={{ mb: 2 }}>
            <Panel title={s.title} icon={s.icon} dense>
              {problem ? (
                <Typography variant="body2" color="text.secondary">
                  {problem}
                </Typography>
              ) : s.list.value === null ? (
                <Typography variant="body2" color="text.secondary">
                  Loading…
                </Typography>
              ) : (
                <RawTable
                  label={s.title}
                  items={s.list.value as Raw[]}
                  namespaced={s.namespaced}
                  state={s.state}
                  crd={s.crd}
                  onYaml={setYaml}
                />
              )}
            </Panel>
          </Box>
        );
      })}
      <YamlDialog
        title={yaml ? `${yaml.kind ?? 'Object'} ${yaml.metadata.name}` : ''}
        object={yaml}
        onClose={() => setYaml(null)}
      />
    </Box>
  );
}

export function AdvancedTab() {
  return <AdvancedView raw={useRawObjects(true)} />;
}
