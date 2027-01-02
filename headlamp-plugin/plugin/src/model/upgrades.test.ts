import {
  availableReleases,
  barePodFinding,
  clusterUpgrade,
  clusterUpgradeAtClusterStep,
  clusterUpgradeInProgress,
  clusterUpgradeOnClusterPatch,
  clusterUpgradeStopping,
  clusterUpgradeToClusterPatch,
  clusterUpgradeWithReadiness,
  cnpgFinding,
  failWith,
  node,
  vmShutdownFinding,
} from './fixtures';
import { applyOps } from './patch';
import { shownOptions } from './readiness';
import { NodeLike } from './types';
import {
  canRetry,
  describeApprovalChanges,
  describeUpgradeChanges,
  desiredSpec,
  drainBehaviour,
  drainTimer,
  estimate,
  formatDuration,
  formatSpan,
  hopChanges,
  hopKind,
  intentOps,
  latestHop,
  nodeGuidance,
  PLAN_FAILURE,
  releaseNews,
  releasePlan,
  shownNodePhase,
  span,
  upgradeOrder,
  upgradeTitle,
  upgradeView,
} from './upgrades';

describe('upgradeOrder', () => {
  it("orders the operator's nodes bootstrap, control, worker", () => {
    const order = upgradeOrder(
      [
        { name: 'w-1', role: 'worker', phase: 'Pending' },
        { name: 'cp-2', role: 'control', phase: 'Pending' },
        { name: 'cp-1', role: 'bootstrap', phase: 'Pending' },
      ],
      []
    );
    expect(order.map(n => n.name)).toEqual(['cp-1', 'cp-2', 'w-1']);
  });

  it('falls back to the Nodes: node-type annotation, NodeConfig, control-plane label', () => {
    const boot = node('z-boot', { annotations: { 'k4all.magesgate.com/node-type': 'bootstrap' } });
    const cp = node('a-cp');
    const worker: NodeLike = { ...node('m-worker'), metadata: { name: 'm-worker', labels: {} } };
    const nc = { metadata: { name: 'm-worker' }, status: { nodeType: 'worker' } };
    const order = upgradeOrder(undefined, [worker, cp, boot], [nc]);
    expect(order.map(n => [n.name, n.role])).toEqual([
      ['z-boot', 'bootstrap'],
      ['a-cp', 'control'],
      ['m-worker', 'worker'],
    ]);
  });
});

describe('estimate and drain', () => {
  const three = upgradeOrder(clusterUpgrade().status!.nodes, []);

  it('counts one reboot per node and hop', () => {
    const e = estimate(3, three, { timeoutMinutes: 10 });
    expect(e).toMatchObject({ reboots: 9, nodes: 3, controlPlanes: 2, minutes: [45, 135] });
    expect(e.notes.join(' ')).toMatch(/two control-plane nodes/);
    expect(drainBehaviour(e)).toMatch(/at most 10 minutes.*the node fails/);
    expect(drainBehaviour({ ...e, continueOnTimeout: true })).toMatch(/hop runs anyway/);
  });

  it('only cordons a single node and says everything goes down', () => {
    const e = estimate(2, [{ name: 'solo', role: 'bootstrap' }]);
    expect(e.singleNode).toBe(true);
    expect(e.notes[0]).toMatch(/only cordoned.*2 times/);
    expect(drainBehaviour(e)).toMatch(/not drained/);
  });

  it('times a drain against the timeout', () => {
    const n = clusterUpgradeInProgress().status!.nodes![1];
    const start = Date.parse('2026-11-17T10:00:00Z');
    expect(drainTimer(n, { timeoutMinutes: 30 }, start + 6 * 60000)).toMatchObject({
      fraction: 0.2,
      overdue: false,
      remainingMs: 24 * 60000,
    });
    expect(drainTimer(n, {}, start + 31 * 60000)?.overdue).toBe(true);
    expect(drainTimer({ name: 'x', phase: 'Pending' }, {}, start)).toBeNull();
    expect(formatDuration(45000)).toBe('45 s');
    expect(formatDuration(65 * 60000)).toBe('1 h 5 min');
  });
});

