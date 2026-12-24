/*
 * The Network page: how the nodes are wired, and the bridges and networks
 * k4all makes on them.
 *
 *   NetworkPage      the route: data from the cluster
 *   NetworkPageView  everything on screen, from one NetworkPageData value
 *                    (the tests render this with fixtures)
 *
 * The tab is in the URL (?tab=), so a link can point at one.
 */

import { Icon } from '@iconify/react';
import { Router } from '@kinvolk/headlamp-plugin/lib';
import {
  Alert,
  AlertTitle,
  Box,
  Button,
  Chip,
  CircularProgress,
  Stack,
  Tab,
  Tabs,
} from '@mui/material';
import React from 'react';
import { useHistory, useLocation } from 'react-router-dom';
import { readBridgeUse } from '../../api/networkApi';
import { bridgeRows, isInstalledMainBridge, pendingChanges } from '../../model/network';
import { bridgeRisk, networkRisk } from '../../model/networkRisk';
import { isTestDone } from '../../model/networkTests';
import { MAIN_BRIDGE_NAME, NODE_REASONS } from '../../model/networkTypes';
import { vipNotices } from '../../model/networkVip';
import { whereText } from '../../model/nodeSelection';
import { LiveStatusBar } from '../common/live';
import { K4allGate, KeepalivedNotice, ReadOnlyNotice } from '../common/states';
import { Mono, PageHeader } from '../common/ui';
import { AdvancedTab } from './AdvancedTab';
import { BridgeDialog } from './BridgeDialog';
import { CiliumNotice } from './CiliumNotice';
import { ConfirmBanner } from './ConfirmBanner';
import { DeleteDialog, DeleteRequest } from './DeleteDialog';
import { FirewallDialog } from './FirewallDialog';
import { FirewallTab } from './FirewallTab';
import { HeldDeletes } from './HeldDeletes';
import { NetworkDialog, UseNetworkDialog } from './NetworkDialog';
import { ChangeRequest, NetworkReviewDialog, useNetworkSave } from './NetworkReview';
import { NetworkActions, NetworkPageData } from './pageData';
import { BridgesTab, InterfacesTab, NetworksTab } from './tables';
import { TestDialog } from './TestDialog';
import { TestsTab } from './TestsTab';
import { TopologyView } from './TopologyView';
import { useNetworkPage } from './useNetworkPage';

export const NETWORK_TABS = [
  { id: 'topology', label: 'Topology', icon: 'mdi:sitemap-outline' },
  // Interfaces, bridges, networks: the order of the topology's columns.
  { id: 'interfaces', label: 'Interfaces', icon: 'mdi:ethernet' },
  { id: 'bridges', label: 'Bridges', icon: 'mdi:bridge' },
  { id: 'networks', label: 'Networks', icon: 'mdi:lan' },
  { id: 'tests', label: 'Tests', icon: 'mdi:test-tube' },
  { id: 'firewall', label: 'Firewall', icon: 'mdi:shield-lock-outline' },
  { id: 'advanced', label: 'Advanced', icon: 'mdi:code-braces' },
] as const;
export type NetworkTabId = (typeof NETWORK_TABS)[number]['id'];

type Open =
  | { kind: 'bridge'; name?: string; nic?: string; main?: boolean }
  | { kind: 'network'; name?: string; bridge?: string }
  | { kind: 'use'; name: string; created?: boolean }
  | { kind: 'test'; network?: string; bridge?: string; iface?: string }
  | { kind: 'firewall'; name?: string }
  | { kind: 'delete'; request: DeleteRequest }
  | null;

/** Why bridges and networks cannot be managed here, when they cannot. */
function SupportNotice({ data }: { data: NetworkPageData }) {
  const { support } = data;
  if (data.loading || support.manage) {
    return null;
  }
  return (
    <Alert severity="info" icon={<Icon icon="mdi:information-outline" />} sx={{ mb: 2 }}>
      <AlertTitle>Bridges and networks cannot be managed on this cluster yet</AlertTitle>
      {support.reason}{' '}
      {data.inventory.length > 0
        ? 'Until then the page shows, read only, what nmstate reports about the nodes.'
        : ''}
      {support.nmstateMissing && (
        <Box sx={{ mt: 0.5 }}>
          nmstate is not installed either (the API group <Mono>nmstate.io</Mono> is not served), so
          nothing reports the nodes' interfaces.
        </Box>
      )}
    </Alert>
  );
}

