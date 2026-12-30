/*
 * Rendering tests of the Network page (/k4all/network), from fixtures:
 * the topology of one node with one NIC and of the three-node lab, the
 * tables, "keep the change or it is undone", the review of a change with
 * its risk line, the dialogs, tests, the firewall tab, the Advanced tab,
 * and what a cluster with an older operator shows. Icons are stubbed; the
 * API is mocked, so every write is seen as the request it would send.
 */

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import React from 'react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { NO_BRIDGE_USE } from '../model/bridgeUse';
import {
  attachmentDefinitions,
  clusterConfigV270,
  NetworkFixture,
  networkLab,
  networkSingleNode,
  nmstatePolicies,
  nodeNetworkState,
  releaseManifestV270,
} from '../model/fixtures';
import { ciliumRestartCommand } from '../model/networkCilium';
import { buildNetworkPatch, newNetworkObject } from '../model/networkConfirm';
import {
  CILIUM_DEVICE_LINE,
  CILIUM_UNMANAGED_LINE,
  RISK_LINE,
  SAFE_LINE,
} from '../model/networkRisk';
import {
  CILIUM_DEVICE_ADDED_ANNOTATION,
  CILIUM_DEVICE_ADDED_VALUE,
  CONFIRM_TIMEOUT_ANNOTATION,
  CONFIRMED_GENERATION_ANNOTATION,
  NETWORK_API_VERSION,
  NETWORK_KIND,
  NetworkBridgeObject,
  NetworkResource,
  NodeNetworkStateObject,
} from '../model/networkTypes';
import { applyOps } from '../model/patch';
import { ClusterConfigObject, ReleaseManifestObject } from '../model/types';
import { AdvancedView } from './network/AdvancedTab';
import { ConfirmBanner } from './network/ConfirmBanner';
import { NetworkPageView, NetworkTabId } from './network/NetworkPage';
import { buildPageData, NetworkPageData } from './network/pageData';
import { TestResult } from './network/TestsTab';
import { servedOf } from './network/useNetworkPage';

const api = vi.hoisted(() => ({
  createNetworkObject: vi.fn(),
  patchNetworkObject: vi.fn(),
  deleteNetworkObject: vi.fn(),
  confirmNetworkChange: vi.fn(),
  undoNetworkChange: vi.fn(),
  sendNetworkChange: vi.fn(),
  declareCiliumDevice: vi.fn(),
  readBridgeUse: vi.fn(),
}));
const snack = vi.hoisted(() => ({ enqueueSnackbar: vi.fn() }));

vi.mock('@iconify/react', () => ({ Icon: () => null }));
vi.mock('@kinvolk/headlamp-plugin/lib', () => ({
  Utils: { getCluster: () => 'main' },
  Router: { createRouteURL: (name: string) => `/c/main/${name}` },
  ApiProxy: { request: vi.fn(async () => ({})) },
}));
vi.mock('notistack', () => ({ useSnackbar: () => snack }));
vi.mock('../api/hooks', () => ({ useK4allData: vi.fn() }));
vi.mock('../api/live', () => ({ useLiveStatus: vi.fn() }));
vi.mock('../api/k4allApi', () => ({}));
vi.mock('../api/clusterObjects', () => ({ usePolled: vi.fn() }));
vi.mock('../api/networkApi', () => ({
  ...api,
  NETWORK_PATHS: {},
  useRawObjects: vi.fn(),
  useNetworkLists: vi.fn(),
  useNodeNetworkStates: vi.fn(),
  useNetworkPermissions: vi.fn(),
}));

// MUI dialogs with selects are slow to render in jsdom.
vi.setConfig({ testTimeout: 30000 });

const NOW = Date.parse('2026-12-19T10:00:30Z');

function clusterConfig(cni: string, ovsCni = true): ClusterConfigObject {
  const cc = clusterConfigV270();
  return {
    ...cc,
    spec: {
      ...cc.spec,
      features: { ...cc.spec?.features, ovsCni: { enabled: ovsCni } },
      networking: { ...cc.spec?.networking, cni: { type: cni } },
    },
    status: { ...cc.status, activeCNI: cni },
  } as ClusterConfigObject;
}

function pageData(
  fx: NetworkFixture,
  opts: {
    cni?: string;
    ovsCni?: boolean;
    edit?: boolean;
    served?: boolean;
    nns?: NodeNetworkStateObject[];
    nmstate?: boolean;
    rm?: ReleaseManifestObject;
    cc?: ClusterConfigObject;
  } = {}
): NetworkPageData {
  const served = opts.served ?? true;
  const edit = opts.edit ?? true;
  return buildPageData({
    cc: opts.cc ?? clusterConfig(opts.cni ?? 'calico', opts.ovsCni ?? true),
    rm: opts.rm ?? releaseManifestV270(),
    nodes: fx.nodes,
    nodeConfigs: fx.nodeConfigs,
    bridges: served ? fx.bridges : null,
    networks: served ? fx.networks : null,
    tests: served ? fx.tests : null,
    firewallRules: served ? fx.firewallRules : null,
    served: {
      bridges: served,
      networks: served,
      tests: served,
      firewall: served,
      nmstate: opts.nmstate ?? true,
    },
    nodeNetworkStates: opts.nns ?? [],
    perms: { checking: false, edit, test: edit, firewall: edit },
    refresh: vi.fn(),
  });
}

function Harness(props: { data: NetworkPageData; tab?: NetworkTabId }) {
  const [tab, setTab] = React.useState<NetworkTabId>(props.tab ?? 'topology');
  return (
    <MemoryRouter>
      <NetworkPageView
        data={props.data}
        tab={tab}
        onTab={setTab}
        now={NOW}
        advanced={<div>advanced tab</div>}
      />
    </MemoryRouter>
  );
}

/** The row of a table whose first cell starts with the name. */
function rowOf(table: HTMLElement, name: string) {
  const row = within(table)
    .getAllByRole('row')
    .find(r => r.querySelector('td')?.textContent?.startsWith(name));
  expect(row, `row ${name}`).toBeTruthy();
  return within(row!);
}

const show = (data: NetworkPageData, tab?: NetworkTabId) =>
  render(<Harness data={data} tab={tab} />);

beforeEach(() => {
  vi.clearAllMocks();
  // The dry run and the write answer with the object sent (or a patched stand-in).
  api.createNetworkObject.mockImplementation(async (_r: string, body: unknown) => body);
  api.patchNetworkObject.mockImplementation(async (_r: string, name: string) => ({
    metadata: { name },
    spec: {},
  }));
  // The re-read and retry of sendNetworkChange are tested in api/networkApi.test.ts;
  // here it routes to the create or the patch it would send.
  api.sendNetworkChange.mockImplementation(
    async (
      resource: NetworkResource,
      name: string,
      base: Parameters<typeof buildNetworkPatch>[0] | null,
      spec: unknown,
      timeout: string | null,
      dryRun: boolean
    ) => {
      if (!base) {
        const body = newNetworkObject(
          NETWORK_API_VERSION,
          NETWORK_KIND[resource],
          name,
          spec,
          timeout
        );
        return { result: await api.createNetworkObject(resource, body, dryRun), sent: body };
      }
      const ops = buildNetworkPatch(base, spec, timeout);
      return { result: await api.patchNetworkObject(resource, name, ops, dryRun), sent: ops };
    }
  );
  api.deleteNetworkObject.mockResolvedValue({});
  api.confirmNetworkChange.mockResolvedValue({});
  api.undoNetworkChange.mockResolvedValue('restored');
  api.declareCiliumDevice.mockResolvedValue({});
  api.readBridgeUse.mockResolvedValue(NO_BRIDGE_USE);
});

