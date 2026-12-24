import {
  attachmentBridges,
  bridgeUse,
  heldMessage,
  isInUse,
  machineAttachments,
  podAttachments,
} from './bridgeUse';

const nad = (name: string, config: unknown, extra: Record<string, unknown> = {}) => ({
  metadata: { namespace: 'vms', name, ...extra },
  spec: { config: typeof config === 'string' ? config : JSON.stringify(config) },
});
const pod = (name: string, networks: string, phase = 'Running') => ({
  metadata: {
    namespace: 'vms',
    name,
    annotations: { 'k8s.v1.cni.cncf.io/networks': networks },
  },
  status: { phase },
});
const vm = (name: string, networkName: string) => ({
  metadata: { namespace: 'vms', name },
  spec: { template: { spec: { networks: [{}, { multus: { networkName } }] } } },
});

describe('the attachments of a bridge', () => {
  it('are named by the config, by a plugin of it, or by the resource', () => {
    expect(attachmentBridges(nad('a', { type: 'ovs', bridge: 'ovs-bridge' }))).toEqual([
      'ovs-bridge',
    ]);
    expect(
      attachmentBridges(nad('b', { plugins: [{ type: 'tuning' }, { bridge: 'br-data' }] }))
    ).toEqual(['br-data']);
    expect(
      attachmentBridges(
        nad('c', '', {
          annotations: {
            'k8s.v1.cni.cncf.io/resourceName': 'ovs-cni.network.kubevirt.io/ovs-bridge',
          },
        })
      )
    ).toEqual(['ovs-bridge']);
    expect(attachmentBridges(nad('d', 'not json'))).toEqual([]);
    // field by field: one of another type names nothing and hides no other
    expect(attachmentBridges(nad('g', { master: 0, bridge: 'br-data', plugins: {} }))).toEqual([
      'br-data',
    ]);
    expect(
      attachmentBridges(nad('h', { plugins: ['x', null, { master: ['a'] }, { bridge: 'br-b' }] }))
    ).toEqual(['br-b']);
    // on the bridge's own interface
    expect(attachmentBridges(nad('e', { type: 'macvlan', master: 'ovs-bridge' }))).toEqual([
      'ovs-bridge',
    ]);
    expect(
      attachmentBridges(nad('f', { plugins: [{ type: 'ipvlan', master: 'ovs-bridge' }] }))
    ).toEqual(['ovs-bridge']);
  });

  it('are asked for by pods in both forms, and by VMs', () => {
    expect(podAttachments(pod('p', 'lan, other/lan@eth1'))).toEqual(['vms/lan', 'other/lan']);
    expect(podAttachments(pod('p', '[{"name":"lan"},{"name":"wan","namespace":"other"}]'))).toEqual(
      ['vms/lan', 'other/wan']
    );
    expect(podAttachments(pod('p', '[broken'))).toEqual([]);
    const byDefault = pod('p', 'lan');
    Object.assign(byDefault.metadata.annotations, {
      'v1.multus-cni.io/default-network': 'other/main',
    });
    expect(podAttachments(byDefault)).toEqual(['other/main', 'vms/lan']);
    // white space around each part does not count
    expect(podAttachments(pod('p', ' lan @net1 , other / wan@eth1'))).toEqual([
      'vms/lan',
      'other/wan',
    ]);
    // in place of the pod network: a bare name is also looked for in Multus's namespace
    const instead = (value: string) => ({
      metadata: {
        namespace: 'vms',
        name: 'p',
        annotations: { 'v1.multus-cni.io/default-network': value },
      },
    });
    expect(podAttachments(instead('main'))).toEqual(['vms/main', 'kube-system/main']);
    expect(podAttachments(instead('[{"name":"main","namespace":"other"}]'))).toEqual([
      'other/main',
    ]);
    expect(machineAttachments(vm('v', 'lan'))).toEqual(['vms/lan']);
  });
});

describe('bridgeUse', () => {
  const lists = {
    networks: [
      { metadata: { name: 'storage' }, spec: { bridge: 'ovs-bridge' } },
      {
        metadata: { name: 'going', deletionTimestamp: '2026-12-19T10:00:00Z' },
        spec: { bridge: 'ovs-bridge' },
      },
      { metadata: { name: 'far' }, spec: { bridge: 'br-data' } },
    ],
    attachments: [
      nad(
        'own',
        { bridge: 'ovs-bridge' },
        { labels: { 'network.k4all.magesgate.com/managed': 'true' } }
      ),
      nad('lan', { bridge: 'ovs-bridge' }),
      nad('far', { bridge: 'br-data' }),
    ],
    pods: [
      pod('through-own', 'own'),
      pod('ended', 'lan', 'Succeeded'),
      pod('elsewhere', 'far'),
      pod('b', 'lan'),
    ],
    machines: [vm('db', 'vms/lan'), vm('away', 'far')],
  };

  it("lists the four kinds, k4all's own attachment only through its pods", () => {
    expect(bridgeUse('ovs-bridge', lists)).toEqual({
      networks: ['storage'],
      attachments: ['vms/lan'],
      machines: ['vms/db'],
      pods: ['vms/b', 'vms/through-own'],
      unread: [],
    });
    expect(isInUse(bridgeUse('br-none', lists))).toBe(false);
    // a network whose delete is held stays on its bridge
    const held = {
      ...lists.networks[1],
      status: { conditions: [{ type: 'InUse', status: 'True', message: 'a pod' }] },
    };
    expect(bridgeUse('ovs-bridge', { ...lists, networks: [held] }).networks).toEqual(['going']);
  });
});

describe('a pod whose attachment was deleted', () => {
  const asks = (field: 'containers' | 'initContainers', kind: 'requests' | 'limits') => ({
    ...pod('left-over', 'deleted'),
    spec: {
      [field]: [{}, { resources: { [kind]: { 'ovs-cni.network.kubevirt.io/ovs-bridge': '1' } } }],
    },
  });
  it('is on the bridge whose resource it asks for', () => {
    const none = { networks: [], attachments: [], machines: [] };
    for (const p of [asks('containers', 'requests'), asks('initContainers', 'limits')]) {
      expect(bridgeUse('ovs-bridge', { ...none, pods: [p] }).pods).toEqual(['vms/left-over']);
      expect(isInUse(bridgeUse('br-data', { ...none, pods: [p] }))).toBe(false);
    }
    const ended = { ...asks('containers', 'requests'), status: { phase: 'Failed' } };
    expect(isInUse(bridgeUse('ovs-bridge', { ...none, pods: [ended] }))).toBe(false);
  });
});

describe('a delete that is held', () => {
  const conditions = [{ type: 'InUse', status: 'True', message: 'a pod is on it' }];
  it('has the message of the condition, only while the bridge is being deleted', () => {
    const deleted = { name: 'b', deletionTimestamp: '2026-12-19T10:00:00Z' };
    expect(heldMessage({ metadata: deleted, status: { conditions } })).toBe('a pod is on it');
    expect(heldMessage({ metadata: { name: 'b' }, status: { conditions } })).toBeUndefined();
    expect(heldMessage({ metadata: deleted })).toBeUndefined();
  });
});
