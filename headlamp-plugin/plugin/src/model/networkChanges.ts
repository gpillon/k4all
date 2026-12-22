/*
 * The change list of the review: what a bridge or network create or
 * change does, item by item.
 */

import { ChangeItem, formatValue } from './changes';
import { uplinkText, vlanText, wantedAttachments } from './network';
import { BridgeNodeStep, NodeStepKind, Risk } from './networkRisk';
import { ClusterNetworkSpec, NetworkBridgeSpec } from './networkTypes';
import { NodeInfo } from './nodeSelection';
import { jsonEqual } from './objects';

// ---------------------------------------------------------------- changes

function item(
  key: string,
  label: string,
  from: unknown,
  to: unknown,
  consequence?: string,
  severity: ChangeItem['severity'] = 'info'
): ChangeItem | null {
  if (jsonEqual(from, to)) {
    return null;
  }
  return {
    key,
    label,
    from: formatValue(from),
    to: formatValue(to),
    severity,
    consequence,
  };
}

function uplinksText(name: string, spec: NetworkBridgeSpec | undefined): string | undefined {
  if (!spec) {
    return undefined;
  }
  return [
    uplinkText(name, spec.uplink),
    ...(spec.nodes ?? []).map(n => `${n.name}: ${uplinkText(name, n.uplink)}`),
  ].join('; ');
}

/** "every node", or "node-1, node-2 (2 of 3 nodes)". */
function nodesCountText(on: string[], total: number): string {
  if (on.length === total && total > 0) {
    return total === 1 ? 'the node' : `every node (${total})`;
  }
  if (on.length === 0) {
    return 'no node';
  }
  return `${on.join(', ')} (${on.length} of ${total} nodes)`;
}

/**
 * What a bridge create or change does, for the review. With the nodes, it
 * says where the bridge goes and which nodes it leaves; the node by node
 * plan (bridgeNodePlan) is shown next to it.
 */
export function describeBridgeChange(
  name: string,
  before: NetworkBridgeSpec | undefined,
  after: NetworkBridgeSpec,
  risk: Risk,
  ctx?: { nodes: NodeInfo[]; plan: BridgeNodeStep[] }
): ChangeItem[] {
  const out: (ChangeItem | null)[] = [];
  const severity: ChangeItem['severity'] = risk.risky ? 'warning' : 'info';
  const plan = ctx?.plan ?? [];
  const on = (kinds: NodeStepKind[]) => plan.filter(p => kinds.includes(p.kind)).map(p => p.node);
  const total = ctx?.nodes.length ?? 0;
  const where =
    !ctx || on(['new']).length === total
      ? 'on every node'
      : `on ${on(['new']).join(', ') || 'no node'}`;
  if (!before) {
    out.push({
      key: 'bridge',
      label: `New bridge ${name}`,
      from: 'none',
      to: uplinksText(name, after)!,
      severity,
      consequence: after.uplink?.defaultRoute
        ? `An OVS bridge is made ${where}. The node's main address, routes and DNS move from its main interface onto the bridge; the node keeps its address.`
        : (after.uplink?.interfaces ?? []).length > 1 ||
          after.nodes?.some(n => (n.uplink.interfaces ?? []).length > 1)
        ? `An OVS bridge is made ${where}, with a bond of the chosen NICs as its uplink.`
        : after.uplink || after.nodes
        ? `An OVS bridge is made ${where}, with the chosen NIC as its uplink.`
        : `An OVS bridge with no uplink is made ${where}: a network inside each node.`,
    });
    if (ctx) {
      const untouched = on(['untouched']);
      out.push({
        key: 'nodes',
        label: 'Nodes',
        from: 'none',
        to: nodesCountText(on(['new']), total),
        severity: 'info',
        consequence:
          untouched.length > 0
            ? `${untouched.join(', ')} ${untouched.length === 1 ? 'is' : 'are'} not touched.`
            : undefined,
      });
    }
  } else {
    if (ctx && !jsonEqual(before.nodeSelector ?? null, after.nodeSelector ?? null)) {
      const added = on(['new']);
      const removed = on(['remove']);
      const was = plan.filter(p => p.kind !== 'new' && p.kind !== 'untouched').map(p => p.node);
      const now = plan.filter(p => p.kind !== 'remove' && p.kind !== 'untouched').map(p => p.node);
      out.push({
        key: 'nodes',
        label: 'Nodes',
        from: nodesCountText(was, total),
        to: nodesCountText(now, total),
        severity: removed.length > 0 ? 'warning' : 'info',
        consequence:
          [
            added.length > 0 ? `The bridge is made on ${added.join(', ')}.` : '',
            removed.length > 0
              ? `It is removed from ${removed.join(', ')}, and the networks on it leave ${
                  removed.length === 1 ? 'that node' : 'those nodes'
                }.`
              : '',
          ]
            .filter(Boolean)
            .join(' ') || 'The same nodes, selected another way.',
      });
    }
    for (const step of plan.filter(p => p.kind === 'remove' && p.lost.length > 0)) {
      out.push({
        key: `lost:${step.node}`,
        label: `${step.node} loses node addresses`,
        from: step.lost.join(', '),
        to: 'none',
        severity: 'warning',
        consequence: `The networks of the bridge leave ${step.node} with it. Whatever uses these addresses there (storage, migrations) stops on that node.`,
      });
    }
    out.push(
      item(
        'uplink',
        'Uplink',
        uplinksText(name, before),
        uplinksText(name, after),
        'The bridge is rebuilt on its new uplink, one node at a time. Traffic on its networks stops on a node while it changes.',
        'warning'
      )
    );
  }
  out.push(
    item(
      'mtu',
      'MTU',
      before?.mtu,
      after.mtu,
      before ? 'Set on the bridge and on its uplink.' : undefined
    )
  );
  out.push(item('description', 'Description', before?.description, after.description));
  return out.filter((i): i is ChangeItem => i !== null);
}

