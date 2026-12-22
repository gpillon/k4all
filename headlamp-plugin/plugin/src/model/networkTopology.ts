/*
 * The topology view of the Network page, as data: per node, the elements
 * (NICs, bonds, bridges, networks, and who uses a network) in five columns
 * from the wire to the workloads, the lines between them, and where each
 * box goes. The layout is plain arithmetic on rows and columns, so the
 * drawing is the same on every render and can be tested without a browser.
 */

import {
  attachmentNames,
  bondModeText,
  bridgeCarriesAddress,
  carriesManagement,
  confirmStateOf,
  effectiveUplink,
  ElementState,
  isFreeNic,
  isMainInterface,
  neighborText,
  NodeInventory,
  PhaseView,
  phaseView,
  phaseViewOf,
  speedText,
  vlanText,
} from './network';
import { ClusterNetworkObject, LEGACY_BRIDGE_NAME, NetworkBridgeObject } from './networkTypes';
import { labelsFor, natural, NodeInfo, selectorMatches } from './nodeSelection';
import { NodeInterface } from './types';

export type ElementKind = 'nic' | 'bond' | 'bridge' | 'network' | 'use';

/** Column of each kind, left to right. */
export const COLUMN_OF: Record<ElementKind, number> = {
  nic: 0,
  bond: 1,
  bridge: 2,
  network: 3,
  use: 4,
};

export const COLUMN_TITLES = ['NICs', 'Bond', 'Bridge', 'Networks', 'Used by'];

export interface TopoElement {
  /** Unique in its node: "<kind>:<name>". */
  id: string;
  kind: ElementKind;
  /** First line of the box. */
  name: string;
  /** Second line. */
  detail: string;
  view: PhaseView;
  /** The node reaches the cluster through it. */
  management?: boolean;
  /** A NIC nothing uses. */
  free?: boolean;
  /** The ClusterNetwork it belongs to: the colour key, the same on every node. */
  network?: string;
  /** The bridge it is, or is on. */
  bridge?: string;
  /** A NetworkBridge describes the bridge. */
  managed?: boolean;
  /** Not on the node yet: the operator has it to do, or failed to. */
  planned?: boolean;
  /** The inventory's facts. */
  iface?: NodeInterface;
  /** nmstate's message when the node failed or rolled back. */
  message?: string;
  /** For a use: "node" or "workloads". */
  use?: 'node' | 'workloads';
}

export interface TopoEdge {
  from: string;
  to: string;
  network?: string;
  planned?: boolean;
}

export interface NodeTopology {
  node: string;
  elements: TopoElement[];
  edges: TopoEdge[];
  /** "4 NICs, 1 free · 2 bridges · 3 networks". */
  summary: string;
  /** The state that most needs attention on the node. */
  worst: ElementState;
  /** Equal for nodes whose drawing is the same but for addresses and MACs. */
  signature: string;
}

function nicDetail(i: NodeInterface): string {
  const parts = [i.state === 'up' ? speedText(i.speedMbps) || 'up' : 'no link'];
  const neighbor = neighborText(i.neighbor);
  if (neighbor) {
    parts.push(neighbor);
  } else if (i.mac) {
    parts.push(i.mac);
  }
  return parts.join(' · ');
}

/**
 * One node's elements and lines, from its inventory and the bridges and
 * networks. labels: the node's, for the bridges' node selectors (absent:
 * every bridge concerns the node).
 */