export function NetworkPageView(props: {
  data: NetworkPageData;
  tab: NetworkTabId;
  onTab: (tab: NetworkTabId) => void;
  /** Replaces the Advanced tab's content, which reads the cluster itself. */
  advanced?: React.ReactNode;
  /** For tests: the time of the confirmation countdown. */
  now?: number;
}) {
  const { data } = props;
  const [open, setOpen] = React.useState<Open>(null);
  const [selectedTest, setSelectedTest] = React.useState<string | null>(null);
  const flow = useNetworkSave(request => {
    data.refresh();
    // A new network that workloads can attach to: show how, right away.
    const spec = request.spec as { workloadAccess?: unknown };
    if (request.resource === 'clusternetworks' && !request.base && spec?.workloadAccess) {
      setCreated({ name: request.name, spec: request.spec });
    }
  });
  const [created, setCreated] = React.useState<{ name: string; spec: unknown } | null>(null);
  const review = (request: ChangeRequest) => {
    setOpen(null);
    flow.review(request);
  };
  const tabs = NETWORK_TABS.filter(
    t =>
      (t.id !== 'firewall' || data.support.firewall) &&
      (t.id !== 'tests' || data.support.manage) &&
      ((t.id !== 'networks' && t.id !== 'bridges') || data.support.manage || data.loading)
  );
  const tab = tabs.some(t => t.id === props.tab) ? props.tab : 'topology';

  const bridge = (name: string) => data.bridges.find(b => b.metadata.name === name);
  const network = (name: string) => data.networks.find(n => n.metadata.name === name);
  const rule = (name: string) => data.firewallRules.find(r => r.metadata.name === name);

  const actions: NetworkActions = {
    newBridge: nic => setOpen({ kind: 'bridge', nic }),
    addMainBridge: () => setOpen({ kind: 'bridge', main: true }),
    editBridge: name => setOpen({ kind: 'bridge', name }),
    deleteBridge: name => {
      const b = bridge(name);
      const on = data.networks.filter(n => n.spec?.bridge === name).map(n => n.metadata.name);
      const main = name === MAIN_BRIDGE_NAME;
      const adopted = (b?.status?.nodes ?? []).filter(n => n.phase === 'Adopted');
      const takenOver = adopted.filter(n => n.reason === NODE_REASONS.waitsForTakeOver);
      const stays = adopted.filter(n => n.reason !== NODE_REASONS.waitsForTakeOver);
      // The bridge stays on every node: the delete only takes the object away.
      const installed =
        isInstalledMainBridge(name, b) &&
        (b?.status?.nodes ?? []).every(n => n.phase === 'Skipped' || stays.includes(n));
      const risk =
        b && !installed ? bridgeRisk(b, null, data.inventory, data.nodeInfos) : undefined;
      const names = (nodes: { name: string }[]) => nodes.map(n => n.name).join(', ');
      setOpen({
        kind: 'delete',
        request: {
          resource: 'networkbridges',
          name,
          what: 'bridge',
          check: () => readBridgeUse(name),
          operatorHolds: data.holdsBridgeInUse,
          typed: main,
          blocked: on.length
            ? `Bridge ${name} carries ${on.length === 1 ? 'the network' : 'the networks'} ${on.join(
                ', '
              )}. Delete ${
                on.length === 1 ? 'it' : 'them'
              } first, after the VMs and pods that are attached.`
            : undefined,
          consequences: [
            ...(installed
              ? []
              : [
                  `k4all-operator removes the bridge from ${
                    b ? whereText(b.spec?.nodeSelector, data.nodeInfos) : 'every node'
                  }, one node at a time, and gives its NICs back: they become free again.`,
                  "Where the bridge carries the node's main address, the address goes back onto the NIC.",
                ]),
            ...(main && !installed
              ? [
                  'Each node loses its main address for a moment, up to about a second, when its turn comes.',
                  "VMs and pods can then no longer attach to the nodes' own network. The bridge does not come back by itself: add it again here.",
                ]
              : []),
            ...(takenOver.length
              ? [
                  `On ${names(takenOver)} the bridge is the one of k4all's installation, and ` +
                    'k4all-operator has not taken it over yet. It does that first, then removes it.',
                ]
              : []),
            ...(stays.length
              ? [
                  `On ${names(stays)} the bridge was there before k4all managed it (Adopted). ` +
                    'k4all-operator removes only what it made: there the bridge stays.',
                ]
              : []),
          ],
          risk,
          vip: risk && vipNotices(risk, data.cc?.spec?.cluster?.ha, data.nodeKinds),
        },
      });
    },
    newNetwork: b => setOpen({ kind: 'network', bridge: b }),
    editNetwork: name => setOpen({ kind: 'network', name }),
    deleteNetwork: name => {
      const n = network(name);
      setOpen({
        kind: 'delete',
        request: {
          resource: 'clusternetworks',
          name,
          what: 'network',
          consequences: [
            'k4all-operator removes the interface of the network from every node and deletes its attachment definitions.',
            'Delete the VMs and pods that are attached first, or take them off the network. An operator that holds the delete waits for the running ones, and the delete cannot be taken back.',
            'Any other operator deletes the network under them: they keep their interface until they restart, and do not start again until the attachment is taken out of them.',
          ],
          risk: n ? networkRisk(n, null, data.inventory) : undefined,
        },
      });
    },
    useNetwork: name => setOpen({ kind: 'use', name }),
    newTest: on => setOpen({ kind: 'test', ...on }),
    openTab: id => props.onTab(id as NetworkTabId),
  };

  const waiting = pendingChanges(data.bridges, data.networks, props.now ?? Date.now()).length;
  const running = data.tests.filter(t => !isTestDone(t)).length;
  const badge: Partial<Record<NetworkTabId, number>> = { tests: running };
  const usable = bridgeRows(data.bridges, data.networks, data.inventory, data.nodeInfos).length;
  const useNet = open?.kind === 'use' ? network(open.name) : undefined;
  const createdNet = created
    ? network(created.name) ?? { metadata: { name: created.name }, spec: created.spec as never }
    : undefined;

  return (
    <Box>
      <SupportNotice data={data} />
      <KeepalivedNotice ha={data.cc?.spec?.cluster?.ha} />
      <ReadOnlyNotice
        show={data.support.manage && !data.perms.checking && !data.perms.edit}
        what="bridges and networks"
      />
      {data.support.manage && (
        <ConfirmBanner
          bridges={data.bridges}
          networks={data.networks}
          cilium={data.cilium}
          canEdit={data.canEdit}
          onDone={data.refresh}
          now={props.now}
        />
      )}
      {data.support.manage && <CiliumNotice data={data} />}
      <HeldDeletes bridges={data.bridges} networks={data.networks} />
      <Box sx={{ borderBottom: 1, borderColor: 'divider', mb: 3 }}>
        <Tabs
          value={tab}
          onChange={(_, v) => props.onTab(v)}
          variant="scrollable"
          allowScrollButtonsMobile
          aria-label="Network sections"
        >
          {tabs.map(t => (
            <Tab
              key={t.id}
              value={t.id}
              iconPosition="start"
              icon={<Icon icon={t.icon} width={18} height={18} />}
              label={badge[t.id] ? `${t.label} (${badge[t.id]} running)` : t.label}
              sx={{ minHeight: 48 }}
            />
          ))}
        </Tabs>
      </Box>

      {data.loading && data.inventory.length === 0 ? (
        <Stack alignItems="center" sx={{ py: 8 }}>
          <CircularProgress />
        </Stack>
      ) : (
        <>
          {tab === 'topology' && (
            <>
              {data.support.manage &&
                usable === 0 &&
                data.inventory.length > 0 &&
                waiting === 0 && (
                  <Alert
                    severity="info"
                    sx={{ mb: 2 }}
                    action={
                      <Button
                        color="inherit"
                        size="small"
                        disabled={!data.canEdit}
                        onClick={() => actions.newBridge()}
                      >
                        New bridge
                      </Button>
                    }
                  >
                    There is no bridge yet. To give VMs and pods, or storage, their own network,
                    make a bridge on a free NIC, then add networks to it.
                  </Alert>
                )}
              <TopologyView data={data} actions={actions} />
            </>
          )}
          {tab === 'networks' && <NetworksTab data={data} actions={actions} />}
          {tab === 'bridges' && <BridgesTab data={data} actions={actions} />}
          {tab === 'interfaces' && <InterfacesTab data={data} />}
          {tab === 'tests' && (
            <TestsTab
              data={data}
              actions={actions}
              selected={selectedTest}
              onSelect={setSelectedTest}
              onDelete={name =>
                setOpen({
                  kind: 'delete',
                  request: {
                    resource: 'networktests',
                    name,
                    what: 'test',
                    consequences: ['The result is removed. Nothing changes on the nodes.'],
                  },
                })
              }
            />
          )}
          {tab === 'firewall' && (
            <FirewallTab
              data={data}
              onNew={() => setOpen({ kind: 'firewall' })}
              onEdit={name => setOpen({ kind: 'firewall', name })}
              onDelete={name =>
                setOpen({
                  kind: 'delete',
                  request: {
                    resource: 'firewallrules',
                    name,
                    what: 'firewall rule',
                    consequences: [
                      'k4all stops opening the ports of this rule on the nodes. A port another rule or the node itself opens stays open.',
                    ],
                  },
                })
              }
            />
          )}
          {tab === 'advanced' && (props.advanced ?? <AdvancedTab />)}
        </>
      )}

      {open?.kind === 'bridge' && (
        <BridgeDialog
          data={data}
          bridge={open.name ? bridge(open.name) : undefined}
          nic={open.nic}
          main={open.main}
          onClose={() => setOpen(null)}
          onReview={review}
        />
      )}
      {open?.kind === 'network' && (
        <NetworkDialog
          data={data}
          network={open.name ? network(open.name) : undefined}
          bridge={open.bridge}
          onClose={() => setOpen(null)}
          onReview={review}
        />
      )}
      {open?.kind === 'firewall' && (
        <FirewallDialog
          data={data}
          rule={open.name ? rule(open.name) : undefined}
          onClose={() => setOpen(null)}
          onReview={review}
        />
      )}
      {open?.kind === 'test' && (
        <TestDialog
          data={data}
          network={open.network}
          bridge={open.bridge}
          iface={open.iface}
          onClose={() => setOpen(null)}
          onCreated={name => {
            setOpen(null);
            setSelectedTest(name || null);
            data.refresh();
            props.onTab('tests');
          }}
        />
      )}
      {open?.kind === 'delete' && (
        <DeleteDialog
          request={open.request}
          onClose={() => setOpen(null)}
          onDeleted={() => {
            setOpen(null);
            data.refresh();
          }}
        />
      )}
      {useNet && (
        <UseNetworkDialog
          network={useNet}
          attachmentsAvailable={data.attachmentsAvailable}
          onClose={() => setOpen(null)}
        />
      )}
      {createdNet && !open && flow.phase.kind === 'idle' && (
        <UseNetworkDialog
          network={createdNet}
          created
          attachmentsAvailable={data.attachmentsAvailable}
          onClose={() => setCreated(null)}
        />
      )}
      <NetworkReviewDialog flow={flow} />
    </Box>
  );
}

