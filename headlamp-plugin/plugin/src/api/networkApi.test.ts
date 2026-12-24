/*
 * The Network page's writes as they reach the API server: a spec change is
 * built on the object read right before it is sent (annotations written
 * since are kept), Undo decides restore or delete on a fresh read and
 * deletes only that object, Keep sets one annotation.
 */

import { ApiProxy } from '@kinvolk/headlamp-plugin/lib';
import { renderHook } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { networkLab } from '../model/fixtures';
import { CONFIRM_TIMEOUT_ANNOTATION, LAST_CONFIRMED_SPEC_ANNOTATION } from '../model/networkTypes';
import { applyOps, JsonPatchOp } from '../model/patch';
import { usePolled } from './clusterObjects';
import { useK4allDiscovery } from './discovery';
import {
  confirmNetworkChange,
  NETWORK_PATHS,
  readBridgeUse,
  sendNetworkChange,
  undoNetworkChange,
  useWaitingNetworkLists,
} from './networkApi';

vi.mock('@kinvolk/headlamp-plugin/lib', () => ({ ApiProxy: { request: vi.fn() } }));
vi.mock('./clusterObjects', () => ({
  usePolled: vi.fn(),
  listItems: async (path: string) =>
    ((await vi.mocked(ApiProxy.request)(path)) as { items?: unknown[] }).items ?? [],
}));
vi.mock('./discovery', () => ({ useK4allDiscovery: vi.fn() }));

const request = vi.mocked(ApiProxy.request);
const conflict = () =>
  Object.assign(new Error('testing value /metadata/resourceVersion failed'), { status: 422 });

/** A fake API server holding one object: GET returns it, PATCH applies the ops to it. */
function serve(obj: object, opts: { beforePatch?: () => void } = {}) {
  let stored = JSON.parse(JSON.stringify(obj));
  const calls: { method: string; url: string; body?: unknown }[] = [];
  request.mockImplementation((async (url: string, init?: RequestInit) => {
    const method = init?.method ?? 'GET';
    const body = init?.body ? JSON.parse(init.body as string) : undefined;
    calls.push({ method, url, body });
    if (method === 'GET') {
      return JSON.parse(JSON.stringify(stored));
    }
    if (method === 'PATCH') {
      opts.beforePatch?.();
      const dryRun = url.includes('dryRun=All');
      const next = applyOps(stored, body as JsonPatchOp[]);
      if (!dryRun) {
        stored = next;
      }
      return next;
    }
    if (method === 'DELETE') {
      return {};
    }
    throw new Error(`unexpected ${method}`);
  }) as never);
  return {
    calls,
    stored: () => stored,
    /** Someone else writes meanwhile: a new resourceVersion. */
    touch: (annotations: Record<string, string>) => {
      stored = {
        ...stored,
        metadata: {
          ...stored.metadata,
          resourceVersion: String(Number(stored.metadata.resourceVersion) + 1),
          annotations: { ...(stored.metadata.annotations ?? {}), ...annotations },
        },
      };
    },
  };
}

// in braces: vitest calls what a hook returns as its cleanup, and this returns the mock
beforeEach(() => {
  request.mockReset();
});

