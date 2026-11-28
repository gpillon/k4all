/*
 * Rendering tests of the NFS parts of the Storage page (k4all v2.7.2,
 * operator v0.7.0): the switch with the uninstall guard and the snapshot
 * controller, the NFS servers table with the four probe results, the add /
 * edit / remove dialogs and their checks, Probe now, the default class
 * picker, a viewer, and an older operator. Icons are stubbed; Headlamp's
 * lib gives the cluster name and ApiProxy.
 */

import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import React from 'react';
import { vi } from 'vitest';
import { Capabilities, capabilitiesOf } from '../model/capabilities';
import {
  clusterConfigNfs,
  clusterConfigV270,
  nfsEntry,
  nfsStorageClasses,
  releaseManifestV272Nfs,
  storageClass,
} from '../model/fixtures';
import { nfsIssues, PROBE_TEXT } from '../model/nfs';
import { setIn } from '../model/objects';
import { Draft } from '../model/settings';
import { ClusterConfigObject, ClusterConfigStatus, NFSClass } from '../model/types';
import { validateSettings } from '../model/validation';
import { FeatureCard } from './settings/FeaturesSection';
import {
  DefaultClassPanel,
  NFS_FEATURE,
  NfsClassDialog,
  NfsFeatureNote,
  NfsServersPanel,
} from './storage/nfsSections';

vi.mock('@iconify/react', () => ({ Icon: () => null }));
vi.mock('@kinvolk/headlamp-plugin/lib', () => ({
  Utils: { getCluster: () => 'main' },
  Router: { createRouteURL: (name: string) => `/c/main/${name}` },
  ApiProxy: { request: vi.fn(async () => ({})) },
}));

const V070: Capabilities = capabilitiesOf('v0.7.0');
const V061: Capabilities = capabilitiesOf('v0.6.1');
/** Two minutes after the fixture's probes. */
const NOW = Date.parse('2026-11-24T02:22:00Z');

function props(
  draft: Draft,
  opts: {
    update?: ReturnType<typeof vi.fn>;
    base?: Draft;
    disabled?: boolean;
    caps?: Capabilities;
    status?: ClusterConfigStatus;
  } = {}
) {
  const base = opts.base ?? clusterConfigNfs().spec!;
  return {
    draft,
    base,
    update: opts.update ?? vi.fn(),
    disabled: opts.disabled ?? false,
    issues: [...validateSettings(draft), ...nfsIssues(draft, base)],
    status: opts.status ?? clusterConfigNfs().status,
    caps: opts.caps ?? V070,
  };
}

/** Runs the update function a section passed to its `update` callback. */
function applied(update: ReturnType<typeof vi.fn>, draft: Draft): Draft {
  expect(update).toHaveBeenCalled();
  const fn = update.mock.calls[update.mock.calls.length - 1][0] as (d: Draft) => Draft;
  return fn(draft);
}

function choose(label: string | RegExp, option: string | RegExp) {
  fireEvent.mouseDown(screen.getByRole('combobox', { name: label }));
  fireEvent.click(within(screen.getByRole('listbox')).getByRole('option', { name: option }));
}

function panel(
  draft: Draft,
  opts: Parameters<typeof props>[1] & {
    cc?: ClusterConfigObject;
    onProbe?: (entry: string) => Promise<void>;
  } = {}
) {
  const cc = opts.cc ?? clusterConfigNfs();
  return (
    <NfsServersPanel
      {...props(draft, opts)}
      storageClasses={nfsStorageClasses()}
      rm={releaseManifestV272Nfs()}
      cc={cc}
      onProbe={opts.onProbe ?? vi.fn(async () => undefined)}
      now={NOW}
    />
  );
}

const rowOf = (name: string) =>
  screen
    .getAllByRole('row')
    .find(r => within(r).queryAllByText(name, { selector: 'code' }).length > 0)!;

const spec = () => clusterConfigNfs().spec!;
const classes = (d: Draft) => d.features?.nfs?.classes ?? [];

// ------------------------------------------------------------------ switch

