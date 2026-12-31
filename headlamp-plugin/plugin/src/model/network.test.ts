/*
 * The Network page's read side: inventories (the operator's, and nmstate's
 * as the fallback, with either CNI's interfaces left out), phases, pending
 * confirmations, bridge and network rows, colours, and the gate.
 */

import { networkLab, networkSingleNode, nodeNetworkState } from './fixtures';
import {
  awaitsConfirmation,
  bridgeRows,
  buildInventory,
  carriesManagement,
  confirmStateOf,
  countdownText,
  inventoryFromNodeConfigs,
  inventoryFromNodeNetworkState,
  isCniInterface,
  isFreeNic,
  isLeaving,
  isMainInterface,
  neighborText,
  NETWORK_PALETTE,
  networkColors,
  networkRows,
  networkSupport,
  nodeNetworkSummary,
  nodePhaseView,
  nodeReasonOf,
  nodesOfBridge,
  pendingChanges,
  phaseView,
  REASON_VIEW,
  reasonLook,
  reasonView,
  rolloutOf,
  shortInterfaceName,
  speedText,
  uplinkText,
} from './network';
import { NODE_REASONS } from './networkTypes';
import { nodeInfosOf } from './nodeSelection';

const NOW = Date.parse('2026-12-19T10:00:15Z');

