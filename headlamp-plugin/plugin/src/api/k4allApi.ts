/*
 * Writes to the k4all custom resources. Every write is a JSON Patch with a
 * precondition, sent with fieldManager=k4all-headlamp and strict field
 * validation; settings changes are first sent as a server-side dry run.
 */

import { ApiProxy } from '@kinvolk/headlamp-plugin/lib';
import { approvalProblem, SwitchApproval } from '../model/cni';
import { classifyError } from '../model/errors';
import { withProbe } from '../model/nfs';
import { withRolloutPaused } from '../model/nodeSettings';
import { escapePointerToken, Path, setIn } from '../model/objects';
import {
  annotationMergePatch,
  buildSpecPatch,
  JsonPatchOp,
  precondition,
  Versioned,
  writeQuery,
} from '../model/patch';
import {
  addApprovalOps,
  Binding,
  FixRef,
  replaceApprovalOps,
  retryRecordIds,
  withRetryRecordId,
} from '../model/readiness';
import {
  CHECK_READINESS_ANNOTATION,
  CLUSTER_UPGRADE_NAME,
  ClusterConfigObject,
  ClusterConfigSpec,
  ClusterUpgradeObject,
  CNI_SWITCH_APPROVED_ANNOTATION,
  ComponentManagement,
  FORCE_RESYNC_ANNOTATION,
  NFS_PROBE_ANNOTATION,
  NodeRolloutApproval,
  ReleaseManifestObject,
  RemediationApproval,
  RESTORE_ANNOTATION,
  RETRY_ANNOTATION,
  RETRY_REMEDIATION_ANNOTATION,
} from '../model/types';
import { apiPath, K4allResource } from './resources';

type Resource = K4allResource;

async function jsonPatch<T>(
  resource: Resource,
  name: string,
  ops: JsonPatchOp[],
  dryRun: boolean
): Promise<T> {
  return ApiProxy.request(`${apiPath(resource, name)}?${writeQuery({ dryRun })}`, {
    method: 'PATCH',
    body: JSON.stringify(ops),
    headers: { 'Content-Type': 'application/json-patch+json', Accept: 'application/json' },
  }) as Promise<T>;
}

export function patchClusterConfig(
  name: string,
  ops: JsonPatchOp[],
  dryRun: boolean
): Promise<ClusterConfigObject> {
  return jsonPatch<ClusterConfigObject>('clusterconfigs', name, ops, dryRun);
}

export function getClusterConfig(name: string): Promise<ClusterConfigObject> {
  return ApiProxy.request(apiPath('clusterconfigs', name)) as Promise<ClusterConfigObject>;
}

/**
 * Changes the spec at once, outside any settings draft: a JSON Patch of what
 * change does to the latest ClusterConfig, guarded by its generation, rebuilt
 * and sent again once when someone saved in between.
 */
async function changeSpecNow(
  name: string,
  change: (spec: ClusterConfigSpec) => ClusterConfigSpec
): Promise<ClusterConfigObject> {
  for (let attempt = 0; ; attempt++) {
    const cc = await getClusterConfig(name);
    const ops = buildSpecPatch(cc, change(cc.spec ?? {}));
    if (ops.length === 0) {
      return cc;
    }
    try {
      return await patchClusterConfig(name, ops, false);
    } catch (err) {
      if (attempt > 0 || classifyError(err).kind !== 'conflict') {
        throw err;
      }
    }
  }
}

/**
 * Pauses or resumes the node-settings rollout (spec.nodes.rollout.paused),
 * like Pause on the Upgrades page.
 */
export function setNodeRolloutPaused(name: string, paused: boolean): Promise<ClusterConfigObject> {
  return changeSpecNow(name, spec => withRolloutPaused(spec, paused));
}

/** Turns on Cloister's boot server, and leaves hosted clusters as they are. */
export function turnOnBootServer(name: string): Promise<ClusterConfigObject> {
  return changeSpecNow(name, spec =>
    setIn(spec, ['features', 'cloister', 'bootServer', 'enabled'], true)
  );
}

