/*
 * Which nodes a bridge or a firewall rule is on: All nodes, Chosen nodes
 * (picked one by one, written as their hostnames) or By label (for those
 * who label their nodes, with the nodes that match shown live). A selector
 * written elsewhere that the form cannot show is kept and shown read only.
 * The bridge dialog ticks chosen nodes in its map; the firewall dialog here.
 */

import { Icon } from '@iconify/react';
import {
  Box,
  Button,
  Chip,
  FormControlLabel,
  Radio,
  RadioGroup,
  Stack,
  TextField,
  Typography,
} from '@mui/material';
import React from 'react';
import {
  addLabel,
  labelSuggestions,
  NodeInfo,
  NodeMode,
  NodeTarget,
  parseLabels,
  selectorText,
  targetNodes,
  withMode,
} from '../../model/nodeSelection';
import { Issue } from '../../model/validation';
import { FieldMessages, firstError } from '../settings/common';

const MODES: { mode: NodeMode; label: string }[] = [
  { mode: 'all', label: 'All nodes' },
  { mode: 'chosen', label: 'Chosen nodes' },
  { mode: 'label', label: 'By label' },
  { mode: 'custom', label: 'As written (read only)' },
];

/** The nodes as toggles: a chip per node, pressed when chosen. */
export function NodeChips(props: {
  nodes: NodeInfo[];
  chosen: string[];
  nodeKinds?: Record<string, string>;
  onToggle: (node: string) => void;
}) {
  return (
    <Stack direction="row" spacing={0.75} flexWrap="wrap" useFlexGap aria-label="Nodes">
      {props.nodes.map(n => {
        const on = props.chosen.includes(n.name);
        return (
          <Chip
            key={n.name}
            component="button"
            aria-pressed={on}
            aria-label={`${n.name}${
              props.nodeKinds?.[n.name] ? `, ${props.nodeKinds[n.name]}` : ''
            }`}
            onClick={() => props.onToggle(n.name)}
            icon={<Icon icon={on ? 'mdi:check' : 'mdi:server-outline'} width={16} height={16} />}
            label={n.name}
            color={on ? 'primary' : 'default'}
            variant={on ? 'filled' : 'outlined'}
            sx={{ fontFamily: 'monospace' }}
          />
        );
      })}
    </Stack>
  );
}

