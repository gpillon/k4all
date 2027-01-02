import { describe, expect, it } from 'vitest';
import {
  afterwards,
  answersFor,
  beginsUntil,
  cardChoices,
  changeOf,
  ControlPlaneFacts,
  countWords,
  diskChoices,
  etcdAway,
  EtcdPod,
  MACHINE_TTL,
  MACHINE_TTLS,
  MachineAnswers,
  machineErrors,
  machineHere,
  machineOf,
  machineTtl,
  machineWords,
  networkStart,
  newAnswers,
  whyNoControlPlane,
  whyNotHere,
} from './machineJoin';
import { newMachineRequest, NodeJoinRequestObject, phaseView } from './nodeJoin';
import { NodeLike } from './types';
import { HostDisk, HostNic, HostObject } from './waitingHosts';

const KEY = 'ssh-ed25519 AAAAC3Nza admin@example';
const SSD: HostDisk = {
  name: 'sda',
  size: '500107862016',
  serial: 'S-1',
  byID: '/dev/disk/by-id/ata-SSD_S-1',
  aliases: ['/dev/disk/by-id/wwn-0x5001', '/dev/disk/by-path/pci-0000:00:1f.2-ata-1'],
};
const HDD: HostDisk = { ...SSD, name: 'sdb', serial: 'H-1', byID: '/dev/disk/by-id/ata-HDD_H-1' };
HDD.aliases = ['/dev/disk/by-path/pci-0000:00:1f.2-ata-2'];
const ENO1: HostNic = { name: 'eno1', mac: 'a4:bb:6d:00:11:22', uplink: true };
const ENO2: HostNic = { name: 'eno2', mac: 'a4:bb:6d:00:11:23' };

function host(
  disks: HostDisk[] = [SSD],
  status: Partial<HostObject['status']> = {},
  nics = [ENO1, ENO2]
): HostObject {
  return {
    metadata: { name: 'host-1', uid: 'u1' },
    status: {
      phase: 'Discovered',
      start: 'start-1',
      startedFrom: 'Media',
      inventory: { disks, nics },
      ...status,
    },
  };
}
const answers = (h: HostObject, more: Partial<MachineAnswers> = {}): MachineAnswers => ({
  ...newAnswers(h),
  sshKeys: KEY,
  ...more,
});
const FIXED = {
  fixed: true,
  address: '192.0.2.20/24',
  gateway: '192.0.2.1',
  dns: '192.0.2.1, 192.0.2.2',
};

/** config/crd/bases/k4all.magesgate.com_nodejoinrequests.yaml of k4all-operator (#285), spec.machine. */
interface Schema {
  type?: 'string' | 'boolean' | 'object' | 'array';
  pattern?: RegExp;
  minLength?: number;
  maxLength?: number;
  maxItems?: number;
  required?: string[];
  properties?: Record<string, Schema>;
  items?: Schema;
}
const str = (maxLength: number, pattern?: RegExp, minLength = 0): Schema => ({
  type: 'string',
  maxLength,
  pattern,
  minLength,
});
const CRD: Schema = {
  type: 'object',
  required: ['disk', 'host', 'start', 'user'],
  properties: {
    allowNetworkStart: { type: 'boolean' },
    disk: {
      type: 'object',
      required: ['path', 'size'],
      properties: {
        path: str(255, /^\/dev\/disk\/by-(id|path)\/[A-Za-z0-9][A-Za-z0-9+=@_.:-]*$/),
        serial: str(128),
        size: {
          type: 'string',
          pattern:
            /^(\+|-)?(([0-9]+(\.[0-9]*)?)|(\.[0-9]+))(([KMGTPE]i)|[numkMGTPE]|([eE](\+|-)?(([0-9]+(\.[0-9]*)?)|(\.[0-9]+))))?$/,
        },
      },
    },
    host: str(253, /^[a-z0-9]([a-z0-9.-]*[a-z0-9])?$/, 1),
    name: str(63, /^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)*$/),
    network: {
      type: 'object',
      properties: {
        address: str(18),
        dns: { type: 'array', maxItems: 3, items: str(15) },
        gateway: str(15),
        interface: str(
          17,
          /^([A-Za-z0-9][A-Za-z0-9_.-]{0,14}|[0-9A-Fa-f]{2}(:[0-9A-Fa-f]{2}){5})$/
        ),
      },
    },
    start: str(64, undefined, 1),
    user: {
      type: 'object',
      properties: {
        passwordHash: str(256, /^\$(y|6|5|2[aby])\$[A-Za-z0-9./$=,]{20,200}$/),
        sshKeys: {
          type: 'array',
          maxItems: 10,
          items: str(
            2048,
            /^(ssh|ecdsa|sk-ssh|sk-ecdsa)-[A-Za-z0-9@.-]+ [A-Za-z0-9+/]+={0,3}( [A-Za-z0-9@._+:/ -]*)?$/
          ),
        },
      },
    },
  },
};

