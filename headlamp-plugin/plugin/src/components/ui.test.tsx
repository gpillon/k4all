/*
 * Rendering tests of the presentational parts: the settings sections and the
 * review dialog. Headlamp itself is not needed for these; icons are stubbed
 * so Iconify does not try to download them.
 */

import { fireEvent, render, screen, within } from '@testing-library/react';
import React from 'react';
import { vi } from 'vitest';
import { Capabilities, capabilitiesOf } from '../model/capabilities';
import { describeChanges } from '../model/changes';
import { clusterConfigNginx, defaultClusterConfig, releaseManifest } from '../model/fixtures';
import { setIn } from '../model/objects';
import { buildSpecPatch } from '../model/patch';
import { Draft, setTraefik } from '../model/settings';
import { validateSettings } from '../model/validation';
import { ReviewDialog } from './review/ReviewDialog';
import { SaveFlow } from './review/useSaveFlow';
import { FeaturesSection } from './settings/FeaturesSection';
import { IngressSection } from './settings/IngressSection';
import { InstallTimeSection } from './settings/InstallTimeSection';
import { NetworkingSection } from './settings/NetworkingSection';

vi.mock('@iconify/react', () => ({ Icon: () => null }));
vi.mock('../api/k4allApi', () => ({}));

/** The fixtures' operator, v0.3.0: no optional capability. */
const OLD_OPERATOR: Capabilities = capabilitiesOf('v0.3.0');

function sectionProps(draft: Draft, update = vi.fn(), caps = OLD_OPERATOR) {
  const base = defaultClusterConfig().spec!;
  return {
    draft,
    base,
    update,
    disabled: false,
    issues: validateSettings(draft),
    status: {},
    caps,
  };
}

/** Runs the update function a section passed to its `update` callback. */
function applied(update: ReturnType<typeof vi.fn>, draft: Draft): Draft {
  expect(update).toHaveBeenCalled();
  const fn = update.mock.calls[update.mock.calls.length - 1][0] as (d: Draft) => Draft;
  return fn(draft);
}