describe('sendNetworkChange', () => {
  it('keeps an annotation the operator wrote after the dialog opened', async () => {
    const base = networkLab().bridges.find(b => b.metadata.name === 'br-data')!;
    const server = serve(base);
    // The operator records the confirmed spec after the user opened the dialog.
    server.touch({ [LAST_CONFIRMED_SPEC_ANNOTATION]: '{"mtu":9000}' });
    await sendNetworkChange(
      'networkbridges',
      'br-data',
      base,
      { ...base.spec, mtu: 1500 },
      '2m',
      false
    );
    expect(server.calls.map(c => c.method)).toEqual(['GET', 'PATCH']);
    expect(server.stored().metadata.annotations).toEqual({
      [LAST_CONFIRMED_SPEC_ANNOTATION]: '{"mtu":9000}',
      [CONFIRM_TIMEOUT_ANNOTATION]: '2m',
    });
    expect(server.stored().spec.mtu).toBe(1500);
  });

  it('reads again and resends when the object changed between the read and the write', async () => {
    const base = networkLab().bridges.find(b => b.metadata.name === 'br-data')!;
    let raced = false;
    const server = serve(base, {
      beforePatch: () => {
        if (!raced) {
          raced = true;
          server.touch({ other: 'x' });
          throw conflict();
        }
      },
    });
    await sendNetworkChange(
      'networkbridges',
      'br-data',
      base,
      { ...base.spec, mtu: 1500 },
      '2m',
      false
    );
    expect(server.calls.map(c => c.method)).toEqual(['GET', 'PATCH', 'GET', 'PATCH']);
    expect(server.stored().metadata.annotations).toEqual({
      other: 'x',
      [CONFIRM_TIMEOUT_ANNOTATION]: '2m',
    });
  });

  it('sends nothing when the spec does not change', async () => {
    const base = networkLab().bridges.find(b => b.metadata.name === 'br-data')!;
    serve(base);
    expect(await sendNetworkChange('networkbridges', 'br-data', base, base.spec, '2m', true)).toBe(
      null
    );
    expect(request).not.toHaveBeenCalled();
  });
});

describe('readBridgeUse', () => {
  const answer = (lists: Record<string, unknown[] | number>) =>
    request.mockImplementation((async (url: string) => {
      const found = lists[url.split('/').pop()!] ?? 404;
      if (typeof found === 'number') {
        throw Object.assign(new Error('no'), { status: found });
      }
      return { items: found };
    }) as never);
  const nad = {
    metadata: { namespace: 'vms', name: 'lan' },
    spec: { config: '{"type":"ovs","bridge":"ovs-bridge"}' },
  };
  const pod = {
    metadata: {
      namespace: 'vms',
      name: 'web',
      annotations: { 'k8s.v1.cni.cncf.io/networks': 'lan' },
    },
  };

  it('reads the pods and the VMs when something can be attached, and takes a 404 as none', async () => {
    answer({ clusternetworks: [], 'network-attachment-definitions': [nad], pods: [pod] });
    expect(await readBridgeUse('ovs-bridge')).toEqual({
      networks: [],
      attachments: ['vms/lan'],
      machines: [],
      pods: ['vms/web'],
      unread: [],
    });
  });

  it('without an attachment finds the pod that asks for the bridge, and reads no VMs', async () => {
    const left = {
      metadata: { namespace: 'vms', name: 'virt-launcher-db' },
      spec: {
        containers: [{ resources: { requests: { 'ovs-cni.network.kubevirt.io/br-data': '1' } } }],
      },
    };
    const lists = { clusternetworks: [], 'network-attachment-definitions': [nad] };
    answer({ ...lists, pods: [pod, left] });
    expect((await readBridgeUse('br-data')).pods).toEqual(['vms/virt-launcher-db']);
    expect(request.mock.calls.some(c => /virtualmachines/.test(String(c[0])))).toBe(false);
    // a user who may not list pods is told, and can still delete a bridge with no attachment
    answer({ ...lists, pods: 403 });
    expect(await readBridgeUse('br-data')).toMatchObject({ unread: [], podsUnseen: true });
    // any other error is not an empty list
    answer({ ...lists, pods: 500 });
    expect((await readBridgeUse('br-data')).unread).toEqual(['pods']);
  });

  it('takes "no such kind" as none only when its CRD is not there', async () => {
    const lists = { clusternetworks: [], pods: [] };
    answer(lists);
    expect((await readBridgeUse('br-data')).unread).toEqual([]);
    for (const crd of [[], 403]) {
      answer({ ...lists, 'network-attachment-definitions.k8s.cni.cncf.io': crd });
      expect((await readBridgeUse('br-data')).unread).toEqual(['NetworkAttachmentDefinitions']);
    }
  });

  it('names what the user may not read', async () => {
    answer({ clusternetworks: [], 'network-attachment-definitions': [nad], pods: 403 });
    expect((await readBridgeUse('ovs-bridge')).unread).toEqual(['pods']);
  });
});

