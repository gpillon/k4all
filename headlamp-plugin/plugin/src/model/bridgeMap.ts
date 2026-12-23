/*
 * The mapping editor of the bridge dialog, as data: one row per node, with
 * its NICs as ports (picked, free, in use, without link, missing), the
 * uplink they make, and what is wrong there; and where every port, box and
 * wire of a row goes. Like the topology, the geometry is plain arithmetic,
 * so the drawing is the same on every render and is tested without a
 * browser.
 *
 *   [eno1 MGMT] [eno2 ✓] [eno3 ✓] [eno4]
 *                  └────────┴──────────▶ (bond) ──▶ [bridge]
 */

import {
  BridgeForm,
  bridgeSpecOf,
  commonNics,
  formNicsOn,
  formNodes,
  MAIN_INTERFACE_HINT,
  nicChoices,
  nicUseSentence,
  nicUseText,
  NodeIssue,
  nodeUplinkIssues,
  sameNics,
  UplinkMode,
} from './bridgeForm';
import {
  bondNameOf,
  DEFAULT_BOND_MODE,
  effectiveUplink,
  nicsText,
  NodeInventory,
  uplinkText,
} from './network';
import { NetworkBridgeObject } from './networkTypes';
import { natural, NodeInfo } from './nodeSelection';

export type PortTone = 'picked' | 'idle' | 'blocked' | 'error' | 'warning' | 'main';

export interface MapPort {
  nic: string;
  picked: boolean;
  /** Can be clicked: picked ones (to drop them) and the ones the node can give. */
  clickable: boolean;
  /** Why it cannot be picked, short: "in bond-br-data", "the node's main interface". */
  blocked?: string;
  /** Picked on every node, and this node has no NIC of that name. */
  missing: boolean;
  up: boolean;
  management: boolean;
  /** The second line: speed, "no link", or what uses it. */
  detail: string;
  /** The tooltip: every fact, and why it cannot be picked. */
  title: string;
  /** What a screen reader says. */
  label: string;
  tone: PortTone;
}

export interface MapRow {
  node: string;
  /** bootstrap, control or worker. */
  nodeKind?: string;
  /** The bridge goes on the node. */
  included: boolean;
  /** Chosen nodes: the row has its own in/out switch. */
  toggle: boolean;
  /** The node has not reported its NICs. */
  unreported: boolean;
  /** NICs can be clicked on this row. */
  editable: boolean;
  /** How the row's uplink is drawn. */
  mode: UplinkMode;
  ports: MapPort[];
  /** The picked NICs, in pick order (the main interface, for its uplink). */
  picked: string[];
  bond: boolean;
  /** With a bond: its name on the node and its mode, as the operator makes them. */
  bondName?: string;
  bondMode?: string;
  /** The uplink in words. */
  uplink: string;
  /** A per-node uplink set outside this editor, in words. */
  kept?: string;
  /** Different NICs per node: this node's differ from the common ones. */
  own: boolean;
  /** Different NICs per node: the node was chosen to get the bridge with no uplink. */
  noUplink: boolean;
  issues: NodeIssue[];
  worst: 'error' | 'warning' | 'ok';
}

function portOf(
  node: string,
  choice: ReturnType<typeof nicChoices>[number],
  picked: boolean,
  mode: UplinkMode,
  editable: boolean
): MapPort {
  const use = mode === 'interfaces' ? choice.blocked : undefined;
  const blocked = use ? nicUseText(use) : undefined;
  const link = choice.up ? choice.speed || 'link up' : 'no link';
  const facts = [link, choice.mac, choice.neighbor ? `switch ${choice.neighbor}` : '']
    .filter(Boolean)
    .join(' · ');
  const why =
    use?.kind === 'main'
      ? MAIN_INTERFACE_HINT
      : use
      ? `${nicUseSentence(choice.name, use)}. Free it first, or pick another NIC.`
      : '';
  const tone: PortTone =
    mode === 'defaultRoute' && picked
      ? 'main'
      : picked && blocked
      ? 'error'
      : picked && !choice.up
      ? 'warning'
      : picked
      ? 'picked'
      : blocked
      ? 'blocked'
      : 'idle';
  const state = picked
    ? mode === 'defaultRoute'
      ? 'the uplink, as the main interface'
      : use
      ? `picked, but ${nicUseSentence('it', use)}`
      : choice.up
      ? 'picked'
      : 'picked, no link'
    : use
    ? `cannot be picked: ${nicUseSentence('it', use)}`
    : choice.free
    ? 'free'
    : 'not picked';
  return {
    nic: choice.name,
    picked,
    clickable: editable && mode === 'interfaces' && (picked || !blocked),
    blocked,
    missing: false,
    up: choice.up,
    management: choice.management,
    detail: blocked && !picked ? blocked : link,
    title: [facts, why].filter(Boolean).join('\n'),
    label: [`${choice.name} on ${node}`, state, link, choice.management ? 'main interface' : '']
      .filter(Boolean)
      .join(', '),
    tone,
  };
}