describe('the NFS storage switch', () => {
  const rm = releaseManifestV272Nfs();
  const off = setIn(clusterConfigV270().spec!, ['features', 'virt', 'enabled'], false);

  it('says the snapshot controller comes along without virt or Rook', () => {
    render(
      <FeatureCard
        {...props(off, { base: off })}
        def={NFS_FEATURE}
        components={rm.spec!.components!}
      >
        <NfsFeatureNote draft={off} base={off} />
      </FeatureCard>
    );
    expect(screen.getByText(/also installs the snapshot controller/)).toBeTruthy();
    expect(screen.getByText('csi-driver-nfs', { selector: 'span' })).toBeTruthy();
    expect(screen.getByText('snapshot-controller', { selector: 'span' })).toBeTruthy();
  });

  it('says nothing of it with virt on', () => {
    const virt = clusterConfigV270().spec!;
    render(<NfsFeatureNote draft={virt} base={virt} />);
    expect(screen.queryByText(/also installs the snapshot controller/)).toBeNull();
  });

  it("shows the uninstall guard's refusal as the virt and Rook switches do", () => {
    const status = releaseManifestV272Nfs();
    status.status!.components!['csi-driver-nfs'] = {
      state: 'Installed',
      message:
        'uninstall refused: csi-driver-nfs: 2 PersistentVolumes of nfs.csi.k8s.io exist ' +
        '(apps/data, apps/logs): without the driver their pods cannot mount and their deletes ' +
        'never finish; delete them first',
    };
    const nfsOff = setIn(spec(), ['features', 'nfs', 'enabled'], false);
    render(
      <FeatureCard
        {...props(nfsOff, { base: nfsOff })}
        def={NFS_FEATURE}
        components={status.spec!.components!}
        statuses={status.status!.components}
      />
    );
    expect(screen.getByText('Removal refused')).toBeTruthy();
    expect(screen.getByText('k4all-operator keeps these installed')).toBeTruthy();
    expect(screen.getByText(/2 PersistentVolumes of nfs\.csi\.k8s\.io exist/)).toBeTruthy();
  });

  it('says what turning it off does', () => {
    const nfsOff = setIn(spec(), ['features', 'nfs', 'enabled'], false);
    render(
      <FeatureCard
        {...props(nfsOff)}
        def={NFS_FEATURE}
        components={rm.spec!.components!}
      />
    );
    // virt keeps the snapshot controller: only the driver goes
    expect(screen.getByText(/^Uninstalls csi-driver-nfs\. k4all-operator keeps/)).toBeTruthy();
  });
});

// ------------------------------------------------------------------- table

