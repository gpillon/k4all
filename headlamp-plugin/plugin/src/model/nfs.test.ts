/*
 * The NFS model (k4all v2.7.2, operator v0.7.0): the CRD's rules as the
 * dialogs check them, the entries the form writes, the probe results in
 * words, the nfs-probe annotation, the operator's messages, the default
 * class picker, the rows and the review texts.
 */

import { capabilitiesOf } from './capabilities';
import { describeChanges } from './changes';
import { componentActivation, componentNotice } from './components';
import {
  clusterConfigNfs,
  clusterConfigV270,
  nfsEntry,
  nfsStorageClasses,
  releaseManifestV272Nfs,
  storageClass,
} from './fixtures';
import {
  defaultClassOptions,
  defaultClassWait,
  entryFromForm,
  entryProblems,
  foreignNfsClasses,
  formOf,
  isK4allClass,
  liveDefaults,
  mountOptionProblem,
  newForm,
  nfsClassChanges,
  nfsIssues,
  nfsRows,
  NOTES,
  parseMountOptions,
  pickerValue,
  PROBE_TEXT,
  probeAsked,
  probeView,
  removalCheck,
  setDefaultClass,
  skippedEntries,
  subDirProblem,
  SUGGESTED_SUB_DIR,
  volumesText,
  withProbe,
} from './nfs';
import { setIn } from './objects';
import { buildSpecPatch, writeQuery } from './patch';
import { ClusterConfigSpec, NFSClass } from './types';

const spec = (): ClusterConfigSpec => clusterConfigNfs().spec!;
const status = () => clusterConfigNfs().status!.features!.nfs!.classes!;
const fields = (e: NFSClass, others: NFSClass[] = [], original?: NFSClass) =>
  entryProblems(e, { others, original }).map(p => p.field);
const messages = (e: NFSClass, others: NFSClass[] = [], original?: NFSClass) =>
  entryProblems(e, { others, original }).map(p => p.message);

describe('the nfs capability and gate', () => {
  it('comes with k4all-operator v0.7.0 (k4all v2.7.2)', () => {
    expect(capabilitiesOf('v0.7.0').nfs).toBe(true);
    expect(capabilitiesOf('v0.7.0-rc.1').nfs).toBe(true);
    expect(capabilitiesOf('v0.6.1').nfs).toBe(false);
    expect(capabilitiesOf(null).nfs).toBe(false);
  });

  it('installs csi-driver-nfs with features.nfs.enabled, and the snapshot controller with NFS alone', () => {
    const rm = releaseManifestV272Nfs();
    const nfs = rm.spec!.components!['csi-driver-nfs'];
    const off = clusterConfigV270().spec!;
    const virtOff = setIn(off, ['features', 'virt', 'enabled'], false);
    expect(componentActivation('csi-driver-nfs', nfs, virtOff)).toEqual({
      active: false,
      feature: 'nfs',
      reason: 'NFS storage is off.',
    });
    const on = setIn(virtOff, ['features', 'nfs'], { enabled: true });
    expect(componentActivation('csi-driver-nfs', nfs, on)).toEqual({ active: true, feature: 'nfs' });
    const snap = rm.spec!.components!['snapshot-controller'];
    expect(componentActivation('snapshot-controller', snap, virtOff).active).toBe(false);
    expect(componentActivation('snapshot-controller', snap, on)).toEqual({
      active: true,
      anyOf: ['virt', 'rook', 'nfs', 'velero'],
    });
  });
});

