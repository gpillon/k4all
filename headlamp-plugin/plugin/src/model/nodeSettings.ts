/*
 * Node settings (spec.nodes, k4all v2.7.0 / operator v0.6.0): what a change
 * makes the nodes do, the plan the plugin shows before saving, the checks
 * against the nodes' capacity, and the rollout as status.nodes reports it
 * (from operator v0.7.0 with each node's blockers and the rollout's records).
 *
 * The operator rolls a change out one node at a time. The action class comes
 * from the fields that change (spec §6.1-6.2):
 *   restart       kubelet.maxPods only: kubelet restarts, no drain;
 *   drain-restart CPU manager, reserved CPUs, topology manager: drain, kubelet
 *                 restarts;
 *   drain-reboot  hugepages, IOMMU (kernel arguments): drain, reboot.
 * A single node is only cordoned (nothing to move the pods to). A kubelet that
 * restarts leaves the containers running, but stops the pods that do not fit
 * its new settings any more (k4all-operator#245).
 */

import { DrainBlock, parseDrainBlock } from './drainBlock';
import { findCondition, nodeRows } from './health';
import { getIn, jsonEqual, setPruned } from './objects';
import { failedFix, FixRef } from './readiness';
import { compareSemver, parseSemver } from './semver';
import {
  ClusterConfigObject,
  ClusterConfigSpec,
  Condition,
  CONDITION_NODE_SETTINGS_ROLLOUT,
  Finding,
  NODE_SETTINGS_RECORD_ANNOTATION,
  NODE_TYPE_ANNOTATION,
  NodeConfigObject,
  NodeLike,
  NodesConfig,
  RemediationRecordStatus,
} from './types';
import type { Issue } from './validation';

// ------------------------------------------------------------- Quantities

const BINARY: Record<string, number> = {
  Ki: 2 ** 10,
  Mi: 2 ** 20,
  Gi: 2 ** 30,
  Ti: 2 ** 40,
  Pi: 2 ** 50,
  Ei: 2 ** 60,
};
const DECIMAL: Record<string, number> = {
  m: 1e-3,
  '': 1,
  k: 1e3,
  M: 1e6,
  G: 1e9,
  T: 1e12,
  P: 1e15,
  E: 1e18,
};

/** A Kubernetes quantity ("16303412Ki", "8", "1500m") as a number; null if unparsable. */
export function parseQuantity(q: string | undefined): number | null {
  const m = q?.trim().match(/^([0-9]+(?:\.[0-9]+)?)([a-zA-Z]{0,2})$/);
  if (!m) {
    return null;
  }
  const factor = BINARY[m[2]] ?? DECIMAL[m[2]];
  return factor === undefined ? null : Number(m[1]) * factor;
}

/** The CPU ids of a cpuset ("0-1,4"), sorted; null when it is not one. */
export function parseCpuSet(text: string | undefined): number[] | null {
  const parts = (text ?? '').split(',').map(p => p.trim());
  if (parts.length === 0 || parts.some(p => p === '')) {
    return null;
  }
  const ids = new Set<number>();
  for (const part of parts) {
    const m = part.match(/^(\d+)(?:-(\d+))?$/);
    if (!m) {
      return null;
    }
    const from = Number(m[1]);
    const to = m[2] === undefined ? from : Number(m[2]);
    if (to < from) {
      return null;
    }
    for (let i = from; i <= to; i++) {
      ids.add(i);
    }
  }
  return [...ids].sort((a, b) => a - b);
}

// ------------------------------------------------------------- Actions

export type NodeAction = 'restart' | 'drain-restart' | 'drain-reboot';

const RANK: Record<NodeAction, number> = { restart: 1, 'drain-restart': 2, 'drain-reboot': 3 };

/** The node-level fields of spec.nodes and the action a change of each one takes. */
export const NODE_FIELD_ACTION: Record<string, NodeAction> = {
  'kubelet.maxPods': 'restart',
  'kubelet.cpuManagerPolicy': 'drain-restart',
  'kubelet.reservedSystemCPUs': 'drain-restart',
  'kubelet.topologyManagerPolicy': 'drain-restart',
  'kubelet.topologyManagerScope': 'drain-restart',
  'hugepages.1Gi': 'drain-reboot',
  'hugepages.2Mi': 'drain-reboot',
  iommu: 'drain-reboot',
};

