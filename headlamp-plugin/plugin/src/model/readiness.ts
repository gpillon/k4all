/*
 * Upgrade readiness and remediations (k4all-operator v0.7.0) as the pages
 * show them, read from the structured fields only (messages are quoted,
 * never parsed):
 *
 * - REMEDIATION_CATALOG: the catalog of operator v0.7.0, as a table. The
 *   operator publishes none, and the addon is pinned per release with it;
 * - FINDING_KINDS: a label and short advice per finding kind of the seed
 *   set, with commands for the common ones; findingAdvice falls back to the
 *   severity, kind and message for a kind it does not know;
 * - the answers a person gives (approvals): which option an Accept is
 *   written for, which answers exist already, the pre-approve selection and
 *   its merge into spec.approvals, and the JSON Patch that adds one answer;
 * - readinessView: the report's headline, check time and node cards; where
 *   Headlamp's pod runs, since the page goes away while it moves.
 *
 * ClusterUpgrade approvals are bound to a release, the node-settings
 * rollout's to a settings hash (ClusterConfig spec.nodes.rollout.approvals):
 * the helpers take the binding as a parameter.
 */

import { BARE_PODS_DOC_URL, DocLink, DRAINS_NEVER_END_DOC_URL } from './drainBlock';
import { clone, getIn, isPlainObject, Path, setIn, setPruned, toPointer } from './objects';
import { diffToOps, JsonPatchOp, precondition, Versioned } from './patch';
import {
  ApprovalDecision,
  ClusterConfigSpec,
  ClusterUpgradeObject,
  Finding,
  NodeReadiness,
  ObjectRef,
  ReadinessReport,
  RemediationApproval,
  RemediationMode,
  RemediationOption,
  RemediationRecordStatus,
  RETRY_ANNOTATION,
  RETRY_REMEDIATION_ANNOTATION,
} from './types';
import type { Command } from './upgrades';

// ------------------------------------------------------------------ Catalog

export interface CatalogEntry {
  id: string;
  /** A short name. */
  title: string;
  /** What it does, and how k4all puts it back. */
  does: string;
  /** The risk as the catalog states it. */
  risk: 'None' | 'Downtime' | 'Disruption' | 'BuiltIn';
  /** The risk spelled out. */
  riskText: string;
  /** auto may be chosen. */
  autoAllowed: boolean;
  /** Why auto is not allowed, when it is not. */
  autoRefusal?: string;
  /** false: built in, it has no mode (ceph-wait-health). */
  hasMode: boolean;
  /**
   * What its action does (the catalog's action type): change an object
   * (MergePatch, Scale, PDBRelax, VMStop, VMMigrate), be the answer itself
   * (Acknowledge), or wait for a condition (WaitFor). Only a change is a fix
   * a person applies or approves; the operator applies nothing for the
   * others and leaves no record (k4all-operator readiness.Changes).
   */
  action: RemediationAction;
  /** For a gate: what an Accept of it does, for one node. */
  acceptText?: string;
  /** The finding kinds it is offered for. */
  forKinds: string[];
}

export type RemediationAction = 'change' | 'answer' | 'gate';

/** The remediations of k4all-operator v0.7.0 (gpillon/k4all-operator#60), in offer order. */
export const REMEDIATION_CATALOG: CatalogEntry[] = [
  {
    id: 'cnpg-disable-pdb',
    title: 'CloudNativePG: no budget for the hop',
    does:
      'Sets enablePDB: false on the CloudNativePG Cluster: CNPG deletes its PodDisruptionBudgets and the ' +
      'drain evicts the primary. Put back: enablePDB as it was; CNPG recreates the budgets.',
    risk: 'Downtime',
    riskText:
      'The database is down until its pod runs again: seconds on network storage, the whole reboot on a volume bound to the node.',
    autoAllowed: true,
    hasMode: true,
    action: 'change',
    forKinds: ['CNPGSingleInstance'],
  },
  {
    id: 'cnpg-maintenance-window',
    title: 'CloudNativePG: maintenance window',
    does:
      'Sets nodeMaintenanceWindow {inProgress: true, reusePVC: true}: CNPG drops the primary budget and its ' +
      'self-healing, and the pod waits for its node and volume. Put back: inProgress as it was.',
    risk: 'Downtime',
    riskText: 'The database is down until the node is back, on network storage too.',
    autoAllowed: true,
    hasMode: true,
    action: 'change',
    forKinds: ['CNPGSingleInstance'],
  },
  {
    id: 'cnpg-add-replica',
    title: 'CloudNativePG: a replica first',
    does:
      'Sets instances: 2 before the drain; once a replica is Ready on another node, CNPG switches over at ' +
      'the cordon. Put back: instances 1 after the node is back (CNPG removes the newest instance).',
    risk: 'None',
    riskText:
      'None, but it needs room for a second volume, and the replica takes time to catch up.',
    autoAllowed: false,
    autoRefusal: 'it creates a volume and reshapes the database cluster',
    hasMode: true,
    action: 'change',
    forKinds: ['CNPGSingleInstance'],
  },
  {
    id: 'vm-migrate-first',
    title: 'Move the VM live first',
    does: 'Migrates the VM live to another node before the drain. Nothing to put back: the VM stays where it went.',
    risk: 'None',
    riskText: 'None: the guest keeps running.',
    autoAllowed: true,
    hasMode: true,
    action: 'change',
    forKinds: ['VMShutdown'],
  },
  {
    id: 'vm-stop-start',
    title: 'Stop the VM cleanly, start it after',
    does:
      'Stops the VM cleanly (runStrategy Halted, with its own grace period) before the drain, and starts it ' +
      'after the hop, on its own node with its disks and devices.',
    risk: 'Downtime',
    riskText: 'The VM is off from before the drain until its node is done.',
    autoAllowed: true,
    hasMode: true,
    action: 'change',
    forKinds: ['VMShutdown', 'VMNotMigratable', 'SingleNodeShortStop'],
  },
  {
    id: 'pdb-scale-up',
    title: 'One replica more',
    does:
      'Adds a replica (spec.replicas + 1) when one fits on another node and nothing (an HPA, GitOps, an ' +
      'operator) owns the replica count. Put back: the saved count.',
    risk: 'None',
    riskText: 'None: one more pod runs during the hop.',
    autoAllowed: false,
    autoRefusal: "it changes a workload's size",
    hasMode: true,
    action: 'change',
    forKinds: ['PDBNeverAllows'],
  },
  {
    id: 'pdb-relax-for-node',
    title: "Relax the budget for the node's hop",
    does:
      "Sets the PodDisruptionBudget's maxUnavailable to its pods on this node, for this node's hop; never " +
      'deletes it, never on a budget with an owner. Put back: its saved spec.',
    risk: 'Downtime',
    riskText: "The budget's guarantee is off for the hop: its pods on the node go down together.",
    autoAllowed: false,
    autoRefusal: 'it turns a guarantee off',
    hasMode: true,
    action: 'change',
    forKinds: ['PDBNeverAllows', 'PDBExhausted'],
  },
  {
    id: 'acknowledge',
    title: 'Go on',
    does:
      'Changes nothing: the answer lets the drain go on and the disruption happens as reported. On pods that ' +
      'declare no controller, the drain deletes them.',
    risk: 'Disruption',
    riskText: 'The disruption as reported.',
    autoAllowed: false,
    autoRefusal: 'it is an answer, given per object',
    hasMode: true,
    action: 'answer',
    forKinds: ['BarePod', 'NodeBoundVolume', 'PinnedToNode', 'NoRoomElsewhere'],
  },
  {
    id: 'ceph-wait-health',
    title: 'Wait for Ceph to be healthy',
    does: 'k4all drains no node while Ceph is not HEALTH_OK (warnings that a reboot cannot make worse aside), and never forces it.',
    risk: 'BuiltIn',
    riskText: 'Built in: none.',
    autoAllowed: false,
    autoRefusal: 'it is built in',
    hasMode: false,
    action: 'gate',
    acceptText: 'drain this node without waiting for Ceph: only on a warning, never on HEALTH_ERR',
    forKinds: ['CephNotHealthy'],
  },
];

export const ACKNOWLEDGE = 'acknowledge';

export function catalogEntry(id: string): CatalogEntry | undefined {
  return REMEDIATION_CATALOG.find(e => e.id === id);
}

/**
 * What a remediation's action does. An id the catalog does not know (a
 * newer operator's) is read as a change, as the operator offers it as one.
 */
