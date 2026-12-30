/* Who gets "Try again" on the Node settings page, and what it sends. */

import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { clusterConfigV270, remediationFailedFinding } from '../model/fixtures';
import { NodeSettingsPage } from './nodes/NodeSettingsPage';

const live = vi.hoisted(() => ({ data: null as unknown, patch: true }));
const api = vi.hoisted(() => ({ retryNodeRollout: vi.fn(async () => ({})) }));

vi.mock('@iconify/react', () => ({ Icon: () => null }));
vi.mock('@kinvolk/headlamp-plugin/lib', () => ({
  Utils: { getCluster: () => 'main' },
  Router: { createRouteURL: (name: string) => `/c/main/${name}` },
}));
vi.mock('react-router-dom', () => ({ useHistory: () => ({ push: vi.fn() }), Prompt: () => null }));
vi.mock('notistack', () => ({ useSnackbar: () => ({ enqueueSnackbar: vi.fn() }) }));
vi.mock('../api/k4allApi', () => api);
vi.mock('../api/clusterObjects', () => ({
  useKubeletPrior: () => null,
  useKubeVirt: () => ({ cr: null }),
  useOperatorNode: () => null,
}));
vi.mock('../api/hooks', () => ({
  useK4allData: () => live.data,
  useNow: () => 0,
  usePermissions: () => ({
    checking: false,
    patchClusterConfig: live.patch,
    patchReleaseManifest: live.patch,
  }),
}));

function open(operator: string, annotations?: Record<string, string>) {
  const cc = clusterConfigV270();
  cc.metadata.annotations = annotations;
  cc.status!.nodes = {
    settingsHash: 'h',
    rollout: { phase: 'Blocked', currentNode: 'w-1' },
    perNode: [{ name: 'w-1', phase: 'Pending', blockers: [remediationFailedFinding()] }],
  };
  live.data = {
    cc,
    rm: {
      metadata: { name: 'k4all' },
      spec: { components: { 'k4all-operator': { version: operator } } },
    },
    extraClusterConfigs: [],
    nodes: [],
    nodeConfigs: [],
    loading: false,
    crdsMissing: false,
    error: null,
  };
  render(<NodeSettingsPage />);
  return screen.queryByRole('button', { name: 'Try again' }) as HTMLButtonElement | null;
}

describe('Try again on the Node settings page', () => {
  beforeEach(() => {
    cleanup();
    live.patch = true;
    api.retryNodeRollout.mockClear();
  });

  it('asks the operator, after the question', async () => {
    fireEvent.click(open('v0.9.0')!);
    expect(api.retryNodeRollout).not.toHaveBeenCalled();
    const [, confirm] = screen.getAllByRole('button', { name: 'Try again', hidden: true });
    await act(async () => void fireEvent.click(confirm));
    expect(api.retryNodeRollout).toHaveBeenCalledWith(clusterConfigV270().metadata.name);
  });

  it('is disabled while the annotation is there', () => {
    expect(open('v0.9.0', { 'k4all.magesgate.com/retry': 'now' })!.disabled).toBe(true);
  });

  it('is not there with an older operator, or without the right to patch', () => {
    expect(open('v0.8.5')).toBeNull();
    cleanup();
    live.patch = false;
    expect(open('v0.9.0')).toBeNull();
  });
});
