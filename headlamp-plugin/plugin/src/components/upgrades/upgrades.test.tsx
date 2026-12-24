/*
 * Rendering tests of the Upgrades page parts: the release list, the review
 * dialog (path, order, drain, downtime, acknowledgement, drain options), the
 * progress panel (guidance, pause, stop, retry), the states without
 * ClusterUpgrade, and the Overview card.
 */

import { fireEvent, render, screen, within } from '@testing-library/react';
import React from 'react';
import { MemoryRouter } from 'react-router-dom';
import { vi } from 'vitest';
import { K4allData } from '../../api/hooks';
import {
  cephNotHealthyFinding,
  clusterConfigNginx,
  clusterUpgrade,
  clusterUpgradeAtClusterStep,
  clusterUpgradeInProgress,
  clusterUpgradeOnClusterPatch,
  clusterUpgradeStopping,
  clusterUpgradeToClusterPatch,
  cnpgFinding,
  node,
  releaseManifest,
  releaseManifestNginx,
  releaseManifestV272,
} from '../../model/fixtures';
import { ClusterUpgradeObject, NodeLike } from '../../model/types';
import {
  describeUpgradeChanges,
  desiredSpec,
  intentOps,
  releasePlan,
  upgradeView,
} from '../../model/upgrades';
import { ReleaseList } from './ReleaseList';
import { UpgradeNodesTable, UpgradeProgressPanel } from './UpgradeProgress';
import { UpgradeReviewDialog } from './UpgradeReviewDialog';
import { UpgradeSummary } from './UpgradesCard';
import { ClusterUpgradeUnavailable, UpgradesContent } from './UpgradesPage';
import { ReviewIntent, UpgradeFlow } from './useUpgradeFlow';

vi.mock('@iconify/react', () => ({ Icon: () => null }));
vi.mock('@kinvolk/headlamp-plugin/lib/CommonComponents', () => ({
  Link: (props: { children: React.ReactNode }) => <a href="#node">{props.children}</a>,
}));
vi.mock('@kinvolk/headlamp-plugin/lib', () => ({
  Router: { createRouteURL: (name: string) => `/c/main/${name}` },
  Utils: { timeAgo: () => '5m' },
}));
vi.mock('../../api/clusterObjects', () => ({
  useHeadlampNode: () => ({ node: undefined, denied: false }),
}));
// The data hooks and API need Headlamp's runtime; these tests pass data in directly.
vi.mock('../../api/hooks', () => ({
  useCanPatchClusterUpgrade: vi.fn(),
  useClusterUpgrade: vi.fn(),
  useClusterUpgradeServed: vi.fn(),
  useK4allData: vi.fn(),
  useNow: vi.fn(),
}));
vi.mock('../../api/k4allApi', () => ({}));
vi.mock('../../api/live', () => ({
  useLiveStatus: () => ({
    updatedAt: null,
    down: false,
    downSince: null,
    intervalMs: 60000,
    refresh: () => undefined,
  }),
}));

function nodes(): NodeLike[] {
  const v240 = (n: NodeLike) => {
    n.status!.nodeInfo = {
      kubeletVersion: 'v1.35.10',
      osImage: 'Fedora Linux 43 (k4all)',
      containerRuntimeVersion: 'cri-o://1.35.2',
    };
    return n;
  };
  return [
    v240(node('cp-1', { annotations: { 'k4all.magesgate.com/node-type': 'bootstrap' } })),
    v240(node('cp-2', { annotations: { 'k4all.magesgate.com/node-type': 'control' } })),
    v240(node('w-1', { labels: {}, annotations: { 'k4all.magesgate.com/node-type': 'worker' } })),
  ];
}

function flowStub(phase: UpgradeFlow['phase']): UpgradeFlow {
  return {
    phase,
    review: vi.fn(),
    apply: vi.fn(),
    close: vi.fn(),
    act: vi.fn(async () => true),
    retry: vi.fn(async () => true),
    retryRemediation: vi.fn(async () => true),
    checkReadiness: vi.fn(async () => true),
    checking: false,
    approve: vi.fn(async () => true),
    approveInstead: vi.fn(async () => true),
    restore: vi.fn(async () => true),
    busy: null,
  };
}

function reviewPhase(cu: ClusterUpgradeObject, intent: ReviewIntent): UpgradeFlow['phase'] {
  const desired = desiredSpec(cu, intent);
  return {
    kind: 'review',
    data: {
      intent,
      base: cu,
      desired,
      ops: intentOps(cu, intent),
      result: { ...cu, spec: desired },
      items: describeUpgradeChanges(
        cu.spec ?? {},
        desired,
        intent.kind === 'start' ? releasePlan(cu, intent.target) : undefined
      ),
    },
  };
}