export function remediationAction(id: string): RemediationAction {
  return catalogEntry(id)?.action ?? 'change';
}

/** A gate: k4all waits for a condition and never forces it (ceph-wait-health). */
export function isGate(id: string): boolean {
  return remediationAction(id) === 'gate';
}

/** The catalog's short name of a remediation, or its id. */
export function remediationTitle(id: string): string {
  return catalogEntry(id)?.title ?? id;
}

/** Modes in the order the settings offer them. */
export const MODES: RemediationMode[] = ['auto', 'ask', 'off'];

export const MODE_TEXT: Record<RemediationMode, string> = {
  auto: 'auto: k4all does it by itself',
  ask: 'ask: k4all does it once you approve it for the object',
  off: 'off: reported only',
};

/** The default of every entry of the catalog: left out means ask. */
export const DEFAULT_MODE: RemediationMode = 'ask';

/**
 * The spec with the mode of one remediation: ask (the default) removes the
 * entry, and the objects it leaves empty, so the spec only says what differs.
 */
export function withRemediationMode(
  spec: ClusterConfigSpec,
  id: string,
  mode: RemediationMode
): ClusterConfigSpec {
  return setPruned(
    spec,
    ['upgrades', 'remediations', id],
    mode === DEFAULT_MODE ? undefined : mode
  );
}

export interface ModeRow {
  id: string;
  entry?: CatalogEntry;
  /** As in the spec; undefined: left out (ask). */
  mode?: string;
  /** auto on an entry that does not allow it: the operator reads it as ask. */
  autoRefused: boolean;
}

/** The catalog with the modes of the spec, then the ids of the spec the catalog does not know. */
export function modeRows(spec: ClusterConfigSpec | undefined): ModeRow[] {
  const set = spec?.upgrades?.remediations ?? {};
  const rows: ModeRow[] = REMEDIATION_CATALOG.map(entry => ({
    id: entry.id,
    entry,
    mode: set[entry.id],
    autoRefused: set[entry.id] === 'auto' && !entry.autoAllowed,
  }));
  for (const id of Object.keys(set).sort()) {
    if (!catalogEntry(id)) {
      rows.push({ id, mode: set[id], autoRefused: false });
    }
  }
  return rows;
}

// -------------------------------------------------------------- Objects

/** "VirtualMachine lab/gpu-01", "Node w-1". */
export function refText(ref: ObjectRef): string {
  return `${ref.kind} ${ref.namespace ? `${ref.namespace}/` : ''}${ref.name}`;
}

export function refKey(ref: ObjectRef): string {
  return [ref.group ?? '', ref.kind, ref.namespace ?? '', ref.name].join('/');
}

export function sameRef(a: ObjectRef, b: ObjectRef): boolean {
  return refKey(a) === refKey(b);
}

/** The kubectl resource of a reference: "pod", "virtualmachine.kubevirt.io". */
export function kubectlResource(ref: ObjectRef): string {
  const kind = ref.kind.toLowerCase();
  return ref.group ? `${kind}.${ref.group}` : kind;
}

function kubectlGet(ref: ObjectRef, extra = '-o yaml'): Command {
  const ns = ref.namespace ? ` -n ${ref.namespace}` : '';
  return {
    command: `kubectl get${ns} ${kubectlResource(ref)} ${ref.name}${extra ? ` ${extra}` : ''}`,
    where: 'with kubectl',
  };
}

// --------------------------------------------------------- Finding kinds

export const SEVERITY_ORDER: Record<string, number> = { Blocks: 0, Disrupts: 1, Info: 2 };

export const SEVERITY_TEXT: Record<string, string> = {
  Blocks: 'stops the drain',
  Disrupts: 'disrupts',
  Info: 'to know',
};

/** Blocks first, then Disrupts, then Info; the operator's order within each. */
export function sortFindings(findings: Finding[] | undefined): Finding[] {
  return (findings ?? [])
    .map((f, i) => ({ f, i }))
    .sort(
      (a, b) =>
        (SEVERITY_ORDER[a.f.severity] ?? 3) - (SEVERITY_ORDER[b.f.severity] ?? 3) || a.i - b.i
    )
    .map(({ f }) => f);
}

export interface KindInfo {
  label: string;
  /** What it means and what to do, in a sentence or two. */
  advice: string;
  /** Another advice for some objects of the kind; undefined: advice. */
  adviceFor?: (f: Finding) => string | undefined;
  /** The advice for a cluster patch, which drains and reboots no node. */
  clusterPatchAdvice?: string;
  commands?: (f: Finding, node?: string) => Command[];
  links?: DocLink[];
}

const DRAINS_NEVER_END: DocLink = {
  label: 'Drains that never end (docs/upgrades.md)',
  href: DRAINS_NEVER_END_DOC_URL,
};
const BARE_PODS: DocLink = {
  label: 'Pods that declare no controller (docs/upgrades.md)',
  href: BARE_PODS_DOC_URL,
};

function podsOn(node?: string): Command[] {
  return node
    ? [
        {
          command: `kubectl get pods -A -o wide --field-selector spec.nodeName=${node}`,
          where: 'with kubectl',
        },
      ]
    : [];
}

/**
 * The finding kinds of the seed set (gpillon/k4all-operator#58), by kind,
 * with the Info kinds its embedded rules add (CNPGSwitchover,
 * RookOSDBudget, RookMonBudget).
 */
