/*
 * The Add node page's requests: the NodeJoinRequests (polled, a 404 means
 * that the operator does not have the kind), the code of one request, and
 * what the user may do.
 *
 * The code is asked for once, when the page shows it, and is handed to the
 * caller only. An error of that request never carries what the API server
 * sent: a reader of the page, or of a log, must not find the code in it.
 */

import { ApiProxy } from '@kinvolk/headlamp-plugin/lib';
import React from 'react';
import { classifyError } from '../model/errors';
import {
  decodeCode,
  JoinRole,
  newJoinRequest,
  NodeJoinRequestObject,
  SharedAddress,
  sharedAddress,
} from '../model/nodeJoin';
import { writeQuery } from '../model/patch';
import { K4ALL_GROUP, K4ALL_GROUP_VERSION } from '../model/types';
import { listItems, OPERATOR_NAMESPACE, Polled, usePolled } from './clusterObjects';

export const JOIN_PATH = `/apis/${K4ALL_GROUP_VERSION}/nodejoinrequests`;
const KUBEADM_PATH = '/api/v1/namespaces/kube-system/configmaps/kubeadm-config';
const ACCESS_PATH = '/apis/authorization.k8s.io/v1/selfsubjectaccessreviews';
const JSON_HEADERS = { 'Content-Type': 'application/json', Accept: 'application/json' };

const POLL_MS = 10000;
/** While a join is open, or a node that joined is not Ready yet. */
const POLL_FAST_MS = 2000;

export interface JoinRequests extends Polled<NodeJoinRequestObject[]> {
  /** Asks again now (after a write). */
  refresh: () => void;
}

export function useJoinRequests(fast: boolean): JoinRequests {
  const [nonce, setNonce] = React.useState(0);
  const list = usePolled<NodeJoinRequestObject[]>(
    `${JOIN_PATH}#${nonce}`,
    () => listItems<NodeJoinRequestObject>(JOIN_PATH),
    [],
    fast ? POLL_FAST_MS : POLL_MS
  );
  const refresh = React.useCallback(() => setNonce(n => n + 1), []);
  return { ...list, refresh };
}

export function createJoinRequest(role: JoinRole, ttl: string): Promise<NodeJoinRequestObject> {
  return ApiProxy.request(`${JOIN_PATH}?${writeQuery({})}`, {
    method: 'POST',
    body: JSON.stringify(newJoinRequest(role, ttl)),
    headers: JSON_HEADERS,
  }) as Promise<NodeJoinRequestObject>;
}

/** Deletes the request; the operator then closes the join. One that is gone already is fine. */
export async function deleteJoinRequest(r: NodeJoinRequestObject): Promise<void> {
  try {
    await ApiProxy.request(`${JOIN_PATH}/${encodeURIComponent(r.metadata.name)}`, {
      method: 'DELETE',
      headers: JSON_HEADERS,
    });
  } catch (err) {
    if ((err as { status?: number })?.status !== 404) {
      throw err;
    }
  }
}

export async function readJoinCode(ref: { namespace: string; name: string }): Promise<string> {
  let secret: { data?: Record<string, string> };
  try {
    secret = await ApiProxy.request(
      `/api/v1/namespaces/${encodeURIComponent(ref.namespace)}/secrets/${encodeURIComponent(
        ref.name
      )}`
    );
  } catch (err) {
    const { kind } = classifyError(err);
    throw new Error(
      kind === 'notFound'
        ? 'The code is not there any more: the join is closing.'
        : kind === 'forbidden'
        ? `Your user may not read Secrets in ${ref.namespace}.`
        : 'The code could not be read. Try again.'
    );
  }
  return decodeCode(secret?.data?.code);
}

/** Asked every 30 s: whether the control planes share an API address. */
export function useSharedAddress(): SharedAddress {
  const cm = usePolled<SharedAddress>(
    KUBEADM_PATH,
    async () => {
      const body = (await ApiProxy.request(KUBEADM_PATH)) as { data?: Record<string, string> };
      return sharedAddress(body?.data?.ClusterConfiguration);
    },
    'unknown'
  );
  return cm.value ?? 'unknown';
}

export interface JoinRights {
  checking: boolean;
  create: boolean;
  delete: boolean;
  /** Read the Secret with the code. */
  readCode: boolean;
}

/**
 * Only a clear no counts as a no: when the question itself fails, the page
 * goes on, and the API server refuses the request if it has to.
 */
async function mayI(attributes: Record<string, string>): Promise<boolean> {
  try {
    const review = (await ApiProxy.request(ACCESS_PATH, {
      method: 'POST',
      body: JSON.stringify({
        apiVersion: 'authorization.k8s.io/v1',
        kind: 'SelfSubjectAccessReview',
        spec: { resourceAttributes: attributes },
      }),
      headers: JSON_HEADERS,
    })) as { status?: { allowed?: boolean } };
    return review?.status?.allowed !== false;
  } catch {
    return true;
  }
}

export function useJoinRights(): JoinRights {
  const [rights, setRights] = React.useState<JoinRights>({
    checking: true,
    create: false,
    delete: false,
    readCode: false,
  });
  React.useEffect(() => {
    let cancelled = false;
    const join = { group: K4ALL_GROUP, resource: 'nodejoinrequests' };
    Promise.all([
      mayI({ ...join, verb: 'create' }),
      mayI({ ...join, verb: 'delete' }),
      mayI({ group: '', resource: 'secrets', verb: 'get', namespace: OPERATOR_NAMESPACE }),
    ]).then(([create, del, readCode]) => {
      if (!cancelled) {
        setRights({ checking: false, create, delete: del, readCode });
      }
    });
    return () => {
      cancelled = true;
    };
  }, []);
  return rights;
}
