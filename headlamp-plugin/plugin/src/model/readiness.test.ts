import {
  barePodFinding,
  cephNotHealthyFinding,
  clusterUpgrade,
  clusterUpgradeFixFailed,
  clusterUpgradeRetryWaits,
  clusterUpgradeWithReadiness,
  cnpgFinding,
  lostVmFinding,
  pdbFinding,
  remediationFailedFinding,
  SEED_FINDING_KINDS as SEED_KINDS,
  vmShutdownFinding,
} from './fixtures';
import { applyOps } from './patch';
import {
  acceptAnswer,
  acceptFailedAnswer,
  addApprovalOps,
  AnyApproval,
  appliedFixText,
  cardRetry,
  catalogEntry,
  countsFor,
  existingApproval,
  failedFix,
  FINDING_KINDS,
  findingAdvice,
  findingAnswers,
  findingChoices,
  findingKey,
  initialSelection,
  isGate,
  mergePreApproval,
  modeRows,
  otherAnswerText,
  readinessView,
  REMEDIATION_CATALOG,
  remediationAction,
  replaceApprovalOps,
  retryCaption,
  retryPending,
  retryRecord,
  retryRecordIds,
  safeSelection,
  selectionAnswers,
  shownOptions,
  sortFindings,
  standingApprovals,
  toApproval,
  upgradeBinding,
  waitingFixes,
  waitingText,
  withRemediationMode,
  withRetryRecordId,
} from './readiness';
import {
  ClusterUpgradeObject,
  Finding,
  RemediationApproval,
  RemediationRecordStatus,
} from './types';

describe('the catalog of k4all-operator v0.7.0', () => {
  it('has every entry, with auto allowed only where the catalog allows it', () => {
    expect(REMEDIATION_CATALOG.map(e => [e.id, e.autoAllowed, e.hasMode])).toEqual([
      ['cnpg-disable-pdb', true, true],
      ['cnpg-maintenance-window', true, true],
      ['cnpg-add-replica', false, true],
      ['vm-migrate-first', true, true],
      ['vm-stop-start', true, true],
      ['pdb-scale-up', false, true],
      ['pdb-relax-for-node', false, true],
      ['acknowledge', false, true],
      ['ceph-wait-health', false, false],
    ]);
    for (const e of REMEDIATION_CATALOG.filter(x => !x.autoAllowed)) {
      expect(e.autoRefusal).toBeTruthy();
    }
    expect(catalogEntry('cnpg-add-replica')?.risk).toBe('None');
    expect(catalogEntry('pdb-relax-for-node')?.risk).toBe('Downtime');
  });

  it('has a label and advice for every finding kind of the seed set', () => {
    expect(Object.keys(FINDING_KINDS).sort()).toEqual([...SEED_KINDS].sort());
    for (const kind of SEED_KINDS) {
      const a = findingAdvice({
        severity: 'Info',
        kind,
        object: { kind: 'Pod', namespace: 'ns', name: 'p' },
      });
      expect(a.unknown).toBe(false);
      expect(a.label).not.toBe(kind);
      expect(a.advice).toBeTruthy();
    }
  });

  it('gives commands for the common kinds', () => {
    expect(findingAdvice(cnpgFinding()).commands.map(c => c.command)).toEqual([
      'kubectl get -n db cluster.postgresql.cnpg.io app-pg -o yaml',
    ]);
    expect(findingAdvice(barePodFinding()).commands.map(c => c.command)).toEqual([
      'kubectl delete pod -n default debug',
    ]);
    expect(
      findingAdvice(
        { severity: 'Blocks', kind: 'EvictionRefused', object: { kind: 'Pod', name: 'x' } },
        'w-1'
      ).commands.map(c => c.command)
    ).toEqual([
      'kubectl get pods -A -o wide --field-selector spec.nodeName=w-1',
      'kubectl get pdb -A',
    ]);
  });

  it('shows an unknown kind as it is', () => {
    const a = findingAdvice({
      severity: 'Disrupts',
      kind: 'KafkaRF1',
      object: { kind: 'X', name: 'y' },
    });
    expect(a).toEqual({ label: 'KafkaRF1', unknown: true, commands: [], links: [] });
  });
});

describe('answers', () => {
  it('splits the options by mode, and accepts on acknowledge or the first option', () => {
    const f = cnpgFinding();
    f.remediations![0].mode = 'auto';
    f.remediations![1].mode = 'off';
    const c = findingChoices(f);
    expect(c.auto.map(o => o.remediation)).toEqual(['cnpg-disable-pdb']);
    expect(c.off.map(o => o.remediation)).toEqual(['cnpg-maintenance-window']);
    expect(c.fixes.map(o => o.remediation)).toEqual(['cnpg-add-replica']);
    expect(c.accept?.remediation).toBe('cnpg-disable-pdb');
    expect(findingChoices(barePodFinding())).toMatchObject({
      fixes: [],
      accept: { remediation: 'acknowledge' },
    });
    expect(acceptAnswer(barePodFinding(), 'cp-2')).toEqual({
      remediation: 'acknowledge',
      target: { kind: 'Pod', namespace: 'default', name: 'debug' },
      decision: 'Accept',
      node: 'cp-2',
    });
    expect(
      findingChoices({ severity: 'Info', kind: 'EmptyDir', object: { kind: 'Pod', name: 'x' } })
        .accept
    ).toBeUndefined();
  });

  it('finds the answers given for the release, for the node or every node', () => {
    const f = vmShutdownFinding('gpu-01');
    const approvals: RemediationApproval[] = [
      { remediation: 'vm-stop-start', target: f.object, release: 'v2.5.0' },
      {
        remediation: 'vm-stop-start',
        target: f.object,
        release: 'v2.6.0',
        decision: 'Accept',
        node: 'cp-2',
      },
    ];
    expect(findingAnswers(approvals, f, { release: 'v2.5.0' }, 'cp-1')).toEqual({
      applied: ['vm-stop-start'],
      accepted: false,
      appliedOther: {},
      acceptedOther: [],
    });
    // the Apply given for v2.5.0 is named, not counted
    expect(findingAnswers(approvals, f, { release: 'v2.6.0' }, 'cp-2')).toEqual({
      applied: [],
      accepted: true,
      appliedOther: { 'vm-stop-start': ['v2.5.0'] },
      acceptedOther: [],
    });
    // An answer for another node, or another release, does not count
    expect(findingAnswers(approvals, f, { release: 'v2.6.0' }, 'cp-1').accepted).toBe(false);
    expect(
      existingApproval(approvals, f.remediations![0], { settingsHash: '0123456789abcdef' }, 'cp-1')
    ).toBeUndefined();
  });
});