export const FINDING_KINDS: Record<string, KindInfo> = {
  PDBNeverAllows: {
    label: 'Budget that never allows',
    advice:
      'A PodDisruptionBudget allows no disruption although every pod it expects is healthy: waiting changes nothing. ' +
      'Approve a fix, or relax the budget or move the workload yourself.',
    commands: f => [kubectlGet(f.object)],
    links: [DRAINS_NEVER_END],
  },
  CNPGSingleInstance: {
    label: 'Single-instance CloudNativePG',
    advice:
      "A CloudNativePG cluster with one instance: its primary's budget never lets the drain evict it. Approve one " +
      'of its fixes, or patch the cluster yourself for the hop.',
    commands: f => [kubectlGet(f.object)],
    links: [DRAINS_NEVER_END],
  },
  PDBExhausted: {
    label: 'Budget runs out on this node',
    advice:
      'More pods of a budget are on this node than it lets go, and one of them can only come back here (a volume ' +
      'bound to the node, or pinned): after the first evictions the rest wait for ever.',
    commands: f => [kubectlGet(f.object)],
    links: [DRAINS_NEVER_END],
  },
  PDBSequential: {
    label: 'Pods leave one by one',
    advice:
      'More pods of a budget are here than it lets go at once; they can run elsewhere, so the drain is only slower.',
  },
  VMNotMigratable: {
    label: 'VM that cannot move live',
    advice:
      'The VM asks to be moved live (evictionStrategy LiveMigrate or External) but cannot be: KubeVirt refuses its ' +
      'eviction for ever. Stop it cleanly for the hop, or fix what keeps it from migrating.',
    commands: f => [kubectlGet({ ...f.object, kind: 'VirtualMachineInstance' })],
  },
  VMShutdown: {
    label: 'VM shuts down',
    advice:
      'The drain shuts the guest down (evictionStrategy None, or it cannot move live). The message says where it ' +
      'starts again.',
    adviceFor: f =>
      vmIsLost(f)
        ? 'Nothing makes this VM again after the drain, so the drain would lose it for good. Go on to let the drain ' +
          'shut it down, or move it live to another node, or stop it yourself.'
        : undefined,
    commands: f =>
      vmIsLost(f)
        ? [
            {
              command: `virtctl migrate -n ${f.object.namespace || 'default'} ${f.object.name}`,
              where: 'with virtctl, when it can migrate live',
            },
          ]
        : [],
  },
  CNPGSwitchover: {
    label: 'CloudNativePG switches over',
    advice:
      'The primary has a ready replica on another node: CloudNativePG switches over to it once the node is ' +
      'cordoned, and the drain goes on.',
  },
  VMLiveMigrates: {
    label: 'VM moves live',
    advice: 'KubeVirt migrates it live to another node: the guest keeps running.',
  },
  NodeBoundVolume: {
    label: 'Volume bound to this node',
    advice:
      "Its volume exists only on this node (TopoLVM, a local volume): the pod's replacement waits until the node is back.",
  },
  PinnedToNode: {
    label: 'Pinned to this node',
    advice:
      'Its node selector or affinity admits only this node: it is down until the node is back.',
  },
  NoRoomElsewhere: {
    label: 'No room elsewhere',
    advice:
      'Every replica runs here and no other node fits its requests: it is down until the node is back.',
  },
  BarePod: {
    label: 'Pod that declares no controller',
    advice:
      'Nothing recreates it after the drain, so the drain would delete it for good. Go on to let the drain ' +
      'delete it, or delete it, or recreate it under a controller (a Deployment, a StatefulSet, a Job) yourself.',
    commands: f =>
      f.object.kind === 'Pod'
        ? [
            {
              command: `kubectl delete pod -n ${f.object.namespace || 'default'} ${f.object.name}`,
              where: 'with kubectl',
            },
          ]
        : [],
    links: [BARE_PODS],
  },
  Capacity: {
    label: 'Room on the other nodes',
    advice:
      'What moves off this node, against what the other schedulable nodes have free (CPU, memory, devices). ' +
      'Short: some pods stay Pending until the node is back. A pod that is preempted on another node stays ' +
      'Pending longer: until room frees on that node.',
    // One finding per VM is a VM that the drain may preempt on its own, other
    // node (operator v0.7.2). Nothing gives it its room back (k4all#226).
    adviceFor: f =>
      f.object.kind === 'VirtualMachine' || f.object.kind === 'VirtualMachineInstance'
        ? 'A pod that has to leave the drained node may take the room of this VM, which runs on another node. ' +
          'The VM then stays down until room frees on its own node, for example when that pod moves away: the ' +
          'drained node coming back does not start it again. After the upgrade you may have to free the room by hand.'
        : undefined,
  },
  AllReplicasHere: {
    label: 'All replicas here',
    advice:
      'Every replica of the workload runs here, with no budget: it is down while it restarts elsewhere.',
  },
  EmptyDir: {
    label: 'emptyDir data',
    advice: 'emptyDir volumes are lost with the eviction.',
  },
  StopsAtReboot: {
    label: 'Stops at the reboot',
    advice: 'DaemonSet and static pods stay on the node and stop at its reboot.',
  },
  SingleNodeShortStop: {
    label: 'Stops with the single node',
    advice:
      'A single node is not drained: every pod, VMs included, stops at the reboot with its grace period, at most ' +
      'podStopMaxSeconds (300 s by default).',
  },
  OperatorHere: {
    label: 'k4all-operator runs here',
    advice: 'The node goes last in its role, and the operator moves itself off it last.',
  },
  CephNotHealthy: {
    label: 'Ceph not healthy',
    advice:
      'Ceph is not HEALTH_OK (warnings a reboot cannot make worse aside): no node is drained until it is, and ' +
      'it is never forced.',
    clusterPatchAdvice:
      'Ceph is not HEALTH_OK: the cluster patch waits until it is, since a sync can restart Ceph daemons.',
    commands: f => [kubectlGet(f.object, "-o jsonpath='{.status.ceph}'")],
  },
  CephHealthy: {
    label: 'Ceph healthy',
    advice: 'Ceph is HEALTH_OK, or has only warnings a reboot cannot make worse.',
  },
  CephDaemonsHere: {
    label: 'Ceph daemons here',
    advice:
      "Ceph's mons, OSDs, mgr or MDS on this node stop until it is back; Ceph runs degraded meanwhile.",
  },
  RookOSDBudget: {
    label: "Rook's OSD budget",
    advice:
      "Rook manages its OSD budgets during a drain: it lets this node's OSDs go and holds the others. Never relaxed.",
  },
  RookMonBudget: {
    label: "Rook's mon budget",
    advice:
      'Rook lets no mon go while a mon is out of quorum. The drain waits until Rook lets one go. Never relaxed.',
  },
  CephBelowMinSize: {
    label: 'Ceph pool below min_size',
    advice: 'A pool cannot keep its min_size with this node down: its I/O stops for the reboot.',
    clusterPatchAdvice:
      'A cluster patch reboots no node, but it can restart Ceph daemons: while the OSDs of one host restart, ' +
      'the pool is below its min_size and its I/O stops.',
  },
  CephNoRedundancy: {
    label: 'Ceph without redundancy',
    advice: 'A pool of size 1, or too few OSD hosts: its I/O stops for the reboot.',
    clusterPatchAdvice:
      'A cluster patch reboots no node, but it can restart Ceph daemons: with one copy, I/O stops while the OSD ' +
      'that has it restarts.',
  },
  EtcdMemberAway: {
    label: 'etcd member away',
    advice:
      'etcd is away on another control plane. With this node down too it would lose its quorum, and the Kubernetes ' +
      'API would stop. Bring the member back; an Accept counts for this node only.',
    commands: () => [
      {
        command: 'kubectl -n kube-system get pods -l component=etcd -o wide',
        where: 'with kubectl',
      },
    ],
  },
  RookUpdateStalls: {
    label: "Rook's update can stall",
    advice:
      'A pool keeps one copy, so Ceph never says that an OSD may stop: a newer Rook or Ceph waits there. The ' +
      'message names the field of the CephCluster that lets it go on.',
    commands: f => [kubectlGet(f.object)],
  },
  NodeNotReady: {
    label: 'Node not Ready',
    advice: 'A node is not Ready: the upgrade waits for it.',
    clusterPatchAdvice: 'A node is not Ready: the cluster patch waits for it.',
    commands: f => [{ command: `kubectl describe node ${f.object.name}`, where: 'with kubectl' }],
  },
  PDBShort: {
    label: 'Budget short of pods',
    advice:
      'A budget lacks healthy pods (they are starting): the next node waits for them, up to the settle time.',
  },
  EvictionRefused: {
    label: 'Eviction refused',
    advice:
      'An eviction of the running drain was refused (a budget, or a webhook): the drain keeps trying, up to its ' +
      'timeout.',
    commands: (_f, node) => [
      ...podsOn(node),
      { command: 'kubectl get pdb -A', where: 'with kubectl' },
    ],
    links: [DRAINS_NEVER_END],
  },
  RemediationFailed: {
    label: 'A fix failed',
    advice:
      "A remediation's change or its readiness check failed, and k4all put back what it set. The message says why.",
    commands: f => [kubectlGet(f.object)],
  },
};

export interface FindingAdvice {
  label: string;
  /** A kind this addon does not know: only its severity, kind and message. */
  unknown: boolean;
  advice?: string;
  commands: Command[];
  links: DocLink[];
}

/**
 * A label and what to do for a finding; an unknown kind shows its severity,
 * kind and message. clusterPatch: the finding is about a cluster patch alone.
 */
export function findingAdvice(f: Finding, node?: string, clusterPatch?: boolean): FindingAdvice {
  const info = FINDING_KINDS[f.kind];
  if (!info) {
    return { label: f.kind, unknown: true, commands: [], links: [] };
  }
  return {
    label: info.label,
    unknown: false,
    advice: (clusterPatch && info.clusterPatchAdvice) || info.adviceFor?.(f) || info.advice,
    commands: info.commands?.(f, node) ?? [],
    links: info.links ?? [],
  };
}

// ---------------------------------------------------------------- Answers

/** What an approval is bound to: a ClusterUpgrade's release, or the rollout's settings hash. */
export type Binding = { release: string } | { settingsHash: string };

/** An approval of either kind. */
export interface AnyApproval {
  remediation: string;
  target: ObjectRef;
  node?: string;
  decision?: ApprovalDecision | string;
  uid?: string;
  release?: string;
  settingsHash?: string;
}

/** Apply, also when the decision is left out (the operator reads it so). */
export function effectiveDecision(a: AnyApproval): ApprovalDecision {
  return a.decision === 'Accept' ? 'Accept' : 'Apply';
}

/**
 * Whether k4all-operator counts approval a for the operation bound to b, as
 * it decides (internal/remediation/record.go, UpgradeApprovals and
 * RolloutApprovals): a ClusterUpgrade's approval only when its release is
 * the target release, the rollout's only when its settingsHash is the
 * current one. Never without a target or hash, and never for an approval
 * that names none. Every "approved" and "accepted" of the pages, and every
 * answer the start review starts from, goes through it.
 */
export function countsFor(a: AnyApproval, b: Binding | undefined): boolean {
  if (!b) {
    return false;
  }
  return 'release' in b
    ? !!b.release && a.release === b.release
    : !!b.settingsHash && a.settingsHash === b.settingsHash;
}