describe('entryProblems (the CRD rules, before the dry run)', () => {
  const ok = nfsEntry('nas', '/srv/nfs/numeric');

  it('accepts a full entry and a minimal one', () => {
    expect(entryProblems(ok, { others: [] })).toEqual([]);
    expect(
      entryProblems({ name: 'nas', server: '192.0.2.10', share: '/export' }, { others: [] })
    ).toEqual([]);
  });

  it('refuses names that are not DNS labels, reserved or taken', () => {
    expect(fields({ ...ok, name: '' })).toEqual(['name']);
    expect(messages({ ...ok, name: 'NAS_1' })[0]).toMatch(/is not a DNS-1123 label/);
    expect(messages({ ...ok, name: '-nas' })[0]).toMatch(/is not a DNS-1123 label/);
    expect(messages({ ...ok, name: 'a'.repeat(64) })).toEqual(['At most 63 characters.']);
    for (const reserved of ['topolvm-provisioner', 'ceph-rbd', 'ceph-cephfs']) {
      expect(messages({ ...ok, name: reserved })).toEqual([
        "topolvm-provisioner, ceph-rbd and ceph-cephfs are k4all's other classes.",
      ]);
    }
    expect(messages(ok, [nfsEntry('nas', '/other')])).toEqual(['Another entry is named nas.']);
  });

  it('needs a server without spaces and a share from /', () => {
    expect(fields({ ...ok, server: '' })).toEqual(['server']);
    expect(messages({ ...ok, server: 'nas example' })).toEqual([
      'No spaces: one IP address or name the nodes resolve.',
    ]);
    expect(messages({ ...ok, share: 'srv/nfs' })).toEqual([
      'The export path on the server starts with /.',
    ]);
  });

  it('refuses a server or share change on an existing entry', () => {
    expect(messages({ ...ok, server: '192.0.2.11' }, [], ok)).toEqual([
      'server and share cannot change: add a new entry.',
    ]);
    expect(messages({ ...ok, share: '/srv/other' }, [], ok)).toEqual([
      'server and share cannot change: add a new entry.',
    ]);
  });

  it('refuses the mount options the CRD refuses, a comma included', () => {
    expect(mountOptionProblem('noatime')).toBeUndefined();
    expect(mountOptionProblem('nconnect=4')).toBeUndefined();
    expect(mountOptionProblem('noatime,nconnect=4')).toBe(
      '"noatime,nconnect=4": one mount option per line, no comma.'
    );
    expect(mountOptionProblem('nfsvers=4.2')).toMatch(/set by the NFS version/);
    expect(mountOptionProblem('vers=3')).toMatch(/set by the NFS version/);
    for (const sec of ['sec=krb5', 'sec=krb5i', 'sec=krb5p']) {
      expect(mountOptionProblem(sec)).toMatch(/Kerberos \(sec=krb5, krb5i, krb5p\) is not supported/);
    }
    expect(mountOptionProblem('sec=sys')).toBeUndefined();
    expect(mountOptionProblem('context=system_u:object_r:nfs_t:s0')).toMatch(
      /context= is not supported/
    );
    expect(mountOptionProblem('x'.repeat(257))).toMatch(/at most 256 characters/);
    expect(fields({ ...ok, mountOptions: ['noatime', 'hard,intr'] })).toEqual(['mountOptions']);
    expect(fields({ ...ok, mountOptions: Array(33).fill('noatime') })).toEqual(['mountOptions']);
  });

  it('checks the subDir variables: known ones only, one folder per volume', () => {
    expect(subDirProblem(undefined)).toBeUndefined();
    expect(subDirProblem('')).toBeUndefined();
    expect(subDirProblem(SUGGESTED_SUB_DIR)).toBeUndefined();
    expect(subDirProblem('${pv.metadata.name}')).toBeUndefined();
    expect(subDirProblem('${pvc.metadata.namespace}/${pvc.metadata.name}')).toBeUndefined();
    // the same variable twice: CEL replaces every occurrence
    expect(subDirProblem('${pv.metadata.name}/${pv.metadata.name}')).toBeUndefined();
    expect(subDirProblem('${pvc.metadata.uid}/${pv.metadata.name}')).toBe(
      'subDir knows only ${pvc.metadata.namespace}, ${pvc.metadata.name} and ${pv.metadata.name}.'
    );
    expect(subDirProblem('${pvc.metadata.name}')).toMatch(
      /^subDir must hold \$\{pv\.metadata\.name\}, or both/
    );
    expect(subDirProblem('shared')).toMatch(/one folder per volume/);
  });

  it('allows one default for VMs, and checks the enums and the mode', () => {
    const vm = { ...ok, defaultForVMs: true };
    expect(messages(vm, [nfsEntry('other', '/o', { defaultForVMs: true })])).toEqual([
      'At most one class can be the default for VMs: other is already.',
    ]);
    expect(messages(vm, [nfsEntry('other', '/o')])).toEqual([]);
    expect(fields({ ...ok, mountPermissions: '0778' })).toEqual(['mountPermissions']);
    expect(fields({ ...ok, mountPermissions: '02775' })).toEqual(['mountPermissions']);
    expect(fields({ ...ok, mountPermissions: '2775' })).toEqual([]);
    expect(fields({ ...ok, nfsVersion: '3' })).toEqual(['nfsVersion']);
    expect(fields({ ...ok, reclaimPolicy: 'Recycle' })).toEqual(['reclaimPolicy']);
    expect(fields({ ...ok, onDelete: 'keep' })).toEqual(['onDelete']);
    expect(fields({ ...ok, cloneStrategy: 'snapshot' })).toEqual(['cloneStrategy']);
  });
});