describe('IngressSection', () => {
  it('writes the Traefik IP to spec.ingress.traefik only', () => {
    const draft = defaultClusterConfig().spec!;
    const update = vi.fn();
    render(<IngressSection {...sectionProps(draft, update)} />);
    fireEvent.change(screen.getByLabelText('Traefik dedicated IP'), {
      target: { value: ' 192.168.1.240 ' },
    });
    const next = applied(update, draft);
    expect(next.ingress?.traefik).toEqual({ dedicatedIP: '192.168.1.240', isDefault: true });
    expect(next.ingress?.nginx).toBeUndefined();
  });

  it('shows validation errors next to the field', () => {
    const draft = setTraefik(defaultClusterConfig().spec!, { dedicatedIP: '10.96.0.10' });
    render(<IngressSection {...sectionProps(draft)} />);
    expect(screen.getByText(/inside the service network/)).toBeTruthy();
    expect(screen.getByText(/changed/)).toBeTruthy();
  });

  it('writes the ingress domain, and removes the key when it is cleared', () => {
    const draft = defaultClusterConfig().spec!;
    const update = vi.fn();
    const caps = capabilitiesOf('v0.9.0');
    const { unmount } = render(<IngressSection {...sectionProps(draft, update, caps)} />);
    const type = (value: string) =>
      fireEvent.change(screen.getByLabelText('Ingress domain', { selector: 'input' }), {
        target: { value },
      });
    type(' apps.example.com ');
    const next = applied(update, draft);
    expect(next.ingress?.domain).toBe('apps.example.com');
    unmount();
    render(<IngressSection {...sectionProps(next, update, caps)} />);
    type('');
    expect(applied(update, next).ingress).not.toHaveProperty('domain');
  });

  it('hides the ingress domain from an operator that does not know it', () => {
    render(
      <IngressSection
        {...sectionProps(defaultClusterConfig().spec!, vi.fn(), capabilitiesOf('v0.8.5'))}
      />
    );
    expect(screen.queryByText('Ingress domain')).toBeNull();
  });

  it('explains how Traefik is exposed', () => {
    render(<IngressSection {...sectionProps(defaultClusterConfig().spec!)} />);
    expect(screen.getByText(/Host ports 80 and 443/)).toBeTruthy();
  });

  it('does not promise that every rule of an nginx Ingress works with Traefik', () => {
    render(<IngressSection {...sectionProps(defaultClusterConfig().spec!)} />);
    expect(
      screen.getByText(/understands only a part of their nginx annotations: check the rules/)
    ).toBeTruthy();
    expect(screen.queryByText(/keep working/)).toBeNull();
  });

  it('shows spec.ingress.nginx read-only on clusters that kept ingress-nginx', () => {
    const draft = clusterConfigNginx().spec!;
    const update = vi.fn();
    render(
      <IngressSection
        {...sectionProps(draft, update, capabilitiesOf('v0.5.0'))}
        base={draft}
        controller="nginx"
      />
    );
    expect(screen.queryByRole('button', { name: /Move to spec.ingress.traefik/ })).toBeNull();
    expect(screen.getByText(/replaces it with Traefik/)).toBeTruthy();
    expect(screen.getByText(/cannot change here/)).toBeTruthy();
    const isDefault = screen.getByRole('checkbox', {
      name: 'ingress-nginx is the default IngressClass',
    }) as HTMLInputElement;
    expect(isDefault.checked).toBe(true);
    expect(isDefault.disabled).toBe(true);
    expect((screen.getByLabelText('ingress-nginx dedicated IP') as HTMLInputElement).disabled).toBe(
      true
    );
  });

  it('shows the inherited values and saves a change straight to spec.ingress.traefik', () => {
    const legacy: Draft = {
      networking: { cni: { type: 'calico' } },
      ingress: { nginx: { dedicatedIP: '192.168.1.240', isDefault: true } },
    };
    const update = vi.fn();
    render(<IngressSection {...sectionProps(legacy, update)} base={legacy} />);
    expect(screen.queryByRole('button', { name: /Move to/ })).toBeNull();
    expect(screen.getByText(/still runs on the old key/)).toBeTruthy();
    expect(screen.getByText(/and so does the update to v2\.9\.0/)).toBeTruthy();
    expect((screen.getByLabelText('Traefik dedicated IP') as HTMLInputElement).value).toBe(
      '192.168.1.240'
    );
    fireEvent.click(screen.getByRole('checkbox', { name: 'Traefik is the default IngressClass' }));
    const next = applied(update, legacy);
    expect(next.ingress).toEqual({
      nginx: { dedicatedIP: '192.168.1.240', isDefault: true },
      traefik: { dedicatedIP: '192.168.1.240', isDefault: false },
    });
    // what is saved does not name the old key, which k4all v2.9.0 does not have
    const ops = buildSpecPatch({ metadata: { generation: 1 }, spec: legacy }, next);
    expect(ops.map(op => op.path)).toEqual(['/metadata/generation', '/spec/ingress/traefik']);
  });

  it('says that the old key needs a new Service with kube-vip and a dedicated IP', () => {
    const old: Draft = {
      cluster: { ha: { type: 'kubevip' } },
      ingress: { nginx: { dedicatedIP: '192.168.1.240', isDefault: true } },
    };
    const { unmount } = render(<IngressSection {...sectionProps(old)} base={old} />);
    expect(screen.getByText(/new Service of Traefik/)).toBeTruthy();
    expect(screen.queryByText(/and so does the update/)).toBeNull();
    unmount();
    // a change that is not saved yet changes nothing for the cluster
    const edited = setIn(old, ['ingress', 'traefik'], { dedicatedIP: '192.168.1.240' });
    render(<IngressSection {...sectionProps(edited)} base={old} />);
    expect(screen.getByText(/new Service of Traefik/)).toBeTruthy();
    expect(screen.queryByText(/also has the old key/)).toBeNull();
  });

  it('warns about the old key next to the new one, and only then', () => {
    const both: Draft = {
      ingress: {
        nginx: { dedicatedIP: '', isDefault: true },
        traefik: { dedicatedIP: '192.168.1.240', isDefault: true },
      },
    };
    const { unmount } = render(<IngressSection {...sectionProps(both)} base={both} />);
    expect(screen.getByText(/also has the old key/)).toBeTruthy();
    unmount();
    const now: Draft = { ingress: { traefik: { dedicatedIP: '', isDefault: true } } };
    render(<IngressSection {...sectionProps(now)} base={now} />);
    expect(screen.queryByText(/old key/)).toBeNull();
  });
});