describe('upgradeView', () => {
  it('tells an idle cluster with newer releases from one that is up to date', () => {
    const view = upgradeView(clusterUpgrade());
    expect(view).toMatchObject({ stage: 'available', current: 'v2.4.0', active: false });
    expect(view.latest?.version).toBe('v2.7.0');
    const latest = clusterUpgrade();
    latest.status!.availableReleases = [];
    expect(upgradeView(latest).stage).toBe('upToDate');
    expect(upgradeView({ metadata: { name: 'k4all' } }).stage).toBe('waiting');
  });

  it('follows an upgrade: hop index, nodes done, progress over all node hops', () => {
    const view = upgradeView(clusterUpgradeInProgress());
    expect(view).toMatchObject({
      stage: 'progressing',
      target: 'v2.6.0',
      hopIndex: 2,
      nodesDone: 1,
      nodesTotal: 3,
      active: true,
      stale: false,
    });
    expect(view.progress).toBeCloseTo(4 / 9);
  });

  it('shows pausing until the node in progress is done, then paused', () => {
    const cu = clusterUpgradeInProgress();
    cu.spec!.paused = true;
    expect(upgradeView(cu).stage).toBe('pausing');
    // Progressing with no node in flight (the graph cannot be read): nothing moves.
    const stuck = clusterUpgradeInProgress();
    stuck.spec!.paused = true;
    stuck.status!.nodes![1].phase = 'Pending';
    expect(upgradeView(stuck).stage).toBe('paused');
    cu.status!.phase = 'Paused';
    expect(upgradeView(cu).stage).toBe('paused');
    cu.status!.phase = 'Failed';
    expect(upgradeView(cu)).toMatchObject({ stage: 'failed', tone: 'error' });
    cu.status!.phase = 'Succeeded';
    expect(upgradeView(cu).active).toBe(false);
  });

  it('tells an unreadable graph apart from up to date (GraphAvailable=False)', () => {
    const cu = clusterUpgrade();
    cu.status!.availableReleases = [];
    cu.status!.message = 'cannot read the upgrade graph: dial tcp: no route to host';
    cu.status!.conditions = cu.status!.conditions!.map(c =>
      c.type === 'GraphAvailable'
        ? { ...c, status: 'False', reason: 'ReadFailed', message: 'dial tcp: no route to host' }
        : c
    );
    const view = upgradeView(cu);
    expect(view).toMatchObject({ stage: 'graphUnavailable', tone: 'warning', active: false });
    expect(view.graph).toEqual({
      available: false,
      error: 'dial tcp: no route to host',
      url: 'https://github.com/gpillon/k4all/releases/latest/download/upgrade-graph.json',
    });
    expect(upgradeView(clusterUpgrade()).graph.available).toBe(true);
  });

  it('reads the Failed and Succeeded conditions', () => {
    const failed = failWith(
      clusterUpgradeInProgress(),
      'NoPath',
      'no release can be reached from v2.4.1 on the way to v2.6.0'
    );
    expect(upgradeView(failed).failedReason).toBe('NoPath');
    expect(PLAN_FAILURE.NoPath).toMatch(/Choose another target/);
    const older = failWith(
      clusterUpgradeInProgress(),
      'OlderKubernetes',
      'v2.8.3 has Kubernetes 1.36.5'
    );
    expect(upgradeView(older).failedReason).toBe('OlderKubernetes');
    expect(PLAN_FAILURE.OlderKubernetes).toBe(
      'A release on the way to the target has an older Kubernetes minor than a node runs, and ' +
        'Kubernetes does not go back. Choose a newer target, or Stop.'
    );
    const done = clusterUpgrade();
    done.status!.phase = 'Succeeded';
    done.status!.conditions!.push({
      type: 'Succeeded',
      status: 'True',
      reason: 'Succeeded',
      lastTransitionTime: '2026-11-17T11:00:00Z',
    });
    done.status!.conditions = done.status!.conditions!.filter(
      c => !(c.type === 'Succeeded' && c.status === 'False')
    );
    expect(upgradeView(done)).toMatchObject({
      stage: 'succeeded',
      succeededAt: '2026-11-17T11:00:00Z',
    });
  });

  it('notices a spec the operator has not processed yet', () => {
    const cu = clusterUpgradeInProgress();
    cu.metadata.generation = 3;
    expect(upgradeView(cu).stale).toBe(true);
  });
});