describe('the form', () => {
  it('starts a new entry with the defaults shown, and writes them', () => {
    const form = { ...newForm(), name: 'nas', server: 'nas.example.lan', share: '/srv/nfs' };
    expect(form).toMatchObject({
      nfsVersion: '4.1',
      subDir: SUGGESTED_SUB_DIR,
      reclaimPolicy: 'Delete',
      onDelete: 'delete',
      mountPermissions: '0',
      defaultForVMs: false,
      cloneStrategy: '',
    });
    expect(entryFromForm(form)).toEqual({
      name: 'nas',
      server: 'nas.example.lan',
      share: '/srv/nfs',
      nfsVersion: '4.1',
      subDir: SUGGESTED_SUB_DIR,
      reclaimPolicy: 'Delete',
      onDelete: 'delete',
      mountPermissions: '0',
    });
    expect(
      entryFromForm({
        ...form,
        subDir: '',
        mountOptions: ' noatime \n\n nconnect=4',
        defaultForVMs: true,
        cloneStrategy: 'copy',
      })
    ).toMatchObject({
      mountOptions: ['noatime', 'nconnect=4'],
      defaultForVMs: true,
      cloneStrategy: 'copy',
    });
    expect(entryFromForm({ ...form, subDir: '' }).subDir).toBeUndefined();
    expect(parseMountOptions('a\n  \n b ')).toEqual(['a', 'b']);
  });

  it('edits only what changed: absent fields of a kubectl entry stay absent', () => {
    const minimal: NFSClass = { name: 'nas', server: '192.0.2.10', share: '/export' };
    const form = formOf(minimal);
    expect(form).toMatchObject({ nfsVersion: '4.1', subDir: '', reclaimPolicy: 'Delete' });
    expect(entryFromForm(form, minimal)).toEqual(minimal);
    expect(entryFromForm({ ...form, onDelete: 'archive' }, minimal)).toEqual({
      ...minimal,
      onDelete: 'archive',
    });
    const full = nfsEntry('nas', '/srv/nfs', { mountOptions: ['noatime'], defaultForVMs: true });
    const edited = entryFromForm(
      { ...formOf(full), subDir: '', mountOptions: '', defaultForVMs: false },
      full
    );
    expect(edited.subDir).toBeUndefined();
    expect(edited.mountOptions).toBeUndefined();
    expect(edited.defaultForVMs).toBeUndefined();
    expect(edited.nfsVersion).toBe('4.1');
  });
});

