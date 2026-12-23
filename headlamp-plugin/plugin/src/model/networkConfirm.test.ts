/*
 * Confirm or undo: the confirm-timeout annotation, the patch that carries it,
 * Keep the change and Undo now.
 */

import { networkLab } from './fixtures';
import { buildInventory } from './network';
import {
  buildNetworkPatch,
  CONFIRM_TIMEOUTS,
  confirmPatch,
  DEFAULT_CONFIRM_TIMEOUT,
  isConfirmTimeout,
  newNetworkObject,
  timeoutOps,
  undoPlan,
} from './networkConfirm';
import { nodeInfosOf } from './nodeSelection';
import { applyOps } from './patch';

const lab = () => {
  const f = networkLab();
  return {
    ...f,
    inventory: buildInventory(f.nodeConfigs, [], f.nodes),
    infos: nodeInfosOf(f.nodes),
  };
};
const TIMEOUT = 'network.k4all.magesgate.com/confirm-timeout';

describe('confirm or undo', () => {
  it('writes the timeout with the spec change, in one patch', () => {
    const data = lab().bridges.find(b => b.metadata.name === 'br-data')!;
    const ops = buildNetworkPatch(data, { ...data.spec, mtu: 1500 }, '2m');
    expect(ops).toEqual([
      { op: 'test', path: '/metadata/generation', value: 2 },
      { op: 'replace', path: '/spec/mtu', value: 1500 },
      // No annotations at all: the map is added whole, only on the object as read.
      { op: 'test', path: '/metadata/resourceVersion', value: '901' },
      { op: 'add', path: '/metadata/annotations', value: { [TIMEOUT]: '2m' } },
    ]);
    expect(applyOps(data, ops).metadata.annotations).toEqual({ [TIMEOUT]: '2m' });
    expect(buildNetworkPatch(data, data.spec, '2m')).toEqual([]);
  });

  it('never wipes annotations written after the dialog opened', () => {
    const LAST = 'network.k4all.magesgate.com/last-confirmed-spec';
    const base = lab().bridges.find(b => b.metadata.name === 'br-data')!;
    // Meanwhile the operator recorded the confirmed spec: a new resourceVersion, same generation.
    const now = {
      ...base,
      metadata: {
        ...base.metadata,
        resourceVersion: '902',
        annotations: { [LAST]: '{"mtu":9000}' },
      },
    };
    // Built on the stale copy, the patch no longer applies: it never replaces the map.
    const stale = buildNetworkPatch(base, { ...base.spec, mtu: 1500 }, '2m');
    expect(() => applyOps(now, stale)).toThrow(/resourceVersion/);
    // Built on the object as read now, it sets the timeout key alone.
    const fresh = buildNetworkPatch(base, { ...base.spec, mtu: 1500 }, '2m', now);
    expect(fresh).toContainEqual({ op: 'test', path: '/metadata/generation', value: 2 });
    expect(fresh.some(op => op.path === '/metadata/annotations')).toBe(false);
    expect(applyOps(now, fresh).metadata.annotations).toEqual({
      [LAST]: '{"mtu":9000}',
      [TIMEOUT]: '2m',
    });
  });

  it('keeps the other annotations, and removes an old timeout when none is wanted', () => {
    const vm = lab().networks.find(n => n.metadata.name === 'workloads')!;
    const withTimeout = buildNetworkPatch(vm, { ...vm.spec, vlan: 32 }, '5m');
    expect(withTimeout[withTimeout.length - 1]).toEqual({
      op: 'add',
      path: '/metadata/annotations/network.k4all.magesgate.com~1confirm-timeout',
      value: '5m',
    });
    const without = buildNetworkPatch(vm, { ...vm.spec, vlan: 32 }, null);
    const after = applyOps(vm, without);
    expect(after.metadata.annotations![TIMEOUT]).toBeUndefined();
    expect(Object.keys(after.metadata.annotations!)).toEqual([
      'network.k4all.magesgate.com/last-confirmed-spec',
    ]);
    expect(timeoutOps({ metadata: {} }, null)).toEqual([]);
  });

  it('creates an object with the timeout, or without', () => {
    expect(
      newNetworkObject('k4all.magesgate.com/v1alpha1', 'NetworkBridge', 'br0', { mtu: 9000 }, '2m')
    ).toEqual({
      apiVersion: 'k4all.magesgate.com/v1alpha1',
      kind: 'NetworkBridge',
      metadata: { name: 'br0', annotations: { [TIMEOUT]: '2m' } },
      spec: { mtu: 9000 },
    });
    expect(
      newNetworkObject('k4all.magesgate.com/v1alpha1', 'NetworkBridge', 'br0', {}, null).metadata
    ).toEqual({ name: 'br0' });
  });

  it('keeps a change by confirming its generation only', () => {
    // The operator drops the timeout of a confirmed generation itself. Removing
    // it here would confirm whatever generation is current when it lands.
    expect(confirmPatch(3)).toEqual({
      metadata: {
        annotations: { 'network.k4all.magesgate.com/confirmed-generation': '3' },
      },
    });
  });

  it('undoes a change by writing the last confirmed spec back, without a timeout', () => {
    const vm = lab().networks.find(n => n.metadata.name === 'workloads')!;
    const plan = undoPlan(vm);
    expect(plan.kind).toBe('patch');
    if (plan.kind !== 'patch') {
      return;
    }
    expect(plan.ops[0]).toEqual({ op: 'test', path: '/metadata/generation', value: 3 });
    const after = applyOps(vm, plan.ops);
    expect(after.spec).toEqual({
      bridge: 'br-data',
      vlan: 31,
      roles: ['workload'],
      workloadAccess: { enabled: true },
    });
    expect(after.metadata.annotations![TIMEOUT]).toBeUndefined();
  });

  it('undoes an object that was never confirmed by deleting it, if it is still the one read', () => {
    const data = lab().bridges.find(b => b.metadata.name === 'br-data')!;
    data.metadata.annotations = { [TIMEOUT]: '2m' };
    data.metadata.uid = 'u-1';
    expect(undoPlan(data)).toEqual({
      kind: 'delete',
      preconditions: { uid: 'u-1', resourceVersion: '901' },
    });
  });

  it('has nothing to undo once the timeout is gone', () => {
    const vm = lab().networks.find(n => n.metadata.name === 'workloads')!;
    delete vm.metadata.annotations![TIMEOUT];
    expect(undoPlan(vm)).toMatchObject({ kind: 'none' });
    const data = lab().bridges.find(b => b.metadata.name === 'br-data')!;
    expect(undoPlan(data)).toMatchObject({ kind: 'none' });
  });

  it('does nothing it cannot read', () => {
    const vm = lab().networks.find(n => n.metadata.name === 'workloads')!;
    vm.metadata.annotations!['network.k4all.magesgate.com/last-confirmed-spec'] = '{not json';
    expect(undoPlan(vm).kind).toBe('none');
  });
});

describe('the confirm timeout', () => {
  // time.ParseDuration's units, for the values the page writes.
  const UNIT_MS: Record<string, number> = { ms: 1, s: 1000, m: 60000, h: 3600000 };
  const goDurationMs = (text: string): number | null => {
    if (!/^(\d+(\.\d+)?(ms|s|m|h))+$/.test(text)) {
      return null;
    }
    let ms = 0;
    for (const [, n, , unit] of text.matchAll(/(\d+(\.\d+)?)(ms|s|m|h)/g)) {
      ms += Number(n) * UNIT_MS[unit];
    }
    return ms;
  };

  it('is only ever a Go duration the operator takes (30s to 30m)', () => {
    for (const t of CONFIRM_TIMEOUTS) {
      const ms = goDurationMs(t.value);
      expect(ms, t.value).not.toBeNull();
      expect(ms!).toBeGreaterThanOrEqual(30000);
      expect(ms!).toBeLessThanOrEqual(1800000);
    }
    expect(isConfirmTimeout(DEFAULT_CONFIRM_TIMEOUT)).toBe(true);
    expect(isConfirmTimeout('5min')).toBe(false);
    expect(goDurationMs('5min')).toBeNull();
  });
});
