/*
 * Which nodes a NetworkBridge or a FirewallRule is on: its nodeSelector, a
 * Kubernetes LabelSelector over the Node objects, and the "where" part of
 * their forms. The forms offer three ways to say it:
 *
 *   All nodes      no selector
 *   Chosen nodes   matchExpressions [{kubernetes.io/hostname In [...]}],
 *                  with each node's own hostname label
 *   By label       matchLabels
 *
 * Any other selector (written by hand or by another tool) is kept as it is
 * and shown read only: the form never rewrites what it cannot show.
 */

import { HOSTNAME_LABEL, LabelSelector, LabelSelectorRequirement } from './networkTypes';
import { jsonEqual } from './objects';
import { NodeLike } from './types';
import { Issue } from './validation';

/** A node as the selectors see it: its name and its labels. */
export interface NodeInfo {
  name: string;
  /** Its labels; kubernetes.io/hostname is always there (the name when the Node has none). */
  labels: Record<string, string>;
}

/** Names in natural order: node-2 before node-10, eno2 before eno10. */
export const natural = (a: string, b: string) => a.localeCompare(b, undefined, { numeric: true });

/**
 * The nodes, from the Node objects and from names known otherwise (the
 * inventory), in name order. A node without a hostname label is taken to
 * have its name as hostname, as the kubelet sets it by default.
 */
export function nodeInfosOf(nodes: NodeLike[], names: string[] = []): NodeInfo[] {
  const out = new Map<string, NodeInfo>();
  for (const n of nodes) {
    const labels = { ...(n.metadata.labels ?? {}) };
    if (!labels[HOSTNAME_LABEL]) {
      labels[HOSTNAME_LABEL] = n.metadata.name;
    }
    out.set(n.metadata.name, { name: n.metadata.name, labels });
  }
  for (const name of names) {
    if (!out.has(name)) {
      out.set(name, { name, labels: { [HOSTNAME_LABEL]: name } });
    }
  }
  return [...out.values()].sort((a, b) => natural(a.name, b.name));
}

/** The labels of a node; a node not in infos has only its hostname. */
export function labelsFor(node: string, infos: NodeInfo[]): Record<string, string> {
  return infos.find(i => i.name === node)?.labels ?? { [HOSTNAME_LABEL]: node };
}

export function hostnameOf(node: string, infos: NodeInfo[]): string {
  return labelsFor(node, infos)[HOSTNAME_LABEL] || node;
}

const SELECTOR_KEYS = ['matchLabels', 'matchExpressions'];

/**
 * The selector as matchLabels and matchExpressions. A plain map of labels
 * (what the API had before it took a LabelSelector) reads as matchLabels.
 */
export function normalizeSelector(selector: LabelSelector | undefined | null): LabelSelector {
  if (!selector || typeof selector !== 'object') {
    return {};
  }
  const keys = Object.keys(selector);
  if (keys.length > 0 && keys.every(k => !SELECTOR_KEYS.includes(k))) {
    const legacy = selector as unknown as Record<string, unknown>;
    return {
      matchLabels: Object.fromEntries(
        keys.filter(k => typeof legacy[k] === 'string').map(k => [k, legacy[k] as string])
      ),
    };
  }
  return selector;
}

/** The selector selects every node: absent, or with nothing in it. */
export function isEverySelector(selector: LabelSelector | undefined | null): boolean {
  const s = normalizeSelector(selector);
  return Object.keys(s.matchLabels ?? {}).length === 0 && (s.matchExpressions ?? []).length === 0;
}

function requirementHolds(r: LabelSelectorRequirement, labels: Record<string, string>): boolean {
  const has = Object.prototype.hasOwnProperty.call(labels, r.key);
  const values = r.values ?? [];
  switch (r.operator) {
    case 'In':
      return has && values.includes(labels[r.key]);
    case 'NotIn':
      return !has || !values.includes(labels[r.key]);
    case 'Exists':
      return has;
    case 'DoesNotExist':
      return !has;
    default:
      // An operator the API does not know selects nothing, as the API server refuses it.
      return false;
  }
}