/** The node-level fields (dotted, below spec.nodes) that differ; rollout.paused is not one. */
export function changedNodeFields(
  base: NodesConfig | undefined,
  draft: NodesConfig | undefined
): string[] {
  const sizes = new Set([
    ...Object.keys(base?.hugepages ?? {}),
    ...Object.keys(draft?.hugepages ?? {}),
    '1Gi',
    '2Mi',
  ]);
  const fields = [
    'kubelet.maxPods',
    'kubelet.cpuManagerPolicy',
    'kubelet.reservedSystemCPUs',
    'kubelet.topologyManagerPolicy',
    'kubelet.topologyManagerScope',
    ...[...sizes].sort().map(s => `hugepages.${s}`),
    'iommu',
  ];
  return fields.filter(f => {
    const dot = f.indexOf('.');
    const path = dot < 0 ? [f] : [f.slice(0, dot), f.slice(dot + 1)];
    return !jsonEqual(nodeValue(f, getIn(base, path)), nodeValue(f, getIn(draft, path)));
  });
}

/**
 * A node field as the operator reads it (nodesettings.FromSpec): 0 hugepages
 * and IOMMU false mean what absent does, no kernel argument from k4all.
 */
function nodeValue(field: string, value: unknown): unknown {
  if (field === 'iommu') {
    return value === true ? true : undefined;
  }
  if (field.startsWith('hugepages.')) {
    return typeof value === 'number' && value > 0 ? value : undefined;
  }
  return value;
}

/** The strongest action of the changed fields; null when none. */
export function actionFor(fields: string[]): NodeAction | null {
  let best: NodeAction | null = null;
  for (const f of fields) {
    const a = NODE_FIELD_ACTION[f] ?? (f.startsWith('hugepages.') ? 'drain-reboot' : undefined);
    if (a && (!best || RANK[a] > RANK[best])) {
      best = a;
    }
  }
  return best;
}

const ACTION_LABEL: Record<NodeAction, string> = {
  restart: 'kubelet restart, no drain',
  'drain-restart': 'drain, kubelet restart',
  'drain-reboot': 'drain, reboot',
};

/** What a node does, in a few words. A single node is cordoned and not drained. */
export function actionLabel(action: NodeAction, singleNode: boolean): string {
  return singleNode ? ACTION_LABEL[action].replace(/^drain,/, 'cordon,') : ACTION_LABEL[action];
}

// ------------------------------------------------------------- The plan

/** The first k4all release whose node agent applies node settings. */
export const NODE_SETTINGS_RELEASE = 'v2.7.0';

export interface PlanStep {
  node: string;
  role: string;
  ready: boolean;
  /** drain: evict with PodDisruptionBudgets; cordon: single node, nothing can move. */
  drain: 'none' | 'drain' | 'cordon';
  restart: 'kubelet' | 'reboot';
  /** The node's release has no node-settings agent: it gets the settings after its hop. */
  skipped: boolean;
  note?: string;
}

export interface RolloutPlan {
  action: NodeAction | null;
  fields: string[];
  steps: PlanStep[];
  singleNode: boolean;
  /** What happens, in words. */
  summary: string;
  /** What stops, in words. */
  downtime: string;
}

const SUMMARY: Record<NodeAction, string> = {
  restart: 'kubelet restarts on each node in turn, without a drain: running pods keep running.',
  'drain-restart':
    'Each node in turn is cordoned and drained (PodDisruptionBudgets respected), kubelet ' +
    'restarts, then the node is uncordoned and the next one starts.',
  'drain-reboot':
    'Each node in turn is cordoned and drained (PodDisruptionBudgets respected), reboots with ' +
    'the new kernel arguments (a few minutes), then is uncordoned and the next one starts.',
};