describe('addApprovalOps', () => {
  const approval: RemediationApproval = {
    remediation: 'cnpg-disable-pdb',
    target: cnpgFinding().object,
    decision: 'Apply',
    release: 'v2.6.0',
  };

  it('appends to spec.approvals without a precondition', () => {
    const cu: ClusterUpgradeObject = {
      ...clusterUpgrade(),
      spec: { targetRelease: 'v2.6.0', approvals: [{ ...approval, remediation: 'x' }] },
    };
    const ops = addApprovalOps(cu, ['spec', 'approvals'], approval);
    expect(ops).toEqual([{ op: 'add', path: '/spec/approvals/-', value: approval }]);
    expect(applyOps(cu, ops).spec?.approvals).toHaveLength(2);
    // the same answer again: nothing to send
    expect(addApprovalOps(applyOps(cu, ops), ['spec', 'approvals'], approval)).toEqual([]);
  });

  it('writes the same Accept of a pod anew: the list changes each time, in one write', () => {
    // The operator counts an Accept from the last change of the list.
    const accept: RemediationApproval = {
      remediation: 'acknowledge',
      target: barePodFinding().object,
      node: 'cp-2',
      decision: 'Accept',
      release: 'v2.6.0',
    };
    const path = ['spec', 'approvals'];
    const one: ClusterUpgradeObject = {
      ...clusterUpgrade(),
      spec: { targetRelease: 'v2.6.0', approvals: [accept, approval] },
    };
    const two = applyOps(one, addApprovalOps(one, path, accept));
    expect(two.spec?.approvals).toEqual([accept, approval, accept]);
    const again = addApprovalOps(two, path, accept);
    expect(again[0]).toMatchObject({ op: 'test', path: '/metadata/generation' });
    expect(applyOps(two, again).spec?.approvals).toEqual([accept, approval]);
  });

  it('creates the list under a generation test when there is none', () => {
    const cu = clusterUpgrade();
    cu.spec = { targetRelease: 'v2.6.0', drain: { timeoutMinutes: 30 } };
    expect(addApprovalOps(cu, ['spec', 'approvals'], approval)).toEqual([
      { op: 'test', path: '/metadata/generation', value: 1 },
      { op: 'add', path: '/spec/approvals', value: [approval] },
    ]);
  });

  it("creates the rollout's approvals below spec.nodes", () => {
    const cc = { metadata: { name: 'c', generation: 7 }, spec: { nodes: { iommu: true } } };
    const a = { ...approval, release: undefined, settingsHash: '0123456789abcdef' };
    expect(addApprovalOps(cc, ['spec', 'nodes', 'rollout', 'approvals'], a)).toEqual([
      { op: 'test', path: '/metadata/generation', value: 7 },
      { op: 'add', path: '/spec/nodes/rollout', value: { approvals: [a] } },
    ]);
  });
});

describe('pre-approve', () => {
  const report = clusterUpgradeWithReadiness().status!.readiness!;

  it('starts from the approvals of the release being started', () => {
    const gpu = vmShutdownFinding('gpu-01').object;
    const sel = initialSelection(
      report,
      [
        { remediation: 'vm-stop-start', target: gpu, release: 'v2.6.0' },
        { remediation: 'vm-stop-start', target: gpu, release: 'v2.5.0', decision: 'Accept' },
      ],
      { release: 'v2.6.0' }
    );
    expect(sel).toEqual({
      [findingKey('cp-1', vmShutdownFinding('gpu-01'))]: {
        apply: ['vm-stop-start'],
        accept: false,
      },
    });
  });

  it('approves all safe fixes: risk None only, one per finding that blocks, never Go on', () => {
    const sel = safeSelection(report, {});
    const answers = selectionAnswers(report, sel);
    expect(answers.map(a => `${a.remediation} ${a.target.name}`)).toEqual([
      'cnpg-add-replica app-pg',
      'vm-migrate-first web-01',
    ]);
    // gpu-01 has only vm-stop-start (Downtime), cache-0 only acknowledge: left alone
    expect(sel[findingKey('cp-1', vmShutdownFinding('gpu-01'))]).toBeUndefined();
  });

  it('replaces only the answers of the options shown, for the release', () => {
    const gpu = vmShutdownFinding('gpu-01').object;
    const existing: RemediationApproval[] = [
      { remediation: 'vm-stop-start', target: gpu, release: 'v2.6.0' }, // shown: replaced
      { remediation: 'vm-stop-start', target: gpu, release: 'v2.5.0' }, // other release: kept
      {
        remediation: 'pdb-scale-up',
        target: { group: 'apps', kind: 'Deployment', namespace: 'shop', name: 'api' },
        release: 'v2.6.0',
      }, // not in the report: kept
    ];
    const cnpg = cnpgFinding();
    const merged = mergePreApproval(existing, {
      release: 'v2.6.0',
      shown: shownOptions(report),
      answers: [
        { remediation: 'cnpg-add-replica', target: cnpg.object, decision: 'Apply' },
        {
          remediation: 'acknowledge',
          target: { kind: 'Pod', namespace: 'shop', name: 'cache-0' },
          decision: 'Accept',
          node: 'cp-1',
        },
      ],
    });
    expect(merged).toEqual([
      existing[1],
      existing[2],
      {
        remediation: 'cnpg-add-replica',
        target: cnpg.object,
        decision: 'Apply',
        release: 'v2.6.0',
      },
      {
        remediation: 'acknowledge',
        target: { kind: 'Pod', namespace: 'shop', name: 'cache-0' },
        decision: 'Accept',
        node: 'cp-1',
        release: 'v2.6.0',
      },
    ]);
  });

  it('keeps an unchanged answer as it was written', () => {
    const gpu = vmShutdownFinding('gpu-01').object;
    const byHand: RemediationApproval = {
      remediation: 'vm-stop-start',
      target: gpu,
      node: 'cp-1',
      release: 'v2.6.0',
    };
    const merged = mergePreApproval([byHand], {
      release: 'v2.6.0',
      shown: shownOptions(report),
      answers: [{ remediation: 'vm-stop-start', target: gpu, decision: 'Apply' }],
    });
    expect(merged).toEqual([byHand]);
  });
});

describe('readinessView', () => {
  const report = clusterUpgradeWithReadiness().status!.readiness!;

  it("takes the operator's headline, per hop, Blocks first", () => {
    const v = readinessView(report, { release: 'v2.7.0' });
    expect(v.headline).toBe(
      '1 thing will stop the upgrade; 2 VMs will shut down per hop, 1 of them until their node is back'
    );
    expect(v.perHop).toBe(true);
    expect(v.otherRelease).toBeUndefined();
    expect(v.nodes[0].findings.map(f => f.kind)).toEqual([
      'CNPGSingleInstance',
      'VMShutdown',
      'PinnedToNode',
      'EmptyDir',
      'CephDaemonsHere',
    ]);
  });

  it('says when the report is for another release', () => {
    expect(readinessView(report, { release: 'v2.5.0' }).otherRelease).toBe('v2.7.0');
  });

  it('reads an empty release as a check with no release ahead (operator v0.7.1, k4all-operator#112)', () => {
    const none = readinessView({ release: '', summary: {} }, { release: 'v2.7.3' });
    expect(none.release).toBeUndefined();
    expect(none.noRelease).toBe(true);
    expect(none.otherRelease).toBeUndefined();
    expect(readinessView({ summary: {} }).noRelease).toBe(false);
    expect(readinessView(report).noRelease).toBe(false);
  });

  it('builds a headline from the counts without a message', () => {
    expect(
      readinessView({ summary: { blocks: 2, vmShutdowns: 3, vmsDownUntilNodeBack: 1 } }).headline
    ).toBe('2 things will stop the upgrade, 3 VMs will shut down, 1 until their node is back');
    expect(readinessView({ summary: {} }).headline).toBe('Nothing stops or disrupts the upgrade');
    expect(readinessView({ hops: 2, summary: { blocks: 1 } }).headline).toBe(
      '1 thing will stop the upgrade, per hop'
    );
  });

  it("marks the node Headlamp's pod runs on, and a Headlamp pinned there", () => {
    expect(readinessView(report, { headlampNode: 'cp-2' }).nodes.map(n => n.headlamp)).toEqual([
      undefined,
      'moves',
      undefined,
    ]);
    const pinned = clusterUpgradeWithReadiness().status!.readiness!;
    pinned.nodes![2].findings!.push({
      severity: 'Disrupts',
      kind: 'PinnedToNode',
      object: { group: 'apps', kind: 'Deployment', namespace: 'headlamp', name: 'headlamp' },
    });
    expect(readinessView(pinned, { headlampNode: 'w-1' }).nodes[2].headlamp).toBe('pinned');
  });

  it('sorts findings by severity, keeping the order within one', () => {
    const f = (severity: string, name: string): Finding => ({
      severity,
      kind: 'X',
      object: { kind: 'Pod', name },
    });
    expect(
      sortFindings([f('Info', 'a'), f('Blocks', 'b'), f('Disrupts', 'c'), f('Blocks', 'd')]).map(
        x => x.object.name
      )
    ).toEqual(['b', 'd', 'c', 'a']);
  });
});

