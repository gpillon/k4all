/*
 * The Network page's requests: the lists it reads (bridges, networks,
 * tests, firewall rules; nmstate's and Multus' objects), and its writes.
 * Every write carries fieldManager=k4all-headlamp and strict field
 * validation; creates and spec changes are first sent as a server-side dry
 * run by the review.
 *
 * The lists are polled, faster while a change is on its way or a test
 * runs: a 404 means the kind is not served (an older operator, no nmstate,
 * no Multus), which the page reads as an answer, not as an error.
 */

import { ApiProxy } from '@kinvolk/headlamp-plugin/lib';
import React from 'react';
import { BridgeUse, bridgeUse, hasAttachment, MachineLike, PodLike } from '../model/bridgeUse';
import { classifyError } from '../model/errors';
import {
  buildNetworkPatch,
  ciliumDevicePatch,
  confirmPatch,
  newNetworkObject,
  undoPlan,
} from '../model/networkConfirm';
import {
  AttachmentDefinitionObject,
  ClusterNetworkObject,
  FirewallRuleObject,
  NETWORK_API_VERSION,
  NETWORK_KIND,
  NetworkBridgeObject,
  NetworkResource,
  NetworkTestObject,
  NmstatePolicyObject,
  NodeNetworkStateObject,
} from '../model/networkTypes';
import { JsonPatchOp, writeQuery } from '../model/patch';
import { K4ALL_GROUP, K4ALL_GROUP_VERSION } from '../model/types';
import { listItems, Polled, usePolled } from './clusterObjects';
import { useK4allDiscovery } from './discovery';

export const NETWORK_PATHS = {
  networkbridges: `/apis/${K4ALL_GROUP_VERSION}/networkbridges`,
  clusternetworks: `/apis/${K4ALL_GROUP_VERSION}/clusternetworks`,
  networktests: `/apis/${K4ALL_GROUP_VERSION}/networktests`,
  firewallrules: `/apis/${K4ALL_GROUP_VERSION}/firewallrules`,
  nodeNetworkStates: '/apis/nmstate.io/v1beta1/nodenetworkstates',
  policies: '/apis/nmstate.io/v1/nodenetworkconfigurationpolicies',
  enactments: '/apis/nmstate.io/v1beta1/nodenetworkconfigurationenactments',
  attachments: '/apis/k8s.cni.cncf.io/v1/network-attachment-definitions',
  pods: '/api/v1/pods',
  machines: '/apis/kubevirt.io/v1/virtualmachines',
};

export const POLL_MS = 5000;
export const POLL_FAST_MS = 2000;

/** A list, polled; `nonce` asks again now. A null path skips the request. */
function useList<T>(path: string | null, intervalMs: number, nonce: number): Polled<T[]> {
  return usePolled<T[]>(
    path === null ? null : `${path}#${nonce}`,
    () => listItems<T>(path!),
    [],
    intervalMs
  );
}

export interface NetworkLists {
  bridges: Polled<NetworkBridgeObject[]>;
  networks: Polled<ClusterNetworkObject[]>;
  tests: Polled<NetworkTestObject[]>;
  firewallRules: Polled<FirewallRuleObject[]>;
  /** Asks every list again now (after a write). */
  refresh: () => void;
}

/** The four k4all lists of the page. fast: a change or a test is under way. */
export function useNetworkLists(fast: boolean): NetworkLists {
  const [nonce, setNonce] = React.useState(0);
  const interval = fast ? POLL_FAST_MS : POLL_MS;
  const bridges = useList<NetworkBridgeObject>(NETWORK_PATHS.networkbridges, interval, nonce);
  const networks = useList<ClusterNetworkObject>(NETWORK_PATHS.clusternetworks, interval, nonce);
  const tests = useList<NetworkTestObject>(NETWORK_PATHS.networktests, interval, nonce);
  const firewallRules = useList<FirewallRuleObject>(NETWORK_PATHS.firewallrules, interval, nonce);
  const refresh = React.useCallback(() => setNonce(n => n + 1), []);
  return { bridges, networks, tests, firewallRules, refresh };
}