/** What an approval the binding does not count was given for, in words. */
export function approvalFor(a: AnyApproval, b: Binding): string {
  if ('release' in b) {
    return a.release ? a.release : 'no release';
  }
  return a.settingsHash ? `node settings ${a.settingsHash}` : 'no settings hash';
}

/**
 * "approved for v2.7.2, not for this upgrade": answers given for other
 * releases (or settings hashes) that k4all-operator ignores for this one.
 */
export function otherAnswerText(verb: 'approved' | 'accepted', fors: string[], b: Binding): string {
  const list =
    fors.length > 1 ? `${fors.slice(0, -1).join(', ')} and ${fors[fors.length - 1]}` : fors[0];
  return `${verb} for ${list}, not for ${'release' in b ? 'this upgrade' : 'this rollout'}`;
}

/**
 * The release the Upgrades page binds approvals to. While an upgrade runs
 * (progressing, paused or failed): spec.targetRelease, the release
 * k4all-operator counts them for. Otherwise the release of the readiness
 * report, the upgrade a start would run: an approval for the release just
 * reached, or an earlier one, does not count for it. undefined when neither
 * is known.
 */
export function upgradeBinding(
  cu: Pick<ClusterUpgradeObject, 'spec' | 'status'>,
  active: boolean
): Binding | undefined {
  const release = active ? cu.spec?.targetRelease : cu.status?.readiness?.release;
  return release ? { release } : undefined;
}

/** The retry annotation is on the ClusterUpgrade, or on the ClusterConfig: k4all-operator has not read it yet. */
export function retryPending(cu: { metadata: { annotations?: Record<string, string> } }): boolean {
  return cu.metadata.annotations?.[RETRY_ANNOTATION] !== undefined;
}

export function approvalKey(a: AnyApproval): string {
  return [
    a.remediation,
    refKey(a.target),
    a.node ?? '',
    effectiveDecision(a),
    a.uid ?? '',
    a.release ?? '',
    a.settingsHash ?? '',
  ].join('|');
}

/** One answer to a finding of one node. */
export interface Answer {
  remediation: string;
  target: ObjectRef;
  decision: ApprovalDecision;
  /** Accept is written for the node's drain only; Apply for every node of the operation. */
  node?: string;
  /** The object that the person saw, when its drain loses it for good (Finding.uid). */
  uid?: string;
}

/** The answer as an approval with its binding. */
export function toApproval(answer: Answer, binding: Binding): AnyApproval {
  const a: AnyApproval = {
    remediation: answer.remediation,
    target: clone(answer.target),
    decision: answer.decision,
    ...binding,
  };
  if (answer.node) {
    a.node = answer.node;
  }
  if (answer.uid) {
    a.uid = answer.uid;
  }
  return a;
}

export function applyAnswer(option: RemediationOption): Answer {
  return { remediation: option.remediation, target: option.target, decision: 'Apply' };
}

export interface FindingChoices {
  /**
   * Gates: what k4all waits for before the drain (ceph-wait-health). Never
   * a fix to apply or approve, whatever mode the operator writes on the
   * option; an Accept of it lets one node go on.
   */
  gates: RemediationOption[];
  /** Options in mode auto: k4all applies them by itself. */
  auto: RemediationOption[];
  /** Options a person may approve (mode ask). */
  fixes: RemediationOption[];
  /** Options in mode off: reported only. */
  off: RemediationOption[];
  /** The option an Accept is written for: acknowledge when offered, else the first. */
  accept?: RemediationOption;
}

/** How a finding's options can be answered. */
export function findingChoices(f: Finding): FindingChoices {
  const options = f.remediations ?? [];
  const choices: FindingChoices = { gates: [], auto: [], fixes: [], off: [] };
  for (const o of options) {
    const action = remediationAction(o.remediation);
    if (action === 'answer') {
      continue;
    }
    if (action === 'gate') {
      choices.gates.push(o);
    } else if (o.mode === 'auto') {
      choices.auto.push(o);
    } else if (o.mode === 'off') {
      choices.off.push(o);
    } else {
      choices.fixes.push(o);
    }
  }
  if (f.severity !== 'Info') {
    choices.accept =
      options.find(o => remediationAction(o.remediation) === 'answer') ??
      choices.gates[0] ??
      options[0];
  }
  return choices;
}

/** A VM that nothing makes again after the drain, which holds the node (operator v0.9.0). */
export function vmIsLost(f: Finding): boolean {
  return f.kind === 'VMShutdown' && f.severity === 'Blocks';
}

export function acceptAnswer(f: Finding, node: string): Answer | null {
  const o = findingChoices(f).accept;
  return o
    ? {
        remediation: o.remediation,
        target: o.target,
        decision: 'Accept',
        node,
        ...(f.uid ? { uid: f.uid } : {}),
      }
    : null;
}

/**
 * The existing approval that answers this option on node: same remediation
 * and target, for node or every node (only for node with nodeOnly: the
 * operator counts an answer to Ceph's health for one node only).
 */
export function existingApproval<T extends AnyApproval>(
  approvals: T[] | undefined,
  option: Pick<RemediationOption, 'remediation' | 'target'>,
  binding: Binding,
  node: string,
  decision?: ApprovalDecision,
  nodeOnly = false
): T | undefined {
  return (approvals ?? []).find(
    a => countsFor(a, binding) && answersOption(a, option, node, decision, nodeOnly)
  );
}

/** Whether approval a answers option on node (any binding): k4all-operator's ledger.answers. */
function answersOption(
  a: AnyApproval,
  option: Pick<RemediationOption, 'remediation' | 'target'>,
  node: string,
  decision: ApprovalDecision | undefined,
  nodeOnly: boolean
): boolean {
  return (
    a.remediation === option.remediation &&
    sameRef(a.target, option.target) &&
    (nodeOnly ? a.node === node : !a.node || a.node === node) &&
    (decision === undefined || effectiveDecision(a) === decision)
  );
}

/** What the approvals that answer option on node but that the binding does not count were given for. */
function otherFors(
  approvals: AnyApproval[] | undefined,
  option: Pick<RemediationOption, 'remediation' | 'target'>,
  binding: Binding,
  node: string,
  decision: ApprovalDecision | undefined,
  nodeOnly: boolean
): string[] {
  const fors = (approvals ?? [])
    .filter(a => !countsFor(a, binding) && answersOption(a, option, node, decision, nodeOnly))
    .map(a => approvalFor(a, binding));
  return [...new Set(fors)].sort();
}

export interface FindingAnswers {
  /** Remediations with an Apply. */
  applied: string[];
  /** An Accept of any of its options. */
  accepted: boolean;
  /**
   * Apply answers given for another release (or settings hash), which the
   * operator ignores for this one, by remediation: what each was given for.
   * Only for the options not approved for this one.
   */
  appliedOther: Record<string, string[]>;
  /** Accepts given for another release (or settings hash); empty when accepted. */
  acceptedOther: string[];
  /**
   * Why an approval that names the finding is not its Accept, as
   * k4all-operator decides from v0.8.5 (ledger.accepts). decision: it lets
   * go of something that blocks, and has no `decision: Accept`. older: the pod
   * was made after it, under the name of the one that was accepted. another: it
   * has the uid of another object (from v0.9.0). Absent when accepted, or when
   * there is no such approval.
   */
  refused?: 'decision' | 'older' | 'another';
}

/**
 * What the operator adds to the message of a bare pod that holds its node
 * (or a VM that nothing makes again) when the pod is newer than its Accept
 * (ledger.answer). Only the operator knows: it compares the pod with the last
 * change of the approvals. With a uid the page knows it too.
 */
const ACCEPT_OLDER = /\bthe Accept of \S+ is older than this pod\b/;

/** Findings whose answer has to name the node: what was right for one reboot is not for the next. */
const NODE_ONLY_KINDS = ['CephNotHealthy', 'EtcdMemberAway'];