describe('inventory', () => {
  it('takes the operator inventory of every node, in node order', () => {
    const lab = networkLab();
    const inv = buildInventory(lab.nodeConfigs, [], lab.nodes);
    expect(inv.map(i => i.node)).toEqual(['node-1', 'node-2', 'node-3']);
    expect(inv[0].source).toBe('nodeconfig');
    expect(inv[0].defaultRouteInterface).toBe('br-mgmt');
  });

  it('knows a free NIC from a used one', () => {
    const lab = networkLab();
    const inv = buildInventory(lab.nodeConfigs, [], lab.nodes)[0];
    const free = inv.interfaces.filter(i => isFreeNic(inv, i)).map(i => i.name);
    expect(free).toEqual(['eno4']);
    const single = buildInventory(networkSingleNode().nodeConfigs, [], [])[0];
    expect(single.interfaces.filter(i => isFreeNic(single, i))).toEqual([]);
  });

  it('follows the main interface down to the NIC under the bridge', () => {
    const lab = networkLab();
    const inv = buildInventory(lab.nodeConfigs, [], lab.nodes)[0];
    expect(carriesManagement(inv, 'eno1')).toBe(true);
    expect(carriesManagement(inv, 'eno2')).toBe(false);
    expect(carriesManagement(inv, 'eno4')).toBe(false);
    expect(carriesManagement(inv, 'nope')).toBe(false);
  });

  describe('from nmstate, when NodeConfig has no status.network', () => {
    it.each(['calico', 'cilium'] as const)('leaves the interfaces of %s out', cni => {
      const inv = inventoryFromNodeNetworkState(nodeNetworkState('k4all-1', cni), [
        '192.168.6.200',
      ]);
      expect(inv.interfaces.map(i => `${i.type}:${i.name}`)).toEqual([
        'ethernet:ens18',
        'ethernet:ens19',
        'ovs-bridge:ovs-bridge',
        'ovs-interface:ovs-bridge',
      ]);
      expect(inv.source).toBe('nmstate');
    });

    it('names the CNI interfaces of both CNIs, and the temporary ones of a test', () => {
      for (const name of [
        'cali3a1f0b2c4d5',
        'vxlan.calico',
        'tunl0',
        'cilium_host',
        'cilium_net',
        'cilium_vxlan',
        'lxc1a2b3c4d5e6f',
        'lxc_health',
        'k4t30a',
        'ovs-system',
      ]) {
        expect([name, isCniInterface(name)]).toEqual([name, true]);
      }
      for (const name of ['ens18', 'eno1', 'bond0', 'br-data', 'ovs-bridge', 'storage']) {
        expect([name, isCniInterface(name)]).toEqual([name, false]);
      }
    });

    it('does not say DHCP of a static address next to an automatic IPv6', () => {
      const nns = nodeNetworkState();
      const port = nns.status!.currentState!.interfaces!.find(i => i.type === 'ovs-interface')!;
      port.ipv4!.dhcp = false;
      port.ipv6 = {
        enabled: true,
        dhcp: true,
        autoconf: true,
        address: [{ ip: 'fe80::1', 'prefix-length': 64 }],
      };
      const inv = inventoryFromNodeNetworkState(nns, ['192.168.6.200']);
      expect(inv.interfaces.find(i => i.type === 'ovs-interface')!.dhcp).toBeUndefined();
    });

    it('leaves out what NetworkManager remembers of a veth, and keeps a NIC that is down', () => {
      const nns = nodeNetworkState();
      nns.status!.currentState!.interfaces!.push(
        { name: 'eth0', type: 'ethernet', state: 'ignore' },
        { name: 'ens20', type: 'ethernet', state: 'ignore', 'mac-address': 'BC:24:11:00:00:03' }
      );
      const names = inventoryFromNodeNetworkState(nns).interfaces.map(i => i.name);
      expect(names).not.toContain('eth0');
      expect(names).toContain('ens20');
      expect(names).toContain('ens19');
    });

    it('shapes interfaces like the operator does', () => {
      const inv = inventoryFromNodeNetworkState(nodeNetworkState(), ['192.168.6.200']);
      const ens18 = inv.interfaces.find(i => i.name === 'ens18')!;
      expect(ens18).toEqual({
        name: 'ens18',
        type: 'ethernet',
        state: 'up',
        mac: 'BC:24:11:00:00:01',
        mtu: 1500,
        speedMbps: 10000,
        controller: 'ovs-bridge',
        neighbor: { systemName: 'sw-lab', portID: 'ge-0/0/7', vlans: [6, 30] },
      });
      const ens19 = inv.interfaces.find(i => i.name === 'ens19')!;
      expect(ens19.state).toBe('down');
      expect(ens19.speedMbps).toBeUndefined();
      const port = inv.interfaces.find(i => i.type === 'ovs-interface')!;
      expect(port.addresses).toEqual(['192.168.6.200/24']);
      expect(port.dhcp).toBe(true);
      expect(port.controller).toBe('ovs-bridge');
      expect(port.management).toBe(true);
      const bridge = inv.interfaces.find(i => i.type === 'ovs-bridge')!;
      expect(bridge.ports).toEqual(['ens18', 'ovs-bridge']);
      expect(bridge.management).toBeUndefined();
      expect(bridge.controller).toBeUndefined();
      expect(inv.defaultRouteInterface).toBe('ovs-bridge');
      expect(inv.defaultGateway).toBe('192.168.6.1');
      expect(inv.dnsServers).toEqual(['192.168.6.1']);
      expect(isFreeNic(inv, ens19)).toBe(true);
      expect(isFreeNic(inv, ens18)).toBe(false);
    });

    it('marks the default route interface when the node address is not known', () => {
      const inv = inventoryFromNodeNetworkState(nodeNetworkState());
      expect(inv.interfaces.filter(i => i.management).map(i => `${i.type}:${i.name}`)).toEqual([
        'ovs-interface:ovs-bridge',
      ]);
    });

    it('is used only for nodes the operator has no inventory of', () => {
      const single = networkSingleNode();
      const both = buildInventory(single.nodeConfigs, [nodeNetworkState('k4all-1')], single.nodes);
      expect(both).toHaveLength(1);
      expect(both[0].source).toBe('nodeconfig');
      const old = buildInventory(
        [{ metadata: { name: 'k4all-1' }, status: { nodeName: 'k4all-1' } }],
        [nodeNetworkState('k4all-1')],
        single.nodes
      );
      expect(old[0].source).toBe('nmstate');
      expect(old[0].interfaces.find(i => i.management)?.name).toBe('ovs-bridge');
    });
  });

  it('writes speeds and neighbours', () => {
    expect(speedText(10000)).toBe('10 Gb/s');
    expect(speedText(2500)).toBe('2.5 Gb/s');
    expect(speedText(100)).toBe('100 Mb/s');
    expect(speedText(0)).toBe('');
    expect(neighborText({ systemName: 'sw-core-1', portID: 'Te1/0/2' })).toBe(
      'sw-core-1 · Te1/0/2'
    );
    expect(neighborText({ portDescription: 'uplink' })).toBe('uplink');
    expect(neighborText(undefined)).toBe('');
  });
});