export function buildNodeTopology(
  inv: NodeInventory,
  bridges: NetworkBridgeObject[],
  networks: ClusterNetworkObject[],
  labels?: Record<string, string>
): NodeTopology {
  const elements: TopoElement[] = [];
  const edges: TopoEdge[] = [];
  // A bridge and its internal port share a name: the bridge is the one ports hang under.
  const byName = new Map<string, NodeInterface>();
  for (const i of inv.interfaces) {
    if (i.type !== 'ovs-interface' || !byName.has(i.name)) {
      byName.set(i.name, i);
    }
  }
  for (const i of inv.interfaces) {
    if (i.type !== 'ovs-interface') {
      byName.set(i.name, i);
    }
  }
  const marked = (i: NodeInterface) => isMainInterface(inv, i);
  const idOf = (i: NodeInterface): string | null => {
    switch (i.type) {
      case 'ethernet':
        return `nic:${i.name}`;
      case 'bond':
        return `bond:${i.name}`;
      case 'ovs-bridge':
      case 'linux-bridge':
        return `bridge:${i.name}`;
      case 'vlan':
        return i.controller ? `bond:${i.name}` : `network:if:${i.name}`;
      default:
        return null;
    }
  };
  const addUse = (from: string, address: string, opts: Partial<TopoElement> = {}) => {
    const id = `use:${from}`;
    elements.push({
      id,
      kind: 'use',
      name: opts.management ? 'Main address' : 'Node address',
      detail: address,
      view: phaseViewOf('up'),
      use: 'node',
      ...opts,
    });
    edges.push({ from, to: id, network: opts.network });
  };

  // NICs, bonds, and VLAN interfaces.
  for (const i of [...inv.interfaces].sort((a, b) => natural(a.name, b.name))) {
    if (i.type === 'ethernet') {
      const free = isFreeNic(inv, i);
      elements.push({
        id: `nic:${i.name}`,
        kind: 'nic',
        name: i.name,
        detail: nicDetail(i),
        view: free
          ? phaseViewOf(
              i.state === 'up' ? 'free' : 'down',
              i.state === 'up' ? 'Free' : 'Free, no link'
            )
          : phaseViewOf(i.state === 'up' ? 'up' : 'down'),
        management: carriesManagement(inv, i.name),
        free,
        bridge: i.bridge,
        iface: i,
      });
      if (!i.controller && (i.addresses ?? []).length > 0) {
        addUse(`nic:${i.name}`, i.addresses!.join(', '), { management: marked(i) });
      }
    } else if (i.type === 'bond' || (i.type === 'vlan' && i.controller)) {
      elements.push({
        id: `bond:${i.name}`,
        kind: 'bond',
        name: i.name,
        detail:
          i.type === 'bond'
            ? i.bondMode
              ? bondModeText(i.bondMode)
              : 'bond'
            : `VLAN ${i.vlan ?? '?'}`,
        view: phaseViewOf(i.state === 'up' ? 'up' : 'down'),
        management: carriesManagement(inv, i.name),
        bridge: i.bridge,
        iface: i,
      });
      if (!i.controller && (i.addresses ?? []).length > 0) {
        addUse(`bond:${i.name}`, i.addresses!.join(', '), { management: marked(i) });
      }
    } else if (i.type === 'vlan') {
      const id = `network:if:${i.name}`;
      elements.push({
        id,
        kind: 'network',
        name: i.name,
        detail: `VLAN ${i.vlan ?? '?'} interface, not on a bridge`,
        view: phaseViewOf(i.state === 'up' ? 'up' : 'down'),
        management: marked(i),
        iface: i,
      });
      if ((i.addresses ?? []).length > 0) {
        addUse(id, i.addresses!.join(', '), { management: marked(i) });
      }
    }
  }

  // Bridges: the ones the node has, then the ones it should get.
  const bridgeObjects = new Map(bridges.map(b => [b.metadata.name, b]));
  const onNode = new Set<string>();
  for (const i of inv.interfaces) {
    if (i.type !== 'ovs-bridge' && i.type !== 'linux-bridge') {
      continue;
    }
    onNode.add(i.name);
    const obj = bridgeObjects.get(i.name);
    const status = obj?.status?.nodes?.find(n => n.name === inv.node);
    const view =
      i.type === 'linux-bridge'
        ? phaseViewOf('adopted', 'Linux bridge')
        : obj
        ? phaseView(status?.phase ?? obj.status?.phase, confirmStateOf(obj, status))
        : phaseViewOf('adopted', i.name === LEGACY_BRIDGE_NAME ? 'Adopted (legacy)' : 'Adopted');
    elements.push({
      id: `bridge:${i.name}`,
      kind: 'bridge',
      name: i.name,
      detail: [
        i.type === 'linux-bridge' ? 'not managed here' : 'OVS bridge',
        i.mtu ? `MTU ${i.mtu}` : '',
      ]
        .filter(Boolean)
        .join(' · '),
      view,
      bridge: i.name,
      managed: !!obj,
      management: bridgeCarriesAddress(inv, i.name),
      iface: i,
      message: status?.message,
    });
  }
  for (const obj of bridges) {
    const name = obj.metadata.name;
    if (onNode.has(name)) {
      continue;
    }
    const status = obj.status?.nodes?.find(n => n.name === inv.node);
    // Not for this node: its selector leaves the node out, or the operator says so.
    if (
      status?.phase === 'Skipped' ||
      (labels && !status && !selectorMatches(obj.spec?.nodeSelector, labels))
    ) {
      continue;
    }
    onNode.add(name);
    const view = phaseView(status?.phase ?? obj.status?.phase, confirmStateOf(obj, status));
    elements.push({
      id: `bridge:${name}`,
      kind: 'bridge',
      name,
      detail: 'not on the node yet',
      view: view.state === 'up' ? phaseViewOf('pending') : view,
      bridge: name,
      managed: true,
      planned: true,
      message: status?.message ?? obj.status?.message,
    });
    const uplink = effectiveUplink(obj, inv.node);
    const nics = uplink?.defaultRoute
      ? inv.defaultRouteInterface
        ? [inv.defaultRouteInterface]
        : []
      : status?.uplink ?? uplink?.interfaces ?? [];
    for (const nic of nics) {
      const iface = byName.get(nic);
      const from = iface ? idOf(iface) : null;
      if (from && !iface!.controller) {
        edges.push({ from, to: `bridge:${name}`, planned: true });
      }
    }
  }

  // Ports under their bond or bridge.
  for (const i of inv.interfaces) {
    const from = idOf(i);
    const controller = i.controller ? byName.get(i.controller) : undefined;
    const to = controller ? idOf(controller) : null;
    if (from && to && from !== to && !from.startsWith('bridge:')) {
      edges.push({ from, to });
    }
    if (i.type === 'vlan' && i.baseInterface) {
      const base = byName.get(i.baseInterface);
      const baseId = base ? idOf(base) : null;
      if (baseId && from) {
        edges.push({ from: baseId, to: from });
      }
    }
  }

  // The networks of each bridge, then the bridge's own ports with an address.
  const claimed = new Set<string>();
  for (const net of [...networks].sort(
    (a, b) => (a.spec?.vlan ?? 0) - (b.spec?.vlan ?? 0) || natural(a.metadata.name, b.metadata.name)
  )) {
    const name = net.metadata.name;
    const bridge = net.spec?.bridge ?? '';
    if (!onNode.has(bridge)) {
      continue;
    }
    const status = net.status?.nodes?.find(n => n.name === inv.node);
    if (status?.phase === 'Skipped') {
      continue;
    }
    const port = inv.interfaces.find(
      i =>
        i.network === name || (!!net.status?.interfaceName && i.name === net.status.interfaceName)
    );
    if (port) {
      claimed.add(port.name);
    }
    const id = `network:${name}`;
    elements.push({
      id,
      kind: 'network',
      name,
      detail: [vlanText(net.spec?.vlan), net.spec?.cidr].filter(Boolean).join(' · '),
      view: phaseView(status?.phase ?? net.status?.phase, confirmStateOf(net, status)),
      network: name,
      bridge,
      managed: true,
      management: !!port && marked(port),
      iface: port,
      message: status?.message,
    });
    edges.push({ from: `bridge:${bridge}`, to: id, network: name });
    const wanted = net.spec?.nodeAccess;
    const address =
      status?.address ||
      port?.addresses?.join(', ') ||
      wanted?.addresses?.find(a => a.node === inv.node)?.address ||
      (wanted?.mode === 'DHCP' ? 'DHCP' : '');
    if (wanted && address) {
      const has = !!status?.address || (port?.addresses ?? []).length > 0;
      elements.push({
        id: `use:${id}:node`,
        kind: 'use',
        name: 'Node address',
        detail: has ? address : `${address} (not set yet)`,
        view: has ? phaseViewOf('up') : phaseViewOf('pending'),
        network: name,
        use: 'node',
        management: !!port && marked(port),
      });
      edges.push({ from: id, to: `use:${id}:node`, network: name });
    }
    const attachments = attachmentNames(net);
    if (attachments.length > 0) {
      const made = (net.status?.attachments ?? []).length > 0;
      elements.push({
        id: `use:${id}:workloads`,
        kind: 'use',
        name: 'VMs and pods',
        detail: attachments.join(', '),
        view: made ? phaseViewOf('up') : phaseViewOf('pending', 'Waiting for the attachment'),
        network: name,
        use: 'workloads',
      });
      edges.push({ from: id, to: `use:${id}:workloads`, network: name });
    }
  }
  for (const i of [...inv.interfaces].sort((a, b) => natural(a.name, b.name))) {
    const isPort = i.type === 'ovs-interface' && !!i.controller && onNode.has(i.controller);
    const isBridgeAddress =
      (i.type === 'ovs-bridge' || i.type === 'linux-bridge') && (i.addresses ?? []).length > 0;
    if ((!isPort && !isBridgeAddress) || claimed.has(i.name) || (i.addresses ?? []).length === 0) {
      continue;
    }
    const bridge = isPort ? i.controller! : i.name;
    const id = `network:port:${i.name}`;
    if (elements.some(e => e.id === id)) {
      continue;
    }
    elements.push({
      id,
      kind: 'network',
      name: isPort && i.name !== bridge ? i.name : 'Node port',
      detail: `${vlanText(i.vlan)} · the bridge's own port`,
      view: phaseViewOf(i.state === 'up' ? 'up' : 'down'),
      bridge,
      management: marked(i),
      iface: i,
    });
    edges.push({ from: `bridge:${bridge}`, to: id });
    addUse(id, i.addresses!.join(', '), { management: marked(i) });
  }

  const nics = elements.filter(e => e.kind === 'nic');
  const free = nics.filter(e => e.free).length;
  const nBridges = elements.filter(e => e.kind === 'bridge').length;
  const nNetworks = elements.filter(e => e.kind === 'network' && e.network).length;
  const plural = (n: number, one: string) => `${n} ${one}${n === 1 ? '' : 's'}`;
  const summary = [
    plural(nics.length, 'NIC') + (free ? `, ${free} free` : ''),
    plural(nBridges, 'bridge'),
    plural(nNetworks, 'network'),
  ].join(' · ');

  const order: ElementState[] = ['failed', 'rolledBack', 'waiting', 'applying', 'pending'];
  const states = elements.filter(e => e.kind !== 'use' && e.kind !== 'nic').map(e => e.view.state);
  const worst = order.find(s => states.includes(s)) ?? 'up';

  const signature = JSON.stringify([
    elements
      .filter(e => e.kind !== 'use' || e.use === 'workloads')
      .map(e => [e.id, e.view.state, e.kind === 'nic' ? e.iface?.state : '', !!e.management])
      .sort(),
    edges.map(e => `${e.from}>${e.to}`).sort(),
  ]);

  return { node: inv.node, elements, edges, summary, worst, signature };
}