/**
 * Asks k4all-operator for a new probe of an NFS class (operator v0.7.0):
 * adds the entry to the ClusterConfig's nfs-probe annotation (names,
 * comma-separated), which the operator removes once those probes started.
 * A merge patch on that key only, guarded by the resourceVersion read so a
 * name another user asked for meanwhile is not lost; read and sent again
 * on a conflict.
 */
export async function requestNfsProbe(name: string, entry: string): Promise<ClusterConfigObject> {
  for (let attempt = 0; ; attempt++) {
    const cc = await getClusterConfig(name);
    const value = withProbe(cc.metadata.annotations?.[NFS_PROBE_ANNOTATION], entry);
    try {
      return (await ApiProxy.request(
        `${apiPath('clusterconfigs', name)}?${writeQuery({ dryRun: false })}`,
        {
          method: 'PATCH',
          body: JSON.stringify({
            metadata: {
              resourceVersion: cc.metadata.resourceVersion,
              annotations: { [NFS_PROBE_ANNOTATION]: value },
            },
          }),
          headers: { 'Content-Type': 'application/merge-patch+json', Accept: 'application/json' },
        }
      )) as ClusterConfigObject;
    } catch (err) {
      if (attempt >= 2 || classifyError(err).kind !== 'conflict') {
        throw err;
      }
    }
  }
}

/**
 * Approves the CNI switch: the annotation cni-switch-approved on the
 * ClusterConfig. This stops the cluster, so the report is read again first
 * and the write is guarded by the resourceVersion of that read: an approval
 * never covers a report the admin has not seen (approvalProblem).
 */
export async function approveCniSwitch(
  name: string,
  approval: SwitchApproval
): Promise<ClusterConfigObject> {
  for (let attempt = 0; ; attempt++) {
    const cc = await getClusterConfig(name);
    const problem = approvalProblem(cc, approval);
    if (problem) {
      throw new Error(problem);
    }
    try {
      return (await ApiProxy.request(
        `${apiPath('clusterconfigs', name)}?${writeQuery({ dryRun: false })}`,
        {
          method: 'PATCH',
          body: JSON.stringify({
            metadata: {
              resourceVersion: cc.metadata.resourceVersion,
              annotations: { [CNI_SWITCH_APPROVED_ANNOTATION]: JSON.stringify(approval) },
            },
          }),
          headers: { 'Content-Type': 'application/merge-patch+json', Accept: 'application/json' },
        }
      )) as ClusterConfigObject;
    } catch (err) {
      if (attempt >= 2 || classifyError(err).kind !== 'conflict') {
        throw err;
      }
    }
  }
}

/**
 * Asks the operator to re-apply one component (or "all") through the
 * force-resync annotation. A merge patch: other annotations are left alone.
 */
export function forceResync(
  rm: ReleaseManifestObject,
  target: string
): Promise<ReleaseManifestObject> {
  return ApiProxy.request(
    `${apiPath('releasemanifests', rm.metadata.name)}?${writeQuery({ dryRun: false })}`,
    {
      method: 'PATCH',
      body: JSON.stringify(annotationMergePatch(FORCE_RESYNC_ANNOTATION, target)),
      headers: { 'Content-Type': 'application/merge-patch+json', Accept: 'application/json' },
    }
  ) as Promise<ReleaseManifestObject>;
}

/**
 * Sets spec.components[component].management. Guarded by the ReleaseManifest
 * generation: a release sync between load and click makes it fail cleanly.
 */
export function setManagement(
  rm: ReleaseManifestObject,
  component: string,
  management: ComponentManagement
): Promise<ReleaseManifestObject> {
  const pointer = `/spec/components/${escapePointerToken(component)}/management`;
  const ops: JsonPatchOp[] = [precondition(rm), { op: 'add', path: pointer, value: management }];
  return jsonPatch('releasemanifests', rm.metadata.name, ops, false);
}

/** JSON Patch on the ClusterUpgrade "k4all" (spec writes, guarded by its generation). */
export function patchClusterUpgrade(
  ops: JsonPatchOp[],
  dryRun: boolean
): Promise<ClusterUpgradeObject> {
  return jsonPatch<ClusterUpgradeObject>('clusterupgrades', CLUSTER_UPGRADE_NAME, ops, dryRun);
}