describe('FeaturesSection', () => {
  const components = releaseManifest().spec!.components!;

  it('turns a feature on and lists what it installs', () => {
    const draft = defaultClusterConfig().spec!;
    const update = vi.fn();
    render(<FeaturesSection {...sectionProps(draft, update)} components={components} />);
    expect(screen.getByText('hangar')).toBeTruthy();
    expect(screen.queryByText('kubevirt-manager')).toBeNull();
    fireEvent.click(screen.getByRole('checkbox', { name: 'Argo CD' }));
    expect(applied(update, draft).features?.argocd?.enabled).toBe(true);
  });

  it('marks pending changes on the card', () => {
    const draft = setIn(defaultClusterConfig().spec!, ['features', 'virt', 'enabled'], true);
    render(<FeaturesSection {...sectionProps(draft)} components={components} />);
    expect(screen.getByText('Will be installed')).toBeTruthy();
    expect(screen.getByLabelText('Software emulation')).toBeTruthy();
  });
});

describe('the Virtualization switch', () => {
  const components = releaseManifest().spec!.components!;
  const on = setIn(defaultClusterConfig().spec!, ['features', 'virt', 'enabled'], true);

  it('shows why k4all-operator keeps virtualization installed', () => {
    const draft = defaultClusterConfig().spec!;
    const statuses = {
      kubevirt: {
        state: 'Installed',
        installedVersion: 'v1.9.1',
        message:
          'uninstall refused: 1 VirtualMachine (default/vm1) exists: delete it or set kubevirt Unmanaged first',
      },
      cdi: {
        state: 'Installed',
        installedVersion: 'v1.66.1',
        message:
          'uninstall refused: 1 DataVolume (default/disk) exists: delete it or set cdi Unmanaged first',
      },
      virtctl: { state: 'Skipped', message: 'disabled by ClusterConfig feature gate' },
    };
    render(
      <FeaturesSection
        {...sectionProps(draft, vi.fn(), capabilitiesOf('v0.5.7'))}
        components={components}
        statuses={statuses}
      />
    );
    const card = within(screen.getByText('Virtualization').closest('.MuiCard-root') as HTMLElement);
    expect(card.getByText('Removal refused')).toBeTruthy();
    expect(card.queryByText('Off')).toBeNull();
    expect(
      card.getByText(
        '1 VirtualMachine (default/vm1) exists: delete it or set kubevirt Unmanaged first'
      )
    ).toBeTruthy();
    expect(
      card.getByText('1 DataVolume (default/disk) exists: delete it or set cdi Unmanaged first')
    ).toBeTruthy();
  });

  it('warns, once turned off, that k4all-operator waits for the VMs and their disks', () => {
    const draft = defaultClusterConfig().spec!;
    render(
      <FeaturesSection
        {...sectionProps(draft, vi.fn(), capabilitiesOf('v0.5.7'))}
        base={on}
        components={components}
      />
    );
    expect(screen.getByText('Will be removed')).toBeTruthy();
    expect(screen.getByText(/keeps KubeVirt while VirtualMachines/)).toBeTruthy();
  });

  it('warns, once turned off, that an older k4all-operator deletes KubeVirt and CDI from under the VMs', () => {
    const draft = defaultClusterConfig().spec!;
    // v0.5.6 was published without the guard
    for (const caps of [OLD_OPERATOR, capabilitiesOf('v0.5.6')]) {
      const { unmount } = render(
        <FeaturesSection
          {...sectionProps(draft, vi.fn(), caps)}
          base={on}
          components={components}
        />
      );
      expect(screen.getByText(/KubeVirt and CDI are deleted from under them/)).toBeTruthy();
      unmount();
    }
  });
});