const SINGLE_NODE_SUMMARY: Record<NodeAction, string> = {
  restart: 'kubelet restarts, without a cordon: running pods keep running.',
  'drain-restart': 'The node is cordoned, kubelet restarts, then the node is uncordoned.',
  'drain-reboot':
    'The node is cordoned, reboots with the new kernel arguments (a few minutes), then is uncordoned.',
};

function olderThan(release: string | undefined, than: string): boolean {
  const r = parseSemver(release);
  const t = parseSemver(than);
  return !!r && !!t && compareSemver(r, t) < 0;
}

/** The operator's rollout order by node-type annotation (nodesettings.roleRank). */
const ROLE_RANK: Record<string, number> = { worker: 0, '': 1, control: 2, bootstrap: 3 };

/**
 * The nodes in the order the operator gives them the settings
 * (nodesettings.ordered): workers, nodes without a known node-type
 * annotation, control planes, the bootstrap node, by name; the node running
 * k4all-operator last of all, so the operator moves once (k4all#97).
 */
export function rolloutOrder<
  T extends { metadata: { name: string; annotations?: Record<string, string> } }
>(nodes: T[], operatorNode?: string): T[] {
  const rank = (n: T) => {
    if (n.metadata.name === operatorNode) {
      return Object.keys(ROLE_RANK).length + 1;
    }
    return ROLE_RANK[n.metadata.annotations?.[NODE_TYPE_ANNOTATION] ?? ''] ?? ROLE_RANK[''];
  };
  return [...nodes].sort(
    (a, b) =>
      rank(a) - rank(b) ||
      (a.metadata.name < b.metadata.name ? -1 : a.metadata.name > b.metadata.name ? 1 : 0)
  );
}

/**
 * The plan of a change of spec.nodes, before it is saved: the action, and
 * the nodes in the order the operator goes (rolloutOrder).
 */
export function rolloutPlan(input: {
  base: ClusterConfigSpec;
  draft: ClusterConfigSpec;
  nodes: NodeLike[];
  nodeConfigs?: NodeConfigObject[];
  /** The node k4all-operator's pod runs on, when known. */
  operatorNode?: string;
}): RolloutPlan {
  const fields = changedNodeFields(input.base.nodes, input.draft.nodes);
  const action = actionFor(fields);
  if (!action) {
    return { action, fields, steps: [], singleNode: false, summary: '', downtime: '' };
  }
  const rows = new Map(nodeRows(input.nodes, input.nodeConfigs ?? []).map(r => [r.name, r]));
  const singleNode = rows.size === 1;
  const ordered = rolloutOrder(input.nodes, input.operatorNode).map(
    n => rows.get(n.metadata.name)!
  );
  const steps = ordered.map((r): PlanStep => {
    const skipped = olderThan(r.release, NODE_SETTINGS_RELEASE);
    const notes: string[] = [];
    if (skipped) {
      notes.push(
        `Runs ${r.release}: it gets the settings after its ${NODE_SETTINGS_RELEASE} upgrade.`
      );
    }
    if (r.name === input.operatorNode && !singleNode) {
      notes.push('Last: it runs k4all-operator, which moves to another node first.');
    }
    if (!r.ready) {
      notes.push('Not Ready: the rollout waits for it.');
    }
    return {
      node: r.name,
      role: r.role,
      ready: r.ready,
      drain: action === 'restart' ? 'none' : singleNode ? 'cordon' : 'drain',
      restart: action === 'drain-reboot' ? 'reboot' : 'kubelet',
      skipped,
      note: notes.length ? notes.join(' ') : undefined,
    };
  });
  let downtime: string;
  if (action === 'restart') {
    downtime =
      'A kubelet restart leaves the containers running. A max pods that is too low for the pods on ' +
      'a node is refused: the rollout does not start, and this page says why.';
  } else if (singleNode) {
    downtime =
      action === 'drain-reboot'
        ? 'Single node: it is only cordoned, and the workloads stop while it reboots, this dashboard and the API server included.'
        : 'Single node: it is only cordoned (there is no other node). Only kubelet restarts, and the containers keep running. Settings that the running pods do not fit are refused: the rollout does not start, and this page says why.';
  } else {
    downtime =
      'Pods move to other nodes during each drain; workloads without a second replica are down while their node ' +
      (action === 'drain-reboot' ? 'drains and reboots.' : 'drains.');
  }
  const summary = (singleNode ? SINGLE_NODE_SUMMARY : SUMMARY)[action];
  return { action, fields, steps, singleNode, summary, downtime };
}