describe('remediation modes (ClusterConfig spec.upgrades.remediations)', () => {
  it('writes auto and off, and removes ask (the default) with what it leaves empty', () => {
    const spec = withRemediationMode({}, 'vm-stop-start', 'auto');
    expect(spec).toEqual({ upgrades: { remediations: { 'vm-stop-start': 'auto' } } });
    const off = withRemediationMode(spec, 'pdb-relax-for-node', 'off');
    expect(off.upgrades?.remediations).toEqual({
      'vm-stop-start': 'auto',
      'pdb-relax-for-node': 'off',
    });
    expect(withRemediationMode(spec, 'vm-stop-start', 'ask')).toEqual({});
  });

  it('lists the catalog, then the ids it does not know, with auto refused where not allowed', () => {
    const rows = modeRows({
      upgrades: { remediations: { 'pdb-scale-up': 'auto', 'zalando-add-replica': 'ask' } },
    });
    expect(rows.map(r => r.id)).toEqual([
      ...REMEDIATION_CATALOG.map(e => e.id),
      'zalando-add-replica',
    ]);
    expect(rows.find(r => r.id === 'pdb-scale-up')).toMatchObject({
      mode: 'auto',
      autoRefused: true,
    });
    expect(rows.find(r => r.id === 'zalando-add-replica')?.entry).toBeUndefined();
  });
});

describe('remediations that change nothing (operator v0.7.0: Acknowledge, WaitFor)', () => {
  it("classifies the catalog's actions as the operator's rules do", () => {
    expect(REMEDIATION_CATALOG.map(e => [e.id, e.action])).toEqual([
      ['cnpg-disable-pdb', 'change'],
      ['cnpg-maintenance-window', 'change'],
      ['cnpg-add-replica', 'change'],
      ['vm-migrate-first', 'change'],
      ['vm-stop-start', 'change'],
      ['pdb-scale-up', 'change'],
      ['pdb-relax-for-node', 'change'],
      ['acknowledge', 'answer'],
      ['ceph-wait-health', 'gate'],
    ]);
    expect(isGate('ceph-wait-health')).toBe(true);
    // an id of a newer operator is offered as a change
    expect(remediationAction('zalando-add-replica')).toBe('change');
  });

  it('never makes the Ceph health gate a fix, whatever mode the operator writes on it', () => {
    const f = cephNotHealthyFinding();
    const c = findingChoices(f);
    expect(c.fixes).toEqual([]);
    expect(c.auto).toEqual([]);
    expect(c.gates.map(o => o.remediation)).toEqual(['ceph-wait-health']);
    // an Accept of it, for one node, lets that node go on
    expect(acceptAnswer(f, 'cp-2')).toMatchObject({
      remediation: 'ceph-wait-health',
      decision: 'Accept',
      node: 'cp-2',
    });
    f.remediations![0].mode = 'auto';
    expect(findingChoices(f).auto).toEqual([]);
  });

  it('leaves the gate out of Approve all safe fixes', () => {
    const report = clusterUpgradeWithReadiness().status!.readiness!;
    report.nodes![1].findings!.unshift(cephNotHealthyFinding());
    const sel = safeSelection(report, {});
    expect(sel[findingKey('cp-2', cephNotHealthyFinding())]).toBeUndefined();
    expect(selectionAnswers(report, sel).map(a => a.remediation)).toEqual([
      'cnpg-add-replica',
      'vm-migrate-first',
    ]);
  });

  it("counts the answers as the operator does: no Apply of a gate, Ceph's Accept for its node only", () => {
    const f = cephNotHealthyFinding();
    const target = f.object;
    const b = { release: 'v2.6.0' };
    expect(
      findingAnswers([{ remediation: 'ceph-wait-health', target, release: 'v2.6.0' }], f, b, 'cp-2')
    ).toEqual({ applied: [], accepted: false, appliedOther: {}, acceptedOther: [] });
    const everyNode = {
      remediation: 'ceph-wait-health',
      target,
      decision: 'Accept',
      release: 'v2.6.0',
    };
    expect(findingAnswers([everyNode], f, b, 'cp-2').accepted).toBe(false);
    expect(findingAnswers([{ ...everyNode, node: 'cp-2' }], f, b, 'cp-2').accepted).toBe(true);
  });

  it('takes an answer of acknowledge without Accept for what disrupts, not for what blocks', () => {
    // ledger.accepts (gpillon/k4all-operator#274)
    const b = { release: 'v2.6.0' };
    const bare = barePodFinding();
    const undecided = { remediation: 'acknowledge', target: bare.object, release: 'v2.6.0' };
    const none = { applied: [], accepted: false, appliedOther: {}, acceptedOther: [] };
    for (const a of [undecided, { ...undecided, decision: 'Apply' }]) {
      expect(findingAnswers([a], bare, b, 'cp-2')).toEqual({ ...none, refused: 'decision' });
      expect(findingAnswers([a], { ...bare, severity: 'Disrupts' }, b, 'cp-2')).toEqual({
        ...none,
        accepted: true,
      });
    }
    // Of another node or release it is no approval at all; an Accept beside it counts.
    expect(findingAnswers([{ ...undecided, node: 'cp-1' }], bare, b, 'cp-2')).toEqual(none);
    expect(findingAnswers([{ ...undecided, release: 'v2.5.0' }], bare, b, 'cp-2')).toEqual(none);
    const accept = { ...undecided, decision: 'Accept' };
    expect(findingAnswers([undecided, accept], bare, b, 'cp-2')).toEqual({
      ...none,
      accepted: true,
    });
    // The start review does not start from it.
    const report = { nodes: [{ name: 'cp-2', findings: [bare] }] };
    expect(initialSelection(report, [undecided], b)).toEqual({});
    expect(Object.values(initialSelection(report, [accept], b))).toEqual([
      { apply: [], accept: true },
    ]);
  });

  it('takes the Accept of a pod for no approval once the operator says that it is older', () => {
    const b = { release: 'v2.6.0' };
    const bare = barePodFinding();
    const accept = {
      remediation: 'acknowledge',
      target: bare.object,
      decision: 'Accept',
      release: 'v2.6.0',
    };
    const held = {
      ...bare,
      message: `${bare.message}; the Accept of acknowledge is older than this pod: approve it again for this one`,
    };
    expect(findingAnswers([accept], held, b, 'cp-2')).toEqual({
      applied: [],
      accepted: false,
      appliedOther: {},
      acceptedOther: [],
      refused: 'older',
    });
    expect(findingAnswers([], held, b, 'cp-2').refused).toBeUndefined();
  });

  it('writes the uid that the finding shows, and counts an Accept with a uid for that object only', () => {
    const b = { release: 'v2.6.0' };
    for (const f of [{ ...barePodFinding(), uid: 'u-1' }, lostVmFinding('u-1')]) {
      const accept = toApproval(acceptAnswer(f, 'cp-2')!, b);
      expect(accept.uid).toBe('u-1');
      const none = { applied: [], accepted: false, appliedOther: {}, acceptedOther: [] };
      expect(findingAnswers([accept], f, b, 'cp-2')).toEqual({ ...none, accepted: true });
      const now = { ...f, uid: 'u-2' };
      expect(findingAnswers([accept], now, b, 'cp-2')).toEqual({ ...none, refused: 'another' });
      // One without a uid (an older page, or by hand) counts until the operator says that it is older.
      const byName = toApproval({ ...acceptAnswer(f, 'cp-2')!, uid: undefined }, b);
      expect(findingAnswers([accept, byName], now, b, 'cp-2').accepted).toBe(true);
      const older = {
        ...now,
        message: `${f.message}; the Accept of acknowledge is older than this pod and its VirtualMachineInstance: approve it again`,
      };
      expect(findingAnswers([byName], older, b, 'cp-2').refused).toBe('older');
      expect(findingAnswers([byName, { ...accept, uid: 'u-2' }], older, b, 'cp-2').accepted).toBe(
        true
      );

      // It is written once, beside the one of the object before; the start review takes it over.
      const cu = clusterUpgrade();
      cu.spec = { targetRelease: 'v2.6.0', approvals: [accept as RemediationApproval] };
      const path = ['spec', 'approvals'];
      expect(addApprovalOps(cu, path, accept)).toEqual([]);
      const next = toApproval(acceptAnswer(now, 'cp-2')!, b);
      expect(addApprovalOps(cu, path, next)).toEqual([
        { op: 'add', path: '/spec/approvals/-', value: next },
      ]);
      expect(
        mergePreApproval([accept as RemediationApproval], {
          release: 'v2.6.0',
          answers: [acceptAnswer(now, 'cp-2')!],
          shown: [{ node: 'cp-2', remediation: 'acknowledge', target: f.object }],
        })
      ).toEqual([next]);
    }
    // An operator before v0.9.0 shows none: nothing is written that it would not know.
    expect(toApproval(acceptAnswer(barePodFinding(), 'cp-2')!, b)).not.toHaveProperty('uid');
  });

  it('counts an Accept of an etcd member that is away for the node it names', () => {
    const target = { kind: 'Pod', namespace: 'kube-system', name: 'etcd-cp-1' };
    const f: Finding = {
      kind: 'EtcdMemberAway',
      severity: 'Blocks',
      object: target,
      message: 'etcd is not Ready on cp-1',
      remediations: [{ remediation: 'acknowledge', target, mode: 'ask', risk: 'None' }],
    };
    const accept: RemediationApproval = {
      remediation: 'acknowledge',
      target,
      release: 'v2.6.0',
      decision: 'Accept',
    };
    const release = { release: 'v2.6.0' };
    expect(findingAnswers([accept], f, release, 'cp-2').accepted).toBe(false);
    expect(findingAnswers([{ ...accept, node: 'cp-2' }], f, release, 'cp-2').accepted).toBe(true);
    expect(acceptAnswer(f, 'cp-2')?.node).toBe('cp-2');
  });
});