/** What the API server refuses, by path; a field that the CRD does not have too. */
function refused(value: unknown, s: Schema, path = 'machine'): string[] {
  if (s.type === 'object') {
    const o = value as Record<string, unknown>;
    return [
      ...(s.required ?? []).filter(k => o[k] === undefined).map(k => `${path}.${k}: required`),
      ...Object.keys(o).flatMap(k =>
        s.properties![k]
          ? refused(o[k], s.properties![k], `${path}.${k}`)
          : [`${path}.${k}: unknown`]
      ),
    ];
  }
  if (s.type === 'array') {
    const a = value as unknown[];
    return [
      ...(a.length > s.maxItems! ? [`${path}: too many`] : []),
      ...a.flatMap((v, i) => refused(v, s.items!, `${path}[${i}]`)),
    ];
  }
  const text = value as string;
  return typeof value !== s.type ||
    (s.type === 'string' &&
      (text.length > (s.maxLength ?? Infinity) ||
        text.length < (s.minLength ?? 0) ||
        (s.pattern && !s.pattern.test(text))))
    ? [`${path}: ${value}`]
    : [];
}

describe('the request', () => {
  const vm = host([{ name: 'vda', size: '34359738368', aliases: ['/dev/disk/by-path/pci-0'] }]);
  it.each<[string, HostObject, Partial<MachineAnswers>]>([
    ['the least', host(), {}],
    ['a name and a fixed address', host(), { name: ' worker-7.example.org ', ...FIXED }],
    ['a disk of a virtual machine, without a serial number', vm, {}],
    ['the size as a number', host([{ ...SSD, size: 500107862016 }]), {}],
    ['a start over the network', host([SSD], { startedFrom: 'Network' }), { trusted: true }],
    [
      'a card without a MAC address that fits',
      host([SSD], {}, [{ name: 'ib0', mac: '80:00:02:08:fe:80:00:00' }]),
      FIXED,
    ],
    ['a comment that the operator refuses', host(), { sshKeys: `${KEY} (laptop)\n${KEY}` }],
  ])('has only what the operator takes: %s', (_, h, more) => {
    const a = answers(h, more);
    expect(machineErrors(h, a)).toEqual({});
    expect(refused(machineOf(h, a), CRD)).toEqual([]);
  });

  it('copies the machine, its start and the disk as Cloister has them', () => {
    const h = host([SSD, HDD]);
    const a = answers(h, { disk: HDD.byID, name: 'worker-7', ...FIXED });
    expect(newMachineRequest('worker', MACHINE_TTL, machineOf(h, a))).toEqual({
      apiVersion: 'k4all.magesgate.com/v1alpha1',
      kind: 'NodeJoinRequest',
      metadata: { generateName: 'join-worker-' },
      spec: {
        role: 'worker',
        ttl: '3h',
        form: 'machine',
        machine: {
          host: 'host-1',
          start: 'start-1',
          disk: { path: '/dev/disk/by-id/ata-HDD_H-1', serial: 'H-1', size: '500107862016' },
          name: 'worker-7',
          network: {
            interface: 'a4:bb:6d:00:11:22',
            address: '192.0.2.20/24',
            gateway: '192.0.2.1',
            dns: ['192.0.2.1', '192.0.2.2'],
          },
          user: { sshKeys: [KEY] },
        },
      },
    });
  });

  it('says that the network is trusted only for a machine that started over it', () => {
    expect(machineOf(host(), answers(host(), { trusted: true }))).not.toHaveProperty(
      'allowNetworkStart'
    );
  });

  it('is open for at least the 2 hours that the operator asks for, and at most a day', () => {
    const hours = MACHINE_TTLS.map(t => Number(/^(\d+)h$/.exec(t.value)![1]));
    expect(Math.min(...hours)).toBe(2);
    expect(Math.max(...hours)).toBe(24);
  });
});