/** Whether a node with these labels is selected. Absent or empty: every node. */
export function selectorMatches(
  selector: LabelSelector | undefined | null,
  labels: Record<string, string>
): boolean {
  const s = normalizeSelector(selector);
  for (const [k, v] of Object.entries(s.matchLabels ?? {})) {
    if (labels[k] !== v) {
      return false;
    }
  }
  return (s.matchExpressions ?? []).every(r => requirementHolds(r, labels));
}

/** The names of the nodes a selector selects, in node order. */
export function selectedNodes(
  selector: LabelSelector | undefined | null,
  infos: NodeInfo[]
): string[] {
  return infos.filter(i => selectorMatches(selector, i.labels)).map(i => i.name);
}

// ------------------------------------------------------------------ labels

const LABEL_KEY =
  /^([a-z0-9]([-a-z0-9]*[a-z0-9])?(\.[a-z0-9]([-a-z0-9]*[a-z0-9])?)*\/)?[A-Za-z0-9]([-A-Za-z0-9_.]*[A-Za-z0-9])?$/;
const LABEL_VALUE = /^([A-Za-z0-9]([-A-Za-z0-9_.]*[A-Za-z0-9])?)?$/;

/**
 * Labels from "key=value, key2" text (key alone: the label with an empty
 * value, as node-role.kubernetes.io/control-plane has). null when an item
 * is not a label.
 */
export function parseLabels(text: string): Record<string, string> | null {
  const out: Record<string, string> = {};
  const items = text
    .split(/[\s,]+/)
    .map(s => s.trim())
    .filter(Boolean);
  for (const item of items) {
    const eq = item.indexOf('=');
    const key = eq < 0 ? item : item.slice(0, eq);
    const value = eq < 0 ? '' : item.slice(eq + 1);
    if (!key || key.length > 316 || !LABEL_KEY.test(key) || value.includes('=')) {
      return null;
    }
    if (value.length > 63 || !LABEL_VALUE.test(value)) {
      return null;
    }
    out[key] = value;
  }
  return out;
}

/** "rack=a, node-role.kubernetes.io/control-plane". */
export function labelsText(labels: Record<string, string> | undefined): string {
  return Object.keys(labels ?? {})
    .sort()
    .map(k => (labels![k] === '' ? k : `${k}=${labels![k]}`))
    .join(', ');
}

function requirementText(r: LabelSelectorRequirement): string {
  const values = (r.values ?? []).join(', ');
  switch (r.operator) {
    case 'In':
      return `${r.key} in (${values})`;
    case 'NotIn':
      return `${r.key} not in (${values})`;
    case 'Exists':
      return r.key;
    case 'DoesNotExist':
      return `!${r.key}`;
    default:
      return `${r.key} ${r.operator} (${values})`;
  }
}

/** A selector in kubectl's words: "rack=a, zone in (x, y), !gpu". */
export function selectorText(selector: LabelSelector | undefined | null): string {
  const s = normalizeSelector(selector);
  return [labelsText(s.matchLabels), ...(s.matchExpressions ?? []).map(requirementText)]
    .filter(Boolean)
    .join(', ');
}

/**
 * Labels worth offering for "By label": those some nodes have and others
 * do not (a label every node has selects them all), the hostname left out,
 * the most common first.
 */
export function labelSuggestions(infos: NodeInfo[], max = 8): string[] {
  const count = new Map<string, number>();
  for (const i of infos) {
    for (const [k, v] of Object.entries(i.labels)) {
      if (k === HOSTNAME_LABEL || k.startsWith('beta.kubernetes.io/')) {
        continue;
      }
      const text = v === '' ? k : `${k}=${v}`;
      count.set(text, (count.get(text) ?? 0) + 1);
    }
  }
  return [...count.entries()]
    .filter(([, n]) => n < infos.length)
    .sort((a, b) => b[1] - a[1] || natural(a[0], b[0]))
    .slice(0, max)
    .map(([text]) => text);
}

// ------------------------------------------------------------- the form

export type NodeMode = 'all' | 'chosen' | 'label' | 'custom';