// gpillon/k4all#203: Stop clears spec.targetRelease; k4all-operator then
// writes no path and no currentHop, and every node Done, its default when no
// hop is to run, while it puts the fixes back.
describe('releaseNews (the notice in the app bar)', () => {
  /** An idle cluster on v2.8.5 that can take these releases, each straight. */
  function on285(...versions: string[]) {
    const cu = clusterUpgrade();
    cu.status = {
      ...cu.status,
      currentRelease: 'v2.8.5',
      nodeRelease: 'v2.8.5',
      availableReleases: versions.map(version => ({ version, path: [version] })),
    };
    return cu;
  }

  it('names one release, the newest', () => {
    expect(releaseNews(on285('v2.8.6'))).toEqual({ version: 'v2.8.6', newMinor: false });
    // By version, not by the order or the text: 10 is after 9.
    expect(releaseNews(on285('v2.8.10', 'v2.8.9'))).toEqual({
      version: 'v2.8.10',
      newMinor: false,
    });
  });

  it('says when it is of a new minor', () => {
    expect(releaseNews(on285('v2.8.6', 'v2.9.0'))).toEqual({ version: 'v2.9.0', newMinor: true });
    expect(releaseNews(on285('v2.9.0', 'v2.9.1'))).toEqual({ version: 'v2.9.1', newMinor: true });
  });

  it('names a cluster patch too', () => {
    const cu = clusterUpgradeToClusterPatch();
    expect(releaseNews(cu)).toEqual({ version: 'v2.8.1', newMinor: true });
  });

  it('leaves out a release that the cluster has no way to', () => {
    const cu = on285('v2.8.6', 'v2.8.7');
    cu.status!.availableReleases![1].path = [];
    expect(releaseNews(cu)).toEqual({ version: 'v2.8.6', newMinor: false });
    cu.status!.availableReleases![0].path = [];
    expect(releaseNews(cu)).toBeNull();
  });

  it('is silent once the cluster runs the release', () => {
    expect(releaseNews(on285())).toBeNull();
    expect(releaseNews(on285('v2.8.5'))).toBeNull();
    const done = clusterUpgradeOnClusterPatch();
    done.spec = { targetRelease: 'v2.8.1' };
    done.status = { ...done.status, phase: 'Succeeded', availableReleases: [] };
    expect(releaseNews(done)).toBeNull();
  });

  it('speaks again after an upgrade, of the release that came since then', () => {
    const cu = on285('v2.8.6');
    cu.spec = { targetRelease: 'v2.8.5' };
    cu.status!.phase = 'Succeeded';
    expect(releaseNews(cu)).toEqual({ version: 'v2.8.6', newMinor: false });
  });

  it('is silent while an upgrade is under way, whatever its state', () => {
    expect(releaseNews(clusterUpgradeInProgress())).toBeNull();
    expect(releaseNews(clusterUpgradeStopping())).toBeNull();
    expect(releaseNews(clusterUpgradeAtClusterStep())).toBeNull();
    for (const phase of ['Paused', 'Failed']) {
      const cu = on285('v2.8.6');
      cu.spec = { targetRelease: 'v2.8.6' };
      cu.status!.phase = phase;
      expect(releaseNews(cu)).toBeNull();
    }
  });

  it('is silent from the moment the upgrade is asked for', () => {
    const cu = on285('v2.8.6');
    cu.spec = { targetRelease: 'v2.8.6' };
    cu.metadata.generation = 2; // k4all-operator has looked at generation 1
    expect(releaseNews(cu)).toBeNull();
  });

  it('is silent while a node runs a hop of its own, and not after one given up', () => {
    const cu = on285('v2.8.6');
    for (const hostPhase of ['STAGE', 'SYNC', 'HOLD']) {
      cu.status!.nodes![0].hostPhase = hostPhase;
      expect(releaseNews(cu)).toBeNull();
    }
    cu.status!.nodes![0].hostPhase = 'ABANDONED';
    expect(releaseNews(cu)).toEqual({ version: 'v2.8.6', newMinor: false });
  });

  it('is silent while k4all-operator has said nothing', () => {
    expect(releaseNews({ metadata: { name: 'k4all' } })).toBeNull();
    const cu = on285('v2.8.6');
    cu.status!.currentRelease = undefined;
    expect(releaseNews(cu)).toBeNull();
  });
});