const CNI_LABEL: Record<string, string> = { calico: 'Calico', cilium: 'Cilium' };

export default function NetworkPage() {
  const page = useNetworkPage();
  const history = useHistory();
  const location = useLocation();
  const params = new URLSearchParams(location.search);
  const tab = (NETWORK_TABS.find(t => t.id === params.get('tab'))?.id ??
    'topology') as NetworkTabId;
  const setTab = (id: NetworkTabId) => {
    const next = new URLSearchParams(location.search);
    next.set('tab', id);
    history.replace({ search: next.toString() });
  };
  const cni = page.cni ? CNI_LABEL[page.cni.toLowerCase()] ?? page.cni : undefined;
  return (
    <Box sx={{ p: 3, maxWidth: 1600, mx: 'auto' }}>
      <PageHeader
        title="Network"
        subtitle="The NICs of the nodes, and the bridges and networks on them: for VMs and pods, storage and live migration."
        icon="mdi:lan"
        actions={
          <>
            {cni && (
              <Chip
                variant="outlined"
                icon={<Icon icon="mdi:transit-connection-variant" />}
                label={`Pod network: ${cni}`}
                title="The CNI that connects the pods. The Network page does not change it."
              />
            )}
            <Button
              variant="outlined"
              size="small"
              onClick={() =>
                history.push(`${Router.createRouteURL('k4all-settings')}?tab=networking`)
              }
              startIcon={<Icon icon="mdi:cog-outline" />}
            >
              Cluster networking settings
            </Button>
          </>
        }
      />
      <LiveStatusBar />
      <K4allGate data={page.k4all}>
        {page.listError && page.listError.status !== 403 && (
          <Alert severity="warning" sx={{ mb: 2 }}>
            Could not read part of the network configuration: {page.listError.message}
          </Alert>
        )}
        {page.listError?.status === 403 && (
          <Alert severity="info" sx={{ mb: 2 }}>
            Your user cannot list the network resources of k4all. Ask an administrator for the{' '}
            <Mono>k4all-viewer</Mono> role.
          </Alert>
        )}
        <NetworkPageView data={page} tab={tab} onTab={setTab} />
      </K4allGate>
    </Box>
  );
}