/**
 * The bridges and networks for the Overview's notice of a change that
 * waits: asked only when the operator serves them (an operator before the
 * Network page answers every list with a 404), every ten seconds.
 */
export function useWaitingNetworkLists(): {
  bridges: NetworkBridgeObject[];
  networks: ClusterNetworkObject[];
} {
  const { present, resources } = useK4allDiscovery();
  // Resources unknown (discovery failed, not with a 404): ask, the lists say what is wrong.
  const served = (resource: NetworkResource) =>
    present === true && (resources === null || resources.has(resource));
  const bridges = useList<NetworkBridgeObject>(
    served('networkbridges') ? NETWORK_PATHS.networkbridges : null,
    10000,
    0
  );
  const networks = useList<ClusterNetworkObject>(
    served('clusternetworks') ? NETWORK_PATHS.clusternetworks : null,
    10000,
    0
  );
  return { bridges: bridges.value ?? [], networks: networks.value ?? [] };
}

/** nmstate's view of every node; asked only when the page needs it. */
export function useNodeNetworkStates(enabled: boolean): Polled<NodeNetworkStateObject[]> {
  return useList<NodeNetworkStateObject>(
    enabled ? NETWORK_PATHS.nodeNetworkStates : null,
    30000,
    0
  );
}

export interface RawObjects {
  policies: Polled<NmstatePolicyObject[]>;
  enactments: Polled<NmstatePolicyObject[]>;
  attachments: Polled<AttachmentDefinitionObject[]>;
}

/** The objects behind bridges and networks, for the Advanced tab. */
export function useRawObjects(enabled: boolean): RawObjects {
  return {
    policies: useList<NmstatePolicyObject>(enabled ? NETWORK_PATHS.policies : null, 10000, 0),
    enactments: useList<NmstatePolicyObject>(enabled ? NETWORK_PATHS.enactments : null, 10000, 0),
    attachments: useList<AttachmentDefinitionObject>(
      enabled ? NETWORK_PATHS.attachments : null,
      10000,
      0
    ),
  };
}

/**
 * What uses a bridge now, asked right before it is deleted. An error is not
 * an empty list: a kind that cannot be read is named in unread. "No such
 * kind" (404: no Multus, no KubeVirt) counts as none only when its
 * CustomResourceDefinition is not there either, as for the operator: an API
 * server that still starts answers the same. The VMs are read only when an
 * attachment names the bridge. Without one only a pod left over from a deleted
 * attachment can be on it: a user who may not list pods is then told
 * (podsUnseen), and can still delete a bridge.
 */
export async function readBridgeUse(bridge: string): Promise<BridgeUse> {
  const unread: string[] = [];
  const statusOf = (err: unknown) => (err as { status?: number })?.status;
  const absent = (crd: string) =>
    ApiProxy.request(`/apis/apiextensions.k8s.io/v1/customresourcedefinitions/${crd}`).then(
      () => false,
      err => statusOf(err) === 404
    );
  const read = async <T>(path: string, what: string, crd?: string): Promise<T[]> => {
    try {
      return await listItems<T>(path);
    } catch (err) {
      if (!(statusOf(err) === 404 && crd && (await absent(crd)))) {
        unread.push(what);
      }
      return [];
    }
  };
  const [networks, attachments] = await Promise.all([
    read<ClusterNetworkObject>(NETWORK_PATHS.clusternetworks, 'networks'),
    read<AttachmentDefinitionObject>(
      NETWORK_PATHS.attachments,
      'NetworkAttachmentDefinitions',
      'network-attachment-definitions.k8s.cni.cncf.io'
    ),
  ]);
  const attachable = hasAttachment(bridge, attachments);
  let podsUnseen = false;
  const readPods = async (): Promise<PodLike[]> => {
    try {
      return await listItems<PodLike>(NETWORK_PATHS.pods);
    } catch (err) {
      if (!attachable && statusOf(err) === 403) {
        podsUnseen = true;
      } else {
        unread.push('pods');
      }
      return [];
    }
  };
  const [pods, machines] = await Promise.all([
    readPods(),
    attachable
      ? read<MachineLike>(NETWORK_PATHS.machines, 'virtual machines', 'virtualmachines.kubevirt.io')
      : [],
  ]);
  return bridgeUse(bridge, { networks, attachments, pods, machines, unread, podsUnseen });
}

