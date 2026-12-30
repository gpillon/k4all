/*
 * The ClusterUpgrade writes as they reach the API server: path, query
 * (field manager, strict validation, dry run), content type and body.
 */

import { ApiProxy } from '@kinvolk/headlamp-plugin/lib';
import { vi } from 'vitest';
import { clusterConfigNfs } from '../model/fixtures';
import {
  addClusterUpgradeApproval,
  addNodeRolloutApproval,
  checkClusterUpgradeReadiness,
  patchClusterUpgrade,
  replaceClusterUpgradeApproval,
  replaceNodeRolloutApproval,
  requestNfsProbe,
  restoreRemediation,
  retryClusterUpgrade,
  retryNodeRollout,
  retryRemediation,
  setNodeRolloutPaused,
} from './k4allApi';

vi.mock('@kinvolk/headlamp-plugin/lib', () => ({ ApiProxy: { request: vi.fn(async () => ({})) } }));
vi.mock('./resources', () => ({
  apiPath: (resource: string, name: string) =>
    `/apis/k4all.magesgate.com/v1alpha1/${resource}/${encodeURIComponent(name)}`,
}));

const request = vi.mocked(ApiProxy.request);

describe('ClusterUpgrade writes', () => {
  beforeEach(() => request.mockClear());

  it('sends a JSON Patch to clusterupgrades/k4all with the plugin field manager', async () => {
    const ops = [
      { op: 'test' as const, path: '/metadata/generation', value: 1 },
      { op: 'add' as const, path: '/spec/targetRelease', value: 'v2.7.0' },
    ];
    await patchClusterUpgrade(ops, true);
    const [url, init] = request.mock.calls[0] as [string, RequestInit];
    expect(url).toBe(
      '/apis/k4all.magesgate.com/v1alpha1/clusterupgrades/k4all?fieldManager=k4all-headlamp&fieldValidation=Strict&dryRun=All'
    );
    expect(init.method).toBe('PATCH');
    expect((init.headers as Record<string, string>)['Content-Type']).toBe(
      'application/json-patch+json'
    );
    expect(JSON.parse(init.body as string)).toEqual(ops);
  });

  it('asks for a retry with a merge patch on the retry annotation only', async () => {
    await retryClusterUpgrade(new Date('2026-11-17T12:00:00Z'));
    const [url, init] = request.mock.calls[0] as [string, RequestInit];
    expect(url).toMatch(
      /clusterupgrades\/k4all\?fieldManager=k4all-headlamp&fieldValidation=Strict$/
    );
    expect((init.headers as Record<string, string>)['Content-Type']).toBe(
      'application/merge-patch+json'
    );
    expect(JSON.parse(init.body as string)).toEqual({
      metadata: { annotations: { 'k4all.magesgate.com/retry': '2026-11-17T12:00:00.000Z' } },
    });
  });
});

describe('node-settings rollout pause', () => {
  beforeEach(() => request.mockReset());

  it('is tried again with the retry annotation on the ClusterConfig only', async () => {
    await retryNodeRollout('k4all-cluster-config');
    const [url, init] = request.mock.calls[0] as [string, RequestInit];
    expect(url).toMatch(/clusterconfigs\/k4all-cluster-config\?/);
    expect(init.method).toBe('PATCH');
    expect(JSON.parse(init.body as string)).toEqual({
      metadata: { annotations: { 'k4all.magesgate.com/retry': 'now' } },
    });
  });

  const cc = (generation: number, nodes?: unknown) => ({
    metadata: { name: 'k4all-cluster-config', generation },
    spec: { nodes },
  });

  it('patches spec.nodes.rollout.paused on the latest ClusterConfig, guarded by its generation', async () => {
    request.mockResolvedValueOnce(cc(4, { iommu: true })).mockResolvedValueOnce(cc(5));
    await setNodeRolloutPaused('k4all-cluster-config', true);
    expect(request.mock.calls[0][0]).toBe(
      '/apis/k4all.magesgate.com/v1alpha1/clusterconfigs/k4all-cluster-config'
    );
    const [url, init] = request.mock.calls[1] as [string, RequestInit];
    expect(url).toMatch(/clusterconfigs\/k4all-cluster-config\?fieldManager=k4all-headlamp/);
    expect(JSON.parse(init.body as string)).toEqual([
      { op: 'test', path: '/metadata/generation', value: 4 },
      { op: 'add', path: '/spec/nodes/rollout', value: { paused: true } },
    ]);
  });

  it('retries once on the newer object after a conflict, then gives up', async () => {
    const conflict = Object.assign(new Error('testing value /metadata/generation failed'), {
      status: 422,
    });
    request
      .mockResolvedValueOnce(cc(4, { rollout: { paused: true } }))
      .mockRejectedValueOnce(conflict)
      .mockResolvedValueOnce(cc(6, { iommu: true, rollout: { paused: true } }))
      .mockResolvedValueOnce(cc(7));
    await setNodeRolloutPaused('k4all-cluster-config', false);
    expect(JSON.parse((request.mock.calls[3][1] as RequestInit).body as string)).toEqual([
      { op: 'test', path: '/metadata/generation', value: 6 },
      { op: 'remove', path: '/spec/nodes/rollout' },
    ]);
    request
      .mockResolvedValueOnce(cc(4, {}))
      .mockRejectedValueOnce(conflict)
      .mockResolvedValueOnce(cc(5, {}))
      .mockRejectedValueOnce(conflict);
    await expect(setNodeRolloutPaused('k4all-cluster-config', true)).rejects.toBe(conflict);
  });

  it('sends nothing when the rollout is already in that state', async () => {
    request.mockResolvedValueOnce(cc(4, { rollout: { paused: true } }));
    await setNodeRolloutPaused('k4all-cluster-config', true);
    expect(request).toHaveBeenCalledTimes(1);
  });
});

