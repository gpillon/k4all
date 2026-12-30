/*
 * Rendering tests of upgrade readiness (k4all-operator v0.7.0): a finding of
 * every kind of the seed set and an unknown one, "Before you upgrade" with
 * nothing, with what blocks and over several hops, Check again, the
 * pre-approve step of the start review (its answers, Approve all safe
 * fixes), the live blockers (Apply fix, Accept with its confirmation), every
 * node reason, "What k4all changed" (Put back now after its confirmation),
 * and the whole page as a viewer and with an operator before v0.7.0. A fix
 * that failed (Retry, another fix instead, Accept), and answers given for
 * another release (named, never shown as approved).
 */

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import React from 'react';
import { vi } from 'vitest';
import { useHeadlampNode } from '../../api/clusterObjects';
import {
  useCanPatchClusterUpgrade,
  useClusterUpgrade,
  useClusterUpgradeServed,
  useK4allData,
  useNow,
} from '../../api/hooks';
import {
  barePodFinding,
  cephNotHealthyFinding,
  clusterConfigV270,
  clusterUpgradeBlocked,
  clusterUpgradeFixFailed,
  clusterUpgradeInProgress,
  clusterUpgradeRetryWaits,
  clusterUpgradeWithReadiness,
  cnpgFinding,
  lostVmFinding,
  node,
  pdbFinding,
  releaseManifestV270,
  releaseManifestV272,
  remediationFailedFinding,
  SEED_FINDING_KINDS as SEED_KINDS,
  vmShutdownFinding,
} from '../../model/fixtures';
import { readinessView } from '../../model/readiness';
import { ClusterUpgradeObject, Finding, NodeLike, NodeUpgradeReason } from '../../model/types';
import { describeUpgradeChanges, desiredSpec, intentOps, upgradeView } from '../../model/upgrades';
import { FindingView, NodeBlockers, ReadinessPanel, RemediationsTable } from './readiness';
import { UpgradeProgressPanel } from './UpgradeProgress';
import { UpgradeReviewDialog } from './UpgradeReviewDialog';
import { UpgradesPage } from './UpgradesPage';
import { ReviewIntent, UpgradeFlow, useUpgradeFlow } from './useUpgradeFlow';

vi.mock('@iconify/react', () => ({ Icon: () => null }));
vi.mock('@kinvolk/headlamp-plugin/lib/CommonComponents', () => ({
  Link: (props: { children: React.ReactNode }) => <a href="#node">{props.children}</a>,
}));
vi.mock('@kinvolk/headlamp-plugin/lib', () => ({
  Router: { createRouteURL: (name: string) => `/c/main/${name}` },
  Utils: { timeAgo: () => '1 min' },
}));
vi.mock('../../api/hooks', () => ({
  useCanPatchClusterUpgrade: vi.fn(),
  useClusterUpgrade: vi.fn(),
  useClusterUpgradeServed: vi.fn(),
  useK4allData: vi.fn(),
  useNow: vi.fn(),
}));
vi.mock('../../api/clusterObjects', () => ({ useHeadlampNode: vi.fn() }));
vi.mock('../../api/k4allApi', () => ({}));
vi.mock('./useUpgradeFlow', () => ({ useUpgradeFlow: vi.fn() }));
vi.mock('../../api/live', () => ({
  useLiveStatus: () => ({
    updatedAt: null,
    down: false,
    downSince: null,
    intervalMs: 60000,
    refresh: () => undefined,
  }),
}));

const NOW = Date.parse('2026-11-17T10:06:00Z');

function nodes(): NodeLike[] {
  return [
    node('cp-1', { annotations: { 'k4all.magesgate.com/node-type': 'bootstrap' } }),
    node('cp-2', { annotations: { 'k4all.magesgate.com/node-type': 'control' } }),
    node('w-1', { labels: {}, annotations: { 'k4all.magesgate.com/node-type': 'worker' } }),
  ];
}

