import { capabilitiesOf } from './capabilities';
import {
  buildRows,
  componentActivation,
  componentNotice,
  componentNotices,
  displayState,
  groupNotices,
  installedVersionText,
  installedView,
  needsAttention,
  NOT_SEEN_STATE,
  releaseNotSeen,
  releaseVersion,
  removalBlockers,
  stateTitle,
  summarize,
  UNMANAGED_REASON,
  upgradeProgress,
  visibleRows,
} from './components';
import { defaultClusterConfig, releaseManifest, releaseManifestV270 } from './fixtures';
import { setIn } from './objects';
import { compareSemver, parseSemver, sameVersion } from './semver';
import { ClusterConfigSpec, ComponentSpec, ComponentStatus } from './types';

const calico = (): ClusterConfigSpec => defaultClusterConfig().spec!;
const cilium = (): ClusterConfigSpec => setIn(calico(), ['networking', 'cni', 'type'], 'cilium');
const spec = (extra: Partial<ComponentSpec> = {}): ComponentSpec => ({
  type: 'helm',
  version: '1.0.0',
  ...extra,
});

describe('componentActivation (port of the operator shouldInstall)', () => {
  it('installs only the selected CNI and its CLI', () => {
    expect(componentActivation('calico', spec(), calico()).active).toBe(true);
    expect(componentActivation('cilium', spec(), calico())).toMatchObject({
      active: false,
      reason: 'Not used: the CNI is calico.',
    });
    expect(componentActivation('cilium-cli', spec(), cilium()).active).toBe(true);
    expect(componentActivation('calico', spec(), cilium()).active).toBe(false);
  });

  it('installs kube-vip only for HA type kubevip', () => {
    expect(componentActivation('kube-vip', spec(), calico()).active).toBe(false);
    expect(
      componentActivation('kube-vip', spec(), setIn(calico(), ['cluster', 'ha', 'type'], 'kubevip'))
        .active
    ).toBe(true);
  });

  it('skips MetalLB on Cilium without dedicated IPs (traefik, nginx or cilium keys)', () => {
    expect(componentActivation('metallb', spec(), calico()).active).toBe(true);
    expect(componentActivation('metallb', spec(), cilium()).active).toBe(false);
    expect(
      componentActivation(
        'metallb',
        spec(),
        setIn(cilium(), ['ingress', 'nginx', 'dedicatedIP'], '10.0.0.1')
      ).active
    ).toBe(true);
    // operator v0.4.0 counts the Traefik IP too (k4all-operator#7)
    expect(
      componentActivation(
        'metallb',
        spec(),
        setIn(cilium(), ['ingress', 'traefik', 'dedicatedIP'], '10.0.0.1')
      ).active
    ).toBe(true);
  });

  it('follows feature gates, then the name-based fallbacks', () => {
    const gated = spec({ featureGate: 'virt' });
    expect(componentActivation('kubevirt', gated, calico())).toMatchObject({
      active: false,
      feature: 'virt',
    });
    expect(
      componentActivation('kubevirt', gated, setIn(calico(), ['features', 'virt', 'enabled'], true))
        .active
    ).toBe(true);
    expect(componentActivation('argocd', spec(), calico())).toMatchObject({
      active: false,
      feature: 'argocd',
    });
    expect(
      componentActivation(
        'ovs-cni',
        spec(),
        setIn(calico(), ['features', 'ovsCni', 'enabled'], true)
      ).active
    ).toBe(true);
    expect(componentActivation('x', spec({ featureGate: 'nope' }), calico()).active).toBe(false);
    expect(componentActivation('traefik', spec(), calico()).active).toBe(true);
  });

  // Operator v0.6.0 engine.FeatureEnabled: the rook gate is features.rook.enabled
  // (a pointer: absent on clusters without Rook, and pruned by older CRDs).
  it('follows features.rook.enabled for the rook gate', () => {
    const rook = spec({ featureGate: 'rook' });
    expect(componentActivation('cairn', rook, calico())).toEqual({
      active: false,
      feature: 'rook',
      reason: 'Rook/Ceph storage is off.',
    });
    const on = setIn(calico(), ['features', 'rook', 'enabled'], true);
    expect(componentActivation('rook-ceph', rook, on)).toEqual({ active: true, feature: 'rook' });
  });

  it("leaves Hangar's node agent out when features.virt.hangar.nodeAgent is false", () => {
    const virt = spec({ featureGate: 'virt' });
    const on = setIn(calico(), ['features', 'virt', 'enabled'], true);
    // absent: the release default installs it with virt
    expect(componentActivation('hangar-node-agent', virt, on).active).toBe(true);
    expect(
      componentActivation(
        'hangar-node-agent',
        virt,
        setIn(on, ['features', 'virt', 'hangar', 'nodeAgent'], true)
      ).active
    ).toBe(true);
    expect(
      componentActivation(
        'hangar-node-agent',
        virt,
        setIn(on, ['features', 'virt', 'hangar', 'nodeAgent'], false)
      )
    ).toEqual({
      active: false,
      feature: 'virt',
      reason: "Hangar's node agent is turned off (features.virt.hangar.nodeAgent: false).",
    });
    // virt off says so first
    expect(componentActivation('hangar-node-agent', virt, calico()).reason).toBe(
      'Virtualization is off.'
    );
  });

  // Operator v0.6.0 gate virtMetadata (k4all-metadata): virt and
  // features.virt.metadata.enabled.
  it('installs the metadata service with the virtMetadata gate', () => {
    const gated = spec({ type: 'manifest', featureGate: 'virtMetadata' });
    const on = setIn(calico(), ['features', 'virt', 'enabled'], true);
    expect(componentActivation('k4all-metadata', gated, calico())).toEqual({
      active: false,
      feature: 'virt',
      reason: 'Virtualization is off.',
    });
    expect(componentActivation('k4all-metadata', gated, on)).toEqual({
      active: false,
      feature: 'virt',
      reason: 'The metadata service is off (features.virt.metadata.enabled).',
    });
    expect(
      componentActivation(
        'k4all-metadata',
        gated,
        setIn(on, ['features', 'virt', 'metadata', 'enabled'], true)
      )
    ).toEqual({ active: true, feature: 'virt' });
  });

  // Gate snapshots (snapshot-controller): virt or Rook (operator v0.6.0), NFS (v0.7.0), or
  // Velero (the operator that brings features.velero).
  it('installs what the snapshots gate covers with virt, Rook, NFS or Velero', () => {
    const sc = spec({ type: 'manifest', featureGate: 'snapshots' });
    const anyOf = ['virt', 'rook', 'nfs', 'velero'];
    expect(componentActivation('snapshot-controller', sc, calico())).toEqual({
      active: false,
      anyOf,
      reason: 'Needs Virtualization, Rook/Ceph storage, NFS storage or Velero backups.',
    });
    for (const feature of anyOf) {
      expect(
        componentActivation(
          'snapshot-controller',
          sc,
          setIn(calico(), ['features', feature, 'enabled'], true)
        )
      ).toEqual({ active: true, anyOf });
    }
    // like the operator, the gate decides, not the name
    expect(
      componentActivation(
        'snapshot-controller',
        spec({ featureGate: 'virt' }),
        setIn(calico(), ['features', 'rook', 'enabled'], true)
      ).active
    ).toBe(false);
  });

  it("leaves Hangar's node agent out with nodeAgent false whatever its gate (by name, as the operator)", () => {
    const off = setIn(calico(), ['features', 'virt', 'hangar', 'nodeAgent'], false);
    expect(componentActivation('hangar-node-agent', spec({ type: 'manifest' }), off)).toEqual({
      active: false,
      reason: "Hangar's node agent is turned off (features.virt.hangar.nodeAgent: false).",
    });
  });

  it('says what the kubevirt-manager removal keeps (k4all v2.7.0)', () => {
    const removed = spec({ type: 'manifest', management: 'Removed', featureGate: 'virt' });
    const reason = componentActivation('kubevirt-manager', removed, calico()).reason!;
    expect(reason).toMatch(/^Removed: replaced by Hangar\./);
    expect(reason).toMatch(/vm-standard and vm-preemptible while VMs or pods name them/);
    expect(reason).toMatch(/images\.kubevirt-manager\.io/);
    expect(componentActivation('traefik', spec({ management: 'Removed' }), calico()).reason).toBe(
      'Removed: the operator uninstalls it.'
    );
  });

  it('leaves Unmanaged and Removed components out', () => {
    expect(componentActivation('traefik', spec({ management: 'Unmanaged' }), calico()).active).toBe(
      false
    );
    expect(componentActivation('traefik', spec({ management: 'Removed' }), calico()).active).toBe(
      false
    );
  });
});