/** The "where" part of a form. */
export interface NodeTarget {
  mode: NodeMode;
  /** Chosen nodes, by node name (a hostname no node has stays as it is). */
  chosen: string[];
  /** By label: "key=value, key2". */
  labels: string;
  /** A selector the form cannot show: kept as it is while mode is custom. */
  custom?: LabelSelector;
}

export function allNodesTarget(): NodeTarget {
  return { mode: 'all', chosen: [], labels: '' };
}

function chosenHostnames(s: LabelSelector): string[] | null {
  const expressions = s.matchExpressions ?? [];
  if (Object.keys(s.matchLabels ?? {}).length > 0 || expressions.length !== 1) {
    return null;
  }
  const [r] = expressions;
  if (r.key !== HOSTNAME_LABEL || r.operator !== 'In' || !r.values || r.values.length === 0) {
    return null;
  }
  return r.values;
}

/** The form's "where" of a selector: the three ways the form has, or custom. */
export function nodeTargetOf(
  selector: LabelSelector | undefined | null,
  infos: NodeInfo[]
): NodeTarget {
  if (isEverySelector(selector)) {
    return allNodesTarget();
  }
  const raw = selector as Record<string, unknown>;
  const legacy = Object.keys(raw).some(k => !SELECTOR_KEYS.includes(k));
  const s = normalizeSelector(selector);
  const hosts = legacy ? null : chosenHostnames(s);
  if (hosts) {
    const chosen = hosts.map(h => infos.find(i => i.labels[HOSTNAME_LABEL] === h)?.name ?? h);
    return { mode: 'chosen', chosen: [...new Set(chosen)], labels: '' };
  }
  if (!legacy && (s.matchExpressions ?? []).length === 0) {
    return { mode: 'label', chosen: [], labels: labelsText(s.matchLabels) };
  }
  return { mode: 'custom', chosen: [], labels: '', custom: selector as LabelSelector };
}

/** What a target is the "where" of, for the words: a network bridge or a firewall rule. */
export type TargetOwner = 'bridge' | 'rule';

type Note = [Issue['severity'], string];

/** How each mode selects, writes, checks and says its nodes: one entry per mode. */
interface ModeRules {
  /** The node names it selects now, in node order. */
  nodes(target: NodeTarget, infos: NodeInfo[]): string[];
  /** Two targets of this mode select the same way. */
  same(a: NodeTarget, b: NodeTarget): boolean;
  /** The selector it writes; undefined selects every node. */
  selector(target: NodeTarget, infos: NodeInfo[]): LabelSelector | undefined;
  /** What is wrong with it. */
  notes(target: NodeTarget, infos: NodeInfo[], owner: TargetOwner): Note[];
  /** Where it is, in words. */
  text(target: NodeTarget): string;
}