describe('the way back from a fix that is applied (gpillon/k4all-operator#231)', () => {
  const upgrade = { release: 'v2.6.0' };
  const rollout = { settingsHash: '3f9c0a1b2c3d4e5f' };
  const fix = 'cnpg-maintenance-window';

  /** The database, with one of its fixes in mode auto. */
  function autoFinding(): Finding {
    const f = cnpgFinding();
    f.remediations!.find(o => o.remediation === fix)!.mode = 'auto';
    return f;
  }

  const record = (remediation = fix): RemediationRecordStatus => ({
    id: 'rm-1',
    remediation,
    target: cnpgFinding().object,
    node: 'cp-2',
    hop: 'v2.6.0',
    by: 'auto',
    phase: 'Applied',
  });
  const answer = (decision: 'Apply' | 'Accept', binding: object) =>
    ({ remediation: fix, target: cnpgFinding().object, decision, ...binding } as AnyApproval);
  const made =
    'k4all has applied "CloudNativePG: maintenance window" for this node, and puts the change ' +
    'back when the node is done. An Accept does not undo it. ';

  it('of an upgrade: pause, accept in the report, resume (operator v0.8.3)', () => {
    expect(appliedFixText(record(), autoFinding(), [], upgrade, true)).toBe(
      made +
        'To go on without it: pause the upgrade before the node is cordoned, accept this finding ' +
        'under "Before you upgrade", then resume.'
    );
    // Accepted already: the answer holds after the pause.
    expect(
      appliedFixText(record(), autoFinding(), [answer('Accept', upgrade)], upgrade, true)
    ).toBe(
      made +
        'To go on without it: pause the upgrade before the node is cordoned, then resume: your ' +
        'Accept counts from then on.'
    );
  });

  it('with an operator before v0.8.3, whose Accept stops no fix in auto: by its mode', () => {
    expect(appliedFixText(record(), autoFinding(), [], upgrade, false)).toBe(
      made +
        'To go on without it: pause the upgrade before the node is cordoned, set the fix to ask ' +
        'in Settings → Upgrades, accept this finding under "Before you upgrade", then resume.'
    );
  });

  it('withdraws an approval, which wins over an Accept', () => {
    expect(appliedFixText(record(), cnpgFinding(), [answer('Apply', upgrade)], upgrade, true)).toBe(
      made +
        'To go on without it: pause the upgrade before the node is cordoned, remove your approval ' +
        'from spec.approvals of the ClusterUpgrade, accept this finding under "Before you ' +
        'upgrade", then resume.'
    );
    expect(appliedFixText(record(), cnpgFinding(), [answer('Apply', rollout)], rollout, true)).toBe(
      made +
        'To go on without it: pause the rollout before the node is cordoned, remove your approval ' +
        'from spec.nodes.rollout.approvals of the ClusterConfig, then resume, and accept this ' +
        'finding when it holds the node again.'
    );
  });

  it('of the node settings: a paused rollout shows no finding to accept, so the fix has to ask', () => {
    for (const acceptStopsAuto of [true, false]) {
      expect(appliedFixText(record(), autoFinding(), [], rollout, acceptStopsAuto)).toBe(
        made +
          'To go on without it: pause the rollout before the node is cordoned, set the fix to ask ' +
          'in Settings → Upgrades, then resume, and accept this finding when it holds the node again.'
      );
    }
    // What only disrupts does not hold the rollout.
    expect(
      appliedFixText(record(), { ...autoFinding(), severity: 'Disrupts' }, [], rollout, true)
    ).toMatch(/set the fix to ask in Settings → Upgrades, then resume\.$/);
  });

  it('says that a moved VM stays, and that a cordoned node keeps the change', () => {
    const vm = vmShutdownFinding('web-01', true);
    const moved = { ...record('vm-migrate-first'), target: vm.object };
    expect(appliedFixText(moved, vm, [], upgrade, true)).toMatch(
      /^k4all has applied "Move the VM live first" for this node\. A VM that has moved stays where it went\./
    );
    const refused = { ...autoFinding(), kind: 'EvictionRefused' };
    expect(appliedFixText(record(), refused, [], upgrade, true)).toBe(
      made + 'The node is cordoned already: it is too late to go on without it.'
    );
  });
});

