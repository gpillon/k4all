/*
 * The Network page's data, from K4allLive (ClusterConfig, NodeConfigs,
 * Nodes) and the page's own polled lists.
 */

import React from 'react';
import { Polled } from '../../api/clusterObjects';
import { K4allData, useK4allData } from '../../api/hooks';
import { useNetworkLists, useNetworkPermissions, useNodeNetworkStates } from '../../api/networkApi';
import { buildPageData, isBusy, needsNodeNetworkStates, NetworkPageData } from './pageData';

/**
 * true served, false 404, null no answer yet. An error other than 404 (403,
 * the API server away) counts as served: the page then shows the error
 * instead of saying the operator is too old.
 */
export function servedOf(list: Polled<unknown[]>): boolean | null {
  if (list.missing) {
    return false;
  }
  return list.value !== null || list.error ? true : null;
}

export interface NetworkPage extends NetworkPageData {
  k4all: K4allData;
  /** A list the page could not read (not a 404). */
  listError: { status?: number; message?: string } | null;
}

export function useNetworkPage(): NetworkPage {
  const k4all = useK4allData();
  const [fast, setFast] = React.useState(false);
  const lists = useNetworkLists(fast);
  const needNmstate = !k4all.loading && needsNodeNetworkStates(k4all.nodes, k4all.nodeConfigs);
  const nns = useNodeNetworkStates(needNmstate);
  const served = {
    bridges: servedOf(lists.bridges),
    networks: servedOf(lists.networks),
    tests: servedOf(lists.tests),
    firewall: servedOf(lists.firewallRules),
    nmstate: needNmstate ? servedOf(nns) : true,
  };
  const perms = useNetworkPermissions(served.bridges === true || served.firewall === true);
  const data = buildPageData({
    cc: k4all.cc,
    rm: k4all.rm,
    nodes: k4all.nodes,
    nodeConfigs: k4all.nodeConfigs,
    bridges: lists.bridges.value,
    networks: lists.networks.value,
    tests: lists.tests.value,
    firewallRules: lists.firewallRules.value,
    served,
    nodeNetworkStates: nns.value ?? [],
    perms,
    refresh: lists.refresh,
  });
  const busy = isBusy(data.bridges, data.networks, data.tests, data.firewallRules);
  React.useEffect(() => {
    setFast(busy);
  }, [busy]);
  const listError =
    (lists.bridges.value === null && lists.bridges.error) ||
    (lists.networks.value === null && lists.networks.error) ||
    (needNmstate && nns.value === null && nns.error) ||
    null;
  return { ...data, k4all, listError: listError || null };
}