describe('phases', () => {
  it('reads each phase with a state, a label and an icon', () => {
    expect(phaseView('Ready').label).toBe('Ready');
    expect(phaseView('Ready').state).toBe('up');
    expect(phaseView('Applying').busy).toBe(true);
    expect(phaseView('Failed').tone).toBe('error');
    expect(phaseView('RolledBack').label).toBe('Rolled back');
    expect(phaseView('Adopted').state).toBe('adopted');
    expect(phaseView(undefined).state).toBe('pending');
    for (const p of ['Ready', 'Applying', 'Failed', 'RolledBack', 'Adopted', 'Skipped', '']) {
      expect(phaseView(p).icon).toMatch(/^mdi:/);
    }
  });

  it('says a ready change still waits for its confirmation', () => {
    const lab = networkLab();
    const net = lab.networks.find(n => n.metadata.name === 'workloads')!;
    expect(awaitsConfirmation(net)).toBe(true);
    const waiting = phaseView('Ready', confirmStateOf(net));
    expect(waiting.state).toBe('waiting');
    expect(waiting.label).toBe('Waiting for confirmation');
    net.status!.confirmation!.state = 'Confirmed';
    expect(phaseView('Ready', confirmStateOf(net)).state).toBe('up');
    expect(phaseView('Failed', 'waiting').state).toBe('failed');
  });

  it('counts a rollout and keeps the failure messages', () => {
    const migration = networkLab().networks.find(n => n.metadata.name === 'migration')!;
    const r = rolloutOf(migration.status?.nodes);
    expect(r.text).toBe('1/3 nodes');
    expect(r.failed).toEqual([
      {
        node: 'node-2',
        phase: 'Failed',
        message:
          'nmstate rolled the node back: failed to verify the state, the API server did not answer',
      },
    ]);
    expect(rolloutOf([{ name: 'a', phase: 'Skipped' }]).total).toBe(0);
    expect(rolloutOf(undefined).text).toBe('0/0 nodes');
  });

  it('counts a node that left the node selector apart, while the object is removed from it', () => {
    const r = rolloutOf([
      { name: 'node-1', phase: 'Ready' },
      { name: 'node-2', phase: 'Ready' },
      { name: 'node-3', phase: 'Applying', message: 'outside the nodeSelector: being removed…' },
    ]);
    expect(r).toMatchObject({ total: 2, ready: 2, applying: [], removing: ['node-3'] });
    expect(r.text).toBe('2/2 nodes');
    // A removal that fails is a failure like any other.
    const failed = rolloutOf([
      { name: 'node-3', phase: 'Failed', message: 'outside the nodeSelector: removal failed' },
    ]);
    expect(failed.failed[0].node).toBe('node-3');
  });
});