export function getClusterUpgrade(): Promise<ClusterUpgradeObject> {
  return ApiProxy.request(
    apiPath('clusterupgrades', CLUSTER_UPGRADE_NAME)
  ) as Promise<ClusterUpgradeObject>;
}

/** Sets one annotation (a merge patch on that key only). */
function annotate(path: string, key: string, value: string): Promise<unknown> {
  return ApiProxy.request(`${path}?${writeQuery({ dryRun: false })}`, {
    method: 'PATCH',
    body: JSON.stringify(annotationMergePatch(key, value)),
    headers: { 'Content-Type': 'application/merge-patch+json', Accept: 'application/json' },
  });
}

/** Sets one annotation on the ClusterUpgrade "k4all". */
function annotateClusterUpgrade(key: string, value: string): Promise<ClusterUpgradeObject> {
  return annotate(
    apiPath('clusterupgrades', CLUSTER_UPGRADE_NAME),
    key,
    value
  ) as Promise<ClusterUpgradeObject>;
}

/**
 * Asks the operator (v0.9.0) to try the rollout of spec.nodes again: the same
 * annotation, on the ClusterConfig. It removes it.
 */
export function retryNodeRollout(name: string): Promise<ClusterConfigObject> {
  return annotate(
    apiPath('clusterconfigs', name),
    RETRY_ANNOTATION,
    'now'
  ) as Promise<ClusterConfigObject>;
}

/**
 * Asks the operator to retry the nodes whose hop failed: sets the retry
 * annotation (any value; a timestamp here), which the operator consumes. A
 * merge patch on that key only, like force-resync.
 */
export function retryClusterUpgrade(at: Date = new Date()): Promise<ClusterUpgradeObject> {
  return annotateClusterUpgrade(RETRY_ANNOTATION, at.toISOString());
}

/**
 * Asks the operator to retry one remediation record (operator v0.7.1,
 * gpillon/k4all-operator#100): its id in the retry-remediation annotation,
 * after the ids of another card's retry the operator has not read yet. A
 * merge patch on that key, built on the object just read and sent with its
 * resourceVersion, as requestNfsProbe does: the operator removes the
 * annotation after the reconcile that read it, and a patch on an older
 * object would set those ids again. Read and sent again on a conflict, at
 * most three times; nothing is sent when the id is there.
 */
export async function retryRemediation(id: string): Promise<ClusterUpgradeObject> {
  for (let attempt = 0; ; attempt++) {
    const cu = await getClusterUpgrade();
    const current = cu.metadata.annotations?.[RETRY_REMEDIATION_ANNOTATION];
    if (retryRecordIds(current).includes(id)) {
      return cu;
    }
    try {
      return (await ApiProxy.request(
        `${apiPath('clusterupgrades', CLUSTER_UPGRADE_NAME)}?${writeQuery({ dryRun: false })}`,
        {
          method: 'PATCH',
          body: JSON.stringify({
            metadata: {
              resourceVersion: cu.metadata.resourceVersion,
              annotations: { [RETRY_REMEDIATION_ANNOTATION]: withRetryRecordId(current, id) },
            },
          }),
          headers: { 'Content-Type': 'application/merge-patch+json', Accept: 'application/json' },
        }
      )) as ClusterUpgradeObject;
    } catch (err) {
      if (attempt >= 2 || classifyError(err).kind !== 'conflict') {
        throw err;
      }
    }
  }
}

/**
 * Asks the operator for a new readiness check, with dry-run evictions
 * (operator v0.7.0): the check-readiness annotation, any value (a
 * timestamp here). The operator removes it after the check.
 */
export function checkClusterUpgradeReadiness(at: Date = new Date()): Promise<ClusterUpgradeObject> {
  return annotateClusterUpgrade(CHECK_READINESS_ANNOTATION, at.toISOString());
}

/**
 * Asks the operator to put back a remediation record now, whatever its
 * node's state (operator v0.7.0): the restore annotation, the record id.
 */
export function restoreRemediation(id: string): Promise<ClusterUpgradeObject> {
  return annotateClusterUpgrade(RESTORE_ANNOTATION, id);
}

const UPGRADE_APPROVALS: Path = ['spec', 'approvals'];
const ROLLOUT_APPROVALS: Path = ['spec', 'nodes', 'rollout', 'approvals'];