function missingPort(node: string, nic: string, editable: boolean): MapPort {
  return {
    nic,
    picked: true,
    clickable: editable,
    missing: true,
    up: false,
    management: false,
    detail: 'not on this node',
    title: `${node} has no NIC named ${nic}. Set the NICs per node, or take ${node} out of the bridge.`,
    label: `${nic} on ${node}, picked, but ${node} has no NIC of that name`,
    tone: 'error',
  };
}

/** The interface a node's main address is on: its NIC, or the default route's. */
function mainNics(inv: NodeInventory | undefined): string[] {
  if (!inv) {
    return [];
  }
  const choices = nicChoices(inv);
  const marked = choices.filter(c => c.management).map(c => c.name);
  if (marked.length > 0) {
    return marked;
  }
  return inv.defaultRouteInterface ? [inv.defaultRouteInterface] : [];
}

/** One row per node, in node order: the nodes of the inventory and the other known nodes. */
export function bridgeMapRows(
  form: BridgeForm,
  ctx: {
    inventory: NodeInventory[];
    nodes: NodeInfo[];
    nodeKinds?: Record<string, string>;
    editing?: string;
    /** Editing: the bridge, for its spec and the bonds its nodes report. */
    bridge?: NetworkBridgeObject;
    /** What else is wrong on a node, found outside the form (vipRefusal). */
    more?: Record<string, NodeIssue>;
  }
): MapRow[] {
  const selected = formNodes(form, ctx.nodes);
  const spec = bridgeSpecOf(form, ctx.bridge?.spec, ctx.nodes);
  const common = commonNics(form, selected, !!ctx.editing);
  const names = [
    ...new Set([...ctx.nodes.map(n => n.name), ...ctx.inventory.map(i => i.node)]),
  ].sort(natural);
  const anyNics = selected.some(n => formNicsOn(form, n).length > 0);
  return names.map(node => {
    const inv = ctx.inventory.find(i => i.node === node);
    const included = selected.includes(node);
    const kept = form.keptNodes.find(k => k.name === node);
    const mode: UplinkMode = kept
      ? kept.uplink.defaultRoute
        ? 'defaultRoute'
        : (kept.uplink.interfaces ?? []).length > 0
        ? 'interfaces'
        : 'none'
      : form.uplinkMode;
    const editable = included && !kept && form.uplinkMode === 'interfaces';
    const noUplink = editable && form.perNode && form.noUplinkNodes.includes(node);
    const picked = !included
      ? []
      : mode === 'defaultRoute'
      ? mainNics(inv)
      : mode === 'interfaces'
      ? kept
        ? kept.uplink.interfaces ?? []
        : formNicsOn(form, node)
      : [];
    const choices = inv ? nicChoices(inv, ctx.editing) : [];
    const ports = choices.map(c => portOf(node, c, picked.includes(c.name), mode, editable));
    if (mode === 'interfaces') {
      for (const nic of picked) {
        if (inv && !choices.some(c => c.name === nic)) {
          ports.push(missingPort(node, nic, editable));
        }
      }
    }
    const more = ctx.more?.[node];
    const issues = included
      ? [
          ...nodeUplinkIssues(form, node, inv, { anyNics, editing: ctx.editing }),
          ...(more ? [more] : []),
        ]
      : [];
    const worst = issues.some(i => i.severity === 'error')
      ? 'error'
      : issues.some(i => i.severity === 'warning')
      ? 'warning'
      : 'ok';
    // The uplink the spec gives the node, for its bond's name and mode.
    const written = kept ? kept.uplink : effectiveUplink({ spec }, node);
    const writtenBond =
      !!written &&
      !written.defaultRoute &&
      ((written.interfaces ?? []).length > 1 || !!written.bond);
    const bond = mode === 'interfaces' && picked.length > 1;
    const reported = ctx.bridge?.status?.nodes?.find(n => n.name === node)?.bond;
    const bondName = !bond
      ? undefined
      : written?.bond?.name || reported || (form.name ? bondNameOf(form.name, written) : 'bond');
    const bondMode = !bond
      ? undefined
      : writtenBond
      ? written!.bond?.mode || DEFAULT_BOND_MODE
      : form.bondMode;
    const uplink =
      mode === 'defaultRoute'
        ? `the node's main interface${picked.length ? ` (${picked.join(', ')})` : ''}`
        : mode === 'none' || noUplink
        ? 'no uplink'
        : picked.length === 0
        ? 'no NIC picked'
        : nicsText(picked, bond ? { name: bondName!, mode: bondMode } : undefined);
    return {
      node,
      nodeKind: ctx.nodeKinds?.[node],
      included,
      toggle: form.where.mode === 'chosen',
      unreported: !inv,
      editable,
      mode,
      ports,
      picked,
      bond,
      bondName,
      bondMode,
      uplink,
      kept: kept ? `${uplinkText(form.name, kept.uplink)}, set in the bridge's YAML` : undefined,
      own: form.perNode && !kept && included && !sameNics(picked, common),
      noUplink,
      issues,
      worst,
    };
  });
}