describe('an upgrade that stops', () => {
  it('is Stopping, still under way, with no target', () => {
    const view = upgradeView(clusterUpgradeStopping());
    expect(view).toMatchObject({
      stage: 'stopping',
      label: 'Stopping',
      tone: 'warning',
      busy: true,
      active: true,
      current: 'v2.4.1',
    });
    expect(view.target).toBeUndefined();
    // Paused, then stopped: Stop lifts the pause too, and the operator puts back
    const paused = clusterUpgradeStopping();
    paused.spec!.paused = true;
    expect(upgradeView(paused).stage).toBe('stopping');
  });

  it('says what it is doing instead of "→ ?"', () => {
    const cu = clusterUpgradeStopping();
    expect(upgradeTitle(cu, upgradeView(cu))).toBe('Stopping: putting fixes back');
    // a node in the middle of its hop finishes it first
    const midHop = clusterUpgradeStopping();
    midHop.status!.message = 'stopping after cp-2 finishes its hop';
    midHop.status!.remediations = [];
    midHop.status!.conditions = midHop.status!.conditions!.filter(c => c.type !== 'Blocked');
    midHop.status!.nodes![1] = {
      name: 'cp-2',
      role: 'control',
      release: 'v2.4.1',
      phase: 'Upgrading',
      hostPhase: 'STAGE',
    };
    expect(upgradeTitle(midHop, upgradeView(midHop))).toBe('Stopping: cp-2 finishes its hop');
    // an operator without remediations, nothing in flight
    const plain = clusterUpgradeStopping();
    plain.status!.remediations = undefined;
    plain.status!.conditions = plain.status!.conditions!.filter(c => c.type !== 'Blocked');
    plain.status!.nodes![1] = { name: 'cp-2', role: 'control', release: 'v2.4.1', phase: 'Done' };
    expect(upgradeTitle(plain, upgradeView(plain))).toBe('Stopping');
    // a fix that could not be put back
    const failed = clusterUpgradeStopping();
    failed.status!.phase = 'Failed';
    failed.status!.nodes![1] = {
      name: 'cp-2',
      role: 'control',
      release: 'v2.4.1',
      phase: 'Failed',
      reason: 'RestoreFailed',
    };
    expect(upgradeTitle(failed, upgradeView(failed))).toBe('Stopping: putting a fix back failed');
  });

  it('keeps "current → target" while a target is set', () => {
    const cu = clusterUpgradeInProgress();
    expect(upgradeTitle(cu, upgradeView(cu))).toBe('v2.4.1 → v2.6.0');
  });

  it('never shows a node Done for the stopped upgrade, hopped or not', () => {
    const cu = clusterUpgradeStopping();
    expect(cu.status!.nodes!.map(n => shownNodePhase(n, cu))).toEqual([
      undefined,
      undefined,
      undefined,
    ]);
    // once put back, Idle: the same
    cu.status!.phase = 'Idle';
    delete cu.status!.nodes![1].reason;
    expect(cu.status!.nodes!.map(n => shownNodePhase(n, cu))).toEqual([
      undefined,
      undefined,
      undefined,
    ]);
    // a node in flight still shows its phase
    cu.status!.nodes![1].phase = 'Upgrading';
    expect(shownNodePhase(cu.status!.nodes![1], cu)).toBe('Upgrading');
  });

  it("follows the operator's phase while a hop runs", () => {
    const cu = clusterUpgradeInProgress();
    expect(cu.status!.nodes!.map(n => shownNodePhase(n, cu))).toEqual([
      'Done',
      'Draining',
      'Pending',
    ]);
  });

  it('shows Done without a hop only for a node that runs the target', () => {
    // Succeeded: the target stays, every node runs it
    const done = clusterUpgrade();
    done.spec!.targetRelease = 'v2.4.0';
    done.status!.phase = 'Succeeded';
    expect(done.status!.nodes!.map(n => shownNodePhase(n, done))).toEqual(['Done', 'Done', 'Done']);
    // a target no hop reaches (NoPath): nobody hopped
    const noPath = failWith(clusterUpgrade(), 'NoPath', 'no upgrade path');
    noPath.spec!.targetRelease = 'v2.6.0';
    expect(noPath.status!.nodes!.map(n => shownNodePhase(n, noPath))).toEqual([
      undefined,
      undefined,
      undefined,
    ]);
    // an idle cluster with no target: no upgrade to be done with
    const idle = clusterUpgrade();
    expect(shownNodePhase(idle.status!.nodes![0], idle)).toBeUndefined();
  });

  it('does not call the node done, nor start the next one, while it puts fixes back', () => {
    const cu = clusterUpgradeStopping();
    const g = nodeGuidance(cu.status!.nodes![1], cu.spec!)!;
    expect(g.title).toBe('Putting back what k4all changed for cp-2');
    expect(g.text).toMatch(
      /^The upgrade stopped: k4all puts back what it changed for the drain of cp-2/
    );
    expect(g.text).not.toMatch(/The node is done/);
    expect(g.text).not.toMatch(/next node starts/);
    // with a target, as before
    const running = nodeGuidance(
      { name: 'cp-1', phase: 'Done', reason: 'Restoring' },
      { targetRelease: 'v2.6.0' }
    )!;
    expect(running.text).toMatch(/^The node is done: k4all restores what it changed for its drain/);
  });
});