describe('reasons', () => {
  it("takes the operator's reason, and reads the message only for a node outside the selector", () => {
    // The reason wins over the words.
    expect(
      nodeReasonOf({ name: 'a', phase: 'Pending', reason: 'NotReady', message: 'anything' })
    ).toBe('NotReady');
    // An older operator: no reason. Only the node selector's prefix is read.
    expect(
      nodeReasonOf({ name: 'a', phase: 'Applying', message: 'outside the nodeSelector: x' })
    ).toBe('OutsideSelector');
    expect(
      nodeReasonOf({
        name: 'a',
        phase: 'Pending',
        message: 'waits for Cilium: kube-system/cilium-config does not name the bridge',
      })
    ).toBeUndefined();
    expect(nodeReasonOf({ name: 'a', phase: 'Pending' })).toBeUndefined();
    // A reason the page does not know is kept, and has no look of its own.
    expect(nodeReasonOf({ name: 'a', reason: 'SomethingNew' })).toBe('SomethingNew');
    expect(reasonView('SomethingNew')).toBeUndefined();
    expect(reasonView('toString')).toBeUndefined();
    // It still marks its message: a neutral icon, and the reason as written.
    expect(reasonLook('SomethingNew')).toEqual({
      label: 'SomethingNew',
      icon: 'mdi:information-outline',
    });
    expect(reasonLook(undefined)).toBeUndefined();
  });

  it("covers every reason of the operator's enum", () => {
    // NetworkNodeReasons, api/v1alpha1/network_types.go.
    const operator =
      'OutsideSelector;NoAddress;Removing;Adopted;WaitsForTakeOver;Unreported;NoNmstate;NotReady;WaitsForCilium;RestartsCilium;CiliumNotReady;WaitsForBridge;WaitsForTurn;NodesBusy;StoppedByFailure;Applying;ApplyFailed;Lost;Timeout;Unplannable;KeepsCurrent;NameTaken;Stuck;VIPRefused;MovesVIP;VIPNotMoved'.split(
        ';'
      );
    expect(Object.values(NODE_REASONS).sort()).toEqual([...operator].sort());
    for (const reason of operator) {
      expect(reasonLook(reason)?.label, reason).toBeTruthy();
      expect(reasonLook(reason)?.icon, reason).toMatch(/^mdi:/);
      expect(reasonLook(reason)?.icon, reason).not.toBe('mdi:information-outline');
    }
  });

  it('tells a removal by its reason: left the nodes, lost its address, or deleted', () => {
    const r = rolloutOf([
      { name: 'node-1', phase: 'Ready' },
      { name: 'node-2', phase: 'Applying', reason: 'OutsideSelector', message: 'x' },
      { name: 'node-3', phase: 'Applying', reason: 'NoAddress', message: 'x' },
      { name: 'node-4', phase: 'Applying', reason: 'Applying' },
      { name: 'node-5', phase: 'Skipped', reason: 'NoAddress', message: 'x' },
      { name: 'node-6', phase: 'Failed', reason: 'Stuck', message: 'x' },
      { name: 'node-7', phase: 'Applying', reason: 'toString' },
    ]);
    expect(r).toMatchObject({
      total: 4,
      ready: 1,
      applying: ['node-4', 'node-7'],
      removing: ['node-2', 'node-3'],
      removingLines: [
        'Being removed from node-2: outside its nodes now',
        'Being removed from node-3: it has no address for the node now',
      ],
    });
    expect(r.failed.map(f => f.node)).toEqual(['node-6']);
    // Deleted: every node left in the status is one it goes away from.
    expect(
      rolloutOf([
        { name: 'node-1', phase: 'Applying', reason: 'Removing', message: 'being removed' },
        { name: 'node-2', phase: 'Applying', reason: 'Removing', message: 'being removed' },
      ])
    ).toMatchObject({ total: 0, removingLines: ['Being removed from node-1, node-2'] });
  });

  it('counts a node leaving by its reason, whatever the message says', () => {
    const leaving = { name: 'node-3', phase: 'Applying', reason: 'OutsideSelector', message: 'x' };
    expect(isLeaving(leaving)).toBe(true);
    expect(rolloutOf([{ name: 'node-1', phase: 'Ready' }, leaving])).toMatchObject({
      total: 1,
      removing: ['node-3'],
    });
    // With a reason, the words no longer count.
    expect(
      isLeaving({
        name: 'node-3',
        phase: 'Applying',
        reason: 'NotReady',
        message: 'outside the nodeSelector: but the reason says otherwise',
      })
    ).toBe(false);
    // A removal that failed is a failure.
    expect(isLeaving({ ...leaving, phase: 'Failed' })).toBe(false);
  });

  it('gives each waiting or failed node its reason in the rollout', () => {
    const r = rolloutOf([
      { name: 'node-1', phase: 'Ready', reason: 'WaitsForCilium' },
      {
        name: 'node-2',
        phase: 'Pending',
        reason: 'WaitsForCilium',
        message: 'waits for Cilium: the agent on this node started before ...',
      },
      { name: 'node-3', phase: 'Pending', message: 'the node is not ready: ...' },
      { name: 'node-4', phase: 'Failed', reason: 'Timeout', message: 'nmstate has not finished' },
    ]);
    expect(r.notes).toEqual([
      {
        node: 'node-2',
        message: 'waits for Cilium: the agent on this node started before ...',
        reason: 'WaitsForCilium',
      },
      { node: 'node-3', message: 'the node is not ready: ...' },
    ]);
    expect(r.failed).toEqual([
      { node: 'node-4', phase: 'Failed', message: 'nmstate has not finished', reason: 'Timeout' },
    ]);
  });

  it('reads a node by its phase, and while it is not done by its reason', () => {
    const waits = nodePhaseView({ name: 'n', phase: 'Pending', reason: 'WaitsForCilium' }, 'Ready');
    expect(waits).toMatchObject({
      state: 'pending',
      label: 'Pending · waits for Cilium',
      icon: REASON_VIEW.WaitsForCilium.icon,
    });
    expect(nodePhaseView({ name: 'n', phase: 'Failed', reason: 'Timeout' }, undefined).label).toBe(
      'Failed · nmstate did not finish'
    );
    // Done: the reason does not matter.
    expect(nodePhaseView({ name: 'n', phase: 'Ready', reason: 'NotReady' }, undefined)).toEqual(
      phaseView('Ready')
    );
    // An adopted bridge: whether k4all takes it over.
    expect(
      nodePhaseView({ name: 'n', phase: 'Adopted', reason: 'WaitsForTakeOver' }, undefined).label
    ).toBe('Adopted · waits until k4all takes it over');
    expect(nodePhaseView({ name: 'n', phase: 'Adopted', reason: 'Adopted' }, undefined)).toEqual(
      phaseView('Adopted')
    );
    // Being applied says no more than Applying.
    expect(nodePhaseView({ name: 'n', phase: 'Applying', reason: 'Applying' }, undefined)).toEqual(
      phaseView('Applying')
    );
    // Unknown reason, or none: the phase alone.
    expect(nodePhaseView({ name: 'n', phase: 'Pending', reason: 'New' }, undefined)).toEqual(
      phaseView('Pending')
    );
    // No status on the node: the object's phase.
    expect(nodePhaseView(undefined, 'Applying')).toEqual(phaseView('Applying'));
  });
});

