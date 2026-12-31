/*
 * The CNI and the main bridge in Settings: what runs, the operator's
 * refusals, and the cold switch (status.cniSwitch) with its approval.
 */

import { ApiProxy, Router } from '@kinvolk/headlamp-plugin/lib';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import React from 'react';
import { vi } from 'vitest';
import { capabilitiesOf } from '../../model/capabilities';
import { describeChanges } from '../../model/changes';
import {
  activeCNI,
  approvalProblem,
  canAskForSwitch,
  cniChangeContext,
  cniRefusal,
  mainBridgeRefusal,
  parseSwitchApproval,
  secondaryNetworksOn,
  secondaryNetworksRefusal,
  secondaryNetworksRemoving,
  specAsRuns,
  switchStage,
} from '../../model/cni';
import { buildRows } from '../../model/components';
import { defaultClusterConfig, releaseManifest } from '../../model/fixtures';
import { setIn } from '../../model/objects';
import { ClusterConfigObject, CNISwitchStatus, Finding } from '../../model/types';
import { FeaturesSection } from './FeaturesSection';
import { InstallTimeSection } from './InstallTimeSection';
import { NetworkingSection } from './NetworkingSection';

const history = vi.hoisted(() => ({ push: vi.fn() }));
vi.mock('@iconify/react', () => ({ Icon: () => null }));
vi.mock('react-router-dom', () => ({ useHistory: () => history }));
vi.mock('@kinvolk/headlamp-plugin/lib', () => ({
  ApiProxy: { request: vi.fn() },
  Router: { createRouteURL: vi.fn((name: string) => `/route/${name}`) },
}));
vi.mock('../../api/resources', () => ({
  apiPath: (resource: string, name: string) =>
    `/apis/k4all.magesgate.com/v1alpha1/${resource}/${name}`,
}));

const V080 = capabilitiesOf('v0.8.0');
const V075 = capabilitiesOf('v0.7.5');
const V090 = capabilitiesOf('v0.9.0');
const REFUSED = 'spec.networking.cni.type asks for cilium, and the cluster runs calico.';
const BRIDGE_REFUSED =
  'features.ovsBridge.enabled only says what the install started with. The main bridge of this ' +
  'install cannot be changed or removed in this version. Set the field back to true.';

/** A cluster that runs active and asks for type. */
function cluster(type: string, active: string, view?: CNISwitchStatus): ClusterConfigObject {
  const cc = defaultClusterConfig();
  cc.metadata.generation = 7;
  cc.metadata.resourceVersion = '4711';
  cc.spec = setIn(cc.spec!, ['networking', 'cni', 'type'], type);
  cc.status = { ...cc.status, conditions: [], activeCNI: active, cniSwitch: view };
  return cc;
}

function refuse(cc: ClusterConfigObject, type: string, message: string): ClusterConfigObject {
  cc.status!.conditions!.push({
    type,
    status: 'False',
    reason: 'Refused',
    message,
    observedGeneration: 7,
  });
  return cc;
}

function props(cc: ClusterConfigObject, caps = V080) {
  return {
    cc,
    base: cc.spec!,
    draft: cc.spec!,
    update: vi.fn(),
    disabled: false,
    issues: [],
    status: cc.status,
    caps,
    nodeConfigs: [],
    components: releaseManifest().spec!.components!,
  };
}

const finding = (severity: string, kind: string, message: string, name = ''): Finding => ({
  severity,
  kind,
  message,
  object: { kind: name ? 'VirtualMachine' : 'Cluster', name },
});

function waiting(extra: Partial<CNISwitchStatus> = {}): CNISwitchStatus {
  return {
    from: 'calico',
    to: 'cilium',
    phase: 'WaitingForApproval',
    message: 'the switch waits for an approval',
    findings: [
      finding('Disrupts', 'ClusterStops', 'about 8 minutes'),
      finding('Disrupts', 'VMsRunning', 'it shuts down', 'web-1'),
      finding('Disrupts', 'VMsRunning', 'it shuts down', 'web-2'),
      finding('Info', 'MetalLBStays', 'MetalLB stays'),
    ],
    ...extra,
  };
}

