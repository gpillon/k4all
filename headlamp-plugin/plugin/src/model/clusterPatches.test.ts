/*
 * Cluster patches (gpillon/k4all#300): releases that change the cluster's
 * components with no OS image. The plan, the view, the cluster step and the
 * readiness report, and that an operator without the fields (before v0.8.0)
 * is read as before.
 */

import {
  cephNotHealthyFinding,
  clusterPatchInfo,
  clusterUpgrade,
  clusterUpgradeAtClusterStep,
  clusterUpgradeInProgress,
  clusterUpgradeOnClusterPatch,
  clusterUpgradeToClusterPatch,
  clusterUpgradeWithReadiness,
  cnpgFinding,
  node,
} from './fixtures';
import { findingAdvice, readinessView } from './readiness';
import { ClusterUpgradeObject, Finding, ReadinessReport } from './types';
import {
  activeClusterPatch,
  clusterStep,
  clusterStepGuidance,
  describeUpgradeChanges,
  isClusterOnly,
  nodeHops,
  releasePlan,
  shownNodePhase,
  upgradeView,
} from './upgrades';

const PREFIX = 'k4all.magesgate.com/';

describe('releasePlan with cluster patches', () => {
  it('ends a path with the cluster step, which is no hop of the nodes', () => {
    const plan = releasePlan(clusterUpgradeToClusterPatch(), 'v2.8.1');
    expect(plan.hops.map(h => [h.from, h.release.version, h.clusterPatch])).toEqual([
      ['v2.7.8', 'v2.8.0', false],
      ['v2.8.0', 'v2.8.1', true],
    ]);
    expect(nodeHops(plan).map(h => h.release.version)).toEqual(['v2.8.0']);
    expect(isClusterOnly(plan)).toBe(false);
  });

  it("starts a cluster patch from the cluster's release and a hop from the nodes'", () => {
    const cu = clusterUpgradeOnClusterPatch();
    const patch = releasePlan(cu, 'v2.8.2');
    expect(patch.hops[0].from).toBe('v2.8.1');
    expect(isClusterOnly(patch)).toBe(true);
    const hop = releasePlan(cu, 'v2.8.3');
    expect(hop.hops[0].from).toBe('v2.8.0');
    expect(isClusterOnly(hop)).toBe(false);
  });

  it('is not cluster only without a path', () => {
    const cu = clusterUpgradeOnClusterPatch();
    expect(isClusterOnly(releasePlan(cu, 'v9.9.9'))).toBe(false);
    expect(isClusterOnly(null)).toBe(false);
  });

  it('gives the same answers with fields it does not know (R-3)', () => {
    const plain = clusterUpgradeToClusterPatch();
    const extended = clusterUpgradeToClusterPatch();
    const strange = { track: 'cluster', promotedAt: '2027-01-16', bumps: [{ to: 'v0.8.1' }] };
    extended.status!.availableReleases = extended.status!.availableReleases!.map(r => ({
      ...r,
      ...strange,
    }));
    const shape = (cu: ClusterUpgradeObject) =>
      releasePlan(cu, 'v2.8.1').hops.map(h => [h.from, h.kind, h.clusterPatch, h.changes]);
    expect(shape(extended)).toEqual(shape(plain));
    const { latest, available, ...rest } = upgradeView(extended);
    expect(latest?.version).toBe('v2.8.1');
    expect(available).toHaveLength(2);
    expect(upgradeView(plain)).toMatchObject(rest);
  });

  it('describes the start of a cluster patch without a reboot', () => {
    const cu = clusterUpgradeOnClusterPatch();
    const [alone] = describeUpgradeChanges(
      {},
      { targetRelease: 'v2.8.2' },
      releasePlan(cu, 'v2.8.2')
    );
    expect(alone.severity).toBe('warning');
    expect(alone.consequence).toMatch(/no node drains or reboots/);
    const [mixed] = describeUpgradeChanges(
      {},
      { targetRelease: 'v2.8.1' },
      releasePlan(clusterUpgradeToClusterPatch(), 'v2.8.1')
    );
    expect(mixed.severity).toBe('danger');
    expect(mixed.consequence).toMatch(/reboots once per hop\. The cluster patch at the end/);
  });
});

