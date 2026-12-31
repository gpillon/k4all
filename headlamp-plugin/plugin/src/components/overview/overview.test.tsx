/*
 * The features on the Overview: what the cluster has, also where the
 * operator refused what the spec asks for.
 */

import { render, screen, within } from '@testing-library/react';
import React from 'react';
import { vi } from 'vitest';
import { capabilitiesOf } from '../../model/capabilities';
import { defaultClusterConfig } from '../../model/fixtures';
import { setIn } from '../../model/objects';
import { FeaturesPanel } from './OverviewPage';

vi.mock('@iconify/react', () => ({
  Icon: (p: { icon: string; style?: React.CSSProperties }) => (
    <svg data-icon={p.icon} style={p.style} />
  ),
}));
vi.mock('react-router-dom', () => ({ useHistory: () => ({ push: vi.fn() }) }));
vi.mock('@kinvolk/headlamp-plugin/lib', () => ({ Router: {}, Utils: {} }));
vi.mock('@kinvolk/headlamp-plugin/lib/CommonComponents', () => ({ Link: () => null }));
vi.mock('../../api/hooks', () => ({}));
vi.mock('../../api/resources', () => ({}));
vi.mock('../common/live', () => ({ LiveStatusBar: () => null }));
vi.mock('../common/states', () => ({ K4allGate: () => null }));
vi.mock('../settings/NginxIngresses', () => ({}));
vi.mock('../network/ConfirmBanner', () => ({}));
vi.mock('../common/nav', () => ({
  CAIRN_URL: '',
  HANGAR_URL: '',
  clusterURL: (u: string) => u,
  useCellarURL: () => undefined,
}));

/** features.ovsCni is off in the spec, and Multus was ready once. */
function off(refused: boolean) {
  const cc = defaultClusterConfig();
  cc.spec = setIn(cc.spec!, ['features', 'ovsCni', 'enabled'], false);
  cc.status = {
    ...cc.status,
    features: { ovsCniReady: true },
    conditions: refused
      ? [{ type: 'SecondaryNetworks', status: 'False', reason: 'Refused', message: 'no' }]
      : [],
  };
  return cc;
}

/** The line of the feature: its label, its note and its state. */
function line(label = 'OVS secondary networks') {
  const row = screen.getByText(label).closest('.MuiStack-root')!;
  return within(row.parentElement as HTMLElement);
}

describe('the OVS bridge on the Overview', () => {
  it('is what the installation made, not a refused edit', () => {
    for (const installed of [true, false]) {
      const cc = off(false);
      cc.metadata.annotations = { 'k4all.magesgate.com/ovs-bridge-installed': String(installed) };
      cc.spec = setIn(cc.spec!, ['features', 'ovsBridge', 'enabled'], !installed);
      const view = render(<FeaturesPanel cc={cc} caps={capabilitiesOf('v0.8.0')} />);
      expect(line('OVS bridge').getByText(installed ? 'On' : 'Off')).toBeTruthy();
      view.unmount();
    }
  });
});

describe('secondary networks on the Overview', () => {
  it('are on while the operator refuses to turn them off', () => {
    render(<FeaturesPanel cc={off(true)} caps={capabilitiesOf('v0.8.0')} />);
    expect(line().getByText('On')).toBeTruthy();
    expect(line().getByText(/turning off refused: set it back to on/)).toBeTruthy();
  });

  it('say that something still needs them, with an operator that can remove them', () => {
    render(<FeaturesPanel cc={off(true)} caps={capabilitiesOf('v0.9.0')} />);
    expect(line().getByText('On')).toBeTruthy();
    expect(line().getByText(/not turned off yet: Settings says what needs it/)).toBeTruthy();
    expect(screen.queryByText(/turning off refused/)).toBeNull();
    // the long note does not press the icon together
    const icon = document.querySelector<SVGElement>('[data-icon="mdi:lan"]')!;
    expect(icon.style.flexShrink).toBe('0');
  });

  it('are off when nothing holds them, whatever the old status says', () => {
    render(<FeaturesPanel cc={off(false)} caps={capabilitiesOf('v0.7.5')} />);
    expect(line().getByText('Off')).toBeTruthy();
    expect(screen.queryByText(/turning off refused/)).toBeNull();
  });
});
