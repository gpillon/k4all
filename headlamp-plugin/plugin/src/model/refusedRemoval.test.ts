/*
 * Management Removed on a component k4all-operator does not manage
 * (gpillon/k4all-operator#104). From operator v0.7.1 the operator refuses it:
 * the state stays Unmanaged, the message starts with "uninstall refused: ",
 * Ready is False with reason UninstallRefused. v0.7.0 and older marked such
 * a component Removed and left it running. The addon says what the operator
 * did, and the management dialog does not offer Removed for a component
 * whose state is Unmanaged, whatever the operator's version.
 */

import { buildRows, componentNotice, ComponentRow, removalBlockers, removalRefusal } from './components';
import { defaultClusterConfig, releaseManifest } from './fixtures';
import { clusterHealth } from './health';
import { ComponentSpec, ComponentStatus, ReleaseManifestObject } from './types';

const NOW = Date.parse('2026-11-17T10:03:00Z');
const config = () => defaultClusterConfig().spec!;

/** k4all-operator v0.7.1's refusal (refusedRemoval), as written in the status. */
const NOT_MANAGED =
  'uninstall refused: k4all-operator does not manage it (Unmanaged) and uninstalls nothing it ' +
  'does not manage: switch it to Managed first, then to Removed';
const FOREIGN_STATIC_POD =
  'uninstall refused: k4all-operator did not write its static pod manifest and removes only ' +
  'what it wrote: delete the manifest on the nodes, then set management Unmanaged';

function manifest(
  components: Record<string, { spec?: Partial<ComponentSpec>; status?: ComponentStatus }>
): ReleaseManifestObject {
  const rm = releaseManifest();
  rm.status!.components!['cert-manager'] = { state: 'Installed', installedVersion: 'v1.21.3' };
  for (const [name, c] of Object.entries(components)) {
    rm.spec!.components[name] = { ...rm.spec!.components[name], ...c.spec } as ComponentSpec;
    if (c.status) {
      rm.status!.components![name] = c.status;
    }
  }
  return rm;
}

function row(rm: ReleaseManifestObject, name: string): ComponentRow {
  return buildRows(rm, config()).find(r => r.name === name)!;
}

describe('a removal k4all-operator refuses (operator v0.7.1)', () => {
  const refused = () =>
    manifest({
      traefik: {
        spec: { management: 'Removed' },
        status: { state: 'Unmanaged', installedVersion: '42.4.0', message: NOT_MANAGED },
      },
    });

  it('reads it as a refusal of a component the operator does not manage', () => {
    expect(componentNotice({ state: 'Unmanaged', message: NOT_MANAGED })).toEqual({
      kind: 'refused',
      text: NOT_MANAGED.slice('uninstall refused: '.length),
      notManaged: true,
    });
    // the uninstall guard (v0.5.7) keeps a component it manages: Installed
    const guard = componentNotice({
      state: 'Installed',
      message: 'uninstall refused: 2 VirtualMachines exist',
    });
    expect(guard).toEqual({ kind: 'refused', text: '2 VirtualMachines exist' });
    expect(guard?.notManaged).toBeUndefined();
  });

  it('says on the row that the operator did not uninstall it, and why', () => {
    expect(row(refused(), 'traefik').activation.reason).toBe(
      'Removed, but not uninstalled: k4all-operator does not manage it (Unmanaged) and ' +
        'uninstalls nothing it does not manage: switch it to Managed first, then to Removed.'
    );
    expect(removalRefusal(row(refused(), 'traefik'))).toBe(
      'k4all-operator does not manage it (Unmanaged) and uninstalls nothing it does not ' +
        'manage: switch it to Managed first, then to Removed.'
    );
  });

  it('says the refusal in place of what the release says of a removal', () => {
    const rm = manifest({
      'kubevirt-manager': { status: { state: 'Unmanaged', message: NOT_MANAGED } },
    });
    expect(row(rm, 'kubevirt-manager').activation.reason).toMatch(
      /^Removed, but not uninstalled: k4all-operator does not manage it/
    );
  });

  it('keeps "the operator uninstalls it" for a removal it did not refuse', () => {
    const rm = manifest({
      traefik: { spec: { management: 'Removed' }, status: { state: 'Uninstalling' } },
    });
    expect(row(rm, 'traefik').activation.reason).toBe('Removed: the operator uninstalls it.');
    expect(removalRefusal(row(rm, 'traefik'))).toBeUndefined();
    expect(row(manifest({}), 'kubevirt-manager').activation.reason).toMatch(
      /^Removed: replaced by Hangar\./
    );
  });

  it('reads a refusal only on a component set to Removed', () => {
    // the uninstall guard of a feature turned off: management stays Managed
    const rm = manifest({
      kubevirt: {
        status: { state: 'Installed', message: 'uninstall refused: 2 VirtualMachines exist' },
      },
    });
    expect(removalRefusal(row(rm, 'kubevirt'))).toBeUndefined();
  });

  it('banners it without "It removes it once that is gone"', () => {
    const rm = refused();
    const h = clusterHealth({
      rm,
      cc: defaultClusterConfig(),
      rows: buildRows(rm, config()),
      nodes: [],
      now: NOW,
    });
    expect(h.banners).toEqual([
      {
        id: 'removalRefused',
        severity: 'warning',
        title: 'k4all-operator does not remove traefik',
        detail:
          'traefik: k4all-operator does not manage it (Unmanaged) and uninstalls nothing it ' +
          'does not manage: switch it to Managed first, then to Removed.',
      },
    ]);
  });

  it('banners each kind of refusal on its own', () => {
    const rm = manifest({
      traefik: {
        spec: { management: 'Removed' },
        status: { state: 'Unmanaged', message: NOT_MANAGED },
      },
      'kube-vip': {
        spec: { management: 'Removed' },
        status: { state: 'Unmanaged', message: FOREIGN_STATIC_POD },
      },
      kubevirt: {
        status: { state: 'Installed', message: 'uninstall refused: 2 VirtualMachines exist' },
      },
    });
    const h = clusterHealth({
      rm,
      cc: defaultClusterConfig(),
      rows: buildRows(rm, config()),
      nodes: [],
      now: NOW,
    });
    expect(h.banners.map(b => [b.id, b.title, b.detail])).toEqual([
      [
        'refused',
        'k4all-operator keeps kubevirt installed',
        'kubevirt: 2 VirtualMachines exist. It removes it once that is gone.',
      ],
      [
        'removalRefused',
        'k4all-operator does not remove kube-vip, traefik',
        'kube-vip: k4all-operator did not write its static pod manifest and removes only what ' +
          'it wrote: delete the manifest on the nodes, then set management Unmanaged; ' +
          'traefik: k4all-operator does not manage it (Unmanaged) and uninstalls nothing it ' +
          'does not manage: switch it to Managed first, then to Removed.',
      ],
    ]);
  });
});