describe('pending confirmations', () => {
  it('finds the change that waits, with what is left', () => {
    const lab = networkLab();
    const pending = pendingChanges(lab.bridges, lab.networks, NOW);
    expect(pending).toHaveLength(1);
    expect(pending[0]).toMatchObject({
      resource: 'clusternetworks',
      what: 'Network',
      name: 'workloads',
      state: 'Waiting',
      generation: 3,
      remainingMs: 105000,
      neverConfirmed: false,
    });
    expect(countdownText(pending[0].remainingMs!)).toBe('1:45');
  });

  it('never goes below zero', () => {
    const lab = networkLab();
    const late = pendingChanges([], lab.networks, Date.parse('2026-12-19T11:00:00Z'));
    expect(late[0].remainingMs).toBe(0);
    expect(countdownText(0)).toBe('0:00');
    expect(countdownText(7000)).toBe('0:07');
  });

  it('reads Waiting without a deadline as still rolling out, with the progress', () => {
    // network_confirm.go: the deadline is set once the change is on the nodes.
    const lab = networkLab();
    const net = lab.networks.find(n => n.metadata.name === 'workloads')!;
    delete net.status!.confirmation!.deadline;
    net.status!.nodes = [
      { name: 'node-1', phase: 'Ready' },
      { name: 'node-2', phase: 'Applying' },
      { name: 'node-3', phase: 'Pending' },
    ];
    const [p] = pendingChanges([], [net], NOW);
    expect(p).toMatchObject({ name: 'workloads', state: 'Applying', generation: 3 });
    expect(p.remainingMs).toBeUndefined();
    expect(p.rollout).toMatchObject({ ready: 1, total: 3, applying: ['node-2'] });
    expect(awaitsConfirmation(net)).toBe(false);
    expect(phaseView('Ready', confirmStateOf(net)).state).toBe('up');
  });

  it('tells a rollout that stopped from a change to confirm', () => {
    // network_confirm.go: the deadline of a stopped rollout comes with stoppedAt.
    const lab = networkLab();
    const net = lab.networks.find(n => n.metadata.name === 'workloads')!;
    const confirmation = net.status!.confirmation!;
    confirmation.stoppedAt = '2026-12-19T09:50:00Z';
    confirmation.message = 'the change is on 1 of 3 nodes, and the rollout stopped at node-2';
    const [p] = pendingChanges([], [net], NOW);
    expect(p).toMatchObject({
      state: 'Stopped',
      generation: 3,
      remainingMs: 105000,
      message: confirmation.message,
    });
    // A node that has the change is Ready: it is not that which waits.
    expect(awaitsConfirmation(net)).toBe(false);
    expect(confirmStateOf(net)).toBeUndefined();
    // It goes on: no deadline, and the operator says what happens if it stops again.
    delete confirmation.deadline;
    expect(pendingChanges([], [net], NOW)[0]).toMatchObject({
      state: 'Applying',
      message: confirmation.message,
    });
  });

  it('does not offer to keep a generation the waiting status is not about', () => {
    const lab = networkLab();
    const net = lab.networks.find(n => n.metadata.name === 'workloads')!;
    // Someone saved generation 4 with a timeout; the status still waits for 3.
    net.metadata.generation = 4;
    const [p] = pendingChanges([], [net], NOW);
    expect(p).toMatchObject({ state: 'Applying', generation: 4 });
    expect(awaitsConfirmation(net)).toBe(false);
  });

  it('shows a change with a timeout that is still on its way to the nodes', () => {
    const lab = networkLab();
    const bridge = lab.bridges[1];
    bridge.metadata.annotations = { 'network.k4all.magesgate.com/confirm-timeout': '2m' };
    bridge.metadata.generation = 3;
    bridge.status = { ...bridge.status, phase: 'Applying' };
    const pending = pendingChanges([bridge], [], NOW);
    expect(pending[0]).toMatchObject({ name: 'br-data', state: 'Applying', neverConfirmed: true });
  });

  it('follows a revert until every node has the last confirmed configuration', () => {
    // network_confirm.go: Reverting from the spec put back until the nodes have it.
    const lab = networkLab();
    const net = lab.networks.find(n => n.metadata.name === 'workloads')!;
    net.metadata.generation = 4;
    delete net.metadata.annotations!['network.k4all.magesgate.com/confirm-timeout'];
    net.status = {
      ...net.status,
      phase: 'Applying',
      nodes: [
        { name: 'node-1', phase: 'Ready' },
        { name: 'node-2', phase: 'Applying' },
      ],
      confirmation: {
        generation: 3,
        state: 'Reverting',
        message:
          'the change (generation 3) was not confirmed within 2m0s: the spec was put back as last confirmed; not on every node yet: node-2 Applying',
      },
    };
    const [p] = pendingChanges([], [net], NOW);
    expect(p).toMatchObject({ name: 'workloads', state: 'Reverting' });
    expect(p.message).toMatch(/not on every node yet: node-2 Applying$/);
    expect(p.rollout).toMatchObject({ ready: 1, total: 2, applying: ['node-2'] });
    // In progress where the object is drawn, not on a node that has it back.
    expect(confirmStateOf(net)).toBe('reverting');
    expect(phaseView('Applying', confirmStateOf(net))).toMatchObject({
      state: 'reverting',
      label: 'Being undone',
      busy: true,
    });
    expect(confirmStateOf(net, { phase: 'Ready' })).toBeUndefined();
    expect(phaseView('Failed', confirmStateOf(net)).state).toBe('failed');
    // Reverted: done, nothing to show.
    net.status.confirmation!.state = 'Reverted';
    expect(pendingChanges([], [net], NOW)).toEqual([]);
    expect(confirmStateOf(net)).toBeUndefined();
  });

  it('says a failed undo, and accepts it for the generation the object has now', () => {
    const lab = networkLab();
    const net = lab.networks.find(n => n.metadata.name === 'workloads')!;
    net.metadata.generation = 4;
    const message = 'the undo failed: node-2: this node still has the change';
    net.status = {
      ...net.status,
      phase: 'Failed',
      confirmation: { generation: 3, state: 'RevertFailed', message },
    };
    const confirmed = 'network.k4all.magesgate.com/confirmed-generation';
    const failed = () => pendingChanges([], [net], NOW)[0];
    expect(failed()).toMatchObject({
      name: 'workloads',
      state: 'RevertFailed',
      generation: 4,
      accepted: false,
      message,
    });
    expect(phaseView('Failed', confirmStateOf(net)).state).toBe('failed');
    // The generation that was undone is not the one to accept.
    net.metadata.annotations![confirmed] = '3';
    expect(failed().accepted).toBe(false);
    net.metadata.annotations![confirmed] = '4';
    expect(failed().accepted).toBe(true);
    // Until the operator has seen the Accept, its message still asks for one.
    const asks = ' An upgrade waits for a person: repair the node, or accept the nodes as they are';
    net.status.confirmation!.message = `${message}.${asks}`;
    expect(failed().message).toBe(`${message}.`);
    const says = `${message}. A person accepted the nodes as they are, and no upgrade waits for it`;
    net.status.confirmation!.message = says;
    expect(failed().message).toBe(says);
    net.metadata.annotations![confirmed] = '3';
    net.status.confirmation!.message = `${message}.${asks}`;
    expect(failed().message).toBe(`${message}.${asks}`);
  });

  it('puts the most urgent first', () => {
    const lab = networkLab();
    const storage = lab.networks[0];
    storage.status!.confirmation = {
      generation: 1,
      state: 'Waiting',
      deadline: '2026-12-19T10:00:30Z',
    };
    expect(pendingChanges(lab.bridges, lab.networks, NOW).map(p => p.name)).toEqual([
      'storage',
      'workloads',
    ]);
  });
});