/** What a finding of node has been answered with already, for the binding and for others. */
export function findingAnswers(
  approvals: AnyApproval[] | undefined,
  f: Finding,
  binding: Binding,
  node: string
): FindingAnswers {
  const options = f.remediations ?? [];
  const nodeOnly = NODE_ONLY_KINDS.includes(f.kind);
  // An Apply of an answer or a gate applies nothing.
  const changes = options.filter(o => remediationAction(o.remediation) === 'change');
  // An Accept of any option goes on. So does any answer of acknowledge, but on
  // a finding that blocks: there it has to say Accept.
  const isAnswer = (o: RemediationOption) => remediationAction(o.remediation) === 'answer';
  const acceptDecision = (o: RemediationOption): ApprovalDecision | undefined =>
    isAnswer(o) && f.severity !== 'Blocks' ? undefined : 'Accept';
  const applied = changes
    .filter(o => !!existingApproval(approvals, o, binding, node, 'Apply', nodeOnly))
    .map(o => o.remediation);
  const names = (list: AnyApproval[]) =>
    options.some(o => !!existingApproval(list, o, binding, node, acceptDecision(o), nodeOnly));
  const all = approvals ?? [];
  // An Accept with a uid is for that object, and for no other one of its name.
  const exact = !!f.uid && names(all.filter(a => a.uid === f.uid));
  const named = exact || names(all.filter(a => !a.uid || !f.uid));
  const another = !named && names(all);
  const older = named && !exact && ACCEPT_OLDER.test(f.message ?? '');
  const accepted = named && !older;
  const undecided =
    !named &&
    !another &&
    options.some(
      o => isAnswer(o) && !!existingApproval(approvals, o, binding, node, undefined, nodeOnly)
    );
  const appliedOther: Record<string, string[]> = {};
  for (const o of changes) {
    const fors = applied.includes(o.remediation)
      ? []
      : otherFors(approvals, o, binding, node, 'Apply', nodeOnly);
    if (fors.length) {
      appliedOther[o.remediation] = fors;
    }
  }
  const acceptedOther = accepted
    ? []
    : [
        ...new Set(
          options.flatMap(o => otherFors(approvals, o, binding, node, acceptDecision(o), nodeOnly))
        ),
      ].sort();
  const refused = older ? 'older' : another ? 'another' : undecided ? 'decision' : undefined;
  return { applied, accepted, appliedOther, acceptedOther, ...(refused ? { refused } : {}) };
}

/**
 * The JSON Patch that adds one answer to the approvals at path (spec.approvals
 * of the ClusterUpgrade, spec.nodes.rollout.approvals of the ClusterConfig).
 * An existing list gets an `add .../-`: an append keeps what others wrote
 * meanwhile, so it needs no precondition. A missing list is created, guarded
 * by the generation. Empty when the same approval is there already.
 *
 * But an Accept of a pod is for the pod that was there: k4all-operator counts
 * it from the last change of the approvals (from v0.8.5), and a patch that
 * changes nothing leaves that time as it is. So the same Accept is written once
 * more, or, when it is there more than once, all but one are taken out: the
 * list changes either way, in one write. One with a uid needs none of it.
 */
export function addApprovalOps(
  obj: Versioned & { spec?: unknown },
  path: Path,
  approval: AnyApproval
): JsonPatchOp[] {
  const list = getIn(obj, path);
  if (Array.isArray(list)) {
    const same = (list as AnyApproval[]).flatMap((a, i) =>
      approvalKey(a) === approvalKey(approval) ? [i] : []
    );
    const ofPod =
      effectiveDecision(approval) === 'Accept' && approval.target.kind === 'Pod' && !approval.uid;
    if (same.length > 0 && !ofPod) {
      return [];
    }
    if (same.length > 1) {
      return [
        precondition(obj),
        ...same
          .slice(1)
          .reverse()
          .map(i => ({ op: 'remove' as const, path: `${toPointer(path)}/${i}` })),
      ];
    }
    return [{ op: 'add', path: `${toPointer(path)}/-`, value: clone(approval) }];
  }
  const spec = isPlainObject(obj.spec) ? obj.spec : {};
  const desired = setIn(spec, path.slice(1), [clone(approval)]);
  const ops =
    obj.spec === undefined
      ? [{ op: 'add' as const, path: '/spec', value: desired }]
      : diffToOps(obj.spec, desired, ['spec']);
  return [precondition(obj), ...ops];
}

/** A remediation of one object: the fix that failed. */
export type FixRef = Pick<RemediationOption, 'remediation' | 'target'>;

/**
 * The approvals at index of the list that make k4all-operator apply fix on
 * node: Apply, for every node or this one, counted for the binding.
 */
export function standingApprovals(
  approvals: AnyApproval[] | undefined,
  fix: FixRef,
  node: string,
  binding: Binding | undefined
): number[] {
  return (approvals ?? []).flatMap((a, i) =>
    countsFor(a, binding) && answersOption(a, fix, node, 'Apply', false) ? [i] : []
  );
}

/**
 * The JSON Patch that answers a finding with another fix instead of one
 * that failed. k4all-operator applies the first option, in offer order,
 * that an Apply approval names, so the failed fix's approvals for node
 * (standingApprovals) are removed and the new approval appended. Removing
 * goes by index, so it is guarded by the generation; with nothing to remove
 * it is addApprovalOps. Empty when there is nothing to change.
 */
export function replaceApprovalOps(
  obj: Versioned & { spec?: unknown },
  path: Path,
  failed: FixRef,
  node: string,
  binding: Binding,
  approval: AnyApproval
): JsonPatchOp[] {
  const list = getIn(obj, path);
  const approvals = Array.isArray(list) ? (list as AnyApproval[]) : [];
  const remove = standingApprovals(approvals, failed, node, binding);
  if (remove.length === 0) {
    return addApprovalOps(obj, path, approval);
  }
  const pointer = toPointer(path);
  const ops: JsonPatchOp[] = [precondition(obj)];
  for (const i of [...remove].reverse()) {
    ops.push({ op: 'remove', path: `${pointer}/${i}` });
  }
  const left = approvals.filter((_, i) => !remove.includes(i));
  if (!left.some(a => approvalKey(a) === approvalKey(approval))) {
    ops.push({ op: 'add', path: `${pointer}/-`, value: clone(approval) });
  }
  return ops;
}

// ------------------------------------------------------------ A failed fix

export const REMEDIATION_FAILED = 'RemediationFailed';
/** The prefix of a record's message when its apply failed (k4all-operator remediation.ApplyFailedPrefix). */
export const APPLY_FAILED_PREFIX = 'apply failed: ';
/** The prefix when putting it back failed (remediation.RestoreFailedPrefix): no RemediationFailed then. */
export const RESTORE_FAILED_PREFIX = 'restore failed: ';

/** Where the fix of a node's finding is looked up: one that failed, or one that is applied. */
export interface FixContext {
  /** The operation's records (status.remediations of the ClusterUpgrade, status.nodes.remediations of the ClusterConfig). */
  records?: RemediationRecordStatus[];
  /** The node's findings in the readiness report: the finding the fix answered, with its other fixes. */
  findings?: Finding[];
  /** An Accept keeps a fix in mode auto from being applied (operator v0.8.3, acceptStopsAuto). */
  acceptStopsAuto?: boolean;
}

export interface FailedFix {
  /** The remediation that failed and its object. */
  fix: FixRef;
  /** The fix as an option (the finding's, else the report's): its mode, risk and summary. */
  option?: RemediationOption;
  /** Its record, Failed in its apply (the newest for that fix and node). */
  record?: RemediationRecordStatus;
  /** Why it failed: the record's message without its prefix. */
  why?: string;
  /** The finding of the report that the fix answered. */
  answered?: Finding;
  /** The other fixes of that finding a person may approve instead (mode ask). */
  others: RemediationOption[];
}

function sameFix(a: FixRef, b: FixRef): boolean {
  return a.remediation === b.remediation && sameRef(a.target, b.target);
}

/**
 * What a RemediationFailed finding of node is about; undefined for another
 * kind, or when neither the finding nor a record names the fix.
 *
 * k4all-operator's finding names the object the fix changed and, in its
 * remediations, only the fix that failed (none when the write itself was
 * refused). The record says why; the readiness report holds the finding
 * the fix answered, with the fixes it offered besides.
 */
