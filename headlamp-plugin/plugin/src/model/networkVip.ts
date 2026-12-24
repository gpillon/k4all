/*
 * The cluster's API address (the VIP that kube-vip holds on the control
 * planes) when a control plane's main address moves onto a
 * bridge, or off one. The VIP is bound to an interface: once the main
 * address has left it, that interface is a port of the bridge without an
 * address, and a VIP that stayed there is lost. So k4all-operator moves it
 * with the main address, or refuses the bridge on that node.
 *
 * vipOutcome is the operator's rule, and the only place that has it.
 */

import { NodeIssue, UplinkMode } from './bridgeForm';
import { Risk } from './networkRisk';
import { Issue } from './validation';

/** k4all has no keepalived from v2.8.0: how a cluster moves to kube-vip. */
export const KEEPALIVED_GUIDE_URL =
  'https://github.com/gpillon/k4all/wiki/Keepalived-to-kube-vip';

/** The ClusterConfig still says keepalived. */
export function isKeepalived(ha: HaConfig | undefined): boolean {
  return ha?.type === 'keepalived';
}

/** ClusterConfig spec.cluster.ha, as far as the rule reads it. */
export interface HaConfig {
  /** none or kubevip; keepalived is not supported (isKeepalived). */
  type?: string;
  /** The VIP's interface; empty or auto: the one of the default route. */
  interface?: string;
  /** The API address itself; the host writes no kube-vip without one. */
  apiControlEndpoint?: string;
}

export type VipOutcome =
  /** Nothing holds the API address there, or the node's main interface is left alone. */
  | { kind: 'none' }
  /** The operator moves the API address with the main address. */
  | { kind: 'moves' }
  /** The operator refuses the bridge on the node: why, and what to do instead. */
  | { kind: 'refused'; why: string; instead: string }
  /** keepalived: k4all does not know who holds the API address. */
  | { kind: 'unsupported' };

const UNSUPPORTED = `keepalived is not supported from k4all v2.8.0, and the ClusterConfig still says it (cluster.ha.type). Move the API address to kube-vip first: ${KEEPALIVED_GUIDE_URL}`;

const FREE_NICS = 'Use free NICs for the bridge instead';

/**
 * What happens to the API address on a node of a bridge whose uplink there
 * is uplinkMode (defaultRoute: it takes the main interface). nodeKind is
 * the NodeConfig's nodeType: bootstrap, control or worker.
 */
export function vipOutcome(
  ha: HaConfig | undefined,
  nodeKind: string | undefined,
  uplinkMode: UplinkMode
): VipOutcome {
  if (uplinkMode !== 'defaultRoute' || (nodeKind !== 'bootstrap' && nodeKind !== 'control')) {
    return { kind: 'none' };
  }
  if (isKeepalived(ha)) {
    return { kind: 'unsupported' };
  }
  const byHand = !!ha?.interface && ha.interface !== 'auto';
  switch (ha?.type) {
    case 'kubevip':
      if (!ha.apiControlEndpoint) {
        return { kind: 'none' };
      }
      return byHand
        ? {
            kind: 'refused',
            why: `kube-vip holds the API address on ${ha.interface}, set by hand (cluster.ha.interface in the ClusterConfig), and k4all does not change that`,
            instead: `${FREE_NICS}, or first set cluster.ha.interface to auto in the ClusterConfig: k4all then moves the API address with the main address.`,
          }
        : { kind: 'moves' };
    default:
      return { kind: 'none' };
  }
}

/** "node-1", "node-1 and node-2", "node-1, node-2 and node-3". */
function listText(items: string[]): string {
  return items.length < 2
    ? items.join('')
    : `${items.slice(0, -1).join(', ')} and ${items[items.length - 1]}`;
}

/** "node-1 and node-2 (control planes)". */
function planes(nodes: string[]): string {
  return `${listText(nodes)} (control plane${nodes.length === 1 ? '' : 's'})`;
}

/** The nodes of a move with the outcome of each, the ones nothing happens to left out. */
function outcomes(nodes: string[], ha: HaConfig | undefined, nodeKinds: Record<string, string>) {
  // The main address moves there: the bridge takes the main interface, whichever way it is named.
  return nodes
    .map(node => ({ node, outcome: vipOutcome(ha, nodeKinds[node], 'defaultRoute') }))
    .filter(x => x.outcome.kind !== 'none');
}

