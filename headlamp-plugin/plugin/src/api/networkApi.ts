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
import { classifyError } from '../model/errors';
import { confirmPatch, undoPlan } from '../model/networkForms';
import {
  AttachmentDefinitionObject,
  ClusterNetworkObject,
  FirewallRuleObject,
  NetworkBridgeObject,
  NetworkResource,
  NetworkTestObject,
  NmstatePolicyObject,
  NodeNetworkStateObject,
} from '../model/networkTypes';
import { JsonPatchOp, writeQuery } from '../model/patch';
import { K4ALL_GROUP, K4ALL_GROUP_VERSION } from '../model/types';
import { Polled, usePolled } from './clusterObjects';

export const NETWORK_PATHS = {
  networkbridges: `/apis/${K4ALL_GROUP_VERSION}/networkbridges`,
  clusternetworks: `/apis/${K4ALL_GROUP_VERSION}/clusternetworks`,
  networktests: `/apis/${K4ALL_GROUP_VERSION}/networktests`,
  firewallrules: `/apis/${K4ALL_GROUP_VERSION}/firewallrules`,
  nodeNetworkStates: '/apis/nmstate.io/v1beta1/nodenetworkstates',
  policies: '/apis/nmstate.io/v1/nodenetworkconfigurationpolicies',
  enactments: '/apis/nmstate.io/v1beta1/nodenetworkconfigurationenactments',
  attachments: '/apis/k8s.cni.cncf.io/v1/network-attachment-definitions',
};

export const POLL_MS = 5000;
export const POLL_FAST_MS = 2000;

async function listItems<T>(path: string): Promise<T[]> {
  const body = (await ApiProxy.request(path)) as { items?: T[] };
  return body?.items ?? [];
}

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

export function deleteNetworkObject(resource: NetworkResource, name: string): Promise<unknown> {
  return ApiProxy.request(networkObjectPath(resource, name), {
    method: 'DELETE',
    headers: JSON_HEADERS,
  });
}

/**
 * "Keep the change": confirms the generation and removes the timeout, in
 * one merge patch on those two annotations only.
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
 * "Undo now": what the operator does at the deadline, without waiting for
 * it (undoPlan). The object is read first, so the patch is made from what
 * is stored now; read and sent again once when someone changed it between.
 * Returns what was done.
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
        await deleteNetworkObject(resource, name);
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