// k4all#190: the release sets kube-vip to Unmanaged (k4all-release.yaml) and
// the operator marks it so, also on clusters that do not use it.
describe('kube-vip, Unmanaged by the release', () => {
  const kubeVip = (config: ClusterConfigSpec) => {
    const rm = releaseManifest();
    rm.spec!.components['kube-vip'] = {
      ...rm.spec!.components['kube-vip'],
      management: 'Unmanaged',
    };
    rm.status!.components!['kube-vip'] = {
      state: 'Unmanaged',
      message: 'lifecycle not managed by operator',
    };
    return buildRows(rm, config).find(r => r.name === 'kube-vip')!;
  };

  it('is not used, and needs no attention, with control plane HA none', () => {
    const row = kubeVip(calico());
    expect(row.activation).toMatchObject({
      active: false,
      notUsed: true,
      reason: 'Not used: control plane HA is none.',
    });
    expect(row.state).toEqual({ label: 'Off', tone: 'neutral', busy: false });
    expect(stateTitle(row)).toBe('Not used: control plane HA is none.');
    expect(needsAttention(row)).toBe(false);
    expect(summarize([row])).toMatchObject({ unmanaged: 0, off: 1 });
  });

  it('is not used with keepalived either', () => {
    const row = kubeVip(setIn(calico(), ['cluster', 'ha', 'type'], 'keepalived'));
    expect(row.activation.reason).toBe(
      'Not used: control plane HA is keepalived, which is not supported from k4all v2.8.0.'
    );
    expect(needsAttention(row)).toBe(false);
  });

  it('is Unmanaged by design with HA kube-vip: says why, needs no attention', () => {
    const row = kubeVip(setIn(calico(), ['cluster', 'ha', 'type'], 'kubevip'));
    // an info pill, not a warning: the hop writes its static pod
    expect(row.state).toEqual({ label: 'Unmanaged', tone: 'info', busy: false });
    expect(row.activation).toEqual({
      active: false,
      byDesign: true,
      reason: UNMANAGED_REASON['kube-vip'],
    });
    expect(row.activation.reason).toMatch(/^Unmanaged by design: /);
    expect(row.activation.reason).toMatch(/at each hop/);
    expect(row.activation.reason).toMatch(/docs\/upgrades\.md, kube-vip on HA clusters/);
    expect(stateTitle(row)).toBe('lifecycle not managed by operator');
    expect(needsAttention(row)).toBe(false);
    expect(summarize([row])).toMatchObject({ unmanaged: 1, off: 0 });
  });

  it('runs when HA is kube-vip and it is Managed', () => {
    const on = setIn(calico(), ['cluster', 'ha', 'type'], 'kubevip');
    expect(componentActivation('kube-vip', spec({ type: 'static-pod' }), on)).toEqual({
      active: true,
    });
  });

  it('still flags a component the user set Unmanaged', () => {
    const rm = releaseManifest();
    rm.spec!.components.traefik = { ...rm.spec!.components.traefik, management: 'Unmanaged' };
    rm.status!.components!.traefik = {
      state: 'Unmanaged',
      message: 'lifecycle not managed by operator',
    };
    const row = buildRows(rm, calico()).find(r => r.name === 'traefik')!;
    expect(row.activation.reason).toBe('Unmanaged: the operator leaves it alone.');
    expect(row.state).toEqual({ label: 'Unmanaged', tone: 'warning', busy: false });
    expect(needsAttention(row)).toBe(true);
    expect(summarize([row]).unmanaged).toBe(1);
  });
});