describe('what runs', () => {
  it('is status.activeCNI, not the type of the spec', () => {
    render(<NetworkingSection {...props(cluster('cilium', 'calico'))} />);
    expect(screen.getByText('Running')).toBeTruthy();
    expect(screen.getByText('calico')).toBeTruthy();
    // the options of Cilium do not apply to a cluster that runs Calico
    expect(screen.queryByRole('checkbox', { name: 'Hubble' })).toBeNull();
    expect(screen.getByText(/apply to Cilium\s+clusters only/)).toBeTruthy();
  });

  it('is not read from an operator before v0.8.0, which copies the spec', () => {
    const cc = cluster('calico', 'calico');
    expect(activeCNI(cc, V075)).toBeUndefined();
    render(<NetworkingSection {...props(cc, V075)} />);
    expect(screen.queryByText('Running')).toBeNull();
    expect(screen.getByText('calico')).toBeTruthy();
  });

  it('has words for no CNI and for two', () => {
    const none = render(<NetworkingSection {...props(cluster('calico', 'none'))} />);
    expect(screen.getByText('none yet')).toBeTruthy();
    none.unmount();
    render(<NetworkingSection {...props(cluster('calico', 'mixed'))} />);
    expect(screen.getByText('parts of calico and of cilium')).toBeTruthy();
  });
});