describe('topology', () => {
  it('draws one node with one NIC: the NIC is the main interface, nothing to keep', () => {
    show(pageData(networkSingleNode()));
    const nic = screen.getByRole('button', { name: /^NIC ens18 on k4all-1/ });
    expect(nic.getAttribute('aria-label')).toMatch(
      /the main interface: the node reaches the cluster through it/
    );
    expect(screen.queryByText(/keep this change/)).toBeNull();
    expect(screen.getByText(/There is no bridge yet/)).toBeTruthy();
    // One node: no filter, no collapse-all.
    expect(screen.queryByLabelText('Filter nodes')).toBeNull();
  });

  it('gives a NIC its whole name: MGMT goes below it, or on the edge of a compact row', () => {
    show(pageData(networkSingleNode()));
    const nic = within(screen.getByRole('button', { name: /^NIC ens18 on k4all-1/ }));
    // The name is alone on its line; the badge starts the line below.
    const name = nic.getByText('ens18');
    expect(name.nextElementSibling?.textContent).toMatch(/^MGMT/);
    expect(nic.queryByTestId('mgmt-on-edge')).toBeNull();
    fireEvent.click(screen.getByRole('checkbox', { name: 'Compact' }));
    const compact = within(screen.getByRole('button', { name: /^NIC ens18 on k4all-1/ }));
    expect(compact.getByText('ens18').nextElementSibling).toBeNull();
    expect(compact.getByTestId('mgmt-on-edge').textContent).toBe('MGMT');
  });

  it('draws the lab: every node, its bond, bridges and networks, with the state in words', () => {
    show(pageData(networkLab()));
    for (const node of ['node-1', 'node-2', 'node-3']) {
      expect(screen.getByRole('region', { name: `Node ${node}` })).toBeTruthy();
    }
    const n1 = within(screen.getByRole('region', { name: 'Node node-1' }));
    expect(n1.getByRole('button', { name: /^Bond bond-br-data on node-1/ })).toBeTruthy();
    expect(n1.getByRole('button', { name: /^Bridge br-data on node-1/ })).toBeTruthy();
    expect(n1.getByRole('button', { name: /^NIC eno4 on node-1, Free/ })).toBeTruthy();
    const workloads = n1.getAllByRole('button', { name: /^Network workloads on node-1/ })[0];
    expect(workloads.getAttribute('data-state')).toBe('waiting');
    // The network that failed on node-2 says so there, with an icon and a word, not only a colour.
    const n2 = within(screen.getByRole('region', { name: 'Node node-2' }));
    const failed = n2.getAllByRole('button', { name: /^Network migration on node-2/ })[0];
    expect(failed.getAttribute('aria-label')).toMatch(/Failed/);
    // firewalld runs on the lab's nodes: the shield says so.
    expect(screen.getByRole('img', { name: /node-1: firewalld is running/ })).toBeTruthy();
  });

  it('opens the details of a free NIC, with "Make a bridge on this NIC"', () => {
    show(pageData(networkLab()));
    fireEvent.click(screen.getByRole('button', { name: /^NIC eno4 on node-1/ }));
    const panel = within(screen.getByRole('dialog', { name: 'eno4 on node-1' }));
    expect(panel.getByText('MAC')).toBeTruthy();
    fireEvent.click(panel.getByRole('button', { name: 'Make a bridge on this NIC' }));
    const dialog = within(screen.getByRole('dialog', { name: 'New bridge' }));
    // "Choose NICs" is the choice, with eno4 picked on every node.
    expect((dialog.getByRole('radio', { name: /Choose NICs/ }) as HTMLInputElement).checked).toBe(
      true
    );
    for (const node of ['node-1', 'node-2', 'node-3']) {
      const port = dialog.getByRole('button', { name: new RegExp(`^eno4 on ${node}, picked`) });
      expect(port.getAttribute('aria-pressed')).toBe('true');
    }
  });

  it('opens the details panel below the app bar, without covering it', () => {
    const bar = document.createElement('header');
    bar.className = 'MuiAppBar-root';
    bar.getBoundingClientRect = () => ({ top: 0, bottom: 64, height: 64 } as DOMRect);
    document.body.appendChild(bar);
    try {
      show(pageData(networkLab()));
      fireEvent.click(screen.getByRole('button', { name: /^NIC eno4 on node-1/ }));
      const paper = screen.getByTestId('side-panel');
      expect(getComputedStyle(paper).top).toBe('64px');
      expect(getComputedStyle(paper).height).toBe('calc(100% - 64px)');
      const modal = paper.closest('.MuiDrawer-root') as HTMLElement;
      expect(getComputedStyle(modal).top).toBe('64px');
    } finally {
      bar.remove();
    }
  });

  it('probes a VLAN on a free NIC from its details', () => {
    show(pageData(networkLab()));
    fireEvent.click(screen.getByRole('button', { name: /^NIC eno4 on node-1/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Test a VLAN on this NIC first' }));
    const dialog = within(screen.getByRole('dialog', { name: 'Test that the nodes talk' }));
    expect((dialog.getByLabelText('Interface') as HTMLInputElement).value).toBe('eno4');
  });

  it('collapses a node and filters by name', async () => {
    show(pageData(networkLab()));
    expect(screen.getByRole('button', { name: /^NIC eno1 on node-2/ })).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Collapse node-2' }));
    await waitFor(() =>
      expect(screen.queryByRole('button', { name: /^NIC eno1 on node-2/ })).toBeNull()
    );
    fireEvent.change(screen.getByLabelText('Filter nodes'), { target: { value: 'node-3' } });
    expect(screen.queryByRole('region', { name: 'Node node-1' })).toBeNull();
    expect(screen.getByRole('region', { name: 'Node node-3' })).toBeTruthy();
  });

  it('with an older operator shows what nmstate reports, read only, without CNI interfaces', () => {
    const fx: NetworkFixture = {
      ...networkSingleNode(),
      nodeConfigs: [],
    };
    for (const cni of ['calico', 'cilium'] as const) {
      const view = show(
        pageData(fx, { served: false, cni, nns: [nodeNetworkState('k4all-1', cni)] })
      );
      expect(screen.getByText(/cannot be managed on this cluster yet/)).toBeTruthy();
      expect(screen.getByRole('button', { name: /^NIC ens18 on k4all-1/ })).toBeTruthy();
      expect(screen.queryByRole('button', { name: /cali|cilium|lxc|vxlan|tunl/ })).toBeNull();
      expect(screen.queryByRole('tab', { name: 'Networks' })).toBeNull();
      expect(screen.queryByRole('tab', { name: 'Firewall' })).toBeNull();
      expect(screen.getByRole('tab', { name: 'Interfaces' })).toBeTruthy();
      view.unmount();
    }
  });

  it('says so when nmstate is not installed either', () => {
    show(pageData({ ...networkSingleNode(), nodeConfigs: [] }, { served: false, nmstate: false }));
    expect(screen.getAllByText(/nmstate is not installed/).length).toBeGreaterThan(0);
  });
});

describe('servedOf', () => {
  it('tells a kind that is not served from one that could not be read', () => {
    const base = { loading: false, refresh: () => undefined };
    expect(servedOf({ ...base, value: null, missing: true, error: null } as never)).toBe(false);
    expect(servedOf({ ...base, value: [], missing: false, error: null } as never)).toBe(true);
    expect(servedOf({ ...base, value: null, missing: false, error: null } as never)).toBe(null);
    expect(
      servedOf({ ...base, value: null, missing: false, error: { status: 403 } } as never)
    ).toBe(true);
  });
});

describe('keep the change or it is undone', () => {
  it('counts down to the deadline on every tab and confirms the generation', async () => {
    const data = pageData(networkLab());
    show(data, 'interfaces');
    const banner = screen
      .getByText('Network workloads: keep this change?')
      .closest('[role="alert"]')!;
    expect(within(banner as HTMLElement).getByRole('timer').textContent).toBe('1:30');
    fireEvent.click(within(banner as HTMLElement).getByRole('button', { name: 'Keep the change' }));
    const net = networkLab().networks.find(n => n.metadata.name === 'workloads')!;
    expect(api.confirmNetworkChange).toHaveBeenCalledWith(
      'clusternetworks',
      'workloads',
      net.status!.confirmation!.generation
    );
    await waitFor(() => expect(data.refresh).toHaveBeenCalled());
  });

  it('undoes now, and says what happened', async () => {
    show(pageData(networkLab()), 'networks');
    fireEvent.click(screen.getByRole('button', { name: 'Undo now' }));
    expect(api.undoNetworkChange).toHaveBeenCalledWith('clusternetworks', 'workloads');
    await waitFor(() =>
      expect(snack.enqueueSnackbar).toHaveBeenCalledWith(
        expect.stringMatching(/last confirmed settings are back/),
        expect.anything()
      )
    );
  });

  it('a viewer sees the countdown but cannot answer', () => {
    show(pageData(networkLab(), { edit: false }));
    expect(
      (screen.getByRole('button', { name: 'Keep the change' }) as HTMLButtonElement).disabled
    ).toBe(true);
    expect(screen.getByRole('timer')).toBeTruthy();
  });

  it("says a change is being undone, with the operator's message, and offers nothing", () => {
    const fx = networkLab();
    const net = fx.networks.find(n => n.metadata.name === 'workloads')!;
    net.metadata.generation = 4;
    // The timeout went with the revert; the last confirmed spec stays.
    delete net.metadata.annotations![CONFIRM_TIMEOUT_ANNOTATION];
    net.status!.confirmation = {
      generation: 3,
      state: 'Reverting',
      message:
        'the change (generation 3) was not confirmed within 2m0s: the spec was put back as last confirmed; not on every node yet: node-2 Applying',
    };
    render(
      <ConfirmBanner bridges={[]} networks={[net]} canEdit onDone={() => undefined} now={NOW} />
    );
    expect(screen.getByText(/Network workloads: the change is being undone/)).toBeTruthy();
    expect(screen.getByText(/not on every node yet: node-2 Applying/)).toBeTruthy();
    expect(screen.queryByRole('button', { name: 'Keep the change' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Undo now' })).toBeNull();
    expect(screen.queryByRole('timer')).toBeNull();
  });

  it("says that an undo failed in the operator's words, and accepts it after a confirmation", async () => {
    const fx = networkLab();
    const net = fx.networks.find(n => n.metadata.name === 'workloads')!;
    net.metadata.generation = 4;
    const message =
      'the spec was put back as last confirmed; the undo failed: node-2: nmstate gave up, and this node still has the change. An upgrade waits for a person: repair the node and change the spec';
    net.status!.phase = 'Failed';
    net.status!.confirmation = { generation: 3, state: 'RevertFailed', message };
    const onDone = vi.fn();
    const banner = (canEdit = true) => (
      <ConfirmBanner bridges={[]} networks={[net]} canEdit={canEdit} onDone={onDone} now={NOW} />
    );
    const button = () => screen.queryByRole('button', { name: 'Accept as it is' });
    const { rerender } = render(banner(false));
    expect(
      screen.getByText('Network workloads: the change could not be undone on every node')
    ).toBeTruthy();
    expect(screen.getByText(message)).toBeTruthy();
    expect(button()!.hasAttribute('disabled')).toBe(true);
    expect(screen.queryByRole('button', { name: 'Keep the change' })).toBeNull();
    expect(screen.queryByRole('timer')).toBeNull();

    rerender(banner());
    fireEvent.click(button()!);
    const dialog = screen.getByRole('dialog', { name: 'Accept Network workloads as it is?' });
    expect(
      within(dialog).getByText(/Upgrades and changes of the node settings go on/)
    ).toBeTruthy();
    expect(within(dialog).getByText(/it keeps the network that it has/)).toBeTruthy();
    expect(api.confirmNetworkChange).not.toHaveBeenCalled();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Accept and let upgrades go on' }));
    await waitFor(() => expect(onDone).toHaveBeenCalled());
    expect(api.confirmNetworkChange).toHaveBeenCalledWith('clusternetworks', 'workloads', 4);

    // Accepted: it says so, and asks nothing.
    net.metadata.annotations![CONFIRMED_GENERATION_ANNOTATION] = '4';
    rerender(banner());
    expect(
      screen.getByText(/could not be undone on every node, and that was accepted/)
    ).toBeTruthy();
    expect(button()).toBeNull();

    // The API server refuses the undo: the operator tries again, an Accept frees nothing.
    delete net.metadata.annotations![CONFIRMED_GENERATION_ANNOTATION];
    net.status!.phase = 'Applying';
    rerender(banner());
    expect(screen.getByText(message)).toBeTruthy();
    expect(button()).toBeNull();
  });

  it('says a bridge nobody confirmed is being removed, on which nodes it failed, on every tab', () => {
    const fx = networkLab();
    fx.bridges.push({
      metadata: { name: 'br-new', generation: 1 },
      spec: { uplink: { interfaces: ['eno4'] } },
      status: {
        phase: 'Failed',
        nodes: [
          { name: 'node-1', phase: 'Applying', reason: 'Removing', message: 'being removed' },
          { name: 'node-2', phase: 'Failed', reason: 'Stuck', message: 'cannot be removed' },
        ],
        confirmation: {
          generation: 1,
          state: 'Reverting',
          message: 'the bridge was not confirmed within 2m0s: it is being deleted',
        },
      },
    });
    for (const tab of ['topology', 'bridges', 'firewall'] as const) {
      show(pageData(fx), tab);
      expect(screen.getByText('Bridge br-new: it is being removed')).toBeTruthy();
      expect(screen.getByText(/k4all-operator removes it from the nodes/)).toBeTruthy();
      expect(screen.getByText(/not confirmed within 2m0s: it is being deleted/)).toBeTruthy();
      expect(screen.getByText('Failed on node-2')).toBeTruthy();
      cleanup();
    }
    show(pageData(fx), 'bridges');
    const row = rowOf(screen.getByRole('table', { name: 'Bridges' }), 'br-new');
    expect(row.getByText('Being removed from node-1')).toBeTruthy();
    expect(row.getByText('node-2 failed: cannot be removed')).toBeTruthy();
  });

  it('says a new bridge that is undone is being removed, and offers nothing', () => {
    // "Undo now" deletes an object nobody confirmed. The deletion makes a new
    // generation; the operator's confirmation is still the one of before.
    const nodes = [
      { name: 'node-1', phase: 'Applying', reason: 'Removing', message: 'being removed' },
      { name: 'node-2', phase: 'Ready' },
    ];
    const waiting = { generation: 1, state: 'Waiting' };
    for (const [generation, confirmation] of [
      [2, waiting],
      [1, waiting],
      [1, { ...waiting, deadline: new Date(NOW + 60_000).toISOString() }],
      [1, undefined],
    ] as const) {
      const bridge = {
        metadata: {
          name: 'br-new',
          generation,
          deletionTimestamp: new Date(NOW).toISOString(),
          annotations: { [CONFIRM_TIMEOUT_ANNOTATION]: '2m' },
        },
        spec: { uplink: { defaultRoute: true } },
        status: { phase: 'Applying', nodes, confirmation },
      };
      render(
        <ConfirmBanner
          bridges={[bridge]}
          networks={[]}
          canEdit
          onDone={() => undefined}
          now={NOW}
        />
      );
      expect(screen.getByText('Bridge br-new: it is being removed')).toBeTruthy();
      expect(screen.getByText(/The change is being taken back/)).toBeTruthy();
      expect(screen.queryByText(/Nobody kept it/)).toBeNull();
      expect(screen.queryByText(/going to the nodes/)).toBeNull();
      expect(screen.queryByRole('button')).toBeNull();
      expect(screen.queryByRole('timer')).toBeNull();
      cleanup();
    }
  });

  it('says a change is on its way before the timer starts', () => {
    const fx = networkLab();
    const storage = fx.networks.find(n => n.metadata.name === 'storage')!;
    storage.metadata.annotations = { [CONFIRM_TIMEOUT_ANNOTATION]: '2m' };
    storage.metadata.generation = 9;
    render(
      <ConfirmBanner bridges={[]} networks={[storage]} canEdit onDone={() => undefined} now={NOW} />
    );
    expect(screen.getByText(/Network storage: the change is going to the nodes/)).toBeTruthy();
  });

  it('says when a rollout that stopped is undone, and that it goes on', () => {
    const net = networkLab().networks.find(n => n.metadata.name === 'workloads')!;
    const confirmation = net.status!.confirmation!;
    const banner = () =>
      render(
        <ConfirmBanner bridges={[]} networks={[net]} canEdit onDone={() => undefined} now={NOW} />
      );
    confirmation.stoppedAt = '2026-12-19T09:50:00Z';
    confirmation.message = 'the change is on 1 of 3 nodes: it is undone at 10:02';
    banner();
    expect(screen.getByText('Network workloads: the change is not on every node')).toBeTruthy();
    expect(screen.getByText(/it is undone at 10:02/)).toBeTruthy();
    expect(screen.queryByText(/this page still reaches the cluster/)).toBeNull();
    expect(screen.getByRole('timer').getAttribute('aria-label')).toBe(
      '1:30 left before Network workloads is undone'
    );
    for (const name of ['Keep the change', 'Undo now']) {
      expect((screen.getByRole('button', { name }) as HTMLButtonElement).disabled).toBe(false);
    }
    cleanup();

    delete confirmation.deadline;
    confirmation.message = 'the rollout goes on: if it stops again, it is undone at once';
    banner();
    expect(screen.getByText('Network workloads: the change is going to the nodes')).toBeTruthy();
    expect(screen.getByText(/if it stops again, it is undone at once/)).toBeTruthy();
    expect(screen.queryByRole('timer')).toBeNull();
    cleanup();

    confirmation.state = 'Reverting';
    banner();
    expect(screen.getByText(/Its rollout stopped, and did not go on in time./)).toBeTruthy();
  });

  it('says what k4all does with Cilium before an address moves', () => {
    const bridge = (nodes: NonNullable<NetworkBridgeObject['status']>['nodes']) => ({
      metadata: {
        name: 'br-main',
        generation: 1,
        annotations: { [CONFIRM_TIMEOUT_ANNOTATION]: '2m' },
      },
      spec: { uplink: { defaultRoute: true } },
      status: { phase: 'Applying', nodes, confirmation: { generation: 1, state: 'Waiting' } },
    });
    const banner = (b: NetworkBridgeObject, managed: boolean | null) =>
      render(
        <ConfirmBanner
          bridges={[b]}
          networks={[]}
          cilium={{ managed, namespace: 'kube-system' }}
          canEdit
          onDone={() => undefined}
          now={NOW}
        />
      );
    banner(
      bridge([
        { name: 'node-1', phase: 'Ready' },
        { name: 'node-2', phase: 'Applying', reason: 'RestartsCilium', message: 'restarts' },
        { name: 'node-3', phase: 'Pending', reason: 'WaitsForTurn', message: 'waits for node-2' },
      ]),
      true
    );
    expect(
      screen.getByText(
        "k4all restarts the Cilium agent of node-2, so that Cilium knows the bridge. The node's address moves once the agent is ready."
      )
    ).toBeTruthy();
    expect(screen.queryByText(/kubectl/)).toBeNull();
    cleanup();

    const waits = bridge([
      {
        name: 'node-1',
        phase: 'Pending',
        reason: 'WaitsForCilium',
        message: 'waits for Cilium: x',
      },
      {
        name: 'node-2',
        phase: 'Pending',
        reason: 'WaitsForCilium',
        message: 'waits for Cilium: x',
      },
    ]);
    banner(waits, true);
    expect(screen.getByText('node-1, node-2: waits for Cilium: x')).toBeTruthy();
    cleanup();
    // The notice of a Cilium k4all does not manage has it already.
    banner(waits, false);
    expect(screen.queryByText(/waits for Cilium: x/)).toBeNull();
  });

  it('does not offer to keep a change that waits without a deadline: it is still rolling out', async () => {
    const fx = networkLab();
    const net = fx.networks.find(n => n.metadata.name === 'workloads')!;
    delete net.status!.confirmation!.deadline;
    net.status!.nodes = [
      { name: 'node-1', phase: 'Ready' },
      { name: 'node-2', phase: 'Applying' },
      { name: 'node-3', phase: 'Pending' },
    ];
    render(
      <ConfirmBanner bridges={[]} networks={[net]} canEdit onDone={() => undefined} now={NOW} />
    );
    expect(screen.getByText(/Network workloads: the change is going to the nodes/)).toBeTruthy();
    expect(screen.queryByText(/The change is on the nodes/)).toBeNull();
    expect(screen.getByText(/1 of 3 nodes done · now node-2/)).toBeTruthy();
    expect(screen.queryByRole('timer')).toBeNull();
    expect(
      (screen.getByRole('button', { name: 'Keep the change' }) as HTMLButtonElement).disabled
    ).toBe(true);
    const undo = screen.getByRole('button', { name: 'Undo now' }) as HTMLButtonElement;
    expect(undo.disabled).toBe(false);
    fireEvent.click(undo);
    expect(api.undoNetworkChange).toHaveBeenCalledWith('clusternetworks', 'workloads');
    await waitFor(() => expect(snack.enqueueSnackbar).toHaveBeenCalled());
  });
});

describe('a bridge that waits for a Cilium k4all does not manage', () => {
  const WAITS =
    "waits for Cilium: kube-system/cilium-config has no k4all.magesgate.com/config-hash, so k4all cannot tell whether the agents run a configuration that names the bridge (k4all does not manage Cilium here): the bridge does not take the node's addresses";

  /** The lab with br-work on the main interface, waiting for Cilium on node-1 and node-2. */
  function waitingLab(reason: string | null = 'WaitsForCilium'): NetworkFixture {
    const fx = networkLab();
    fx.bridges.push({
      metadata: { name: 'br-work', generation: 1 },
      spec: { uplink: { defaultRoute: true } },
      status: {
        phase: 'Pending',
        nodes: ['node-1', 'node-2'].map(name => ({
          name,
          phase: 'Pending',
          carriesNodeAddress: true,
          ...(reason ? { reason } : {}),
          message: WAITS,
        })),
      },
    });
    return fx;
  }

  function unmanaged(): ReleaseManifestObject {
    const rm = releaseManifestV270();
    rm.spec!.components!.cilium.management = 'Unmanaged';
    return rm;
  }

  it('says what to do, and declares it with the annotation after a confirmation', async () => {
    const data = pageData(waitingLab(), { cni: 'cilium', rm: unmanaged() });
    show(data, 'bridges');
    const notice = within(screen.getByRole('region', { name: 'Bridge br-work waits for Cilium' }));
    expect(notice.getByText('Bridge br-work waits for Cilium on node-1 and node-2')).toBeTruthy();
    expect(notice.getByText(/k4all does not manage Cilium on this cluster/)).toBeTruthy();
    expect(notice.getByText(/^Add br-work to Cilium's devices/)).toBeTruthy();
    expect(notice.getByText(ciliumRestartCommand('kube-system'))).toBeTruthy();
    expect(notice.getByText(`k4all-operator: ${WAITS}`)).toBeTruthy();
    fireEvent.click(notice.getByRole('button', { name: "I added it to Cilium's devices" }));
    const dialog = within(
      screen.getByRole('dialog', { name: 'Cilium names br-work among its devices?' })
    );
    expect(
      dialog.getByText(/the devices of Cilium \(kube-system\/cilium-config\) name br-work/)
    ).toBeTruthy();
    expect(dialog.getByText(/restarted after that, on node-1 and node-2 too/)).toBeTruthy();
    expect(dialog.getByText(/its agent on the node finds no device/)).toBeTruthy();
    expect(api.declareCiliumDevice).not.toHaveBeenCalled();
    fireEvent.click(dialog.getByRole('button', { name: "It is among Cilium's devices" }));
    await waitFor(() => expect(api.declareCiliumDevice).toHaveBeenCalledWith('br-work'));
    await waitFor(() => expect(data.refresh).toHaveBeenCalled());
    expect(snack.enqueueSnackbar).toHaveBeenCalledWith(
      expect.stringMatching(/br-work: said\. k4all-operator checks it/),
      expect.anything()
    );
  });

  it('once declared, says so and offers nothing more', () => {
    const fx = waitingLab();
    fx.bridges.find(b => b.metadata.name === 'br-work')!.metadata.annotations = {
      [CILIUM_DEVICE_ADDED_ANNOTATION]: CILIUM_DEVICE_ADDED_VALUE,
    };
    show(pageData(fx, { cni: 'cilium', rm: unmanaged() }), 'bridges');
    const notice = within(screen.getByRole('region', { name: 'Bridge br-work waits for Cilium' }));
    expect(notice.getByText(/You said that Cilium names br-work among its devices/)).toBeTruthy();
    // What the operator still finds missing, as it words it.
    expect(notice.getByText(`k4all-operator: ${WAITS}`)).toBeTruthy();
    expect(notice.queryByRole('button', { name: "I added it to Cilium's devices" })).toBeNull();
  });

  it('a viewer sees the steps but cannot declare', () => {
    show(pageData(waitingLab(), { cni: 'cilium', rm: unmanaged(), edit: false }), 'bridges');
    expect(
      (screen.getByRole('button', { name: "I added it to Cilium's devices" }) as HTMLButtonElement)
        .disabled
    ).toBe(true);
  });

  it('says in the review that the admin tells Cilium, not k4all, when it does not manage Cilium', async () => {
    show(pageData(networkSingleNode(), { cni: 'cilium', rm: unmanaged() }), 'bridges');
    fireEvent.click(screen.getByRole('button', { name: 'New bridge' }));
    const dialog = within(screen.getByRole('dialog', { name: 'New bridge' }));
    fireEvent.change(dialog.getByLabelText('Name'), { target: { value: 'br-new' } });
    fireEvent.click(dialog.getByRole('radio', { name: /The node's main interface/ }));
    fireEvent.click(dialog.getByRole('button', { name: 'Review' }));
    await waitFor(() => expect(screen.getByText(CILIUM_UNMANAGED_LINE)).toBeTruthy());
    expect(screen.queryByText(CILIUM_DEVICE_LINE)).toBeNull();
  });

  it('is not there when k4all manages Cilium, or with an operator that gives no reason', () => {
    show(pageData(waitingLab(), { cni: 'cilium' }), 'bridges');
    expect(screen.queryByRole('region', { name: /waits for Cilium/ })).toBeNull();
    cleanup();
    show(pageData(waitingLab(null), { cni: 'cilium', rm: unmanaged() }), 'bridges');
    expect(screen.queryByRole('region', { name: /waits for Cilium/ })).toBeNull();
  });
});

describe('networks', () => {
  it('shows what holds a delete when the operator says it, and nothing when it does not', () => {
    const fx = networkLab();
    const net = fx.networks.find(n => n.metadata.name === 'workloads')!;
    net.metadata.deletionTimestamp = '2026-12-19T10:00:00Z';
    const without = show(pageData(fx), 'networks');
    expect(screen.queryByText(/the delete waits/)).toBeNull();
    expect(screen.queryByText('In use, not removed')).toBeNull();
    without.unmount();
    const message = 'the network is not removed: the pod vms/web is attached to it';
    net.status!.conditions = [{ type: 'InUse', status: 'True', reason: 'NetworkInUse', message }];
    show(pageData(fx), 'networks');
    expect(screen.getByText('Network workloads: the delete waits, it is in use')).toBeTruthy();
    expect(screen.getAllByText(new RegExp(message))).toHaveLength(1);
    const row = rowOf(screen.getByRole('table', { name: 'Networks' }), 'workloads');
    expect(row.getByText('In use, not removed')).toBeTruthy();
    const del = row.getByRole('button', { name: 'Delete network workloads' }) as HTMLButtonElement;
    expect(del.disabled).toBe(true);
  });

  it('says before a delete what happens to attached VMs and pods, with any operator', () => {
    show(pageData(networkLab()), 'networks');
    fireEvent.click(screen.getByRole('button', { name: 'Delete network workloads' }));
    expect(screen.getByText(/that holds the delete waits for the running ones/)).toBeTruthy();
    expect(screen.getByText(/Any other operator deletes the network under them/)).toBeTruthy();
  });

  it('lists the networks with access and state', () => {
    show(pageData(networkLab()), 'networks');
    const table = screen.getByRole('table', { name: 'Networks' });
    const storage = rowOf(table, 'storage');
    expect(storage.getByText('VLAN 20')).toBeTruthy();
    expect(storage.getByText(/3\/3 nodes/)).toBeTruthy();
    const migration = rowOf(table, 'migration');
    expect(migration.getByText(/node-2 failed/)).toBeTruthy();
    const workloads = rowOf(table, 'workloads');
    expect(workloads.getByText('default/workloads')).toBeTruthy();
  });

  it("shows the operator's words, long ones whole: a timeout that is no duration, a node not ready", () => {
    const fx = networkLab();
    const storage = fx.networks.find(n => n.metadata.name === 'storage')!;
    const why =
      'the confirm timeout "5min" is not a duration like 2m: the change is not rolled out; correct or remove the annotation network.k4all.magesgate.com/confirm-timeout; the nodes keep their current configuration';
    storage.status = { ...storage.status, phase: 'Failed', message: why };
    const workloads = fx.networks.find(n => n.metadata.name === 'workloads')!;
    workloads.status = {
      ...workloads.status,
      phase: 'Applying',
      nodes: [
        { name: 'node-1', phase: 'Ready' },
        { name: 'node-2', phase: 'Applying' },
        {
          name: 'node-3',
          phase: 'Pending',
          message:
            'the node is not ready: it gets its configuration once it is back; the rollout goes on without it',
        },
      ],
    };
    show(pageData(fx), 'networks');
    const table = screen.getByRole('table', { name: 'Networks' });
    expect(rowOf(table, 'storage').getByText(why)).toBeTruthy();
    expect(
      rowOf(table, 'workloads').getByText(
        'node-3: the node is not ready: it gets its configuration once it is back; the rollout goes on without it'
      )
    ).toBeTruthy();
  });

  it('creates a workload network from its preset: review, safe line, optional confirmation, snippets', async () => {
    const data = pageData(networkLab());
    show(data, 'networks');
    fireEvent.click(screen.getByRole('button', { name: 'New network' }));
    fireEvent.click(screen.getByRole('button', { name: /Workload network/ }));
    const dialog = within(screen.getByRole('dialog', { name: 'New network' }));
    fireEvent.change(dialog.getByLabelText('Name'), { target: { value: 'tenants' } });
    fireEvent.mouseDown(dialog.getByLabelText('Bridge'));
    fireEvent.click(screen.getByRole('option', { name: 'br-data' }));
    fireEvent.change(dialog.getByLabelText('VLAN'), { target: { value: '60' } });
    fireEvent.click(dialog.getByRole('button', { name: 'Review' }));

    // The dry run went with the object, then the review shows.
    await waitFor(() => expect(screen.getByText(SAFE_LINE)).toBeTruthy());
    const [resource, body, dryRun] = api.createNetworkObject.mock.calls[0];
    expect(resource).toBe('clusternetworks');
    expect(dryRun).toBe(true);
    expect(body.spec).toMatchObject({ bridge: 'br-data', vlan: 60 });
    expect(body.spec.workloadAccess).toBeTruthy();
    expect(screen.queryByText(CILIUM_DEVICE_LINE)).toBeNull();
    // Safe: the confirmation is on, and can be turned off.
    const confirm = screen.getByRole('checkbox', {
      name: 'Undo automatically unless I confirm within',
    }) as HTMLInputElement;
    expect(confirm.checked).toBe(true);
    expect(confirm.disabled).toBe(false);
    fireEvent.click(confirm);
    fireEvent.click(screen.getByRole('button', { name: 'Apply changes' }));
    await waitFor(() => expect(api.createNetworkObject).toHaveBeenCalledTimes(2));
    const sent = api.createNetworkObject.mock.calls[1];
    expect(sent[2]).toBe(false);
    expect(sent[1].metadata.annotations?.[CONFIRM_TIMEOUT_ANNOTATION]).toBeUndefined();
    // Then: how to use it.
    await waitFor(() => expect(screen.getByText('Network tenants is saved')).toBeTruthy());
    expect(screen.getByText(/networkName: default\/tenants/)).toBeTruthy();
    expect(screen.getByText(/k8s\.v1\.cni\.cncf\.io\/networks: default\/tenants/)).toBeTruthy();
    expect(data.refresh).toHaveBeenCalled();
  });

  it('says that attachments need OVS secondary networks, with the way to Settings', () => {
    show(pageData(networkLab(), { ovsCni: false }), 'networks');
    fireEvent.click(screen.getByRole('button', { name: 'New network' }));
    fireEvent.click(screen.getByRole('button', { name: /Workload network/ }));
    expect(screen.getByText(/OVS secondary networks is off/)).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Settings → Features' })).toBeTruthy();
  });

  it('fills the node addresses from a start address', () => {
    show(pageData(networkLab()), 'networks');
    fireEvent.click(screen.getByRole('button', { name: 'New network' }));
    fireEvent.click(screen.getByRole('button', { name: /Storage network/ }));
    const dialog = within(screen.getByRole('dialog', { name: 'New network' }));
    fireEvent.change(dialog.getByLabelText('Subnet (CIDR)'), { target: { value: '10.9.0.0/24' } });
    fireEvent.change(dialog.getByLabelText('Start address'), { target: { value: '10.9.0.11' } });
    fireEvent.click(dialog.getByRole('button', { name: 'Fill' }));
    expect((dialog.getByLabelText('Address of node-1') as HTMLInputElement).value).toBe(
      '10.9.0.11/24'
    );
    expect((dialog.getByLabelText('Address of node-3') as HTMLInputElement).value).toBe(
      '10.9.0.13/24'
    );
  });

  it('asks addresses only of the nodes the bridge is on, and keeps the others', async () => {
    const fx = networkLab();
    fx.bridges.find(b => b.metadata.name === 'br-data')!.spec!.nodeSelector = {
      matchLabels: { rack: 'a' },
    };
    show(pageData(fx), 'networks');
    fireEvent.click(screen.getByRole('button', { name: 'Edit network storage' }));
    const dialog = within(screen.getByRole('dialog', { name: 'Edit network storage' }));
    expect(dialog.getByText(/br-data is only on node-1, node-2/)).toBeTruthy();
    // node-3 has an address already: shown, kept, and said to be unused.
    const node3 = dialog.getByLabelText('Address of node-3') as HTMLInputElement;
    expect(node3.value).toBe('192.168.20.13/24');
    expect(
      dialog.getByText(/br-data is not on node-3: the address is kept but not used/)
    ).toBeTruthy();
    fireEvent.change(dialog.getByLabelText('MTU'), { target: { value: '8000' } });
    fireEvent.click(dialog.getByRole('button', { name: 'Review' }));
    await waitFor(() => expect(api.patchNetworkObject).toHaveBeenCalled());
    const [, , ops] = api.patchNetworkObject.mock.calls[0];
    expect(JSON.stringify(ops)).not.toContain('addresses');
  });

  it('edits a network with a JSON Patch and writes the confirmation timeout', async () => {
    show(pageData(networkLab()), 'networks');
    fireEvent.click(screen.getByRole('button', { name: 'Edit network storage' }));
    const dialog = within(screen.getByRole('dialog', { name: 'Edit network storage' }));
    fireEvent.change(dialog.getByLabelText('MTU'), { target: { value: '8000' } });
    fireEvent.click(dialog.getByRole('button', { name: 'Review' }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Apply changes' })).toBeTruthy());
    fireEvent.click(screen.getByRole('button', { name: 'Apply changes' }));
    await waitFor(() => expect(api.patchNetworkObject).toHaveBeenCalledTimes(2));
    const [resource, name, ops, dryRun] = api.patchNetworkObject.mock.calls[1];
    expect([resource, name, dryRun]).toEqual(['clusternetworks', 'storage', false]);
    expect(ops).toContainEqual(expect.objectContaining({ path: '/spec/mtu', value: 8000 }));
    expect(JSON.stringify(ops)).toContain('confirm-timeout');
    expect(JSON.stringify(ops)).toContain('"2m"');
  });

  it('a viewer cannot create, edit or delete', () => {
    show(pageData(networkLab(), { edit: false }), 'networks');
    expect(
      (screen.getByRole('button', { name: 'New network' }) as HTMLButtonElement).disabled
    ).toBe(true);
    expect(
      (screen.getByRole('button', { name: 'Edit network storage' }) as HTMLButtonElement).disabled
    ).toBe(true);
    expect(screen.getByText(/You can view but not change bridges and networks/)).toBeTruthy();
  });
});

describe('bridges', () => {
  it('lists bridges, which carries the main address, and adopted ones read only', () => {
    const fx = networkSingleNode();
    const data = pageData({ ...fx, nodeConfigs: [] }, { nns: [nodeNetworkState('k4all-1')] });
    show(data, 'bridges');
    const row = rowOf(screen.getByRole('table', { name: 'Bridges' }), 'ovs-bridge');
    expect(row.getByText('Adopted')).toBeTruthy();
    expect(row.queryByRole('button', { name: /Edit bridge/ })).toBeNull();
    expect(row.queryByRole('button', { name: /Delete bridge/ })).toBeNull();
  });

  it('the lab: br-mgmt carries the main address, br-data has the bond', () => {
    show(pageData(networkLab()), 'bridges');
    const mgmt = rowOf(screen.getByRole('table', { name: 'Bridges' }), 'br-mgmt');
    expect(mgmt.getByText('carries it')).toBeTruthy();
    const data = rowOf(screen.getByRole('table', { name: 'Bridges' }), 'br-data');
    expect(data.getByText(/eno2 \+ eno3/)).toBeTruthy();
    expect(data.getByText('9000')).toBeTruthy();
  });

  it("says why each node waits, by the operator's reason: its icon, and the message as it is", () => {
    const fx = networkLab();
    const data = fx.bridges.find(b => b.metadata.name === 'br-data')!;
    data.status = {
      ...data.status,
      phase: 'Applying',
      nodes: [
        { name: 'node-1', phase: 'Ready' },
        {
          name: 'node-2',
          phase: 'Pending',
          reason: 'NotReady',
          message:
            'the node is not ready: it gets its configuration once it is back; the rollout goes on without it',
        },
        // With a reason the words do not count: this node is leaving.
        { name: 'node-3', phase: 'Applying', reason: 'OutsideSelector', message: 'being removed' },
      ],
    };
    show(pageData(fx), 'bridges');
    const row = rowOf(screen.getByRole('table', { name: 'Bridges' }), 'br-data');
    const note = row.getByText(
      'node-2: the node is not ready: it gets its configuration once it is back; the rollout goes on without it'
    );
    expect(within(note).getByRole('img', { name: 'node not ready' })).toBeTruthy();
    expect(row.getByText(/Being removed from node-3: outside its nodes now/)).toBeTruthy();
    // node-3 is not counted as a node to roll out to.
    expect(row.queryByText(/now node-3/)).toBeNull();
    // The topology says the same on node-2's box.
    cleanup();
    show(pageData(fx));
    const n2 = within(screen.getByRole('region', { name: 'Node node-2' }));
    expect(
      n2.getByRole('button', { name: /^Bridge br-data on node-2, Pending · node not ready/ })
    ).toBeTruthy();
  });

  it('shows a reason it does not know: the message as it is, with a neutral mark', () => {
    const fx = networkLab();
    const data = fx.bridges.find(b => b.metadata.name === 'br-data')!;
    data.status = {
      phase: 'Pending',
      nodes: [
        { name: 'node-1', phase: 'Ready' },
        { name: 'node-2', phase: 'Pending', reason: 'WaitsForNews', message: 'waits for news' },
        { name: 'node-3', phase: 'Failed', reason: 'BadNews', message: 'the news is bad' },
      ],
    };
    show(pageData(fx), 'bridges');
    const row = rowOf(screen.getByRole('table', { name: 'Bridges' }), 'br-data');
    expect(
      within(row.getByText('node-2: waits for news')).getByRole('img', { name: 'WaitsForNews' })
    ).toBeTruthy();
    expect(
      within(row.getByText('node-3 failed: the news is bad')).getByRole('img', { name: 'BadNews' })
    ).toBeTruthy();
    cleanup();
    show(pageData(fx));
    const n2 = within(screen.getByRole('region', { name: 'Node node-2' }));
    expect(n2.getByRole('button', { name: /^Bridge br-data on node-2, Pending[,.]/ })).toBeTruthy();
  });

  it('offers free NICs first; the main interface comes with the risk line and, on Cilium, its device line', async () => {
    show(pageData(networkLab(), { cni: 'cilium' }), 'bridges');
    fireEvent.click(screen.getByRole('button', { name: 'New bridge' }));
    const dialog = within(screen.getByRole('dialog', { name: 'New bridge' }));
    // Every node, on free NICs: the defaults.
    expect((dialog.getByRole('radio', { name: /All nodes/ }) as HTMLInputElement).checked).toBe(
      true
    );
    const uplink = within(dialog.getByRole('radiogroup', { name: 'Uplink' }));
    const radios = uplink.getAllByRole('radio');
    expect(radios[0].getAttribute('value')).toBe('interfaces');
    expect((radios[0] as HTMLInputElement).checked).toBe(true);
    expect(dialog.getByText(/For nodes with a single NIC/)).toBeTruthy();
    expect(dialog.queryByText(new RegExp(RISK_LINE))).toBeNull();
    // Here br-mgmt has the main interface: a second bridge cannot take it, as the operator says.
    fireEvent.change(dialog.getByLabelText('Name'), { target: { value: 'br-new' } });
    fireEvent.click(dialog.getByRole('radio', { name: /The node's main interface/ }));
    expect(
      dialog.getByText(
        'node-1: its main address is on the OVS bridge br-mgmt already: choose NICs, or put the networks on br-mgmt.'
      )
    ).toBeTruthy();
    fireEvent.click(dialog.getByRole('button', { name: 'Review' }));
    expect(api.createNetworkObject).not.toHaveBeenCalled();
    fireEvent.click(dialog.getByRole('button', { name: 'Cancel' }));

    // A node whose main interface is a plain NIC.
    cleanup();
    show(pageData(networkSingleNode(), { cni: 'cilium' }), 'bridges');
    fireEvent.click(screen.getByRole('button', { name: 'New bridge' }));
    const single = within(screen.getByRole('dialog', { name: 'New bridge' }));
    fireEvent.change(single.getByLabelText('Name'), { target: { value: 'br-new' } });
    fireEvent.click(single.getByRole('radio', { name: /The node's main interface/ }));
    expect(single.getByText(new RegExp(RISK_LINE))).toBeTruthy();
    fireEvent.click(single.getByRole('button', { name: 'Review' }));
    await waitFor(() => expect(screen.getByText(CILIUM_DEVICE_LINE)).toBeTruthy());
    expect(screen.getByText(RISK_LINE)).toBeTruthy();
    // Risky: the confirmation cannot be turned off.
    const confirm = screen.getByRole('checkbox', {
      name: 'Undo automatically unless I confirm within',
    }) as HTMLInputElement;
    expect(confirm.checked).toBe(true);
    expect(confirm.disabled).toBe(true);
    fireEvent.click(screen.getByRole('button', { name: 'Apply changes' }));
    await waitFor(() => expect(api.createNetworkObject).toHaveBeenCalledTimes(2));
    const body = api.createNetworkObject.mock.calls[1][1];
    expect(body.kind).toBe('NetworkBridge');
    expect(body.metadata.annotations[CONFIRM_TIMEOUT_ANNOTATION]).toBe('2m');
    expect(body.spec.uplink).toEqual({ defaultRoute: true });
  });

  /** New bridge on the main interface of the single-node lab, whose control plane has this HA. */
  function mainInterfaceDialog(ha: { type: string; interface?: string }) {
    const data = pageData(networkSingleNode());
    data.cc!.spec!.cluster = {
      ...data.cc!.spec!.cluster,
      ha: { ...ha, apiControlEndpoint: '192.168.6.100' },
    };
    show(data, 'bridges');
    fireEvent.click(screen.getByRole('button', { name: 'New bridge' }));
    const dialog = within(screen.getByRole('dialog', { name: 'New bridge' }));
    fireEvent.change(dialog.getByLabelText('Name'), { target: { value: 'br-new' } });
    fireEvent.click(dialog.getByRole('radio', { name: /The node's main interface/ }));
    return dialog;
  }

  it('says in the review that k4all moves the API address of a kube-vip control plane', async () => {
    const dialog = mainInterfaceDialog({ type: 'kubevip', interface: 'auto' });
    fireEvent.click(dialog.getByRole('button', { name: 'Review' }));
    await waitFor(() => expect(screen.getByText("The cluster's API address")).toBeTruthy());
    expect(
      screen.getByText(/On k4all-1 \(control plane\) k4all moves the API address to the bridge/)
    ).toBeTruthy();
  });

  it('says that keepalived is not supported, with the guide, and only then', () => {
    const data = pageData(networkSingleNode());
    const withHa = (type: string) => ({
      ...data,
      cc: {
        ...data.cc!,
        spec: { ...data.cc!.spec!, cluster: { ...data.cc!.spec!.cluster, ha: { type } } },
      },
    });
    show(withHa('keepalived'), 'bridges');
    expect(screen.getByText('keepalived is not supported from k4all v2.8.0')).toBeTruthy();
    expect(screen.getByRole('link', { name: 'Keepalived to kube-vip' }).getAttribute('href')).toBe(
      'https://github.com/gpillon/k4all/wiki/Keepalived-to-kube-vip'
    );
    cleanup();
    show(withHa('kubevip'), 'bridges');
    expect(screen.queryByText(/keepalived/)).toBeNull();
  });

  it('blocks the main interface of a control plane whose API address cannot follow', () => {
    for (const [ha, why] of [
      [
        { type: 'keepalived' },
        /refuses the main interface of k4all-1 \(control plane\): keepalived/,
      ],
      [{ type: 'kubevip', interface: 'ens18' }, /set cluster\.ha\.interface to auto/],
    ] as const) {
      const dialog = mainInterfaceDialog(ha);
      expect(dialog.getByText(why)).toBeTruthy();
      expect(dialog.getByText(/cannot follow: refused/)).toBeTruthy();
      const review = dialog.getByRole('button', { name: 'Review' }) as HTMLButtonElement;
      fireEvent.click(review);
      expect(review.disabled).toBe(true);
      expect(api.createNetworkObject).not.toHaveBeenCalled();
      // The way forward: not the main interface.
      fireEvent.click(dialog.getByRole('radio', { name: /No uplink/ }));
      expect(dialog.queryByText(why)).toBeNull();
      expect(review.disabled).toBe(false);
      cleanup();
    }
  });

  it('a bridge on free NICs is safe, and never mentions the CNI', async () => {
    show(pageData(networkLab(), { cni: 'cilium' }), 'bridges');
    fireEvent.click(screen.getByRole('button', { name: 'New bridge' }));
    const dialog = within(screen.getByRole('dialog', { name: 'New bridge' }));
    fireEvent.change(dialog.getByLabelText('Name'), { target: { value: 'br-lab' } });
    fireEvent.click(dialog.getByRole('button', { name: /^eno4 on node-1/ }));
    fireEvent.click(dialog.getByRole('button', { name: 'Review' }));
    await waitFor(() => expect(screen.getByText(SAFE_LINE)).toBeTruthy());
    expect(screen.queryByText(CILIUM_DEVICE_LINE)).toBeNull();
    expect(document.body.textContent).not.toMatch(/calico/i);
    expect(api.createNetworkObject.mock.calls[0][1].spec).toEqual({
      uplink: { interfaces: ['eno4'] },
    });
  });

  it('maps the NICs: a NIC in use is locked and says why, a click picks it on every node', () => {
    show(pageData(networkLab()), 'bridges');
    fireEvent.click(screen.getByRole('button', { name: 'New bridge' }));
    const dialog = within(screen.getByRole('dialog', { name: 'New bridge' }));
    const eno2 = dialog.getByRole('button', { name: /^eno2 on node-1/ });
    expect(eno2.getAttribute('aria-disabled')).toBe('true');
    expect(eno2.getAttribute('aria-label')).toMatch(/cannot be picked: it is in bond-br-data/);
    fireEvent.click(eno2);
    expect(eno2.getAttribute('aria-pressed')).toBe('false');
    fireEvent.click(dialog.getByRole('button', { name: /^eno4 on node-2/ }));
    for (const node of ['node-1', 'node-2', 'node-3']) {
      expect(
        dialog
          .getByRole('button', { name: new RegExp(`^eno4 on ${node}`) })
          .getAttribute('aria-pressed')
      ).toBe('true');
    }
    // eno4 has no link on node-3: picked, with a warning on its row.
    expect(
      dialog.getByRole('button', { name: /^eno4 on node-3/ }).getAttribute('aria-label')
    ).toMatch(/picked, no link/);
    expect(dialog.getByText('eno4 has no link.')).toBeTruthy();
  });

  it('puts a bridge on chosen nodes, and the review says which nodes are not touched', async () => {
    show(pageData(networkLab()), 'bridges');
    fireEvent.click(screen.getByRole('button', { name: 'New bridge' }));
    const dialog = within(screen.getByRole('dialog', { name: 'New bridge' }));
    fireEvent.change(dialog.getByLabelText('Name'), { target: { value: 'br-rack' } });
    fireEvent.click(dialog.getByRole('radio', { name: 'Chosen nodes' }));
    // Every node starts ticked; node-3 is taken out.
    fireEvent.click(dialog.getByRole('checkbox', { name: 'node-3 gets the bridge' }));
    expect(dialog.queryByRole('button', { name: /^eno4 on node-3/ })).toBeNull();
    fireEvent.click(dialog.getByRole('button', { name: /^eno4 on node-1/ }));
    fireEvent.click(dialog.getByRole('button', { name: 'Review' }));
    await waitFor(() => expect(screen.getByText(SAFE_LINE)).toBeTruthy());
    expect(api.createNetworkObject.mock.calls[0][1].spec).toEqual({
      nodeSelector: {
        matchExpressions: [
          { key: 'kubernetes.io/hostname', operator: 'In', values: ['node-1', 'node-2'] },
        ],
      },
      uplink: { interfaces: ['eno4'] },
    });
    const steps = screen.getByRole('table', { name: 'On each node' });
    expect(rowOf(steps, 'node-3').getByText('Not touched')).toBeTruthy();
    expect(rowOf(steps, 'node-1').getByText('Gets the bridge')).toBeTruthy();
  });

  it('lets the nodes be chosen before any node has reported its NICs', async () => {
    const fx = networkLab();
    fx.nodeConfigs = [];
    show(pageData(fx), 'bridges');
    fireEvent.click(screen.getByRole('button', { name: 'New bridge' }));
    const dialog = within(screen.getByRole('dialog', { name: 'New bridge' }));
    expect(dialog.getByText('The nodes have not reported their NICs yet.')).toBeTruthy();
    fireEvent.change(dialog.getByLabelText('Name'), { target: { value: 'br-x' } });
    fireEvent.click(dialog.getByRole('radio', { name: /^No uplink/ }));
    fireEvent.click(dialog.getByRole('radio', { name: 'Chosen nodes' }));
    // Chosen nodes starts from every node: take node-2 out.
    fireEvent.click(dialog.getByRole('checkbox', { name: 'node-2 gets the bridge' }));
    fireEvent.click(dialog.getByRole('button', { name: 'Review' }));
    await waitFor(() => expect(api.createNetworkObject).toHaveBeenCalled());
    expect(api.createNetworkObject.mock.calls[0][1].spec).toEqual({
      nodeSelector: {
        matchExpressions: [
          { key: 'kubernetes.io/hostname', operator: 'In', values: ['node-1', 'node-3.lab'] },
        ],
      },
    });
  });

  it('sets different NICs on one node, and writes only that node', async () => {
    show(pageData(networkLab()), 'bridges');
    fireEvent.click(screen.getByRole('button', { name: 'New bridge' }));
    const dialog = within(screen.getByRole('dialog', { name: 'New bridge' }));
    fireEvent.change(dialog.getByLabelText('Name'), { target: { value: 'br-x' } });
    fireEvent.click(dialog.getByRole('button', { name: /^eno4 on node-1/ }));
    fireEvent.click(dialog.getByRole('button', { name: 'Different per node' }));
    fireEvent.click(dialog.getByRole('button', { name: /^eno4 on node-3/ }));
    expect(
      dialog.getByRole('button', { name: /^eno4 on node-1/ }).getAttribute('aria-pressed')
    ).toBe('true');
    expect(
      dialog.getByRole('button', { name: /^eno4 on node-3/ }).getAttribute('aria-pressed')
    ).toBe('false');
    // No NIC left on node-3 is not taken for "no uplink": the form asks.
    expect(
      dialog.getByText('no NIC picked: pick its NICs, or choose "No uplink" for it.')
    ).toBeTruthy();
    fireEvent.click(dialog.getByRole('button', { name: 'No uplink on node-3' }));
    expect(
      dialog.getByRole('button', { name: 'No uplink on node-3' }).getAttribute('aria-pressed')
    ).toBe('true');
    fireEvent.click(dialog.getByRole('button', { name: 'Review' }));
    await waitFor(() => expect(api.createNetworkObject).toHaveBeenCalled());
    expect(api.createNetworkObject.mock.calls[0][1].spec).toEqual({
      uplink: { interfaces: ['eno4'] },
      nodes: [{ name: 'node-3', uplink: {} }],
    });
  });

  it('warns that a node taken out of a bridge loses its node addresses', async () => {
    show(pageData(networkLab()), 'bridges');
    fireEvent.click(screen.getByRole('button', { name: 'Edit bridge br-data' }));
    const dialog = within(screen.getByRole('dialog', { name: 'Edit bridge br-data' }));
    fireEvent.click(dialog.getByRole('radio', { name: 'By label' }));
    fireEvent.change(dialog.getByLabelText('Node labels'), { target: { value: 'rack=a' } });
    expect(dialog.getByText(/Matches 2 of 3 nodes now: node-1, node-2/)).toBeTruthy();
    fireEvent.click(dialog.getByRole('button', { name: 'Review' }));
    await waitFor(() => expect(screen.getByText('node-3 loses node addresses')).toBeTruthy());
    const steps = screen.getByRole('table', { name: 'On each node' });
    expect(rowOf(steps, 'node-3').getByText('Bridge removed')).toBeTruthy();
    expect(
      rowOf(steps, 'node-3').getByText(/the node loses storage 192\.168\.20\.13\/24/)
    ).toBeTruthy();
    const [, , ops] = api.patchNetworkObject.mock.calls[0];
    expect(ops).toContainEqual(
      expect.objectContaining({ path: '/spec/nodeSelector', value: { matchLabels: { rack: 'a' } } })
    );
  });

  it('needs at least one chosen node, and drops the selector for All nodes', async () => {
    const fx = networkLab();
    const data = fx.bridges.find(b => b.metadata.name === 'br-data')!;
    data.spec!.nodeSelector = {
      matchExpressions: [
        { key: 'kubernetes.io/hostname', operator: 'In', values: ['node-1', 'node-2'] },
      ],
    };
    show(pageData(fx), 'bridges');
    fireEvent.click(screen.getByRole('button', { name: 'Edit bridge br-data' }));
    const dialog = within(screen.getByRole('dialog', { name: 'Edit bridge br-data' }));
    expect((dialog.getByRole('radio', { name: 'Chosen nodes' }) as HTMLInputElement).checked).toBe(
      true
    );
    // An empty In is not a valid selector: no node chosen is refused.
    fireEvent.click(dialog.getByRole('checkbox', { name: 'node-1 gets the bridge' }));
    fireEvent.click(dialog.getByRole('checkbox', { name: 'node-2 gets the bridge' }));
    expect(dialog.getByText('Choose at least one node, or choose All nodes.')).toBeTruthy();
    fireEvent.click(dialog.getByRole('button', { name: 'Review' }));
    expect(api.patchNetworkObject).not.toHaveBeenCalled();
    // All nodes: the JSON Patch takes the whole selector away.
    fireEvent.click(dialog.getByRole('radio', { name: /All nodes/ }));
    fireEvent.click(dialog.getByRole('button', { name: 'Review' }));
    await waitFor(() => expect(api.patchNetworkObject).toHaveBeenCalled());
    const [resource, name, ops] = api.patchNetworkObject.mock.calls[0];
    expect([resource, name]).toEqual(['networkbridges', 'br-data']);
    const after = applyOps(data, ops);
    expect(after.spec!.nodeSelector).toBeUndefined();
    expect(after.spec!.uplink).toEqual(data.spec!.uplink);
  });

  it('shows a node selector it cannot edit as written, and keeps it', async () => {
    const fx = networkLab();
    const data = fx.bridges.find(b => b.metadata.name === 'br-data')!;
    data.spec!.nodeSelector = {
      matchExpressions: [{ key: 'rack', operator: 'NotIn', values: ['b'] }],
    };
    show(pageData(fx), 'bridges');
    fireEvent.click(screen.getByRole('button', { name: 'Edit bridge br-data' }));
    const dialog = within(screen.getByRole('dialog', { name: 'Edit bridge br-data' }));
    expect(
      (dialog.getByRole('radio', { name: 'As written (read only)' }) as HTMLInputElement).checked
    ).toBe(true);
    expect(dialog.getByText('rack not in (b)')).toBeTruthy();
    expect(dialog.getByRole('button', { name: 'Open the bridge in Headlamp' })).toBeTruthy();
    fireEvent.change(dialog.getByLabelText('MTU'), { target: { value: '1500' } });
    fireEvent.click(dialog.getByRole('button', { name: 'Review' }));
    await waitFor(() => expect(api.patchNetworkObject).toHaveBeenCalled());
    const [, , ops] = api.patchNetworkObject.mock.calls[0];
    expect(JSON.stringify(ops)).not.toContain('nodeSelector');
  });

  it('stays usable with twenty nodes: compact rows, a filter, one row open to pick on', () => {
    const lab = networkLab();
    const names = Array.from({ length: 20 }, (_, i) => `n${i + 1}`);
    const clone = <T,>(v: T): T => JSON.parse(JSON.stringify(v));
    const fx: NetworkFixture = {
      ...lab,
      bridges: [],
      networks: [],
      tests: [],
      firewallRules: [],
      nodes: names.map(name => {
        const n = clone(lab.nodes[0]);
        n.metadata.name = name;
        n.metadata.labels = { ...n.metadata.labels, 'kubernetes.io/hostname': name };
        return n;
      }),
      nodeConfigs: names.map(name => {
        const nc = clone(lab.nodeConfigs[0]);
        nc.metadata.name = name;
        nc.status = { ...nc.status, nodeName: name };
        return nc;
      }),
    };
    show(pageData(fx), 'bridges');
    fireEvent.click(screen.getByRole('button', { name: 'New bridge' }));
    const dialog = within(screen.getByRole('dialog', { name: 'New bridge' }));
    fireEvent.click(dialog.getByRole('button', { name: /^eno4 on n1,/ }));
    // Every node but the first is folded to one line; one opens on demand.
    expect(dialog.getAllByRole('button', { name: /^eno4 on / })).toHaveLength(1);
    expect(dialog.getAllByText('eno4 · like the others')).toHaveLength(19);
    fireEvent.click(dialog.getByRole('button', { name: 'Show the NICs of n12' }));
    expect(dialog.getByRole('button', { name: /^eno4 on n12,/ }).getAttribute('aria-pressed')).toBe(
      'true'
    );
    fireEvent.change(dialog.getByLabelText('Filter the nodes of the map'), {
      target: { value: 'n2' },
    });
    expect(dialog.getAllByRole('listitem').map(li => li.getAttribute('aria-label'))).toEqual([
      'n2: eno4',
      'n20: eno4',
    ]);
  });

  it('works with a single node: no same-or-per-node switch, no filter', () => {
    show(pageData(networkSingleNode()), 'bridges');
    fireEvent.click(screen.getByRole('button', { name: 'New bridge' }));
    const dialog = within(screen.getByRole('dialog', { name: 'New bridge' }));
    expect(dialog.getAllByRole('listitem')).toHaveLength(1);
    expect(dialog.queryByRole('button', { name: 'Different per node' })).toBeNull();
    expect(dialog.queryByLabelText('Filter the nodes of the map')).toBeNull();
    // Its only NIC is the main interface: the uplink on it, drawn as such.
    expect(
      dialog.getByRole('button', { name: /^ens18 on k4all-1, the uplink, as the main interface/ })
    ).toBeTruthy();
  });

  it('refuses a name longer than an interface name', () => {
    show(pageData(networkLab()), 'bridges');
    fireEvent.click(screen.getByRole('button', { name: 'New bridge' }));
    const dialog = within(screen.getByRole('dialog', { name: 'New bridge' }));
    fireEvent.change(dialog.getByLabelText('Name'), { target: { value: 'br-way-too-long-name' } });
    fireEvent.click(dialog.getByRole('button', { name: 'Review' }));
    expect(api.createNetworkObject).not.toHaveBeenCalled();
    expect(dialog.getByText(/15 characters/)).toBeTruthy();
  });

  describe('the main bridge', () => {
    /** The lab with its management bridge under the main bridge's name, k4all's own. */
    const taken = (): NetworkFixture =>
      JSON.parse(JSON.stringify(networkLab()).replace(/br-mgmt/g, 'ovs-bridge'));
    const operator = (version: string) => {
      const rm = releaseManifestV270();
      rm.status!.components!['k4all-operator'].installedVersion = version;
      return rm;
    };
    const openDelete = () =>
      fireEvent.click(screen.getByRole('button', { name: 'Delete bridge ovs-bridge' }));
    const confirmName = () =>
      fireEvent.change(screen.getByLabelText('Type ovs-bridge to confirm'), {
        target: { value: 'ovs-bridge' },
      });
    const deleteButton = () => screen.getByRole('button', { name: 'Delete' }) as HTMLButtonElement;

    it("is k4all's own: named, with its state, and it can be edited and deleted", () => {
      show(pageData(taken()), 'bridges');
      const row = rowOf(screen.getByRole('table', { name: 'Bridges' }), 'ovs-bridge');
      expect(row.getByText("Main bridge, on the nodes' main interface")).toBeTruthy();
      expect(row.queryByText(/Adopted/)).toBeNull();
      expect(row.getByText('carries it')).toBeTruthy();
      expect(row.getByRole('button', { name: 'Edit bridge ovs-bridge' })).toBeTruthy();
      expect(row.getByRole('button', { name: 'Delete bridge ovs-bridge' })).toBeTruthy();
      // it is there: nothing to add
      expect(
        screen.queryByRole('button', { name: 'Add the bridge on the main interface' })
      ).toBeNull();
    });

    it('is deleted after its name is typed and the check finds nothing', async () => {
      show(pageData(taken()), 'bridges');
      openDelete();
      expect(screen.getByText(/loses its main address for a moment/)).toBeTruthy();
      await waitFor(() => expect(api.readBridgeUse).toHaveBeenCalledWith('ovs-bridge'));
      expect(deleteButton().disabled).toBe(true);
      confirmName();
      await waitFor(() => expect(deleteButton().disabled).toBe(false));
      fireEvent.click(deleteButton());
      await waitFor(() =>
        expect(api.deleteNetworkObject).toHaveBeenCalledWith('networkbridges', 'ovs-bridge')
      );
      expect(api.readBridgeUse).toHaveBeenCalledTimes(2);
    });

    it('shows what uses it, and has no way to delete it', async () => {
      api.readBridgeUse.mockResolvedValue({
        ...NO_BRIDGE_USE,
        attachments: ['vms/lan'],
        machines: ['vms/db'],
        pods: Array.from({ length: 12 }, (_, i) => `vms/pod-${i}`),
      });
      show(pageData(taken()), 'bridges');
      openDelete();
      expect(await screen.findByText('The bridge is in use')).toBeTruthy();
      expect(screen.getByText(/did not make: vms\/lan/)).toBeTruthy();
      expect(screen.getByText(/Virtual machines: vms\/db/)).toBeTruthy();
      expect(screen.getByText(/vms\/pod-9 and 2 more/)).toBeTruthy();
      expect(screen.queryByRole('button', { name: 'Delete' })).toBeNull();
    });

    it('says the order when networks and pods are on it, and what is not seen', async () => {
      api.readBridgeUse.mockResolvedValue({ ...NO_BRIDGE_USE, networks: ['lan'], pods: ['a/b'] });
      const both = show(pageData(taken()), 'bridges');
      openDelete();
      expect(await screen.findByText(/and the networks only after them/)).toBeTruthy();
      both.unmount();
      api.readBridgeUse.mockResolvedValue({ ...NO_BRIDGE_USE, podsUnseen: true });
      show(pageData(taken(), { rm: operator('v0.7.5') }), 'bridges');
      openDelete();
      expect(await screen.findByText(/You may not list pods/)).toBeTruthy();
      confirmName();
      expect(deleteButton().disabled).toBe(false);
    });

    it('does not send the delete when something took the bridge while the dialog was open', async () => {
      api.readBridgeUse
        .mockResolvedValueOnce(NO_BRIDGE_USE)
        .mockResolvedValueOnce({ ...NO_BRIDGE_USE, pods: ['vms/late'] });
      show(pageData(taken()), 'bridges');
      openDelete();
      confirmName();
      await waitFor(() => expect(deleteButton().disabled).toBe(false));
      fireEvent.click(deleteButton());
      expect(await screen.findByText(/vms\/late/)).toBeTruthy();
      expect(api.deleteNetworkObject).not.toHaveBeenCalled();
    });

    it('with a list it cannot read, deletes only where the operator looks itself', async () => {
      api.readBridgeUse.mockResolvedValue({ ...NO_BRIDGE_USE, unread: ['pods'] });
      const old = show(pageData(taken(), { rm: operator('v0.7.5') }), 'bridges');
      openDelete();
      expect(await screen.findByText(/Could not read the pods/)).toBeTruthy();
      expect(screen.queryByRole('button', { name: 'Delete' })).toBeNull();
      old.unmount();
      show(pageData(taken(), { rm: operator('v0.8.0') }), 'bridges');
      openDelete();
      const warning = await screen.findByText(/k4all-operator looks itself/);
      expect(warning.textContent).toMatch(/it holds the delete\. A delete cannot be taken back/);
      expect(warning.textContent).toMatch(/goes as soon as its last user goes/);
      confirmName();
      await waitFor(() => expect(deleteButton().disabled).toBe(false));
    });

    it('says so when the lists do not answer, and looks again', async () => {
      vi.useFakeTimers();
      try {
        api.readBridgeUse.mockReturnValueOnce(new Promise(() => {}));
        show(pageData(taken()), 'bridges');
        openDelete();
        confirmName();
        expect(screen.getByText(/Looking for what uses the bridge/)).toBeTruthy();
        await act(async () => {
          await vi.advanceTimersByTimeAsync(30_000);
        });
        expect(screen.getByText(/is not known: no answer in 30 seconds/)).toBeTruthy();
        expect(deleteButton().disabled).toBe(true);
        await act(async () => {
          fireEvent.click(screen.getByRole('button', { name: 'Look again' }));
          await vi.advanceTimersByTimeAsync(0);
        });
        expect(screen.queryByText(/is not known/)).toBeNull();
        expect(deleteButton().disabled).toBe(false);
        // the look right before the delete does not answer: nothing is sent
        api.readBridgeUse.mockReturnValueOnce(new Promise(() => {}));
        fireEvent.click(deleteButton());
        await act(async () => {
          await vi.advanceTimersByTimeAsync(30_000);
        });
        expect(screen.getByText(/no answer in 30 seconds/)).toBeTruthy();
        expect(api.deleteNetworkObject).not.toHaveBeenCalled();
      } finally {
        vi.useRealTimers();
      }
    });

    it('tells a node that waits for its take-over from a bridge that stays', () => {
      const fx = taken();
      const nodes = fx.bridges.find(x => x.metadata.name === 'ovs-bridge')!.status!.nodes!;
      Object.assign(nodes[0], { phase: 'Adopted', reason: 'WaitsForTakeOver' });
      Object.assign(nodes[1], { phase: 'Adopted', reason: 'Adopted' });
      show(pageData(fx), 'bridges');
      openDelete();
      expect(
        screen.getByText(new RegExp(`^On ${nodes[0].name} .*has not taken it over yet`))
      ).toBeTruthy();
      expect(
        screen.getByText(new RegExp(`^On ${nodes[1].name} .*there the bridge stays`))
      ).toBeTruthy();
    });

    it('says what holds a delete (condition InUse), on every tab', () => {
      const fx = taken();
      const b = fx.bridges.find(x => x.metadata.name === 'ovs-bridge')!;
      b.metadata.deletionTimestamp = '2026-12-19T10:00:00Z';
      const message = 'the bridge is not removed: the pod vms/web is attached to it';
      b.status!.conditions = [{ type: 'InUse', status: 'True', reason: 'BridgeInUse', message }];
      const topology = show(pageData(fx));
      expect(screen.getByText(new RegExp(message))).toBeTruthy();
      topology.unmount();
      show(pageData(fx), 'bridges');
      const row = rowOf(screen.getByRole('table', { name: 'Bridges' }), 'ovs-bridge');
      expect(row.getByText('In use, not removed')).toBeTruthy();
      expect(
        (row.getByRole('button', { name: 'Delete bridge ovs-bridge' }) as HTMLButtonElement)
          .disabled
      ).toBe(true);
    });

    it('is added with its fixed name, on the main interface, confirmed or undone', async () => {
      show(pageData(networkSingleNode()), 'bridges');
      fireEvent.click(screen.getByRole('button', { name: 'Add the bridge on the main interface' }));
      const dialog = within(
        screen.getByRole('dialog', { name: 'Add the bridge on the main interface' })
      );
      const name = dialog.getByLabelText('Name') as HTMLInputElement;
      expect([name.value, name.disabled]).toEqual(['ovs-bridge', true]);
      expect(dialog.queryByRole('radio', { name: /Choose NICs/ })).toBeNull();
      fireEvent.click(dialog.getByRole('button', { name: 'Review' }));
      const apply = await screen.findByRole('button', { name: 'Apply changes' });
      fireEvent.click(apply);
      await waitFor(() => expect(api.createNetworkObject).toHaveBeenCalledTimes(2));
      const body = api.createNetworkObject.mock.calls[1][1];
      expect(body.metadata.name).toBe('ovs-bridge');
      expect(body.metadata.annotations[CONFIRM_TIMEOUT_ANNOTATION]).toBe('2m');
      expect(body.spec).toEqual({ uplink: { defaultRoute: true } });
    });

    it('of the installation cannot be changed: no Edit, nothing to add, and the delete leaves it', () => {
      const fx = taken();
      // no NetworkBridge describes it
      const none = show(
        pageData({ ...fx, bridges: fx.bridges.filter(x => x.metadata.name !== 'ovs-bridge') }),
        'bridges'
      );
      expect(screen.getByText(/made by the installation: it cannot be changed/)).toBeTruthy();
      expect(screen.queryByRole('button', { name: 'Edit bridge ovs-bridge' })).toBeNull();
      expect(screen.queryByRole('button', { name: /Add the bridge/ })).toBeNull();
      none.unmount();
      // one made by hand is only Adopted
      const byHand = fx.bridges.find(x => x.metadata.name === 'ovs-bridge')!;
      byHand.status!.nodes!.forEach(n => Object.assign(n, { phase: 'Adopted', reason: 'Adopted' }));
      show(pageData(fx), 'bridges');
      expect(screen.getByText(/made by the installation: it cannot be changed/)).toBeTruthy();
      expect(screen.queryByRole('button', { name: 'Edit bridge ovs-bridge' })).toBeNull();
      openDelete();
      expect(screen.getByText(/there the bridge stays/)).toBeTruthy();
      expect(screen.queryByText(/removes the bridge from/)).toBeNull();
      expect(screen.queryByText(/loses its main address/)).toBeNull();
    });

    it('has no Edit as long as one node has the bridge of the installation', () => {
      const fx = taken();
      const nodes = fx.bridges.find(x => x.metadata.name === 'ovs-bridge')!.status!.nodes!;
      Object.assign(nodes[0], { phase: 'Adopted', reason: 'Adopted' });
      show(pageData(fx), 'bridges');
      expect(screen.queryByRole('button', { name: 'Edit bridge ovs-bridge' })).toBeNull();
      // the delete says both: removed where k4all made it, and where it stays
      openDelete();
      expect(screen.getByText(/removes the bridge from/)).toBeTruthy();
      expect(screen.getByText(/there the bridge stays/)).toBeTruthy();
    });

    it('is not offered next to a bridge that carries the main address already', () => {
      // br-mgmt has it in the lab
      show(pageData(networkLab()), 'bridges');
      expect(
        screen.queryByRole('button', { name: 'Add the bridge on the main interface' })
      ).toBeNull();
    });
  });

  it('takes secondary networks as on while the operator refuses to turn them off', () => {
    const cc = clusterConfig('calico', false);
    expect(pageData(networkLab(), { cc }).attachmentsAvailable).toBe(false);
    cc.status!.conditions = [{ type: 'SecondaryNetworks', status: 'False', reason: 'Refused' }];
    expect(pageData(networkLab(), { cc }).attachmentsAvailable).toBe(true);
  });

  it('does not delete a bridge that carries networks', () => {
    show(pageData(networkLab()), 'bridges');
    fireEvent.click(screen.getByRole('button', { name: 'Delete bridge br-data' }));
    expect(screen.getByText(/Delete them first|Delete it first/)).toBeTruthy();
    expect(screen.queryByRole('button', { name: 'Delete' })).toBeNull();
  });
});

describe('interfaces', () => {
  it('lists every interface and filters the free NICs', () => {
    show(pageData(networkLab()), 'interfaces');
    const table = screen.getByRole('table', { name: 'Interfaces' });
    const all = within(table).getAllByRole('row').length;
    fireEvent.click(screen.getByRole('checkbox', { name: 'Free NICs only' }));
    const free = within(screen.getByRole('table', { name: 'Interfaces' })).getAllByRole('row');
    expect(free.length).toBeLessThan(all);
    // eno4 on each of the three nodes, and the header.
    expect(free.length).toBe(4);
  });
});

describe('tests', () => {
  it('shows no node-to-node table when one node took part', () => {
    const test = networkLab().tests[0];
    const one = {
      ...test,
      spec: { ...test.spec, nodes: ['node-1'] },
      status: {
        ...test.status,
        nodes: test.status!.nodes!.filter(n => n.name === 'node-1'),
        results: test.status!.results!.filter(r => r.from === 'node-1' && r.kind === 'target'),
      },
    };
    render(<TestResult test={one} />);
    expect(screen.queryByRole('table', { name: 'Who reached whom' })).toBeNull();
    expect(screen.getByText(/node-1 is the only node in the test/)).toBeTruthy();
    expect(screen.getByRole('table', { name: 'Extra targets' })).toBeTruthy();
  });

  it('shows who reached whom, the target that did not answer, and the summary', () => {
    show(pageData(networkLab()), 'tests');
    expect(screen.getByRole('tab', { name: /Tests \(1 running\)/ })).toBeTruthy();
    const recent = within(screen.getByRole('list', { name: 'Recent tests' }));
    fireEvent.click(recent.getByText('storage'));
    expect(screen.getByText('test-storage-x7k2p')).toBeTruthy();
    const matrix = within(screen.getByRole('table', { name: 'Who reached whom' }));
    expect(matrix.getAllByRole('row').length).toBe(4);
    expect(matrix.getAllByLabelText(/MTU/).length).toBeGreaterThan(0);
    const targets = within(screen.getByRole('table', { name: 'Extra targets' }));
    expect(targets.getByText('192.168.20.1')).toBeTruthy();
  });

  it('runs a test on a network: the gateway is a target already', async () => {
    api.createNetworkObject.mockResolvedValue({ metadata: { name: 'test-storage-abcde' } });
    const data = pageData(networkLab());
    show(data, 'networks');
    fireEvent.click(screen.getByRole('button', { name: 'Test network storage' }));
    const dialog = within(screen.getByRole('dialog', { name: 'Test that the nodes talk' }));
    expect((dialog.getByLabelText('Extra targets') as HTMLInputElement).value).toBe('192.168.20.1');
    fireEvent.click(dialog.getByRole('button', { name: 'Run test' }));
    await waitFor(() => expect(api.createNetworkObject).toHaveBeenCalled());
    const [resource, body, dryRun] = api.createNetworkObject.mock.calls[0];
    expect([resource, dryRun]).toEqual(['networktests', false]);
    expect(body.metadata.generateName).toMatch(/^test-storage-/);
    expect(body.spec).toMatchObject({ network: 'storage', targets: ['192.168.20.1'] });
    // The page goes to the Tests tab.
    await waitFor(() =>
      expect(screen.getByRole('tab', { selected: true }).textContent).toMatch(/Tests/)
    );
  });

  it('offers only the nodes the bridge is on', async () => {
    api.createNetworkObject.mockResolvedValue({ metadata: { name: 'probe-x' } });
    const fx = networkLab();
    fx.bridges.find(b => b.metadata.name === 'br-data')!.spec!.nodeSelector = {
      matchExpressions: [
        { key: 'kubernetes.io/hostname', operator: 'In', values: ['node-1', 'node-2'] },
      ],
    };
    show(pageData(fx), 'bridges');
    fireEvent.click(screen.getByRole('button', { name: 'Test bridge br-data' }));
    const dialog = within(screen.getByRole('dialog', { name: 'Test that the nodes talk' }));
    expect(dialog.getAllByRole('checkbox').map(c => c.closest('label')?.textContent)).toEqual([
      'node-1',
      'node-2',
    ]);
    expect(dialog.queryByLabelText('Temporary address of node-3')).toBeNull();
    fireEvent.change(dialog.getByLabelText('Temporary address of node-2'), {
      target: { value: '10.0.50.2/24' },
    });
    fireEvent.click(dialog.getByRole('checkbox', { name: 'node-1' }));
    // Only node-1 ticked: node-2's address goes.
    expect(dialog.queryByLabelText('Temporary address of node-2')).toBeNull();
    fireEvent.click(dialog.getByRole('button', { name: 'Run test' }));
    await waitFor(() => expect(api.createNetworkObject).toHaveBeenCalled());
    const spec = api.createNetworkObject.mock.calls[0][1].spec;
    expect(spec.nodes).toEqual(['node-1']);
    expect(spec.probe.addresses).toBeUndefined();
  });

  it('offers a test on a network only on the nodes its bridge is on', () => {
    const fx = networkLab();
    fx.bridges.find(b => b.metadata.name === 'br-data')!.spec!.nodeSelector = {
      matchExpressions: [
        { key: 'kubernetes.io/hostname', operator: 'In', values: ['node-1', 'node-3.lab'] },
      ],
    };
    show(pageData(fx), 'networks');
    fireEvent.click(screen.getByRole('button', { name: 'Test network storage' }));
    const dialog = within(screen.getByRole('dialog', { name: 'Test that the nodes talk' }));
    expect(dialog.getAllByRole('checkbox').map(c => c.closest('label')?.textContent)).toEqual([
      'node-1',
      'node-3',
    ]);
  });

  it("refuses a probe address in use under its node: a node's own, a gateway, or one given twice", () => {
    show(pageData(networkLab()), 'bridges');
    fireEvent.click(screen.getByRole('button', { name: 'Test bridge br-data' }));
    const dialog = within(screen.getByRole('dialog', { name: 'Test that the nodes talk' }));
    const field = (node: string) =>
      dialog.getByLabelText(`Temporary address of ${node}`) as HTMLInputElement;
    const type = (node: string, value: string) =>
      fireEvent.change(field(node), { target: { value } });
    /** What is written under the node's own field. */
    const under = (node: string) =>
      document.getElementById(field(node).getAttribute('aria-describedby') ?? '')?.textContent;
    const run = dialog.getByRole('button', { name: 'Run test' }) as HTMLButtonElement;
    type('node-1', '192.168.1.12/24');
    type('node-2', '192.168.1.1/24');
    type('node-3', '10.0.50.3/24');
    fireEvent.click(run);
    expect(under('node-1')).toMatch(
      /^node-1: 192\.168\.1\.12 is the address of node-2's interface br-mgmt/
    );
    expect(under('node-2')).toMatch(/^node-2: 192\.168\.1\.1 is the default gateway of node-1/);
    expect(under('node-3')).toBeUndefined();
    expect(run.disabled).toBe(true);
    type('node-1', '10.0.50.1/24');
    type('node-2', '10.0.50.1/24');
    expect(under('node-1')).toBeUndefined();
    expect(under('node-2')).toBe(
      'node-2: 10.0.50.1 is given to node-1 too: give each node its own address.'
    );
    expect(api.createNetworkObject).not.toHaveBeenCalled();
    type('node-2', '10.0.50.2/24');
    expect(run.disabled).toBe(false);
  });

  it('probes a VLAN on a bridge before anything is configured', async () => {
    api.createNetworkObject.mockResolvedValue({ metadata: { name: 'probe-x' } });
    show(pageData(networkLab()), 'bridges');
    fireEvent.click(screen.getByRole('button', { name: 'Test bridge br-data' }));
    const dialog = within(screen.getByRole('dialog', { name: 'Test that the nodes talk' }));
    fireEvent.change(dialog.getByLabelText('VLAN'), { target: { value: '50' } });
    fireEvent.click(dialog.getByRole('button', { name: 'Run test' }));
    await waitFor(() => expect(api.createNetworkObject).toHaveBeenCalled());
    expect(api.createNetworkObject.mock.calls[0][1].spec.probe).toMatchObject({
      bridge: 'br-data',
      vlan: 50,
    });
  });
});

describe('firewall', () => {
  it('shows firewalld per node, the rules and who made them', () => {
    show(pageData(networkLab()), 'firewall');
    expect(screen.getByText(/k4all only opens ports here; it never closes one/)).toBeTruthy();
    expect(screen.getAllByText('firewalld runs').length).toBe(3);
    const cairn = rowOf(screen.getByRole('table', { name: 'Firewall rules' }), 'cairn-ceph-mon');
    expect(cairn.getByText('made by cairn')).toBeTruthy();
    expect(cairn.getByText('read only')).toBeTruthy();
    expect(cairn.queryByRole('button', { name: /Edit/ })).toBeNull();
    const nfs = rowOf(screen.getByRole('table', { name: 'Firewall rules' }), 'nfs');
    expect(nfs.getByText('2049/tcp')).toBeTruthy();
    expect(nfs.getByRole('button', { name: 'Edit firewall rule nfs' })).toBeTruthy();
  });

  it("shows a rule's failure and the nodes it waits for, in the operator's words", () => {
    const fx = networkLab();
    const nfs = fx.firewallRules.find(r => r.metadata.name === 'nfs')!;
    nfs.status = {
      phase: 'Failed',
      message: 'the network storage has no subnet yet; the nodes keep their current openings',
      nodes: [
        { name: 'node-1', phase: 'Ready' },
        { name: 'node-2', phase: 'Ready' },
        {
          name: 'node-3',
          phase: 'Pending',
          reason: 'NotReady',
          message: 'the node is not ready: it gets its openings once it is back',
        },
        { name: 'node-4', phase: 'Failed', reason: 'Refused', message: 'firewalld refused it' },
        { name: 'node-5', phase: 'Pending', reason: 'SomethingNew', message: 'waits for news' },
      ],
    };
    show(pageData(fx), 'firewall');
    const row = rowOf(screen.getByRole('table', { name: 'Firewall rules' }), 'nfs');
    expect(
      row.getByText('the network storage has no subnet yet; the nodes keep their current openings')
    ).toBeTruthy();
    // Each node's message as it is, after the mark of its reason.
    for (const [text, reason] of [
      ['node-3: the node is not ready: it gets its openings once it is back', 'node not ready'],
      ['node-4: firewalld refused it', 'refused by firewalld'],
      ['node-5: waits for news', 'SomethingNew'],
    ]) {
      expect(within(row.getByText(text)).getByRole('img', { name: reason })).toBeTruthy();
    }
    expect(row.getByText('2/5 nodes')).toBeTruthy();
  });

  it('without firewalld: every port is open, said as a fact and not as an error', () => {
    const fx = networkSingleNode();
    show(pageData(fx), 'firewall');
    expect(screen.getByText(/firewalld is not running on any node/)).toBeTruthy();
    expect(screen.getByText(/firewalld is not running: every port is open/)).toBeTruthy();
    expect(screen.getByText('no firewalld')).toBeTruthy();
  });

  it('opens ports from a preset, to a network, with a review that has no confirmation timer', async () => {
    show(pageData(networkLab()), 'firewall');
    fireEvent.click(screen.getByRole('button', { name: 'Open ports' }));
    const dialog = within(screen.getByRole('dialog', { name: 'Open ports on the nodes' }));
    fireEvent.click(dialog.getByText(/Ceph monitors/));
    expect((dialog.getByLabelText('Ports') as HTMLInputElement).value).toMatch(/3300/);
    fireEvent.click(dialog.getByRole('radio', { name: 'A network (its subnet)' }));
    fireEvent.mouseDown(dialog.getByLabelText('Network'));
    fireEvent.click(screen.getByRole('option', { name: /^storage/ }));
    // Only on two nodes: every node starts ticked, node-1 is taken out.
    fireEvent.click(dialog.getByRole('radio', { name: 'Chosen nodes' }));
    const node1 = dialog.getByRole('button', { name: /^node-1/ });
    expect(node1.getAttribute('aria-pressed')).toBe('true');
    fireEvent.click(node1);
    expect(node1.getAttribute('aria-pressed')).toBe('false');
    expect(dialog.getByText(/2 of 3/)).toBeTruthy();
    fireEvent.click(dialog.getByRole('button', { name: 'Review' }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Apply changes' })).toBeTruthy());
    expect(
      screen.queryByRole('checkbox', { name: 'Undo automatically unless I confirm within' })
    ).toBeNull();
    const [resource, body] = api.createNetworkObject.mock.calls[0];
    expect(resource).toBe('firewallrules');
    expect(body.kind).toBe('FirewallRule');
    expect(body.spec.network).toBe('storage');
    expect(body.spec.ports).toEqual([
      { port: 3300, protocol: 'TCP' },
      { port: 6789, protocol: 'TCP' },
    ]);
    // node-3's hostname label is node-3.lab: the selector says that.
    expect(body.spec.nodeSelector).toEqual({
      matchExpressions: [
        { key: 'kubernetes.io/hostname', operator: 'In', values: ['node-2', 'node-3.lab'] },
      ],
    });
    expect(body.metadata.annotations).toBeUndefined();
  });
});

describe('advanced', () => {
  it('lists nmstate policies, enactments and attachment definitions, k4all-made or not', () => {
    const { policies, enactments } = nmstatePolicies();
    const list = <T,>(value: T[]) => ({
      value,
      loading: false,
      missing: false,
      error: null,
      refresh: () => undefined,
    });
    render(
      <MemoryRouter>
        <AdvancedView
          raw={
            {
              policies: list(policies),
              enactments: list(enactments),
              attachments: list(attachmentDefinitions()),
            } as never
          }
        />
      </MemoryRouter>
    );
    expect(screen.getAllByText('made by k4all').length).toBeGreaterThan(0);
    expect(screen.getAllByText("not k4all's").length).toBeGreaterThan(0);
    fireEvent.click(screen.getAllByRole('button', { name: /^YAML of / })[0]);
    expect(screen.getByRole('dialog').textContent).toMatch(/desiredState|spec:/);
  });

  it('says when nmstate is not installed', () => {
    const missing = { value: null, loading: false, missing: true, error: null };
    render(
      <MemoryRouter>
        <AdvancedView
          raw={{ policies: missing, enactments: missing, attachments: missing } as never}
        />
      </MemoryRouter>
    );
    expect(screen.getAllByText('nmstate is not installed on this cluster.').length).toBe(2);
  });
});