function flowStub(phase: UpgradeFlow['phase'] = { kind: 'idle' }): UpgradeFlow {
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

/** The labels of the buttons that write: none of them for a viewer. */
const WRITE_BUTTON =
  /^(Check again|Check now|Checking…|Apply fix|Accept|Put back now|Approve all safe fixes|Retry|Pre-approve)/;

function writeButtons(container: HTMLElement = document.body): string[] {
  return within(container)
    .queryAllByRole('button')
    .map(b => b.getAttribute('aria-label') || b.textContent || '')
    .filter(name => WRITE_BUTTON.test(name));
}

describe('FindingView', () => {
  it.each(SEED_KINDS)('shows a %s finding with its label, kind, object and message', kind => {
    const f: Finding = {
      severity: kind === 'CNPGSingleInstance' ? 'Blocks' : 'Disrupts',
      kind,
      object: { kind: 'Pod', namespace: 'shop', name: 'web-1' },
      message: `the operator's words about ${kind}`,
    };
    render(<FindingView finding={f} node="w-1" controls={{ kind: 'view' }} />);
    const group = screen.getByRole('group', { name: `${kind} Pod shop/web-1` });
    expect(within(group).getByText(kind)).toBeTruthy();
    expect(within(group).getByText(`the operator's words about ${kind}`)).toBeTruthy();
    expect(within(group).getByText('Pod shop/web-1')).toBeTruthy();
  });

  it('shows a kind it does not know with its severity, kind and message', () => {
    render(
      <FindingView
        finding={{
          severity: 'Blocks',
          kind: 'KafkaMinISR',
          object: { group: 'kafka.strimzi.io', kind: 'KafkaTopic', namespace: 'k', name: 'orders' },
          message: 'min.insync.replicas equals the replicas',
        }}
        node="w-1"
        controls={{ kind: 'view' }}
      />
    );
    expect(screen.getByText('KafkaMinISR')).toBeTruthy();
    expect(screen.getByText('Blocks: stops the drain')).toBeTruthy();
    expect(screen.getByText('min.insync.replicas equals the replicas')).toBeTruthy();
    expect(screen.getByText(/A finding kind this addon does not know/)).toBeTruthy();
  });

  it('shows the risk, mode and summary of each fix, and that auto needs no answer', () => {
    const f = cnpgFinding();
    f.remediations![1].mode = 'auto';
    f.remediations![2].mode = 'off';
    render(<FindingView finding={f} node="cp-1" controls={{ kind: 'view' }} />);
    expect(screen.getByText('CloudNativePG: no budget for the hop')).toBeTruthy();
    expect(screen.getAllByText('downtime')).toHaveLength(2);
    expect(screen.getByText('no downtime')).toBeTruthy();
    expect(screen.getByText('k4all does it by itself')).toBeTruthy();
    expect(screen.getByText(/off in Settings → Upgrades: reported only/)).toBeTruthy();
    expect(screen.getByText(/instances 1 -> 2 before the hop/)).toBeTruthy();
  });
});

describe('ReadinessPanel (Before you upgrade)', () => {
  it('says nothing is in the way when no node has a finding', () => {
    const view = readinessView({
      checkedAt: '2026-11-17T10:00:00Z',
      release: 'v2.5.0',
      hops: 1,
      summary: {},
      nodes: [{ name: 'cp-1', findings: [] }],
    });
    render(<ReadinessPanel view={view} now={NOW} checking={false} />);
    expect(screen.getByText('Nothing stops or disrupts the upgrade')).toBeTruthy();
    expect(screen.getByText(/checked 6 min ago/)).toBeTruthy();
    expect(screen.getByText(/without dry-run evictions/)).toBeTruthy();
    expect(screen.getByText(/move everything with at most a restart/)).toBeTruthy();
    expect(screen.queryByText(/per hop/)).toBeNull();
  });

  it('says "No release ahead", not a blank release, for a check with no release', () => {
    const view = readinessView({
      checkedAt: '2026-11-17T10:00:00Z',
      release: '',
      hops: 1,
      summary: {},
      nodes: [{ name: 'cp-1', findings: [] }],
    });
    render(<ReadinessPanel view={view} now={NOW} checking={false} />);
    expect(screen.getByText(/^No release ahead/)).toBeTruthy();
    expect(screen.getByText(/checked 6 min ago/)).toBeTruthy();
    expect(screen.queryByText(/^For /)).toBeNull();
  });

  it('puts what blocks first, folds what only informs, counts what was left out', () => {
    const report = clusterUpgradeWithReadiness().status!.readiness!;
    report.hops = 1;
    render(<ReadinessPanel view={readinessView(report)} now={NOW} checking={false} />);
    expect(
      screen.getByText(
        '1 thing will stop the upgrade; 2 VMs will shut down per hop, 1 of them until their node is back'
      )
    ).toBeTruthy();
    const cp1 = screen.getByRole('region', { name: 'Readiness of cp-1' });
    const groups = within(cp1).getAllByRole('group');
    expect(groups[0].getAttribute('aria-label')).toBe('CNPGSingleInstance Cluster db/app-pg');
    expect(within(cp1).getByText('2 things to know')).toBeTruthy();
    expect(screen.getByText(/2 more findings left out of the report/)).toBeTruthy();
    // view only: no fix controls
    expect(writeButtons()).toEqual([]);
  });

  it('says the counts are per hop over several hops', () => {
    const report = clusterUpgradeWithReadiness().status!.readiness!;
    const { unmount } = render(
      <ReadinessPanel view={readinessView(report)} now={NOW} checking={false} />
    );
    // the operator's sentence says it once
    expect(screen.getAllByText(/per hop/)).toHaveLength(1);
    expect(screen.getByText(/in 4 hops: every hop drains and reboots every node/)).toBeTruthy();
    expect(screen.getByText(/with dry-run evictions/)).toBeTruthy();
    unmount();
    // a sentence built from the counts says it too
    delete report.message;
    render(<ReadinessPanel view={readinessView(report)} now={NOW} checking={false} />);
    expect(screen.getByText(/, per hop$/)).toBeTruthy();
  });

  it('asks for a new check, and shows checking meanwhile', () => {
    const onCheck = vi.fn();
    const view = readinessView(clusterUpgradeWithReadiness().status!.readiness!);
    const { rerender } = render(
      <ReadinessPanel view={view} now={NOW} checking={false} onCheck={onCheck} />
    );
    fireEvent.click(screen.getByRole('button', { name: 'Check again' }));
    expect(onCheck).toHaveBeenCalledTimes(1);
    rerender(<ReadinessPanel view={view} now={NOW} checking onCheck={onCheck} />);
    expect((screen.getByRole('button', { name: 'Checking…' }) as HTMLButtonElement).disabled).toBe(
      true
    );
  });

  it('warns on the node that runs this page, and how to follow from kubectl', () => {
    const view = readinessView(clusterUpgradeWithReadiness().status!.readiness!, {
      headlampNode: 'cp-2',
    });
    render(<ReadinessPanel view={view} now={NOW} checking={false} />);
    const cp2 = screen.getByRole('region', { name: 'Readiness of cp-2' });
    expect(within(cp2).getByText('This page runs on cp-2')).toBeTruthy();
    expect(within(cp2).getByText('kubectl get clusterupgrade k4all -w')).toBeTruthy();
    expect(
      within(cp2).getByText('kubectl get events --field-selector involvedObject.name=k4all')
    ).toBeTruthy();
  });
});

function startReview(cu: ClusterUpgradeObject, intent: ReviewIntent): UpgradeFlow {
  const desired = desiredSpec(cu, intent);
  return flowStub({
    kind: 'review',
    data: {
      intent,
      base: cu,
      desired,
      ops: intentOps(cu, intent),
      result: { ...cu, spec: desired },
      items: describeUpgradeChanges(cu.spec ?? {}, desired),
    },
  });
}

describe('UpgradeReviewDialog: Before you upgrade, then the plan', { timeout: 20000 }, () => {
  it('turns the chosen fixes into approvals for the release being started', () => {
    const cu = clusterUpgradeWithReadiness();
    const flow = startReview(cu, { kind: 'start', target: 'v2.7.0' });
    render(
      <UpgradeReviewDialog flow={flow} nodes={nodes()} nodeConfigs={[]} readiness now={NOW} />
    );
    const answer = screen.getByRole('radiogroup', { name: 'Answer for Cluster db/app-pg on cp-1' });
    expect(
      (within(answer).getByRole('radio', { name: 'Fix it myself' }) as HTMLInputElement).checked
    ).toBe(true);
    fireEvent.click(within(answer).getByRole('radio', { name: /CloudNativePG: a replica first/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Check again with these options' }));
    const intent = vi.mocked(flow.review).mock.calls[0][0] as Extract<
      ReviewIntent,
      { kind: 'start' }
    >;
    expect(intent.approvals?.answers).toEqual([
      { remediation: 'cnpg-add-replica', target: cnpgFinding().object, decision: 'Apply' },
    ]);
    // the next dry run writes it with the release being started
    const ops = intentOps(cu, intent);
    expect(ops[0]).toEqual({ op: 'test', path: '/metadata/generation', value: 1 });
    expect(ops).toContainEqual({
      op: 'add',
      path: '/spec/approvals',
      value: [
        {
          remediation: 'cnpg-add-replica',
          target: cnpgFinding().object,
          decision: 'Apply',
          release: 'v2.7.0',
        },
      ],
    });
  });

  it('approves all safe fixes: only those without downtime', () => {
    const cu = clusterUpgradeWithReadiness();
    const flow = startReview(cu, { kind: 'start', target: 'v2.7.0' });
    render(
      <UpgradeReviewDialog flow={flow} nodes={nodes()} nodeConfigs={[]} readiness now={NOW} />
    );
    fireEvent.click(screen.getByRole('button', { name: 'Approve all safe fixes' }));
    expect(
      (screen.getByRole('radio', { name: /CloudNativePG: a replica first/ }) as HTMLInputElement)
        .checked
    ).toBe(true);
    const cp2 = screen.getByRole('region', { name: 'Readiness of cp-2' });
    const boxes = within(cp2).getAllByRole('checkbox') as HTMLInputElement[];
    const byLabel = (re: RegExp) =>
      boxes.find(b => re.test(b.closest('label')?.textContent ?? ''))!;
    expect(byLabel(/Move the VM live first/).checked).toBe(true);
    expect(byLabel(/Stop the VM cleanly/).checked).toBe(false);
    expect(byLabel(/Accept: the disruption happens/).checked).toBe(false);
    const cp1 = screen.getByRole('region', { name: 'Readiness of cp-1' });
    for (const b of within(cp1).getAllByRole('checkbox') as HTMLInputElement[]) {
      expect(b.checked).toBe(false); // gpu-01 only stops with downtime; cache-0 only accepts
    }
  });

  it('says when the report is for another release', () => {
    const cu = clusterUpgradeWithReadiness();
    const flow = startReview(cu, { kind: 'start', target: 'v2.5.0' });
    render(
      <UpgradeReviewDialog flow={flow} nodes={nodes()} nodeConfigs={[]} readiness now={NOW} />
    );
    expect(screen.getByText(/This report is for v2.7.0, not v2.5.0/)).toBeTruthy();
  });

  it('has no first step without the capability', () => {
    const cu = clusterUpgradeWithReadiness();
    const flow = startReview(cu, { kind: 'start', target: 'v2.7.0' });
    render(<UpgradeReviewDialog flow={flow} nodes={nodes()} nodeConfigs={[]} now={NOW} />);
    expect(screen.queryByText('Before you upgrade')).toBeNull();
    expect(screen.queryByRole('checkbox', { name: 'Ask also for disruptions' })).toBeNull();
  });
});

describe('live blockers', { timeout: 20000 }, () => {
  function renderBlocked(flow = flowStub(), canPatch = true, readiness = true) {
    const cu = clusterUpgradeBlocked();
    render(
      <UpgradeProgressPanel
        cu={cu}
        view={upgradeView(cu)}
        nodes={nodes()}
        flow={flow}
        canPatch={canPatch}
        now={NOW}
        readiness={readiness}
      />
    );
    return flow;
  }

  it('Apply fix adds one approval', () => {
    const flow = renderBlocked();
    const held = screen.getByRole('region', { name: 'What holds cp-2' });
    expect(within(held).getByText('cp-2')).toBeTruthy();
    fireEvent.click(
      within(held).getByRole('button', {
        name: 'Apply fix cnpg-disable-pdb for Cluster db/app-pg',
      })
    );
    expect(flow.approve).toHaveBeenCalledTimes(1);
    expect(flow.approve).toHaveBeenCalledWith({
      remediation: 'cnpg-disable-pdb',
      target: cnpgFinding().object,
      decision: 'Apply',
    });
  });

  it('Accept on what blocks asks first: the node is drained anyway', () => {
    const flow = renderBlocked();
    fireEvent.click(screen.getByRole('button', { name: 'Accept Cluster db/app-pg on cp-2' }));
    expect(flow.approve).not.toHaveBeenCalled();
    const dialog = screen.getByRole('dialog', { name: 'Go on without a fix?' });
    expect(
      within(dialog).getByText(/cordoned and drained anyway, up to the drain timeout/)
    ).toBeTruthy();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Accept and drain' }));
    // Accept is written for the finding's first option, for this node only
    expect(flow.approve).toHaveBeenCalledWith({
      remediation: 'cnpg-disable-pdb',
      target: cnpgFinding().object,
      decision: 'Accept',
      node: 'cp-2',
    });
  });

  it('Accept on a pod that declares no controller says the drain deletes it', () => {
    const flow = renderBlocked();
    fireEvent.click(screen.getByRole('button', { name: 'Accept Pod default/debug on cp-2' }));
    expect(flow.approve).not.toHaveBeenCalled();
    const dialog = screen.getByRole('dialog', { name: 'Go on without a fix?' });
    expect(
      within(dialog).getByText(/the drain deletes Pod default\/debug, and nothing recreates it/)
    ).toBeTruthy();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Accept and drain' }));
    expect(flow.approve).toHaveBeenCalledWith({
      remediation: 'acknowledge',
      target: barePodFinding().object,
      decision: 'Accept',
      node: 'cp-2',
    });
  });

  it('shows an answer already given instead of its button', () => {
    const cu = clusterUpgradeBlocked();
    cu.spec!.approvals = [
      { remediation: 'cnpg-disable-pdb', target: cnpgFinding().object, release: 'v2.6.0' },
    ];
    render(
      <UpgradeProgressPanel
        cu={cu}
        view={upgradeView(cu)}
        nodes={nodes()}
        flow={flowStub()}
        canPatch
        now={NOW}
        readiness
      />
    );
    expect(screen.getByText('approved')).toBeTruthy();
    expect(screen.queryByRole('button', { name: /Apply fix cnpg-disable-pdb/ })).toBeNull();
  });

  it.each(['Applying', 'Applied'])(
    'offers no Accept for a finding whose fix is %s: it says how to take the fix back',
    phase => {
      const cu = clusterUpgradeBlocked();
      const db = cu.status!.nodes!.find(n => n.name === 'cp-2')!.blockers![0];
      db.remediations![0].mode = 'auto';
      const answer = {
        remediation: 'cnpg-disable-pdb',
        target: cnpgFinding().object,
        node: 'cp-2',
      };
      cu.spec!.approvals = [{ ...answer, release: 'v2.6.0', decision: 'Accept' }];
      const record = { ...answer, id: 'rm-1', hop: 'v2.6.0', by: 'auto', phase };
      const show = (records: (typeof record)[]) => {
        cu.status!.remediations = records;
        return (
          <UpgradeProgressPanel
            cu={cu}
            view={upgradeView(cu)}
            nodes={nodes()}
            flow={flowStub()}
            canPatch
            now={NOW}
            readiness
            acceptStopsAuto
          />
        );
      };
      const { rerender } = render(show([record]));
      const card = () => screen.getByRole('group', { name: /Cluster db\/app-pg/ });
      expect(
        within(card()).getByText(/pause the upgrade before the node is cordoned/)
      ).toBeTruthy();
      expect(within(card()).queryByText('accepted')).toBeNull();
      expect(within(card()).queryByRole('button', { name: /^Accept/ })).toBeNull();
      // The finding beside it has no applied fix.
      expect(screen.getByRole('button', { name: 'Accept Pod default/debug on cp-2' })).toBeTruthy();

      // Of another node, or put back: the Accept counts.
      for (const other of [
        { ...record, node: 'cp-1' },
        { ...record, phase: 'Restored' },
      ]) {
        rerender(show([other]));
        expect(within(card()).queryByText(/pause the upgrade/)).toBeNull();
        expect(within(card()).getByText('accepted')).toBeTruthy();
      }
    }
  );

  it('offers the Accept of a finding whose fix in auto is not applied', () => {
    const cu = clusterUpgradeBlocked();
    const cp2 = cu.status!.nodes!.find(n => n.name === 'cp-2')!;
    cp2.blockers![0].remediations![0].mode = 'auto';
    render(
      <UpgradeProgressPanel
        cu={cu}
        view={upgradeView(cu)}
        nodes={nodes()}
        flow={flowStub()}
        canPatch
        now={NOW}
        readiness
        acceptStopsAuto
      />
    );
    expect(screen.getByRole('button', { name: 'Accept Cluster db/app-pg on cp-2' })).toBeTruthy();
    expect(screen.queryByText(/An Accept does not undo it/)).toBeNull();
  });

  it('says that an Accept of an etcd member that is away stops the Kubernetes API', () => {
    const etcd = { kind: 'Pod', namespace: 'kube-system', name: 'etcd-cp-1' };
    const onAnswer = vi.fn();
    render(
      <NodeBlockers
        node="cp-2"
        blockers={[
          {
            severity: 'Blocks',
            kind: 'EtcdMemberAway',
            object: etcd,
            message: 'etcd is not Ready on cp-1',
            remediations: [
              { remediation: 'acknowledge', target: etcd, mode: 'ask', risk: 'Downtime' },
            ],
          },
        ]}
        binding={{ release: 'v2.6.0' }}
        onAnswer={onAnswer}
      />
    );
    expect(
      screen.getByText('go on: the Kubernetes API stops until enough etcd members are back')
    ).toBeTruthy();
    fireEvent.click(
      screen.getByRole('button', { name: 'Accept Pod kube-system/etcd-cp-1 on cp-2' })
    );
    const dialog = screen.getByRole('dialog', { name: 'Go on without a fix?' });
    expect(within(dialog).getByText(/etcd then loses its quorum/)).toBeTruthy();
    expect(within(dialog).queryByText(/stops the drain as it is/)).toBeNull();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Accept and drain' }));
    expect(onAnswer).toHaveBeenCalledWith({
      remediation: 'acknowledge',
      target: etcd,
      decision: 'Accept',
      node: 'cp-2',
    });
  });

  it('says that a VM that nothing makes again is lost, and accepts that one', () => {
    const f = lostVmFinding('u-2');
    const { remediation, target } = f.remediations![0];
    const approvals = [{ remediation, target, decision: 'Accept', uid: 'u-1', release: 'v2.6.0' }];
    const onAnswer = vi.fn();
    render(
      <NodeBlockers
        node="cp-2"
        blockers={[f]}
        onAnswer={onAnswer}
        approvals={approvals}
        binding={{ release: 'v2.6.0' }}
      />
    );
    expect(screen.getByText(/it is for another one, which had this name before/)).toBeTruthy();
    expect(screen.getByText(/the drain would lose it for good/)).toBeTruthy();
    fireEvent.click(
      screen.getByRole('button', { name: 'Accept VirtualMachineInstance default/ci on cp-2' })
    );
    const dialog = screen.getByRole('dialog', { name: 'Go on without a fix?' });
    expect(within(dialog).getByText(/The VM is lost/)).toBeTruthy();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Accept and drain' }));
    expect(onAnswer).toHaveBeenCalledWith({
      remediation,
      target,
      decision: 'Accept',
      node: 'cp-2',
      uid: 'u-2',
    });
  });

  it('asks again for an approval without Accept, and for one older than its pod', () => {
    const cu = clusterUpgradeBlocked();
    const pod = barePodFinding();
    const bare = cu.status!.nodes![1].blockers!.find(b => b.kind === 'BarePod')!;
    const panel = () => (
      <UpgradeProgressPanel
        cu={cu}
        view={upgradeView(cu)}
        nodes={nodes()}
        flow={flowStub()}
        canPatch
        now={NOW}
        readiness
      />
    );
    const card = () => within(screen.getByRole('group', { name: 'BarePod Pod default/debug' }));
    const accept = () => card().queryByRole('button', { name: /^Accept/ });
    const approval = {
      remediation: 'acknowledge',
      target: pod.object,
      release: cu.spec!.targetRelease!,
    };
    cu.spec!.approvals = [approval];
    const { rerender } = render(panel());
    expect(card().getByText(/without the decision Accept/)).toBeTruthy();
    expect(card().queryByText('accepted')).toBeNull();
    expect(accept()).toBeTruthy();

    cu.spec!.approvals = [{ ...approval, decision: 'Accept' }];
    rerender(panel());
    expect(card().getByText('accepted')).toBeTruthy();
    expect(accept()).toBeNull();

    bare.message += '; the Accept of acknowledge is older than this pod: approve it again';
    rerender(panel());
    expect(card().getByText(/is older than this pod/)).toBeTruthy();
    expect(card().queryByText('accepted')).toBeNull();
    expect(accept()).toBeTruthy();
  });

  it('a viewer sees the blockers and no button', () => {
    renderBlocked(flowStub(), false);
    expect(screen.getByRole('region', { name: 'What holds cp-2' })).toBeTruthy();
    expect(writeButtons()).toEqual([]);
  });

  const REASONS: [NodeUpgradeReason, string, string][] = [
    ['HostHold', 'Failed', 'cp-2 is on hold'],
    ['TargetRejected', 'Failed', 'cp-2 refused the hop'],
    ['RollbackRebooted', 'Failed', 'cp-2 rolled back'],
    ['Abandoned', 'Failed', 'The hop was abandoned on cp-2'],
    ['DrainTimeout', 'Failed', 'Draining cp-2 did not finish'],
    ['NodeNotReady', 'Pending', 'Waiting for cp-2 to be Ready'],
    ['DrainBlocked', 'Pending', 'cp-2 cannot be drained'],
    ['WaitingForApproval', 'Pending', 'cp-2 waits for your answer'],
    ['Remediating', 'Pending', 'Applying fixes before the drain of cp-2'],
    ['Restoring', 'Done', 'Putting back what k4all changed for cp-2'],
    ['RestoreFailed', 'Done', 'Putting back a fix failed for cp-2'],
  ];
  it.each(REASONS)('guides a node with reason %s', (reason, phase, title) => {
    const cu = clusterUpgradeBlocked();
    cu.status!.nodes![1] = {
      ...cu.status!.nodes![1],
      phase,
      reason,
      hostPhase: phase === 'Failed' ? 'HOLD' : undefined,
    };
    const flow = flowStub();
    render(
      <UpgradeProgressPanel
        cu={cu}
        view={upgradeView(cu)}
        nodes={nodes()}
        flow={flow}
        canPatch
        now={NOW}
        readiness
      />
    );
    expect(screen.getByText(title)).toBeTruthy();
    const retry = ['Abandoned', 'DrainTimeout', 'RestoreFailed'].includes(reason);
    expect(screen.queryAllByRole('button', { name: 'Retry' }).length > 0).toBe(
      retry && (phase === 'Failed' || reason === 'RestoreFailed')
    );
  });
});

describe('What k4all changed', () => {
  const records = clusterUpgradeBlocked().status!.remediations!;

  it('lists the records, and puts one back after the confirmation', () => {
    const onRestore = vi.fn();
    render(<RemediationsTable records={records} now={NOW} onRestore={onRestore} />);
    const rows = within(screen.getByRole('table', { name: 'What k4all changed' })).getAllByRole(
      'row'
    );
    expect(
      rows.slice(1).map(r =>
        within(r)
          .getAllByRole('cell')
          .slice(0, 5)
          .map(c => c.textContent)
      )
    ).toEqual([
      [
        'VirtualMachine lab/gpu-01',
        'Stop the VM cleanly, start it after',
        'cp-1',
        'v2.5.0',
        'approval',
      ],
      ['VirtualMachine lab/web-01', 'Move the VM live first', 'cp-1', 'v2.5.0', 'auto'],
    ]);
    expect(screen.getByText('set spec.runStrategy Halted (was Always)')).toBeTruthy();
    // a record already put back has no button
    expect(screen.getAllByRole('button', { name: /^Put back/ })).toHaveLength(1);
    fireEvent.click(screen.getByRole('button', { name: 'Put back rm-4c1f9a now' }));
    expect(onRestore).not.toHaveBeenCalled();
    const dialog = screen.getByRole('dialog', { name: 'Put back now?' });
    expect(within(dialog).getByText(/for a node that is not coming back/)).toBeTruthy();
    // on a node not drained yet, the standing approval applies it again at once
    expect(
      within(dialog).getByText(
        /On a node still waiting for its drain, k4all applies the fix again at once while its approval stands/
      )
    ).toBeTruthy();
    expect(within(dialog).getByText('kubectl edit clusterupgrade k4all')).toBeTruthy();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Put back now' }));
    expect(onRestore).toHaveBeenCalledWith(records[0]);
  });

  it('has no button for a viewer', () => {
    render(<RemediationsTable records={records} now={NOW} />);
    expect(writeButtons()).toEqual([]);
  });
});

describe('UpgradesPage', { timeout: 20000 }, () => {
  function renderPage(
    cu: ClusterUpgradeObject,
    opts: { canPatch: boolean; v272: boolean; operator?: string }
  ) {
    const rm = opts.v272 ? releaseManifestV272() : releaseManifestV270();
    if (opts.operator) {
      rm.status!.components!['k4all-operator'].installedVersion = opts.operator;
    }
    vi.mocked(useK4allData).mockReturnValue({
      cc: clusterConfigV270(),
      rm,
      extraClusterConfigs: [],
      nodes: nodes(),
      nodeConfigs: [],
      loading: false,
      crdsMissing: false,
      error: null,
    });
    vi.mocked(useClusterUpgradeServed).mockReturnValue(true);
    vi.mocked(useClusterUpgrade).mockReturnValue({ cu, loading: false, error: null });
    vi.mocked(useCanPatchClusterUpgrade).mockReturnValue(opts.canPatch);
    vi.mocked(useNow).mockReturnValue(NOW);
    vi.mocked(useHeadlampNode).mockReturnValue({ node: 'w-1', denied: false, loading: false });
    const flow = flowStub();
    vi.mocked(useUpgradeFlow).mockReturnValue(flow);
    render(<UpgradesPage />);
    return flow;
  }

  function withReport(cu: ClusterUpgradeObject): ClusterUpgradeObject {
    cu.status!.readiness = clusterUpgradeWithReadiness().status!.readiness;
    return cu;
  }

  it('shows the Blocked condition, the report, the blockers and the records', () => {
    const flow = renderPage(withReport(clusterUpgradeBlocked()), { canPatch: true, v272: true });
    expect(screen.getByText('The next node waits for your answer')).toBeTruthy();
    expect(
      screen.getByText('cp-2 waits for an answer to cnpg-disable-pdb for db/app-pg')
    ).toBeTruthy();
    expect(screen.getByText('Before you upgrade')).toBeTruthy();
    expect(screen.getByRole('region', { name: 'What holds cp-2' })).toBeTruthy();
    expect(screen.getByRole('table', { name: 'What k4all changed' })).toBeTruthy();
    // while an upgrade runs, the report's fixes are answered at once
    const cp1 = screen.getByRole('region', { name: 'Readiness of cp-1' });
    fireEvent.click(
      within(cp1).getByRole('button', {
        name: 'Apply fix vm-stop-start for VirtualMachine lab/gpu-01',
      })
    );
    expect(flow.approve).toHaveBeenCalledWith({
      remediation: 'vm-stop-start',
      target: { group: 'kubevirt.io', kind: 'VirtualMachine', namespace: 'lab', name: 'gpu-01' },
      decision: 'Apply',
    });
    fireEvent.click(screen.getByRole('button', { name: 'Check again' }));
    expect(flow.checkReadiness).toHaveBeenCalled();
  });

  it.each([
    ['v0.8.3', /pause the upgrade before the node is cordoned, accept this finding under/],
    ['v0.8.2', /before the node is cordoned, set the fix to ask in Settings → Upgrades, accept/],
  ])('with operator %s, the report offers no Accept for a fix that is applied', (version, how) => {
    const cu = withReport(clusterUpgradeBlocked());
    const db = cu
      .status!.readiness!.nodes!.find(n => n.name === 'cp-1')!
      .findings!.find(f => f.kind === 'CNPGSingleInstance')!;
    db.remediations![0].mode = 'auto';
    cu.status!.remediations = [
      {
        id: 'rm-1',
        remediation: 'cnpg-disable-pdb',
        target: db.object,
        node: 'cp-1',
        hop: 'v2.5.0',
        by: 'auto',
        phase: 'Applied',
      },
    ];
    renderPage(cu, { canPatch: true, v272: true, operator: version });
    const cp1 = screen.getByRole('region', { name: 'Readiness of cp-1' });
    const card = within(cp1).getByRole('group', { name: 'CNPGSingleInstance Cluster db/app-pg' });
    expect(within(card).queryByRole('button', { name: /^Accept/ })).toBeNull();
    expect(within(card).getByText(how)).toBeTruthy();
    // The same database on the node that waits: no fix is applied for it.
    expect(screen.getByRole('button', { name: 'Accept Cluster db/app-pg on cp-2' })).toBeTruthy();
  });

  it('a viewer sees the report, the blockers and the records, and no button of them', () => {
    renderPage(withReport(clusterUpgradeBlocked()), { canPatch: false, v272: true });
    expect(screen.getByText('Before you upgrade')).toBeTruthy();
    expect(screen.getByRole('region', { name: 'What holds cp-2' })).toBeTruthy();
    expect(screen.getByRole('table', { name: 'What k4all changed' })).toBeTruthy();
    expect(writeButtons()).toEqual([]);
  });

  it("with an older operator: no new panel, no new control, and the drain's text advised", () => {
    const cu = clusterUpgradeInProgress();
    cu.status!.nodes![1] = {
      ...cu.status!.nodes![1],
      phase: 'Pending',
      message:
        'cannot be drained: PDB db/app-pg-primary allows no disruption of pod db/app-pg-1 ' +
        '(a single-instance CloudNativePG cluster? see docs/upgrades.md, Drains that never end); ' +
        'the node is not cordoned',
    };
    delete cu.status!.nodes![1].drainStartedAt;
    renderPage(cu, { canPatch: true, v272: false });
    expect(screen.getByText('cp-2 cannot be drained')).toBeTruthy();
    expect(screen.getByText('kubectl get pdb -n db app-pg-primary -o yaml')).toBeTruthy();
    expect(screen.queryByText('Before you upgrade')).toBeNull();
    expect(screen.queryByText('What k4all changed')).toBeNull();
    expect(writeButtons().filter(b => b !== 'Retry')).toEqual([]);
  });

  it("after an upgrade, the last release's approvals are named in Before you upgrade, not approved", () => {
    const cu = clusterUpgradeWithReadiness();
    cu.status!.phase = 'Succeeded';
    cu.spec = {
      targetRelease: 'v2.4.0',
      approvals: [
        {
          remediation: 'vm-stop-start',
          target: vmShutdownFinding('gpu-01').object,
          release: 'v2.4.0',
        },
        { remediation: 'cnpg-add-replica', target: cnpgFinding().object, release: 'v2.7.0' },
      ],
    };
    renderPage(cu, { canPatch: true, v272: true });
    const cp1 = screen.getByRole('region', { name: 'Readiness of cp-1' });
    // the report is for v2.7.0: only its approval counts
    expect(within(cp1).getByText('approved for v2.4.0, not for this upgrade')).toBeTruthy();
    expect(within(cp1).getAllByText('approved')).toHaveLength(1);
    const cnpg = within(cp1).getByRole('group', { name: 'CNPGSingleInstance Cluster db/app-pg' });
    expect(within(cnpg).getByText('approved')).toBeTruthy();
    // and no note that the report is for another release than the one reached
    expect(screen.queryByText(/This report is for/)).toBeNull();
  });

  it('hides the new controls without the capability, even when the status has the fields', () => {
    renderPage(withReport(clusterUpgradeBlocked()), { canPatch: true, v272: false });
    expect(screen.queryByText('Before you upgrade')).toBeNull();
    expect(screen.queryByRole('region', { name: 'What holds cp-2' })).toBeNull();
    expect(screen.queryByRole('table', { name: 'What k4all changed' })).toBeNull();
    expect(writeButtons()).toEqual([]);
  });
});

describe(
  'the Ceph health gate is no fix (ceph-wait-health, action WaitFor)',
  { timeout: 20000 },
  () => {
    it('a live blocker shows what k4all waits for, with no Apply fix, and an Accept for the node', () => {
      const cu = clusterUpgradeBlocked();
      cu.status!.nodes![1].reason = 'DrainBlocked';
      cu.status!.nodes![1].blockers = [cephNotHealthyFinding()];
      const flow = flowStub();
      render(
        <UpgradeProgressPanel
          cu={cu}
          view={upgradeView(cu)}
          nodes={nodes()}
          flow={flow}
          canPatch
          now={NOW}
          readiness
        />
      );
      const held = screen.getByRole('region', { name: 'What holds cp-2' });
      const note = within(held).getByRole('note', { name: 'k4all waits: ceph-wait-health' });
      expect(note.textContent).toMatch(/wait for ceph to be healthy/);
      expect(note.textContent).toMatch(/never forced/);
      // no fix line: no mode, no risk, no Apply fix
      expect(within(held).queryByRole('button', { name: /^Apply fix/ })).toBeNull();
      expect(within(held).queryByText('ask')).toBeNull();
      expect(within(held).queryByText('no downtime')).toBeNull();
      fireEvent.click(
        within(held).getByRole('button', { name: 'Accept CephCluster rook-ceph/rook-ceph on cp-2' })
      );
      const dialog = screen.getByRole('dialog', { name: 'Go on without a fix?' });
      expect(within(dialog).getByText(/never on HEALTH_ERR/)).toBeTruthy();
      fireEvent.click(within(dialog).getByRole('button', { name: 'Accept and drain' }));
      expect(flow.approve).toHaveBeenCalledWith({
        remediation: 'ceph-wait-health',
        target: cephNotHealthyFinding().object,
        decision: 'Accept',
        node: 'cp-2',
      });
    });

    it('a viewer sees the gate and no button', () => {
      render(
        <FindingView finding={cephNotHealthyFinding()} node="cp-2" controls={{ kind: 'view' }} />
      );
      expect(screen.getByRole('note', { name: 'k4all waits: ceph-wait-health' })).toBeTruthy();
      expect(writeButtons()).toEqual([]);
    });

    it('the start review neither offers it as a fix nor approves it as a safe one', () => {
      const cu = clusterUpgradeWithReadiness();
      cu.status!.readiness!.nodes![1].findings!.unshift(cephNotHealthyFinding());
      const flow = startReview(cu, { kind: 'start', target: 'v2.7.0' });
      render(
        <UpgradeReviewDialog flow={flow} nodes={nodes()} nodeConfigs={[]} readiness now={NOW} />
      );
      const answer = screen.getByRole('radiogroup', {
        name: 'Answer for CephCluster rook-ceph/rook-ceph on cp-2',
      });
      expect(
        within(answer)
          .getAllByRole('radio')
          .map(r => r.closest('label')?.textContent)
      ).toEqual([
        'Fix it myself',
        'Go on: drain this node without waiting for Ceph: only on a warning, never on HEALTH_ERR',
      ]);
      fireEvent.click(screen.getByRole('button', { name: 'Approve all safe fixes' }));
      expect(
        (within(answer).getByRole('radio', { name: 'Fix it myself' }) as HTMLInputElement).checked
      ).toBe(true);
    });
  }
);

describe('a fix that failed (RemediationFailed)', { timeout: 20000 }, () => {
  const DEPLOYMENT = remediationFailedFinding().object;
  const PDB = pdbFinding().object;

  function renderFailed(
    opts: { cu?: ClusterUpgradeObject; canPatch?: boolean; retryRemediation?: boolean } = {}
  ) {
    const cu = opts.cu ?? clusterUpgradeFixFailed();
    const flow = flowStub();
    render(
      <UpgradeProgressPanel
        cu={cu}
        view={upgradeView(cu)}
        nodes={nodes()}
        flow={flow}
        canPatch={opts.canPatch ?? true}
        now={NOW}
        readiness
        retryRemediation={opts.retryRemediation}
      />
    );
    const held = screen.getByRole('region', { name: 'What holds cp-2' });
    const card = within(held).getByRole('group', { name: 'RemediationFailed Deployment shop/web' });
    return { flow, card };
  }

  it('shows the fix marked failed, not approved, with why it failed', () => {
    const { card } = renderFailed();
    expect(within(card).getByText('One replica more')).toBeTruthy();
    expect(within(card).getByText('failed')).toBeTruthy();
    expect(within(card).queryByText('approved')).toBeNull();
    expect(
      within(card).getByText(
        'Failed: not ready after 10 minutes (readyWhen: pdbs.all(b, b.allowed > 0))'
      )
    ).toBeTruthy();
    // the operator's message says the same: not twice
    expect(within(card).queryByText(/^pdb-scale-up failed:/)).toBeNull();
  });

  it('Retry sets the retry annotation', () => {
    const { flow, card } = renderFailed();
    fireEvent.click(
      within(card).getByRole('button', { name: 'Retry fix pdb-scale-up for Deployment shop/web' })
    );
    expect(flow.retry).toHaveBeenCalledWith(
      'Retry requested: k4all-operator applies the failed fix again.'
    );
  });

  it('says a retry was asked while the annotation is there', () => {
    const cu = clusterUpgradeFixFailed();
    cu.metadata.annotations = { 'k4all.magesgate.com/retry': '2026-11-17T10:05:00.000Z' };
    const { card } = renderFailed({ cu });
    expect(within(card).getByText('retry asked')).toBeTruthy();
    expect(within(card).queryByRole('button', { name: /^Retry fix/ })).toBeNull();
  });

  it('says Retry applies every failed fix of the node again (operator v0.7.0)', () => {
    const { card } = renderFailed();
    expect(
      within(card).getByText(
        'Retry applies it again (the retry annotation on the ClusterUpgrade; it also retries a node whose drain failed).'
      )
    ).toBeTruthy();
  });

  // Operator v0.7.1 (gpillon/k4all-operator#100): Retry names the card's record only.
  describe('with an operator that retries one record (v0.7.1)', () => {
    it("Retry asks for the card's record, never the wide retry", () => {
      const { flow, card } = renderFailed({ retryRemediation: true });
      fireEvent.click(
        within(card).getByRole('button', { name: 'Retry fix pdb-scale-up for Deployment shop/web' })
      );
      expect(flow.retryRemediation).toHaveBeenCalledWith('rm-5be03c');
      expect(flow.retry).not.toHaveBeenCalled();
      expect(
        within(card).getByText(
          'Retry applies this fix again, and only this one. If another fix of this node failed ' +
            'too, this one waits until that one is answered. A fix you accepted, or whose ' +
            'finding has another option approved, is not applied again: withdraw that answer first.'
        )
      ).toBeTruthy();
    });

    it('says a retry was asked while the annotation names the record, not the wide one', () => {
      const cu = clusterUpgradeFixFailed();
      cu.metadata.annotations = { 'k4all.magesgate.com/retry': '2026-11-17T10:05:00.000Z' };
      const wide = renderFailed({ cu, retryRemediation: true });
      expect(within(wide.card).queryByText('retry asked')).toBeNull();
      cleanup();
      cu.metadata.annotations = { 'k4all.magesgate.com/retry-remediation': 'rm-1,rm-5be03c' };
      const { card } = renderFailed({ cu, retryRemediation: true });
      expect(within(card).getByText('retry asked')).toBeTruthy();
      expect(within(card).queryByRole('button', { name: /^Retry fix/ })).toBeNull();
    });

    it('offers no Retry when no record of the hop under way matches the card', () => {
      const cu = clusterUpgradeFixFailed();
      cu.status!.remediations = cu.status!.remediations!.map(r =>
        r.id === 'rm-5be03c' ? { ...r, hop: 'v2.4.0' } : r
      );
      const { flow, card } = renderFailed({ cu, retryRemediation: true });
      expect(within(card).queryByRole('button', { name: /^Retry fix/ })).toBeNull();
      expect(
        within(card).getByText(/^No Retry: k4all-operator lists no failed record/)
      ).toBeTruthy();
      expect(flow.retry).not.toHaveBeenCalled();
      // the other answers stay
      expect(within(card).getByRole('group', { name: /^Other fixes for/ })).toBeTruthy();
    });
  });

  it('offers the other fixes of the finding it answered: one instead of the failed one', () => {
    const { flow, card } = renderFailed();
    const others = within(card).getByRole('group', {
      name: 'Other fixes for PodDisruptionBudget shop/web',
    });
    expect(within(others).getByText("Relax the budget for the node's hop")).toBeTruthy();
    expect(within(others).queryByText('One replica more')).toBeNull();
    expect(
      within(card).getByText(/Apply instead withdraws your approval of One replica more/)
    ).toBeTruthy();
    fireEvent.click(
      within(others).getByRole('button', {
        name: 'Apply fix pdb-relax-for-node for PodDisruptionBudget shop/web instead of pdb-scale-up',
      })
    );
    expect(flow.approveInstead).toHaveBeenCalledWith(
      { remediation: 'pdb-scale-up', target: DEPLOYMENT },
      'cp-2',
      { remediation: 'pdb-relax-for-node', target: PDB, decision: 'Apply' }
    );
    expect(flow.approve).not.toHaveBeenCalled();
  });

  it('Accept asks first, then lets the node go without the fix', () => {
    const { flow, card } = renderFailed();
    fireEvent.click(
      within(card).getByRole('button', { name: 'Accept Deployment shop/web on cp-2' })
    );
    expect(flow.approve).not.toHaveBeenCalled();
    const dialog = screen.getByRole('dialog', { name: 'Go on without a fix?' });
    // what the drain meets is the budget the fix was for
    expect(
      within(dialog).getByText(/PodDisruptionBudget shop\/web stops the drain as it is/)
    ).toBeTruthy();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Accept and drain' }));
    expect(flow.approve).toHaveBeenCalledWith({
      remediation: 'pdb-scale-up',
      target: DEPLOYMENT,
      decision: 'Accept',
      node: 'cp-2',
    });
  });

  it('once accepted, says so and offers nothing more', () => {
    const cu = clusterUpgradeFixFailed();
    cu.spec!.approvals!.push({
      remediation: 'pdb-relax-for-node',
      target: PDB,
      decision: 'Accept',
      node: 'cp-2',
      release: 'v2.6.0',
    });
    const { card } = renderFailed({ cu });
    expect(within(card).getByText('accepted')).toBeTruthy();
    expect(within(card).queryByRole('button', { name: /^Accept/ })).toBeNull();
    expect(within(card).queryByRole('button', { name: /instead of/ })).toBeNull();
  });

  it('an approval of the failed fix for another release is not what holds it', () => {
    const cu = clusterUpgradeFixFailed();
    // applied in mode auto; the approval is an earlier release's
    cu.spec!.approvals = [{ ...cu.spec!.approvals![0], release: 'v2.5.0' }];
    const { flow, card } = renderFailed({ cu });
    expect(within(card).queryByText(/Apply instead withdraws/)).toBeNull();
    fireEvent.click(within(card).getByRole('button', { name: /^Apply fix pdb-relax-for-node/ }));
    expect(flow.approveInstead).toHaveBeenCalled();
  });

  it('a viewer sees why and the other fixes, and no button', () => {
    const { card } = renderFailed({ canPatch: false });
    expect(within(card).getByText('failed')).toBeTruthy();
    expect(within(card).getByText(/^Failed: not ready/)).toBeTruthy();
    expect(
      within(card).getByRole('group', { name: 'Other fixes for PodDisruptionBudget shop/web' })
    ).toBeTruthy();
    expect(writeButtons()).toEqual([]);
  });

  it('the node-settings rollout has no retry: Accept, and the finding as it is', () => {
    const hash = '0123456789abcdef';
    const onAnswer = vi.fn();
    const onInstead = vi.fn();
    render(
      <NodeBlockers
        node="cp-2"
        blockers={[remediationFailedFinding()]}
        approvals={[{ remediation: 'pdb-scale-up', target: DEPLOYMENT, settingsHash: hash }]}
        binding={{ settingsHash: hash }}
        onAnswer={onAnswer}
        onInstead={onInstead}
        context={{ records: clusterUpgradeFixFailed().status!.remediations }}
      />
    );
    expect(screen.queryByRole('button', { name: /^Retry/ })).toBeNull();
    expect(
      screen.getByText('The node-settings rollout has no retry: accept, or approve another fix.')
    ).toBeTruthy();
    expect(screen.getByText(/^Failed: not ready/)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Accept Deployment shop/web on cp-2' }));
    fireEvent.click(screen.getByRole('button', { name: 'Accept and drain' }));
    expect(onAnswer).toHaveBeenCalledWith({
      remediation: 'pdb-scale-up',
      target: DEPLOYMENT,
      decision: 'Accept',
      node: 'cp-2',
    });
  });
});

// gpillon/k4all#204: Retry on one of two failed fixes of a node. The
// operator drops the retried record and the fix waits for the other one
// (gpillon/k4all-operator#110): What holds lists it as waiting, without the
// "retry asked" chip, which lasts as long as the annotation (a moment).
describe('a fix that waits for another failed fix', { timeout: 20000 }, () => {
  function renderWaiting(cu: ClusterUpgradeObject = clusterUpgradeRetryWaits(), canPatch = true) {
    render(
      <UpgradeProgressPanel
        cu={cu}
        view={upgradeView(cu)}
        nodes={nodes()}
        flow={flowStub()}
        canPatch={canPatch}
        now={NOW}
        readiness
        retryRemediation
      />
    );
    return screen.getByRole('region', { name: 'What holds cp-2' });
  }

  it('lists the retried fix under What holds as waiting, with what it waits for', () => {
    const held = renderWaiting();
    const card = within(held).getByRole('group', {
      name: 'Waiting fix pdb-scale-up for Deployment shop/web',
    });
    expect(within(card).getByText('An approved fix waits')).toBeTruthy();
    expect(within(card).getByText('PodDisruptionBudget shop/web')).toBeTruthy();
    expect(within(card).getByText('One replica more')).toBeTruthy();
    expect(within(card).getByText('waiting')).toBeTruthy();
    expect(
      within(card).getByText(
        'Not applied yet: it waits until the failed fix One replica more on Deployment shop/api ' +
          'is answered (Retry, Accept, or another fix): k4all-operator applies nothing new for ' +
          'cp-2 while something holds it.'
      )
    ).toBeTruthy();
    // what it waits for keeps its card, with Retry
    const failed = within(held).getByRole('group', {
      name: 'RemediationFailed Deployment shop/api',
    });
    expect(
      within(failed).getByRole('button', { name: 'Retry fix pdb-scale-up for Deployment shop/api' })
    ).toBeTruthy();
    // no write on the waiting card, and no chip that lasts a moment
    expect(writeButtons(card)).toEqual([]);
    expect(screen.queryByText('retry asked')).toBeNull();
  });

  it('a viewer sees it too', () => {
    const held = renderWaiting(clusterUpgradeRetryWaits(), false);
    expect(
      within(held).getByRole('group', { name: 'Waiting fix pdb-scale-up for Deployment shop/web' })
    ).toBeTruthy();
  });

  it('is gone once k4all-operator applies it', () => {
    const cu = clusterUpgradeRetryWaits();
    cu.status!.remediations!.push({
      id: 'rm-5be03c',
      remediation: 'pdb-scale-up',
      target: remediationFailedFinding('web').object,
      node: 'cp-2',
      hop: 'v2.5.0',
      by: 'approval',
      phase: 'Applying',
      message: 'set spec.replicas=2',
    });
    const held = renderWaiting(cu);
    expect(within(held).queryByRole('group', { name: /^Waiting fix/ })).toBeNull();
  });
});

describe('answers given for another release', { timeout: 20000 }, () => {
  it("a running upgrade names an earlier release's approval, with Apply fix to approve it again", () => {
    const cu = clusterUpgradeBlocked();
    cu.spec!.approvals = [
      { remediation: 'cnpg-disable-pdb', target: cnpgFinding().object, release: 'v2.5.0' },
    ];
    const flow = flowStub();
    render(
      <UpgradeProgressPanel
        cu={cu}
        view={upgradeView(cu)}
        nodes={nodes()}
        flow={flow}
        canPatch
        now={NOW}
        readiness
      />
    );
    const held = screen.getByRole('region', { name: 'What holds cp-2' });
    expect(within(held).getByText('approved for v2.5.0, not for this upgrade')).toBeTruthy();
    expect(within(held).queryByText('approved')).toBeNull();
    fireEvent.click(
      within(held).getByRole('button', {
        name: 'Apply fix cnpg-disable-pdb for Cluster db/app-pg',
      })
    );
    expect(flow.approve).toHaveBeenCalledWith({
      remediation: 'cnpg-disable-pdb',
      target: cnpgFinding().object,
      decision: 'Apply',
    });
  });

  it('names an Accept of another release too', () => {
    const cu = clusterUpgradeBlocked();
    cu.spec!.approvals = [
      {
        remediation: 'acknowledge',
        target: { kind: 'Pod', namespace: 'default', name: 'debug' },
        decision: 'Accept',
        node: 'cp-2',
        release: 'v2.5.0',
      },
    ];
    render(
      <UpgradeProgressPanel
        cu={cu}
        view={upgradeView(cu)}
        nodes={nodes()}
        flow={flowStub()}
        canPatch
        now={NOW}
        readiness
      />
    );
    const bare = screen.getByRole('group', { name: 'BarePod Pod default/debug' });
    expect(within(bare).getByText('accepted for v2.5.0, not for this upgrade')).toBeTruthy();
    expect(within(bare).queryByText('accepted')).toBeNull();
    expect(
      within(bare).getByRole('button', { name: 'Accept Pod default/debug on cp-2' })
    ).toBeTruthy();
  });

  it('the start review names them and does not choose them', () => {
    const cu = clusterUpgradeWithReadiness();
    cu.spec = {
      ...cu.spec,
      approvals: [
        { remediation: 'cnpg-add-replica', target: cnpgFinding().object, release: 'v2.6.0' },
      ],
    };
    const flow = startReview(cu, { kind: 'start', target: 'v2.7.0' });
    render(
      <UpgradeReviewDialog flow={flow} nodes={nodes()} nodeConfigs={[]} readiness now={NOW} />
    );
    const answer = screen.getByRole('radiogroup', { name: 'Answer for Cluster db/app-pg on cp-1' });
    expect(
      (within(answer).getByRole('radio', { name: 'Fix it myself' }) as HTMLInputElement).checked
    ).toBe(true);
    expect(
      screen.getByText(
        'CloudNativePG: a replica first: approved for v2.6.0, not for this upgrade. Choose it again to approve it.'
      )
    ).toBeTruthy();
  });
});