export function NodeTargetPicker(props: {
  /** Its heading, also the radio group's name. */
  title: string;
  target: NodeTarget;
  nodes: NodeInfo[];
  nodeKinds?: Record<string, string>;
  /** "bridge" or "rule", for the words. */
  what: string;
  /** Show chosen nodes as chips here (the bridge dialog ticks them in its map). */
  chips?: boolean;
  issues: Issue[];
  /** Errors are shown: the user tried to go on, or is editing. */
  showErrors: boolean;
  /** Where the YAML of the object can be edited, for a selector the form cannot show. */
  yaml?: { label: string; onOpen: () => void };
  onChange: (target: NodeTarget) => void;
}) {
  const { target, nodes } = props;
  const id = React.useId();
  const selected = targetNodes(target, nodes);
  const suggestions = React.useMemo(() => labelSuggestions(nodes), [nodes]);
  const labelError = props.showErrors ? firstError(props.issues, 'nodes') : undefined;
  const modes = MODES.filter(m => m.mode !== 'custom' || target.custom !== undefined);
  const set = (patch: Partial<NodeTarget>) => props.onChange({ ...target, ...patch });
  const toggle = (node: string) =>
    set({
      chosen: target.chosen.includes(node)
        ? target.chosen.filter(n => n !== node)
        : [...target.chosen, node],
    });
  const parsed = target.mode === 'label' ? parseLabels(target.labels) : null;

  return (
    <Box>
      <Typography sx={{ fontWeight: 600, mb: 0.25 }} id={`${id}-title`}>
        {props.title}
      </Typography>
      <RadioGroup
        row
        aria-labelledby={`${id}-title`}
        value={target.mode}
        onChange={e => props.onChange(withMode(target, e.target.value as NodeMode, nodes))}
      >
        {modes.map(m => (
          <FormControlLabel
            key={m.mode}
            value={m.mode}
            control={<Radio size="small" />}
            label={m.mode === 'all' ? `${m.label} (${nodes.length})` : m.label}
          />
        ))}
      </RadioGroup>

      {target.mode === 'all' && (
        <Typography variant="body2" color="text.secondary">
          Every node, and the nodes that join later.
        </Typography>
      )}

      {target.mode === 'chosen' && (
        <Stack spacing={1}>
          <Typography variant="body2" color="text.secondary">
            {props.chips
              ? `Only the nodes you tick: ${selected.length} of ${nodes.length}.`
              : `Only the nodes you tick below: ${selected.length} of ${nodes.length}.`}{' '}
            A node that joins later does not get the {props.what}.
          </Typography>
          {props.chips && (
            <>
              <NodeChips
                nodes={nodes}
                chosen={target.chosen}
                nodeKinds={props.nodeKinds}
                onToggle={toggle}
              />
              {nodes.length > 3 && (
                <Stack direction="row" spacing={1}>
                  <Button size="small" onClick={() => set({ chosen: nodes.map(n => n.name) })}>
                    Tick all
                  </Button>
                  <Button size="small" onClick={() => set({ chosen: [] })}>
                    Untick all
                  </Button>
                </Stack>
              )}
            </>
          )}
        </Stack>
      )}

      {target.mode === 'label' && (
        <Stack spacing={1}>
          <TextField
            size="small"
            fullWidth
            label="Node labels"
            value={target.labels}
            onChange={e => set({ labels: e.target.value })}
            error={!!labelError}
            helperText={
              labelError ??
              'key=value, separated by commas; every label must match. A key alone matches a label with no value, like node-role.kubernetes.io/control-plane.'
            }
            inputProps={{ spellCheck: false }}
          />
          {suggestions.length > 0 && (
            <Stack
              direction="row"
              spacing={0.5}
              flexWrap="wrap"
              useFlexGap
              alignItems="center"
              aria-label="Labels the nodes have"
            >
              <Typography variant="caption" color="text.secondary" sx={{ mr: 0.5 }}>
                Labels on some nodes:
              </Typography>
              {suggestions.map(s => (
                <Chip
                  key={s}
                  size="small"
                  variant="outlined"
                  label={s}
                  onClick={() => set({ labels: addLabel(target.labels, s) })}
                  sx={{ fontFamily: 'monospace', fontSize: '0.72rem' }}
                />
              ))}
            </Stack>
          )}
          {parsed && Object.keys(parsed).length > 0 && (
            <Typography variant="body2" color="text.secondary" role="status">
              {selected.length === 0
                ? 'No node matches now.'
                : `Matches ${selected.length} of ${nodes.length} node${
                    nodes.length === 1 ? '' : 's'
                  } now: ${selected.join(', ')}.`}{' '}
              Nodes that get these labels later get the {props.what} too.
            </Typography>
          )}
        </Stack>
      )}

      {target.mode === 'custom' && target.custom && (
        <Stack spacing={1}>
          <Box
            component="pre"
            sx={{
              m: 0,
              p: 1,
              borderRadius: 1,
              fontSize: '0.8rem',
              backgroundColor: 'action.hover',
              whiteSpace: 'pre-wrap',
              wordBreak: 'break-word',
            }}
          >
            {selectorText(target.custom)}
          </Box>
          <Typography variant="body2" color="text.secondary">
            This node selector was written outside this page and is kept as it is. It matches{' '}
            {selected.length === 0 ? 'no node' : selected.join(', ')} now. To change it, edit the{' '}
            {props.what}'s YAML, or choose another way here to replace it.
          </Typography>
          {props.yaml && (
            <Box>
              <Button
                size="small"
                startIcon={<Icon icon="mdi:open-in-new" />}
                onClick={props.yaml.onOpen}
              >
                {props.yaml.label}
              </Button>
            </Box>
          )}
        </Stack>
      )}
      {target.mode !== 'label' && props.showErrors && (
        <Box sx={{ mt: 1 }}>
          <FieldMessages issues={props.issues} field="nodes" />
        </Box>
      )}
      {(target.mode === 'label' || !props.showErrors) && (
        <Box sx={{ mt: 1 }}>
          <FieldMessages issues={props.issues} field="nodes" withoutErrors />
        </Box>
      )}
    </Box>
  );
}