// --------------------------------------------- Clearing a kubelet field

/** What each kubelet field k4all owns had before k4all first wrote it: text, or null when absent. */
export type KubeletPrior = Record<string, string | null>;

/** The "prior" of k4all-operator's record on kube-system/kubelet-config; null when unknown. */
export function kubeletPriorFrom(
  cm: { metadata: { annotations?: Record<string, string> } } | null | undefined
): KubeletPrior | null {
  const text = cm?.metadata.annotations?.[NODE_SETTINGS_RECORD_ANNOTATION];
  if (!text) {
    return null;
  }
  try {
    const prior = (JSON.parse(text) as { prior?: unknown }).prior;
    return prior && typeof prior === 'object' && !Array.isArray(prior)
      ? (prior as KubeletPrior)
      : {};
  } catch {
    return null;
  }
}

/** kubelet's own defaults of the fields k4all owns. */
const KUBELET_DEFAULT: Record<string, string> = {
  maxPods: '110',
  cpuManagerPolicy: 'none',
  reservedSystemCPUs: 'none',
  topologyManagerPolicy: 'none',
  topologyManagerScope: 'container',
};

/**
 * What a cleared kubelet field goes back to (operator v0.6.0): the value
 * kube-system/kubelet-config had before k4all first wrote it, or none
 * (kubelet's default) when it had none. Without the record, the rule.
 */
export function clearedKubeletValue(
  field: string,
  prior: KubeletPrior | null | undefined
): { label: string; text: string } {
  const def = KUBELET_DEFAULT[field] ?? 'its default';
  if (prior && field in prior) {
    const value = prior[field];
    return value === null
      ? {
          label: `kubelet default (${def})`,
          text: `${field} was not in kube-system/kubelet-config before k4all set it: it is removed, and kubelet's default (${def}) applies.`,
        }
      : {
          label: `${value} (before k4all)`,
          text: `kube-system/kubelet-config gets back ${field}: ${value}, the value it had before k4all set it.`,
        };
  }
  return {
    label: 'value before k4all',
    text: `kube-system/kubelet-config gets back the value ${field} had before k4all set it (kubelet's default, ${def}, if it had none).`,
  };
}

/** The rule, for the form. */
export const KUBELET_NOT_SET =
  "Not set by k4all: kube-system/kubelet-config keeps the value it had before k4all set it (kubelet's default, 110 pods, if it had none).";

// ----------------------------------------------------------- Capacity

export const HUGEPAGE_WARN_PERCENT = 50;
export const HUGEPAGE_REFUSE_PERCENT = 80;

const HUGEPAGE_BYTES: Record<string, number> = { '1Gi': 2 ** 30, '2Mi': 2 ** 21 };

export interface HugepageNode {
  node: string;
  memoryBytes: number | null;
  hugepageBytes: number;
  percent: number | null;
  level: 'ok' | 'warning' | 'error' | 'unknown';
}

/** Memory the hugepages take per node: from capacity.memory, warning above 50 %, refused above 80 %. */
export function hugepageMath(
  hugepages: NodesConfig['hugepages'] | undefined,
  nodes: NodeLike[]
): HugepageNode[] {
  const bytes = Object.entries(hugepages ?? {}).reduce(
    (sum, [size, count]) => sum + (HUGEPAGE_BYTES[size] ?? 0) * Math.max(0, Number(count) || 0),
    0
  );
  return nodes.map(n => {
    const memory = parseQuantity(n.status?.capacity?.memory);
    if (memory === null || memory <= 0) {
      return {
        node: n.metadata.name,
        memoryBytes: null,
        hugepageBytes: bytes,
        percent: null,
        level: 'unknown',
      };
    }
    const percent = (bytes / memory) * 100;
    return {
      node: n.metadata.name,
      memoryBytes: memory,
      hugepageBytes: bytes,
      percent,
      level:
        percent > HUGEPAGE_REFUSE_PERCENT
          ? 'error'
          : percent > HUGEPAGE_WARN_PERCENT
          ? 'warning'
          : 'ok',
    };
  });
}