describe("the cluster's release and the nodes'", () => {
  it('names the nodes release only when it differs', () => {
    const view = upgradeView(clusterUpgradeOnClusterPatch());
    expect(view).toMatchObject({ current: 'v2.8.1', nodeRelease: 'v2.8.0' });
    expect(upgradeView(clusterUpgradeToClusterPatch()).nodeRelease).toBeUndefined();
    expect(upgradeView(clusterUpgrade()).nodeRelease).toBeUndefined();
  });

  it('is up to date on a cluster patch with nothing ahead', () => {
    const cu = clusterUpgradeOnClusterPatch();
    cu.status!.availableReleases = [];
    expect(upgradeView(cu).stage).toBe('upToDate');
  });

  it('shows Done for a node that ran every hop of a path to a cluster patch', () => {
    const cu = clusterUpgradeAtClusterStep();
    cu.status!.phase = 'Succeeded';
    cu.status!.currentHop = undefined;
    cu.status!.path![1].phase = 'Done';
    expect(shownNodePhase(cu.status!.nodes![0], cu)).toBe('Done');
    // A cluster patch alone: no node took part.
    cu.status!.path = [cu.status!.path![1]];
    expect(shownNodePhase(cu.status!.nodes![0], cu)).toBeUndefined();
  });
});

describe('clusterStep', () => {
  it('is there only while the next step is a cluster patch', () => {
    expect(activeClusterPatch(clusterUpgradeAtClusterStep())).toBe('v2.8.1');
    expect(clusterStep(clusterUpgradeInProgress())).toBeNull();
    expect(clusterStep(clusterUpgradeOnClusterPatch())).toBeNull();
    const hopping = clusterUpgradeAtClusterStep();
    hopping.status!.path![0].phase = 'InProgress';
    hopping.status!.path![1].phase = 'Pending';
    expect(clusterStep(hopping)).toBeNull();
    const stopped = clusterUpgradeAtClusterStep();
    delete stopped.spec!.targetRelease;
    expect(clusterStep(stopped)).toBeNull();
  });

  it('waits with the reason of the operator, not as a failure', () => {
    const cu = clusterUpgradeAtClusterStep({}, 'a CNI switch is in work (node w-1)');
    expect(clusterStep(cu)).toEqual({
      release: 'v2.8.1',
      node: 'cp-1',
      state: 'waiting',
      message: 'a CNI switch is in work (node w-1)',
    });
    expect(clusterStepGuidance(cu, clusterStep(cu)!)).toEqual([]);
    expect(upgradeView(cu)).toMatchObject({
      stage: 'progressing',
      tone: 'warning',
      busy: false,
      label: 'Cluster patch waits',
    });
    // The Blocked condition says it best.
    cu.status!.conditions!.push({
      type: 'Blocked',
      status: 'True',
      reason: 'Waiting',
      message: 'node w-1 is being changed',
    });
    expect(clusterStep(cu)!.message).toBe('node w-1 is being changed');
  });

  it('prefers what the asked node says of its wait', () => {
    const cu = clusterUpgradeAtClusterStep({}, 'asked cp-1');
    const asked = node('cp-1', {
      annotations: {
        [`${PREFIX}upgrade-target`]: 'v2.8.1',
        [`${PREFIX}upgrade-message`]: 'cannot fetch the upgrade graph',
      },
    });
    expect(clusterStep(cu, [asked])).toMatchObject({
      state: 'waiting',
      message: 'cannot fetch the upgrade graph',
    });
  });

  it('reads the phase from the Node when the status does not have it', () => {
    const cu = clusterUpgradeAtClusterStep();
    const n = node('cp-1', {
      annotations: {
        [`${PREFIX}upgrade-phase`]: 'SYNC',
        [`${PREFIX}upgrade-message`]: 'waiting for cilium',
      },
    });
    expect(clusterStep(cu, [n])).toMatchObject({ state: 'syncing', message: 'waiting for cilium' });
  });

  it('tells a held sync from a refused request, each with what to do', () => {
    const held = clusterUpgradeAtClusterStep({
      hostPhase: 'HOLD',
      reason: 'HostHold',
      message: 'components not ready after 30 minutes',
    });
    const h = clusterStep(held)!;
    expect(h.state).toBe('held');
    const [g] = clusterStepGuidance(held, h);
    expect(g.text).toMatch(/components not ready after 30 minutes/);
    expect(g.text).toMatch(/nothing is rolled back/);
    expect(g.commands.map(c => c.command)).toEqual([
      'sudo k4all-upgrade status',
      'sudo k4all-upgrade clear-hold && sudo k4all-upgrade resume',
    ]);
    expect(g.retry).toBe(false);

    const refused = clusterUpgradeAtClusterStep({
      hostPhase: 'HOLD',
      reason: 'TargetRejected',
      message: 'v2.8.1 is blocked',
    });
    const r = clusterStep(refused)!;
    expect(r.state).toBe('rejected');
    const [rg] = clusterStepGuidance(refused, r);
    expect(rg.title).toBe('cp-1 refused the cluster patch v2.8.1');
    expect(rg.text).toMatch(/Nothing changed/);
    expect(rg.commands.map(c => c.command)).toEqual(['sudo k4all-upgrade plan']);
  });

  it('keeps the Retry of a fix that could not be put back', () => {
    const cu = clusterUpgradeAtClusterStep();
    cu.status!.nodes![2].reason = 'RestoreFailed';
    const [g] = clusterStepGuidance(cu, clusterStep(cu)!);
    expect(g).toMatchObject({ node: 'w-1', retry: true });
    expect(g.text).toMatch(/the cluster patch does not start/);
  });

  it('counts as one step: nodes that hopped are not done with it', () => {
    const view = upgradeView(clusterUpgradeAtClusterStep({ hostPhase: 'SYNC' }));
    expect(view).toMatchObject({ clusterStep: 'v2.8.1', nodesDone: 0, label: 'Upgrading' });
    expect(view.progress).toBeCloseTo(3 / 4); // three node hops of three, and the sync
  });

  it('is pausing while the sync runs, paused before it', () => {
    const syncing = clusterUpgradeAtClusterStep({ hostPhase: 'SYNC' });
    syncing.spec!.paused = true;
    expect(upgradeView(syncing).stage).toBe('pausing');
    const waiting = clusterUpgradeAtClusterStep();
    waiting.spec!.paused = true;
    expect(upgradeView(waiting).stage).toBe('paused');
  });
});