export function buildTopology(
  inventory: NodeInventory[],
  bridges: NetworkBridgeObject[],
  networks: ClusterNetworkObject[],
  nodes?: NodeInfo[]
): NodeTopology[] {
  return inventory.map(inv =>
    buildNodeTopology(inv, bridges, networks, nodes ? labelsFor(inv.node, nodes) : undefined)
  );
}

/**
 * For each node, the earlier node it is drawn the same as (null for the
 * first of its kind): what a cluster of identical servers collapses on.
 */
export function sameAs(topologies: NodeTopology[]): Record<string, string | null> {
  const first = new Map<string, string>();
  const out: Record<string, string | null> = {};
  for (const t of topologies) {
    const twin = first.get(t.signature);
    out[t.node] = twin ?? null;
    if (!twin) {
      first.set(t.signature, t.node);
    }
  }
  return out;
}

// -------------------------------------------------------------- highlight

/**
 * The elements on the path of one element: everything between the wire and
 * the workloads that goes through it.
 */
export function pathOf(topology: NodeTopology, id: string): Set<string> {
  const out = new Set<string>([id]);
  const walk = (start: string, forward: boolean) => {
    const queue = [start];
    while (queue.length) {
      const cur = queue.pop()!;
      for (const e of topology.edges) {
        const next = forward ? (e.from === cur ? e.to : null) : e.to === cur ? e.from : null;
        if (next && !out.has(next)) {
          out.add(next);
          queue.push(next);
        }
      }
    }
  };
  walk(id, true);
  walk(id, false);
  return out;
}

