/*
 * The Firewall tab of the Network page: FirewallRule (openings in the
 * nodes' firewalld; k4all never closes a port) and the firewall each node
 * reports in NodeConfig status.firewall. Ports as text ("3300, 6789/tcp,
 * 6800-7568/tcp"), the form and its spec, validation, and the rows.
 */

import { ChangeItem, formatValue } from './changes';
import { Tone } from './components';
import { parseCIDR } from './net';
import { ReasonView } from './network';
import { splitList } from './networkFields';
import {
  ClusterNetworkObject,
  FirewallPort,
  FirewallReason,
  FirewallRuleObject,
  FirewallRuleSpec,
  MANAGED_BY_LABEL,
} from './networkTypes';
import {
  allNodesTarget,
  natural,
  NodeInfo,
  NodeTarget,
  nodeTargetOf,
  selectorOf,
  validateNodeTarget,
  whereText,
} from './nodeSelection';
import { jsonEqual } from './objects';
import { NodeConfigObject, NodeFirewallStatus } from './types';
import { Issue } from './validation';

const PROTOCOLS = ['TCP', 'UDP', 'SCTP'];
const DNS_SUBDOMAIN = /^[a-z0-9]([-a-z0-9.]*[a-z0-9])?$/;

export interface ParsedPorts {
  ports: FirewallPort[];
  /** What could not be read, in words; empty when all of it could. */
  errors: string[];
}

/**
 * Ports from text: items separated by commas or spaces, each "port",
 * "port-endPort", with "/tcp", "/udp" or "/sctp" after it (tcp when left
 * out). "3300, 6789/tcp, 6800-7568".
 */
export function parsePorts(text: string): ParsedPorts {
  const ports: FirewallPort[] = [];
  const errors: string[] = [];
  for (const raw of splitList(text)) {
    const m = /^(\d{1,5})(?:-(\d{1,5}))?(?:\/([A-Za-z]+))?$/.exec(raw);
    if (!m) {
      errors.push(`"${raw}" is not a port: write 6789, 6800-7568 or 53/udp.`);
      continue;
    }
    const port = Number(m[1]);
    const endPort = m[2] === undefined ? undefined : Number(m[2]);
    const protocol = (m[3] ?? 'tcp').toUpperCase();
    if (!PROTOCOLS.includes(protocol)) {
      errors.push(`"${raw}": the protocol is tcp, udp or sctp.`);
      continue;
    }
    if (port < 1 || port > 65535 || (endPort !== undefined && endPort > 65535)) {
      errors.push(`"${raw}": a port is a number from 1 to 65535.`);
      continue;
    }
    if (endPort !== undefined && endPort < port) {
      errors.push(`"${raw}": a range goes from the lower port to the higher one.`);
      continue;
    }
    const entry: FirewallPort = { port, protocol };
    if (endPort !== undefined && endPort !== port) {
      entry.endPort = endPort;
    }
    if (!ports.some(p => jsonEqual(p, entry))) {
      ports.push(entry);
    }
  }
  return { ports, errors };
}

/** "6789/tcp", "6800-7568/tcp". */
export function portText(p: FirewallPort): string {
  const range =
    p.endPort !== undefined && p.endPort !== p.port ? `${p.port}-${p.endPort}` : `${p.port}`;
  return `${range}/${(p.protocol || 'TCP').toLowerCase()}`;
}

export function portsText(ports: FirewallPort[] | undefined): string {
  return (ports ?? []).map(portText).join(', ');
}

export const FIREWALL_PRESETS: { id: string; label: string; ports: string; name: string }[] = [
  { id: 'ceph-mon', label: 'Ceph monitors', ports: '3300/tcp, 6789/tcp', name: 'ceph-mon' },
  { id: 'ceph-osd', label: 'Ceph OSDs', ports: '6800-7568/tcp', name: 'ceph-osd' },
  { id: 'nfs', label: 'NFS', ports: '2049/tcp', name: 'nfs' },
  { id: 'iscsi', label: 'iSCSI', ports: '3260/tcp', name: 'iscsi' },
  { id: 'custom', label: 'Custom', ports: '', name: '' },
];

export type SourceMode = 'anywhere' | 'network' | 'addresses';