describe('needsAttention', () => {
  const rows = buildRows(releaseManifest(), calico());
  const row = (name: string) => rows.find(r => r.name === name)!;

  it('flags failed, busy and upgrading components, not settled or off ones', () => {
    const rm = releaseManifest();
    rm.status!.components!.traefik = { state: 'Failed', message: 'helm upgrade failed' };
    const failed = buildRows(rm, calico()).find(r => r.name === 'traefik')!;
    expect(needsAttention(failed)).toBe(true);
    expect(rows.filter(needsAttention).every(r => r.state.busy || !!r.upgrade)).toBe(true);
    expect(needsAttention(row('cilium'))).toBe(false);
  });
});

describe('semver', () => {
  it('parses leniently and orders pre-releases first', () => {
    expect(parseSemver('v1.2')).toEqual({ major: 1, minor: 2, patch: 0, prerelease: [] });
    expect(parseSemver('latest')).toBeNull();
    expect(compareSemver(parseSemver('1.0.0-rc.1')!, parseSemver('1.0.0')!)).toBeLessThan(0);
    expect(compareSemver(parseSemver('1.0.0-rc.2')!, parseSemver('1.0.0-rc.10')!)).toBeLessThan(0);
    expect(sameVersion('v0.46.0', '0.46.0')).toBe(true);
  });
});

