/*
 * The Firewall tab: ports as text, the rule form and its spec, validation
 * (ports, ranges, subnets, node labels), the summaries, and what the nodes
 * report.
 */

import { networkLab, networkSingleNode } from './fixtures';
import { buildNetworkPatch } from './networkConfirm';
import {
  describeFirewallChange,
  FIREWALL_PRESETS,
  FIREWALL_REASON_VIEW,
  firewallFormOf,
  firewallPhaseView,
  firewallRows,
  firewallSpecOf,
  newFirewallForm,
  nodeFirewalls,
  nodesText,
  parsePorts,
  portsText,
  sourceText,
  validateFirewallForm,
  withSourceMode,
} from './networkFirewall';
import { FIREWALL_REASONS } from './networkTypes';
import { nodeInfosOf } from './nodeSelection';
import { applyOps } from './patch';
import { hasErrors } from './validation';

const lab = networkLab();
const infos = nodeInfosOf(lab.nodes);
const ctx = { rules: ['nfs', 'cairn-ceph-mon'], networks: lab.networks, nodes: infos };
const messages = (issues: { message: string }[]) => issues.map(i => i.message);

describe('ports as text', () => {
  it('reads ports, ranges and protocols; tcp when left out', () => {
    expect(parsePorts('3300, 6789/tcp 6800-7568/TCP,53/udp 9999/sctp')).toEqual({
      ports: [
        { port: 3300, protocol: 'TCP' },
        { port: 6789, protocol: 'TCP' },
        { port: 6800, endPort: 7568, protocol: 'TCP' },
        { port: 53, protocol: 'UDP' },
        { port: 9999, protocol: 'SCTP' },
      ],
      errors: [],
    });
  });

  it('drops repeats and writes a one-port range as a port', () => {
    expect(parsePorts('80, 80/tcp, 80-80').ports).toEqual([{ port: 80, protocol: 'TCP' }]);
    expect(parsePorts('').ports).toEqual([]);
  });

  it('says what it cannot read', () => {
    expect(parsePorts('http, 0, 70000, 90-80, 53/icmp, 1-2-3').errors).toEqual([
      '"http" is not a port: write 6789, 6800-7568 or 53/udp.',
      '"0": a port is a number from 1 to 65535.',
      '"70000": a port is a number from 1 to 65535.',
      '"90-80": a range goes from the lower port to the higher one.',
      '"53/icmp": the protocol is tcp, udp or sctp.',
      '"1-2-3" is not a port: write 6789, 6800-7568 or 53/udp.',
    ]);
    expect(parsePorts('100-70000').errors).toHaveLength(1);
  });

  it('writes them back', () => {
    expect(
      portsText([
        { port: 3300 },
        { port: 6800, endPort: 7568, protocol: 'TCP' },
        { port: 53, protocol: 'UDP' },
      ])
    ).toBe('3300/tcp, 6800-7568/tcp, 53/udp');
    expect(portsText(undefined)).toBe('');
  });

  it('has presets that parse', () => {
    expect(FIREWALL_PRESETS.map(p => p.label)).toEqual([
      'Ceph monitors',
      'Ceph OSDs',
      'NFS',
      'iSCSI',
      'Custom',
    ]);
    for (const p of FIREWALL_PRESETS) {
      expect(parsePorts(p.ports).errors).toEqual([]);
    }
    expect(parsePorts(FIREWALL_PRESETS[0].ports).ports.map(p => p.port)).toEqual([3300, 6789]);
    expect(parsePorts(FIREWALL_PRESETS[1].ports).ports[0]).toEqual({
      port: 6800,
      endPort: 7568,
      protocol: 'TCP',
    });
  });
});