describe('upgrade readiness writes (operator v0.7.0)', () => {
  beforeEach(() => request.mockReset());

  const body = (i: number) => JSON.parse((request.mock.calls[i][1] as RequestInit).body as string);
  const contentType = (i: number) =>
    ((request.mock.calls[i][1] as RequestInit).headers as Record<string, string>)['Content-Type'];

  it('asks for a new check with a merge patch on the check-readiness annotation only', async () => {
    request.mockResolvedValueOnce({});
    await checkClusterUpgradeReadiness(new Date('2026-11-17T12:00:00Z'));
    expect(request.mock.calls[0][0]).toMatch(
      /clusterupgrades\/k4all\?fieldManager=k4all-headlamp&fieldValidation=Strict$/
    );
    expect(contentType(0)).toBe('application/merge-patch+json');
    expect(body(0)).toEqual({
      metadata: {
        annotations: { 'k4all.magesgate.com/check-readiness': '2026-11-17T12:00:00.000Z' },
      },
    });
  });

  it('puts one record back with the restore annotation set to its id', async () => {
    request.mockResolvedValueOnce({});
    await restoreRemediation('rm-4c1f9a');
    expect(contentType(0)).toBe('application/merge-patch+json');
    expect(body(0)).toEqual({
      metadata: { annotations: { 'k4all.magesgate.com/restore': 'rm-4c1f9a' } },
    });
  });

  const approval = {
    remediation: 'cnpg-disable-pdb',
    target: { group: 'postgresql.cnpg.io', kind: 'Cluster', namespace: 'db', name: 'app-pg' },
    decision: 'Apply',
    release: 'v2.6.0',
  };

  it('adds one approval: an append on the latest ClusterUpgrade', async () => {
    request
      .mockResolvedValueOnce({
        metadata: { name: 'k4all', generation: 3 },
        spec: { targetRelease: 'v2.6.0', approvals: [{ ...approval, remediation: 'x' }] },
      })
      .mockResolvedValueOnce({});
    await addClusterUpgradeApproval(approval);
    expect(request.mock.calls[0][0]).toBe(
      '/apis/k4all.magesgate.com/v1alpha1/clusterupgrades/k4all'
    );
    expect(contentType(1)).toBe('application/json-patch+json');
    expect(request.mock.calls[1][0]).toMatch(/fieldManager=k4all-headlamp&fieldValidation=Strict$/);
    expect(body(1)).toEqual([{ op: 'add', path: '/spec/approvals/-', value: approval }]);
  });

  it('creates the list under a generation test, and rebuilds once on a conflict', async () => {
    const conflict = Object.assign(new Error('testing value /metadata/generation failed'), {
      status: 422,
    });
    request
      .mockResolvedValueOnce({
        metadata: { name: 'k4all', generation: 3 },
        spec: { targetRelease: 'v2.6.0' },
      })
      .mockRejectedValueOnce(conflict)
      .mockResolvedValueOnce({
        metadata: { name: 'k4all', generation: 4 },
        spec: { targetRelease: 'v2.6.0', approvals: [] },
      })
      .mockResolvedValueOnce({});
    await addClusterUpgradeApproval(approval);
    expect(body(1)).toEqual([
      { op: 'test', path: '/metadata/generation', value: 3 },
      { op: 'add', path: '/spec/approvals', value: [approval] },
    ]);
    expect(body(3)).toEqual([{ op: 'add', path: '/spec/approvals/-', value: approval }]);
  });

  it("adds a rollout approval to the ClusterConfig's spec.nodes.rollout.approvals", async () => {
    const a = { ...approval, release: undefined, settingsHash: '0123456789abcdef' };
    request
      .mockResolvedValueOnce({
        metadata: { name: 'k4all-cluster-config', generation: 9 },
        spec: { nodes: { iommu: true, rollout: { paused: true } } },
      })
      .mockResolvedValueOnce({});
    await addNodeRolloutApproval('k4all-cluster-config', a);
    expect(request.mock.calls[1][0]).toMatch(/clusterconfigs\/k4all-cluster-config\?fieldManager=/);
    expect(body(1)).toEqual([
      { op: 'test', path: '/metadata/generation', value: 9 },
      { op: 'add', path: '/spec/nodes/rollout/approvals', value: [a] },
    ]);
  });

  const failed = {
    remediation: 'pdb-scale-up',
    target: { group: 'apps', kind: 'Deployment', namespace: 'shop', name: 'web' },
  };
  const scaleUp = { ...failed, decision: 'Apply', release: 'v2.6.0' };
  const relax = {
    remediation: 'pdb-relax-for-node',
    target: { group: 'policy', kind: 'PodDisruptionBudget', namespace: 'shop', name: 'web' },
    decision: 'Apply',
    release: 'v2.6.0',
  };

  it("another fix instead of a failed one: the failed fix's approval goes, on the latest object", async () => {
    const conflict = Object.assign(new Error('testing value /metadata/generation failed'), {
      status: 422,
    });
    request
      .mockResolvedValueOnce({
        metadata: { name: 'k4all', generation: 3 },
        spec: { targetRelease: 'v2.6.0', approvals: [scaleUp] },
      })
      .mockRejectedValueOnce(conflict)
      // someone added an approval meanwhile: the index moved
      .mockResolvedValueOnce({
        metadata: { name: 'k4all', generation: 4 },
        spec: { targetRelease: 'v2.6.0', approvals: [{ ...scaleUp, node: 'w-1' }, scaleUp] },
      })
      .mockResolvedValueOnce({});
    await replaceClusterUpgradeApproval(failed, 'cp-2', relax);
    expect(contentType(1)).toBe('application/json-patch+json');
    expect(body(1)).toEqual([
      { op: 'test', path: '/metadata/generation', value: 3 },
      { op: 'remove', path: '/spec/approvals/0' },
      { op: 'add', path: '/spec/approvals/-', value: relax },
    ]);
    expect(body(3)).toEqual([
      { op: 'test', path: '/metadata/generation', value: 4 },
      { op: 'remove', path: '/spec/approvals/1' },
      { op: 'add', path: '/spec/approvals/-', value: relax },
    ]);
  });

  it('another fix instead of a failed one on the rollout: spec.nodes.rollout.approvals', async () => {
    const hash = '0123456789abcdef';
    const old = { ...failed, settingsHash: hash };
    const next = { ...relax, release: undefined, settingsHash: hash };
    request
      .mockResolvedValueOnce({
        metadata: { name: 'k4all-cluster-config', generation: 9 },
        spec: { nodes: { rollout: { approvals: [old] } } },
      })
      .mockResolvedValueOnce({});
    await replaceNodeRolloutApproval('k4all-cluster-config', failed, 'cp-2', next);
    expect(request.mock.calls[1][0]).toMatch(/clusterconfigs\/k4all-cluster-config\?fieldManager=/);
    expect(body(1)).toEqual([
      { op: 'test', path: '/metadata/generation', value: 9 },
      { op: 'remove', path: '/spec/nodes/rollout/approvals/0' },
      { op: 'add', path: '/spec/nodes/rollout/approvals/-', value: next },
    ]);
  });
});

