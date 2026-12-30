import {
  decodeVolume,
  FILE_SINCE,
  FileAnswers,
  fileErrors,
  fileName,
  fileRelease,
  fileWorks,
  NO_ANSWERS,
  profileOf,
  servesForm,
  servesMachineControl,
} from './nodeFile';
import { DEFAULT_TTL, newJoinRequest, NodeJoinRequestObject, ttlChoices, ttlFor } from './nodeJoin';

const KEY = 'ssh-ed25519 AAAAC3Nza admin@example';
const GOOD: FileAnswers = {
  name: 'worker-7',
  disk: '/dev/disk/by-id/ata-EXAMPLE_1234',
  fixed: true,
  address: '192.0.2.20/24',
  gateway: '192.0.2.1',
  dns: '192.0.2.1',
  sshKeys: KEY,
};
const wrong = (change: Partial<FileAnswers>) => Object.keys(fileErrors({ ...GOOD, ...change }));

describe('what the admin typed', () => {
  it.each<[string, Partial<FileAnswers>]>([
    ['all of it', {}],
    ['no name', { name: '' }],
    ['a name with a domain', { name: 'worker-7.example.org' }],
    ['spaces around it', { name: ' worker-7 ', disk: ' /dev/sda ', address: ' 192.0.2.20/24 ' }],
    ['a small network', { address: '192.0.2.21/30', gateway: '192.0.2.22' }],
    ['three servers', { dns: '192.0.2.1 192.0.2.2,\n192.0.2.3' }],
    ['no network, with rests of one', { fixed: false, address: 'x', gateway: '', dns: '' }],
    ['more keys', { sshKeys: `${KEY}\r\n\r\necdsa-sha2-nistp256 AAAA==\r\n` }],
    ['a key of a security stick', { sshKeys: 'sk-ssh-ed25519@openssh.com AAAA me' }],
  ])('is right: %s', (_, change) => {
    expect(wrong(change)).toEqual([]);
  });

  // The cases of TestCheckProfile and of the CRD's patterns in k4all-operator
  it.each<[string, Partial<FileAnswers>, string]>([
    ['a capital letter', { name: 'Worker' }, 'name'],
    ['a line below', { name: 'worker_7' }, 'name'],
    ['a dash at the end', { name: 'worker-' }, 'name'],
    ['64 letters', { name: 'a'.repeat(64) }, 'name'],
    ['localhost', { name: 'localhost.localdomain' }, 'name'],
    ['no disk', { disk: ' ' }, 'disk'],
    ['a disk without its folder', { disk: 'sda' }, 'disk'],
    ['a way up', { disk: '/dev/../etc' }, 'disk'],
    ['a way up further on', { disk: '/dev/disk/../sda' }, 'disk'],
    ['a line in the disk', { disk: '/dev/sda\nrm' }, 'disk'],
    ['a long path', { disk: `/dev/${'a'.repeat(251)}` }, 'disk'],
    ['no address', { address: '' }, 'address'],
    ['no prefix', { address: '192.0.2.20' }, 'address'],
    ['a prefix without room', { address: '192.0.2.20/31' }, 'address'],
    ['the prefix 0', { address: '192.0.2.20/0' }, 'address'],
    ['IPv6', { address: '2001:db8::2/64' }, 'address'],
    ['a number over 255', { address: '192.0.2.256/24' }, 'address'],
    ['a zero in front', { address: '192.0.02.20/24' }, 'address'],
    ['the network itself', { address: '192.0.2.0/24' }, 'address'],
    ['the broadcast address', { address: '192.0.2.255/24' }, 'address'],
    ['no gateway', { gateway: '' }, 'gateway'],
    ['a gateway outside', { gateway: '198.51.100.1' }, 'gateway'],
    ['the machine as its gateway', { gateway: '192.0.2.20' }, 'gateway'],
    ['the broadcast address as gateway', { gateway: '192.0.2.255' }, 'gateway'],
    ['no DNS', { dns: ' , ' }, 'dns'],
    ['a name as DNS', { dns: 'one.one' }, 'dns'],
    ['four servers', { dns: '1.1.1.1 1.1.1.2 1.1.1.3 1.1.1.4' }, 'dns'],
    ['no key', { sshKeys: ' \n' }, 'sshKeys'],
    ['a private key', { sshKeys: '-----BEGIN OPENSSH PRIVATE KEY-----\nabc' }, 'sshKeys'],
    ['half a key', { sshKeys: 'ssh-ed25519' }, 'sshKeys'],
    ['one good and one bad key', { sshKeys: `${KEY}\nhello` }, 'sshKeys'],
    ['a key that is too long', { sshKeys: `ssh-rsa ${'A'.repeat(2048)}` }, 'sshKeys'],
    ['eleven keys', { sshKeys: Array(11).fill(KEY).join('\n') }, 'sshKeys'],
  ])('is wrong at its field: %s', (_, change, field) => {
    expect(wrong(change)).toEqual([field]);
  });

  it('names the first wrong field first', () => {
    expect(Object.keys(fileErrors({ ...NO_ANSWERS, name: 'A', fixed: true }))).toEqual([
      'name',
      'disk',
      'address',
      'gateway',
      'dns',
      'sshKeys',
    ]);
  });

  it('becomes the profile of the request', () => {
    expect(newJoinRequest('worker', '1h', profileOf(GOOD)).spec).toEqual({
      role: 'worker',
      ttl: '1h',
      form: 'profile',
      profile: {
        name: 'worker-7',
        disk: '/dev/disk/by-id/ata-EXAMPLE_1234',
        network: { address: '192.0.2.20/24', gateway: '192.0.2.1', dns: ['192.0.2.1'] },
        user: { sshKeys: [KEY] },
      },
    });
    expect(profileOf({ ...GOOD, name: ' ', fixed: false })).toEqual({
      disk: GOOD.disk,
      user: { sshKeys: [KEY] },
    });
  });

  it('loses the comment of a key when the operator would refuse it', () => {
    expect(
      profileOf({ ...GOOD, sshKeys: "ssh-rsa  AAAA  Ann's laptop (new)" }).user.sshKeys
    ).toEqual(['ssh-rsa AAAA']);
  });
});

