/*
 * Rendering tests of the Backups page (/k4all/settings/backup): the Velero
 * switch and what turning it off does, the node agent, the volume method and
 * the backup lifetime as the draft writes them, VeleroReady, and Open Cellar
 * only while Headlamp has Cellar's route. Icons are stubbed; Headlamp's lib
 * gives the cluster name; the store's routes come from a mocked react-redux.
 */

import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import React from 'react';
import { MemoryRouter } from 'react-router-dom';
import { vi } from 'vitest';
import { K4allData } from '../api/hooks';
import { Capabilities, capabilitiesOf } from '../model/capabilities';
import { clusterConfigV270, clusterConfigVelero, releaseManifestVelero } from '../model/fixtures';
import { setIn } from '../model/objects';
import { Draft } from '../model/settings';
import { VeleroConfig } from '../model/types';
import { validateSettings } from '../model/validation';
import { veleroIssues } from '../model/velero';
import { BackupEditor } from './backup/BackupSettingsPage';
import { CellarNote, VeleroSettingsPanel } from './backup/veleroSections';
import { FeatureCard, VELERO_FEATURE } from './settings/FeaturesSection';

const store = vi.hoisted(() => ({ routes: {} as Record<string, unknown> }));

vi.mock('@iconify/react', () => ({ Icon: () => null }));
vi.mock('@kinvolk/headlamp-plugin/lib', () => ({
  Utils: { getCluster: () => 'main' },
  Router: { createRouteURL: (name: string) => `/c/main/${name}` },
  ApiProxy: { request: vi.fn(async () => ({})) },
}));
vi.mock('react-redux', () => ({
  useSelector: (select: (s: unknown) => unknown) => select({ routes: { routes: store.routes } }),
}));
// The data hooks and API need Headlamp's runtime; these tests pass data in directly.
vi.mock('../api/hooks', () => ({
  useK4allData: vi.fn(),
  usePermissions: () => ({
    checking: false,
    patchClusterConfig: true,
    patchReleaseManifest: true,
  }),
}));
vi.mock('../api/k4allApi', () => ({}));

const NEW: Capabilities = capabilitiesOf('v0.7.3');
const OLD: Capabilities = capabilitiesOf('v0.7.2');
const CELLAR_ROUTE = {
  '/backup/:view?/:a?/:b?/:c?': { path: '/backup/:view?/:a?/:b?/:c?', name: 'cellar' },
};

const withVelero = (velero: VeleroConfig | undefined): Draft =>
  setIn(clusterConfigV270().spec!, ['features', 'velero'], velero);

function props(
  draft: Draft,
  opts: { update?: ReturnType<typeof vi.fn>; base?: Draft; caps?: Capabilities } = {}
) {
  return {
    draft,
    base: opts.base ?? withVelero({ enabled: true }),
    update: opts.update ?? vi.fn(),
    disabled: false,
    issues: [...validateSettings(draft), ...veleroIssues(draft)],
    status: {},
    caps: opts.caps ?? NEW,
  };
}

/** Runs the update function a section passed to its `update` callback. */
function applied(update: ReturnType<typeof vi.fn>, draft: Draft): Draft {
  expect(update).toHaveBeenCalled();
  const fn = update.mock.calls[update.mock.calls.length - 1][0] as (d: Draft) => Draft;
  return fn(draft);
}

function choose(label: string, option: string | RegExp) {
  fireEvent.mouseDown(screen.getByRole('combobox', { name: label }));
  fireEvent.click(within(screen.getByRole('listbox')).getByRole('option', { name: option }));
}

beforeEach(() => {
  store.routes = {};
});