describe('the disk', () => {
  const paths = (...disks: HostDisk[]) => diskChoices(host(disks)).map(c => c.path);

  it('is chosen in advance only when the machine has one', () => {
    expect(answersFor(host([SSD])).disk).toBe(SSD.byID);
    expect(answersFor(host([SSD, HDD])).disk).toBe('');
    expect(Object.keys(machineErrors(host([SSD, HDD]), answers(host([SSD, HDD]))))).toEqual([
      'disk',
    ]);
    // one of two has no name: it is not the only disk
    expect(answersFor(host([SSD, { name: 'sdb', size: '1' }])).disk).toBe('');
  });

  it('has the name under by-id, and the one of its place when there is no other', () => {
    expect(paths(SSD)).toEqual(['/dev/disk/by-id/ata-SSD_S-1']);
    expect(paths({ ...SSD, byID: undefined })).toEqual(['/dev/disk/by-id/wwn-0x5001']);
    expect(paths({ ...HDD, byID: undefined })).toEqual([HDD.aliases![0]]);
  });

  it('that looks like another one goes by its place alone', () => {
    const twin = { ...HDD, serial: SSD.serial, size: 500107862016 };
    expect(paths(SSD, twin)).toEqual([SSD.aliases![1], HDD.aliases![0]]);
    expect(paths(SSD, { ...twin, aliases: [] })).toEqual([SSD.aliases![1], null]);
    // two disks of a virtual machine, without serial numbers
    const vda = { name: 'vda', size: '1Gi', aliases: ['/dev/disk/by-path/pci-1'] };
    const vdb = { name: 'vdb', size: '1024Mi', aliases: ['/dev/disk/by-path/pci-2'] };
    expect(diskChoices(host([vda, vdb])).map(c => c.twin)).toEqual([true, true]);
  });

  it('never has a name that another disk has too, or that the operator refuses', () => {
    expect(paths(SSD, { ...HDD, byID: SSD.byID })).toEqual([
      '/dev/disk/by-id/wwn-0x5001',
      HDD.aliases![0],
    ]);
    const named = (byID: string) => paths({ name: 'sda', size: '1', byID })[0];
    for (const bad of [
      '/dev/sda',
      '/dev/disk/by-id/a,b',
      '/dev/disk/by-id/a#b',
      '/dev/disk/by-id/a..b',
      `/dev/disk/by-id/${'a'.repeat(240)}`,
    ]) {
      expect(named(bad)).toBeNull();
    }
  });
});

describe('the answers', () => {
  it('need a card for a fixed address: the one that reached Cloister, or the only one', () => {
    expect(answersFor(host()).card).toBe(ENO1.mac);
    expect(answersFor(host([SSD], {}, [ENO2])).card).toBe(ENO2.mac);
    const h = host([SSD], {}, [{ ...ENO1, uplink: false }, ENO2]);
    expect(answersFor(h).card).toBe('');
    expect(Object.keys(machineErrors(h, answers(h, FIXED)))).toEqual(['card']);
    expect(machineErrors(h, answers(h))).toEqual({});
  });

  it('name cards with the same MAC address by their names', () => {
    const cards = cardChoices(host([SSD], {}, [ENO1, { ...ENO2, mac: 'A4:BB:6D:00:11:22' }]));
    expect(cards.map(c => c.value)).toEqual(['eno1', 'eno2']);
  });

  it('are checked with the rules of the file, in the order of the form', () => {
    const h = host([SSD, HDD], { startedFrom: 'Baseboard' });
    const a = answers(h, { ...FIXED, name: 'Worker', gateway: '10.0.0.1', card: '', sshKeys: '' });
    expect(Object.keys(machineErrors(h, a))).toEqual([
      'trusted',
      'disk',
      'name',
      'card',
      'gateway',
      'sshKeys',
    ]);
  });
});

