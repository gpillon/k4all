/*
 * The Add node page's requests: the NodeJoinRequests (polled, a 404 means
 * that the operator does not have the kind), the code or the file of one
 * request, and what the user may do.
 *
 * The code is asked for once, when the page shows it, the file at each
 * download, and both are handed to the caller only. An error of that request never carries what the API server
 * sent: a reader of the page, or of a log, must not find the code in it.
 */

import { ApiProxy } from '@kinvolk/headlamp-plugin/lib';
import React from 'react';
import { classifyError } from '../model/errors';
import { EtcdPod } from '../model/machineJoin';
import { decodeVolume, NodeProfile, servesForm, servesMachineControl } from '../model/nodeFile';
import {
  decodeCode,
  JoinRole,
  newJoinRequest,
  newMachineRequest,
  NodeJoinMachine,
  NodeJoinRequestObject,
  SharedAddress,
  sharedAddress,
} from '../model/nodeJoin';
import { writeQuery } from '../model/patch';
import { K4ALL_GROUP, K4ALL_GROUP_VERSION, NodeLike } from '../model/types';
import { listItems, OPERATOR_NAMESPACE, Polled, usePolled } from './clusterObjects';

export const JOIN_PATH = `/apis/${K4ALL_GROUP_VERSION}/nodejoinrequests`;
const CRD_PATH = `/apis/apiextensions.k8s.io/v1/customresourcedefinitions/nodejoinrequests.${K4ALL_GROUP}`;
const KUBEADM_PATH = '/api/v1/namespaces/kube-system/configmaps/kubeadm-config';
const ETCD_PATH =
  '/api/v1/namespaces/kube-system/pods?labelSelector=component%3Detcd%2Ctier%3Dcontrol-plane';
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

/**
 * Whether the Node of a machine that joined is not in the cluster any more.
 * Only the API server's 404 for that name says so: the live list can be old,
 * or not there.
 */
export function useNodeGone(r: NodeJoinRequestObject, nodes: NodeLike[]): boolean {
  const name = r.status?.phase === 'Joined' ? r.status.nodeName : undefined;
  const look = !!name && !nodes.some(n => n.metadata.name === name);
  const path = `/api/v1/nodes/${encodeURIComponent(name ?? '')}`;
  return usePolled(look ? path : null, () => ApiProxy.request(path), null).missing && look;
}

const post = (request: object) =>
  ApiProxy.request(`${JOIN_PATH}?${writeQuery({})}`, {
    method: 'POST',
    body: JSON.stringify(request),
    headers: JSON_HEADERS,
  }) as Promise<NodeJoinRequestObject>;

export const createJoinRequest = (role: JoinRole, ttl: string, profile?: NodeProfile) =>
  post(newJoinRequest(role, ttl, profile));

/** Erases a disk of the machine, as soon as Cloister gives it the installer. */
export const createMachineRequest = (role: JoinRole, ttl: string, machine: NodeJoinMachine) =>
  post(newMachineRequest(role, ttl, machine));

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

type SecretName = { namespace: string; name: string };

/** The data of a join's Secret. What went wrong is said in the page's own words. */
async function readSecret(ref: SecretName, what: string): Promise<Record<string, string>> {
  try {
    const secret: { data?: Record<string, string> } = await ApiProxy.request(
      `/api/v1/namespaces/${encodeURIComponent(ref.namespace)}/secrets/${encodeURIComponent(
        ref.name
      )}`
    );
    return secret?.data ?? {};
  } catch (err) {
    const { kind } = classifyError(err);
    throw new Error(
      kind === 'notFound'
        ? `The ${what} is not there any more: the join is closing.`
        : kind === 'forbidden'
        ? `Your user may not read Secrets in ${ref.namespace}.`
        : `The ${what} could not be read. Try again.`
    );
  }
}

export async function readJoinCode(ref: SecretName): Promise<string> {
  return decodeCode((await readSecret(ref, 'code')).code);
}

/** The file for the new machine. The caller hands it to the browser and keeps nothing. */
export async function readJoinFile(ref: SecretName): Promise<Uint8Array> {
  return decodeVolume((await readSecret(ref, 'file'))['k4allnode.iso']);
}

export interface ServedForms {
  profile: boolean;
  machine: boolean;
  /** The machine can also become a control plane. */
  machineControl: boolean;
}
const NO_FORMS: ServedForms = { profile: false, machine: false, machineControl: false };

/**
 * Whether the served NodeJoinRequest has the fields for a file, and for a
 * machine of Cloister: an operator without them would refuse the request.
 * Asked every 30 s; an answer stays when a later question fails.
 */
export function useServedForms(): ServedForms {
  const crd = usePolled(
    CRD_PATH,
    async () => {
      const served = await ApiProxy.request(CRD_PATH);
      return {
        profile: servesForm(served, 'profile'),
        machine: servesForm(served, 'machine'),
        machineControl: servesMachineControl(served),
      };
    },
    NO_FORMS
  );
  return crd.value ?? NO_FORMS;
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

/** Asked every 10 s while it is wanted: the members of etcd; null when they are not known. */
export function useEtcdPods(wanted: boolean): EtcdPod[] | null {
  const path = wanted ? ETCD_PATH : null;
  return usePolled(path, () => listItems<EtcdPod>(ETCD_PATH), [], POLL_MS).value;
}

export interface JoinRights {
  checking: boolean;
  create: boolean;
  delete: boolean;
  /** Read the Secret with the code and the file. */
  readCode: boolean;
}

/**
 * Only a clear no counts as a no: when the question itself fails, the page
 * goes on, and the API server refuses the request if it has to.
 */
export async function mayI(attributes: Record<string, string>): Promise<boolean> {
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