/** Logical CPUs of a node (capacity.cpu); null when unknown. */
export function nodeCpus(node: NodeLike): number | null {
  const cpus = parseQuantity(node.status?.capacity?.cpu);
  return cpus === null ? null : Math.floor(cpus);
}

function fmtPercent(p: number): string {
  return `${Math.round(p * 10) / 10} %`;
}

/** Checks of spec.nodes against the CRD and the nodes; errors block saving. */
export function nodeSettingsIssues(spec: ClusterConfigSpec, ctx: { nodes: NodeLike[] }): Issue[] {
  const issues: Issue[] = [];
  const add = (field: string, severity: Issue['severity'], message: string) =>
    issues.push({ field, severity, message });
  const kubelet = spec.nodes?.kubelet ?? {};

  if (kubelet.maxPods !== undefined) {
    const n = kubelet.maxPods;
    if (!Number.isInteger(n) || n < 10 || n > 1000) {
      add('maxPods', 'error', 'Max pods is 10 to 1000.');
    } else if (spec.networking?.cni?.type === 'cilium' && n > 250) {
      add('maxPods', 'error', 'Cilium gives each node a /24 of pod addresses: at most 250 pods.');
    }
  }

  const reserved = kubelet.reservedSystemCPUs;
  if (kubelet.cpuManagerPolicy === 'static' && !reserved) {
    add('reservedSystemCPUs', 'error', 'The static CPU manager needs reserved CPUs.');
  }
  if (reserved) {
    const ids = parseCpuSet(reserved);
    if (!ids) {
      add('reservedSystemCPUs', 'error', `"${reserved}" is not a CPU list such as 0-1 or 0,2.`);
    } else {
      for (const n of ctx.nodes) {
        const cpus = nodeCpus(n);
        if (cpus === null) {
          continue;
        }
        const missing = ids.filter(id => id >= cpus);
        if (missing.length) {
          add(
            'reservedSystemCPUs',
            'error',
            `${n.metadata.name} has ${cpus} CPUs (0-${cpus - 1}): CPUs ${missing.join(
              ', '
            )} do not exist there.`
          );
        } else if (ids.length >= cpus) {
          add(
            'reservedSystemCPUs',
            'error',
            `${n.metadata.name} has ${cpus} CPUs: reserving all of them leaves none for pods.`
          );
        }
      }
    }
  }

  if (
    kubelet.topologyManagerPolicy &&
    kubelet.topologyManagerPolicy !== 'none' &&
    kubelet.cpuManagerPolicy !== 'static'
  ) {
    add(
      'topologyManagerPolicy',
      'info',
      'Without the static CPU manager the topology manager only aligns devices (and hugepages), not CPUs.'
    );
  }

  const hugepages = spec.nodes?.hugepages;
  if (hugepages) {
    if (Object.values(hugepages).some(c => !Number.isInteger(c) || (c as number) < 0)) {
      add('hugepages', 'error', 'Hugepage counts are whole numbers, 0 or more.');
    } else {
      const worst = hugepageMath(hugepages, ctx.nodes)
        .filter(r => r.percent !== null)
        .sort((a, b) => (b.percent ?? 0) - (a.percent ?? 0))[0];
      if (worst?.level === 'error') {
        add(
          'hugepages',
          'error',
          `Hugepages take ${fmtPercent(worst.percent!)} of the memory of ${
            worst.node
          }: k4all-operator refuses more than ${HUGEPAGE_REFUSE_PERCENT} %.`
        );
      } else if (worst?.level === 'warning') {
        add(
          'hugepages',
          'warning',
          `Hugepages take ${fmtPercent(worst.percent!)} of the memory of ${
            worst.node
          }: keep them at ${HUGEPAGE_WARN_PERCENT} % or less, or pods run short of memory.`
        );
      }
    }
  }
  return issues;
}