/** The nodes whose main address moves onto the bridge (the others of addressMoves move off it). */
function ontoBridge(risk: Risk): string[] {
  return risk.addressMoves.filter(n => !risk.addressBack.includes(n));
}

/** The control planes that cannot take the bridge because of the API address. */
export interface VipRefusal {
  /** The error of the form, naming them. */
  issue: Issue;
  /** The same in short on each of them, for its row of the map. */
  rows: Record<string, NodeIssue>;
}

/**
 * Whether some control planes cannot take the bridge because their API
 * address cannot follow the main address (the operator refuses it, or
 * keepalived has it): an error of the form, so the change cannot be sent.
 * Undefined when there is none.
 */
export function vipRefusal(
  risk: Risk,
  ha: HaConfig | undefined,
  nodeKinds: Record<string, string>
): VipRefusal | undefined {
  const rows: Record<string, NodeIssue> = {};
  let said = '';
  for (const { node, outcome } of outcomes(ontoBridge(risk), ha, nodeKinds)) {
    if (outcome.kind === 'refused' || outcome.kind === 'unsupported') {
      const rowText = 'A control plane whose API address cannot follow: refused.';
      rows[node] = { field: 'uplink', severity: 'error', message: `${node}: ${rowText}`, rowText };
      said =
        outcome.kind === 'refused' ? `${outcome.why}. ${outcome.instead}` : UNSUPPORTED;
    }
  }
  const nodes = Object.keys(rows);
  if (nodes.length === 0) {
    return undefined;
  }
  const message = `k4all refuses the main interface of ${planes(nodes)}: ${said}`;
  return { issue: { field: 'uplink', severity: 'error', message }, rows };
}

/** A line about the API address in a review: moved by k4all (info), or left to the admin (warning). */
export interface VipNotice {
  severity: 'info' | 'warning';
  text: string;
}

/**
 * What happens to the API address on the control planes a change moves the
 * main address of, by name. Onto a bridge, a refused node is an error of
 * the form (vipRefusal) and never gets here. Off a bridge (it is deleted or
 * leaves the node) the form refuses nothing: where k4all cannot move the
 * API address, the operator gives the main address back only to the
 * interface that has the API address already, and the notice says so.
 */
export function vipNotices(
  risk: Risk,
  ha: HaConfig | undefined,
  nodeKinds: Record<string, string>
): VipNotice[] {
  const turn = (nodes: string[]) => (nodes.length === 1 ? '' : ', one control plane at a time');
  const out: VipNotice[] = [];
  const onto = outcomes(ontoBridge(risk), ha, nodeKinds)
    .filter(x => x.outcome.kind === 'moves')
    .map(x => x.node);
  if (onto.length > 0) {
    out.push({
      severity: 'info',
      text: `On ${planes(onto)} k4all moves the API address to the bridge, with the main address${turn(onto)}.`,
    });
  }
  const back = outcomes(risk.addressBack, ha, nodeKinds);
  const moved = back.filter(x => x.outcome.kind === 'moves').map(x => x.node);
  if (moved.length > 0) {
    out.push({
      severity: 'info',
      text: `On ${planes(moved)} k4all moves the API address off the bridge, back to the interface that gets the main address${turn(moved)}.`,
    });
  }
  const left = back.filter(x => x.outcome.kind === 'refused');
  if (left.length > 0) {
    const { outcome } = left[0];
    const why = outcome.kind === 'refused' ? outcome.why : '';
    const nodes = left.map(x => x.node);
    out.push({
      severity: 'warning',
      text: `On ${planes(nodes)} the main address goes back to the NIC only if the API address is on that NIC already: ${why}. Otherwise k4all-operator leaves the node as it is, and says there what to change.`,
    });
  }
  const unsupported = back.filter(x => x.outcome.kind === 'unsupported').map(x => x.node);
  if (unsupported.length > 0) {
    out.push({
      severity: 'warning',
      text: `On ${planes(unsupported)} the API address may be lost: ${UNSUPPORTED}`,
    });
  }
  return out;
}