export interface FirewallForm {
  name: string;
  description: string;
  ports: string;
  sourceMode: SourceMode;
  /** With the network source: the network. */
  network: string;
  /** With the addresses source: CIDRs, comma or space separated. */
  sources: string;
  /**
   * With the addresses source: the network a rule read with both keeps
   * (its subnet opens too). Choosing another source drops it.
   */
  alsoNetwork: string;
  /** The nodes the ports open on. */
  where: NodeTarget;
}

export function newFirewallForm(): FirewallForm {
  return {
    name: '',
    description: '',
    ports: '',
    sourceMode: 'anywhere',
    network: '',
    sources: '',
    alsoNetwork: '',
    where: allNodesTarget(),
  };
}

/** Choose where a rule opens to: the addresses source never keeps a network chosen before. */
export function withSourceMode(form: FirewallForm, sourceMode: SourceMode): FirewallForm {
  return sourceMode === form.sourceMode ? form : { ...form, sourceMode, alsoNetwork: '' };
}

export function firewallFormOf(rule: FirewallRuleObject, nodes: NodeInfo[] = []): FirewallForm {
  const spec = rule.spec ?? { ports: [] };
  const sources = spec.sources ?? [];
  return {
    name: rule.metadata.name,
    description: spec.description ?? '',
    ports: portsText(spec.ports),
    // A rule with a network and addresses: the form keeps both, on the addresses choice.
    sourceMode: sources.length > 0 ? 'addresses' : spec.network ? 'network' : 'anywhere',
    network: spec.network ?? '',
    sources: sources.join(', '),
    alsoNetwork: sources.length > 0 ? spec.network ?? '' : '',
    where: nodeTargetOf(spec.nodeSelector, nodes),
  };
}

/** The spec of a rule form; a node selector the form cannot show is kept from base. */
export function firewallSpecOf(
  form: FirewallForm,
  base?: FirewallRuleSpec,
  nodes: NodeInfo[] = []
): FirewallRuleSpec {
  const spec: FirewallRuleSpec = { ports: parsePorts(form.ports).ports };
  if (form.description.trim()) {
    spec.description = form.description.trim();
  }
  const selector = selectorOf(form.where, nodes, base?.nodeSelector);
  if (selector !== undefined) {
    spec.nodeSelector = JSON.parse(JSON.stringify(selector));
  }
  if (form.sourceMode === 'addresses') {
    const sources = splitList(form.sources);
    if (sources.length > 0) {
      spec.sources = sources;
    }
    if (form.alsoNetwork) {
      spec.network = form.alsoNetwork;
    }
  } else if (form.sourceMode === 'network' && form.network) {
    spec.network = form.network;
  }
  return spec;
}

export function validateFirewallForm(
  form: FirewallForm,
  ctx: { rules: string[]; networks: ClusterNetworkObject[]; editing?: string; nodes?: NodeInfo[] }
): Issue[] {
  const issues: Issue[] = [];
  const error = (field: string, message: string) =>
    issues.push({ field, severity: 'error', message });
  if (!form.name) {
    error('name', 'Give the rule a name.');
  } else if (form.name.length > 253 || !DNS_SUBDOMAIN.test(form.name)) {
    error(
      'name',
      'Use lowercase letters, digits, "-" and "."; start and end with a letter or a digit.'
    );
  } else if (!ctx.editing && ctx.rules.includes(form.name)) {
    error('name', `There is a rule named ${form.name} already.`);
  }
  if (form.description.length > 256) {
    error('description', 'A description has at most 256 characters.');
  }
  const parsed = parsePorts(form.ports);
  for (const e of parsed.errors) {
    error('ports', e);
  }
  if (parsed.errors.length === 0 && parsed.ports.length === 0) {
    error('ports', 'Give at least one port to open.');
  }
  if (parsed.ports.length > 64) {
    error('ports', 'A rule has at most 64 ports or ranges.');
  }
  if (form.sourceMode === 'network') {
    const net = ctx.networks.find(n => n.metadata.name === form.network);
    if (!form.network) {
      error('network', 'Choose the network the ports open to.');
    } else if (!net) {
      error('network', `There is no network named ${form.network}.`);
    } else if (!net.spec?.cidr) {
      error(
        'network',
        `${form.network} has no CIDR, so the rule would open the ports to nothing. Set the network's CIDR, or give addresses.`
      );
    }
  }
  if (form.sourceMode === 'addresses') {
    const sources = splitList(form.sources);
    if (sources.length === 0) {
      error('sources', 'Give at least one subnet such as 192.168.7.0/24, or open to anywhere.');
    }
    for (const s of sources) {
      if (!parseCIDR(s)) {
        error('sources', `"${s}" is not a subnet: write it as 192.168.7.0/24 (one address: /32).`);
      }
    }
    if (sources.length > 16) {
      error('sources', 'A rule has at most 16 subnets.');
    }
  }
  issues.push(...validateNodeTarget(form.where, ctx.nodes ?? [], 'rule'));
  if (form.sourceMode === 'anywhere' && parsed.ports.length > 0) {
    issues.push({
      field: 'sources',
      severity: 'warning',
      message: 'The ports open to every address that can reach the nodes.',
    });
  }
  return issues;
}