/**
 * Writes the approvals on the latest object: build makes the patch from it
 * (addApprovalOps, replaceApprovalOps), once more on the newer object when
 * someone saved in between.
 */
async function writeApprovals<T extends Versioned & { spec?: unknown }>(
  get: () => Promise<T>,
  patch: (ops: JsonPatchOp[]) => Promise<T>,
  build: (obj: T) => JsonPatchOp[]
): Promise<T> {
  for (let attempt = 0; ; attempt++) {
    const obj = await get();
    const ops = build(obj);
    if (ops.length === 0) {
      return obj;
    }
    try {
      return await patch(ops);
    } catch (err) {
      if (attempt > 0 || classifyError(err).kind !== 'conflict') {
        throw err;
      }
    }
  }
}

/** Apply fix / Accept on the upgrade: one approval more in spec.approvals (operator v0.7.0). */
export function addClusterUpgradeApproval(
  approval: RemediationApproval
): Promise<ClusterUpgradeObject> {
  return writeApprovals(
    getClusterUpgrade,
    ops => patchClusterUpgrade(ops, false),
    obj => addApprovalOps(obj, UPGRADE_APPROVALS, approval)
  );
}

/**
 * Another fix instead of one that failed, on the upgrade: the failed fix's
 * approvals for node are withdrawn and approval added (replaceApprovalOps).
 */
export function replaceClusterUpgradeApproval(
  failed: FixRef,
  node: string,
  approval: RemediationApproval
): Promise<ClusterUpgradeObject> {
  const binding: Binding = { release: approval.release };
  return writeApprovals(
    getClusterUpgrade,
    ops => patchClusterUpgrade(ops, false),
    obj => replaceApprovalOps(obj, UPGRADE_APPROVALS, failed, node, binding, approval)
  );
}

/** Apply fix / Accept on the node-settings rollout: spec.nodes.rollout.approvals (operator v0.7.0). */
export function addNodeRolloutApproval(
  name: string,
  approval: NodeRolloutApproval
): Promise<ClusterConfigObject> {
  return writeApprovals(
    () => getClusterConfig(name),
    ops => patchClusterConfig(name, ops, false),
    obj => addApprovalOps(obj, ROLLOUT_APPROVALS, approval)
  );
}

/** Another fix instead of one that failed, on the node-settings rollout (replaceApprovalOps). */
export function replaceNodeRolloutApproval(
  name: string,
  failed: FixRef,
  node: string,
  approval: NodeRolloutApproval
): Promise<ClusterConfigObject> {
  const binding: Binding = { settingsHash: approval.settingsHash };
  return writeApprovals(
    () => getClusterConfig(name),
    ops => patchClusterConfig(name, ops, false),
    obj => replaceApprovalOps(obj, ROLLOUT_APPROVALS, failed, node, binding, approval)
  );
}

// ------------------------------------------- Ingresses still on the nginx class

function ingressPath(namespace: string, name: string): string {
  return `/apis/networking.k8s.io/v1/namespaces/${encodeURIComponent(
    namespace
  )}/ingresses/${encodeURIComponent(name)}`;
}

/** JSON Patch on an Ingress (planMoveToTraefik), guarded by its generation. */
export function patchIngress(
  namespace: string,
  name: string,
  ops: JsonPatchOp[],
  dryRun: boolean
): Promise<unknown> {
  return ApiProxy.request(`${ingressPath(namespace, name)}?${writeQuery({ dryRun })}`, {
    method: 'PATCH',
    body: JSON.stringify(ops),
    headers: { 'Content-Type': 'application/json-patch+json', Accept: 'application/json' },
  });
}

/** Sets one annotation on a Service (merge patch on that key only). */
export function annotateService(
  namespace: string,
  name: string,
  key: string,
  value: string,
  dryRun: boolean
): Promise<unknown> {
  return ApiProxy.request(
    `/api/v1/namespaces/${encodeURIComponent(namespace)}/services/${encodeURIComponent(
      name
    )}?${writeQuery({ dryRun })}`,
    {
      method: 'PATCH',
      body: JSON.stringify(annotationMergePatch(key, value)),
      headers: { 'Content-Type': 'application/merge-patch+json', Accept: 'application/json' },
    }
  );
}