describe('the CNI and the main bridge', () => {
  const components = releaseManifest().spec!.components!;

  it('has no control for either with any operator, and no promise of one', () => {
    for (const version of ['v0.5.0', 'v0.7.5', 'v0.8.0']) {
      const draft = defaultClusterConfig().spec!;
      const caps = capabilitiesOf(version);
      const view = render(
        <>
          <FeaturesSection {...sectionProps(draft, vi.fn(), caps)} components={components} />
          <NetworkingSection {...sectionProps(draft, vi.fn(), caps)} nodeConfigs={[]} />
          <InstallTimeSection spec={draft} />
        </>
      );
      expect(screen.queryByRole('checkbox', { name: /bridge/i })).toBeNull();
      expect(screen.queryByRole('combobox', { name: 'CNI' })).toBeNull();
      expect(screen.queryByText(/v0\.8\.0/)).toBeNull();
      expect(screen.queryByText(/migrates|one node at a time/)).toBeNull();
      expect(screen.getByRole('button', { name: 'Network page' })).toBeTruthy();
      view.unmount();
    }
  });
});

describe('ReviewDialog', () => {
  function reviewFlow(draft: Draft): SaveFlow & { apply: ReturnType<typeof vi.fn> } {
    const base = defaultClusterConfig();
    const items = describeChanges(base.spec!, draft, releaseManifest().spec!.components!);
    return {
      phase: {
        kind: 'review',
        data: {
          base,
          draft,
          ops: buildSpecPatch(base, draft),
          result: { ...base, spec: draft },
          items,
          adjustments: [],
          reapplied: ['headlamp', 'traefik'],
        },
      },
      review: vi.fn(),
      apply: vi.fn(),
      resolve: vi.fn(),
      close: vi.fn(),
    };
  }

  it('lists the changes and applies them', () => {
    const flow = reviewFlow(
      setIn(defaultClusterConfig().spec!, ['features', 'argocd', 'enabled'], true)
    );
    render(<ReviewDialog flow={flow} title="Apply" />);
    expect(screen.getByText(/Installs argocd/)).toBeTruthy();
    expect(screen.getByText(/applies these components again/)).toBeTruthy();
    // The operator keeps every name of the dashboard when it applies Headlamp again.
    expect(screen.queryByText(/resets its Ingress/)).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Apply changes' }));
    expect(flow.apply).toHaveBeenCalled();
  });

  it('requires an acknowledgement before a destructive change', () => {
    const on = setIn(defaultClusterConfig().spec!, ['features', 'virt', 'enabled'], true);
    const flow = reviewFlow(on);
    // Turning virtualization off again from a base where it is on:
    const base = { ...defaultClusterConfig(), spec: on };
    const draft = defaultClusterConfig().spec!;
    if (flow.phase.kind === 'review') {
      flow.phase.data.base = base;
      flow.phase.data.items = describeChanges(on, draft, releaseManifest().spec!.components!);
    }
    render(<ReviewDialog flow={flow} title="Apply" />);
    const apply = screen.getByRole('button', { name: 'Apply changes' }) as HTMLButtonElement;
    expect(apply.disabled).toBe(true);
    fireEvent.click(screen.getByRole('checkbox', { name: /I understand/ }));
    expect(apply.disabled).toBe(false);
  });

  it('shows conflicts with both values and lets the user pick', () => {
    const flow: SaveFlow = {
      phase: {
        kind: 'conflict',
        theirs: defaultClusterConfig(),
        draft: {},
        result: {
          merged: {},
          conflicts: [
            {
              path: ['a'],
              label: 'ingress.traefik.dedicatedIP',
              base: '',
              theirs: '10.0.0.2',
              mine: '10.0.0.1',
            },
          ],
        },
      },
      review: vi.fn(),
      apply: vi.fn(),
      resolve: vi.fn(),
      close: vi.fn(),
    };
    render(<ReviewDialog flow={flow} title="Apply" />);
    expect(screen.getByText('10.0.0.2')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Keep my values' }));
    expect(flow.resolve).toHaveBeenCalledWith('mine');
  });
});

describe('announcing LoadBalancer addresses from the control plane (k4all-operator v0.7.4)', () => {
  const choose = (label: string) => {
    fireEvent.mouseDown(screen.getByRole('combobox', { name: 'Announce from the control plane' }));
    fireEvent.click(within(screen.getByRole('listbox')).getByText(label));
  };

  it('is read-only with an older operator, whose CRD would drop the field', () => {
    const draft = defaultClusterConfig().spec!;
    render(
      <NetworkingSection
        {...sectionProps(draft, vi.fn(), capabilitiesOf('v0.7.3'))}
        nodeConfigs={[]}
      />
    );
    const select = screen.getByRole('combobox', { name: 'Announce from the control plane' });
    expect(select.getAttribute('aria-disabled')).toBe('true');
    expect(screen.getByText('Coming with k4all-operator v0.7.4 (k4all v2.7.6)')).toBeTruthy();
  });

  it('writes on and off, and Automatic takes the field away', () => {
    const update = vi.fn();
    const caps = capabilitiesOf('v0.7.4');
    const draft = defaultClusterConfig().spec!;
    const view = render(
      <NetworkingSection {...sectionProps(draft, update, caps)} nodeConfigs={[]} />
    );
    expect(
      screen.getByRole('combobox', { name: 'Announce from the control plane' }).textContent
    ).toBe('Automatic');
    choose('Off');
    expect(applied(update, draft).networking?.loadBalancer?.announceFromControlPlane).toBe(false);
    view.unmount();

    const forced = setIn(draft, ['networking', 'loadBalancer', 'announceFromControlPlane'], true);
    update.mockClear();
    render(<NetworkingSection {...sectionProps(forced, update, caps)} nodeConfigs={[]} />);
    choose('Automatic');
    expect(applied(update, forced).networking?.loadBalancer).toBeUndefined();
  });

  it('is shown only where MetalLB runs: Calico, or Cilium with a dedicated ingress IP', () => {
    const caps = capabilitiesOf('v0.7.4');
    const cilium = setIn(defaultClusterConfig().spec!, ['networking', 'cni', 'type'], 'cilium');
    const a = render(
      <NetworkingSection {...sectionProps(cilium, vi.fn(), caps)} nodeConfigs={[]} />
    );
    expect(screen.queryByRole('combobox', { name: 'Announce from the control plane' })).toBeNull();
    a.unmount();
    const withIP = setIn(cilium, ['ingress', 'cilium', 'dedicatedIP'], '192.168.1.240');
    render(<NetworkingSection {...sectionProps(withIP, vi.fn(), caps)} nodeConfigs={[]} />);
    expect(screen.getByRole('combobox', { name: 'Announce from the control plane' })).toBeTruthy();
  });

  it('says the three values in the review', () => {
    const base = defaultClusterConfig().spec!;
    const on = setIn(base, ['networking', 'loadBalancer', 'announceFromControlPlane'], true);
    const items = describeChanges(
      base,
      on,
      releaseManifest().spec!.components!,
      capabilitiesOf('v0.7.4')
    );
    const item = items.find(i => i.key === 'networking.loadBalancer.announceFromControlPlane');
    expect(item?.from).toBe('automatic (on while no other node runs pods)');
    expect(item?.to).toBe('on');
  });
});