describe("nodeGuidance (by the operator's reason, never by message text)", () => {
  const spec = { drain: { timeoutMinutes: 20 } };

  it('explains a HOLD with the commands to run on the node', () => {
    const g = nodeGuidance(
      {
        name: 'cp-2',
        phase: 'Failed',
        reason: 'HostHold',
        hostPhase: 'HOLD',
        message: 'kubeadm upgrade failed',
      },
      spec
    )!;
    expect(g.title).toBe('cp-2 is on hold');
    expect(g.text).toMatch(/kubeadm upgrade failed/);
    expect(g.commands.map(c => c.command)).toEqual([
      'sudo k4all-upgrade status',
      'sudo k4all-upgrade clear-hold && sudo k4all-upgrade resume',
      'sudo k4all-upgrade clear-hold --abandon',
    ]);
    expect(g.retry).toBe(false);
  });

  it('points at the graph for TargetRejected and at the node for RollbackRebooted', () => {
    const rejected = nodeGuidance(
      { name: 'w-1', phase: 'Failed', reason: 'TargetRejected', hostPhase: 'HOLD' },
      spec
    )!;
    expect(rejected.title).toBe('w-1 refused the hop');
    expect(rejected.text).toMatch(/k4all-upgrade.yaml/);
    const rolled = nodeGuidance(
      { name: 'w-1', phase: 'Failed', reason: 'RollbackRebooted', hostPhase: 'HOLD' },
      spec
    )!;
    expect(rolled).toMatchObject({ title: 'w-1 rolled back', retry: false });
  });

  it('offers Retry for Abandoned and DrainTimeout', () => {
    const abandoned = nodeGuidance(
      {
        name: 'w-1',
        phase: 'Failed',
        reason: 'Abandoned',
        hostPhase: 'ABANDONED',
        release: 'v2.4.1',
      },
      spec
    )!;
    expect(abandoned).toMatchObject({
      title: 'The hop was abandoned on w-1',
      severity: 'error',
      retry: true,
    });
    expect(abandoned.text).toMatch(/stays on v2.4.1/);
    const drain = nodeGuidance(
      {
        name: 'w-1',
        phase: 'Failed',
        reason: 'DrainTimeout',
        message: 'drain timed out after 20 minutes, 3 pods left',
      },
      spec
    )!;
    expect(drain.title).toBe('Draining w-1 did not finish');
    expect(drain.text).toMatch(/then Retry. Retry drains again, for up to 20 minutes/);
    expect(drain.commands[0].command).toBe(
      'kubectl get pods -A -o wide --field-selector spec.nodeName=w-1'
    );
    expect(drain.retry).toBe(true);
  });

  it('says the upgrade waits for a node that is not Ready, without calling it a failure', () => {
    const g = nodeGuidance({ name: 'w-1', phase: 'Pending', reason: 'NodeNotReady' }, spec)!;
    expect(g).toMatchObject({
      severity: 'info',
      title: 'Waiting for w-1 to be Ready',
      retry: false,
    });
  });

  // The operator has no reason for a node it does not cordon because its
  // drain is blocked (ClusterUpgrade nodes[].reason has no value for it): the
  // advice reads the shared drain's own texts, and nothing else.
  it("explains a node whose drain is blocked, from the drain's own text", () => {
    const g = nodeGuidance(
      {
        name: 'w-1',
        phase: 'Pending',
        message:
          'runs pods that declare no controller: default/debug (a drain would delete them, and nothing ' +
          'recreates them: delete them, or recreate them under a controller; see docs/upgrades.md, Pods ' +
          'that declare no controller); the node is not cordoned',
      },
      spec
    )!;
    expect(g).toMatchObject({
      title: 'w-1 runs pods that declare no controller',
      severity: 'warning',
      retry: false,
    });
    expect(g.commands.map(c => c.command)).toContain('kubectl delete pod -n default debug');
    expect(g.links?.[0].href).toMatch(/docs\/upgrades.md#pods-that-declare-no-controller$/);
  });

  it('names pods that declare no controller among what can hold a drain past its timeout', () => {
    const g = nodeGuidance(
      {
        name: 'w-1',
        phase: 'Failed',
        reason: 'DrainTimeout',
        message: 'drain timed out after 20 minutes, 1 pods left: default/debug',
      },
      spec
    )!;
    expect(g.text).toMatch(/a pod that declares no controller \(the drain never evicts those/);
    expect(g.links?.map(l => l.label)).toEqual([
      'Drains that never end (docs/upgrades.md)',
      'Pods that declare no controller (docs/upgrades.md)',
    ]);
  });

  it('does not guess from the message', () => {
    const g = nodeGuidance(
      { name: 'w-1', phase: 'Failed', message: 'drain timed out after 20 minutes' },
      spec
    )!;
    expect(g).toMatchObject({ title: 'w-1 failed', retry: false });
  });

  it('has nothing to say about a healthy node', () => {
    expect(nodeGuidance({ name: 'a', phase: 'Upgrading', hostPhase: 'STAGE' }, spec)).toBeNull();
    expect(nodeGuidance({ name: 'a', phase: 'Done' }, spec)).toBeNull();
  });

  it('offers Retry only for the reasons the operator retries', () => {
    const cu = failWith(clusterUpgradeInProgress(), 'Downgrade', 'targetRelease v2.3.0 is older');
    expect(canRetry(cu)).toBe(false); // a failed plan: no node to retry
    cu.status!.nodes![1] = { name: 'cp-2', phase: 'Failed', reason: 'DrainTimeout' };
    expect(canRetry(cu)).toBe(true);
    cu.status!.nodes![1] = { name: 'cp-2', phase: 'Failed', reason: 'Abandoned' };
    expect(canRetry(cu)).toBe(true);
    cu.status!.nodes![1] = { name: 'cp-2', phase: 'Failed', reason: 'HostHold', hostPhase: 'HOLD' };
    expect(canRetry(cu)).toBe(false); // a hold resumes on the node
    // operator v0.7.0: the retry tries a failed restore again, whatever phase the node shows
    cu.status!.nodes![1] = { name: 'cp-2', phase: 'Done', reason: 'RestoreFailed' };
    expect(canRetry(cu)).toBe(true);
    cu.status!.nodes![1] = { name: 'cp-2', phase: 'Pending', reason: 'WaitingForApproval' };
    expect(canRetry(cu)).toBe(false);
  });
});

describe('nodeGuidance for the reasons of operator v0.7.0', () => {
  const spec = { drain: { timeoutMinutes: 20 } };

  it('points at the structured blockers of a node held before its cordon', () => {
    const g = nodeGuidance(
      { name: 'cp-2', phase: 'Pending', reason: 'DrainBlocked', blockers: [cnpgFinding()] },
      spec
    )!;
    expect(g).toMatchObject({ title: 'cp-2 cannot be drained', severity: 'error', retry: false });
    expect(g.text).toMatch(/approve a fix, accept, or fix it yourself/);
    const draining = nodeGuidance(
      {
        name: 'cp-2',
        phase: 'Draining',
        reason: 'DrainBlocked',
        blockers: [
          { severity: 'Blocks', kind: 'EvictionRefused', object: { kind: 'Pod', name: 'x' } },
        ],
      },
      spec
    )!;
    expect(draining).toMatchObject({ title: 'The drain of cp-2 is held', severity: 'warning' });
  });

  it("falls back on the drain's text without structured blockers", () => {
    const g = nodeGuidance(
      {
        name: 'w-1',
        phase: 'Pending',
        reason: 'DrainBlocked',
        message:
          'runs pods that declare no controller: default/debug (a drain would delete them, and nothing ' +
          'recreates them: delete them, or recreate them under a controller; see docs/upgrades.md, Pods ' +
          'that declare no controller); the node is not cordoned',
      },
      spec
    )!;
    expect(g.title).toBe('w-1 runs pods that declare no controller');
    expect(g.commands.map(c => c.command)).toContain('kubectl delete pod -n default debug');
  });

  it('asks for an answer, says what is being applied and put back, and retries a failed restore', () => {
    expect(
      nodeGuidance({ name: 'cp-2', phase: 'Pending', reason: 'WaitingForApproval' }, spec)
    ).toMatchObject({ title: 'cp-2 waits for your answer', severity: 'warning', retry: false });
    expect(
      nodeGuidance({ name: 'cp-2', phase: 'Pending', reason: 'Remediating' }, spec)
    ).toMatchObject({ title: 'Applying fixes before the drain of cp-2', severity: 'info' });
    expect(nodeGuidance({ name: 'cp-1', phase: 'Done', reason: 'Restoring' }, spec)).toMatchObject({
      title: 'Putting back what k4all changed for cp-1',
      severity: 'info',
    });
    const failed = nodeGuidance(
      {
        name: 'cp-1',
        phase: 'Done',
        reason: 'RestoreFailed',
        message: 'VM lab/gpu-01 did not start',
      },
      spec
    )!;
    expect(failed).toMatchObject({
      title: 'Putting back a fix failed for cp-1',
      severity: 'error',
      retry: true,
    });
    expect(failed.text).toMatch(/VM lab\/gpu-01 did not start/);
    expect(failed.text).toMatch(/Put back now forces it/);
  });
});

describe("releasePlan (the operator's availableReleases[].path)", () => {
  it('lists the hops of the path with what each one changes', () => {
    const plan = releasePlan(clusterUpgrade(), '2.7.0');
    expect(plan.error).toBeUndefined();
    expect(plan.hops.map(h => [h.from, h.release.version, h.kind])).toEqual([
      ['v2.4.0', 'v2.4.1', 'patch'],
      ['v2.4.1', 'v2.5.0', 'minor'],
      ['v2.5.0', 'v2.6.0', 'minor'],
      ['v2.6.0', 'v2.7.0', 'minor'],
    ]);
    expect(plan.hops.map(h => h.changes)).toEqual([
      [],
      [{ what: 'Fedora', from: '43', to: '45' }],
      [
        { what: 'Kubernetes', from: '1.35.10', to: '1.36.4' },
        { what: 'CRI-O', from: '1.35', to: '1.36' },
      ],
      [],
    ]);
  });

  it('follows the path, not the list of releases', () => {
    const cu = clusterUpgrade();
    // e.g. v2.5.0 straight from v2.4.0 (minFrom v2.4.0), skipping the patch
    cu.status!.availableReleases!.find(r => r.version === 'v2.5.0')!.path = ['v2.5.0'];
    expect(releasePlan(cu, 'v2.5.0').hops.map(h => h.release.version)).toEqual(['v2.5.0']);
  });

  it('says so when the operator has no way there, or the release is not offered', () => {
    const cu = clusterUpgrade();
    cu.status!.availableReleases!.find(r => r.version === 'v2.7.0')!.path = [];
    expect(releasePlan(cu, 'v2.7.0').error).toMatch(/no way from v2.4.0 to v2.7.0/);
    expect(releasePlan(cu, 'v2.9.0').error).toMatch(/not among/);
  });

  it('compares with the current release and classifies hops like hop_kind', () => {
    expect(hopChanges({ kubernetes: '1.35.10' }, { kubernetes: 'v1.35.10' })).toEqual([]);
    expect(hopKind('v2.4.0', 'v2.4.1')).toBe('patch');
    expect(hopKind('v2.4.1', 'v2.5.0')).toBe('minor');
    expect(availableReleases('v2.6.0').map(r => r.path)).toEqual([['v2.7.0']]);
  });
});

describe('durations', () => {
  const now = Date.parse('2026-11-17T10:06:00Z');

  it('measures finished and running hops and nodes', () => {
    const cu = clusterUpgradeInProgress();
    const [done, running] = cu.status!.path!;
    expect(formatSpan(span(done.startedAt, done.completedAt, now))).toBe('took 27 min');
    expect(formatSpan(span(running.startedAt, running.completedAt, now))).toBe(
      'running for 36 min'
    );
    expect(span(undefined, undefined, now)).toBeNull();
    expect(formatSpan(null)).toBeUndefined();
  });

  // gpillon/k4all#207: k4all-operator does not always write completedAt.
  it('runs a node only while it drains or upgrades', () => {
    const startedAt = '2026-11-17T10:00:00Z';
    expect(latestHop({ phase: 'Draining', startedAt }, now)).toBe('running for 6 min');
    expect(latestHop({ phase: 'Upgrading', startedAt }, now)).toBe('running for 6 min');
    for (const phase of ['Done', 'Failed', 'Pending', 'Idle', '']) {
      expect(latestHop({ phase, startedAt }, now)).toBeUndefined();
    }
  });

  it('measures a node with both timestamps whatever its phase, and none without a start', () => {
    const times = { startedAt: '2026-11-17T09:30:00Z', completedAt: '2026-11-17T09:41:00Z' };
    for (const phase of ['Done', 'Failed', 'Pending', 'Upgrading']) {
      expect(latestHop({ phase, ...times }, now)).toBe('took 11 min');
    }
    expect(latestHop({ phase: 'Draining' }, now)).toBeUndefined();
    expect(latestHop({ phase: 'Done', completedAt: times.completedAt }, now)).toBeUndefined();
  });
});

describe('spec writes', () => {
  it('starts an upgrade: target set, a leftover pause lifted, guarded by generation', () => {
    const cu = clusterUpgrade({ spec: { paused: true, drain: { timeoutMinutes: 30 } } });
    const ops = intentOps(cu, { kind: 'start', target: '2.7.0' });
    expect(ops[0]).toEqual({ op: 'test', path: '/metadata/generation', value: 1 });
    const after = applyOps(cu, ops);
    expect(after.spec).toEqual({ targetRelease: 'v2.7.0', drain: { timeoutMinutes: 30 } });
  });

  it('carries drain options chosen in the review', () => {
    const spec = desiredSpec(clusterUpgrade(), {
      kind: 'start',
      target: 'v2.5.0',
      drain: { timeoutMinutes: 10, continueOnTimeout: true },
    });
    expect(spec.drain).toEqual({ timeoutMinutes: 10, continueOnTimeout: true });
  });

  it('pauses, resumes and stops', () => {
    const cu = clusterUpgradeInProgress();
    expect(desiredSpec(cu, { kind: 'pause' }).paused).toBe(true);
    const paused = { ...cu, spec: { ...cu.spec, paused: true } };
    expect(desiredSpec(paused, { kind: 'resume' }).paused).toBeUndefined();
    expect(desiredSpec(paused, { kind: 'stop' })).toEqual({ drain: { timeoutMinutes: 30 } });
    expect(intentOps(cu, { kind: 'resume' })).toEqual([]); // nothing to change
  });

  it('works on an object without a spec', () => {
    const cu = clusterUpgrade({ spec: undefined });
    expect(applyOps(cu, intentOps(cu, { kind: 'pause' })).spec).toEqual({ paused: true });
  });

  it('saves settings, with the default graph written as empty', () => {
    const cu = clusterUpgrade({ spec: { graphUrl: 'https://lab/graph.json' } });
    const spec = desiredSpec(cu, {
      kind: 'settings',
      drain: { timeoutMinutes: 45, continueOnTimeout: false },
      graphUrl: 'https://github.com/gpillon/k4all/releases/latest/download/upgrade-graph.json',
    });
    expect(spec).toEqual({ drain: { timeoutMinutes: 45 } });
  });

  it('pre-approves for the release being started, guarded by the generation', () => {
    const cu = clusterUpgradeWithReadiness();
    cu.spec = {
      drain: { timeoutMinutes: 30 },
      approvals: [
        // an answer for an earlier upgrade: kept, the operator ignores it
        { remediation: 'vm-stop-start', target: vmShutdownFinding().object, release: 'v2.4.1' },
      ],
    };
    const report = cu.status!.readiness!;
    const ops = intentOps(cu, {
      kind: 'start',
      target: '2.6.0',
      drain: { confirmDisruptions: true },
      approvals: {
        shown: shownOptions(report),
        answers: [
          { remediation: 'cnpg-add-replica', target: cnpgFinding().object, decision: 'Apply' },
          {
            remediation: 'acknowledge',
            target: barePodFinding().object,
            decision: 'Accept',
            node: 'cp-1',
          },
        ],
      },
    });
    expect(ops[0]).toEqual({ op: 'test', path: '/metadata/generation', value: 1 });
    const spec = applyOps(cu, ops).spec!;
    expect(spec.targetRelease).toBe('v2.6.0');
    expect(spec.drain).toEqual({ timeoutMinutes: 30, confirmDisruptions: true });
    expect(spec.approvals).toEqual([
      { remediation: 'vm-stop-start', target: vmShutdownFinding().object, release: 'v2.4.1' },
      {
        remediation: 'cnpg-add-replica',
        target: cnpgFinding().object,
        decision: 'Apply',
        release: 'v2.6.0',
      },
      {
        remediation: 'acknowledge',
        target: barePodFinding().object,
        decision: 'Accept',
        node: 'cp-1',
        release: 'v2.6.0',
      },
    ]);
    // every approval of the patch names the release being started, not the report's (v2.7.0)
    const added = ops.find(o => o.path === '/spec/approvals') as { value: { release: string }[] };
    expect(added.value.slice(1).map(a => a.release)).toEqual(['v2.6.0', 'v2.6.0']);
  });

  it('removes the approvals when every shown answer is taken back', () => {
    const cu = clusterUpgradeWithReadiness();
    cu.spec = {
      approvals: [
        { remediation: 'cnpg-add-replica', target: cnpgFinding().object, release: 'v2.6.0' },
      ],
    };
    const spec = desiredSpec(cu, {
      kind: 'start',
      target: 'v2.6.0',
      approvals: { shown: shownOptions(cu.status!.readiness), answers: [] },
    });
    expect(spec.approvals).toBeUndefined();
  });

  it('describes approvals and confirmDisruptions for the review', () => {
    const items = describeApprovalChanges(undefined, [
      { remediation: 'vm-stop-start', target: vmShutdownFinding().object, release: 'v2.6.0' },
      {
        remediation: 'acknowledge',
        target: barePodFinding().object,
        decision: 'Accept',
        node: 'cp-1',
        release: 'v2.6.0',
      },
    ]);
    expect(items.map(i => [i.label, i.to, i.severity])).toEqual([
      [
        'Approve Stop the VM cleanly, start it after for VirtualMachine lab/gpu-01 (v2.6.0)',
        'Apply',
        'warning',
      ],
      [
        'Go on without a fix: Go on for Pod default/debug, on cp-1 only (v2.6.0)',
        'Accept',
        'warning',
      ],
    ]);
    expect(
      describeUpgradeChanges({ drain: {} }, { drain: { confirmDisruptions: true } }).map(i => i.key)
    ).toEqual(['spec.drain.confirmDisruptions']);
  });

  it('describes the changes for the review', () => {
    const items = describeUpgradeChanges(
      { paused: true, drain: { timeoutMinutes: 30 } },
      { targetRelease: 'v2.7.0', drain: { timeoutMinutes: 10, continueOnTimeout: true } }
    );
    expect(items.map(i => [i.key, i.severity])).toEqual([
      ['spec.targetRelease', 'danger'],
      ['spec.paused', 'info'],
      ['spec.drain.timeoutMinutes', 'info'],
      ['spec.drain.continueOnTimeout', 'warning'],
    ]);
    expect(describeUpgradeChanges({ targetRelease: 'v2.7.0' }, {})[0].consequence).toMatch(
      /stops after the node in progress/
    );
  });
});