describe('the machine', () => {
  it('did not start from a boot media in somebody’s hands, also in a way of a newer Cloister', () => {
    expect(networkStart(host())).toBeNull();
    expect(networkStart(host([SSD], { startedFrom: 'Network' }))).toBe('over the network');
    expect(networkStart(host([SSD], { startedFrom: 'Baseboard' }))).toContain('baseboard');
    expect(networkStart(host([SSD], { startedFrom: 'Moon' }))).toContain('Moon');
  });

  it('cannot be asked for without its start, how it started, or a disk', () => {
    expect(whyNotHere(host())).toBeNull();
    expect(whyNotHere(host([SSD], { start: undefined }))).toContain('how this machine started');
    expect(whyNotHere(host([SSD], { startedFrom: '' }))).toContain('how this machine started');
    expect(whyNotHere(host([]))).toContain('no disk');
  });

  it('is another case after a new start, or when it does not wait any more', () => {
    expect(changeOf(host(), host([HDD]))).toBeNull();
    expect(changeOf(host(), host([SSD], { start: 'start-2' }))).toBe('again');
    expect(changeOf(host(), null)).toBe('gone');
    expect(changeOf(host(), host([SSD], { phase: 'Offline' }))).toBe('gone');
    expect(changeOf(host(), host([SSD], { k4all: { step: 'Accepted' } }))).toBe('gone');
    expect(changeOf(host(), { ...host(), spec: { approved: true } })).toBe('gone');
    expect(changeOf(host(), { ...host(), metadata: { name: 'host-1', uid: 'u2' } })).toBe('gone');
  });

  it('comes here with an operator that can, and nodes whose release can be installed', () => {
    expect(machineHere(false, ['v2.8.6'])).toBe('no');
    expect(machineHere(true, ['v2.8.5', 'v2.8.6'])).toBe('later');
    expect(machineHere(true, [])).toBe('later');
    expect(machineHere(true, ['v2.8.6', 'v2.9.0'])).toBe('yes');
  });
});

describe('the machine of a request', () => {
  const request = (
    phase: string,
    machine?: NonNullable<NodeJoinRequestObject['status']>['machine'],
    more: NodeJoinRequestObject['status'] = {}
  ): NodeJoinRequestObject => ({
    metadata: { name: 'r' },
    spec: { role: 'worker', form: 'machine', machine: machineOf(host(), answers(host())) },
    status: { phase, machine, expiresAt: '2026-12-30T13:00:00Z', ...more },
  });
  const AT = '2026-12-30T11:00:00Z';

  it('can begin until the time that the operator says, and no time is made up', () => {
    const beginBefore = '2026-12-30T11:17:00Z';
    expect(beginsUntil(request('Ready', { beginBefore }))).toBe(beginBefore);
    expect(beginsUntil(request('Ready', { beginBefore, fetchedAt: AT }))).toBeUndefined();
    expect(beginsUntil(request('Failed', { beginBefore }))).toBeUndefined();
    expect(beginsUntil(request('Ready', {}))).toBeUndefined();
    expect(beginsUntil(request('Ready'))).toBeUndefined();
  });

  it('is told by its model and serial number, as far as they are known', () => {
    const dell = { manufacturer: 'Dell Inc.', product: 'OptiPlex 7060' };
    expect(machineWords(request('Joined', { ...dell, serialNumber: 'S1' }))).toBe(
      'Dell Inc. OptiPlex 7060, serial number S1'
    );
    expect(machineWords(request('Joined', dell))).toBe('Dell Inc. OptiPlex 7060');
    expect(machineWords(request('Joined', { serialNumber: 'S1' }))).toBe('serial number S1');
    expect(machineWords(request('Failed'))).toBe('');
  });

  it('is shown in the phase that Cloister has', () => {
    const label = (phase?: string) => phaseView(request('Ready', { phase })).label;
    expect([undefined, 'Refused', 'Accepted', 'Installing', 'Installed'].map(label)).toEqual([
      'Waits for Cloister',
      'Refused for now',
      'Accepted',
      'Installing',
      'Installed, not joined yet',
    ]);
  });

  it('has a next step after a failure, by how far it was', () => {
    expect(afterwards(request('Failed'))).toContain('Nothing on the machine was erased');
    expect(afterwards(request('Expired', { phase: 'Refused' }))).toContain('Nothing');
    expect(afterwards(request('Failed', { fetchedAt: AT }))).toContain('partly written');
    // the installer stopped before it wrote, and the message above says so
    const stopped = 'The installation failed: no answer from ghcr.io. Nothing was erased.';
    expect(afterwards(request('Failed', { fetchedAt: AT }, { message: stopped }))).toMatch(
      /^Start the machine from its boot media again/
    );
    expect(afterwards(request('Expired', { fetchedAt: AT, installedAt: AT }))).toContain(
      'kubectl -n cloister-system delete host host-1'
    );
    // somebody else had the join data: the operator's message stands alone
    expect(afterwards(request('Failed', {}, { nodeName: 'x' }))).toBeNull();
    expect(afterwards(request('Joined', { fetchedAt: AT }))).toBeNull();
  });
});