describe('upgradeProgress (port of engine.UpgradeStep)', () => {
  const certManager = releaseManifest().spec!.components!['cert-manager'];

  it('lists the path versions strictly between installed and target, then the target', () => {
    expect(upgradeProgress(certManager, 'v1.17.4')).toEqual({
      remaining: ['v1.18.6', 'v1.19.6', 'v1.20.5', 'v1.21.3'],
      next: 'v1.18.6',
    });
  });

  it('is null at the target and for fresh installs', () => {
    expect(upgradeProgress(certManager, 'v1.21.3')).toBeNull();
    expect(upgradeProgress(certManager, undefined)).toBeNull();
  });

  it('goes straight to the target for downgrades and non-semver versions', () => {
    expect(upgradeProgress(certManager, 'v1.22.0')).toEqual({
      remaining: ['v1.21.3'],
      next: 'v1.21.3',
    });
    expect(upgradeProgress({ type: 'manifest', version: 'main' }, 'abc')).toEqual({
      remaining: ['main'],
      next: 'main',
    });
  });
});

describe('buildRows and summarize', () => {
  const rows = buildRows(releaseManifest(), calico());
  const row = (name: string) => rows.find(r => r.name === name)!;

  it('computes reverse dependencies over active components only', () => {
    expect(row('cert-manager').requiredBy).toEqual(['headlamp', 'traefik']);
    expect(row('traefik').dependsOn).toEqual(['cert-manager', 'metallb']); // ingress-nginx is Removed
    expect(row('metallb').dependsOn).toEqual(['calico']); // cilium is inactive on calico
  });

  it('shows upgrade progress and state', () => {
    expect(row('cert-manager').upgrade?.next).toBe('v1.18.6');
    expect(row('cert-manager').state).toEqual({ label: 'Upgrading', tone: 'info', busy: true });
    expect(row('kubevirt').state.label).toBe('Off');
    expect(row('ingress-nginx').management).toBe('Removed');
  });

  it('summarizes the release', () => {
    const s = summarize(rows);
    expect(s.total).toBe(21);
    expect(s.installed).toBe(6);
    expect(s.failed).toBe(0);
    expect(s.upgrading).toBe(1);
  });

  it('does not count as installed what waits to be uninstalled', () => {
    const rm = releaseManifest();
    rm.status!.components!.kubevirt = { state: 'Installed', message: 'installed successfully' };
    const before = summarize(rows);
    expect(summarize(buildRows(rm, calico()))).toMatchObject({
      active: before.active,
      installed: before.installed,
    });
  });

  it('marks a pending force-resync', () => {
    const rm = releaseManifest();
    rm.metadata.annotations = { 'k4all.magesgate.com/force-resync': 'traefik' };
    const r = buildRows(rm, calico());
    expect(r.find(x => x.name === 'traefik')!.resyncPending).toBe(true);
    expect(r.find(x => x.name === 'headlamp')!.resyncPending).toBe(false);
  });

  // gpillon/k4all-operator#216: the first minute of a cluster patch.
  it('shows no state of the generation before as the state of this release', () => {
    const rm = releaseManifest();
    rm.metadata.generation = 8;
    const ready = rm.status!.conditions![0];
    expect(releaseNotSeen(rm)).toBe(false); // an operator that writes no number
    ready.observedGeneration = 8;
    expect(releaseNotSeen(rm)).toBe(false);
    expect(buildRows(rm, calico())).toEqual(rows);

    ready.observedGeneration = 7;
    rm.status!.components!.metallb = { state: 'Failed', message: 'of the release before' };
    expect(releaseNotSeen(rm)).toBe(true);
    const old = buildRows(rm, calico());
    const at = (name: string) => old.find(r => r.name === name)!;
    for (const name of ['calico', 'metallb', 'cert-manager', 'traefik']) {
      expect(at(name).state, name).toBe(NOT_SEEN_STATE);
      expect(stateTitle(at(name))).toBe('The operator has not looked at this release yet.');
    }
    expect(at('metallb').status?.message).toBeUndefined();
    expect(at('kubevirt').state.label).toBe('Off');
    expect(at('ingress-nginx').state.label).toBe('Removed');
    expect(at('calico').installedVersion).toBe('v3.33.1');
    expect(summarize(old)).toMatchObject({ installed: 0, failed: 0, busy: 0 });
  });
});