describe('the rule form', () => {
  it('reads a rule and makes its spec again', () => {
    for (const rule of lab.firewallRules) {
      expect(firewallSpecOf(firewallFormOf(rule))).toEqual(rule.spec);
    }
    expect(firewallFormOf(lab.firewallRules[0])).toMatchObject({
      name: 'nfs',
      ports: '2049/tcp',
      sourceMode: 'network',
      network: 'storage',
      where: { mode: 'all' },
    });
    expect(firewallFormOf(lab.firewallRules[1])).toMatchObject({
      sourceMode: 'anywhere',
      where: { mode: 'label', labels: 'node-role.kubernetes.io/control-plane' },
    });
  });

  it('makes the three sources', () => {
    const base = { ...newFirewallForm(), name: 'x', ports: '3260' };
    expect(firewallSpecOf(base)).toEqual({ ports: [{ port: 3260, protocol: 'TCP' }] });
    expect(
      firewallSpecOf({ ...base, sourceMode: 'addresses', sources: '10.0.0.0/8, 192.168.7.5/32' })
        .sources
    ).toEqual(['10.0.0.0/8', '192.168.7.5/32']);
    expect(firewallSpecOf({ ...base, sourceMode: 'network', network: 'storage' }).network).toBe(
      'storage'
    );
    // A network chosen, then addresses: only the addresses (a network would open to its subnet too).
    const switched = withSourceMode(
      withSourceMode({ ...base, network: 'storage' }, 'network'),
      'addresses'
    );
    expect(firewallSpecOf({ ...switched, sources: '10.0.0.0/8' })).toEqual({
      ports: [{ port: 3260, protocol: 'TCP' }],
      sources: ['10.0.0.0/8'],
    });
    expect(
      firewallSpecOf({
        ...base,
        sourceMode: 'addresses',
        sources: '10.0.0.0/8',
        network: 'storage',
      }).network
    ).toBeUndefined();
    // A rule with both (written in YAML) keeps both until another source is chosen.
    const both = {
      metadata: { name: 'both' },
      spec: { ports: [{ port: 22, protocol: 'TCP' }], sources: ['10.0.0.0/8'], network: 'storage' },
    };
    const form = firewallFormOf(both);
    expect(form).toMatchObject({ sourceMode: 'addresses', alsoNetwork: 'storage' });
    expect(firewallSpecOf(form)).toEqual(both.spec);
    expect(firewallSpecOf(withSourceMode(withSourceMode(form, 'anywhere'), 'addresses'))).toEqual({
      ports: [{ port: 22, protocol: 'TCP' }],
      sources: ['10.0.0.0/8'],
    });
    // Addresses typed and then "anywhere" chosen: nothing of them is written.
    expect(firewallSpecOf({ ...base, sources: '10.0.0.0/8', network: 'storage' })).toEqual({
      ports: [{ port: 3260, protocol: 'TCP' }],
    });
    expect(
      firewallSpecOf({ ...base, where: { mode: 'label', chosen: [], labels: 'rack=a, storage' } })
        .nodeSelector
    ).toEqual({ matchLabels: { rack: 'a', storage: '' } });
    // Chosen nodes: their hostname labels (node-3's is node-3.lab).
    expect(
      firewallSpecOf(
        { ...base, where: { mode: 'chosen', chosen: ['node-3', 'node-1'], labels: '' } },
        undefined,
        infos
      ).nodeSelector
    ).toEqual({
      matchExpressions: [
        { key: 'kubernetes.io/hostname', operator: 'In', values: ['node-1', 'node-3.lab'] },
      ],
    });
  });

  it('sends a JSON Patch that leaves no key of the old selector', () => {
    const rule = {
      metadata: { name: 'r', generation: 2 },
      spec: {
        ports: [{ port: 80 }],
        nodeSelector: {
          matchExpressions: [
            { key: 'kubernetes.io/hostname', operator: 'In' as const, values: ['node-1'] },
          ],
        },
      },
    };
    for (const where of [
      { mode: 'label' as const, chosen: [], labels: 'rack=a' },
      { mode: 'all' as const, chosen: [], labels: '' },
    ]) {
      const spec = firewallSpecOf({ ...firewallFormOf(rule, infos), where }, rule.spec, infos);
      expect(applyOps(rule, buildNetworkPatch(rule, spec, null)).spec).toEqual(spec);
    }
  });

  it('keeps a node selector it cannot show, and round-trips the ones it can', () => {
    const custom = {
      matchExpressions: [{ key: 'zone', operator: 'NotIn' as const, values: ['x'] }],
    };
    for (const nodeSelector of [
      undefined,
      custom,
      { matchLabels: { rack: 'a' } },
      {
        matchExpressions: [
          { key: 'kubernetes.io/hostname', operator: 'In' as const, values: ['node-3.lab'] },
        ],
      },
    ]) {
      const rule = { metadata: { name: 'r' }, spec: { ports: [{ port: 80 }], nodeSelector } };
      const form = firewallFormOf(rule, infos);
      expect(firewallSpecOf(form, rule.spec, infos).nodeSelector).toEqual(nodeSelector);
    }
    expect(
      firewallFormOf({ metadata: { name: 'r' }, spec: { ports: [], nodeSelector: custom } }, infos)
        .where
    ).toMatchObject({ mode: 'custom', custom });
  });

  it('accepts a complete rule, with a warning when it opens to anywhere', () => {
    const open = validateFirewallForm({ ...newFirewallForm(), name: 'iscsi', ports: '3260' }, ctx);
    expect(hasErrors(open)).toBe(false);
    expect(messages(open)).toEqual(['The ports open to every address that can reach the nodes.']);
    expect(
      validateFirewallForm(
        {
          ...newFirewallForm(),
          name: 'iscsi',
          ports: '3260',
          sourceMode: 'network',
          network: 'storage',
        },
        ctx
      )
    ).toEqual([]);
  });

  it('refuses names, ports, subnets and labels it cannot use', () => {
    expect(
      messages(
        validateFirewallForm(
          {
            ...newFirewallForm(),
            name: 'nfs',
            ports: '',
            sourceMode: 'addresses',
            sources: '192.168.7.0, 10.0.0.0/33',
            where: { mode: 'label', chosen: [], labels: 'rack = a = b' },
          },
          ctx
        )
      )
    ).toEqual([
      'There is a rule named nfs already.',
      'Give at least one port to open.',
      '"192.168.7.0" is not a subnet: write it as 192.168.7.0/24 (one address: /32).',
      '"10.0.0.0/33" is not a subnet: write it as 192.168.7.0/24 (one address: /32).',
      'Write node labels as key=value, separated by commas.',
    ]);
    expect(
      messages(validateFirewallForm({ ...newFirewallForm(), name: 'Bad_Name', ports: '80' }, ctx))
    ).toContain(
      'Use lowercase letters, digits, "-" and "."; start and end with a letter or a digit.'
    );
    expect(
      messages(
        validateFirewallForm(
          { ...newFirewallForm(), name: 'a', ports: '80', sourceMode: 'addresses' },
          ctx
        )
      )
    ).toContain('Give at least one subnet such as 192.168.7.0/24, or open to anywhere.');
  });

  it('refuses a network that has no CIDR, or does not exist', () => {
    const noCidr = { ...ctx, networks: [{ metadata: { name: 'lab' }, spec: { bridge: 'br0' } }] };
    const form = { ...newFirewallForm(), name: 'a', ports: '80', sourceMode: 'network' as const };
    expect(messages(validateFirewallForm({ ...form, network: 'lab' }, noCidr))[0]).toMatch(
      /lab has no CIDR/
    );
    expect(messages(validateFirewallForm({ ...form, network: 'nope' }, ctx))).toEqual([
      'There is no network named nope.',
    ]);
    expect(messages(validateFirewallForm(form, ctx))).toEqual([
      'Choose the network the ports open to.',
    ]);
  });

  it('keeps its own name when editing', () => {
    expect(
      hasErrors(
        validateFirewallForm(firewallFormOf(lab.firewallRules[0]), { ...ctx, editing: 'nfs' })
      )
    ).toBe(false);
  });

  it('wants at least one chosen node', () => {
    const form = {
      ...newFirewallForm(),
      name: 'a',
      ports: '80',
      sourceMode: 'network' as const,
      network: 'storage',
    };
    expect(
      messages(
        validateFirewallForm({ ...form, where: { mode: 'chosen', chosen: [], labels: '' } }, ctx)
      )
    ).toEqual(['Choose at least one node, or choose All nodes.']);
    expect(
      validateFirewallForm(
        { ...form, where: { mode: 'chosen', chosen: ['node-2'], labels: '' } },
        ctx
      )
    ).toEqual([]);
  });
});