describe('the main interface', () => {
  it("is the marked interface or the default route's, never the ovs-bridge entry", () => {
    const inv = buildInventory(networkLab().nodeConfigs, [], networkLab().nodes)[0];
    const main = inv.interfaces
      .filter(i => isMainInterface(inv, i))
      .map(i => `${i.name}/${i.type}`);
    expect(main).toEqual(['br-mgmt/ovs-interface']);
    // Under it: the NIC of br-mgmt carries the management traffic, and is not free.
    expect(carriesManagement(inv, 'eno1')).toBe(true);
    expect(isFreeNic(inv, inv.interfaces.find(i => i.name === 'eno1')!)).toBe(false);
    expect(carriesManagement(inv, 'eno4')).toBe(false);
  });
});

describe('interface names', () => {
  it('are shortened as the operator shortens them', () => {
    expect(shortInterfaceName('bond-br-data')).toBe('bond-br-data');
    expect(shortInterfaceName('bond-br-storage')).toBe('bond-br-storage');
    expect(shortInterfaceName('bond-br-replication')).toBe('bond-br-r-54a9a');
    expect(shortInterfaceName('bond-bridge-long-nm')).toBe('bond-brid-14d37');
    // The first nine end in no dash or dot.
    expect(shortInterfaceName('bond-abc-defghijklm')).toBe('bond-abc-d2ca3');
    expect(shortInterfaceName('bond-ab.-cdefghijk')).toBe('bond-ab-97816');
  });
});

