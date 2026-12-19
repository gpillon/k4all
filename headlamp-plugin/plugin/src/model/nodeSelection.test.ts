/*
 * Which nodes a bridge or a firewall rule is on: label selectors, the three
 * ways the forms say it (All nodes, Chosen nodes, By label), and the ones
 * the forms keep as written.
 */

import { networkLab } from './fixtures';
import {
  addLabel,
  isEverySelector,
  labelSuggestions,
  nodeInfosOf,
  nodeTargetOf,
  parseLabels,
  selectedNodes,
  selectorMatches,
  selectorOf,
  selectorText,
  targetNodes,
  validateNodeTarget,
  whereText,
  withMode,
} from './nodeSelection';

const infos = nodeInfosOf(networkLab().nodes);
const HOST = 'kubernetes.io/hostname';
const hostIn = (...values: string[]) => ({
  matchExpressions: [{ key: HOST, operator: 'In' as const, values }],
});

describe('selectors', () => {
  it('knows the nodes and their hostnames', () => {
    expect(infos.map(i => [i.name, i.labels[HOST], i.labels.rack])).toEqual([
      ['node-1', 'node-1', 'a'],
      ['node-2', 'node-2', 'a'],
      ['node-3', 'node-3.lab', 'b'],
    ]);
    // A node only the inventory knows has its name as hostname.
    expect(nodeInfosOf([], ['k4all-1'])).toEqual([
      { name: 'k4all-1', labels: { [HOST]: 'k4all-1' } },
    ]);
  });

  it('selects every node when absent or empty', () => {
    expect(isEverySelector(undefined)).toBe(true);
    expect(isEverySelector({})).toBe(true);
    expect(isEverySelector({ matchLabels: {}, matchExpressions: [] })).toBe(true);
    expect(selectedNodes(undefined, infos)).toEqual(['node-1', 'node-2', 'node-3']);
  });

  it('matches labels and the four operators', () => {
    const labels = { rack: 'a', gpu: '' };
    expect(selectorMatches({ matchLabels: { rack: 'a' } }, labels)).toBe(true);
    expect(selectorMatches({ matchLabels: { rack: 'b' } }, labels)).toBe(false);
    const expr = (operator: 'In' | 'NotIn' | 'Exists' | 'DoesNotExist', key = 'rack') => ({
      matchExpressions: [{ key, operator, values: ['a'] }],
    });
    expect(selectorMatches(expr('In'), labels)).toBe(true);
    expect(selectorMatches(expr('NotIn'), labels)).toBe(false);
    expect(selectorMatches(expr('NotIn', 'zone'), labels)).toBe(true);
    expect(selectorMatches(expr('Exists', 'gpu'), labels)).toBe(true);
    expect(selectorMatches(expr('DoesNotExist', 'gpu'), labels)).toBe(false);
    // A plain map, as the API took before LabelSelector, reads as matchLabels.
    expect(selectedNodes({ rack: 'b' } as never, infos)).toEqual(['node-3']);
  });

  it('says a selector the way kubectl does', () => {
    expect(
      selectorText({
        matchLabels: { rack: 'a', 'node-role.kubernetes.io/worker': '' },
        matchExpressions: [
          { key: 'zone', operator: 'In', values: ['x', 'y'] },
          { key: 'gpu', operator: 'DoesNotExist' },
        ],
      })
    ).toBe('node-role.kubernetes.io/worker, rack=a, zone in (x, y), !gpu');
  });
});

describe('labels as text', () => {
  it('reads key=value and bare keys, and refuses what is not a label', () => {
    expect(parseLabels('rack=a, node-role.kubernetes.io/worker')).toEqual({
      rack: 'a',
      'node-role.kubernetes.io/worker': '',
    });
    expect(parseLabels('')).toEqual({});
    for (const bad of ['=a', 'rack=a=b', 'rack!=1', 'rack=-x']) {
      expect([bad, parseLabels(bad)]).toEqual([bad, null]);
    }
    expect(addLabel('rack=a', 'zone=x')).toBe('rack=a, zone=x');
    expect(addLabel('rack=a', 'rack=a')).toBe('rack=a');
  });

  it('suggests the labels some nodes have and others do not', () => {
    expect(labelSuggestions(infos)).toEqual([
      'node-role.kubernetes.io/control-plane',
      'rack=a',
      'node-role.kubernetes.io/worker',
      'rack=b',
    ]);
  });
});