// gpillon/k4all#202: k4all-operator writes the Unmanaged status without
// installedVersion (and reads that empty field when it is set back to
// Managed): an Unmanaged component is never "not installed".
describe('installedView', () => {
  const NOT_MANAGED =
    'uninstall refused: k4all-operator does not manage it (Unmanaged) and uninstalls nothing it ' +
    'does not manage: switch it to Managed first, then to Removed';
  const rowOf = (
    name: string,
    spec: Partial<ComponentSpec>,
    status: ComponentStatus | undefined,
    config = calico()
  ) => {
    const rm = releaseManifest();
    rm.spec!.components[name] = { ...rm.spec!.components[name], ...spec } as ComponentSpec;
    if (status) {
      rm.status!.components![name] = status;
    } else {
      delete rm.status!.components![name];
    }
    return buildRows(rm, config).find(r => r.name === name)!;
  };

  it('shows the version k4all-operator recorded', () => {
    const row = rowOf('traefik', {}, { state: 'Installed', installedVersion: '42.4.0' });
    expect(installedView(row)).toEqual({ kind: 'version', version: '42.4.0' });
    expect(installedVersionText(installedView(row))).toBe('42.4.0');
  });

  it('says an Unmanaged component is not tracked, never "not installed"', () => {
    const row = rowOf(
      'traefik',
      { management: 'Unmanaged' },
      { state: 'Unmanaged', message: 'lifecycle not managed by operator' }
    );
    expect(installedView(row)).toEqual({ kind: 'untracked' });
    expect(installedVersionText(installedView(row))).toBe('not tracked while Unmanaged');
  });

  it('says so for a removal k4all-operator refused: the state stays Unmanaged', () => {
    const row = rowOf(
      'traefik',
      { management: 'Removed' },
      { state: 'Unmanaged', message: NOT_MANAGED }
    );
    expect(installedView(row).kind).toBe('untracked');
  });

  it('says so as soon as the component is set Unmanaged, before the operator writes its state', () => {
    const row = rowOf('traefik', { management: 'Unmanaged' }, { state: 'Installed' });
    expect(installedView(row).kind).toBe('untracked');
    // a version still recorded is shown
    const kept = rowOf(
      'traefik',
      { management: 'Unmanaged' },
      { state: 'Installed', installedVersion: '42.4.0' }
    );
    expect(installedView(kept)).toEqual({ kind: 'version', version: '42.4.0' });
  });

  it('says so for kube-vip, Unmanaged by the release, used or not', () => {
    for (const ha of ['none', 'kubevip']) {
      const row = rowOf(
        'kube-vip',
        { management: 'Unmanaged' },
        { state: 'Unmanaged', message: 'lifecycle not managed by operator' },
        setIn(calico(), ['cluster', 'ha', 'type'], ha)
      );
      expect(installedVersionText(installedView(row))).toBe('not tracked while Unmanaged');
    }
  });

  it('does not call an installed component with no version recorded "not installed"', () => {
    const row = rowOf('traefik', {}, { state: 'Installed' });
    expect(installedView(row)).toEqual({ kind: 'unrecorded' });
    expect(installedVersionText(installedView(row))).toBe('installed, version not recorded');
  });

  it('says "not installed" only for a component that is not', () => {
    expect(installedView(rowOf('kubevirt', {}, { state: 'Skipped' })).kind).toBe('none');
    expect(installedView(rowOf('traefik', {}, undefined)).kind).toBe('none');
    expect(installedView(rowOf('traefik', {}, { state: 'Pending' })).kind).toBe('none');
    expect(installedVersionText({ kind: 'none' })).toBe('not installed');
  });
});