describe('Probe now (the nfs-probe annotation, operator v0.7.0)', () => {
  beforeEach(() => request.mockReset());

  it('adds the entry to the annotation with a merge patch, as k4all-headlamp', async () => {
    const cc = clusterConfigNfs();
    cc.metadata.annotations = { 'k4all.magesgate.com/nfs-probe': 'nas-names' };
    request.mockImplementation(async () => cc);
    await requestNfsProbe('k4all-cluster-config', 'nas');
    expect(request.mock.calls[0][0]).toBe(
      '/apis/k4all.magesgate.com/v1alpha1/clusterconfigs/k4all-cluster-config'
    );
    const [url, init] = request.mock.calls[1] as [string, RequestInit];
    expect(url).toBe(
      '/apis/k4all.magesgate.com/v1alpha1/clusterconfigs/k4all-cluster-config?fieldManager=k4all-headlamp&fieldValidation=Strict'
    );
    expect(init.method).toBe('PATCH');
    expect((init.headers as Record<string, string>)['Content-Type']).toBe(
      'application/merge-patch+json'
    );
    // the resourceVersion read guards the names another user asked for meanwhile
    expect(JSON.parse(init.body as string)).toEqual({
      metadata: {
        resourceVersion: '4711',
        annotations: { 'k4all.magesgate.com/nfs-probe': 'nas-names,nas' },
      },
    });
  });

  it('reads again and sends again on a conflict, at most three times', async () => {
    const cc = clusterConfigNfs();
    let patches = 0;
    request.mockImplementation(async (_url: string, init?: RequestInit) => {
      if (init?.method === 'PATCH') {
        patches++;
        if (patches < 3) {
          throw Object.assign(new Error('Conflict - the object has been modified'), {
            status: 409,
          });
        }
      }
      return cc;
    });
    await requestNfsProbe('k4all-cluster-config', 'nas');
    expect(patches).toBe(3);
    patches = -10;
    await expect(requestNfsProbe('k4all-cluster-config', 'nas')).rejects.toThrow(/Conflict/);
  });
});