// ------------------------------------------------------------- The rollout

/** Per-node phases of status.nodes.perNode (operator v0.6.0). */
export type NodeSettingsPhase = 'Done' | 'Pending' | 'Draining' | 'Applying' | 'Skipped';

export interface RolloutNodeRow {
  name: string;
  phase?: NodeSettingsPhase | string;
  message?: string;
  /** The node reported the current settings hash applied. */
  applied: boolean;
  current: boolean;
  /** A pending node: what it does next ("next: <class>"). */
  next?: NodeAction;
  /**
   * The node agent's message while Applying: "waiting: …" is progress,
   * anything else is a refusal (the rollout is Blocked, NodeRefused).
   */
  kind?: 'progress' | 'refusal';
  /** What holds the node's drain now (operator v0.7.0). */
  blockers: Finding[];
}

const NEXT_PREFIX = 'next: ';
const NODE_WAITING_PREFIX = 'waiting: ';
/** A node that was rolled back (k4all-operator otherKargsPrefix). */
const OTHER_KARGS_PREFIX = 'other kernel arguments than its settings: ';

export interface RolloutView {
  phase: string;
  currentNode?: string;
  message?: string;
  /** spec.nodes.rollout.paused. */
  paused: boolean;
  /** The operator has not processed the latest spec yet. */
  stale: boolean;
  done: number;
  total: number;
  nodes: RolloutNodeRow[];
  condition?: Condition;
  /**
   * A drain held by a budget or by pods that declare no controller (operator
   * v0.5.8+), from the node's message (drainBlock.ts), with the node. Only
   * when no node has structured blockers (an operator before v0.7.0).
   */
  drainBlock?: { node: string; block: DrainBlock };
  /** Some node lists structured blockers (operator v0.7.0). */
  structured: boolean;
  /** What the rollout changed for its drains and puts back (operator v0.7.0). */
  records: RemediationRecordStatus[];
  /** The hash the rollout's approvals are bound to (status.nodes.settingsHash). */
  settingsHash?: string;
}

/** The rollout of spec.nodes, from status.nodes and the NodeSettingsRollout condition. */
export function rolloutView(cc: ClusterConfigObject): RolloutView {
  const status = cc.status?.nodes;
  const hash = status?.settingsHash;
  const current = status?.rollout?.currentNode;
  const nodes = (status?.perNode ?? []).map((n): RolloutNodeRow => {
    const message = n.message || undefined;
    const next = message?.startsWith(NEXT_PREFIX)
      ? (message.slice(NEXT_PREFIX.length) as NodeAction)
      : undefined;
    const kind = message?.startsWith(NODE_WAITING_PREFIX)
      ? 'progress'
      : n.phase === 'Applying' && message
      ? 'refusal'
      : undefined;
    return {
      name: n.name,
      phase: n.phase,
      message,
      applied: !!hash && n.appliedHash === hash,
      current: n.name === current,
      next: next && next in RANK ? next : undefined,
      kind,
      blockers: n.blockers ?? [],
    };
  });
  const generation = cc.metadata.generation;
  const observed = cc.status?.observedGeneration;
  const structured = nodes.some(n => n.blockers.length > 0);
  // The node in its step first, then any node the operator did not cordon.
  let drainBlock: RolloutView['drainBlock'];
  for (const n of structured
    ? []
    : [...nodes.filter(x => x.current), ...nodes.filter(x => !x.current)]) {
    const block = parseDrainBlock(n.message);
    if (block) {
      drainBlock = { node: n.name, block };
      break;
    }
  }
  return {
    drainBlock,
    structured,
    records: status?.remediations ?? [],
    settingsHash: hash || undefined,
    phase: status?.rollout?.phase || 'Idle',
    currentNode: current || undefined,
    message: status?.rollout?.message || undefined,
    paused: cc.spec?.nodes?.rollout?.paused === true,
    stale: generation !== undefined && observed !== undefined && observed < generation,
    done: nodes.filter(n => n.applied).length,
    total: nodes.length,
    nodes,
    condition: findCondition(cc.status?.conditions, CONDITION_NODE_SETTINGS_ROLLOUT),
  };
}

