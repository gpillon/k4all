/*
 * What the Add node page reads of Cloister: whether the operator has the
 * setting of the boot server, whether Cloister has the values for a start from
 * the network, Cloister's own settings and its Hosts. Plain
 * requests, polled; a 404 is an answer (Cloister is not there).
 */

import { ApiProxy } from '@kinvolk/headlamp-plugin/lib';
import React from 'react';
import { K4ALL_GROUP } from '../model/types';
import {
  CLOISTER_GROUP_VERSION,
  CLOISTER_NAMESPACE,
  CloisterConfigObject,
  HostObject,
  servesBootServer,
  servesNetworkStart,
} from '../model/waitingHosts';
import { listItems, Polled, usePolled } from './clusterObjects';
import { mayI } from './nodeJoinApi';

const CRDS = '/apis/apiextensions.k8s.io/v1/customresourcedefinitions';
const CRD_PATH = `${CRDS}/clusterconfigs.${K4ALL_GROUP}`;
const MEDIA_CRD_PATH = `${CRDS}/bootmedia.${CLOISTER_GROUP_VERSION.split('/')[0]}`;
const CONFIG_PATH = `/apis/${CLOISTER_GROUP_VERSION}/cloisterconfigs/cloister`;
const HOSTS_PATH = `/apis/${CLOISTER_GROUP_VERSION}/namespaces/${CLOISTER_NAMESPACE}/hosts`;

/** A large object that changes only with an upgrade. */
const CRD_POLL_MS = 300000;
const HOSTS_POLL_MS = 10000;

export function useBootServerServed(ask: boolean): boolean {
  const crd = usePolled<boolean>(
    ask ? CRD_PATH : null,
    async () => servesBootServer(await ApiProxy.request(CRD_PATH)),
    false,
    CRD_POLL_MS
  );
  return crd.value ?? false;
}

/** false also while it is not known, and when Cloister is not there. */
export function useNetworkStartServed(): boolean {
  const crd = usePolled<boolean>(
    MEDIA_CRD_PATH,
    async () => servesNetworkStart(await ApiProxy.request(MEDIA_CRD_PATH)),
    false,
    CRD_POLL_MS
  );
  return crd.value ?? false;
}

export function useCloisterConfig(ask: boolean): Polled<CloisterConfigObject | null> {
  return usePolled<CloisterConfigObject | null>(
    ask ? CONFIG_PATH : null,
    async () => (await ApiProxy.request(CONFIG_PATH)) as CloisterConfigObject,
    null
  );
}

export function useHosts(ask: boolean): Polled<HostObject[]> {
  return usePolled<HostObject[]>(
    ask ? HOSTS_PATH : null,
    () => listItems<HostObject>(HOSTS_PATH),
    [],
    HOSTS_POLL_MS
  );
}

/** One machine as it is now, before its disk is given away; null when Cloister does not have it. */
export async function readHost(name: string): Promise<HostObject | null> {
  try {
    return (await ApiProxy.request(`${HOSTS_PATH}/${encodeURIComponent(name)}`)) as HostObject;
  } catch (err) {
    if ((err as { status?: number })?.status === 404) {
      return null;
    }
    throw err;
  }
}

/** null while asking. */
export function useMayTurnOn(ask: boolean): boolean | null {
  const [may, setMay] = React.useState<boolean | null>(null);
  React.useEffect(() => {
    if (!ask) {
      return;
    }
    let cancelled = false;
    mayI({ group: K4ALL_GROUP, resource: 'clusterconfigs', verb: 'patch' }).then(ok => {
      if (!cancelled) {
        setMay(ok);
      }
    });
    return () => {
      cancelled = true;
    };
  }, [ask]);
  return may;
}