describe('the form', () => {
  it('reads the three ways, and keeps anything else as written', () => {
    expect(nodeTargetOf(undefined, infos).mode).toBe('all');
    expect(nodeTargetOf(hostIn('node-3.lab', 'node-1'), infos)).toEqual({
      mode: 'chosen',
      chosen: ['node-3', 'node-1'],
      labels: '',
    });
    expect(nodeTargetOf({ matchLabels: { rack: 'a' } }, infos)).toEqual({
      mode: 'label',
      chosen: [],
      labels: 'rack=a',
    });
    for (const custom of [
      { matchLabels: { rack: 'a' }, ...hostIn('node-1') },
      { matchExpressions: [{ key: 'rack', operator: 'NotIn' as const, values: ['b'] }] },
      { rack: 'a' } as never,
    ]) {
      expect(nodeTargetOf(custom, infos)).toMatchObject({ mode: 'custom', custom });
    }
  });

  it('writes chosen nodes by hostname in node order, and labels as matchLabels', () => {
    expect(
      selectorOf({ mode: 'chosen', chosen: ['node-3', 'node-1', 'gone'], labels: '' }, infos)
    ).toEqual(hostIn('node-1', 'node-3.lab', 'gone'));
    expect(selectorOf({ mode: 'label', chosen: [], labels: 'rack=b' }, infos)).toEqual({
      matchLabels: { rack: 'b' },
    });
    expect(
      selectorOf({ mode: 'all', chosen: ['node-1'], labels: 'rack=b' }, infos)
    ).toBeUndefined();
  });

  it('keeps the selector as written while it selects the same way', () => {
    const base = hostIn('node-3.lab', 'node-1');
    expect(selectorOf(nodeTargetOf(base, infos), infos, base)).toBe(base);
    expect(selectorOf({ mode: 'all', chosen: [], labels: '' }, infos, {})).toEqual({});
    // Another node chosen: written anew.
    expect(
      selectorOf({ mode: 'chosen', chosen: ['node-1', 'node-2'], labels: '' }, infos, base)
    ).toEqual(hostIn('node-1', 'node-2'));
  });

  it('switches mode from the nodes it selects now', () => {
    const byLabel = { mode: 'label' as const, chosen: [], labels: 'rack=a' };
    expect(targetNodes(byLabel, infos)).toEqual(['node-1', 'node-2']);
    expect(withMode(byLabel, 'chosen', infos).chosen).toEqual(['node-1', 'node-2']);
    expect(withMode(byLabel, 'all', infos).labels).toBe('rack=a');
  });

  it('checks what it can, and warns about what matches nothing', () => {
    const v = (target: Parameters<typeof validateNodeTarget>[0]) =>
      validateNodeTarget(target, infos, 'bridge').map(i => [i.severity, i.message]);
    expect(v({ mode: 'chosen', chosen: [], labels: '' })).toEqual([
      ['error', 'Choose at least one node, or choose All nodes.'],
    ]);
    expect(v({ mode: 'chosen', chosen: ['node-1', 'gone'], labels: '' })).toEqual([
      [
        'warning',
        'gone is not in the cluster now: the bridge goes there if a node with that hostname joins.',
      ],
    ]);
    expect(v({ mode: 'chosen', chosen: ['node-1', 'node-2', 'node-3'], labels: '' })[0][0]).toBe(
      'info'
    );
    expect(v({ mode: 'label', chosen: [], labels: '' })[0][1]).toBe(
      'Give at least one node label, or choose All nodes.'
    );
    expect(v({ mode: 'label', chosen: [], labels: 'rack=c' })[0][0]).toBe('warning');
    expect(v({ mode: 'label', chosen: [], labels: 'rack=a' })).toEqual([]);
  });

  it('says where, in words', () => {
    expect(whereText(undefined, infos)).toBe('every node');
    expect(whereText(hostIn('node-1', 'node-3.lab'), infos)).toBe('node-1, node-3');
    expect(whereText({ matchLabels: { rack: 'a' } }, infos)).toBe('nodes with rack=a');
    expect(whereText({ matchExpressions: [{ key: 'gpu', operator: 'Exists' }] }, infos)).toBe(
      'nodes matching gpu'
    );
  });
});