describe('the binding of an approval (k4all-operator UpgradeApprovals, RolloutApprovals)', () => {
  const target = cnpgFinding().object;
  const a = (extra: Partial<AnyApproval>): AnyApproval => ({
    remediation: 'cnpg-disable-pdb',
    target,
    ...extra,
  });

  it('counts an approval only for the release, or the settings hash, it was given for', () => {
    expect(countsFor(a({ release: 'v2.7.2' }), { release: 'v2.7.2' })).toBe(true);
    expect(countsFor(a({ release: 'v2.7.2' }), { release: 'v2.7.3' })).toBe(false);
    expect(
      countsFor(a({ settingsHash: '0123456789abcdef' }), { settingsHash: '0123456789abcdef' })
    ).toBe(true);
    expect(
      countsFor(a({ settingsHash: '0123456789abcdef' }), { settingsHash: 'fedcba9876543210' })
    ).toBe(false);
    // a ClusterUpgrade's approval never counts for the rollout, nor the other way
    expect(countsFor(a({ release: 'v2.7.2' }), { settingsHash: '0123456789abcdef' })).toBe(false);
    expect(countsFor(a({ settingsHash: '0123456789abcdef' }), { release: 'v2.7.2' })).toBe(false);
  });

  it('never counts without a target, or for an approval that names none', () => {
    expect(countsFor(a({ release: 'v2.7.2' }), undefined)).toBe(false);
    expect(countsFor(a({}), { release: '' })).toBe(false);
    expect(countsFor(a({ release: '' }), { release: '' })).toBe(false);
    expect(countsFor(a({}), { settingsHash: '' })).toBe(false);
    expect(countsFor(a({}), { release: 'v2.7.2' })).toBe(false);
  });

  it('names the answers given for other releases, an approval without one too', () => {
    const f = cnpgFinding();
    const approvals: AnyApproval[] = [
      a({ release: 'v2.7.2' }),
      a({ release: 'v2.7.1' }),
      a({ release: 'v2.7.2', remediation: 'cnpg-add-replica' }),
      a({}),
      a({ release: 'v2.7.2', decision: 'Accept', node: 'cp-1' }),
      // another node's Accept is not this node's
      a({ release: 'v2.7.1', decision: 'Accept', node: 'cp-2' }),
    ];
    expect(findingAnswers(approvals, f, { release: 'v2.7.3' }, 'cp-1')).toEqual({
      applied: [],
      accepted: false,
      appliedOther: {
        'cnpg-disable-pdb': ['no release', 'v2.7.1', 'v2.7.2'],
        'cnpg-add-replica': ['v2.7.2'],
      },
      acceptedOther: ['v2.7.2'],
    });
    // for v2.7.2 itself they count, and the others are not named for an approved option
    expect(findingAnswers(approvals, f, { release: 'v2.7.2' }, 'cp-1')).toEqual({
      applied: ['cnpg-disable-pdb', 'cnpg-add-replica'],
      accepted: true,
      appliedOther: {},
      acceptedOther: [],
    });
  });

  it('says so in words', () => {
    expect(otherAnswerText('approved', ['v2.7.2'], { release: 'v2.7.3' })).toBe(
      'approved for v2.7.2, not for this upgrade'
    );
    expect(otherAnswerText('accepted', ['v2.7.1', 'v2.7.2'], { release: 'v2.7.3' })).toBe(
      'accepted for v2.7.1 and v2.7.2, not for this upgrade'
    );
    expect(
      otherAnswerText('approved', ['node settings 0123456789abcdef'], {
        settingsHash: 'fedcba9876543210',
      })
    ).toBe('approved for node settings 0123456789abcdef, not for this rollout');
  });

  it("binds the Upgrades page to the running upgrade's target, else to the report's release", () => {
    // after an upgrade to v2.4.0 the report is for the next one: v2.4.0's approvals do not count
    const cu = clusterUpgradeWithReadiness();
    cu.spec = { targetRelease: 'v2.4.0' };
    cu.status!.phase = 'Succeeded';
    expect(upgradeBinding(cu, false)).toEqual({ release: 'v2.7.0' });
    expect(upgradeBinding(cu, true)).toEqual({ release: 'v2.4.0' });
    const f = vmShutdownFinding('gpu-01');
    const stale = [{ remediation: 'vm-stop-start', target: f.object, release: 'v2.4.0' }];
    const answers = findingAnswers(stale, f, upgradeBinding(cu, false)!, 'cp-1');
    expect(answers.applied).toEqual([]);
    expect(answers.appliedOther).toEqual({ 'vm-stop-start': ['v2.4.0'] });
    // nothing to bind to: nothing counts
    const bare = clusterUpgrade();
    expect(upgradeBinding(bare, false)).toBeUndefined();
    expect(upgradeBinding(bare, true)).toBeUndefined();
  });

  it('sees the retry annotation until the operator removes it', () => {
    const cu = clusterUpgrade();
    expect(retryPending(cu)).toBe(false);
    cu.metadata.annotations = { 'k4all.magesgate.com/retry': '' };
    expect(retryPending(cu)).toBe(true);
  });
});

describe('a fix that failed (RemediationFailed)', () => {
  const cu = clusterUpgradeFixFailed();
  const ctx = {
    records: cu.status!.remediations,
    findings: cu.status!.readiness!.nodes![1].findings,
  };
  const [scaleUp, relax] = pdbFinding().remediations!;

  it('finds the fix, why it failed, and the other fixes of the finding it answered', () => {
    expect(failedFix(remediationFailedFinding(), 'cp-2', ctx)).toEqual({
      fix: { remediation: 'pdb-scale-up', target: scaleUp.target },
      option: scaleUp,
      record: cu.status!.remediations![2],
      why: 'not ready after 10 minutes (readyWhen: pdbs.all(b, b.allowed > 0))',
      answered: pdbFinding(),
      others: [relax],
    });
  });

  it('is nothing for another kind', () => {
    expect(failedFix(pdbFinding(), 'cp-2', ctx)).toBeUndefined();
  });

  it('takes the fix from its record when the finding names none (the write was refused)', () => {
    const f = { ...remediationFailedFinding(), remediations: undefined };
    const got = failedFix(f, 'cp-2', ctx)!;
    expect(got.fix).toEqual({ remediation: 'pdb-scale-up', target: scaleUp.target });
    // the report's option gives its mode, risk and summary
    expect(got.option).toEqual(scaleUp);
    expect(got.others).toEqual([relax]);
    // without a record either, there is no fix to name
    expect(failedFix(f, 'cp-2', { findings: ctx.findings })).toBeUndefined();
  });

  it('works without the records and the report: the finding, its message, no other fix', () => {
    const got = failedFix(remediationFailedFinding(), 'cp-2')!;
    expect(got.fix.remediation).toBe('pdb-scale-up');
    expect(got.record).toBeUndefined();
    expect(got.why).toBeUndefined();
    expect(got.answered).toBeUndefined();
    expect(got.others).toEqual([]);
  });

  it("picks the newest failed apply of that fix on that node, never a failed restore or another node's", () => {
    const base = cu.status!.remediations![2];
    const records = [
      { ...base, id: 'rm-old', hop: 'v2.4.1', message: 'apply failed: forbidden' },
      { ...base, id: 'rm-restore', message: 'restore failed: not back after 10 minutes' },
      { ...base, id: 'rm-other-node', node: 'w-1', message: 'apply failed: other node' },
      { ...base, id: 'rm-applied', phase: 'Applied', message: 'set spec.replicas=2' },
    ];
    expect(failedFix(remediationFailedFinding(), 'cp-2', { records })!.record!.id).toBe('rm-old');
    expect(
      failedFix(remediationFailedFinding(), 'cp-2', { records: [...records, base] })!.record!.id
    ).toBe('rm-5be03c');
    // a message without the prefix is shown as it is
    expect(
      failedFix(remediationFailedFinding(), 'cp-2', {
        records: [{ ...base, message: 'forbidden' }],
      })!.why
    ).toBe('forbidden');
  });

  it('accepts on the failed fix, for the node: the operator accepts any option of the finding', () => {
    expect(acceptFailedAnswer(failedFix(remediationFailedFinding(), 'cp-2', ctx)!, 'cp-2')).toEqual(
      {
        remediation: 'pdb-scale-up',
        target: scaleUp.target,
        decision: 'Accept',
        node: 'cp-2',
      }
    );
  });
});