describe('ReleaseList', () => {
  it('lists the targets newest first with kind, versions, hops and notes', () => {
    const cu = clusterUpgrade();
    const onChoose = vi.fn();
    render(<ReleaseList cu={cu} view={upgradeView(cu)} canPatch onChoose={onChoose} />);
    const buttons = screen.getAllByRole('button', { name: /^Upgrade to v/ });
    expect(buttons.map(b => b.textContent)).toEqual([
      'Upgrade to v2.7.0',
      'Upgrade to v2.6.0',
      'Upgrade to v2.5.0',
      'Upgrade to v2.4.1',
    ]);
    expect(screen.getByText('latest')).toBeTruthy();
    // v2.6.0 moves Kubernetes to 1.36; v2.7.0, after it, stays there
    expect(screen.getAllByText('Kubernetes 1.35.10 → 1.36.4')).toHaveLength(2);
    expect(screen.getByText(/4 hops: v2.4.1 → v2.5.0 → v2.6.0 → v2.7.0/)).toBeTruthy();
    expect(screen.getByText('Unattended join.')).toBeTruthy();
    fireEvent.click(buttons[0]);
    expect(onChoose).toHaveBeenCalledWith('v2.7.0');
  });

  it('marks the current target and disables the choice without permission', () => {
    const cu = clusterUpgradeInProgress();
    render(<ReleaseList cu={cu} view={upgradeView(cu)} canPatch={false} onChoose={vi.fn()} />);
    expect(screen.getByText('current target')).toBeTruthy();
    expect(screen.queryByRole('button', { name: 'Change target to v2.6.0' })).toBeNull();
    const other = screen.getByRole('button', {
      name: 'Change target to v2.7.0',
    }) as HTMLButtonElement;
    expect(other.disabled).toBe(true);
  });

  it('says when the cluster is up to date', () => {
    const cu = clusterUpgrade();
    cu.status!.availableReleases = [];
    render(<ReleaseList cu={cu} view={upgradeView(cu)} canPatch onChoose={vi.fn()} />);
    expect(screen.getByText('Nothing newer than v2.4.0')).toBeTruthy();
  });

  it('does not call an unreadable graph up to date', () => {
    const cu = clusterUpgrade();
    cu.status!.availableReleases = [];
    cu.status!.conditions = cu.status!.conditions!.map(c =>
      c.type === 'GraphAvailable' ? { ...c, status: 'False', message: 'HTTP 404' } : c
    );
    render(<ReleaseList cu={cu} view={upgradeView(cu)} canPatch onChoose={vi.fn()} />);
    expect(screen.getByText('Cannot read the upgrade graph')).toBeTruthy();
    expect(screen.getByText(/HTTP 404/)).toBeTruthy();
    expect(screen.queryByText(/Nothing newer/)).toBeNull();
  });

  it('offers to upgrade again, not to change a target, while an upgrade stops', () => {
    const cu = clusterUpgradeStopping();
    render(<ReleaseList cu={cu} view={upgradeView(cu)} canPatch onChoose={vi.fn()} />);
    expect(screen.getByRole('button', { name: 'Upgrade to v2.5.0' })).toBeTruthy();
    expect(screen.queryByRole('button', { name: /^Change target to/ })).toBeNull();
    expect(screen.queryByText('current target')).toBeNull();
  });

  it('disables a release the graph has no way to', () => {
    const cu = clusterUpgrade();
    cu.status!.availableReleases!.find(r => r.version === 'v2.7.0')!.path = [];
    render(<ReleaseList cu={cu} view={upgradeView(cu)} canPatch onChoose={vi.fn()} />);
    const button = screen.getByRole('button', { name: 'Upgrade to v2.7.0' }) as HTMLButtonElement;
    expect(button.disabled).toBe(true);
    expect(screen.getByText(/no way from v2.4.0 to v2.7.0/)).toBeTruthy();
  });
});