describe('a refused change of the CNI', () => {
  it('shows the message and puts the type back in the draft', () => {
    const p = props(refuse(cluster('cilium', 'calico'), 'CNISwitch', REFUSED));
    const { rerender } = render(<NetworkingSection {...p} />);
    expect(screen.getByText(REFUSED)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Put the type back to calico' }));
    const draft = p.update.mock.calls[0][0](p.draft);
    expect(draft.networking.cni.type).toBe('calico');
    rerender(<NetworkingSection {...p} draft={draft} />);
    expect(screen.queryByRole('button', { name: /Put the type back/ })).toBeNull();
  });

  it('offers no type when parts of both are there', () => {
    render(
      <NetworkingSection {...props(refuse(cluster('calico', 'mixed'), 'CNISwitch', 'two CNIs'))} />
    );
    expect(screen.getByText('two CNIs')).toBeTruthy();
    // nobody asked for a change
    expect(screen.getByText('The cluster has parts of two CNIs')).toBeTruthy();
    expect(screen.queryByText('The change of the CNI is refused')).toBeNull();
    expect(screen.queryByRole('button', { name: /Put the type back/ })).toBeNull();
  });

  it('is over once the spec is what runs, also before the operator looks again', () => {
    expect(cniRefusal(refuse(cluster('calico', 'calico'), 'CNISwitch', REFUSED))).toBeNull();
  });

  it('does not show the message of an edit before this one', () => {
    const cc = refuse(cluster('cilium', 'calico'), 'CNISwitch', REFUSED);
    expect(cniRefusal(cc)).toEqual({ message: REFUSED, putBack: 'calico' });
    cc.metadata.generation = 8;
    expect(cniRefusal(cc)).toBeNull();
  });

  it('does not offer the button to a user who may not change the settings', () => {
    const p = props(refuse(cluster('cilium', 'calico'), 'CNISwitch', REFUSED));
    render(<NetworkingSection {...p} disabled />);
    expect(
      (screen.getByRole('button', { name: /Put the type back/ }) as HTMLButtonElement).disabled
    ).toBe(true);
  });
});

describe('the main bridge in Settings', () => {
  const withFlag = (on: boolean) => {
    const cc = cluster('calico', 'calico');
    cc.spec = setIn(cc.spec!, ['features', 'ovsBridge', 'enabled'], on);
    return cc;
  };

  /** A NetworkBridge ovs-bridge whose nodes are in this phase. */
  const bridges = (phase: string) => [
    { metadata: { name: 'ovs-bridge' }, status: { nodes: [{ name: 'cp-1', phase }] } },
  ];

  it('is a link to the Network page where k4all made it', () => {
    render(<FeaturesSection {...props(withFlag(true))} bridges={bridges('Ready')} />);
    expect(screen.queryByRole('checkbox', { name: /bridge/i })).toBeNull();
    expect(screen.getByText(/with every other bridge/)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Network page' }));
    expect(Router.createRouteURL).toHaveBeenCalledWith('k4all-network');
    expect(history.push).toHaveBeenCalledWith('/route/k4all-network');
  });

  it('is only shown on the Network page where a NetworkBridge found it (Adopted)', () => {
    render(<FeaturesSection {...props(withFlag(true))} bridges={bridges('Adopted')} />);
    expect(screen.getByText(/is shown on the[^]*cannot be changed or removed/)).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Network page' })).toBeTruthy();
    expect(screen.queryByText(/with every other bridge/)).toBeNull();
  });

  it('of the installation has no link, by the note of the operator before the field', () => {
    const noted = (on: boolean, note: string) => {
      const cc = withFlag(on);
      cc.metadata.annotations = { 'k4all.magesgate.com/ovs-bridge-installed': note };
      return cc;
    };
    for (const cc of [withFlag(true), noted(false, 'true')]) {
      const view = render(<FeaturesSection {...props(cc)} />);
      expect(screen.getByText(/installation made .* cannot be changed or removed/)).toBeTruthy();
      expect(screen.queryByRole('button', { name: 'Network page' })).toBeNull();
      view.unmount();
    }
    // installed without it: nothing to say of it
    render(<FeaturesSection {...props(noted(true, 'false'))} />);
    expect(screen.queryByText(/installation made/)).toBeNull();
    expect(screen.getByRole('button', { name: 'Network page' })).toBeTruthy();
  });

  it('shows the refusal of a changed flag and sets it back', () => {
    const p = props(refuse(withFlag(false), 'MainBridge', BRIDGE_REFUSED));
    render(<FeaturesSection {...p} />);
    expect(screen.getByText(BRIDGE_REFUSED)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Set it back to true' }));
    expect(p.update.mock.calls[0][0](p.draft).features.ovsBridge.enabled).toBe(true);
    expect(cniChangeContext(p.cc, V080).mainBridgePutBack).toBe(true);
  });

  it('sets the flag back to false on a cluster installed without the bridge', () => {
    const p = props(refuse(withFlag(true), 'MainBridge', 'This install has no main bridge.'));
    p.cc.metadata.annotations = { 'k4all.magesgate.com/ovs-bridge-installed': 'false' };
    render(<FeaturesSection {...p} />);
    expect(screen.getByText('This install has no main bridge.')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Set it back to false' }));
    expect(p.update.mock.calls[0][0](p.draft).features.ovsBridge.enabled).toBe(false);
  });

  it('does not read a refusal of an older generation', () => {
    // the flag is right again: the button would now do the wrong thing
    const cc = refuse(withFlag(true), 'MainBridge', BRIDGE_REFUSED);
    cc.metadata.generation = 8;
    expect(mainBridgeRefusal(cc)).toBeNull();
  });
});

describe('secondary networks', () => {
  const OFF_REFUSED =
    'features.ovsCni.enabled cannot be turned off on a running cluster yet: Multus is installed. ' +
    'Set the field back to true.';
  /** features.ovsCni.enabled is on, and the operator says whether Multus is installed. */
  const withNetworks = (on: boolean, ready: boolean) => {
    const cc = cluster('calico', 'calico');
    cc.spec = setIn(cc.spec!, ['features', 'ovsCni', 'enabled'], on);
    cc.status!.features = { ...cc.status!.features, ovsCniReady: ready };
    return cc;
  };
  const toggle = () =>
    screen.getByRole('checkbox', { name: 'OVS secondary networks' }) as HTMLInputElement;
  const change = (cc: ClusterConfigObject, to: boolean, caps = V080) =>
    describeChanges(
      cc.spec!,
      setIn(cc.spec!, ['features', 'ovsCni', 'enabled'], to),
      releaseManifest().spec!.components!,
      caps,
      cniChangeContext(cc, caps)
    )[0];

  it('cannot be turned off once Multus is installed', () => {
    render(<FeaturesSection {...props(withNetworks(true, true))} />);
    expect(toggle().checked).toBe(true);
    expect(toggle().disabled).toBe(true);
    expect(screen.getByText(/It cannot be turned off on a running cluster yet/)).toBeTruthy();
  });

  it('can be turned off while Multus is not installed yet, and the text says when it is refused', () => {
    const p = props(withNetworks(true, false));
    const { rerender } = render(<FeaturesSection {...p} />);
    expect(toggle().disabled).toBe(false);
    fireEvent.click(toggle());
    const draft = p.update.mock.calls[0][0](p.draft);
    expect(draft.features.ovsCni.enabled).toBe(false);
    // Multus came meanwhile: the draft can still be put right
    const now = props(withNetworks(true, true));
    rerender(<FeaturesSection {...now} draft={draft} />);
    expect(toggle().disabled).toBe(false);
    expect(screen.getByText(/k4all-operator refuses this once Multus is installed/)).toBeTruthy();
  });

  it('can be turned on, and off again before it is applied, whatever the old status says', () => {
    const p = props(withNetworks(false, true));
    const { rerender } = render(<FeaturesSection {...p} />);
    expect(toggle().disabled).toBe(false);
    expect(screen.queryByText(/Turning off refused/)).toBeNull();
    fireEvent.click(toggle());
    rerender(<FeaturesSection {...p} draft={p.update.mock.calls[0][0](p.draft)} />);
    expect(toggle().checked).toBe(true);
    expect(toggle().disabled).toBe(false);
  });

  it('shows the refusal and turns the switch back on', () => {
    const p = props(refuse(withNetworks(false, true), 'SecondaryNetworks', OFF_REFUSED));
    const { rerender } = render(<FeaturesSection {...p} />);
    expect(screen.getByText(OFF_REFUSED)).toBeTruthy();
    expect(screen.getByText('Removal refused')).toBeTruthy();
    expect(screen.getByText('Turning off refused: set it back to on')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Turn it back on' }));
    const draft = p.update.mock.calls[0][0](p.draft);
    expect(draft.features.ovsCni.enabled).toBe(true);
    rerender(<FeaturesSection {...p} draft={draft} />);
    expect(screen.queryByRole('button', { name: 'Turn it back on' })).toBeNull();
    expect(screen.getByText('Stays installed')).toBeTruthy();
    // nothing is installed by it
    expect(change(p.cc, true)).toMatchObject({
      severity: 'info',
      consequence: expect.stringMatching(/^Multus was never removed/),
    });
  });

  it('are on while the operator refuses to turn them off, and not by an old status', () => {
    expect(secondaryNetworksOn(withNetworks(true, false))).toBe(true);
    // an operator before v0.8.0 removed Multus and left ovsCniReady
    expect(secondaryNetworksOn(withNetworks(false, true))).toBe(false);
    const refused = refuse(withNetworks(false, true), 'SecondaryNetworks', OFF_REFUSED);
    expect(secondaryNetworksOn(refused)).toBe(true);
    // another edit does not remove Multus
    refused.metadata.generation = 8;
    expect(secondaryNetworksOn(refused)).toBe(true);
  });

  it('has no refusal once the field is true, nor from an older edit', () => {
    const on = refuse(withNetworks(true, true), 'SecondaryNetworks', OFF_REFUSED);
    expect(secondaryNetworksRefusal(on)).toBeNull();
    const off = refuse(withNetworks(false, true), 'SecondaryNetworks', OFF_REFUSED);
    expect(secondaryNetworksRefusal(off)).toEqual({ message: OFF_REFUSED, putBack: true });
    off.metadata.generation = 8;
    expect(secondaryNetworksRefusal(off)).toBeNull();
  });

  it('keeps the switch with an operator before v0.8.0, and warns that no new pod starts', () => {
    const cc = withNetworks(true, true);
    const p = props(cc, V075);
    const { rerender } = render(<FeaturesSection {...p} />);
    expect(toggle().disabled).toBe(false);
    expect(screen.queryByText(/no new pod starts/)).toBeNull();
    fireEvent.click(toggle());
    rerender(<FeaturesSection {...p} draft={p.update.mock.calls[0][0](p.draft)} />);
    expect(screen.getByText(/stays on every node, and then no new pod starts/)).toBeTruthy();
    expect(change(cc, false, V075)).toMatchObject({
      severity: 'danger',
      consequence: expect.stringMatching(/no new pod starts.*v0\.8\.0 \(k4all v2\.8\.0\)/),
    });
    expect(change(cc, false).consequence).toMatch(/^k4all-operator refuses this/);
  });

  describe('from operator v0.9.0', () => {
    const HELD =
      'features.ovsCni.enabled is false, and Multus and OVS CNI stay installed and managed ' +
      'because of the pod t181/a.';
    const REMOVING =
      'Multus and OVS CNI are being removed: the CNI configuration of Multus, not done on ' +
      'n1: its pod runs; n2: after n1';
    const removing = (cc: ClusterConfigObject) => {
      cc.status!.conditions!.push({
        type: 'SecondaryNetworks',
        status: 'False',
        reason: 'Removing',
        message: REMOVING,
        observedGeneration: 7,
      });
      return cc;
    };

    it('can be turned off, and the page says before what goes and what keeps it', () => {
      const cc = withNetworks(true, true);
      const p = props(cc, V090);
      const { rerender } = render(<FeaturesSection {...p} />);
      expect(toggle().disabled).toBe(false);
      expect(screen.queryByText(/cannot be turned off/)).toBeNull();
      fireEvent.click(toggle());
      rerender(<FeaturesSection {...p} draft={p.update.mock.calls[0][0](p.draft)} />);
      const text =
        /^Uninstalls multus-cni, ovs-cni and takes Multus's CNI configuration off the nodes, .*made by hand still uses a secondary network, k4all-operator keeps them installed/;
      expect(screen.getByText(text)).toBeTruthy();
      expect(change(cc, false, V090).consequence).toMatch(text);
    });

    it('shows what holds it, which may end by itself', () => {
      render(
        <FeaturesSection
          {...props(refuse(withNetworks(false, true), 'SecondaryNetworks', HELD), V090)}
        />
      );
      expect(screen.getByText(HELD)).toBeTruthy();
      expect(screen.getByText('Removal refused')).toBeTruthy();
      expect(screen.getByText('Not turned off yet: something still needs it')).toBeTruthy();
      expect(screen.queryByText(/Turning off refused/)).toBeNull();
      expect(screen.getByRole('button', { name: 'Turn it back on' })).toBeTruthy();
    });

    it('shows the nodes that are not done while it is removed', () => {
      const cc = removing(withNetworks(false, true));
      render(<FeaturesSection {...props(cc, V090)} />);
      expect(screen.getByText(REMOVING)).toBeTruthy();
      expect(screen.getByText('Removing')).toBeTruthy();
      expect(screen.queryByText('Removal refused')).toBeNull();
      expect(toggle().disabled).toBe(false);
      expect(secondaryNetworksRefusal(cc)).toBeNull();
      expect(secondaryNetworksOn(cc)).toBe(false);
    });

    it('says nothing of a removal once the field is true, nor from an older edit', () => {
      expect(secondaryNetworksRemoving(removing(withNetworks(true, true)))).toBeNull();
      const cc = removing(withNetworks(false, true));
      expect(secondaryNetworksRemoving(cc)).toBe(REMOVING);
      cc.metadata.generation = 8;
      expect(secondaryNetworksRemoving(cc)).toBeNull();
    });
  });
});

describe('what the cluster has while a change is refused', () => {
  const rows = (cc: ClusterConfigObject) => {
    const all = buildRows(releaseManifest(), specAsRuns(cc));
    return (name: string) => all.find(r => r.name === name)!.activation;
  };

  it('keeps Multus and OVS CNI on in the components', () => {
    const cc = cluster('calico', 'calico');
    cc.spec = setIn(cc.spec!, ['features', 'ovsCni', 'enabled'], false);
    expect(rows(cc)('multus-cni').reason).toMatch(/is off/);
    refuse(cc, 'SecondaryNetworks', 'no');
    for (const name of ['multus-cni', 'ovs-cni']) {
      expect(rows(cc)(name)).toMatchObject({ active: true });
      expect(rows(cc)(name).reason).toBeUndefined();
    }
    // the spec itself is not touched: an edit starts from it
    expect(cc.spec!.features!.ovsCni!.enabled).toBe(false);
  });

  it('keeps the CNI that runs in the components', () => {
    const cc = refuse(cluster('cilium', 'calico'), 'CNISwitch', REFUSED);
    expect(rows(cc)('calico').active).toBe(true);
    expect(rows(cc)('cilium').active).toBe(false);
    // parts of both: nothing better than the spec
    expect(
      specAsRuns(refuse(cluster('cilium', 'mixed'), 'CNISwitch', '')).networking!.cni!.type
    ).toBe('cilium');
    // no refusal: a first install, or a switch in work
    expect(specAsRuns(cluster('cilium', 'calico')).networking!.cni!.type).toBe('cilium');
  });

  it('shows the main bridge as it was installed, in the Install-time tab', () => {
    for (const installed of [true, false]) {
      const cc = cluster('calico', 'calico');
      cc.metadata.annotations = { 'k4all.magesgate.com/ovs-bridge-installed': String(installed) };
      cc.spec = setIn(cc.spec!, ['features', 'ovsBridge', 'enabled'], !installed);
      const view = render(<InstallTimeSection spec={specAsRuns(cc)} />);
      const row = screen
        .getByText('Bridge on the main interface at install')
        .closest('.MuiStack-root')!.parentElement!.parentElement!;
      expect(row.textContent).toMatch(installed ? /on$|true$|yes$/i : /off$|false$|no$/i);
      view.unmount();
    }
  });
});

describe('the CNI switch', () => {
  const request = vi.mocked(ApiProxy.request);
  beforeEach(() => request.mockReset());

  it('is a control only where the operator has it and none is in work', () => {
    expect(canAskForSwitch(undefined)).toBe(false);
    for (const phase of ['Refused', 'WaitingForApproval', 'Done']) {
      expect(canAskForSwitch({ phase })).toBe(true);
    }
    for (const phase of [
      'Preparing',
      'RemovingOld',
      'CleaningNodes',
      'InstallingNew',
      'Finishing',
      'SomethingNew',
    ]) {
      expect(canAskForSwitch({ phase })).toBe(false);
      expect(switchStage(phase)).toBe('work');
    }
    render(
      <NetworkingSection
        {...props(cluster('cilium', 'cilium', { from: 'calico', to: 'cilium', phase: 'Done' }))}
      />
    );
    expect(screen.getByRole('combobox', { name: 'CNI' })).toBeTruthy();
    expect(screen.getByText(/nothing stops until you approve that/)).toBeTruthy();
  });

  it('can be asked for the first time, with no panel while none is', () => {
    for (const phase of ['Idle', '', undefined]) {
      const p = props(cluster('calico', 'calico', { phase }));
      const { unmount } = render(<NetworkingSection {...p} />);
      expect(screen.getByRole('combobox', { name: 'CNI' })).toBeTruthy();
      expect(screen.queryByText(/^CNI switch:/)).toBeNull();
      expect(screen.queryByText(/This console stops/)).toBeNull();
      expect(cniChangeContext(p.cc, V080).cniSwitch).toBe(true);
      unmount();
    }
  });

  it('shows what blocks it, with no way to approve', () => {
    const view = waiting({
      phase: 'Refused',
      reason: 'UpgradeInWork',
      message: 'an upgrade is in work',
      findings: [
        finding('Blocks', 'UpgradeInWork', 'node cp-1 upgrades'),
        finding('Disrupts', 'ClusterStops', 'about 8 minutes'),
      ],
    });
    const p = props(refuse(cluster('cilium', 'calico', view), 'CNISwitch', REFUSED));
    render(<NetworkingSection {...p} />);
    expect(screen.getByText('It cannot start because of')).toBeTruthy();
    expect(screen.getByText('node cp-1 upgrades')).toBeTruthy();
    expect(screen.queryByRole('button', { name: /Approve/ })).toBeNull();
    // one message, not the condition's too
    expect(screen.queryByText(REFUSED)).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Put the type back to calico' }));
    expect(p.update.mock.calls[0][0](p.draft).networking.cni.type).toBe('calico');
  });

  it('writes the approval only with every kind accepted, after it read the report again', async () => {
    const cc = cluster('cilium', 'calico', waiting());
    request.mockResolvedValue(cc);
    render(<NetworkingSection {...props(cc)} />);
    fireEvent.click(screen.getByRole('button', { name: 'Approve the switch…' }));
    const dialog = within(screen.getByRole('dialog'));
    for (const text of [
      /Every pod stops and gets a new address/,
      /Every node is cleaned and rebooted/,
      /NetworkPolicy and Ingress do not work/,
      /Virtual machines that still run shut down with their node/,
      /web-1/,
      /web-2/,
    ]) {
      expect(dialog.getByText(text)).toBeTruthy();
    }
    const go = dialog.getByRole('button', {
      name: 'Stop the cluster and switch',
    }) as HTMLButtonElement;
    fireEvent.click(dialog.getByRole('checkbox', { name: 'Accept ClusterStops' }));
    expect(go.disabled).toBe(true);
    fireEvent.click(dialog.getByRole('checkbox', { name: 'Accept VMsRunning' }));
    fireEvent.click(go);
    await waitFor(() => expect(request).toHaveBeenCalledTimes(2));
    const [url, init] = request.mock.calls[1] as [string, RequestInit];
    expect(url).toMatch(/clusterconfigs\/k4all-cluster-config\?fieldManager=k4all-headlamp/);
    expect(JSON.parse(init.body as string)).toEqual({
      metadata: {
        resourceVersion: '4711',
        annotations: {
          'k4all.magesgate.com/cni-switch-approved':
            '{"to":"cilium","accept":["ClusterStops","VMsRunning"]}',
        },
      },
    });
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  });

  it('writes nothing when the report has something the admin has not seen', async () => {
    const cc = cluster('cilium', 'calico', waiting());
    const now = cluster('cilium', 'calico', waiting());
    now.status!.cniSwitch!.findings!.push(finding('Disrupts', 'BarePods', 'default/tool'));
    request.mockResolvedValue(now);
    render(<NetworkingSection {...props(cc)} />);
    fireEvent.click(screen.getByRole('button', { name: 'Approve the switch…' }));
    screen.getAllByRole('checkbox', { name: /^Accept/ }).forEach(box => fireEvent.click(box));
    fireEvent.click(screen.getByRole('button', { name: 'Stop the cluster and switch' }));
    expect(await screen.findByText(/The report changed/)).toBeTruthy();
    expect(request).toHaveBeenCalledTimes(1);
  });

  it('refuses an approval for another type, phase or a blocked report', () => {
    const a = { to: 'cilium', accept: ['ClusterStops', 'VMsRunning'] };
    expect(approvalProblem(cluster('cilium', 'calico', waiting()), a)).toBeNull();
    expect(approvalProblem(cluster('calico', 'calico', waiting()), a)).toMatch(/no longer asks/);
    expect(
      approvalProblem(cluster('cilium', 'calico', waiting({ phase: 'Preparing' })), a)
    ).toMatch(/no longer waits/);
    const blocked = waiting();
    blocked.findings!.push(finding('Blocks', 'NodeNotReady', 'cp-2'));
    expect(approvalProblem(cluster('cilium', 'calico', blocked), a)).toMatch(/report changed/);
    expect(parseSwitchApproval('not json')).toBeNull();
  });

  it('says that an approval is there, and asks again when it misses a kind', () => {
    const cc = cluster('cilium', 'calico', waiting());
    const key = 'k4all.magesgate.com/cni-switch-approved';
    cc.metadata.annotations = { [key]: '{"to":"cilium","accept":["ClusterStops","VMsRunning"]}' };
    const { unmount } = render(<NetworkingSection {...props(cc)} />);
    expect(screen.getByText(/Approved\. k4all-operator starts the switch/)).toBeTruthy();
    expect(screen.queryByRole('button', { name: /Approve/ })).toBeNull();
    unmount();
    cc.metadata.annotations = { [key]: '{"to":"cilium","accept":["ClusterStops"]}' };
    render(<NetworkingSection {...props(cc)} />);
    expect(screen.getByRole('button', { name: /Approve/ })).toBeTruthy();
  });

  it('shows the phase and each node, closes the control, and says how to follow', () => {
    const view: CNISwitchStatus = {
      from: 'calico',
      to: 'cilium',
      phase: 'CleaningNodes',
      message: 'node worker-2 reboots (2 of 3)',
      nodes: [
        { name: 'worker-1', step: 'Rebooted' },
        { name: 'worker-2', step: 'Rebooting', message: 'since 1 minute' },
      ],
    };
    render(<NetworkingSection {...props(cluster('cilium', 'calico', view))} />);
    expect(screen.getByText('Cleaning and rebooting the nodes')).toBeTruthy();
    expect(screen.getByText('node worker-2 reboots (2 of 3)')).toBeTruthy();
    const row = within(screen.getByText('worker-2').closest('tr')!);
    expect(row.getByText('Rebooting')).toBeTruthy();
    expect(row.getByText('since 1 minute')).toBeTruthy();
    expect(screen.queryByRole('combobox', { name: 'CNI' })).toBeNull();
    expect(screen.queryByRole('button', { name: /Put the type back|Approve/ })).toBeNull();
    expect(screen.getByText(/kubectl get clusterconfig k4all-cluster-config/)).toBeTruthy();
  });

  it('says that a switch stands still, and why', () => {
    const view = {
      from: 'calico',
      to: 'cilium',
      phase: 'CleaningNodes',
      stalled: true,
      reason: 'NodeNotBack',
      message: 'node worker-2 did not come back',
    };
    render(<NetworkingSection {...props(cluster('cilium', 'calico', view))} />);
    expect(screen.getByText('The switch stands still: NodeNotBack')).toBeTruthy();
    expect(screen.getByText('node worker-2 did not come back')).toBeTruthy();
  });

  it('keeps the record of the last one', () => {
    const view = {
      from: 'calico',
      to: 'cilium',
      phase: 'Done',
      startedAt: '2027-01-10T21:00:00Z',
      finishedAt: '2027-01-10T21:09:00Z',
    };
    render(<NetworkingSection {...props(cluster('cilium', 'cilium', view))} />);
    expect(screen.getByText('CNI switch: calico to cilium')).toBeTruthy();
    expect(screen.getByText('It took 9 minutes.')).toBeTruthy();
    expect(screen.queryByText(/This console stops/)).toBeNull();
  });
});