describe('another fix instead of a failed one', () => {
  const [scaleUp, relax] = pdbFinding().remediations!;
  const binding = { release: 'v2.6.0' };
  const approve = (extra: Partial<RemediationApproval> = {}): RemediationApproval => ({
    remediation: 'pdb-scale-up',
    target: scaleUp.target,
    decision: 'Apply',
    release: 'v2.6.0',
    ...extra,
  });
  const relaxApproval = {
    remediation: 'pdb-relax-for-node',
    target: relax.target,
    decision: 'Apply',
    release: 'v2.6.0',
  };

  function upgradeWith(approvals: RemediationApproval[]): ClusterUpgradeObject {
    const cu = clusterUpgradeFixFailed();
    cu.spec!.approvals = approvals;
    return cu;
  }

  it("withdraws the failed fix's approvals for the node, for this release only", () => {
    const approvals = [
      approve(), // every node: withdrawn
      approve({ node: 'cp-2' }), // this node: withdrawn
      approve({ decision: undefined }), // Apply when left out: withdrawn
      approve({ node: 'w-1' }), // another node: kept
      approve({ release: 'v2.5.0' }), // another release: kept, it does not count
      approve({ decision: 'Accept', node: 'cp-2' }), // an Accept: kept
    ];
    expect(standingApprovals(approvals, scaleUp, 'cp-2', binding)).toEqual([0, 1, 2]);
    const cu = upgradeWith(approvals);
    const ops = replaceApprovalOps(
      cu,
      ['spec', 'approvals'],
      scaleUp,
      'cp-2',
      binding,
      relaxApproval
    );
    expect(ops).toEqual([
      { op: 'test', path: '/metadata/generation', value: 2 },
      { op: 'remove', path: '/spec/approvals/2' },
      { op: 'remove', path: '/spec/approvals/1' },
      { op: 'remove', path: '/spec/approvals/0' },
      { op: 'add', path: '/spec/approvals/-', value: relaxApproval },
    ]);
    expect(applyOps(cu, ops).spec!.approvals).toEqual([...approvals.slice(3), relaxApproval]);
  });

  it('only adds when nothing of the failed fix stands (it was applied in mode auto)', () => {
    const cu = upgradeWith([approve({ release: 'v2.5.0' })]);
    expect(
      replaceApprovalOps(cu, ['spec', 'approvals'], scaleUp, 'cp-2', binding, relaxApproval)
    ).toEqual([{ op: 'add', path: '/spec/approvals/-', value: relaxApproval }]);
  });

  it('does not add the other fix twice when it is approved already', () => {
    const cu = upgradeWith([approve(), relaxApproval]);
    const ops = replaceApprovalOps(
      cu,
      ['spec', 'approvals'],
      scaleUp,
      'cp-2',
      binding,
      relaxApproval
    );
    expect(ops).toEqual([
      { op: 'test', path: '/metadata/generation', value: 2 },
      { op: 'remove', path: '/spec/approvals/0' },
    ]);
    expect(applyOps(cu, ops).spec!.approvals).toEqual([relaxApproval]);
  });

  it('creates the list when there is none', () => {
    const cu = clusterUpgradeFixFailed();
    delete cu.spec!.approvals;
    expect(
      replaceApprovalOps(cu, ['spec', 'approvals'], scaleUp, 'cp-2', binding, relaxApproval)
    ).toEqual([
      { op: 'test', path: '/metadata/generation', value: 2 },
      { op: 'add', path: '/spec/approvals', value: [relaxApproval] },
    ]);
  });

  it("withdraws the rollout's approvals of the settings hash", () => {
    const hash = '0123456789abcdef';
    const cc = {
      metadata: { name: 'k4all-cluster-config', generation: 4 },
      spec: {
        nodes: {
          rollout: {
            approvals: [
              { remediation: 'pdb-scale-up', target: scaleUp.target, settingsHash: hash },
              {
                remediation: 'pdb-scale-up',
                target: scaleUp.target,
                settingsHash: 'fedcba9876543210',
              },
            ],
          },
        },
      },
    };
    const next = {
      remediation: 'pdb-relax-for-node',
      target: relax.target,
      decision: 'Apply',
      settingsHash: hash,
    };
    expect(
      replaceApprovalOps(
        cc,
        ['spec', 'nodes', 'rollout', 'approvals'],
        scaleUp,
        'cp-2',
        { settingsHash: hash },
        next
      )
    ).toEqual([
      { op: 'test', path: '/metadata/generation', value: 4 },
      { op: 'remove', path: '/spec/nodes/rollout/approvals/0' },
      { op: 'add', path: '/spec/nodes/rollout/approvals/-', value: next },
    ]);
  });
});