/** The rows a filter keeps: by node name, and only the ones with a problem. */
export function filterMapRows(rows: MapRow[], text: string, onlyProblems: boolean): MapRow[] {
  const q = text.trim().toLowerCase();
  return rows.filter(
    r => (!q || r.node.toLowerCase().includes(q)) && (!onlyProblems || r.worst !== 'ok')
  );
}

/**
 * The rows that fold to one line in a compact map: included, nothing
 * wrong, the common NICs, not set in YAML. The first included row stays
 * open, so there is always a row to pick NICs on.
 */
export function foldableRows(rows: MapRow[]): string[] {
  const first = rows.find(r => r.included)?.node;
  return rows
    .filter(
      r => r.included && r.node !== first && r.worst === 'ok' && !r.own && !r.kept && !r.unreported
    )
    .map(r => r.node);
}

// ----------------------------------------------------------------- layout

export const MAP_LAYOUT = {
  /** A port: its name of up to 15 characters whole, the MGMT badge on the line below. */
  portW: 160,
  portH: 42,
  gap: 8,
  /** From the bottom of the ports to the line that gathers them. */
  busGap: 16,
  /** A bond or bridge box: a name of up to 15 characters whole. */
  boxW: 156,
  boxH: 34,
  /** The width of a character of an interface name (monospace, 0.8rem). */
  charW: 7.7,
  /** What a port or box draws beside its name: borders, padding, the icon and its gap. */
  portChrome: 40,
  boxChrome: 38,
  /** Between the last port and the first box, and between two boxes. */
  link: 36,
  /** Corner radius of a wire. */
  r: 6,
};

export interface MapBox {
  x: number;
  y: number;
  w: number;
  h: number;
}

export interface MapWire {
  /** SVG path. */
  d: string;
  tone: PortTone;
  dashed?: boolean;
  /** The port it comes from; absent for bond → bridge. */
  from?: string;
}

export interface MapRowLayout {
  width: number;
  height: number;
  /** One per port, in the row's order. */
  ports: MapBox[];
  bond?: MapBox;
  bridge: MapBox;
  /** y of the line that gathers the picked ports. */
  busY: number;
  wires: MapWire[];
}

const round = (n: number) => Math.round(n * 100) / 100;

/**
 * Where the ports, the bond, the bridge and the wires of a row go. Ports
 * stand in a line; each picked one drops a wire to a line under them that
 * runs right, into the bond when there is one (two or more NICs), then
 * into the bridge.
 */
export function mapRowLayout(row: Pick<MapRow, 'ports' | 'bond'>): MapRowLayout {
  const L = MAP_LAYOUT;
  const ports = row.ports.map((_, i) => ({
    x: i * (L.portW + L.gap),
    y: 0,
    w: L.portW,
    h: L.portH,
  }));
  const portsEnd = ports.length ? ports[ports.length - 1].x + L.portW : 0;
  const busY = L.portH + L.busGap;
  const boxY = busY - L.boxH / 2;
  let x = ports.length ? portsEnd + L.link : 0;
  const bond = row.bond ? { x, y: boxY, w: L.boxW, h: L.boxH } : undefined;
  if (bond) {
    x += L.boxW + L.link;
  }
  const bridge = { x, y: boxY, w: L.boxW, h: L.boxH };
  const target = bond ? bond.x : bridge.x;
  const wires: MapWire[] = [];
  row.ports.forEach((p, i) => {
    if (!p.picked) {
      return;
    }
    const cx = round(ports[i].x + L.portW / 2);
    wires.push({
      d: `M ${cx} ${L.portH} L ${cx} ${busY - L.r} Q ${cx} ${busY} ${
        cx + L.r
      } ${busY} L ${target} ${busY}`,
      tone: p.tone,
      dashed: p.missing || p.tone === 'warning',
      from: p.nic,
    });
  });
  if (bond && wires.length > 0) {
    wires.push({
      d: `M ${bond.x + bond.w} ${busY} L ${bridge.x} ${busY}`,
      tone: wires.some(w => w.tone === 'error') ? 'error' : 'picked',
    });
  }
  return {
    width: bridge.x + bridge.w + 2,
    height: Math.max(L.portH, busY + L.boxH / 2) + 2,
    ports,
    bond,
    bridge,
    busY,
    wires,
  };
}
