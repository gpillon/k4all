/*
 * The management dialog never offers Removed for a component whose state is
 * Unmanaged: k4all-operator removes nothing it does not manage (from v0.7.1
 * it refuses, gpillon/k4all-operator#104; older ones marked it Removed and
 * left it running). A removal it refused can always be switched back.
 */

import { fireEvent, render, screen } from '@testing-library/react';
import React from 'react';
import { vi } from 'vitest';
import { buildRows } from '../../model/components';
import { defaultClusterConfig, releaseManifest } from '../../model/fixtures';
import { ComponentSpec, ComponentStatus } from '../../model/types';
import { ManagementDialog } from './ManagementDialog';

vi.mock('@iconify/react', () => ({ Icon: () => null }));
vi.mock('notistack', () => ({ useSnackbar: () => ({ enqueueSnackbar: vi.fn() }) }));
vi.mock('../../api/k4allApi', () => ({ setManagement: vi.fn() }));

const NOT_MANAGED =
  'uninstall refused: k4all-operator does not manage it (Unmanaged) and uninstalls nothing it ' +
  'does not manage: switch it to Managed first, then to Removed';

function open(name: string, spec: Partial<ComponentSpec>, status: ComponentStatus) {
  const rm = releaseManifest();
  rm.spec!.components[name] = { ...rm.spec!.components[name], ...spec } as ComponentSpec;
  rm.status!.components![name] = status;
  const cc = defaultClusterConfig().spec!;
  const row = buildRows(rm, cc).find(r => r.name === name)!;
  render(<ManagementDialog open onClose={() => undefined} rm={rm} row={row} config={cc} />);
}

const radio = (title: string) =>
  screen.getByRole('radio', { name: new RegExp(`^${title}`) }) as HTMLInputElement;
const save = () => screen.getByRole('button', { name: 'Save' }) as HTMLButtonElement;

describe('ManagementDialog', () => {
  it('does not offer Removed for a component whose state is Unmanaged', () => {
    open(
      'gateway-api',
      { management: 'Unmanaged' },
      { state: 'Unmanaged', message: 'lifecycle not managed by operator' }
    );
    expect(radio('Removed').disabled).toBe(true);
    expect(radio('Managed').disabled).toBe(false);
    expect(
      screen.getByText(
        'Not possible: k4all-operator does not manage it (its state is Unmanaged) and ' +
          'uninstalls nothing it does not manage: switch it to Managed first, then to Removed.'
      )
    ).toBeTruthy();
  });

  it('offers Removed once the operator manages it', () => {
    open('gateway-api', {}, { state: 'Installed', installedVersion: 'v1.6.3' });
    expect(radio('Removed').disabled).toBe(false);
  });

  it('says why a removal was refused, and lets it switch back', () => {
    open(
      'gateway-api',
      { management: 'Removed' },
      { state: 'Unmanaged', installedVersion: 'v1.6.3', message: NOT_MANAGED }
    );
    expect(
      screen.getByText(
        'k4all-operator did not uninstall it: k4all-operator does not manage it (Unmanaged) and ' +
          'uninstalls nothing it does not manage: switch it to Managed first, then to Removed.'
      )
    ).toBeTruthy();
    expect(save().disabled).toBe(true);
    fireEvent.click(radio('Managed'));
    expect(save().disabled).toBe(false);
    fireEvent.click(radio('Unmanaged'));
    expect(save().disabled).toBe(false);
  });
});
