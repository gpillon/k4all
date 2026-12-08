/*
 * The installed version on the component page and in the Components table
 * (gpillon/k4all#202). k4all-operator writes the Unmanaged status without
 * installedVersion, so an Unmanaged component that runs read "Installed:
 * not installed": it now says the operator does not track its version.
 */

import { render, screen } from '@testing-library/react';
import React from 'react';
import { vi } from 'vitest';
import { buildRows } from '../../model/components';
import { defaultClusterConfig, releaseManifest } from '../../model/fixtures';
import { setIn } from '../../model/objects';
import { ComponentSpec, ComponentStatus } from '../../model/types';
import { InstalledVersionText, VersionCell } from './InstalledVersion';

vi.mock('@iconify/react', () => ({ Icon: () => null }));

const UNMANAGED: ComponentStatus = {
  state: 'Unmanaged',
  message: 'lifecycle not managed by operator',
};

function rowOf(name: string, spec: Partial<ComponentSpec>, status: ComponentStatus, ha = 'none') {
  const rm = releaseManifest();
  rm.spec!.components[name] = { ...rm.spec!.components[name], ...spec } as ComponentSpec;
  rm.status!.components![name] = status;
  const config = setIn(defaultClusterConfig().spec!, ['cluster', 'ha', 'type'], ha);
  return buildRows(rm, config).find(r => r.name === name)!;
}

describe('the installed version of a component', () => {
  it('says an Unmanaged component is not tracked, never "not installed"', () => {
    render(<InstalledVersionText row={rowOf('traefik', { management: 'Unmanaged' }, UNMANAGED)} />);
    expect(screen.getByText('not tracked while Unmanaged')).toBeTruthy();
    expect(screen.queryByText('not installed')).toBeNull();
  });

  it('shows the version recorded, and "not installed" for a component that is not', () => {
    render(
      <>
        <InstalledVersionText
          row={rowOf('traefik', {}, { state: 'Installed', installedVersion: '42.4.0' })}
        />
        <InstalledVersionText row={rowOf('kubevirt', {}, { state: 'Skipped' })} />
      </>
    );
    expect(screen.getByText('42.4.0')).toBeTruthy();
    expect(screen.getByText('not installed')).toBeTruthy();
  });
});

describe('VersionCell (Components table)', () => {
  it('does not show the release version as installed for an Unmanaged component', () => {
    render(<VersionCell row={rowOf('traefik', { management: 'Unmanaged' }, UNMANAGED)} />);
    expect(screen.getByText('not tracked')).toBeTruthy();
    expect(screen.queryByText('42.4.0')).toBeNull();
  });

  it('says so for a removal k4all-operator refused', () => {
    render(
      <VersionCell
        row={rowOf(
          'traefik',
          { management: 'Removed' },
          {
            state: 'Unmanaged',
            message:
              'uninstall refused: k4all-operator does not manage it (Unmanaged) and uninstalls ' +
              'nothing it does not manage: switch it to Managed first, then to Removed',
          }
        )}
      />
    );
    expect(screen.getByText('not tracked')).toBeTruthy();
  });

  it('keeps the release version of kube-vip when it is not used, as for any component that is off', () => {
    render(<VersionCell row={rowOf('kube-vip', { management: 'Unmanaged' }, UNMANAGED)} />);
    expect(screen.getByText('v1.3.1')).toBeTruthy();
  });

  it('says kube-vip is not tracked where it runs (HA kube-vip, Unmanaged by design)', () => {
    render(
      <VersionCell row={rowOf('kube-vip', { management: 'Unmanaged' }, UNMANAGED, 'kubevip')} />
    );
    expect(screen.getByText('not tracked')).toBeTruthy();
  });

  it('shows the installed version, and the step to the release version', () => {
    render(
      <>
        <VersionCell
          row={rowOf('traefik', {}, { state: 'Installed', installedVersion: '42.4.0' })}
        />
        <VersionCell
          row={rowOf('cert-manager', {}, { state: 'Upgrading', installedVersion: 'v1.17.4' })}
        />
      </>
    );
    expect(screen.getByText('42.4.0')).toBeTruthy();
    expect(screen.getByText('v1.17.4')).toBeTruthy();
  });
});