/** What to do when the NodeSettingsRollout condition holds the rollout, by its reason. */
const ROLLOUT_GUIDANCE: Record<string, string> = {
  Invalid:
    'The settings do not fit the nodes, or the pods on them (the message says why): fix them on this page. The nodes that are not done yet keep the settings they have.',
  UpgradeInProgress:
    'A cluster upgrade runs: the rollout goes on by itself once it is done (they never run together).',
  NodeRefused:
    'The node refuses the settings (its message says why): fix the settings here, or the node, and the rollout goes on.',
  DrainBlocked:
    'The node is not drained, and not cordoned: a PodDisruptionBudget allows no disruption of a pod on it ' +
    '(waiting changes nothing), or pods on it declare no controller (a drain would delete them for good). ' +
    'Relax the budget or move the workload; delete the bare pods, or recreate them under a controller. ' +
    'The rollout goes on by itself.',
  DrainTimeout:
    'The drain ran out of time (the drain settings of the ClusterUpgrade k4all, Upgrades page): move or delete the pods left ' +
    '(pods that declare no controller are never evicted: delete them, or recreate them under a controller), or allow it to go on at the timeout.',
  NodesSkipped:
    'Nodes on a k4all release before v2.7.0 get the settings after their upgrade; the others have them.',
  KubeletConfigMissing:
    'kube-system/kubelet-config is missing: kubeadm keeps the kubelet settings of every node there. Restore it (kubeadm init phase upload-config kubelet).',
  KubeletConfigUnreadable:
    'kube-system/kubelet-config cannot be read as a KubeletConfiguration (the message says why): fix it by hand first.',
  // operator v0.9.0
  NodeRolledBack:
    'The node runs without the kernel arguments of these settings, as after bootc rollback. k4all does not put them back ' +
    'by itself, because they can be the reason for the rollback. Change the settings, or give them to the node again.',
  // operator v0.7.0
  WaitingForApproval:
    'The next node waits for an answer: apply a fix, or go on without it (Accept), in the list of what holds it. ' +
    'The modes in Settings → Upgrades decide which fixes ask first.',
  Remediating:
    'k4all applies the approved and automatic fixes before the drain, and waits for them to take effect.',
  Restoring: 'The node has the settings: k4all puts back what it changed for its drain.',
  RestoreFailed:
    'Putting back a fix failed (What k4all changed says why): the rollout does not go on. Fix the cause; ' +
    'the rollout goes on once the restore succeeds.',
};

/** Guidance for the reason the rollout is held, if it is. */
export function rolloutGuidance(view: RolloutView): string | undefined {
  const reason = view.condition?.reason;
  return reason ? ROLLOUT_GUIDANCE[reason] : undefined;
}

/** What the retry annotation on the ClusterConfig starts (operator v0.9.0); null: nothing waits for it. */
export interface RolloutRetry {
  /** They run without the kernel arguments of the settings: they get all settings again. */
  rolledBack: string[];
  /** The fixes that failed, and hold their node. */
  failed: { node: string; fix: FixRef }[];
}

export function rolloutRetry(view: RolloutView): RolloutRetry | null {
  const failed = view.nodes.flatMap(n =>
    n.blockers.flatMap(f => {
      const of = failedFix(f, n.name, { records: view.records });
      return of ? [{ node: n.name, fix: of.fix }] : [];
    })
  );
  const rolledBack =
    view.condition?.reason === 'NodeRolledBack'
      ? view.nodes.filter(n => n.message?.startsWith(OTHER_KARGS_PREFIX)).map(n => n.name)
      : [];
  return failed.length + rolledBack.length > 0 ? { rolledBack, failed } : null;
}

/** The spec with spec.nodes.rollout.paused set (true) or removed (false), no empty object left. */
export function withRolloutPaused(spec: ClusterConfigSpec, paused: boolean): ClusterConfigSpec {
  return setPruned(spec, ['nodes', 'rollout', 'paused'], paused ? true : undefined);
}