describe('bridge rows', () => {
  it('describes the NetworkBridges', () => {
    const lab = networkLab();
    const inv = buildInventory(lab.nodeConfigs, [], lab.nodes);
    const rows = bridgeRows(lab.bridges, lab.networks, inv);
    expect(rows.map(r => r.name)).toEqual(['br-data', 'br-mgmt']);
    const data = rows[0];
    expect(data.managed).toBe(true);
    expect(data.uplinks).toEqual(['eno2 + eno3 (bond-br-data, LACP)']);
    expect(data.mtu).toBe(9000);
    expect(data.networks).toEqual(['migration', 'storage', 'workloads']);
    expect(data.carriesNodeAddress).toEqual([]);
    expect(data.rollout.text).toBe('3/3 nodes');
    const mgmt = rows[1];
    expect(mgmt.uplinks).toEqual(["the node's main interface"]);
    expect(mgmt.carriesNodeAddress).toEqual(['node-1', 'node-2', 'node-3']);
    expect(mgmt.where).toBeUndefined();
  });

  it('says where a bridge on some nodes is, and which nodes it is for', () => {
    const lab = networkLab();
    const inv = buildInventory(lab.nodeConfigs, [], lab.nodes);
    const infos = nodeInfosOf(lab.nodes);
    const bridges = [
      ...lab.bridges,
      {
        metadata: { name: 'br-rack' },
        spec: { nodeSelector: { matchLabels: { rack: 'b' } }, uplink: { interfaces: ['eno4'] } },
      },
    ];
    const row = bridgeRows(bridges, [], inv, infos).find(r => r.name === 'br-rack')!;
    expect(row.where).toBe('nodes with rack=b');
    expect(nodesOfBridge('br-rack', bridges, inv, infos)).toEqual(['node-3']);
    expect(nodesOfBridge('br-data', bridges, inv, infos)).toEqual(['node-1', 'node-2', 'node-3']);
  });

  it('lists the bridge of features.ovsBridge, and any other nobody describes, as adopted', () => {
    const inv = [inventoryFromNodeNetworkState(nodeNetworkState(), ['192.168.6.200'])];
    const rows = bridgeRows([], [], inv);
    expect(rows).toHaveLength(1);
    expect(rows[0]).toMatchObject({
      name: 'ovs-bridge',
      managed: false,
      main: true,
      uplinks: ['ens18'],
      carriesNodeAddress: ['k4all-1'],
      nodes: ['k4all-1'],
    });
    expect(rows[0].view.state).toBe('adopted');
  });

  it('does not say a bridge carries the main address while it waits for Cilium to take it', () => {
    // Under Cilium the operator marks the node carriesNodeAddress while the
    // bridge is still Pending there: the address has not moved yet.
    const lab = networkLab();
    const data = lab.bridges.find(b => b.metadata.name === 'br-data')!;
    data.status!.nodes = [
      {
        name: 'node-1',
        phase: 'Pending',
        carriesNodeAddress: true,
        message:
          'waits for Cilium: kube-system/cilium-config does not name the bridge among its devices yet',
      },
      { name: 'node-2', phase: 'Ready', carriesNodeAddress: true },
    ];
    const rows = bridgeRows([data], [], []);
    expect(rows[0].carriesNodeAddress).toEqual(['node-2']);
  });

  it('writes the bond of an adopted bridge as it writes a described one', () => {
    const lab = networkLab();
    const rows = bridgeRows([], [], buildInventory(lab.nodeConfigs, [], lab.nodes));
    expect(rows.find(r => r.name === 'br-data')!.uplinks).toEqual([
      'eno2 + eno3 (bond-br-data, LACP)',
    ]);
  });

  it('writes uplinks in words, per-node ones too, as the bridge map does', () => {
    expect(uplinkText('br-x', undefined)).toBe('no uplink');
    expect(uplinkText('br-x', { interfaces: ['eno2'] })).toBe('eno2');
    expect(uplinkText('br-x', { interfaces: ['a', 'b'] })).toBe('a + b (bond-br-x, active-backup)');
    expect(
      uplinkText('br-x', { interfaces: ['a', 'b'], bond: { name: 'bond0', mode: '802.3ad' } })
    ).toBe('a + b (bond0, LACP)');
    expect(uplinkText('br-x', { defaultRoute: true })).toBe("the node's main interface");
    const lab = networkLab();
    lab.bridges[1].spec!.nodes = [{ name: 'node-3', uplink: { interfaces: ['eno4'] } }];
    const rows = bridgeRows(lab.bridges, [], []);
    expect(rows[0].uplinks).toEqual(['eno2 + eno3 (bond-br-data, LACP)', 'node-3: eno4']);
  });
});