// ------------------------------------------------------------------ writes

const JSON_HEADERS = { 'Content-Type': 'application/json', Accept: 'application/json' };

export function networkObjectPath(resource: NetworkResource, name: string): string {
  return `${NETWORK_PATHS[resource]}/${encodeURIComponent(name)}`;
}

export function getNetworkObject<T>(resource: NetworkResource, name: string): Promise<T> {
  return ApiProxy.request(networkObjectPath(resource, name)) as Promise<T>;
}

export function createNetworkObject<T>(
  resource: NetworkResource,
  body: unknown,
  dryRun: boolean
): Promise<T> {
  return ApiProxy.request(`${NETWORK_PATHS[resource]}?${writeQuery({ dryRun })}`, {
    method: 'POST',
    body: JSON.stringify(body),
    headers: JSON_HEADERS,
  }) as Promise<T>;
}

export function patchNetworkObject<T>(
  resource: NetworkResource,
  name: string,
  ops: JsonPatchOp[],
  dryRun: boolean
): Promise<T> {
  return ApiProxy.request(`${networkObjectPath(resource, name)}?${writeQuery({ dryRun })}`, {
    method: 'PATCH',
    body: JSON.stringify(ops),
    headers: { 'Content-Type': 'application/json-patch+json', Accept: 'application/json' },
  }) as Promise<T>;
}

/**
 * Deletes an object; with preconditions, only if it is still the object
 * read (same uid and resourceVersion), else the API server answers 409.
 */
export function deleteNetworkObject(
  resource: NetworkResource,
  name: string,
  preconditions?: { uid?: string; resourceVersion?: string }
): Promise<unknown> {
  return ApiProxy.request(networkObjectPath(resource, name), {
    method: 'DELETE',
    headers: JSON_HEADERS,
    ...(preconditions
      ? {
          body: JSON.stringify({ apiVersion: 'v1', kind: 'DeleteOptions', preconditions }),
        }
      : {}),
  });
}

export type StoredObject = {
  metadata: {
    name?: string;
    uid?: string;
    generation?: number;
    resourceVersion?: string;
    annotations?: Record<string, string>;
  };
  spec?: unknown;
};

export interface SentChange<T> {
  /** What the API server answered: the object (stored, or as a dry run would store it). */
  result: T;
  /** What was sent: the new object, or the JSON Patch. */
  sent: unknown;
  /** A change: the object as read right before it was sent. */
  current?: StoredObject;
}

/**
 * A create (base null) or a spec change of a bridge, a network or a
 * firewall rule, with the confirm timeout in the same request. A change is
 * built on the object read right before sending (buildNetworkPatch): the
 * spec and its generation test from base, the object the user edited, the
 * annotation from the object as it is now, so an annotation written since
 * (the operator's last-confirmed-spec) is never lost. Read and sent again
 * on a conflict, at most three times; a newer generation keeps failing the
 * test and comes back as the conflict. null: the spec does not change.
 */
export async function sendNetworkChange<T>(
  resource: NetworkResource,
  name: string,
  base: StoredObject | null,
  spec: unknown,
  timeout: string | null,
  dryRun: boolean
): Promise<SentChange<T> | null> {
  if (!base) {
    const body = newNetworkObject(NETWORK_API_VERSION, NETWORK_KIND[resource], name, spec, timeout);
    return { result: await createNetworkObject<T>(resource, body, dryRun), sent: body };
  }
  if (buildNetworkPatch(base, spec, timeout).length === 0) {
    return null;
  }
  for (let attempt = 0; ; attempt++) {
    const current = await getNetworkObject<StoredObject>(resource, name);
    const ops = buildNetworkPatch(base, spec, timeout, current);
    try {
      return {
        result: await patchNetworkObject<T>(resource, name, ops, dryRun),
        sent: ops,
        current,
      };
    } catch (err) {
      if (attempt >= 2 || classifyError(err).kind !== 'conflict') {
        throw err;
      }
    }
  }
}