// Operator v0.7.1: Retry on one failed fix (gpillon/k4all-operator#100).
describe('the retry of one remediation record', () => {
  beforeEach(() => request.mockReset());

  const KEY = 'k4all.magesgate.com/retry-remediation';
  const cu = (resourceVersion: string, value?: string) => ({
    metadata: {
      name: 'k4all',
      resourceVersion,
      annotations: value === undefined ? { other: 'kept' } : { other: 'kept', [KEY]: value },
    },
  });
  const init = (i: number) => request.mock.calls[i][1] as RequestInit;

  it('sets the record id with a merge patch on that annotation, on the object it read', async () => {
    request.mockResolvedValueOnce(cu('41')).mockResolvedValueOnce({});
    await retryRemediation('rm-5be03c');
    expect(request.mock.calls[0][0]).toBe(
      '/apis/k4all.magesgate.com/v1alpha1/clusterupgrades/k4all'
    );
    expect(request.mock.calls[0][1]).toBeUndefined(); // a GET
    expect(request.mock.calls[1][0]).toMatch(
      /clusterupgrades\/k4all\?fieldManager=k4all-headlamp&fieldValidation=Strict$/
    );
    expect(init(1).method).toBe('PATCH');
    expect((init(1).headers as Record<string, string>)['Content-Type']).toBe(
      'application/merge-patch+json'
    );
    // the resourceVersion: a reconcile that removed the annotation in between is not undone
    expect(JSON.parse(init(1).body as string)).toEqual({
      metadata: { resourceVersion: '41', annotations: { [KEY]: 'rm-5be03c' } },
    });
  });

  it("keeps the ids of another card's retry the operator has not read yet", async () => {
    request.mockResolvedValueOnce(cu('41', 'rm-4c1f9a')).mockResolvedValueOnce({});
    await retryRemediation('rm-5be03c');
    expect(JSON.parse(init(1).body as string).metadata.annotations).toEqual({
      [KEY]: 'rm-4c1f9a,rm-5be03c',
    });
  });

  it('sends nothing when the annotation names the record already', async () => {
    request.mockResolvedValueOnce(cu('41', 'rm-4c1f9a, rm-5be03c'));
    await retryRemediation('rm-5be03c');
    expect(request).toHaveBeenCalledTimes(1);
  });

  it('reads the object again after a conflict, at most three times', async () => {
    const conflict = Object.assign(new Error('the object has been modified'), { status: 409 });
    request
      .mockResolvedValueOnce(cu('41', 'rm-4c1f9a'))
      .mockRejectedValueOnce(conflict)
      .mockResolvedValueOnce(cu('42'))
      .mockResolvedValueOnce({});
    await retryRemediation('rm-5be03c');
    // the operator read and removed rm-4c1f9a meanwhile: it is not set again
    expect(JSON.parse(init(3).body as string)).toEqual({
      metadata: { resourceVersion: '42', annotations: { [KEY]: 'rm-5be03c' } },
    });
    request
      .mockReset()
      .mockResolvedValueOnce(cu('41'))
      .mockRejectedValueOnce(conflict)
      .mockResolvedValueOnce(cu('42'))
      .mockRejectedValueOnce(conflict)
      .mockResolvedValueOnce(cu('43'))
      .mockRejectedValueOnce(conflict);
    await expect(retryRemediation('rm-5be03c')).rejects.toBe(conflict);
    expect(request).toHaveBeenCalledTimes(6);
  });
});