describe('network rows', () => {
  it('summarises node and workload access', () => {
    const rows = networkRows(networkLab().networks);
    expect(rows.map(r => r.name)).toEqual(['migration', 'storage', 'workloads']);
    const [migration, storage, workloads] = rows;
    expect(storage).toMatchObject({
      bridge: 'br-data',
      vlan: 'VLAN 20',
      cidr: '192.168.20.0/24',
      roles: ['storage'],
      nodeAccess: '3/3 nodes',
      attachments: [],
    });
    expect(workloads.nodeAccess).toBe('none');
    expect(workloads.attachments).toEqual(['default/workloads']);
    expect(workloads.view.state).toBe('waiting');
    expect(migration.nodeAccess).toBe('1/3 nodes');
    expect(migration.view.state).toBe('failed');
  });

  it('names the attachments before the operator made them, and reads DHCP and untagged', () => {
    const rows = networkRows([
      {
        metadata: { name: 'lab' },
        spec: {
          bridge: 'br0',
          nodeAccess: { mode: 'DHCP' },
          workloadAccess: { enabled: true, namespaces: ['team-b', 'team-a'] },
        },
      },
    ]);
    expect(rows[0].vlan).toBe('untagged');
    expect(rows[0].nodeAccess).toBe('DHCP · 0/0 nodes');
    expect(rows[0].attachments).toEqual(['team-a/lab', 'team-b/lab']);
  });
});

describe('network colours', () => {
  it('gives every network its own colour while the palette lasts', () => {
    const names = ['storage', 'vm', 'migration', 'backup', 'dmz', 'lab'];
    const colors = networkColors(names);
    expect(new Set(Object.values(colors)).size).toBe(names.length);
    for (const c of Object.values(colors)) {
      expect(NETWORK_PALETTE).toContain(c);
    }
  });

  it('does not depend on the order, and repeats past the palette', () => {
    expect(networkColors(['b', 'a', 'c'])).toEqual(networkColors(['c', 'b', 'a', 'a']));
    const many = Array.from({ length: 14 }, (_, i) => `net-${i}`);
    expect(Object.keys(networkColors(many))).toHaveLength(14);
  });
});

describe('what the page can do', () => {
  const served = {
    bridgesServed: true,
    networksServed: true,
    testsServed: true,
    firewallServed: true,
    nmstateServed: true,
    operatorVersion: 'v0.7.4',
  };

  it('manages when the kinds are served, whatever the operator version says', () => {
    expect(networkSupport(served)).toEqual({
      manage: true,
      tests: true,
      firewall: true,
      nmstateMissing: false,
      reason: '',
    });
  });

  it('explains an operator that is too old', () => {
    const s = networkSupport({ ...served, bridgesServed: false, networksServed: false });
    expect(s.manage).toBe(false);
    expect(s.tests).toBe(false);
    expect(s.reason).toBe(
      'Bridges, networks and tests come with k4all-operator v0.7.5 (k4all v2.7.7). This cluster runs k4all-operator v0.7.4.'
    );
  });

  it('waits while it does not know, and says nmstate is missing', () => {
    expect(networkSupport({ ...served, bridgesServed: null }).manage).toBe(false);
    expect(networkSupport({ ...served, nmstateServed: false }).nmstateMissing).toBe(true);
    expect(networkSupport({ ...served, firewallServed: false }).firewall).toBe(false);
    expect(networkSupport({ ...served, testsServed: false }).tests).toBe(false);
  });
});

describe('nodeNetworkSummary', () => {
  it('says the NICs, the free ones, the bridges and the networks of a node', () => {
    const lab = networkLab();
    const inv = inventoryFromNodeConfigs(lab.nodeConfigs).find(i => i.node === 'node-1');
    const text = nodeNetworkSummary(inv);
    expect(text).toMatch(/^4 NICs, 1 free · bridges /);
    expect(text).toContain('br-data');
    expect(text).toContain('storage');
    expect(nodeNetworkSummary(undefined)).toBe('');
  });
});