describe('UpgradeReviewDialog', () => {
  it('shows the path hop by hop, the node order, the drain and the reboots', () => {
    const cu = clusterUpgrade();
    const flow = flowStub(reviewPhase(cu, { kind: 'start', target: 'v2.7.0' }));
    render(<UpgradeReviewDialog flow={flow} nodes={nodes()} nodeConfigs={[]} />);
    expect(screen.getByRole('dialog', { name: 'Upgrade to v2.7.0' })).toBeTruthy();
    const hops = within(screen.getByRole('list', { name: 'Planned hops' })).getAllByRole(
      'listitem'
    );
    expect(hops.map(h => h.textContent)).toEqual([
      expect.stringContaining('v2.4.0 → v2.4.1'),
      expect.stringContaining('Fedora 43 → 45'),
      expect.stringContaining('Kubernetes 1.35.10 → 1.36.4'),
      expect.stringContaining('Unattended join.'),
    ]);
    expect(screen.getByText(/12 reboots/)).toBeTruthy();
    expect(screen.getByText(/at most 30 minutes/)).toBeTruthy();
    expect(screen.getByText(/two control-plane nodes/)).toBeTruthy();
    expect(screen.getByText(/run kubeadm upgrade/)).toBeTruthy();
  });

  it('needs an acknowledgement before it starts the upgrade', () => {
    const cu = clusterUpgrade();
    const flow = flowStub(reviewPhase(cu, { kind: 'start', target: 'v2.5.0' }));
    render(<UpgradeReviewDialog flow={flow} nodes={nodes()} nodeConfigs={[]} />);
    const start = screen.getByRole('button', { name: 'Start upgrade' }) as HTMLButtonElement;
    expect(start.disabled).toBe(true);
    fireEvent.click(screen.getByRole('checkbox', { name: /every node reboots/ }));
    expect(start.disabled).toBe(false);
    fireEvent.click(start);
    expect(flow.apply).toHaveBeenCalled();
  });

  it('checks the change again when the drain options are edited', () => {
    const cu = clusterUpgrade();
    const flow = flowStub(reviewPhase(cu, { kind: 'start', target: 'v2.5.0' }));
    render(<UpgradeReviewDialog flow={flow} nodes={nodes()} nodeConfigs={[]} />);
    fireEvent.change(screen.getByLabelText('Drain timeout in minutes'), {
      target: { value: '10' },
    });
    fireEvent.click(screen.getByRole('checkbox', { name: 'Continue when the drain times out' }));
    expect(screen.queryByRole('button', { name: 'Start upgrade' })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Check again with these options' }));
    expect(flow.review).toHaveBeenCalledWith({
      kind: 'start',
      target: 'v2.5.0',
      drain: { timeoutMinutes: 10, continueOnTimeout: true },
    });
  });

  it('only cordons a single node', () => {
    const cu = clusterUpgrade();
    cu.status!.nodes = [{ name: 'solo', role: 'bootstrap', phase: 'Done' }];
    const flow = flowStub(reviewPhase(cu, { kind: 'start', target: 'v2.5.0' }));
    render(<UpgradeReviewDialog flow={flow} nodes={[nodes()[0]]} nodeConfigs={[]} />);
    expect(screen.getByText(/cordoned before its hop, not drained/)).toBeTruthy();
    expect(screen.queryByLabelText('Drain timeout in minutes')).toBeNull();
    expect(
      screen.getByText(/Every workload, the Kubernetes API and this dashboard are down/)
    ).toBeTruthy();
  });

  it('keeps the target in the title when the dry run fails', () => {
    const flow = flowStub({
      kind: 'error',
      intent: { kind: 'start', target: '2.5.0' },
      error: { kind: 'forbidden', status: 403, message: 'Forbidden', hint: 'Not allowed.' },
      retry: vi.fn(),
    });
    render(<UpgradeReviewDialog flow={flow} nodes={nodes()} nodeConfigs={[]} />);
    expect(screen.getByRole('dialog', { name: 'Upgrade to v2.5.0' })).toBeTruthy();
    expect(screen.getByText('Not allowed.')).toBeTruthy();
  });

  it('warns when it replaces a target already set', () => {
    const cu = clusterUpgradeInProgress();
    const flow = flowStub(reviewPhase(cu, { kind: 'start', target: 'v2.7.0' }));
    render(<UpgradeReviewDialog flow={flow} nodes={nodes()} nodeConfigs={[]} />);
    expect(screen.getByText(/is already set/)).toBeTruthy();
  });
});

describe('UpgradeProgressPanel', () => {
  const now = Date.parse('2026-11-17T10:06:00Z');

  function renderPanel(cu: ClusterUpgradeObject, flow = flowStub({ kind: 'idle' })) {
    render(
      <UpgradeProgressPanel
        cu={cu}
        view={upgradeView(cu)}
        nodes={nodes()}
        flow={flow}
        canPatch
        now={now}
      />
    );
    return flow;
  }

  it('shows the hops, the nodes in order and the drain timer', () => {
    renderPanel(clusterUpgradeInProgress());
    const steps = within(screen.getByRole('list', { name: 'Upgrade path' })).getAllByRole(
      'listitem'
    );
    expect(steps.map(s => s.textContent)).toEqual([
      expect.stringContaining('v2.4.1'),
      expect.stringContaining('v2.5.0'),
      expect.stringContaining('v2.6.0'),
    ]);
    expect(screen.getByText('hop 2 of 3: v2.5.0')).toBeTruthy();
    const rows = within(screen.getByRole('table', { name: 'Upgrade nodes' })).getAllByRole('row');
    expect(rows.slice(1).map(r => within(r).getAllByRole('cell')[1].textContent)).toEqual([
      'cp-1',
      'cp-2',
      'w-1',
    ]);
    expect(screen.getByText(/6 min of 30 min, then the node fails/)).toBeTruthy();
  });

  it('pauses, and stops after a confirmation', () => {
    const flow = renderPanel(clusterUpgradeInProgress());
    fireEvent.click(screen.getByRole('button', { name: 'Pause' }));
    expect(flow.act).toHaveBeenCalledWith({ kind: 'pause' });
    fireEvent.click(screen.getByRole('button', { name: 'Stop' }));
    fireEvent.click(screen.getByRole('button', { name: 'Stop upgrade' }));
    expect(flow.act).toHaveBeenCalledWith({ kind: 'stop' });
  });

  it('guides through a HOLD with the node commands', () => {
    const cu = clusterUpgradeInProgress();
    cu.status!.phase = 'Failed';
    cu.status!.nodes![1] = {
      name: 'cp-2',
      role: 'control',
      phase: 'Failed',
      reason: 'HostHold',
      hostPhase: 'HOLD',
      message: 'kubeadm upgrade node failed',
    };
    renderPanel(cu);
    expect(screen.getByText('cp-2 is on hold')).toBeTruthy();
    expect(
      screen.getByText('sudo k4all-upgrade clear-hold && sudo k4all-upgrade resume')
    ).toBeTruthy();
    expect(screen.queryByRole('button', { name: 'Retry' })).toBeNull(); // a hold resumes by itself
  });

  it('offers Retry after a failed drain', () => {
    const cu = clusterUpgradeInProgress();
    cu.status!.phase = 'Failed';
    cu.status!.nodes![1] = {
      ...cu.status!.nodes![1],
      phase: 'Failed',
      reason: 'DrainTimeout',
      message: 'drain timed out after 30 minutes, 3 pods left',
    };
    const flow = renderPanel(cu);
    expect(screen.getByText('Draining cp-2 did not finish')).toBeTruthy();
    fireEvent.click(screen.getAllByRole('button', { name: 'Retry' })[0]);
    expect(flow.retry).toHaveBeenCalled();
  });

  it('explains a node whose drain is blocked by pods that declare no controller', () => {
    const cu = clusterUpgradeInProgress();
    cu.status!.nodes![2] = {
      name: 'w-1',
      role: 'worker',
      phase: 'Pending',
      message:
        'runs pods that declare no controller: default/debug (a drain would delete them, and nothing ' +
        'recreates them: delete them, or recreate them under a controller; see docs/upgrades.md, Pods ' +
        'that declare no controller); the node is not cordoned',
    };
    renderPanel(cu);
    expect(screen.getByText('w-1 runs pods that declare no controller')).toBeTruthy();
    expect(screen.getByText('kubectl delete pod -n default debug')).toBeTruthy();
    expect(
      screen
        .getByRole('link', { name: 'Pods that declare no controller (docs/upgrades.md)' })
        .getAttribute('href')
    ).toBe(
      'https://github.com/gpillon/k4all/blob/main/docs/upgrades.md#pods-that-declare-no-controller'
    );
  });

  it("shows an abandoned hop from the operator's reason and host phase", () => {
    const cu = clusterUpgradeInProgress();
    cu.status!.phase = 'Failed';
    cu.status!.nodes![1] = {
      name: 'cp-2',
      role: 'control',
      release: 'v2.4.1',
      phase: 'Failed',
      reason: 'Abandoned',
      hostPhase: 'ABANDONED',
      message: 'v2.5.0 abandoned: disk full',
    };
    const flow = renderPanel(cu);
    expect(screen.getByText('The hop was abandoned on cp-2')).toBeTruthy();
    expect(screen.getByText('Abandoned')).toBeTruthy(); // host phase column
    fireEvent.click(screen.getAllByRole('button', { name: 'Retry' })[0]);
    expect(flow.retry).toHaveBeenCalled();
  });

  it('shows how long hops and nodes took', () => {
    renderPanel(clusterUpgradeInProgress());
    expect(screen.getByText('took 27 min')).toBeTruthy(); // hop v2.4.1
    expect(screen.getByText('running for 36 min')).toBeTruthy(); // hop v2.5.0
    expect(screen.getByText('took 11 min')).toBeTruthy(); // cp-1
    expect(screen.getByText('running for 6 min')).toBeTruthy(); // cp-2
  });

  it('resumes a paused upgrade', () => {
    const cu = clusterUpgradeInProgress();
    cu.spec!.paused = true;
    cu.status!.phase = 'Paused';
    const flow = renderPanel(cu);
    fireEvent.click(screen.getByRole('button', { name: 'Resume' }));
    expect(flow.act).toHaveBeenCalledWith({ kind: 'resume' });
  });
});

// gpillon/k4all#203: after Stop, k4all-operator puts back the fixes with no
// target, no path and every node Done.
describe('UpgradeProgressPanel while an upgrade stops', () => {
  const now = Date.parse('2026-11-17T10:06:00Z');

  function renderStopping(cu = clusterUpgradeStopping()) {
    const flow = flowStub({ kind: 'idle' });
    render(
      <UpgradeProgressPanel
        cu={cu}
        view={upgradeView(cu)}
        nodes={nodes()}
        flow={flow}
        canPatch
        now={now}
        readiness
      />
    );
    return flow;
  }

  it('says it stops and puts the fixes back, not "→ ?"', () => {
    renderStopping();
    expect(screen.getByText('Stopping: putting fixes back')).toBeTruthy();
    expect(screen.queryByText(/→ \?/)).toBeNull();
    expect(screen.getByText('Stopping')).toBeTruthy(); // the pill
    expect(screen.queryByText(/% of the node hops/)).toBeNull();
  });

  it('shows no node Done: none hopped for the stopped upgrade', () => {
    renderStopping();
    const rows = within(screen.getByRole('table', { name: 'Upgrade nodes' })).getAllByRole('row');
    const upgrade = rows.slice(1).map(r => within(r).getAllByRole('cell')[4].textContent);
    expect(upgrade).toEqual(['—', '—', '—']);
    // the release each node runs says which one hopped
    const release = rows.slice(1).map(r => within(r).getAllByRole('cell')[3].textContent);
    expect(release).toEqual(['v2.5.0', 'v2.4.1', 'v2.4.1']);
  });

  it('does not say the node is done, or that the next node starts', () => {
    renderStopping();
    expect(screen.getByText('Putting back what k4all changed for cp-2')).toBeTruthy();
    expect(screen.getByText(/^The upgrade stopped: k4all puts back what it changed/)).toBeTruthy();
    expect(screen.queryByText(/The node is done/)).toBeNull();
  });

  it('offers neither Pause nor Stop: there is nothing left to stop', () => {
    renderStopping();
    expect(screen.queryByRole('button', { name: 'Pause' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Stop' })).toBeNull();
  });

  it('names the node that finishes its hop first', () => {
    const cu = clusterUpgradeStopping();
    cu.status!.message = 'stopping after cp-2 finishes its hop';
    cu.status!.remediations = [];
    cu.status!.conditions = cu.status!.conditions!.filter(c => c.type !== 'Blocked');
    cu.status!.nodes![1] = {
      name: 'cp-2',
      role: 'control',
      release: 'v2.4.1',
      phase: 'Upgrading',
      hostPhase: 'STAGE',
    };
    renderStopping(cu);
    expect(screen.getByText('Stopping: cp-2 finishes its hop')).toBeTruthy();
    const rows = within(screen.getByRole('table', { name: 'Upgrade nodes' })).getAllByRole('row');
    expect(within(rows[2]).getAllByRole('cell')[4].textContent).toBe('Upgrading');
  });
});

// gpillon/k4all#207: k4all-operator does not always write nodes[].completedAt
// (a node done while the next one runs, the nodes of a stopped upgrade).
// Without it a node reads "running for" only while it drains or upgrades.
describe('UpgradeNodesTable, the Latest hop column', () => {
  const now = Date.parse('2026-11-17T10:06:00Z');

  /** The Latest hop cell of each row, by node name. */
  function latestHop(cu: ClusterUpgradeObject): Record<string, string | null> {
    render(<UpgradeNodesTable cu={cu} nodes={nodes()} now={now} />);
    const rows = within(screen.getByRole('table', { name: 'Upgrade nodes' })).getAllByRole('row');
    return Object.fromEntries(
      rows.slice(1).map(r => {
        const cells = within(r).getAllByRole('cell');
        return [cells[1].textContent ?? '', cells[7].textContent];
      })
    );
  }

  it('reads no running time for a node done while the next one drains', () => {
    const cu = clusterUpgradeInProgress();
    delete cu.status!.nodes![0].completedAt; // cp-1, Done
    expect(latestHop(cu)).toEqual({
      'cp-1': '—',
      'cp-2': 'running for 6 min', // Draining since 10:00
      'w-1': 'took 12 min', // its previous hop
    });
  });

  it('reads no running time for the nodes of a stopped, idle upgrade', () => {
    const cu = clusterUpgradeStopping();
    cu.status!.phase = 'Idle';
    cu.status!.message = '';
    cu.status!.remediations = [];
    cu.status!.nodes = cu.status!.nodes!.map(n => ({
      name: n.name,
      role: n.role,
      release: n.release,
      phase: 'Done',
      startedAt: '2026-11-17T09:19:00Z',
    }));
    expect(latestHop(cu)).toEqual({ 'cp-1': '—', 'cp-2': '—', 'w-1': '—' });
  });

  it('reads no running time for a node Failed, Pending, or in a phase it does not know', () => {
    const cu = clusterUpgradeInProgress();
    cu.status!.nodes = [
      { name: 'cp-1', role: 'bootstrap', phase: 'Failed', startedAt: '2026-11-17T09:30:00Z' },
      { name: 'cp-2', role: 'control', phase: 'Pending', startedAt: '2026-11-17T09:40:00Z' },
      { name: 'w-1', role: 'worker', phase: 'Rebooting', startedAt: '2026-11-17T09:50:00Z' },
    ];
    expect(latestHop(cu)).toEqual({ 'cp-1': '—', 'cp-2': '—', 'w-1': '—' });
  });

  it('runs while a node drains or upgrades, and took its time once completedAt is there', () => {
    const cu = clusterUpgradeInProgress();
    cu.status!.nodes![1] = {
      name: 'cp-2',
      role: 'control',
      release: 'v2.4.1',
      phase: 'Upgrading',
      hostPhase: 'STAGE',
      startedAt: '2026-11-17T09:50:00Z',
    };
    expect(latestHop(cu)).toEqual({
      'cp-1': 'took 11 min',
      'cp-2': 'running for 16 min',
      'w-1': 'took 12 min',
    });
  });
});

describe('without ClusterUpgrade', () => {
  const data = (rm = releaseManifest()): K4allData => ({
    cc: clusterConfigNginx(),
    rm,
    extraClusterConfigs: [],
    nodes: [],
    nodeConfigs: [],
    loading: false,
    crdsMissing: false,
    error: null,
  });

  it('names the operator and release that bring it, and the node command meanwhile', () => {
    render(<ClusterUpgradeUnavailable data={data()} />);
    expect(screen.getByText('Upgrades from Headlamp need k4all-operator v0.4.0')).toBeTruthy();
    expect(
      screen.getByText(
        /runs k4all-operator v0.3.0. k4all v2.4.0 brings the ClusterUpgrade API \(k4all-operator v0.4.0 or later\)/
      )
    ).toBeTruthy();
    expect(screen.getByText('sudo k4all-upgrade run --to v2.4.0')).toBeTruthy();
  });

  it('points at the installation when the operator should serve it', () => {
    render(<ClusterUpgradeUnavailable data={data(releaseManifestNginx())} />);
    expect(screen.getByText(/check the k4all-operator installation/)).toBeTruthy();
  });
});

describe('UpgradeSummary (Overview card)', () => {
  it('announces newer releases', () => {
    render(
      <MemoryRouter>
        <UpgradeSummary cu={clusterUpgrade()} />
      </MemoryRouter>
    );
    expect(
      screen.getByText(/4 newer releases, latest v2.7.0 \(Kubernetes 1.36.4, Fedora 45\)/)
    ).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Plan upgrade' })).toBeTruthy();
  });

  it('says an upgrade stops, not "v2.4.1 → "', () => {
    render(
      <MemoryRouter>
        <UpgradeSummary cu={clusterUpgradeStopping()} />
      </MemoryRouter>
    );
    expect(screen.getByText('Stopping: putting fixes back')).toBeTruthy();
    expect(screen.queryByText(/→/)).toBeNull();
    expect(screen.getByRole('button', { name: 'Follow the upgrade' })).toBeTruthy();
  });

  it('follows an upgrade in progress', () => {
    render(
      <MemoryRouter>
        <UpgradeSummary cu={clusterUpgradeInProgress()} />
      </MemoryRouter>
    );
    expect(screen.getByText(/v2.4.1 → v2.6.0 · hop 2 of 3 · 1 of 3 nodes done/)).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Follow the upgrade' })).toBeTruthy();
  });
});

describe('cluster patches (operator v0.8.0)', () => {
  const now = Date.parse('2026-11-17T10:06:00Z');
  const CHIP = 'cluster patch, no reboot';

  function page(cu: ClusterUpgradeObject, operator = 'v0.8.0-rc.1') {
    const rm = releaseManifestV272();
    rm.status!.components!['k4all-operator'].installedVersion = operator;
    const data = { cc: null, rm, nodeConfigs: [], nodes: nodes() } as unknown as K4allData;
    return render(
      <MemoryRouter>
        <UpgradesContent
          cu={cu}
          data={data}
          flow={flowStub({ kind: 'idle' })}
          canPatch
          checking={false}
          now={now}
        />
      </MemoryRouter>
    );
  }

  function panel(cu: ClusterUpgradeObject, k8s = nodes()) {
    return render(
      <UpgradeProgressPanel
        cu={cu}
        view={upgradeView(cu)}
        nodes={k8s}
        flow={flowStub({ kind: 'idle' })}
        canPatch
        now={now}
        readiness
      />
    );
  }

  it('marks a cluster patch in the list, and a node patch as before', () => {
    const cu = clusterUpgradeOnClusterPatch();
    render(<ReleaseList cu={cu} view={upgradeView(cu)} canPatch onChoose={vi.fn()} />);
    expect(screen.getAllByText(CHIP)).toHaveLength(1);
    expect(screen.getAllByText('patch')).toHaveLength(1);
    expect(
      screen.getByText("Only the cluster's components change: no node drains or reboots.")
    ).toBeTruthy();
    expect(screen.getByText('One hop: every node reboots once.')).toBeTruthy();
  });

  it('says in the list which part of a longer path reboots nodes', () => {
    const cu = clusterUpgradeToClusterPatch();
    render(<ReleaseList cu={cu} view={upgradeView(cu)} canPatch onChoose={vi.fn()} />);
    expect(
      screen.getByText(/2 steps: v2.8.0 → v2.8.1\. .*the last step is a cluster patch/)
    ).toBeTruthy();
  });

  it('reviews a cluster patch alone without order, drain or node findings', () => {
    const cu = clusterUpgradeOnClusterPatch();
    const report = {
      release: 'v2.8.3',
      hops: 1,
      cluster: [cephNotHealthyFinding()],
      nodes: [{ name: 'cp-1', findings: [cnpgFinding()] }],
    };
    const flow = flowStub(reviewPhase(cu, { kind: 'start', target: 'v2.8.2' }));
    render(
      <UpgradeReviewDialog flow={flow} nodes={nodes()} nodeConfigs={[]} readiness report={report} />
    );
    expect(screen.getAllByText(CHIP).length).toBeGreaterThan(0);
    expect(screen.getByText(/the cluster patch waits until it is/)).toBeTruthy();
    expect(screen.queryByRole('region', { name: 'Readiness of cp-1' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Approve all safe fixes' })).toBeNull();
    expect(screen.queryByText('Node order')).toBeNull();
    expect(screen.queryByText('Drain')).toBeNull();
    expect(screen.queryByText('Reboots and downtime')).toBeNull();
    expect(screen.queryByLabelText('Drain timeout in minutes')).toBeNull();
    expect(screen.queryByText(/[Ee]very node reboots/)).toBeNull();
    const start = screen.getByRole('button', { name: 'Start upgrade' }) as HTMLButtonElement;
    expect(start.disabled).toBe(true);
    fireEvent.click(screen.getByRole('checkbox', { name: /no rollback/ }));
    fireEvent.click(start);
    expect(flow.apply).toHaveBeenCalled();
  });

  it('reviews hops and a cluster patch: which reboot, and that the last does not', () => {
    const cu = clusterUpgradeToClusterPatch();
    const flow = flowStub(reviewPhase(cu, { kind: 'start', target: 'v2.8.1' }));
    render(<UpgradeReviewDialog flow={flow} nodes={nodes()} nodeConfigs={[]} />);
    expect(screen.getByText('in 1 hop and a cluster patch')).toBeTruthy();
    expect(
      screen.getByText(/The nodes reboot for v2.8.0\. The last step, v2.8.1, .*no reboot/)
    ).toBeTruthy();
    const steps = within(screen.getByRole('list', { name: 'Planned hops' })).getAllByRole(
      'listitem'
    );
    expect(steps[0].textContent).toContain('3 reboots, one node at a time');
    expect(steps[1].textContent).toContain('no node drains or reboots');
    expect(screen.getByText('3 reboots')).toBeTruthy(); // of one hop, not two
    expect(screen.getByText('Node order')).toBeTruthy();
  });

  it('shows a wait as a wait, with its reason and no state per node', () => {
    panel(clusterUpgradeAtClusterStep({}, 'a CNI switch is in work (node w-1)'));
    const box = screen.getByRole('region', { name: 'Cluster patch v2.8.1' });
    expect(within(box).getByText('Waiting')).toBeTruthy();
    expect(within(box).getByText('Waiting: a CNI switch is in work (node w-1)')).toBeTruthy();
    expect(screen.getAllByText(/a CNI switch is in work/)).toHaveLength(1);
    const heads = within(screen.getByRole('table', { name: 'Upgrade nodes' }))
      .getAllByRole('columnheader')
      .map(h => h.textContent);
    expect(heads).toEqual(['#', 'Node', 'Role', 'Release', 'Node status']);
    expect(screen.queryByText(/nodes done in this hop/)).toBeNull();
    expect(screen.getByText('step 2 of 2: v2.8.1')).toBeTruthy();
  });

  it("shows the sync from the node's own annotations", () => {
    const k8s = nodes();
    k8s[0].metadata.annotations = {
      ...k8s[0].metadata.annotations,
      'k4all.magesgate.com/upgrade-target': 'v2.8.1',
      'k4all.magesgate.com/upgrade-phase': 'SYNC',
      'k4all.magesgate.com/upgrade-message': 'waiting for headlamp',
    };
    panel(clusterUpgradeAtClusterStep(), k8s);
    const box = screen.getByRole('region', { name: 'Cluster patch v2.8.1' });
    expect(within(box).getByText('Syncing')).toBeTruthy();
    expect(within(box).getByText('waiting for headlamp')).toBeTruthy();
    expect(within(box).getByText('cp-1')).toBeTruthy();
  });

  it('guides through a held sync and a refused request, once each', () => {
    const { unmount } = panel(
      clusterUpgradeAtClusterStep({ phase: 'Failed', hostPhase: 'HOLD', reason: 'HostHold' })
    );
    expect(screen.getByText('The sync of v2.8.1 is on hold')).toBeTruthy();
    expect(screen.queryByText('cp-1 is on hold')).toBeNull();
    unmount();
    panel(
      clusterUpgradeAtClusterStep({ phase: 'Failed', hostPhase: 'HOLD', reason: 'TargetRejected' })
    );
    expect(screen.getByText('cp-1 refused the cluster patch v2.8.1')).toBeTruthy();
    expect(screen.queryByText('cp-1 refused the hop')).toBeNull();
  });

  it('says that a failed step stopped, with its reason and a Retry that asks again', () => {
    const cu = clusterUpgradeAtClusterStep({
      phase: 'Failed',
      reason: 'Abandoned',
      message: 'the request was removed',
    });
    cu.status!.phase = 'Failed';
    panel(cu);
    const box = screen.getByRole('region', { name: 'Cluster patch v2.8.1' });
    expect(within(box).getByText('Stopped')).toBeTruthy();
    expect(within(box).getByText('the request was removed')).toBeTruthy();
    expect(screen.queryByText(/Nothing changed yet|starts by itself|^Waiting/)).toBeNull();
    expect(screen.getByText('The cluster patch v2.8.1 was given up on cp-1')).toBeTruthy();
    expect(screen.getAllByRole('button', { name: 'Retry' }).length).toBeGreaterThan(0);
  });

  it('starts after the answer when it waits for one', () => {
    panel(
      clusterUpgradeAtClusterStep({
        reason: 'WaitingForApproval',
        blockers: [
          {
            severity: 'Disrupts',
            kind: 'CephNoRedundancy',
            object: {
              group: 'ceph.rook.io',
              kind: 'CephBlockPool',
              namespace: 'rook-ceph',
              name: 'rbd',
            },
          },
        ],
      })
    );
    const box = screen.getByRole('region', { name: 'Cluster patch v2.8.1' });
    expect(within(box).getByText(/it starts after your answer/)).toBeTruthy();
    expect(within(box).queryByText(/by itself/)).toBeNull();
    expect(screen.getByRole('region', { name: 'What holds cp-1' })).toBeTruthy();
  });

  it('says on Stop that there is no rollback', () => {
    panel(clusterUpgradeAtClusterStep({ hostPhase: 'SYNC' }));
    fireEvent.click(screen.getByRole('button', { name: 'Stop' }));
    expect(screen.getByText(/what v2.8.1 has already changed stays/)).toBeTruthy();
    expect(screen.queryByText(/two releases side by side/)).toBeNull();
  });

  it("shows the cluster's release next to the nodes', and nothing as behind", () => {
    page(clusterUpgradeOnClusterPatch());
    expect(screen.getByText('k4all v2.8.1')).toBeTruthy();
    expect(screen.getByText('nodes: image of v2.8.0')).toBeTruthy();
    expect(screen.getByText(/keep the image of v2.8.0 and are not behind/)).toBeTruthy();
    expect(screen.getByText(/A cluster patch changes only/)).toBeTruthy();
  });

  it('says what runs where once the cluster patch is done', () => {
    const cu = clusterUpgradeOnClusterPatch();
    cu.spec = { targetRelease: 'v2.8.1' };
    cu.status!.phase = 'Succeeded';
    page(cu);
    expect(
      screen.getByText(/The cluster runs v2.8.1, every node the image of v2.8.0/)
    ).toBeTruthy();
    expect(screen.queryByText(/Every node runs v2.8.1/)).toBeNull();
  });

  it('titles a fix that could not be put back as an error, and an answer as one', () => {
    const blocked = (reason: string) => {
      const cu = clusterUpgradeAtClusterStep();
      cu.status!.conditions!.push({ type: 'Blocked', status: 'True', reason, message: 'why' });
      return cu;
    };
    const { unmount } = page(blocked('RestoreFailed'));
    expect(screen.getByText('Putting back a fix failed')).toBeTruthy();
    expect(screen.queryByText(/The cluster patch v2.8.1 waits/)).toBeNull();
    expect(screen.queryByText(/starts by itself/)).toBeNull();
    unmount();
    page(blocked('WaitingForApproval'));
    expect(screen.getByText('The cluster patch v2.8.1 waits for your answer')).toBeTruthy();
  });

  it('titles a wait of the cluster patch in the banner', () => {
    const cu = clusterUpgradeAtClusterStep();
    cu.status!.conditions!.push({
      type: 'Blocked',
      status: 'True',
      reason: 'CephNotHealthy',
      message: 'HEALTH_WARN',
    });
    page(cu);
    expect(screen.getByText('The cluster patch v2.8.1 waits')).toBeTruthy();
    expect(screen.queryByText(/Ceph is not healthy: no node is drained/)).toBeNull();
  });

  it('is as before with an operator that does not send the fields (v0.7.5)', () => {
    const { unmount } = page(clusterUpgrade(), 'v0.7.5');
    expect(screen.getByText('k4all v2.4.0')).toBeTruthy();
    expect(screen.queryByText(/nodes: image of/)).toBeNull();
    expect(screen.queryByText(/cluster patch/i)).toBeNull();
    unmount();
    page(clusterUpgradeInProgress(), 'v0.7.5');
    expect(screen.getByText('hop 2 of 3: v2.5.0')).toBeTruthy();
    expect(screen.getByText('44% of the node hops')).toBeTruthy();
    expect(screen.getByRole('columnheader', { name: 'Latest hop' })).toBeTruthy();
    expect(screen.queryByText(/cluster patch/i)).toBeNull();
  });

  it('tells the Overview what the cluster and the nodes run', () => {
    render(
      <MemoryRouter>
        <UpgradeSummary cu={clusterUpgradeOnClusterPatch()} />
      </MemoryRouter>
    );
    expect(screen.getByText(/runs k4all v2.8.1 on nodes with the image of v2.8.0/)).toBeTruthy();
  });
});
