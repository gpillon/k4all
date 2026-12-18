/*
 * The dashboard add-ons in Settings > Features: Cloister (hosted clusters,
 * features.cloister) and Galleria (the application store,
 * features.galleria). Both need the k4all-operator that knows the field;
 * Galleria is a Headlamp plugin and nothing else.
 */

import { fireEvent, render, screen } from '@testing-library/react';
import React from 'react';
import { vi } from 'vitest';
import { Capabilities, capabilitiesOf } from '../model/capabilities';
import { describeChanges } from '../model/changes';
import { componentActivation } from '../model/components';
import { clusterConfigV270 } from '../model/fixtures';
import { setIn } from '../model/objects';
import { Draft } from '../model/settings';
import { ComponentSpec } from '../model/types';
import { CLOISTER_FEATURE, FeatureCard, GALLERIA_FEATURE } from './settings/FeaturesSection';

vi.mock('@iconify/react', () => ({ Icon: () => null }));

const NEW: Capabilities = capabilitiesOf('v0.7.4');
const OLD: Capabilities = capabilitiesOf('v0.7.3');
const plain = (): Draft => clusterConfigV270().spec!;
const withFeature = (key: string, enabled: boolean): Draft =>
  setIn(plain(), ['features', key, 'enabled'], enabled);

const COMPONENTS: Record<string, ComponentSpec> = {
  'cloister-engine': {
    type: 'manifest',
    version: 'v0.1.0',
    management: 'Managed',
    featureGate: 'cloister',
  },
  cloister: {
    type: 'manifest',
    version: 'v0.1.0',
    management: 'Managed',
    featureGate: 'cloister',
  },
};

function props(draft: Draft, base: Draft, caps: Capabilities, update = vi.fn()) {
  return {
    draft,
    base,
    update,
    disabled: false,
    issues: [],
    status: {},
    caps,
    components: COMPONENTS,
  };
}

describe('Cloister and Galleria switches', () => {
  it('install Cloister and its engine only with features.cloister', () => {
    for (const name of Object.keys(COMPONENTS)) {
      expect(componentActivation(name, COMPONENTS[name], plain())).toMatchObject({
        active: false,
        feature: 'cloister',
        reason: 'Hosted clusters (Cloister) is off.',
      });
      expect(
        componentActivation(name, COMPONENTS[name], withFeature('cloister', true)).active
      ).toBe(true);
    }
  });

  it('turns Galleria on where the operator knows the field', () => {
    const update = vi.fn();
    const draft = plain();
    render(<FeatureCard {...props(draft, draft, NEW, update)} def={GALLERIA_FEATURE} />);
    fireEvent.click(screen.getByRole('checkbox', { name: 'Application store (Galleria)' }));
    const fn = update.mock.calls[0][0] as (d: Draft) => Draft;
    expect(fn(draft).features?.galleria).toEqual({ enabled: true });
  });

  it('cannot turn them on with an older operator, and says which one they need', () => {
    const draft = plain();
    render(<FeatureCard {...props(draft, draft, OLD)} def={CLOISTER_FEATURE} />);
    const sw = screen.getByRole('checkbox', { name: 'Hosted clusters (Cloister)' });
    expect((sw as HTMLInputElement).disabled).toBe(true);
    expect(screen.getByText(/k4all-operator v0\.7\.4/)).toBeTruthy();
  });

  it('shows Galleria as a plugin: On, or loaded and unloaded, never installing', () => {
    const on = withFeature('galleria', true);
    const { unmount } = render(<FeatureCard {...props(on, on, NEW)} def={GALLERIA_FEATURE} />);
    expect(screen.getByText('On')).toBeTruthy();
    unmount();
    render(<FeatureCard {...props(on, plain(), NEW)} def={GALLERIA_FEATURE} />);
    expect(screen.getByText('Will be loaded')).toBeTruthy();
  });

  it('says what turning each off keeps', () => {
    const [galleria] = describeChanges(withFeature('galleria', true), plain(), COMPONENTS, NEW);
    expect(galleria).toMatchObject({ key: 'features.galleria.enabled', severity: 'warning' });
    expect(galleria.consequence).toMatch(
      /^Headlamp restarts without Galleria\. What was installed/
    );
    const [cloister] = describeChanges(withFeature('cloister', true), plain(), COMPONENTS, NEW);
    expect(cloister).toMatchObject({ key: 'features.cloister.enabled', severity: 'danger' });
    expect(cloister.consequence).toMatch(
      /^Uninstalls cloister, cloister-engine\. k4all-operator keeps/
    );
    const [onAgain] = describeChanges(plain(), withFeature('galleria', true), COMPONENTS, NEW);
    expect(onAgain.consequence).toBe(
      'Headlamp restarts with Galleria, the application store: this page reloads.'
    );
  });
});