describe('the NFS servers table', () => {
  it('shows the four probe results in words, the volumes and a removed entry', () => {
    render(panel(spec()));
    expect(within(rowOf('nas')).getByText(PROBE_TEXT.numeric)).toBeTruthy();
    expect(within(rowOf('nas-names')).getByText(PROBE_TEXT.names)).toBeTruthy();
    expect(within(rowOf('nas-squash')).getByText(PROBE_TEXT.squashed)).toBeTruthy();
    expect(within(rowOf('nas-labeled')).getByText(PROBE_TEXT.numeric)).toBeTruthy();
    expect(within(rowOf('nas-labeled')).getByText(PROBE_TEXT.labeled)).toBeTruthy();
    expect(
      screen.getByRole('link', { name: 'How to set up the server' }).getAttribute('href')
    ).toBe('https://github.com/gpillon/k4all/blob/main/docs/nfs.md');
    expect(within(rowOf('nas')).getByText('12 volumes')).toBeTruthy();
    expect(within(rowOf('nas')).getByText('yes')).toBeTruthy();
    expect(within(rowOf('nas-squash')).getByText('3 volumes, 1 with older mount options')).toBeTruthy();
    expect(within(rowOf('nas-labeled')).getByText('4.2')).toBeTruthy();
    expect(within(rowOf('nas')).getAllByText('Probed 2 min ago')).toHaveLength(1);
    // removed earlier, its volumes still there: no edit
    const old = rowOf('old-nas');
    expect(within(old).getByText('Removed; 2 volumes still use it.')).toBeTruthy();
    expect(within(old).queryByRole('button')).toBeNull();
    expect(within(rowOf('nas')).getByText('Managed by k4all')).toBeTruthy();
    expect(screen.getByText(/that k4all did not make:/)).toBeTruthy();
    expect(screen.getByText('console-nfs', { selector: 'code' })).toBeTruthy();
  });

  it('shows an entry the hook skips', () => {
    const rm = releaseManifestV272Nfs();
    rm.status!.components!['csi-driver-nfs'] = {
      state: 'Installed',
      message:
        'installed but hook failed: StorageClass nas-names exists and k4all did not make it: entry ' +
        'nas-names is skipped (delete that StorageClass, or give the entry another name)',
    };
    const cc = clusterConfigNfs();
    cc.status!.features!.nfs!.classes![1].storageClass = '';
    render(
      <NfsServersPanel
        {...props(spec(), { status: cc.status })}
        storageClasses={nfsStorageClasses()}
        rm={rm}
        cc={cc}
        onProbe={vi.fn()}
        now={NOW}
      />
    );
    expect(
      screen.getByText(
        'StorageClass nas-names exists and k4all did not make it: entry nas-names is skipped (delete that StorageClass, or give the entry another name).'
      )
    ).toBeTruthy();
    // no class, no probe to ask for
    expect(screen.queryByRole('button', { name: 'Probe nas-names now' })).toBeNull();
  });

  it('asks for a probe, and shows "probing" until probe.at changes', async () => {
    const onProbe = vi.fn(async () => undefined);
    const { rerender } = render(panel(spec(), { onProbe }));
    fireEvent.click(screen.getByRole('button', { name: 'Probe nas now' }));
    expect(onProbe).toHaveBeenCalledWith('nas');
    await waitFor(() => expect(within(rowOf('nas')).getByText('Probing')).toBeTruthy());
    expect(screen.queryByRole('button', { name: 'Probe nas now' })).toBeNull();
    // the operator started it: at is its start, the message what it waits for
    const cc = clusterConfigNfs();
    cc.status!.features!.nfs!.classes![0].probe = {
      reachable: true,
      at: '2026-11-24T02:21:30Z',
      message: "probe running: waiting for the probe's volume",
    };
    rerender(panel(spec(), { onProbe, status: cc.status }));
    expect(within(rowOf('nas')).getByText("Waiting for the probe's volume.")).toBeTruthy();
    expect(within(rowOf('nas')).getByText('Started 30 s ago')).toBeTruthy();
    // and finished
    cc.status!.features!.nfs!.classes![0].probe = {
      reachable: true,
      owners: 'numeric',
      at: '2026-11-24T02:21:50Z',
    };
    rerender(panel(spec(), { onProbe, status: cc.status }));
    expect(within(rowOf('nas')).getByText('Numeric owners')).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Probe nas now' })).toBeTruthy();
  });

  it('shows a probe asked through the annotation as probing, and a failed request', async () => {
    const cc = clusterConfigNfs();
    cc.metadata.annotations = { 'k4all.magesgate.com/nfs-probe': 'nas-names' };
    const onProbe = vi.fn(async () => {
      throw new Error('Forbidden - clusterconfigs is forbidden');
    });
    render(panel(spec(), { cc, onProbe }));
    expect(within(rowOf('nas-names')).getByText('Probing')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Probe nas-squash now' }));
    await waitFor(() =>
      expect(screen.getByText(/Probe now for nas-squash failed: Forbidden/)).toBeTruthy()
    );
    expect(screen.getByRole('button', { name: 'Probe nas-squash now' })).toBeTruthy();
  });

  it('says an unreachable server waits for Probe now', () => {
    const cc = clusterConfigNfs();
    cc.status!.features!.nfs!.classes![1].probe = {
      reachable: false,
      at: '2026-11-24T02:20:00Z',
      message: 'cannot reach nas.example.lan:2049 from the operator: i/o timeout',
    };
    render(panel(spec(), { status: cc.status }));
    const row = rowOf('nas-names');
    expect(within(row).getByText(PROBE_TEXT.unreachable)).toBeTruthy();
    expect(within(row).getByText(/fix the server, then Probe now/)).toBeTruthy();
    expect(within(row).getByRole('button', { name: 'Probe nas-names now' })).toBeTruthy();
  });

  it('shows a viewer the table and no buttons', () => {
    render(panel(spec(), { disabled: true }));
    expect(screen.getAllByText(PROBE_TEXT.numeric)).toHaveLength(2);
    expect(screen.queryByRole('button')).toBeNull();
  });

  it('says what it needs with an operator before v0.7.0, and writes nothing', () => {
    render(panel(spec(), { caps: V061 }));
    expect(screen.getByText('NFS servers need k4all v2.7.2')).toBeTruthy();
    expect(screen.getByText(/runs k4all-operator v0\.6\.1/)).toBeTruthy();
    expect(screen.queryByRole('button')).toBeNull();
    expect(screen.queryByRole('table')).toBeNull();
  });
});

// ---------------------------------------------------------------- dialogs

describe('add, edit and remove', () => {
  function fill(label: string | RegExp, value: string) {
    fireEvent.change(screen.getByLabelText(label), { target: { value } });
  }

  it('adds an entry with the defaults shown', () => {
    const update = vi.fn();
    render(panel(spec(), { update }));
    fireEvent.click(screen.getByRole('button', { name: 'Add an NFS server' }));
    const dialog = screen.getByRole('dialog');
    expect((within(dialog).getByLabelText(/Folder of each volume/) as HTMLInputElement).value).toBe(
      '${pvc.metadata.namespace}/${pvc.metadata.name}-${pv.metadata.name}'
    );
    expect((within(dialog).getByLabelText('Mount permissions') as HTMLInputElement).value).toBe('0');
    expect(within(dialog).getByRole('combobox', { name: /NFS version/ }).textContent).toBe(
      '4.1 (default)'
    );
    fill('Name', 'backup');
    fill('Server', '192.0.2.20');
    fill('Share', '/export/backup');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Add' }));
    const added = classes(applied(update, spec())).slice(-1)[0];
    expect(added).toEqual({
      name: 'backup',
      server: '192.0.2.20',
      share: '/export/backup',
      nfsVersion: '4.1',
      subDir: '${pvc.metadata.namespace}/${pvc.metadata.name}-${pv.metadata.name}',
      reclaimPolicy: 'Delete',
      onDelete: 'delete',
      mountPermissions: '0',
    });
  });

  it('refuses a mount option with a comma, and the ones the version sets', () => {
    const onSave = vi.fn();
    render(
      <NfsClassDialog others={[]} storageClasses={[]} onClose={vi.fn()} onSave={onSave} />
    );
    fill('Name', 'backup');
    fill('Server', 'nas.example.lan');
    fill('Share', '/export');
    fill(/Mount options/, 'noatime,nconnect=4\nvers=4.2');
    expect(screen.getByText(/"noatime,nconnect=4": one mount option per line, no comma\./)).toBeTruthy();
    expect(screen.getByText(/"vers=4\.2": nfsvers= and vers= are set by the NFS version\./)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Add' }));
    expect(onSave).not.toHaveBeenCalled();
    fill(/Mount options/, 'noatime\nnconnect=4');
    fireEvent.click(screen.getByRole('button', { name: 'Add' }));
    expect(onSave.mock.calls[0][0].mountOptions).toEqual(['noatime', 'nconnect=4']);
  });

  it('checks the subDir variables', () => {
    render(<NfsClassDialog others={[]} storageClasses={[]} onClose={vi.fn()} onSave={vi.fn()} />);
    fill(/Folder of each volume/, '${pvc.metadata.name}');
    expect(screen.getByText(/subDir must hold \$\{pv\.metadata\.name\}, or both/)).toBeTruthy();
    fill(/Folder of each volume/, '${pv.metadata.uid}');
    expect(screen.getByText(/subDir knows only/)).toBeTruthy();
    fill(/Folder of each volume/, '');
    expect(screen.getByText(/Empty: one folder per volume, named after its PersistentVolume/)).toBeTruthy();
  });

  it('refuses reserved and taken names, and warns of a class k4all did not make', () => {
    render(
      <NfsClassDialog
        others={[nfsEntry('nas', '/srv/nfs/numeric')]}
        storageClasses={[storageClass('local', { provisioner: 'example.com/local' })]}
        onClose={vi.fn()}
        onSave={vi.fn()}
      />
    );
    fill('Name', 'ceph-rbd');
    expect(screen.getByText("topolvm-provisioner, ceph-rbd and ceph-cephfs are k4all's other classes.")).toBeTruthy();
    fill('Name', 'nas');
    expect(screen.getByText('Another entry is named nas.')).toBeTruthy();
    fill('Name', 'local');
    expect(screen.getByText(/A StorageClass local exists and k4all did not make it/)).toBeTruthy();
  });

  it('allows one default for VMs', () => {
    render(
      <NfsClassDialog
        others={[nfsEntry('nas', '/srv/nfs/numeric', { defaultForVMs: true })]}
        storageClasses={[]}
        onClose={vi.fn()}
        onSave={vi.fn()}
      />
    );
    fireEvent.click(screen.getByRole('checkbox', { name: 'Default for VMs' }));
    expect(
      screen.getByText('At most one class can be the default for VMs: nas is already.')
    ).toBeTruthy();
  });

  it('notes what NFS 4.2 risks', () => {
    render(<NfsClassDialog others={[]} storageClasses={[]} onClose={vi.fn()} onSave={vi.fn()} />);
    expect(screen.queryByText(/4\.1 is the safe choice/)).toBeNull();
    choose(/NFS version/, '4.2');
    expect(
      screen.getByText(
        'Against a server that exports SELinux labels, volumes shared by several pods break; 4.1 is the safe choice.'
      )
    ).toBeTruthy();
  });

  it('edits an entry: server and share read-only, what each change does', () => {
    const update = vi.fn();
    render(panel(spec(), { update }));
    fireEvent.click(screen.getByRole('button', { name: 'Edit nas-squash' }));
    const dialog = screen.getByRole('dialog');
    expect((within(dialog).getByLabelText('Server') as HTMLInputElement).disabled).toBe(true);
    expect((within(dialog).getByLabelText('Share') as HTMLInputElement).disabled).toBe(true);
    expect((within(dialog).getByLabelText('Name') as HTMLInputElement).disabled).toBe(true);
    expect(within(dialog).getAllByText(/To use another server or export, add a new entry\./)).toHaveLength(2);
    expect(
      within(dialog).getAllByText(
        /Changing this recreates the StorageClass; existing volumes keep their settings\./
      )
    ).toHaveLength(4);
    expect(
      within(dialog).getAllByText(/New volumes only; existing volumes keep their options\./)
    ).toHaveLength(2);
    fireEvent.change(within(dialog).getByLabelText('Mount permissions'), {
      target: { value: '2775' },
    });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Done' }));
    const edited = classes(applied(update, spec())).find(c => c.name === 'nas-squash')!;
    expect(edited).toEqual({ ...spec().features!.nfs!.classes![2], mountPermissions: '2775' });
  });

  it('asks before removing an entry with volumes, and removes one without at once', () => {
    const update = vi.fn();
    render(panel(spec(), { update }));
    fireEvent.click(screen.getByRole('button', { name: 'Remove nas-names' }));
    expect(classes(applied(update, spec())).map(c => c.name)).toEqual([
      'nas',
      'nas-squash',
      'nas-labeled',
    ]);
    update.mockClear();
    fireEvent.click(screen.getByRole('button', { name: 'Remove nas-squash' }));
    expect(update).not.toHaveBeenCalled();
    const dialog = screen.getByRole('dialog');
    expect(within(dialog).getByText(/^3 volumes use nas-squash\. They keep working/)).toBeTruthy();
    expect(within(dialog).getByText(/New volumes can no longer use nas-squash/)).toBeTruthy();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Remove' }));
    expect(classes(applied(update, spec())).map(c => c.name)).not.toContain('nas-squash');
  });

  it('does not remove the default class', () => {
    const draft = setIn(spec(), ['storage', 'defaultClass'], 'nas-names');
    const update = vi.fn();
    render(panel(draft, { update, base: draft }));
    const remove = screen.getByRole('button', { name: 'Remove nas-names' }) as HTMLButtonElement;
    expect(remove.disabled).toBe(true);
    expect(within(rowOf('nas-names')).getByText('default class')).toBeTruthy();
  });

  it('marks a removed entry until saved, with Keep', () => {
    const update = vi.fn();
    const draft = setIn(spec(), ['features', 'nfs', 'classes'], spec().features!.nfs!.classes!.slice(0, 3));
    render(panel(draft, { update }));
    expect(within(rowOf('nas-labeled')).getByText('will be removed')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Keep nas-labeled' }));
    expect(classes(applied(update, draft)).map(c => c.name)).toContain('nas-labeled');
  });
});

// ---------------------------------------------------------- default class

describe('the default storage class', () => {
  function picker(draft: Draft, opts: Parameters<typeof props>[1] & { classes?: never } = {}) {
    return (
      <DefaultClassPanel
        {...props(draft, opts)}
        storageClasses={nfsStorageClasses()}
        rm={releaseManifestV272Nfs()}
      />
    );
  }

  it("shows TopoLVM as k4all's default while absent, and the live default", () => {
    render(picker(spec()));
    expect(screen.getByRole('combobox', { name: 'Default storage class' }).textContent).toBe(
      "TopoLVM (k4all's default)"
    );
    expect(screen.getByText('topolvm-provisioner')).toBeTruthy();
  });

  it('writes and clears spec.storage.defaultClass', () => {
    const update = vi.fn();
    const { unmount } = render(picker(spec(), { update }));
    choose('Default storage class', 'nas (NFS, nas.example.lan:/srv/nfs/numeric)');
    expect(applied(update, spec()).storage).toEqual({ defaultClass: 'nas' });
    unmount();
    const picked = setIn(spec(), ['storage', 'defaultClass'], 'nas');
    const update2 = vi.fn();
    render(picker(picked, { update: update2 }));
    choose('Default storage class', "TopoLVM (k4all's default)");
    expect(applied(update2, picked).storage).toBeUndefined();
  });

  it("shows topolvm's wait and a default k4all did not make", () => {
    const rm = releaseManifestV272Nfs();
    rm.status!.components!.topolvm = {
      state: 'Installed',
      message:
        'waiting: the default StorageClass stays as it is until StorageClass nas exists (spec.storage.defaultClass)',
    };
    const sc = [
      ...nfsStorageClasses(),
      storageClass('local-path', {
        provisioner: 'rancher.io/local-path',
        isDefault: true,
        created: '2026-11-25T00:00:00Z',
      }),
    ];
    render(<DefaultClassPanel {...props(spec())} storageClasses={sc} rm={rm} />);
    expect(screen.getByText(/stays as it is until StorageClass nas exists/)).toBeTruthy();
    expect(
      screen.getByText(/local-path is also annotated as the default, and k4all did not make it/)
    ).toBeTruthy();
    expect(screen.getByText(/two defaults exist, and Kubernetes gives a claim/)).toBeTruthy();
  });

  it('is read-only for a viewer and with an older operator', () => {
    const { unmount } = render(picker(spec(), { disabled: true }));
    expect(
      screen.getByRole('combobox', { name: 'Default storage class' }).getAttribute('aria-disabled')
    ).toBe('true');
    unmount();
    render(picker(spec(), { caps: V061 }));
    expect(
      screen.getByRole('combobox', { name: 'Default storage class' }).getAttribute('aria-disabled')
    ).toBe('true');
    expect(screen.getByText(/Coming with k4all-operator v0\.7\.0/)).toBeTruthy();
  });

  it('says an entry that is the default cannot go', () => {
    const base = setIn(spec(), ['storage', 'defaultClass'], 'nas');
    const draft = setIn(
      base,
      ['features', 'nfs', 'classes'],
      base.features!.nfs!.classes!.filter((c: NFSClass) => c.name !== 'nas')
    );
    render(
      <DefaultClassPanel
        {...props(draft, { base })}
        storageClasses={nfsStorageClasses()}
        rm={releaseManifestV272Nfs()}
      />
    );
    expect(
      screen.getByText('nas is the default StorageClass: pick another default first, then remove it.')
    ).toBeTruthy();
  });
});