describe('componentNotice', () => {
  // The prefixes k4all-operator v0.6.0 writes (release_controller.go): a refused
  // uninstall keeps the component installed; "waiting: " is a neutral wait (D23).
  it('reads refused uninstalls and waits from the status message', () => {
    expect(
      componentNotice({ state: 'Installed', message: 'uninstall refused: 2 VirtualMachines exist' })
    ).toEqual({ kind: 'refused', text: '2 VirtualMachines exist' });
    expect(
      componentNotice({ state: 'Installed', message: 'waiting: fewer than 3 schedulable nodes' })
    ).toEqual({ kind: 'waiting', text: 'fewer than 3 schedulable nodes' });
    expect(componentNotice({ state: 'Failed', message: 'helm: timeout' })).toBeUndefined();
    expect(componentNotice(undefined)).toBeUndefined();
  });

  it('reads an uninstall queued behind another component (#96) as uninstalling', () => {
    const status = {
      state: 'Installed',
      message: 'uninstall queued: waiting for hangar to be uninstalled first',
    };
    expect(componentNotice(status)).toEqual({
      kind: 'queued',
      text: 'waiting for hangar to be uninstalled first',
    });
    expect(displayState(status, { active: false })).toEqual({
      label: 'Uninstall queued',
      tone: 'info',
      busy: true,
    });
  });

  // #96: every member of a held group carries the same message.
  it('groups the members that carry the same message, naming them only when it does not', () => {
    const same = 'kubevirt: 2 VirtualMachines exist; cdi: 1 DataVolume exists';
    expect(
      groupNotices([
        { name: 'cdi', kind: 'refused', text: same },
        { name: 'kubevirt', kind: 'refused', text: same },
        { name: 'hangar', kind: 'refused', text: same },
        { name: 'rook-ceph', kind: 'refused', text: 'a CephCluster exists' },
      ])
    ).toEqual([
      { kind: 'refused', names: ['cdi', 'hangar', 'kubevirt'], text: same, label: same },
      {
        kind: 'refused',
        names: ['rook-ceph'],
        text: 'a CephCluster exists',
        label: 'rook-ceph: a CephCluster exists',
      },
    ]);
  });

  it('lists every component with one, by name', () => {
    const rm = releaseManifestV270();
    rm.status!.components!.kubevirt = {
      state: 'Installed',
      message: 'uninstall refused: VMs exist',
    };
    rm.status!.components!['rook-ceph'] = { state: 'Installed', message: 'waiting: 1 node' };
    expect(componentNotices(rm)).toEqual([
      { name: 'kubevirt', kind: 'refused', text: 'VMs exist' },
      { name: 'rook-ceph', kind: 'waiting', text: '1 node' },
    ]);
  });
});