describe('the readiness report for a cluster patch alone', () => {
  const pool: Finding = {
    severity: 'Disrupts',
    kind: 'CephNoRedundancy',
    object: { group: 'ceph.rook.io', kind: 'CephBlockPool', namespace: 'rook-ceph', name: 'p' },
  };

  it('has the findings of the cluster only, also from a report for another release', () => {
    const report = clusterUpgradeWithReadiness().status!.readiness!;
    report.cluster = [cephNotHealthyFinding(), pool];
    const view = readinessView(report, { release: 'v2.8.2', clusterOnly: true });
    expect(view.nodes).toEqual([]);
    expect(view.cluster.map(f => f.kind)).toEqual(['CephNotHealthy', 'CephNoRedundancy']);
    expect(view.report.summary).toEqual({ blocks: 1, disrupts: 1, info: 0 });
    expect(view.headline).toBe('1 thing will stop the upgrade, 1 disruption');
    expect(view.perHop).toBe(false);
  });

  it("keeps the operator's sentence about this cluster patch", () => {
    const report: ReadinessReport = {
      release: 'v2.8.2',
      hops: 0,
      message: 'Nothing waits',
      cluster: [],
    };
    const headline = (r: ReadinessReport) =>
      readinessView(r, { release: 'v2.8.2', clusterOnly: true }).headline;
    expect(headline(report)).toBe('Nothing waits');
    expect(headline({ ...report, nodes: [{ name: 'cp-1', findings: [cnpgFinding()] }] })).toBe(
      'Nothing stops or disrupts the upgrade'
    );
  });

  it('does not speak of a reboot', () => {
    for (const f of [pool, { ...pool, kind: 'CephBelowMinSize' }, cephNotHealthyFinding()]) {
      const text = findingAdvice(f, undefined, true).advice!;
      expect(text).toMatch(/restart/);
      expect(text).not.toMatch(/for the reboot|drained/);
      expect(findingAdvice(f).advice).not.toBe(text);
    }
  });
});

describe('an operator before v0.8.0', () => {
  it('has no cluster step and keeps every hop a hop', () => {
    const cu = clusterUpgrade();
    const plan = releasePlan(cu, 'v2.7.0');
    expect(nodeHops(plan)).toHaveLength(4);
    expect(plan.hops.every(h => !h.clusterPatch)).toBe(true);
    expect(plan.hops[0].from).toBe('v2.4.0');
    const view = upgradeView(clusterUpgradeInProgress());
    expect(view.clusterStep).toBeUndefined();
    expect(view.progress).toBeCloseTo(4 / 9);
  });

  it('reads a cluster patch without the flag as the patch it says it is', () => {
    const cu = clusterUpgradeOnClusterPatch();
    cu.status!.availableReleases = [{ ...clusterPatchInfo('v2.8.2'), clusterPatch: undefined }];
    expect(isClusterOnly(releasePlan(cu, 'v2.8.2'))).toBe(false);
  });
});