export function failedFix(f: Finding, node: string, ctx: FixContext = {}): FailedFix | undefined {
  if (f.kind !== REMEDIATION_FAILED) {
    return undefined;
  }
  const offered = (f.remediations ?? []).find(o => remediationAction(o.remediation) === 'change');
  const failedApply = (r: RemediationRecordStatus) =>
    r.phase === 'Failed' &&
    !(r.message ?? '').startsWith(RESTORE_FAILED_PREFIX) &&
    r.node === node &&
    (offered ? sameFix(r, offered) : sameRef(r.target, f.object));
  // status.remediations is in the order they were applied: the last is this hop's.
  const record = [...(ctx.records ?? [])].reverse().find(failedApply);
  const fix: FixRef | undefined = offered ?? record;
  if (!fix) {
    return undefined;
  }
  const answered = (ctx.findings ?? []).find(
    x => x.kind !== REMEDIATION_FAILED && (x.remediations ?? []).some(o => sameFix(o, fix))
  );
  const option = offered ?? answered?.remediations?.find(o => sameFix(o, fix));
  const message = record?.message ?? '';
  return {
    fix: { remediation: fix.remediation, target: fix.target },
    option,
    record,
    why: message.startsWith(APPLY_FAILED_PREFIX)
      ? message.slice(APPLY_FAILED_PREFIX.length)
      : message || undefined,
    answered,
    others: answered ? findingChoices(answered).fixes.filter(o => !sameFix(o, fix)) : [],
  };
}

/**
 * The record of a fix of finding f that k4all is applying, or has applied, on
 * node. An Accept does not take such a change back: k4all does, when the node
 * is done, or at a pause before the node is cordoned (k4all-operator#231).
 */
export function appliedFix(
  f: Finding,
  node: string,
  records: RemediationRecordStatus[] | undefined
): RemediationRecordStatus | undefined {
  const fixes = (f.remediations ?? []).filter(o => remediationAction(o.remediation) === 'change');
  return (records ?? []).find(
    r =>
      (r.phase === 'Applying' || r.phase === 'Applied') &&
      r.node === node &&
      fixes.some(o => sameFix(o, r))
  );
}

/**
 * What the card of finding f says of its applied fix, in place of the Accept:
 * how to go on without it. A pause puts the change back while the node is not
 * cordoned; what has to change before the resume, so that k4all does not
 * apply it again:
 * - an Apply approval goes: it wins over an Accept;
 * - a fix in mode auto is accepted, or set to ask where an Accept does not
 *   stop it (an operator before v0.8.3) or cannot be given: a paused rollout
 *   lists no finding, a paused upgrade has them in its report.
 */
export function appliedFixText(
  applied: RemediationRecordStatus,
  f: Finding,
  approvals: AnyApproval[] | undefined,
  binding: Binding | undefined,
  acceptStopsAuto: boolean
): string {
  const made =
    `k4all has applied "${remediationTitle(applied.remediation)}" for this node` +
    (applied.remediation === 'vm-migrate-first'
      ? '. A VM that has moved stays where it went.'
      : ', and puts the change back when the node is done.') +
    ' An Accept does not undo it.';
  if (f.kind === 'EvictionRefused') {
    return `${made} The node is cordoned already: it is too late to go on without it.`;
  }
  const rollout = !!binding && 'settingsHash' in binding;
  const answers = binding ? findingAnswers(approvals, f, binding, applied.node) : undefined;
  const accepted = !!answers?.accepted;
  const auto = (f.remediations ?? []).some(o => sameFix(o, applied) && o.mode === 'auto');
  const steps = [`pause the ${rollout ? 'rollout' : 'upgrade'} before the node is cordoned`];
  if (answers?.applied.length) {
    const list = rollout
      ? 'spec.nodes.rollout.approvals of the ClusterConfig'
      : 'spec.approvals of the ClusterUpgrade';
    steps.push(`remove your approval from ${list}`);
  }
  if (auto && !(acceptStopsAuto && (accepted || !rollout))) {
    steps.push('set the fix to ask in Settings → Upgrades');
  }
  if (!rollout && !accepted) {
    steps.push('accept this finding under "Before you upgrade"');
  }
  const resume = accepted
    ? 'then resume: your Accept counts from then on'
    : rollout && f.severity === 'Blocks'
    ? 'then resume, and accept this finding when it holds the node again'
    : 'then resume';
  return `${made} To go on without it: ${[...steps, resume].join(', ')}.`;
}

// ------------------------------------------------- Retry of one failed fix

/**
 * The record a failed-fix card's Retry names (operator v0.7.1): the card's
 * fix and target on its node, Failed, in the hop under way; undefined
 * without one. Its id is a hash of fix, target, node and hop, so at most one
 * record matches.
 */
export function retryRecord(
  records: RemediationRecordStatus[] | undefined,
  fix: FixRef,
  node: string,
  currentHop: string | undefined
): RemediationRecordStatus | undefined {
  if (!currentHop) {
    return undefined;
  }
  return (records ?? []).find(
    r => r.phase === 'Failed' && r.node === node && r.hop === currentHop && sameFix(r, fix)
  );
}

/** The ids of the retry-remediation annotation, as the operator reads them: comma-separated, blanks ignored. */
export function retryRecordIds(value: string | undefined): string[] {
  return (value ?? '')
    .split(',')
    .map(id => id.trim())
    .filter(id => id !== '');
}

/** The annotation's value with id added, after the ids still there (another card's retry not read yet). */
export function withRetryRecordId(value: string | undefined, id: string): string {
  const ids = retryRecordIds(value);
  return (ids.includes(id) ? ids : [...ids, id]).join(',');
}

/**
 * What Retry on a failed-fix card of the ClusterUpgrade does:
 * - record (operator v0.7.1, perRecord): the retry-remediation annotation
 *   with the record's id, that fix only; pending while the annotation names it;
 * - wide (an older operator): the retry annotation, which applies every
 *   failed fix of the node again; pending while it is there;
 * - rollout: the node-settings rollout, whose panel has the button for all;
 * - none: perRecord, but no record of this fix in the hop under way. No
 *   Retry then, never the wide one, which would re-apply the node's other
 *   fixes (gpillon/k4all-operator#100).
 */
export type CardRetry =
  | { kind: 'record'; id: string; pending: boolean }
  | { kind: 'wide'; pending: boolean }
  | { kind: 'rollout' }
  | { kind: 'none' };

export function cardRetry(
  cu: Pick<ClusterUpgradeObject, 'metadata' | 'status'>,
  fix: FixRef,
  node: string,
  perRecord: boolean
): CardRetry {
  if (!perRecord) {
    return { kind: 'wide', pending: retryPending(cu) };
  }
  const record = retryRecord(cu.status?.remediations, fix, node, cu.status?.currentHop);
  if (!record) {
    return { kind: 'none' };
  }
  const asked = retryRecordIds(cu.metadata.annotations?.[RETRY_REMEDIATION_ANNOTATION]);
  return { kind: 'record', id: record.id, pending: asked.includes(record.id) };
}

/**
 * What a failed-fix card says of its Retry, as the operator that reads it
 * behaves; retry undefined: the node-settings rollout before operator v0.9.0,
 * which has none.
 * Operator v0.7.1 retries the record only; a fix retried while another
 * failed fix holds its node waits for that one (gpillon/k4all-operator#110),
 * and a fix answered otherwise (an Accept, another option approved) is not
 * applied again (gpillon/k4all-operator#100).
 */
export function retryCaption(retry: CardRetry | undefined): string {
  switch (retry?.kind) {
    case undefined:
      return 'The node-settings rollout has no retry: accept, or approve another fix.';
    case 'record':
      return (
        'Retry applies this fix again, and only this one. If another fix of this node failed ' +
        'too, this one waits until that one is answered. A fix you accepted, or whose finding ' +
        'has another option approved, is not applied again: withdraw that answer first.'
      );
    case 'rollout':
      return 'Try again, above, applies this fix again. Or accept, or approve another fix.';
    case 'wide':
      return (
        'Retry applies it again (the retry annotation on the ClusterUpgrade; it also retries ' +
        'a node whose drain failed).'
      );
    case 'none':
      return (
        'No Retry: k4all-operator lists no failed record of this fix in the hop under way. ' +
        'Accept, or approve another fix.'
      );
  }
}

/** The tooltip of "retry asked" on a failed-fix card. */
export function retryPendingTitle(retry: CardRetry): string {
  return retry.kind === 'record'
    ? 'The retry-remediation annotation names this fix: k4all-operator applies it again at ' +
        'its next reconcile, then removes the annotation.'
    : 'The retry annotation is set: k4all-operator applies the fix again at its next ' +
        'reconcile, then removes it.';
}

// --------------------------------------------- A fix that waits for its node

/** Record phases done with: a fix whose record is so is applied again (k4all-operator forApply). */
const RECORD_DONE = ['Restored', 'Superseded'];