function nodeAccessText(spec: ClusterNetworkSpec | undefined): string | undefined {
  const access = spec?.nodeAccess;
  if (!access) {
    return undefined;
  }
  if (access.mode === 'DHCP') {
    return 'DHCP';
  }
  return (access.addresses ?? []).map(a => `${a.node} ${a.address}`).join(', ') || 'static';
}

function workloadText(name: string, spec: ClusterNetworkSpec | undefined): string | undefined {
  return wantedAttachments(name, spec).join(', ') || undefined;
}

/** What a network create or change does, for the review. */
export function describeNetworkChange(
  name: string,
  before: ClusterNetworkSpec | undefined,
  after: ClusterNetworkSpec,
  risk: Risk
): ChangeItem[] {
  const out: (ChangeItem | null)[] = [];
  if (!before) {
    out.push({
      key: 'network',
      label: `New network ${name}`,
      from: 'none',
      to: `${vlanText(after.vlan)} on ${after.bridge}`,
      severity: risk.risky ? 'warning' : 'info',
      consequence: 'The bridge and its other networks are not changed.',
    });
  } else {
    out.push(
      item(
        'vlan',
        'VLAN',
        vlanText(before.vlan),
        vlanText(after.vlan),
        'The node interfaces and the attachments move to the other VLAN. VMs and pods on the network keep their old VLAN until they restart.',
        'warning'
      )
    );
  }
  out.push(item('cidr', 'Subnet', before?.cidr, after.cidr));
  out.push(
    item(
      'gateway',
      'Gateway',
      before?.gateway,
      after.gateway,
      "Used by tests and attachments. It never becomes a node's default route."
    )
  );
  out.push(item('mtu', 'MTU', before?.mtu, after.mtu));
  out.push(
    item('roles', 'Roles', before?.roles, after.roles, 'Consoles look a network up by its role.')
  );
  out.push(
    item(
      'nodeAccess',
      'Node access',
      nodeAccessText(before) ?? 'none',
      nodeAccessText(after) ?? 'none',
      after.nodeAccess
        ? 'Each node gets an interface on the network with this address. It carries no default route and no DNS.'
        : "The nodes' interfaces on the network are removed.",
      before?.nodeAccess && !after.nodeAccess ? 'warning' : 'info'
    )
  );
  out.push(
    item(
      'workloadAccess',
      'VMs and pods',
      workloadText(name, before) ?? 'no access',
      workloadText(name, after) ?? 'no access',
      after.workloadAccess?.enabled
        ? 'A NetworkAttachmentDefinition is made in each namespace.'
        : 'The NetworkAttachmentDefinitions are deleted. VMs and pods that use them keep running, and cannot start again.',
      before?.workloadAccess?.enabled && !after.workloadAccess?.enabled ? 'warning' : 'info'
    )
  );
  out.push(item('description', 'Description', before?.description, after.description));
  return out.filter((i): i is ChangeItem => i !== null);
}