// Operator v0.7.1: Retry on a failed-fix card retries that record only, with
// the annotation k4all.magesgate.com/retry-remediation (gpillon/k4all-operator#100).
describe('Retry on one failed fix', () => {
  const DEPLOYMENT = remediationFailedFinding().object;
  const fix = { remediation: 'pdb-scale-up', target: DEPLOYMENT };
  const records = () => clusterUpgradeFixFailed().status!.remediations!;
  const failed = () => records().find(r => r.id === 'rm-5be03c')!;

  it("finds the card's record: its fix and target, its node, Failed, in the hop under way", () => {
    expect(retryRecord(records(), fix, 'cp-2', 'v2.5.0')?.id).toBe('rm-5be03c');
    // each part counts
    const other = (changes: object) => ({ ...fix, ...changes });
    expect(
      retryRecord(records(), other({ remediation: 'pdb-relax-for-node' }), 'cp-2', 'v2.5.0')
    ).toBeUndefined();
    for (const target of [
      { ...DEPLOYMENT, name: 'api' },
      { ...DEPLOYMENT, namespace: 'other' },
      { ...DEPLOYMENT, kind: 'StatefulSet' },
      { ...DEPLOYMENT, group: undefined },
    ]) {
      expect(retryRecord(records(), other({ target }), 'cp-2', 'v2.5.0')).toBeUndefined();
    }
    expect(retryRecord(records(), fix, 'cp-3', 'v2.5.0')).toBeUndefined();
    expect(retryRecord(records(), fix, 'cp-2', 'v2.6.0')).toBeUndefined(); // another hop's
    expect(retryRecord(records(), fix, 'cp-2', undefined)).toBeUndefined(); // no hop under way
    for (const phase of ['Applying', 'Applied', 'Restored', 'Superseded']) {
      expect(retryRecord([{ ...failed(), phase }], fix, 'cp-2', 'v2.5.0')).toBeUndefined();
    }
    expect(retryRecord(undefined, fix, 'cp-2', 'v2.5.0')).toBeUndefined();
  });

  it('matches a target of the core group, with or without its empty group', () => {
    const pod = { kind: 'Pod', namespace: 'db', name: 'app-pg-1' };
    const record = { ...failed(), id: 'rm-pod', target: { group: '', ...pod } };
    expect(retryRecord([record], { ...fix, target: pod }, 'cp-2', 'v2.5.0')?.id).toBe('rm-pod');
    const bare = { ...failed(), id: 'rm-bare', target: pod };
    expect(
      retryRecord([bare], { ...fix, target: { group: '', ...pod } }, 'cp-2', 'v2.5.0')?.id
    ).toBe('rm-bare');
  });

  it('reads the ids as the operator does: comma-separated, blanks ignored', () => {
    expect(retryRecordIds(undefined)).toEqual([]);
    expect(retryRecordIds('')).toEqual([]);
    expect(retryRecordIds(' rm-1, ,rm-2 ,')).toEqual(['rm-1', 'rm-2']);
  });

  it('adds an id after the ones still there, once', () => {
    expect(withRetryRecordId(undefined, 'rm-1')).toBe('rm-1');
    expect(withRetryRecordId(' ', 'rm-1')).toBe('rm-1');
    expect(withRetryRecordId('rm-1', 'rm-2')).toBe('rm-1,rm-2');
    expect(withRetryRecordId(' rm-1, ,rm-2', 'rm-3')).toBe('rm-1,rm-2,rm-3');
    expect(withRetryRecordId('rm-1,rm-2', 'rm-1')).toBe('rm-1,rm-2');
  });

  describe('cardRetry', () => {
    it('with retryRemediation: the record, "retry asked" while the annotation names it', () => {
      const cu = clusterUpgradeFixFailed();
      expect(cardRetry(cu, fix, 'cp-2', true)).toEqual({
        kind: 'record',
        id: 'rm-5be03c',
        pending: false,
      });
      cu.metadata.annotations = { 'k4all.magesgate.com/retry-remediation': 'rm-4c1f9a' };
      expect(cardRetry(cu, fix, 'cp-2', true)).toMatchObject({ kind: 'record', pending: false });
      cu.metadata.annotations = { 'k4all.magesgate.com/retry-remediation': 'rm-4c1f9a, rm-5be03c' };
      expect(cardRetry(cu, fix, 'cp-2', true)).toMatchObject({ kind: 'record', pending: true });
      // the wide retry is not this record's
      cu.metadata.annotations = { 'k4all.magesgate.com/retry': '2026-11-17T10:05:00.000Z' };
      expect(cardRetry(cu, fix, 'cp-2', true)).toMatchObject({ kind: 'record', pending: false });
    });

    it('with retryRemediation and no record: no Retry, never the wide one', () => {
      const cu = clusterUpgradeFixFailed();
      cu.status!.currentHop = 'v2.6.0';
      expect(cardRetry(cu, fix, 'cp-2', true)).toEqual({ kind: 'none' });
      cu.status!.currentHop = 'v2.5.0';
      cu.status!.remediations = [];
      expect(cardRetry(cu, fix, 'cp-2', true)).toEqual({ kind: 'none' });
    });

    it('says what each Retry does, as the operator that reads it behaves', () => {
      const record = retryCaption({ kind: 'record', id: 'rm-5be03c', pending: false });
      expect(record).toMatch(/^Retry applies this fix again, and only this one\./);
      // gpillon/k4all-operator#110: a fix retried on a node held by another failed fix waits
      expect(record).toMatch(/If another fix of this node failed too, this one waits/);
      expect(record).toMatch(/A fix you accepted, .* is not applied again: withdraw that answer/);
      expect(retryCaption({ kind: 'wide', pending: false })).toMatch(
        /it also retries a node whose drain failed/
      );
      expect(retryCaption({ kind: 'none' })).toMatch(/^No Retry: /);
      expect(retryCaption(undefined)).toMatch(/^The node-settings rollout has no retry/);
    });

    it('without it (operator v0.7.0): the wide retry, as before', () => {
      const cu = clusterUpgradeFixFailed();
      expect(cardRetry(cu, fix, 'cp-2', false)).toEqual({ kind: 'wide', pending: false });
      // v0.7.0 ignores the record's annotation
      cu.metadata.annotations = { 'k4all.magesgate.com/retry-remediation': 'rm-5be03c' };
      expect(cardRetry(cu, fix, 'cp-2', false)).toEqual({ kind: 'wide', pending: false });
      cu.metadata.annotations = { 'k4all.magesgate.com/retry': '2026-11-17T10:05:00.000Z' };
      expect(cardRetry(cu, fix, 'cp-2', false)).toEqual({ kind: 'wide', pending: true });
      // with no record too: v0.7.0's retry drops every failed record of the node
      cu.status!.remediations = [];
      expect(cardRetry(cu, fix, 'cp-2', false)).toMatchObject({ kind: 'wide' });
    });
  });
});