describe('probeView (the probe results in words)', () => {
  const byName = (name: string) => status().find(s => s.name === name)!.probe;

  it('says numeric owners plainly, without a warning', () => {
    const v = probeView(byName('nas'));
    expect(v).toMatchObject({ state: 'numeric', tone: 'success', label: 'Numeric owners' });
    expect(v.lines).toEqual([{ severity: 'success', text: 'Owners are numeric.' }]);
    expect(v.detail).toBeUndefined();
    expect(v.at).toBe('2026-11-24T02:20:00Z');
  });

  it('says what user names do, with the docs', () => {
    const v = probeView(byName('nas-names'));
    expect(v).toMatchObject({ state: 'names', tone: 'warning' });
    expect(v.lines).toEqual([{ severity: 'warning', text: PROBE_TEXT.names, docs: true }]);
    expect(PROBE_TEXT.names).toBe(
      'The server sends user names instead of numeric owners: files read as nobody and chown ' +
        "fails. Set the server's NFSv4 ownership to numeric IDs (knfsd does this by default)."
    );
    expect(v.detail).toMatch(/^chown to 4242:4243: Invalid argument/);
  });

  it('says what root squash does', () => {
    const v = probeView(byName('nas-squash'));
    expect(v).toMatchObject({ state: 'squashed', tone: 'warning', label: 'Root squashed' });
    expect(v.lines[0].text).toBe(
      'Root is squashed: apps running as root cannot change owners, and files they create belong ' +
        "to nobody. Turn root squash off for the cluster's nodes on the server."
    );
  });

  it('warns about SELinux labels, on top of the owners', () => {
    const v = probeView(byName('nas-labeled'));
    expect(v).toMatchObject({ state: 'numeric', tone: 'warning' });
    expect(v.label).toBe('Numeric owners, SELinux labels');
    expect(v.lines.map(l => l.text)).toEqual([
      'Owners are numeric.',
      'The server exports SELinux labels: volumes shared by several pods break: each new pod ' +
        'relabels the volume and the others lose access. Use NFS 4.1.',
    ]);
    // the "; " the operator puts before its note is gone
    expect(v.detail).toMatch(/^the server exports SELinux labels \(system_u/);
  });

  it('says an unreachable server is not tried again', () => {
    const v = probeView({
      reachable: false,
      at: '2026-11-24T02:20:00Z',
      message: 'cannot reach nas.example.lan:2049 from the operator: i/o timeout',
    });
    expect(v).toMatchObject({ state: 'unreachable', tone: 'error', label: 'Unreachable' });
    expect(v.lines.map(l => l.text)).toEqual([
      'The server does not answer on port 2049 (NFS). Check the address, the firewall, and that NFSv4 is on.',
      'k4all does not try again until the entry changes: fix the server, then Probe now.',
    ]);
    expect(v.detail).toMatch(/i\/o timeout/);
  });

  it('gives a broken check with the probe message', () => {
    const v = probeView({
      reachable: true,
      owners: 'broken',
      message: 'the volume was not provisioned within 2m30s: ProvisioningFailed: mount failed',
    });
    expect(v).toMatchObject({ state: 'broken', tone: 'error', label: 'Check failed' });
    expect(v.lines[0].text).toBe(
      'The check failed: the volume was not provisioned within 2m30s: ProvisioningFailed: mount failed'
    );
  });

  it('says what a running probe waits for, and that one was asked', () => {
    const running = probeView({
      reachable: true,
      at: '2026-11-24T02:30:00Z',
      message: 'probe running: waiting for the probe pod on the second node',
    });
    expect(running).toMatchObject({ state: 'running', busy: true, label: 'Probing' });
    expect(running.lines[0].text).toBe('Waiting for the probe pod on the second node.');
    expect(probeView(status()[0].probe, true)).toMatchObject({ state: 'asked', busy: true });
    expect(probeView(undefined)).toMatchObject({ state: 'none', label: 'Not probed yet' });
  });
});

describe('the nfs-probe annotation', () => {
  it('reads and adds names, each once', () => {
    const cc = clusterConfigNfs();
    expect(probeAsked(cc)).toEqual([]);
    cc.metadata.annotations = { 'k4all.magesgate.com/nfs-probe': 'nas, nas-names,' };
    expect(probeAsked(cc)).toEqual(['nas', 'nas-names']);
    expect(withProbe(undefined, 'nas')).toBe('nas');
    expect(withProbe('nas', 'nas-names')).toBe('nas,nas-names');
    expect(withProbe('nas,nas-names', 'nas')).toBe('nas,nas-names');
  });
});

describe("the operator's messages", () => {
  it('finds the entries the hook skips', () => {
    const message =
      'installed but hook failed: StorageClass nas exists and k4all did not make it: entry nas ' +
      'is skipped (delete that StorageClass, or give the entry another name); Secret ' +
      'csi-nfs/lab-mount-options exists and k4all did not make it: entry lab is skipped (delete ' +
      'that Secret, or give the entry another name)';
    expect(skippedEntries({ state: 'Installed', message })).toEqual({
      nas:
        'StorageClass nas exists and k4all did not make it: entry nas is skipped (delete that ' +
        'StorageClass, or give the entry another name).',
      lab:
        'Secret csi-nfs/lab-mount-options exists and k4all did not make it: entry lab is skipped ' +
        '(delete that Secret, or give the entry another name).',
    });
    expect(skippedEntries({ message: 'uninstall refused: x' })).toEqual({});
    expect(skippedEntries(undefined)).toEqual({});
  });

  it("reads topolvm's wait for the default class", () => {
    const rm = releaseManifestV272Nfs();
    expect(defaultClassWait(rm)).toBeUndefined();
    rm.status!.components!.topolvm = {
      state: 'Installed',
      message:
        'waiting: the default StorageClass stays as it is until StorageClass ceph-rbd exists (spec.storage.defaultClass)',
    };
    expect(defaultClassWait(rm)).toBe(
      'the default StorageClass stays as it is until StorageClass ceph-rbd exists (spec.storage.defaultClass)'
    );
  });

  it("shows csi-driver-nfs's refused uninstall as written", () => {
    const text =
      'csi-driver-nfs: 2 PersistentVolumes of nfs.csi.k8s.io exist (apps/data, apps/logs): ' +
      'without the driver their pods cannot mount and their deletes never finish; delete them first';
    expect(componentNotice({ message: `uninstall refused: ${text}` })).toEqual({
      kind: 'refused',
      text,
    });
  });
});

describe('the default class', () => {
  it('offers TopoLVM, the NFS entries and ceph-rbd with Rook', () => {
    expect(defaultClassOptions(spec()).map(o => o.value)).toEqual([
      '',
      'nas',
      'nas-names',
      'nas-squash',
      'nas-labeled',
    ]);
    expect(defaultClassOptions(spec())[0].label).toBe("TopoLVM (k4all's default)");
    expect(defaultClassOptions(spec())[1].label).toBe('nas (NFS, nas.example.lan:/srv/nfs/numeric)');
    const rook = setIn(spec(), ['features', 'rook'], { enabled: true });
    expect(defaultClassOptions(rook).map(o => o.value)).toContain('ceph-rbd');
    // the current value is shown even when it is none of them
    const odd = setIn(spec(), ['storage', 'defaultClass'], 'gone');
    expect(defaultClassOptions(odd).slice(-1)[0]).toEqual({
      value: 'gone',
      label: 'gone (not a class of the list)',
    });
  });

  it('writes and clears spec.storage.defaultClass', () => {
    const base = spec();
    const picked = setDefaultClass(base, base, 'nas');
    expect(picked.storage).toEqual({ defaultClass: 'nas' });
    expect(pickerValue(picked)).toBe('nas');
    const cleared = setDefaultClass(picked, base, '');
    expect(cleared.storage).toBeUndefined();
    expect(pickerValue(cleared)).toBe('');
    // a saved explicit topolvm-provisioner stays as written
    const explicit = setIn(base, ['storage', 'defaultClass'], 'topolvm-provisioner');
    expect(pickerValue(explicit)).toBe('');
    expect(setDefaultClass(picked, explicit, '').storage).toEqual({
      defaultClass: 'topolvm-provisioner',
    });
  });

  it('lists the live defaults newest first, and what is not k4all', () => {
    const classes = [
      ...nfsStorageClasses(),
      storageClass('local-path', {
        provisioner: 'rancher.io/local-path',
        isDefault: true,
        created: '2026-11-25T00:00:00Z',
      }),
    ];
    expect(liveDefaults(classes).map(c => c.metadata.name)).toEqual([
      'local-path',
      'topolvm-provisioner',
    ]);
    expect(liveDefaults(classes).filter(c => !isK4allClass(c)).map(c => c.metadata.name)).toEqual(
      ['local-path']
    );
    expect(foreignNfsClasses(classes).map(c => c.metadata.name)).toEqual(['console-nfs']);
  });
});

describe('nfsIssues', () => {
  it('passes the fixture', () => {
    expect(nfsIssues(spec(), spec())).toEqual([]);
  });

  it('refuses to remove the default class, and an unknown default', () => {
    const base = setIn(spec(), ['storage', 'defaultClass'], 'nas-names');
    const removed = setIn(
      base,
      ['features', 'nfs', 'classes'],
      spec().features!.nfs!.classes!.filter(c => c.name !== 'nas-names')
    );
    expect(nfsIssues(removed, base)).toEqual([
      {
        field: 'storageDefaultClass',
        severity: 'error',
        message: 'nas-names is the default StorageClass: pick another default first, then remove it.',
      },
    ]);
    expect(nfsIssues(setIn(spec(), ['storage', 'defaultClass'], 'gone'), spec())[0].message).toMatch(
      /gone is none of them/
    );
  });

  it('warns when the default cannot exist yet', () => {
    const rbd = setIn(spec(), ['storage', 'defaultClass'], 'ceph-rbd');
    expect(nfsIssues(rbd, spec())[0]).toMatchObject({ severity: 'warning' });
    const off = setIn(
      setIn(spec(), ['storage', 'defaultClass'], 'nas'),
      ['features', 'nfs', 'enabled'],
      false
    );
    expect(nfsIssues(off, spec())[0].message).toMatch(/NFS storage is off/);
  });

  it('says once that two entries are the default for VMs', () => {
    const two = setIn(spec(), ['features', 'nfs', 'classes', 1, 'defaultForVMs'], true);
    expect(nfsIssues(two, spec()).map(i => i.message)).toEqual([
      'At most one class can be the default for VMs.',
    ]);
  });

  it('names the entry with a refused option', () => {
    const bad = setIn(spec(), ['features', 'nfs', 'classes', 0, 'mountOptions'], ['a,b']);
    expect(nfsIssues(bad, spec())).toEqual([
      {
        field: 'nfsClasses',
        severity: 'error',
        message: 'nas: "a,b": one mount option per line, no comma.',
      },
    ]);
  });
});

describe('the rows and the removal', () => {
  it('lists the entries, the ones the draft removes and the leftovers', () => {
    const base = spec();
    const draft = setIn(base, ['features', 'nfs', 'classes'], [
      ...base.features!.nfs!.classes!.filter(c => c.name !== 'nas-names'),
      nfsEntry('new-nas', '/srv/new'),
    ]);
    const rows = nfsRows(draft, base, status());
    expect(rows.map(r => [r.name, r.kind, r.isNew])).toEqual([
      ['nas', 'entry', false],
      ['nas-squash', 'entry', false],
      ['nas-labeled', 'entry', false],
      ['new-nas', 'entry', true],
      ['nas-names', 'removing', false],
      ['old-nas', 'leftover', false],
    ]);
    expect(volumesText(status()[0])).toBe('12 volumes');
    expect(volumesText(status()[2])).toBe('3 volumes, 1 with older mount options');
    expect(volumesText(undefined)).toBe('0 volumes');
  });

  it('blocks removing the default class, and confirms one with volumes', () => {
    const nas = spec().features!.nfs!.classes![0];
    const asDefault = setIn(spec(), ['storage', 'defaultClass'], 'nas');
    expect(removalCheck(nas, status()[0], asDefault)).toEqual({
      blocked: 'nas is the default StorageClass: pick another default first.',
    });
    const check = removalCheck(nas, status()[0], spec());
    expect(check.confirm).toMatch(/^12 volumes use nas\. They keep working/);
    expect(check.confirm).toMatch(/New volumes can no longer use nas/);
    expect(check.confirm).toMatch(/csi-nfs\/nas-mount-options/);
    expect(removalCheck(spec().features!.nfs!.classes![1], status()[1], spec())).toEqual({});
  });
});

describe('the review', () => {
  it('describes an entry added, changed and removed', () => {
    const base = spec();
    const classes = base.features!.nfs!.classes!;
    const draft = setIn(base, ['features', 'nfs', 'classes'], [
      { ...classes[0], subDir: '${pv.metadata.name}' },
      { ...classes[1], mountOptions: ['noatime'] },
      { ...classes[2], defaultForVMs: true },
      nfsEntry('nas-new', '/srv/new'),
    ]);
    const items = nfsClassChanges(base, draft, status());
    expect(items.map(i => [i.label, i.severity])).toEqual([
      ['NFS server nas', 'warning'],
      ['NFS server nas-names', 'info'],
      ['NFS server nas-squash', 'info'],
      ['NFS server nas-new', 'info'],
      ['NFS server nas-labeled', 'warning'],
    ]);
    expect(items[0].consequence).toMatch(/recreates the StorageClass nas/);
    expect(items[0].consequence).toMatch(/The probe runs again\./);
    expect(items[1].consequence).toMatch(/^New volumes get the new mount options/);
    expect(items[1]).toMatchObject({ from: 'mount options none', to: 'mount options noatime' });
    expect(items[2].consequence).toBe(
      'nas-squash becomes the default class of VM disks (storageclass.kubevirt.io/is-default-virt-class).'
    );
    expect(items[3]).toMatchObject({ from: 'none', to: 'nas.example.lan:/srv/new' });
    expect(items[3].consequence).toMatch(/creates the StorageClass nas-new/);
    expect(items[4]).toMatchObject({ to: 'removed' });
  });

  it('says nothing for a field written as its default', () => {
    const minimal = setIn(spec(), ['features', 'nfs', 'classes'], [
      { name: 'nas', server: 'nas.example.lan', share: '/x' },
    ]);
    const explicit = setIn(minimal, ['features', 'nfs', 'classes', 0, 'nfsVersion'], '4.1');
    expect(nfsClassChanges(minimal, explicit)).toEqual([]);
  });

  it('turns NFS on and off, and changes the default class, in the change list', () => {
    const rm = releaseManifestV272Nfs();
    const off = setIn(clusterConfigV270().spec!, ['features', 'virt', 'enabled'], false);
    const on = setIn(off, ['features', 'nfs'], { enabled: true });
    const install = describeChanges(off, on, rm.spec!.components!, capabilitiesOf('v0.7.0'));
    expect(install[0]).toMatchObject({ label: 'NFS storage', from: 'off', to: 'on' });
    expect(install[0].consequence).toBe(
      'Installs csi-driver-nfs, snapshot-controller. This takes a few minutes.'
    );
    const remove = describeChanges(on, off, rm.spec!.components!, capabilitiesOf('v0.7.0'));
    expect(remove[0].severity).toBe('danger');
    expect(remove[0].consequence).toMatch(/keeps csi-driver-nfs installed while PersistentVolumes/);
    const picked = setIn(on, ['storage', 'defaultClass'], 'nas');
    const item = describeChanges(on, picked, rm.spec!.components!)[0];
    expect(item).toMatchObject({
      label: 'Default storage class',
      from: "TopoLVM (k4all's default)",
      to: 'nas',
      severity: 'warning',
    });
    expect(item.consequence).toMatch(/annotates it as the default first/);
  });

  it('counts the volumes of a removed entry, from the status', () => {
    const base = spec();
    const draft = setIn(
      base,
      ['features', 'nfs', 'classes'],
      base.features!.nfs!.classes!.slice(1)
    );
    const items = describeChanges(base, draft, {}, undefined, { nfsStatuses: status() });
    expect(items).toHaveLength(1);
    expect(items[0].consequence).toMatch(/Its 12 volumes keep working/);
  });

  it('has the dialog notes of the ticket', () => {
    expect(NOTES.recreate).toBe(
      'Changing this recreates the StorageClass; existing volumes keep their settings.'
    );
    expect(NOTES.newVolumes).toBe('New volumes only; existing volumes keep their options.');
    expect(NOTES.serverShare).toBe('To use another server or export, add a new entry.');
  });
});

describe('the write', () => {
  it('is a JSON Patch with the generation precondition, sent as k4all-headlamp', () => {
    const cc = clusterConfigNfs();
    const draft = setIn(cc.spec!, ['features', 'nfs', 'classes'], [
      ...cc.spec!.features!.nfs!.classes!,
      nfsEntry('nas-new', '/srv/new'),
    ]);
    const ops = buildSpecPatch(cc, setIn(draft, ['storage', 'defaultClass'], 'nas'));
    expect(ops[0]).toEqual({ op: 'test', path: '/metadata/generation', value: 7 });
    expect(ops.slice(1).map(o => o.path)).toEqual(['/spec/features/nfs/classes', '/spec/storage']);
    const q = new URLSearchParams(writeQuery({ dryRun: true }));
    expect(q.get('fieldManager')).toBe('k4all-headlamp');
    expect(q.get('fieldValidation')).toBe('Strict');
    expect(q.get('dryRun')).toBe('All');
  });
});