describe('undoNetworkChange', () => {
  it('deletes a never-confirmed object only if it is still the one read', async () => {
    const obj = networkLab().bridges.find(b => b.metadata.name === 'br-data')!;
    obj.metadata.uid = 'uid-1';
    obj.metadata.annotations = { [CONFIRM_TIMEOUT_ANNOTATION]: '2m' };
    const server = serve(obj);
    expect(await undoNetworkChange('networkbridges', 'br-data')).toBe('deleted');
    const del = server.calls.find(c => c.method === 'DELETE')!;
    expect(del.body).toEqual({
      apiVersion: 'v1',
      kind: 'DeleteOptions',
      preconditions: { uid: 'uid-1', resourceVersion: '901' },
    });
  });

  it('restores, not deletes, once the operator recorded a confirmed spec', async () => {
    const obj = networkLab().networks.find(n => n.metadata.name === 'workloads')!;
    const server = serve(obj);
    expect(await undoNetworkChange('clusternetworks', 'workloads')).toBe('restored');
    expect(server.calls.some(c => c.method === 'DELETE')).toBe(false);
    expect(server.stored().spec.vlan).toBe(31);
    expect(server.stored().metadata.annotations[CONFIRM_TIMEOUT_ANNOTATION]).toBeUndefined();
  });

  it('does nothing when the change was kept or undone meanwhile', async () => {
    const obj = networkLab().bridges.find(b => b.metadata.name === 'br-data')!;
    const server = serve(obj);
    expect(await undoNetworkChange('networkbridges', 'br-data')).toBe('nothing');
    expect(server.calls.map(c => c.method)).toEqual(['GET']);
  });
});

describe('confirmNetworkChange', () => {
  it('sets the confirmed generation, and only that annotation', async () => {
    request.mockResolvedValue({});
    await confirmNetworkChange('clusternetworks', 'workloads', 3);
    const [url, init] = request.mock.calls[0] as [string, RequestInit];
    expect(url).toMatch(/clusternetworks\/workloads\?fieldManager=k4all-headlamp/);
    expect((init.headers as Record<string, string>)['Content-Type']).toBe(
      'application/merge-patch+json'
    );
    expect(JSON.parse(init.body as string)).toEqual({
      metadata: { annotations: { 'network.k4all.magesgate.com/confirmed-generation': '3' } },
    });
  });
});

describe('useWaitingNetworkLists', () => {
  it('asks for the bridges and networks only when the operator serves them', () => {
    const polled = vi.mocked(usePolled);
    polled.mockReturnValue({ value: [], missing: false, error: null });
    const asked = (discovery: ReturnType<typeof useK4allDiscovery>) => {
      polled.mockClear();
      vi.mocked(useK4allDiscovery).mockReturnValue(discovery);
      renderHook(() => useWaitingNetworkLists());
      return polled.mock.calls.map(c => c[0]);
    };
    expect(asked({ present: null, resources: null })).toEqual([null, null]);
    expect(asked({ present: false, resources: null })).toEqual([null, null]);
    // An operator before the Network page: no request, no 404 every ten seconds.
    expect(asked({ present: true, resources: new Set(['clusterconfigs']) })).toEqual([null, null]);
    expect(
      asked({ present: true, resources: new Set(['networkbridges', 'clusternetworks']) })
    ).toEqual([`${NETWORK_PATHS.networkbridges}#0`, `${NETWORK_PATHS.clusternetworks}#0`]);
    // Discovery failed (not a 404): asked, and the lists say what is wrong.
    expect(asked({ present: true, resources: null })).toHaveLength(2);
    expect(asked({ present: true, resources: null }).every(k => k !== null)).toBe(true);
  });
});