// gpillon/k4all#204: after Retry on one of two failed fixes of a node,
// k4all-operator drops the retried record and applies nothing new for the
// node while the other failed fix holds it (gpillon/k4all-operator#110).
// The fix is then in no blocker and has no record: the page lists it as
// waiting, from the approvals, the records, the report and the blockers.
describe('a fix that waits while something else holds its node', () => {
  const web = remediationFailedFinding('web').remediations![0];
  const api = remediationFailedFinding('api').remediations![0];

  it('lists an approved fix with no record, and what it waits for', () => {
    const cu = clusterUpgradeRetryWaits();
    const waiting = waitingFixes(cu, 'cp-2');
    expect(waiting).toHaveLength(1);
    expect(waiting[0]).toMatchObject({
      fix: { remediation: 'pdb-scale-up', target: web.target },
      option: web,
      finding: pdbFinding('web'),
      by: 'approval',
      waitsFor: [remediationFailedFinding('api')],
    });
    expect(waitingText(waiting[0], 'cp-2')).toBe(
      'Not applied yet: it waits until the failed fix One replica more on Deployment shop/api is ' +
        'answered (Retry, Accept, or another fix): k4all-operator applies nothing new for cp-2 ' +
        'while something holds it.'
    );
    // nothing waits on the other nodes
    expect(waitingFixes(cu, 'w-1')).toEqual([]);
    expect(waitingFixes(cu, 'nope')).toEqual([]);
  });

  it('lists it once, whatever the number of findings that offer it (a budget per pod)', () => {
    const cu = clusterUpgradeRetryWaits();
    cu.status!.readiness!.nodes![1].findings!.push(pdbFinding('web'));
    expect(waitingFixes(cu, 'cp-2')).toHaveLength(1);
  });

  it('names what holds the node when it is not a failed fix', () => {
    const cu = clusterUpgradeRetryWaits();
    const cp2 = cu.status!.nodes!.find(n => n.name === 'cp-2')!;
    cp2.reason = 'WaitingForApproval';
    cp2.blockers = [pdbFinding('api'), pdbFinding('api')];
    cu.status!.remediations = cu.status!.remediations!.filter(r => r.id !== 'rm-a91e20');
    cu.spec!.approvals = cu.spec!.approvals!.slice(0, 1);
    const waiting = waitingFixes(cu, 'cp-2');
    expect(waiting.map(w => w.fix.target.name)).toEqual(['web']);
    expect(waitingText(waiting[0], 'cp-2')).toBe(
      'Not applied yet: it waits until Budget that never allows on PodDisruptionBudget shop/api ' +
        'is answered: k4all-operator applies nothing new for cp-2 while something holds it.'
    );
  });

  it('lists nothing once the fix has a record: applying, applied, failed, being put back', () => {
    for (const phase of ['Applying', 'Applied', 'Failed', 'Restoring']) {
      const cu = clusterUpgradeRetryWaits();
      cu.status!.remediations!.push({
        id: 'rm-5be03c',
        remediation: 'pdb-scale-up',
        target: web.target,
        node: 'cp-2',
        hop: 'v2.5.0',
        by: 'approval',
        phase,
        message: phase === 'Failed' ? 'apply failed: not ready' : 'set spec.replicas=2',
      });
      expect(waitingFixes(cu, 'cp-2')).toEqual([]);
    }
    // a record of another hop, or put back (applied again then), is none
    for (const r of [
      { hop: 'v2.4.1', phase: 'Applied' },
      { hop: 'v2.5.0', phase: 'Restored' },
    ]) {
      const cu = clusterUpgradeRetryWaits();
      cu.status!.remediations!.push({
        id: 'rm-x',
        remediation: 'pdb-scale-up',
        target: web.target,
        node: 'cp-2',
        by: 'approval',
        ...r,
      });
      expect(waitingFixes(cu, 'cp-2')).toHaveLength(1);
    }
  });

  it('lists nothing while the retry is not read yet: the failed record is still there', () => {
    const cu = clusterUpgradeRetryWaits();
    cu.status!.remediations!.push({ ...clusterUpgradeFixFailed().status!.remediations![2] });
    cu.status!.nodes!.find(n => n.name === 'cp-2')!.blockers!.unshift(remediationFailedFinding());
    expect(waitingFixes(cu, 'cp-2')).toEqual([]);
  });

  it('lists nothing for a failed fix accepted, and for the failed fix that holds the node', () => {
    // web failed again, api accepted for the node: both have a Failed record
    const cu = clusterUpgradeRetryWaits();
    cu.spec!.approvals!.push({
      remediation: 'pdb-scale-up',
      target: api.target,
      node: 'cp-2',
      decision: 'Accept',
      release: 'v2.6.0',
    });
    cu.status!.remediations!.push({ ...clusterUpgradeFixFailed().status!.remediations![2] });
    cu.status!.nodes!.find(n => n.name === 'cp-2')!.blockers = [remediationFailedFinding('web')];
    expect(waitingFixes(cu, 'cp-2')).toEqual([]);
  });

  it('lists nothing for an approval no finding of the node offers', () => {
    const cu = clusterUpgradeRetryWaits();
    cu.status!.readiness!.nodes![1].findings = [pdbFinding('api')];
    expect(waitingFixes(cu, 'cp-2')).toEqual([]);
    // nor without a report of the node
    cu.status!.readiness = undefined;
    expect(waitingFixes(cu, 'cp-2')).toEqual([]);
  });

  it('lists a fix in auto until its finding is accepted, from operator v0.8.3 on', () => {
    const cu = clusterUpgradeRetryWaits();
    const db = cnpgFinding();
    db.remediations![0].mode = 'auto';
    cu.status!.readiness!.nodes![1].findings = [db];
    cu.spec!.approvals = [];
    expect(waitingFixes(cu, 'cp-2', true).map(w => w.by)).toEqual(['auto']);
    // The Accept may name another fix of the finding.
    cu.spec!.approvals = [
      {
        remediation: 'cnpg-add-replica',
        target: db.object,
        node: 'cp-2',
        decision: 'Accept',
        release: 'v2.6.0',
      },
    ];
    expect(waitingFixes(cu, 'cp-2', true)).toEqual([]);
    // Before, k4all-operator applied it all the same.
    expect(waitingFixes(cu, 'cp-2').map(w => w.by)).toEqual(['auto']);
    // An approval wins over the Accept.
    cu.spec!.approvals.push({
      remediation: 'cnpg-disable-pdb',
      target: db.object,
      release: 'v2.6.0',
    });
    expect(waitingFixes(cu, 'cp-2', true).map(w => w.by)).toEqual(['approval']);
  });

  it('lists nothing for an approval that does not count, or a fix turned off', () => {
    const other = clusterUpgradeRetryWaits();
    other.spec!.approvals![0].release = 'v2.5.0';
    expect(waitingFixes(other, 'cp-2')).toEqual([]);
    const otherNode = clusterUpgradeRetryWaits();
    otherNode.spec!.approvals![0].node = 'w-1';
    expect(waitingFixes(otherNode, 'cp-2')).toEqual([]);
    const off = clusterUpgradeRetryWaits();
    off.status!.readiness!.nodes![1].findings![0].remediations![0].mode = 'off';
    expect(waitingFixes(off, 'cp-2')).toEqual([]);
    // an approval for this node counts
    const bound = clusterUpgradeRetryWaits();
    bound.spec!.approvals![0].node = 'cp-2';
    expect(waitingFixes(bound, 'cp-2')).toHaveLength(1);
  });

  it('chooses as the operator does: the first option approved, a failed one skipped', () => {
    const cu = clusterUpgradeRetryWaits();
    const relax = pdbFinding('web').remediations![1];
    cu.spec!.approvals!.push({
      remediation: relax.remediation,
      target: relax.target,
      decision: 'Apply',
      release: 'v2.6.0',
    });
    // both approved: the first in offer order
    expect(waitingFixes(cu, 'cp-2').map(w => w.fix.remediation)).toEqual(['pdb-scale-up']);
    // pdb-scale-up failed for the node in this hop: the next one approved
    cu.status!.remediations!.push({ ...clusterUpgradeFixFailed().status!.remediations![2] });
    expect(waitingFixes(cu, 'cp-2').map(w => w.fix.remediation)).toEqual(['pdb-relax-for-node']);
  });

  it('lists an automatic fix too, as the operator applies it once the node is free', () => {
    const cu = clusterUpgradeRetryWaits();
    cu.spec!.approvals = cu.spec!.approvals!.slice(1);
    const db = cnpgFinding();
    db.remediations![0].mode = 'auto';
    cu.status!.readiness!.nodes![1].findings!.push(db);
    const waiting = waitingFixes(cu, 'cp-2');
    expect(waiting.map(w => [w.fix.remediation, w.by])).toEqual([['cnpg-disable-pdb', 'auto']]);
    // only where the catalog allows auto (pdb-scale-up does not)
    cu.status!.readiness!.nodes![1].findings![0].remediations![0].mode = 'auto';
    expect(waitingFixes(cu, 'cp-2').map(w => w.fix.remediation)).toEqual(['cnpg-disable-pdb']);
  });

  it('lists nothing for a node in its drain (a fix is applied at once then), with no blocker, or with no upgrade', () => {
    const draining = clusterUpgradeRetryWaits();
    draining.status!.nodes!.find(n => n.name === 'cp-2')!.phase = 'Draining';
    expect(waitingFixes(draining, 'cp-2')).toEqual([]);
    const free = clusterUpgradeRetryWaits();
    free.status!.nodes!.find(n => n.name === 'cp-2')!.blockers = [];
    expect(waitingFixes(free, 'cp-2')).toEqual([]);
    const stopped = clusterUpgradeRetryWaits();
    delete stopped.spec!.targetRelease;
    expect(waitingFixes(stopped, 'cp-2')).toEqual([]);
  });

  it('lists nothing for a finding that is itself among what holds the node', () => {
    // just approved: the operator has not read it yet, and lists it still
    const cu = clusterUpgradeRetryWaits();
    cu.status!.nodes!.find(n => n.name === 'cp-2')!.blockers!.push(pdbFinding('web'));
    expect(waitingFixes(cu, 'cp-2')).toEqual([]);
  });
});

describe('the Capacity finding (gpillon/k4all#226)', () => {
  const capacity = (kind: string, name: string): Finding => ({
    severity: 'Disrupts',
    kind: 'Capacity',
    object: { kind, name, ...(kind === 'VirtualMachine' ? { namespace: 'lab' } : {}) },
  });

  it('says a preempted VM stays down until room frees on its own node', () => {
    const text = findingAdvice(capacity('VirtualMachine', 'gpu-01'), 'cp-1').advice!;
    expect(text).toMatch(/stays down until room frees on its own node/);
    expect(text).toMatch(/free the room by hand/);
    expect(text).not.toMatch(/Pending until the node is back/);
  });

  it('keeps the text about the room on the other nodes for the node', () => {
    const text = findingAdvice(capacity('Node', 'w-1'), 'cp-1').advice!;
    expect(text).toMatch(/some pods stay Pending until the node is back/);
    expect(text).toMatch(/preempted on another node stays Pending longer/);
  });
});