describe('categories', () => {
  it('files the k4all v2.7.0 components', () => {
    const rows = buildRows(releaseManifestV270(), calico());
    const category = (name: string) => rows.find(r => r.name === name)!.category;
    expect(category('hangar')).toBe('Virtualization');
    expect(category('hangar-node-agent')).toBe('Virtualization');
    expect(category('k4all-metadata')).toBe('Virtualization');
    expect(category('cairn')).toBe('Storage');
    expect(category('rook-ceph')).toBe('Storage');
    expect(category('ceph-csi-drivers')).toBe('Storage');
    expect(category('snapshot-controller')).toBe('Storage');
    expect(rows.filter(r => r.category === 'Other').map(r => r.name)).toEqual([]);
  });
});

describe('displayState', () => {
  it('maps operator states to labels and tones', () => {
    expect(displayState({ state: 'Failed' }, { active: true }).tone).toBe('error');
    expect(displayState({ state: 'Unmanaged' }, { active: false }).tone).toBe('warning');
    expect(displayState(undefined, { active: true }).label).toBe('Not reconciled yet');
    expect(displayState(undefined, { active: false }).label).toBe('Off');
  });
});

describe('removalBlockers', () => {
  const rows = buildRows(releaseManifest(), calico());
  const blockers = (name: string) => removalBlockers(rows.find(r => r.name === name)!, calico());

  it('protects the operator, the dashboard, the CNI and dependencies', () => {
    expect(blockers('k4all-operator')[0]).toMatch(/operator itself/);
    expect(blockers('headlamp')[0]).toMatch(/dashboard/);
    expect(blockers('calico')).toContain('It is the cluster CNI.');
    expect(blockers('cert-manager')).toContain('Required by headlamp, traefik.');
  });

  it('points feature components to the feature switch', () => {
    expect(blockers('kubevirt')).toEqual(['Turn off Virtualization in Settings instead.']);
    const v270 = buildRows(releaseManifestV270(), calico());
    expect(removalBlockers(v270.find(r => r.name === 'rook-ceph')!, calico())).toEqual([
      'Turn off Rook/Ceph storage in Settings > Storage instead.',
    ]);
  });

  it('points Multus and OVS CNI to their switch only where the operator can remove them', () => {
    const on = setIn(calico(), ['features', 'ovsCni', 'enabled'], true);
    const all = buildRows(releaseManifest(), on);
    for (const name of ['multus-cni', 'ovs-cni']) {
      const row = all.find(r => r.name === name)!;
      const of = (version: string) => removalBlockers(row, on, capabilitiesOf(version)).join(' ');
      expect(of('v0.8.0-rc.2')).toMatch(/cannot be removed on a running cluster in this version/);
      expect(of('v0.7.5')).toMatch(/Do not turn OVS secondary networks off in Settings either/);
      expect(of('v0.8.0') + of('v0.7.5')).not.toMatch(/instead/);
      expect(of('v0.9.0')).toMatch(/Turn off OVS secondary networks in Settings instead\./);
      expect(of('v0.9.0')).not.toMatch(/no new pod/);
    }
  });

  it('allows removing a leaf component', () => {
    expect(blockers('kube-vip')).toEqual([]);
  });
});

describe('releaseVersion', () => {
  it('reads the k4all release from the OS image tag', () => {
    expect(releaseVersion(releaseManifest())).toBe('v2.6.0');
    const rm = releaseManifest();
    rm.spec!.osImage!.imageTag = 'latest';
    expect(releaseVersion(rm)).toBeNull();
  });
});

describe('visibleRows', () => {
  it('hides components the release Removed unless asked', () => {
    const rows = buildRows(releaseManifest(), defaultClusterConfig().spec!);
    expect(rows.some(r => r.name === 'ingress-nginx')).toBe(true);
    expect(visibleRows(rows, false).some(r => r.name === 'ingress-nginx')).toBe(false);
    expect(visibleRows(rows, false).some(r => r.name === 'kubevirt-manager')).toBe(false);
    expect(visibleRows(rows, false)).toHaveLength(rows.length - 2);
    expect(visibleRows(rows, true)).toHaveLength(rows.length);
  });
});