/**
 * What lights up when an element is hovered or focused: its path on its
 * node, and the same network, with its path, on the other nodes.
 */
export function highlightOf(
  topologies: NodeTopology[],
  node: string,
  id: string
): Record<string, Set<string>> {
  const out: Record<string, Set<string>> = {};
  const here = topologies.find(t => t.node === node);
  const element = here?.elements.find(e => e.id === id);
  if (!here || !element) {
    return out;
  }
  out[node] = pathOf(here, id);
  if (element.network) {
    for (const t of topologies) {
      if (t.node === node) {
        continue;
      }
      const twin = t.elements.find(e => e.kind === 'network' && e.network === element.network);
      if (twin) {
        out[t.node] = pathOf(t, twin.id);
      }
    }
  }
  return out;
}

// ----------------------------------------------------------------- layout

export interface LayoutOptions {
  /** One line per box and less air: for many nodes. */
  compact?: boolean;
}

export interface Box {
  x: number;
  y: number;
  w: number;
  h: number;
}

export interface LaidEdge extends TopoEdge {
  /** SVG path from the right side of from to the left side of to. */
  d: string;
}

export interface NodeLayout {
  width: number;
  height: number;
  boxes: Record<string, Box>;
  edges: LaidEdge[];
  /** x and width of each column, for the headings. */
  columns: { x: number; w: number }[];
}