const MODE_RULES: Record<NodeMode, ModeRules> = {
  all: {
    nodes: (_, infos) => infos.map(i => i.name),
    same: () => true,
    selector: () => undefined,
    notes: () => [],
    text: () => 'every node',
  },
  chosen: {
    nodes: (target, infos) => infos.filter(i => target.chosen.includes(i.name)).map(i => i.name),
    same: (a, b) => jsonEqual([...a.chosen].sort(), [...b.chosen].sort()),
    selector: (target, infos) => {
      const known = infos.filter(i => target.chosen.includes(i.name));
      const unknown = target.chosen.filter(n => !infos.some(i => i.name === n));
      const values = [...known.map(i => i.labels[HOSTNAME_LABEL] || i.name), ...unknown];
      return values.length === 0
        ? undefined
        : { matchExpressions: [{ key: HOSTNAME_LABEL, operator: 'In', values }] };
    },
    notes: (target, infos, owner) => {
      const out: Note[] = [];
      if (target.chosen.length === 0) {
        out.push(['error', 'Choose at least one node, or choose All nodes.']);
      }
      const unknown = target.chosen.filter(n => !infos.some(i => i.name === n));
      if (unknown.length > 0) {
        out.push([
          'warning',
          `${unknown.join(', ')} ${
            unknown.length === 1 ? 'is' : 'are'
          } not in the cluster now: the ${owner} goes there if a node with that hostname joins.`,
        ]);
      }
      if (infos.length > 1 && unknown.length === 0 && target.chosen.length === infos.length) {
        out.push([
          'info',
          `Every node is chosen. With All nodes, nodes that join later get the ${owner} too.`,
        ]);
      }
      return out;
    },
    text: target => target.chosen.join(', '),
  },
  label: {
    nodes: (target, infos) => {
      const labels = parseLabels(target.labels);
      return labels ? selectedNodes({ matchLabels: labels }, infos) : [];
    },
    same: (a, b) => jsonEqual(parseLabels(a.labels), parseLabels(b.labels)),
    selector: target => {
      const labels = parseLabels(target.labels);
      return labels && Object.keys(labels).length > 0 ? { matchLabels: labels } : undefined;
    },
    notes: (target, infos, owner) => {
      const labels = parseLabels(target.labels);
      if (!labels) {
        return [['error', 'Write node labels as key=value, separated by commas.']];
      }
      if (Object.keys(labels).length === 0) {
        return [['error', 'Give at least one node label, or choose All nodes.']];
      }
      if (selectedNodes({ matchLabels: labels }, infos).length === 0) {
        return [
          [
            'warning',
            `No node has these labels now: the ${owner} goes on the nodes that get them later.`,
          ],
        ];
      }
      return [];
    },
    text: target => `nodes with ${target.labels}`,
  },
  custom: {
    nodes: (target, infos) => selectedNodes(target.custom, infos),
    same: (a, b) => jsonEqual(a.custom, b.custom),
    selector: target => target.custom,
    notes: (target, infos) =>
      selectedNodes(target.custom, infos).length === 0
        ? [['warning', 'The selector matches no node now.']]
        : [],
    text: target => `nodes matching ${selectorText(target.custom)}`,
  },
};

/** The node names a target selects now, in node order. */
export function targetNodes(target: NodeTarget, infos: NodeInfo[]): string[] {
  return MODE_RULES[target.mode].nodes(target, infos);
}

/**
 * The selector a target writes. When it selects as base does, base is
 * kept as it is (its order and spelling), so an edit that does not touch
 * the nodes does not change the selector.
 */
export function selectorOf(
  target: NodeTarget,
  infos: NodeInfo[],
  base?: LabelSelector
): LabelSelector | undefined {
  if (base !== undefined && base !== null) {
    const was = nodeTargetOf(base, infos);
    if (was.mode === target.mode && MODE_RULES[target.mode].same(target, was)) {
      return base;
    }
  }
  return MODE_RULES[target.mode].selector(target, infos);
}

/** What is wrong with a target (field "nodes"), in the words of its owner. */
export function validateNodeTarget(
  target: NodeTarget,
  infos: NodeInfo[],
  owner: TargetOwner
): Issue[] {
  return MODE_RULES[target.mode]
    .notes(target, infos, owner)
    .map(([severity, message]) => ({ field: 'nodes', severity, message }));
}

/**
 * Where an object is, in words: "every node", "node-1, node-2", "nodes
 * with rack=a", "nodes matching zone in (a, b)".
 */
export function whereText(selector: LabelSelector | undefined | null, infos: NodeInfo[]): string {
  const target = nodeTargetOf(selector, infos);
  return MODE_RULES[target.mode].text(target);
}

/**
 * The target in another mode, starting from the nodes it selects now:
 * "Chosen nodes" starts with them ticked, so that switching shows the same
 * nodes and the user takes some out. The custom selector stays, so that
 * the user can go back to it until the change is saved.
 */
export function withMode(target: NodeTarget, mode: NodeMode, infos: NodeInfo[]): NodeTarget {
  if (mode === target.mode) {
    return target;
  }
  if (mode === 'chosen' && target.chosen.length === 0) {
    return { ...target, mode, chosen: targetNodes(target, infos) };
  }
  return { ...target, mode };
}

/** Add a "key=value" label to the label text, unless it is there already. */
export function addLabel(text: string, label: string): string {
  const items = text
    .split(/[\s,]+/)
    .map(s => s.trim())
    .filter(Boolean);
  return items.includes(label) ? text : [...items, label].join(', ');
}