describe('Velero settings (features.velero)', () => {
  it('turns the node agent off and back on to the default', () => {
    const update = vi.fn();
    const draft = withVelero({ enabled: true });
    render(<VeleroSettingsPanel {...props(draft, { update })} />);
    fireEvent.click(screen.getByRole('checkbox', { name: 'Node agent' }));
    expect(applied(update, draft).features?.velero).toEqual({ enabled: true, nodeAgent: false });
  });

  it('says what a backup keeps without the node agent', () => {
    render(<VeleroSettingsPanel {...props(withVelero({ enabled: true, nodeAgent: false }))} />);
    expect(screen.getByText(/nothing of the volumes' data leaves the cluster/)).toBeTruthy();
    expect(screen.getByRole('combobox', { name: 'Volume method' }).textContent).toBe(
      'Not set: snapshot only'
    );
    expect(screen.getAllByText('needs the node agent')).toHaveLength(2);
  });

  it('explains the three methods, marks what backups get, and writes the choice', () => {
    const update = vi.fn();
    const draft = withVelero({ enabled: true });
    render(<VeleroSettingsPanel {...props(draft, { update })} />);
    expect(screen.getByRole('combobox', { name: 'Volume method' }).textContent).toBe(
      'Not set: snapshot, then copy out of the cluster'
    );
    for (const label of ['Snapshot, then copy out of the cluster', 'Snapshot only', 'File copy']) {
      expect(screen.getAllByText(label).length).toBeGreaterThan(0);
    }
    expect(screen.getByText(/^A real backup\./)).toBeTruthy();
    expect(screen.getByText(/on its own it is not a backup/)).toBeTruthy();
    expect(screen.getByText(/not of one point in time/)).toBeTruthy();
    expect(screen.getAllByText('what backups get')).toHaveLength(1);
    choose('Volume method', 'File copy');
    expect(applied(update, draft).features?.velero?.defaults).toEqual({ volumeMethod: 'FileCopy' });
  });

  it('refuses a copy method without the node agent', () => {
    render(
      <VeleroSettingsPanel
        {...props(
          withVelero({ enabled: true, nodeAgent: false, defaults: { volumeMethod: 'FileCopy' } })
        )}
      />
    );
    expect(
      screen.getByText(
        'File copy needs the node agent: turn the node agent on, or choose Snapshot only.'
      )
    ).toBeTruthy();
  });

  it('writes the backup lifetime, reads it in words, and refuses days', () => {
    const update = vi.fn();
    const draft = withVelero({ enabled: true });
    const { rerender } = render(<VeleroSettingsPanel {...props(draft, { update })} />);
    expect(screen.getByText(/Not set: Velero keeps backups 30 days/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText('Keep backups for'), { target: { value: '168h' } });
    expect(applied(update, draft).features?.velero?.defaults).toEqual({ backupTTL: '168h' });
    rerender(
      <VeleroSettingsPanel
        {...props(withVelero({ enabled: true, defaults: { backupTTL: '168h' } }))}
      />
    );
    expect(screen.getByText('Backups that set no lifetime are kept 1 week.')).toBeTruthy();
    rerender(
      <VeleroSettingsPanel
        {...props(withVelero({ enabled: true, defaults: { backupTTL: '30d' } }))}
      />
    );
    expect(screen.getByText(/"30d" is not a duration/)).toBeTruthy();
  });

  it('is read-only with an operator that does not know features.velero, and says which does', () => {
    render(<VeleroSettingsPanel {...props(withVelero({ enabled: true }), { caps: OLD })} />);
    expect(screen.getAllByText('Coming with k4all-operator v0.7.3 (k4all v2.7.5)')).toHaveLength(3);
  });
});

describe("Velero's switch", () => {
  const rm = releaseManifestVelero();
  const card = (draft: Draft, base: Draft, statuses = rm.status!.components) => (
    <FeatureCard
      {...props(draft, { base })}
      def={VELERO_FEATURE}
      components={rm.spec!.components!}
      statuses={statuses}
      ready={false}
    />
  );

  it('says what turning Velero off does', () => {
    const on = withVelero({ enabled: true });
    render(card(withVelero({ enabled: false }), on));
    expect(screen.getByText('Will be removed')).toBeTruthy();
    expect(screen.getByText(/^Uninstalls cellar, velero\. k4all-operator keeps/)).toBeTruthy();
  });

  it("shows the operator's refusal while a backup runs", () => {
    const off = withVelero({ enabled: false });
    render(
      card(off, off, {
        ...rm.status!.components,
        velero: {
          state: 'Installed',
          message: 'uninstall refused: velero: backup nightly-20261214 is InProgress',
        },
      })
    );
    expect(screen.getByText('Removal refused')).toBeTruthy();
    expect(screen.getByText('k4all-operator keeps these installed')).toBeTruthy();
    expect(screen.getByText('velero: backup nightly-20261214 is InProgress')).toBeTruthy();
  });
});

describe('Cellar', () => {
  it('links Cellar only when its route is there', () => {
    const { rerender } = render(<CellarNote enabled cellarURL="/c/main/backup" />);
    expect(screen.getByRole('link', { name: 'Open Cellar' }).getAttribute('href')).toBe(
      '/c/main/backup'
    );
    rerender(<CellarNote enabled cellarURL={null} />);
    expect(screen.queryByRole('link', { name: 'Open Cellar' })).toBeNull();
    expect(screen.getByText(/Cellar, the backup console, comes with Velero/)).toBeTruthy();
    rerender(<CellarNote enabled={false} cellarURL={null} />);
    expect(screen.queryByText(/Cellar/)).toBeNull();
  });
});

describe('the Backups page', () => {
  const page = (d: K4allData) =>
    render(
      <MemoryRouter>
        <BackupEditor data={d} />
      </MemoryRouter>
    );
  const data = (cc = clusterConfigVelero(), rm = releaseManifestVelero()): K4allData => ({
    cc,
    rm,
    extraClusterConfigs: [],
    nodes: [],
    nodeConfigs: [],
    loading: false,
    crdsMissing: false,
    error: null,
  });

  it('shows VeleroReady and the way to Cellar while Headlamp has its route', async () => {
    store.routes = CELLAR_ROUTE;
    page(
      data(
        clusterConfigVelero(
          { enabled: true },
          {
            status: 'False',
            reason: 'NoStorageLocation',
            message: 'no storage location yet: add one in Cellar',
          }
        )
      )
    );
    expect(screen.getByText('Velero runs, and has no storage location yet')).toBeTruthy();
    expect(screen.getByText('no storage location yet: add one in Cellar')).toBeTruthy();
    for (const link of screen.getAllByRole('link', { name: 'Open Cellar' })) {
      expect(link.getAttribute('href')).toBe('/c/main/backup');
    }
    expect(screen.getByRole('checkbox', { name: 'Node agent' })).toBeTruthy();
    await waitFor(() =>
      expect(
        (screen.getByRole('checkbox', { name: 'Velero backups' }) as HTMLInputElement).disabled
      ).toBe(false)
    );
  });

  it('has no Cellar link without its route, and no settings while Velero is off', () => {
    const cc = clusterConfigV270();
    page(data(cc));
    expect(screen.queryByRole('link', { name: 'Open Cellar' })).toBeNull();
    expect(screen.queryByRole('checkbox', { name: 'Node agent' })).toBeNull();
    expect(screen.getByText(/With Velero on, this page also sets the node agent/)).toBeTruthy();
    expect(screen.getByText('Turning Velero off')).toBeTruthy();
  });

  it('says which operator brings Velero on an older one', () => {
    const rm = releaseManifestVelero();
    rm.status!.components!['k4all-operator'] = { state: 'Installed', installedVersion: 'v0.7.2' };
    page(data(clusterConfigV270(), rm));
    expect(screen.getByText('Velero backups need k4all-operator v0.7.3 (k4all v2.7.5)')).toBeTruthy();
    expect(
      (screen.getByRole('checkbox', { name: 'Velero backups' }) as HTMLInputElement).disabled
    ).toBe(true);
  });
});