/**
 * A fix k4all-operator will apply for the node's drain, but not now: the
 * node is held by something else (gpillon/k4all#204).
 */
export interface WaitingFix {
  fix: FixRef;
  /** The fix as the node's finding offers it. */
  option: RemediationOption;
  /** The finding of the node's readiness it answers. */
  finding: Finding;
  /** Chosen by an Apply approval, or by its mode auto. */
  by: 'approval' | 'auto';
  /** What holds the node meanwhile: its blockers, failed fixes first, each object once. */
  waitsFor: Finding[];
}

function fixOfFailed(f: Finding): FixRef {
  return f.remediations?.[0] ?? { remediation: '', target: f.object };
}

/**
 * The fixes of a node that wait while something else holds it, as
 * k4all-operator decides (internal/remediation/ledger, answer and Next):
 * while a finding still holds the node before its cordon, nothing new is
 * applied for it, also not a fix it would apply. After Retry on one of two
 * failed fixes, the retried record is dropped and its fix waits for the other
 * (gpillon/k4all-operator#110): it is in no blocker and has no record.
 *
 * For node, Pending (not cordoned) with blockers, in the hop under way: each
 * finding of its readiness (Blocks or Disrupts, not among the blockers) whose
 * answer chooses a fix (the first option in offer order, that changes
 * something and is not off, with an Apply approval counted for the target,
 * for every node or this one, else with mode auto where the catalog allows
 * it; an option whose apply failed for the node in this hop is skipped), when
 * that fix has no record for the node in the hop, or one put back. Each fix
 * once. With acceptStopsAuto (operator v0.8.3) an Accept of the finding keeps
 * its fixes in mode auto from being applied.
 */
export function waitingFixes(
  cu: Pick<ClusterUpgradeObject, 'spec' | 'status'>,
  node: string,
  acceptStopsAuto = false
): WaitingFix[] {
  const st = cu.status?.nodes?.find(n => n.name === node);
  const blockers = st?.blockers ?? [];
  const hop = cu.status?.currentHop;
  const binding = upgradeBinding(cu, true);
  if (!st || st.phase !== 'Pending' || blockers.length === 0 || !hop || !binding) {
    return [];
  }
  const records = (cu.status?.remediations ?? []).filter(r => r.node === node && r.hop === hop);
  const failedApply = (o: FixRef) =>
    records.some(
      r =>
        sameFix(r, o) &&
        r.phase === 'Failed' &&
        !(r.message ?? '').startsWith(RESTORE_FAILED_PREFIX)
    );
  const live = (o: FixRef) => records.some(r => sameFix(r, o) && !RECORD_DONE.includes(r.phase));
  const findingRef = (f: Finding) => `${f.kind}|${refKey(f.object)}`;
  const listed = new Set(blockers.map(findingRef));
  const failed = blockers.filter(b => b.kind === REMEDIATION_FAILED);
  const waitsFor: Finding[] = [];
  for (const b of [...failed, ...blockers.filter(b => b.kind !== REMEDIATION_FAILED)]) {
    if (!waitsFor.some(x => findingRef(x) === findingRef(b))) {
      waitsFor.push(b);
    }
  }
  const findings = cu.status?.readiness?.nodes?.find(n => n.name === node)?.findings ?? [];
  const out: WaitingFix[] = [];
  const fixes = new Set<string>();
  for (const f of findings) {
    if (f.severity === 'Info' || f.kind === REMEDIATION_FAILED || listed.has(findingRef(f))) {
      continue;
    }
    const candidates = (f.remediations ?? []).filter(
      o => remediationAction(o.remediation) === 'change' && o.mode !== 'off' && !failedApply(o)
    );
    const approved = candidates.find(
      o => !!existingApproval(cu.spec?.approvals, o, binding, node, 'Apply')
    );
    const accepted =
      acceptStopsAuto && findingAnswers(cu.spec?.approvals, f, binding, node).accepted;
    const auto =
      approved || accepted
        ? undefined
        : candidates.find(o => o.mode === 'auto' && !!catalogEntry(o.remediation)?.autoAllowed);
    const chosen = approved ?? auto;
    if (!chosen || live(chosen) || failed.some(b => sameFix(fixOfFailed(b), chosen))) {
      continue;
    }
    const key = `${chosen.remediation}|${refKey(chosen.target)}`;
    if (fixes.has(key)) {
      continue;
    }
    fixes.add(key);
    out.push({
      fix: { remediation: chosen.remediation, target: chosen.target },
      option: chosen,
      finding: f,
      by: approved ? 'approval' : 'auto',
      waitsFor,
    });
  }
  return out;
}

/** "a, b and c" */
function listText(items: string[]): string {
  return items.length > 1
    ? `${items.slice(0, -1).join(', ')} and ${items[items.length - 1]}`
    : items[0] ?? '';
}

/** What a waiting fix waits for, in words. */
export function waitingText(w: WaitingFix, node: string): string {
  const names = w.waitsFor.map(f => {
    if (f.kind === REMEDIATION_FAILED) {
      const fix = fixOfFailed(f);
      return `the failed fix ${remediationTitle(fix.remediation)} on ${refText(fix.target)}`;
    }
    return `${findingAdvice(f).label} on ${refText(f.object)}`;
  });
  const anyFailed = w.waitsFor.some(f => f.kind === REMEDIATION_FAILED);
  return (
    `Not applied yet: it waits until ${listText(names)} ${names.length > 1 ? 'are' : 'is'} ` +
    `answered${anyFailed ? ' (Retry, Accept, or another fix)' : ''}: ` +
    `k4all-operator applies nothing new for ${node} while something holds it.`
  );
}

/** Accept of a failed fix: the node goes on without it (the operator accepts any option of the finding it answered). */
export function acceptFailedAnswer(failed: FailedFix, node: string): Answer {
  return {
    remediation: failed.fix.remediation,
    target: failed.fix.target,
    decision: 'Accept',
    node,
  };
}

// ------------------------------------------------------ Pre-approve choices

/** Identifies a finding of a node across report refreshes. */
export function findingKey(node: string, f: Finding): string {
  return `${node}|${f.kind}|${refKey(f.object)}`;
}

/** The answers chosen for one finding: fixes to apply, and whether to go on without one. */
export interface Choice {
  apply: string[];
  accept: boolean;
}

/** By findingKey. */
export type Selection = Record<string, Choice>;

/** Findings that can be answered: Blocks and Disrupts with an option. */
export function answerable(f: Finding): boolean {
  return f.severity !== 'Info' && (f.remediations ?? []).length > 0;
}

/** The selection the existing approvals of the binding make for the report. */
export function initialSelection(
  report: ReadinessReport | undefined,
  approvals: AnyApproval[] | undefined,
  binding: Binding
): Selection {
  const sel: Selection = {};
  for (const n of report?.nodes ?? []) {
    for (const f of n.findings ?? []) {
      if (!answerable(f)) {
        continue;
      }
      const ans = findingAnswers(approvals, f, binding, n.name);
      const fixes = findingChoices(f).fixes.map(o => o.remediation);
      const apply = ans.applied.filter(id => fixes.includes(id));
      if (apply.length || ans.accepted) {
        sel[findingKey(n.name, f)] = {
          apply: f.severity === 'Blocks' ? apply.slice(0, 1) : apply,
          accept: ans.accepted && !(f.severity === 'Blocks' && apply.length > 0),
        };
      }
    }
  }
  return sel;
}

/**
 * "Approve all safe fixes": every fix with risk None, the first one for a
 * finding that blocks (one choice each). Go on (acknowledge) is never safe:
 * the disruption happens, and on bare pods the drain deletes them.
 */
export function safeSelection(report: ReadinessReport | undefined, from: Selection): Selection {
  const sel: Selection = { ...from };
  for (const n of report?.nodes ?? []) {
    for (const f of n.findings ?? []) {
      if (!answerable(f)) {
        continue;
      }
      const safe = findingChoices(f)
        .fixes.filter(o => o.risk === 'None')
        .map(o => o.remediation);
      if (safe.length === 0) {
        continue;
      }
      const key = findingKey(n.name, f);
      const cur = sel[key] ?? { apply: [], accept: false };
      sel[key] =
        f.severity === 'Blocks'
          ? { apply: [safe[0]], accept: false }
          : { apply: [...new Set([...cur.apply, ...safe])], accept: false };
    }
  }
  return sel;
}