describe('a control plane from a machine that waits', () => {
  const node = (name: string, control = true): NodeLike => ({
    metadata: { name, labels: control ? { 'node-role.kubernetes.io/control-plane': '' } : {} },
  });
  const member = (nodeName: string, ready = true): EtcdPod => ({
    spec: { nodeName },
    status: { conditions: [{ type: 'Ready', status: ready ? 'True' : 'False' }] },
  });
  const request = (role: string, phase: string) =>
    ({
      metadata: { name: `join-${role}` },
      spec: { role },
      status: { phase },
    } as NodeJoinRequestObject);
  const GOOD: ControlPlaneFacts = {
    shared: 'yes',
    upgrade: 'Completed',
    requests: [],
    etcd: [member('a')],
    nodes: [node('a'), node('w', false)],
  };
  const said = (more: Partial<ControlPlaneFacts>, h = host()) => {
    const all = whyNoControlPlane(h, { ...GOOD, ...more }).map(no => `${no.title}: ${no.text}`);
    expect(all.length).toBeLessThan(2);
    return all[0] ?? null;
  };

  it('is possible, also when the page does not know everything: the operator looks again', () => {
    expect(said({})).toBeNull();
    expect(said({ shared: 'unknown', upgrade: undefined, etcd: null, nodes: [] })).toBeNull();
    expect(
      said({ requests: [request('worker', 'Ready'), request('control', 'Failed')] })
    ).toBeNull();
  });

  it.each<[string, Partial<ControlPlaneFacts>, RegExp]>([
    ['no shared address', { shared: 'no' }, /^This cluster cannot .*belongs to one node/],
    ['a request that waits', { requests: [request('control', 'Pending')] }, /request join-control/],
    ['an open request', { requests: [request('control', 'Ready')] }, /one joins at a time/],
    ['an upgrade', { upgrade: 'Progressing' }, /upgrade of the cluster is under way/],
    ['a paused upgrade', { upgrade: 'Paused' }, /upgrade of the cluster is paused/],
    ['a member that is away', { etcd: [member('a', false)] }, /the one on a is not Ready/],
  ])('is not possible with %s', (_, more, words) => {
    expect(said(more)).toMatch(words);
  });

  it.each(['Network', 'Baseboard', 'Other', undefined])(
    'needs a boot media in the hands of somebody, not a start from %s',
    startedFrom => {
      expect(said({}, host([SSD], { startedFrom }))).toMatch(
        /^This machine cannot become a control plane: It started .*wrote yourself, or add it as a worker/
      );
    }
  );

  it('has every reason that is known, first what does not pass by itself', () => {
    const facts: ControlPlaneFacts = {
      shared: 'no',
      upgrade: 'Paused',
      requests: [request('control', 'Ready')],
      etcd: [member('a', false)],
      nodes: GOOD.nodes,
    };
    const all = whyNoControlPlane(host([SSD], { startedFrom: 'Network' }), facts);
    expect(all.map(no => no.text)).toEqual([
      expect.stringContaining('belongs to one node'),
      expect.stringContaining('It started over the network'),
      expect.stringContaining('one joins at a time'),
      expect.stringContaining('is paused'),
      expect.stringContaining('the one on a is not Ready'),
    ]);
  });

  it('knows a control plane without a member of etcd, and an etcd outside the cluster', () => {
    const nodes = [node('a'), node('b'), node('w', false)];
    expect(etcdAway([member('a')], nodes)).toEqual(['b']);
    expect(etcdAway([member('a'), member('b', false)], nodes)).toEqual(['b']);
    expect(etcdAway([member('a'), member('b')], nodes)).toEqual([]);
    expect(etcdAway([], nodes)).toEqual([]);
  });

  it('has the one time that the operator takes', () => {
    expect(machineTtl('control', '24h')).toBe('2h');
    expect(machineTtl('worker', '24h')).toBe('24h');
    expect(newMachineRequest('control', '2h', machineOf(host(), answers(host())))).toMatchObject({
      metadata: { generateName: 'join-control-' },
      spec: { role: 'control', ttl: '2h', form: 'machine' },
    });
  });

  it('says what the number of control planes means, and refuses none', () => {
    const words = (n: number) => countWords(['a', 'b', 'c', 'd'].slice(0, n).map(x => node(x)));
    expect(words(0)).toContain('Have one control plane or three, not two');
    expect(words(1)).toContain('1 control plane now, and 2 with this one. With two, it stops');
    expect(words(2)).toBe('The cluster has 2 control planes now, and 3 with this one.');
    expect(words(3)).toContain('an odd number is better');
  });
});