describe('removalBlockers of a component whose state is Unmanaged', () => {
  const MANAGED_FIRST =
    'k4all-operator does not manage it (its state is Unmanaged) and uninstalls nothing it does ' +
    'not manage: switch it to Managed first, then to Removed.';

  it('says "switch it to Managed first" while its management is Unmanaged', () => {
    // a component restored from 1.x starts Unmanaged (k4all#50)
    const rm = manifest({
      'gateway-api': {
        spec: { management: 'Unmanaged' },
        status: { state: 'Unmanaged', message: 'lifecycle not managed by operator' },
      },
    });
    expect(removalBlockers(row(rm, 'gateway-api'), config())).toEqual([MANAGED_FIRST]);
  });

  it('says it for a static pod as well', () => {
    const rm = manifest({
      'kube-vip': {
        spec: { management: 'Unmanaged' },
        status: { state: 'Unmanaged', message: 'lifecycle not managed by operator' },
      },
    });
    expect(removalBlockers(row(rm, 'kube-vip'), config())).toEqual([MANAGED_FIRST]);
  });

  it('points a static pod the operator did not write to its manifest', () => {
    // management Managed, but the manifest on the nodes is not the operator's
    const rm = manifest({
      'kube-vip': { status: { state: 'Unmanaged', message: 'lifecycle not managed by operator' } },
    });
    expect(removalBlockers(row(rm, 'kube-vip'), config())).toEqual([
      'k4all-operator did not write its static pod manifest (its state is Unmanaged) and ' +
        'removes only what it wrote: delete the manifest on the nodes, then set it to Unmanaged.',
    ]);
  });

  it('waits for the operator after a switch to Managed', () => {
    const rm = manifest({
      'gateway-api': { status: { state: 'Unmanaged', message: 'lifecycle not managed by operator' } },
    });
    expect(removalBlockers(row(rm, 'gateway-api'), config())).toEqual([
      'k4all-operator does not manage it yet (its state is still Unmanaged): wait until it ' +
        'installs or adopts it, then set it to Removed.',
    ]);
  });

  it('lets a component go whose state is not Unmanaged', () => {
    const rm = manifest({
      'gateway-api': { spec: { management: 'Unmanaged' }, status: { state: 'Installed' } },
    });
    expect(removalBlockers(row(rm, 'gateway-api'), config())).toEqual([]);
    expect(removalBlockers(row(manifest({}), 'kube-vip'), config())).toEqual([]);
  });
});