export interface PreApproval {
  /** The release being started. */
  release: string;
  /** The answers chosen in the review. */
  answers: Answer[];
  /** The options the review showed, per node: approvals answering them are replaced. */
  shown: { node: string; remediation: string; target: ObjectRef }[];
}

/** The answers of a selection, for the report's findings. */
export function selectionAnswers(
  report: ReadinessReport | undefined,
  selection: Selection
): PreApproval['answers'] {
  const out: Answer[] = [];
  for (const n of report?.nodes ?? []) {
    for (const f of n.findings ?? []) {
      const choice = selection[findingKey(n.name, f)];
      if (!choice || !answerable(f)) {
        continue;
      }
      const options = f.remediations ?? [];
      for (const id of choice.apply) {
        const o = options.find(x => x.remediation === id);
        if (o) {
          out.push(applyAnswer(o));
        }
      }
      const acc = choice.accept ? acceptAnswer(f, n.name) : null;
      if (acc) {
        out.push(acc);
      }
    }
  }
  return out;
}

/** The options a review of the report shows, per node. */
export function shownOptions(report: ReadinessReport | undefined): PreApproval['shown'] {
  const out: PreApproval['shown'] = [];
  for (const n of report?.nodes ?? []) {
    for (const f of n.findings ?? []) {
      if (!answerable(f)) {
        continue;
      }
      for (const o of f.remediations ?? []) {
        out.push({ node: n.name, remediation: o.remediation, target: o.target });
      }
    }
  }
  return out;
}

/**
 * spec.approvals after a pre-approve: the approvals of the release that
 * answer an option the review showed are replaced by the chosen answers (an
 * unchanged answer keeps its approval as it was); every other approval stays.
 */
export function mergePreApproval(
  existing: RemediationApproval[] | undefined,
  pre: PreApproval
): RemediationApproval[] {
  const binding = { release: pre.release };
  const covers = (a: RemediationApproval) =>
    a.release === pre.release &&
    pre.shown.some(
      s =>
        s.remediation === a.remediation &&
        sameRef(s.target, a.target) &&
        (!a.node || a.node === s.node)
    );
  const covered = (existing ?? []).filter(covers);
  const kept = (existing ?? []).filter(a => !covers(a));
  const out: RemediationApproval[] = [...kept];
  const seen = new Set(out.map(approvalKey));
  for (const ans of pre.answers) {
    const same = covered.find(
      a =>
        a.remediation === ans.remediation &&
        sameRef(a.target, ans.target) &&
        effectiveDecision(a) === ans.decision &&
        a.uid === ans.uid &&
        (!a.node || !ans.node || a.node === ans.node)
    );
    const approval = (same ?? toApproval(ans, binding)) as RemediationApproval;
    const key = approvalKey(approval);
    if (!seen.has(key)) {
      seen.add(key);
      out.push(clone(approval));
    }
  }
  return out;
}

// ------------------------------------------------------------------ View

/** Headlamp's own namespace on k4all, and the label of its pod (the Headlamp chart). */
export const HEADLAMP_NAMESPACE = 'headlamp';
export const HEADLAMP_POD_SELECTOR = 'app.kubernetes.io/name=headlamp';

/** The kubectl commands to follow the upgrade while this page is gone. */
export const FOLLOW_COMMANDS: Command[] = [
  { command: 'kubectl get clusterupgrade k4all -w', where: 'with kubectl' },
  {
    command: 'kubectl get events --field-selector involvedObject.name=k4all',
    where: 'with kubectl',
  },
];

export interface NodeCard extends NodeReadiness {
  findings: Finding[];
  /** This page goes away while this node drains: Headlamp's pod runs here. */
  headlamp?: 'moves' | 'pinned';
}

export interface ReadinessView {
  report: ReadinessReport;
  /** status.readiness.message, else built from the summary. */
  headline: string;
  /** hops > 1: the counts are per hop. */
  perHop: boolean;
  hops: number;
  checkedAt?: string;
  dryRun: boolean;
  release?: string;
  /**
   * The check had no release: none was ahead (operator v0.7.1 sends
   * release "" then, k4all-operator#112).
   */
  noRelease: boolean;
  /** The report is for another release than the one asked about. */
  otherRelease?: string;
  cluster: Finding[];
  nodes: NodeCard[];
  /** The release is a cluster patch alone: no node drains, only the cluster's findings count. */
  clusterOnly: boolean;
}

function plural(n: number, one: string, many = `${one}s`): string {
  return `${n} ${n === 1 ? one : many}`;
}

/** A headline from the counts, for a report without a message. */
export function summaryHeadline(report: ReadinessReport): string {
  const s = report.summary ?? {};
  const parts: string[] = [];
  if (s.blocks) {
    parts.push(`${plural(s.blocks, 'thing')} will stop the upgrade`);
  }
  if (s.vmShutdowns) {
    parts.push(
      `${plural(s.vmShutdowns, 'VM')} will shut down${
        s.vmsDownUntilNodeBack ? `, ${s.vmsDownUntilNodeBack} until their node is back` : ''
      }`
    );
  }
  if (s.disrupts) {
    parts.push(`${plural(s.disrupts, 'disruption')}`);
  }
  return parts.length ? parts.join(', ') : 'Nothing stops or disrupts the upgrade';
}

/**
 * The report for a cluster patch alone: the findings about the whole cluster.
 * What a node's drain would do does not count, also when the report is for
 * another release and has it. The operator's sentence stays only when it is
 * about this release with no hop.
 */
export function clusterOnlyReport(report: ReadinessReport, release?: string): ReadinessReport {
  const count = (severity: string) =>
    (report.cluster ?? []).filter(f => f.severity === severity).length;
  const own =
    report.hops === 0 && !report.nodes?.length && (!release || report.release === release);
  return {
    ...report,
    hops: 0,
    nodes: [],
    summary: { blocks: count('Blocks'), disrupts: count('Disrupts'), info: count('Info') },
    message: own ? report.message : undefined,
  };
}

/** Is Headlamp's pod pinned to this node (a PinnedToNode finding in Headlamp's namespace)? */
function headlampPinned(findings: Finding[]): boolean {
  return findings.some(f => f.kind === 'PinnedToNode' && f.object.namespace === HEADLAMP_NAMESPACE);
}

/**
 * The report as the page shows it. `release` is the release being started
 * (the review), or the target of the running upgrade; `headlampNode` the
 * node Headlamp's pod runs on, when known.
 */
export function readinessView(
  full: ReadinessReport,
  opts: { release?: string; headlampNode?: string; clusterOnly?: boolean } = {}
): ReadinessView {
  const report = opts.clusterOnly ? clusterOnlyReport(full, opts.release) : full;
  const hops = report.hops ?? 1;
  const nodes = (report.nodes ?? []).map((n): NodeCard => {
    const findings = sortFindings(n.findings);
    const pinned = headlampPinned(findings);
    return {
      ...n,
      findings,
      headlamp: pinned ? 'pinned' : opts.headlampNode === n.name ? 'moves' : undefined,
    };
  });
  return {
    report,
    // The operator's sentence says "per hop" itself; one built here says it too.
    headline: report.message || `${summaryHeadline(report)}${hops > 1 ? ', per hop' : ''}`,
    perHop: hops > 1,
    hops,
    checkedAt: report.checkedAt,
    dryRun: report.dryRun === true,
    release: report.release || undefined,
    noRelease: report.release === '',
    otherRelease:
      opts.release && report.release && report.release !== opts.release
        ? report.release
        : undefined,
    cluster: sortFindings(report.cluster),
    nodes,
    clusterOnly: opts.clusterOnly === true,
  };
}

// ---------------------------------------------------------------- Records

export const RECORD_PHASE: Record<
  string,
  { label: string; tone: 'success' | 'info' | 'warning' | 'error' | 'neutral'; busy?: boolean }
> = {
  Applying: { label: 'Applying', tone: 'info', busy: true },
  Applied: { label: 'Applied', tone: 'warning' },
  Restoring: { label: 'Putting back', tone: 'info', busy: true },
  Restored: { label: 'Put back', tone: 'success' },
  Superseded: { label: 'Changed by someone else', tone: 'neutral' },
  Failed: { label: 'Failed', tone: 'error' },
};

/** Put back now acts on a record that still holds a change: not Restored, Restoring or Superseded. */
export function canRestore(phase: string | undefined): boolean {
  return phase === 'Applying' || phase === 'Applied' || phase === 'Failed';
}