/**
 * "Keep the change": confirms the generation, in a merge patch on that one
 * annotation (confirmPatch).
 */
export function confirmNetworkChange(
  resource: NetworkResource,
  name: string,
  generation: number
): Promise<unknown> {
  return ApiProxy.request(`${networkObjectPath(resource, name)}?${writeQuery({ dryRun: false })}`, {
    method: 'PATCH',
    body: JSON.stringify(confirmPatch(generation)),
    headers: { 'Content-Type': 'application/merge-patch+json', Accept: 'application/json' },
  });
}

/**
 * "I added it to Cilium's devices": the annotation on the bridge, in a
 * merge patch on that one key (ciliumDevicePatch).
 */
export function declareCiliumDevice(bridge: string): Promise<unknown> {
  return ApiProxy.request(
    `${networkObjectPath('networkbridges', bridge)}?${writeQuery({ dryRun: false })}`,
    {
      method: 'PATCH',
      body: JSON.stringify(ciliumDevicePatch()),
      headers: { 'Content-Type': 'application/merge-patch+json', Accept: 'application/json' },
    }
  );
}

/**
 * "Undo now": what the operator does at the deadline, without waiting for
 * it (undoPlan). The object is read first, and whether it goes back or is
 * deleted is decided on that read: the patch tests its generation, the
 * delete its uid and resourceVersion. Read and sent again once when someone
 * changed it between. Returns what was done.
 */
export async function undoNetworkChange(
  resource: NetworkResource,
  name: string
): Promise<'deleted' | 'restored' | 'nothing'> {
  for (let attempt = 0; ; attempt++) {
    const obj = await getNetworkObject<NetworkBridgeObject | ClusterNetworkObject>(resource, name);
    const plan = undoPlan(obj);
    if (plan.kind === 'none') {
      return 'nothing';
    }
    try {
      if (plan.kind === 'delete') {
        await deleteNetworkObject(resource, name, plan.preconditions);
        return 'deleted';
      }
      await patchNetworkObject(resource, name, plan.ops, false);
      return 'restored';
    } catch (err) {
      if (attempt > 0 || classifyError(err).kind !== 'conflict') {
        throw err;
      }
    }
  }
}

// ------------------------------------------------------------- permissions

export interface NetworkPermissions {
  checking: boolean;
  /** Create, patch and delete bridges and networks. */
  edit: boolean;
  /** Create and delete tests. */
  test: boolean;
  /** Create, patch and delete firewall rules. */
  firewall: boolean;
}

async function allowed(resource: string, verb: string): Promise<boolean> {
  try {
    const review = (await ApiProxy.request(
      '/apis/authorization.k8s.io/v1/selfsubjectaccessreviews',
      {
        method: 'POST',
        body: JSON.stringify({
          apiVersion: 'authorization.k8s.io/v1',
          kind: 'SelfSubjectAccessReview',
          spec: { resourceAttributes: { group: K4ALL_GROUP, resource, verb } },
        }),
        headers: JSON_HEADERS,
      }
    )) as { status?: { allowed?: boolean } };
    return review?.status?.allowed === true;
  } catch {
    return false;
  }
}

/** What the user may write on the Network page (SelfSubjectAccessReviews). */
export function useNetworkPermissions(enabled: boolean): NetworkPermissions {
  const [perms, setPerms] = React.useState<NetworkPermissions>({
    checking: true,
    edit: false,
    test: false,
    firewall: false,
  });
  React.useEffect(() => {
    if (!enabled) {
      return;
    }
    let cancelled = false;
    Promise.all([
      allowed('networkbridges', 'patch'),
      allowed('clusternetworks', 'patch'),
      allowed('networktests', 'create'),
      allowed('firewallrules', 'patch'),
    ]).then(([bridges, networks, test, firewall]) => {
      if (!cancelled) {
        setPerms({ checking: false, edit: bridges && networks, test, firewall });
      }
    });
    return () => {
      cancelled = true;
    };
  }, [enabled]);
  return perms;
}