/** "from anywhere", "from storage (192.168.7.0/24)", "from 10.0.0.0/8, storage". */
export function sourceText(
  spec: FirewallRuleSpec | undefined,
  networks: ClusterNetworkObject[] = []
): string {
  const parts = [...(spec?.sources ?? [])];
  if (spec?.network) {
    const cidr = networks.find(n => n.metadata.name === spec.network)?.spec?.cidr;
    parts.push(cidr ? `${spec.network} (${cidr})` : `network ${spec.network}`);
  }
  return parts.length === 0 ? 'from anywhere' : `from ${parts.join(', ')}`;
}

/** "every node", "node-1, node-2", "nodes with rack=a". */
export function nodesText(spec: FirewallRuleSpec | undefined, nodes: NodeInfo[] = []): string {
  return whereText(spec?.nodeSelector, nodes);
}

export interface FirewallRuleView {
  tone: Tone;
  label: string;
  busy: boolean;
}

/** A rule's phase. NotEnforced is not an error: firewalld is off, every port is open. */
export function firewallPhaseView(phase: string | undefined): FirewallRuleView {
  switch (phase) {
    case 'Ready':
      return { tone: 'success', label: 'Open', busy: false };
    case 'Applying':
      return { tone: 'info', label: 'Applying', busy: true };
    case 'Failed':
      return { tone: 'error', label: 'Failed', busy: false };
    case 'NotEnforced':
      return { tone: 'neutral', label: 'Not enforced', busy: false };
    case 'Skipped':
      return { tone: 'neutral', label: 'Not on this node', busy: false };
    default:
      return { tone: 'neutral', label: 'Pending', busy: false };
  }
}

/** A node's reason in a rule's status: a few words and an icon. */
export const FIREWALL_REASON_VIEW: Record<FirewallReason, ReasonView> = {
  OutsideSelector: { label: 'outside its nodes', icon: 'mdi:arrow-right-bold-box-outline' },
  NotReady: { label: 'node not ready', icon: 'mdi:server-off' },
  Unread: { label: 'firewall not read yet', icon: 'mdi:timer-outline' },
  ReadFailed: { label: 'firewall could not be read', icon: 'mdi:file-question-outline' },
  NotEnforced: { label: 'firewalld does not run', icon: 'mdi:shield-off-outline' },
  Applying: { label: 'being applied', icon: 'mdi:sync' },
  NotPermanent: { label: 'open, not permanent yet', icon: 'mdi:progress-upload' },
  WaitsForTurn: { label: 'waits for its turn', icon: 'mdi:format-list-numbered' },
  CheckFailed: { label: 'cut off from the API server, taken back', icon: 'mdi:lan-disconnect' },
  Unchecked: { label: 'API server not reached before it', icon: 'mdi:help-network-outline' },
  Unsaved: { label: 'unsaved firewall changes on the node', icon: 'mdi:alert-octagon-outline' },
  Busy: { label: 'another change ran on the node', icon: 'mdi:timer-sand' },
  Refused: { label: 'refused by firewalld', icon: 'mdi:close-circle-outline' },
};

export interface FirewallRow {
  name: string;
  object: FirewallRuleObject;
  ports: string;
  source: string;
  nodes: string;
  /** The console that made the rule (its managed-by label); undefined for the page's own. */
  owner?: string;
  view: FirewallRuleView;
  /** "2/3 nodes", "not enforced on 3 nodes". */
  progress: string;
  /** Per-node failures, with the message. */
  failed: { node: string; message?: string; reason?: string }[];
  /** Nodes not done yet (Pending, Applying) that say why, as the operator words it. */
  notes: { node: string; message: string; reason?: string }[];
  /** The rule's message, when it is not open everywhere (Failed: why, and that the nodes keep their openings). */
  message?: string;
}