describe('the file', () => {
  const request = (spec: object, message = ''): NodeJoinRequestObject => ({
    metadata: { name: 'join-worker-x7k2p' },
    spec: { role: 'worker', form: 'profile', ...spec },
    status: { phase: 'Ready', message },
  });

  it('is offered from one release on, when the kind has its fields', () => {
    expect(FILE_SINCE).toBe('v2.8.6');
    expect(fileWorks(true, ['v2.8.6', 'v2.9.0'])).toBe(true);
    expect(fileWorks(true, ['v2.8.6-rc.1'])).toBe(true);
    expect(fileWorks(false, ['v2.8.6'])).toBe(false);
    expect(fileWorks(true, ['v2.8.5', 'v2.8.6'])).toBe(false);
    expect(fileWorks(true, [])).toBe(false);
    const crd = (properties: object, name = 'v1alpha1') => ({
      spec: {
        versions: [{ name, schema: { openAPIV3Schema: { properties: { spec: { properties } } } } }],
      },
    });
    expect(servesForm(crd({ role: {}, profile: {} }), 'profile')).toBe(true);
    expect(servesForm(crd({ role: {} }), 'profile')).toBe(false);
    expect(servesForm(crd({ profile: {} }, 'v1'), 'profile')).toBe(false);
    expect(servesForm(null, 'profile')).toBe(false);
  });

  it('is asked whether a machine of Cloister can become a control plane', () => {
    const crd = (rules: string[] | undefined, properties: object = { machine: {} }) => ({
      spec: {
        versions: [
          {
            name: 'v1alpha1',
            schema: {
              openAPIV3Schema: {
                properties: {
                  spec: {
                    properties,
                    ...(rules && { 'x-kubernetes-validations': rules.map(rule => ({ rule })) }),
                  },
                },
              },
            },
          },
        ],
      },
    });
    const TTL = "self.form != 'machine' || duration(self.ttl) >= duration('2h')";
    expect(servesMachineControl(crd(['self == oldSelf', TTL]))).toBe(true);
    // the operator of the machine that becomes a worker and nothing else
    expect(
      servesMachineControl(crd([TTL, "self.form != 'machine' || self.role == 'worker'"]))
    ).toBe(false);
    expect(servesMachineControl(crd([TTL], { profile: {} }))).toBe(false);
    expect(servesMachineControl(crd(undefined))).toBe(false);
    expect(servesMachineControl(null)).toBe(false);
  });

  it('has a time in which an installation fits', () => {
    expect(ttlChoices('worker', 'profile').map(t => t.value)).toEqual(['1h', '2h', '8h', '24h']);
    expect(ttlChoices('control', 'profile').map(t => t.value)).toEqual(['1h', '2h']);
    expect(ttlFor('worker', '30m', 'profile')).toBe(DEFAULT_TTL.profile);
    expect(ttlFor('worker', null, 'profile')).toBe('1h');
    expect(ttlFor('worker', '8h', 'profile')).toBe('8h');
    expect(ttlFor('control', '8h', 'profile')).toBe('1h');
  });

  it('is called like the node, or like the request', () => {
    expect(fileName(request({ profile: { name: 'worker-7' } }))).toBe('join-worker-7.iso');
    expect(fileName(request({ profile: {} }))).toBe('join-worker-x7k2p.iso');
  });

  it('goes with the ISO that the operator named', () => {
    const said = 'Start it from the ISO of k4all v2.8.6-rc.1, with the join volume as';
    expect(fileRelease(request({}, said), ['v2.8.7'])).toBe('v2.8.6-rc.1');
    expect(fileRelease(request({}), ['v2.8.7'])).toBe('v2.8.7');
    expect(fileRelease(request({}), ['v2.8.6', 'v2.8.7'])).toBeNull();
  });

  it('is an ISO image with the label that the installer looks for, byte by byte', () => {
    const image = (magic: string, label: string) =>
      `${'\0'.repeat(32769)}${magic}\x01\0${'LINUX'.padEnd(32)}${label.padEnd(32)}\xff\x00\x80`;
    const bytes = decodeVolume(btoa(image('CD001', 'K4ALLNODE')));
    expect(bytes.length).toBe(32843);
    expect(Array.from(bytes.slice(-3))).toEqual([255, 0, 128]);
    for (const data of [
      undefined,
      '',
      '%%%',
      btoa('kubeadm join'),
      btoa(image('CD001', 'K4all')),
      btoa(image('XXXXX', 'K4ALLNODE')),
    ]) {
      expect(() => decodeVolume(data)).toThrow(
        'The Secret has no file that a new machine can use.'
      );
    }
  });
});