describe('summaries', () => {
  it('says where from and on which nodes', () => {
    expect(sourceText({ ports: [] })).toBe('from anywhere');
    expect(sourceText({ ports: [], network: 'storage' }, lab.networks)).toBe(
      'from storage (192.168.20.0/24)'
    );
    expect(sourceText({ ports: [], network: 'gone', sources: ['10.0.0.0/8'] }, lab.networks)).toBe(
      'from 10.0.0.0/8, network gone'
    );
    expect(nodesText({ ports: [] })).toBe('every node');
    expect(nodesText({ ports: [], nodeSelector: { matchLabels: { rack: 'a' } } })).toBe(
      'nodes with rack=a'
    );
    expect(
      nodesText(
        {
          ports: [],
          nodeSelector: {
            matchExpressions: [
              { key: 'kubernetes.io/hostname', operator: 'In', values: ['node-1', 'node-3.lab'] },
            ],
          },
        },
        infos
      )
    ).toBe('node-1, node-3');
  });

  it('makes the rows, with the console that owns a rule', () => {
    const rows = firewallRows(lab.firewallRules, lab.networks);
    expect(rows.map(r => [r.name, r.ports, r.source, r.nodes, r.owner, r.progress])).toEqual([
      [
        'cairn-ceph-mon',
        '3300/tcp, 6789/tcp',
        'from anywhere',
        'nodes with node-role.kubernetes.io/control-plane',
        'cairn',
        '2/2 nodes',
      ],
      ['nfs', '2049/tcp', 'from storage (192.168.20.0/24)', 'every node', undefined, '3/3 nodes'],
    ]);
    expect(rows[0].view).toEqual({ tone: 'success', label: 'Open', busy: false });
  });

  it('reads a rule on nodes without firewalld as not enforced, not as an error', () => {
    const rows = firewallRows(
      [
        {
          metadata: { name: 'nfs' },
          spec: { ports: [{ port: 2049 }] },
          status: {
            phase: 'Ready',
            nodes: [
              {
                name: 'k4all-1',
                phase: 'NotEnforced',
                message: 'firewalld is not running on this node: every port is open',
              },
            ],
          },
        },
      ],
      []
    );
    expect(rows[0].view).toEqual({ tone: 'neutral', label: 'Not enforced', busy: false });
    expect(rows[0].progress).toBe('firewalld is not running on 1 node');
    expect(rows[0].failed).toEqual([]);
    expect(firewallPhaseView('Failed').tone).toBe('error');
    expect(firewallPhaseView(undefined).label).toBe('Pending');
  });

  it("covers every reason of the operator's enum, and keeps each node's", () => {
    // FirewallNodeReasons, api/v1alpha1/firewall_types.go.
    const operator =
      'OutsideSelector;NotReady;Unread;ReadFailed;NotEnforced;Applying;NotPermanent;WaitsForTurn;CheckFailed;Unchecked;Unsaved;Busy;Refused'.split(
        ';'
      );
    expect(Object.values(FIREWALL_REASONS).sort()).toEqual([...operator].sort());
    expect(Object.keys(FIREWALL_REASON_VIEW).sort()).toEqual([...operator].sort());
    const [row] = firewallRows(
      [
        {
          metadata: { name: 'x' },
          spec: { ports: [{ port: 1 }] },
          status: {
            nodes: [
              { name: 'a', phase: 'Skipped', reason: 'OutsideSelector' },
              { name: 'b', phase: 'Failed', reason: 'Refused', message: 'refused' },
              { name: 'c', phase: 'Pending', reason: 'NotReady', message: 'not ready' },
              { name: 'd', phase: 'Pending', message: 'an older operator' },
            ],
          },
        },
      ],
      []
    );
    expect(row.failed).toEqual([{ node: 'b', reason: 'Refused', message: 'refused' }]);
    expect(row.notes).toEqual([
      { node: 'c', reason: 'NotReady', message: 'not ready' },
      { node: 'd', message: 'an older operator' },
    ]);
  });

  it('counts mixed nodes and keeps failures', () => {
    const rows = firewallRows(
      [
        {
          metadata: { name: 'x' },
          spec: { ports: [{ port: 1 }] },
          status: {
            phase: 'Failed',
            nodes: [
              { name: 'a', phase: 'Ready' },
              { name: 'b', phase: 'Failed', message: 'firewall-cmd: INVALID_PORT' },
              { name: 'c', phase: 'NotEnforced' },
            ],
          },
        },
      ],
      []
    );
    expect(rows[0].progress).toBe('1/2 nodes, not enforced on 1');
    expect(rows[0].failed).toEqual([{ node: 'b', message: 'firewall-cmd: INVALID_PORT' }]);
  });

  it('says what each node reports', () => {
    const nodes = nodeFirewalls(lab.nodeConfigs);
    expect(nodes.map(n => [n.node, n.running])).toEqual([
      ['node-1', true],
      ['node-2', true],
      ['node-3', true],
    ]);
    expect(nodes[0].text).toBe('firewalld is running, default zone public');
    expect(nodeFirewalls(networkSingleNode().nodeConfigs)[0]).toMatchObject({
      running: false,
      text: 'firewalld is not running: every port is open',
    });
    expect(nodeFirewalls([{ metadata: { name: 'old' } }])[0]).toMatchObject({
      running: null,
      text: 'The node has not reported its firewall yet',
    });
  });

  it('describes a change for the review', () => {
    const nfs = lab.firewallRules[0];
    expect(describeFirewallChange('nfs', undefined, nfs.spec!, lab.networks)).toEqual([
      {
        key: 'rule',
        label: 'New rule nfs',
        from: 'none',
        to: '2049/tcp from storage (192.168.20.0/24)',
        severity: 'info',
        consequence: 'The ports open on every node. Nothing else of the firewall changes.',
      },
      {
        key: 'description',
        label: 'Description',
        from: 'not set',
        to: 'NFS exports of the nodes',
        severity: 'info',
        consequence: undefined,
      },
    ]);
    const changed = describeFirewallChange(
      'nfs',
      nfs.spec,
      { ...nfs.spec!, ports: [{ port: 2049 }, { port: 111, protocol: 'UDP' }], network: undefined },
      lab.networks
    );
    expect(changed.map(i => [i.label, i.from, i.to])).toEqual([
      ['Ports', '2049/tcp', '2049/tcp, 111/udp'],
      ['Open to', 'from storage (192.168.20.0/24)', 'from anywhere'],
    ]);
  });
});