export const LAYOUT = {
  pad: 12,
  columnX: [0, 212, 400, 572, 772],
  /** The NIC column takes a NIC's name of up to 15 characters whole. */
  columnW: [192, 168, 152, 180, 212],
  normal: { boxH: 44, rowH: 54 },
  compact: { boxH: 28, rowH: 36 },
  /** The width of a character of a box's name (monospace, 0.82rem). */
  nameCharW: 7.9,
  /**
   * What a box draws beside its name, in px: the borders (4 + 1), the
   * padding (8 + 6), the kind's icon (20) and the state's (16), and the two
   * gaps (6 each). The MGMT badge is not beside the name: it is on the line
   * below, or on the box's top edge in compact rows.
   */
  boxChrome: 67,
  /** Air between two groups of connected elements. */
  groupGap: 10,
};

interface Group {
  ids: string[];
}

/** Groups of connected elements, in the order they are drawn. */
function groupsOf(topology: NodeTopology): Group[] {
  const index = new Map(topology.elements.map((e, i) => [e.id, i]));
  const parent = new Map<string, string>();
  const find = (id: string): string => {
    let root = id;
    while (parent.get(root) !== root) {
      root = parent.get(root)!;
    }
    parent.set(id, root);
    return root;
  };
  for (const e of topology.elements) {
    parent.set(e.id, e.id);
  }
  for (const edge of topology.edges) {
    if (parent.has(edge.from) && parent.has(edge.to)) {
      parent.set(find(edge.from), find(edge.to));
    }
  }
  const groups = new Map<string, string[]>();
  for (const e of topology.elements) {
    const root = find(e.id);
    groups.set(root, [...(groups.get(root) ?? []), e.id]);
  }
  const byId = new Map(topology.elements.map(e => [e.id, e]));
  const rank = (ids: string[]): [number, string] => {
    const els = ids.map(id => byId.get(id)!);
    const bridge = els.find(e => e.kind === 'bridge');
    const management = els.some(e => e.management);
    const lone = els.length === 1 && els[0].kind === 'nic';
    // The node's own connection first, then the bridges, loose interfaces, free NICs last.
    const tier = management ? 0 : bridge ? 1 : lone ? 3 : 2;
    return [tier, bridge?.name ?? els[0].name];
  };
  return [...groups.values()]
    .map(ids => ({ ids: ids.sort((a, b) => index.get(a)! - index.get(b)!) }))
    .sort((a, b) => {
      const [ta, na] = rank(a.ids);
      const [tb, nb] = rank(b.ids);
      return ta - tb || natural(na, nb);
    });
}

const round = (n: number) => Math.round(n * 100) / 100;

/**
 * Where every box of a node goes. Each group of connected elements takes
 * as many rows as the wider of its two ends: the NICs on the left, and on
 * the right who uses the networks. The ends are stacked in order and
 * centred; what is between them (bond, bridge, network) sits at the middle
 * of what it joins, so lines fan out and do not cross.
 */