export function firewallRows(
  rules: FirewallRuleObject[],
  networks: ClusterNetworkObject[],
  nodeInfos: NodeInfo[] = []
): FirewallRow[] {
  return [...rules]
    .sort((a, b) => a.metadata.name.localeCompare(b.metadata.name))
    .map(rule => {
      const nodes = (rule.status?.nodes ?? []).filter(n => n.phase !== 'Skipped');
      const ready = nodes.filter(n => n.phase === 'Ready').length;
      const notEnforced = nodes.filter(n => n.phase === 'NotEnforced').length;
      const allNotEnforced = nodes.length > 0 && notEnforced === nodes.length;
      const plural = (n: number) => `${n} node${n === 1 ? '' : 's'}`;
      return {
        name: rule.metadata.name,
        object: rule,
        ports: portsText(rule.spec?.ports),
        source: sourceText(rule.spec, networks),
        nodes: nodesText(rule.spec, nodeInfos),
        owner: rule.metadata.labels?.[MANAGED_BY_LABEL] || undefined,
        view: allNotEnforced
          ? firewallPhaseView('NotEnforced')
          : firewallPhaseView(rule.status?.phase),
        progress:
          nodes.length === 0
            ? ''
            : allNotEnforced
            ? `firewalld is not running on ${plural(nodes.length)}`
            : `${ready}/${nodes.length - notEnforced} node${
                nodes.length - notEnforced === 1 ? '' : 's'
              }${notEnforced ? `, not enforced on ${notEnforced}` : ''}`,
        failed: nodes
          .filter(n => n.phase === 'Failed')
          .map(n => ({ node: n.name, message: n.message, reason: n.reason })),
        notes: nodes
          .filter(n => (n.phase === 'Pending' || n.phase === 'Applying') && !!n.message)
          .map(n => ({ node: n.name, message: n.message!, reason: n.reason })),
        message: rule.status?.phase === 'Ready' ? undefined : rule.status?.message,
      };
    });
}

export interface NodeFirewallView {
  node: string;
  /** true running, false not running, null not reported. */
  running: boolean | null;
  /** "firewalld is running", "firewalld is not running: every port is open". */
  text: string;
  firewall?: NodeFirewallStatus;
}

export const FIREWALLD_OFF_TEXT = 'firewalld is not running: every port is open';

/** What each node says of its firewall, in node order. */
export function nodeFirewalls(nodeConfigs: NodeConfigObject[]): NodeFirewallView[] {
  return nodeConfigs
    .map(nc => {
      const fw = nc.status?.firewall;
      const running = fw ? fw.running === true : null;
      return {
        node: nc.status?.nodeName || nc.metadata.name,
        running,
        text:
          running === null
            ? 'The node has not reported its firewall yet'
            : running
            ? `firewalld is running${fw?.defaultZone ? `, default zone ${fw.defaultZone}` : ''}`
            : FIREWALLD_OFF_TEXT,
        firewall: fw,
      };
    })
    .sort((a, b) => natural(a.node, b.node));
}

/** What a rule create or change does, for the review. */
export function describeFirewallChange(
  name: string,
  before: FirewallRuleSpec | undefined,
  after: FirewallRuleSpec,
  networks: ClusterNetworkObject[],
  nodes: NodeInfo[] = []
): ChangeItem[] {
  const out: ChangeItem[] = [];
  const add = (key: string, label: string, from: unknown, to: unknown, consequence?: string) => {
    if (!jsonEqual(from, to)) {
      out.push({
        key,
        label,
        from: formatValue(from),
        to: formatValue(to),
        severity: 'info',
        consequence,
      });
    }
  };
  if (!before) {
    out.push({
      key: 'rule',
      label: `New rule ${name}`,
      from: 'none',
      to: `${portsText(after.ports)} ${sourceText(after, networks)}`,
      severity: 'info',
      consequence: `The ports open on ${nodesText(
        after,
        nodes
      )}. Nothing else of the firewall changes.`,
    });
  } else {
    add(
      'ports',
      'Ports',
      portsText(before.ports),
      portsText(after.ports),
      'k4all stops opening the ports that leave the rule. A port another rule or the node itself opens stays open.'
    );
    add('sources', 'Open to', sourceText(before, networks), sourceText(after, networks));
    add('nodes', 'Nodes', nodesText(before, nodes), nodesText(after, nodes));
  }
  add('description', 'Description', before?.description, after.description);
  return out;
}