export function layoutNode(topology: NodeTopology, options: LayoutOptions = {}): NodeLayout {
  const size = options.compact ? LAYOUT.compact : LAYOUT.normal;
  const byId = new Map(topology.elements.map(e => [e.id, e]));
  const children = (id: string) =>
    topology.edges.filter(e => e.from === id && byId.has(e.to)).map(e => e.to);
  const parents = (id: string) =>
    topology.edges.filter(e => e.to === id && byId.has(e.from)).map(e => e.from);
  const centers: Record<string, number> = {};
  let top = LAYOUT.pad;

  for (const group of groupsOf(topology)) {
    const els = group.ids.map(id => byId.get(id)!);
    const inGroup = new Set(group.ids);
    // Left end: NICs, the ports of one bond or bridge next to each other.
    const controllerRank = (id: string) => {
      const c = children(id).find(x => inGroup.has(x));
      return c ? group.ids.indexOf(c) : Number.MAX_SAFE_INTEGER;
    };
    const left = els
      .filter(e => e.kind === 'nic')
      .map(e => e.id)
      .sort(
        (a, b) =>
          controllerRank(a) - controllerRank(b) || group.ids.indexOf(a) - group.ids.indexOf(b)
      );
    // Right end: every use, and every network nothing uses, in network order.
    const right: string[] = [];
    for (const e of els) {
      if (e.kind !== 'network') {
        continue;
      }
      const uses = children(e.id).filter(id => byId.get(id)?.kind === 'use');
      right.push(...(uses.length > 0 ? uses : [e.id]));
    }
    for (const e of els) {
      if (e.kind === 'use' && !right.includes(e.id)) {
        right.push(e.id);
      }
    }
    const rows = Math.max(left.length, right.length, 1);
    const place = (ids: string[]) => {
      const offset = ((rows - ids.length) * size.rowH) / 2;
      ids.forEach((id, i) => {
        centers[id] = top + offset + i * size.rowH + size.rowH / 2;
      });
    };
    place(left);
    place(right);
    const middle = top + (rows * size.rowH) / 2;
    const mean = (ids: string[]) => {
      const ys = ids.map(id => centers[id]).filter(y => y !== undefined);
      return ys.length ? ys.reduce((a, b) => a + b, 0) / ys.length : undefined;
    };
    // Networks at the middle of their uses; bonds at the middle of their NICs.
    for (const e of els) {
      if (e.kind === 'network' && centers[e.id] === undefined) {
        centers[e.id] = mean(children(e.id)) ?? middle;
      }
    }
    for (const e of els) {
      if (e.kind === 'bond') {
        centers[e.id] = mean(parents(e.id)) ?? middle;
      }
    }
    for (const e of els) {
      if (centers[e.id] === undefined) {
        centers[e.id] = middle;
      }
    }
    // Two boxes of one column never share a row.
    for (const column of [1, 2, 3]) {
      const inColumn = els
        .filter(e => COLUMN_OF[e.kind] === column)
        .sort((a, b) => centers[a.id] - centers[b.id]);
      for (let i = 1; i < inColumn.length; i++) {
        const min = centers[inColumn[i - 1].id] + size.rowH;
        if (centers[inColumn[i].id] < min) {
          centers[inColumn[i].id] = min;
        }
      }
    }
    const bottom = Math.max(top + rows * size.rowH, ...els.map(e => centers[e.id] + size.rowH / 2));
    top = bottom + LAYOUT.groupGap;
  }

  const boxes: Record<string, Box> = {};
  for (const e of topology.elements) {
    const column = COLUMN_OF[e.kind];
    boxes[e.id] = {
      x: LAYOUT.pad + LAYOUT.columnX[column],
      y: round(centers[e.id] - size.boxH / 2),
      w: LAYOUT.columnW[column],
      h: size.boxH,
    };
  }
  const edges: LaidEdge[] = topology.edges
    .filter(e => boxes[e.from] && boxes[e.to])
    .map(e => {
      const a = boxes[e.from];
      const b = boxes[e.to];
      const x1 = a.x + a.w;
      const y1 = round(a.y + a.h / 2);
      const x2 = b.x;
      const y2 = round(b.y + b.h / 2);
      const mid = round((x1 + x2) / 2);
      return { ...e, d: `M ${x1} ${y1} C ${mid} ${y1}, ${mid} ${y2}, ${x2} ${y2}` };
    });
  const last = LAYOUT.columnX.length - 1;
  return {
    width: LAYOUT.pad * 2 + LAYOUT.columnX[last] + LAYOUT.columnW[last],
    height: round(
      topology.elements.length === 0 ? LAYOUT.pad * 2 : top - LAYOUT.groupGap + LAYOUT.pad
    ),
    boxes,
    edges,
    columns: LAYOUT.columnX.map((x, i) => ({ x: LAYOUT.pad + x, w: LAYOUT.columnW[i] })),
  };
}
