/*
 * "Machines that wait" on the Add node page, against a small API server:
 * the boot server off, on its way, on; what an admin sees of a machine; how
 * a machine becomes a node of this cluster; and the clusters and the users
 * for which there is nothing to show.
 */

import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { NodeJoinRequestObject } from '../model/nodeJoin';
import { ClusterConfigObject, Condition, ReleaseManifestObject } from '../model/types';
import { HostDisk, HostObject } from '../model/waitingHosts';
import { AddNodePage } from './nodes/AddNodePage';

const http = vi.hoisted(() => ({ request: vi.fn() }));
const live = vi.hoisted(() => ({ data: {} as Record<string, unknown>, cu: {} as unknown }));

vi.mock('@iconify/react', () => ({ Icon: () => null }));
vi.mock('@kinvolk/headlamp-plugin/lib', () => ({
  Utils: { getCluster: () => 'main' },
  ApiProxy: { request: http.request },
}));
vi.mock('@kinvolk/headlamp-plugin/lib/CommonComponents', () => ({ Link: () => null }));
vi.mock('../api/resources', () => ({
  apiPath: (resource: string, name: string) =>
    `/apis/k4all.magesgate.com/v1alpha1/${resource}/${name}`,
}));
const snack = vi.hoisted(() => ({ enqueueSnackbar: vi.fn() }));
vi.mock('notistack', () => ({ useSnackbar: () => snack }));
vi.mock('../api/hooks', () => ({
  useK4allData: () => live.data,
  useClusterUpgrade: () => ({ cu: live.cu }),
}));

const NOW = Date.parse('2026-12-30T10:00:00Z');
const CC = '/apis/k4all.magesgate.com/v1alpha1/clusterconfigs/k4all-cluster-config';
const CLOISTER = '/apis/cloister.magesgate.com/v1alpha1';
const HOSTS = `${CLOISTER}/namespaces/cloister-system/hosts`;
const JOINS = '/apis/k4all.magesgate.com/v1alpha1/nodejoinrequests';
const CONFIG = `${CLOISTER}/cloisterconfigs/cloister`;
const failed = (status: number, message = 'no') => Object.assign(new Error(message), { status });

type Cloister = NonNullable<NonNullable<ClusterConfigObject['spec']>['features']>['cloister'];

/** What the cluster has and allows; the tests change it. */
let cluster: {
  cloister: Cloister;
  /** The served ClusterConfig has features.cloister.bootServer. */
  setting: boolean;
  /** Cloister shows the values for a start from the network; undefined: no Cloister. */
  network?: boolean;
  /** The release has the component cloister-boot. */
  component: boolean;
  condition?: Partial<Condition>;
  /** The condition BootServerReady of Cloister's own settings; an error; undefined: none. */
  config?: Partial<Condition> | Error;
  hosts: HostObject[] | Error;
  mayChange: boolean;
  refuse?: Error;
  /** The served NodeJoinRequest has the form machine. */
  machine: boolean;
  /** That form also makes a control plane. */
  control: boolean;
  /** controlPlaneEndpoint of kubeadm-config. */
  shared: boolean;
  /** The nodes whose member of etcd is Ready, or not. */
  etcd: Record<string, boolean>;
  /** The phase of the ClusterUpgrade. */
  upgrade?: string;
  /** What the nodes run. */
  releases: string[];
  requests: NodeJoinRequestObject[];
  mayCreate: boolean;
};
let calls: string[];
let sent: NodeJoinRequestObject[];
let patches: { op: string; path: string; value: unknown }[][];

const clusterConfig = (generation = 1): ClusterConfigObject =>
  ({
    metadata: { name: 'k4all-cluster-config', generation },
    spec: { features: cluster.cloister ? { cloister: cluster.cloister } : {} },
    status: {
      conditions: cluster.condition
        ? [{ type: 'CloisterBootServerReady', status: 'False', ...cluster.condition }]
        : [],
    },
  } as ClusterConfigObject);

async function server(url: string, init?: { method?: string; body?: string }): Promise<unknown> {
  const method = init?.method ?? 'GET';
  const path = url.split('?')[0];
  calls.push(`${method} ${path}`);
  if (path.endsWith('/selfsubjectaccessreviews')) {
    const a = JSON.parse(init!.body!).spec.resourceAttributes;
    const no =
      (a.resource === 'clusterconfigs' && !cluster.mayChange) ||
      (a.resource === 'nodejoinrequests' && a.verb === 'create' && !cluster.mayCreate);
    return { status: { allowed: !no } };
  }
  if (path.endsWith('/clusterconfigs.k4all.magesgate.com')) {
    const cloister = {
      properties: { enabled: {}, ...(cluster.setting ? { bootServer: {} } : {}) },
    };
    const spec = { properties: { features: { properties: { cloister } } } };
    const openAPIV3Schema = { properties: { spec } };
    return { spec: { versions: [{ name: 'v1alpha1', schema: { openAPIV3Schema } }] } };
  }
  if (path.endsWith('/bootmedia.cloister.magesgate.com') && cluster.network !== undefined) {
    const status = { properties: { phase: {}, ...(cluster.network ? { networkStart: {} } : {}) } };
    const openAPIV3Schema = { properties: { spec: {}, status } };
    return { spec: { versions: [{ name: 'v1alpha1', schema: { openAPIV3Schema } }] } };
  }
  if (path.endsWith('/nodejoinrequests.k4all.magesgate.com')) {
    const spec = {
      properties: cluster.machine ? { role: {}, machine: {} } : { role: {} },
      'x-kubernetes-validations': [
        { rule: 'self == oldSelf' },
        ...(cluster.control ? [] : [{ rule: "self.form != 'machine' || self.role == 'worker'" }]),
      ],
    };
    const openAPIV3Schema = { properties: { spec } };
    return { spec: { versions: [{ name: 'v1alpha1', schema: { openAPIV3Schema } }] } };
  }
  if (path.endsWith('/configmaps/kubeadm-config')) {
    const endpoint = cluster.shared ? 'controlPlaneEndpoint: 192.0.2.10:6443' : '';
    return { data: { ClusterConfiguration: `kind: ClusterConfiguration\n${endpoint}` } };
  }
  if (path.endsWith('/kube-system/pods')) {
    return {
      items: Object.entries(cluster.etcd).map(([nodeName, ready]) => ({
        spec: { nodeName },
        status: { conditions: [{ type: 'Ready', status: ready ? 'True' : 'False' }] },
      })),
    };
  }
  if (path === CC) {
    if (method !== 'PATCH') {
      return clusterConfig();
    }
    if (cluster.refuse) {
      throw cluster.refuse;
    }
    patches.push(JSON.parse(init!.body!));
    cluster.cloister = { ...cluster.cloister, bootServer: { enabled: true } };
    return clusterConfig(2);
  }
  if (path === HOSTS) {
    if (cluster.hosts instanceof Error) {
      throw cluster.hosts;
    }
    return { items: cluster.hosts };
  }
  if (path === CONFIG) {
    if (cluster.config instanceof Error) {
      throw cluster.config;
    }
    const conditions = cluster.config ? [{ type: 'BootServerReady', ...cluster.config }] : [];
    return { metadata: { name: 'cloister' }, status: { conditions } };
  }
  if (path.startsWith(`${HOSTS}/`)) {
    const found = (cluster.hosts as HostObject[]).find(h => path.endsWith(`/${h.metadata.name}`));
    if (found) {
      return found;
    }
  }
  if (path === JOINS) {
    if (method !== 'POST') {
      return { items: cluster.requests };
    }
    if (cluster.refuse) {
      throw cluster.refuse;
    }
    const made = { ...JSON.parse(init!.body!), metadata: { name: 'join-1', uid: 'j1' } };
    sent.push(made);
    cluster.requests = [made];
    return made;
  }
  if (method === 'DELETE' && path.startsWith(`${JOINS}/`)) {
    cluster.requests = [];
    return {};
  }
  throw failed(404);
}

function host(name: string, phase = 'Discovered', more: Partial<HostObject> = {}): HostObject {
  return {
    metadata: { name, uid: `uid-${name}`, creationTimestamp: '2026-12-30T09:00:00Z' },
    status: {
      phase,
      lastSeen: '2026-12-30T09:59:30Z',
      inventory: {
        manufacturer: 'Dell Inc.',
        product: 'OptiPlex 7060',
        serialNumber: `SN-${name}`,
        nics: [
          { name: 'eno1', mac: 'a4:bb:6d:00:11:22', addresses: ['fe80::1/64', '10.0.0.23/24'] },
          { name: 'eno2', mac: 'a4:bb:6d:00:11:23' },
        ],
        disks: [
          { name: 'nvme0n1', size: '500107862016', model: 'Samsung 980', kind: 'NVMe' },
          { name: 'sda', size: '4Ti', kind: 'HDD' },
        ],
      },
    },
    ...more,
  };
}

const pass = (ms: number) => act(async () => void (await vi.advanceTimersByTimeAsync(ms)));
const part = () => screen.queryByRole('region', { name: 'Machines that wait' });
const text = () => part()?.textContent ?? '';
const machines = () => within(part()!).queryAllByRole('listitem');
const button = (name: string) => screen.queryByRole('button', { name });
const press = async (name: string) => {
  fireEvent.click(button(name)!);
  await pass(10);
};
const asked = (path: string) => calls.some(c => c.endsWith(path));

async function open() {
  live.data = {
    cc: clusterConfig(),
    rm: {
      metadata: { name: 'k4all' },
      spec: { components: cluster.component ? { 'cloister-boot': { version: 'v0.2.0' } } : {} },
    } as unknown as ReleaseManifestObject,
    extraClusterConfigs: [],
    nodes: ['worker-1', 'worker-3', 'cp-1'].map(name => ({
      metadata: {
        name,
        labels: name === 'cp-1' ? { 'node-role.kubernetes.io/control-plane': '' } : {},
      },
      status: { conditions: [{ type: 'Ready', status: name === 'worker-3' ? 'Unknown' : 'True' }] },
    })),
    nodeConfigs: [],
    loading: false,
    crdsMissing: false,
    error: null,
  };
  live.cu = {
    status: {
      phase: cluster.upgrade,
      nodes: cluster.releases.map((release, i) => ({ name: `n${i}`, release })),
    },
  };
  render(<AddNodePage />);
  await pass(20);
  // The page itself is there in every case.
  if (cluster.mayCreate) {
    expect(screen.getByRole('button', { name: 'Make the code' })).toBeTruthy();
  }
}

beforeEach(() => {
  vi.useFakeTimers({ now: NOW });
  calls = [];
  patches = [];
  sent = [];
  cluster = {
    cloister: undefined,
    setting: true,
    component: true,
    hosts: [],
    mayChange: true,
    machine: false,
    control: false,
    shared: true,
    etcd: { 'cp-1': true },
    releases: ['v2.8.6'],
    requests: [],
    mayCreate: true,
  };
  snack.enqueueSnackbar.mockClear();
  http.request.mockImplementation(server);
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

const on = (reason = 'Ready', message = 'The boot server of Cloister v0.2.0 runs') => {
  cluster.cloister = { bootServer: { enabled: true } };
  cluster.condition = { status: reason === 'Ready' ? 'True' : 'False', reason, message };
};

describe('the machines that wait', () => {
  it('are shown with what an admin needs to know them, and lead to Cloister', async () => {
    on();
    cluster.hosts = [host('a'), host('b')];
    await open();
    expect(machines()).toHaveLength(2);
    expect(machines()[0].textContent).toBe(
      'Dell Inc. OptiPlex 7060' +
        'Serial number: SN-a' +
        'Network cards: eno1: a4:bb:6d:00:11:22, 10.0.0.23; eno2: a4:bb:6d:00:11:23' +
        'Disks: nvme0n1: Samsung 980, 466 GiB NVMe; sda: 4 TiB HDD' +
        'Last seen: 30 s ago' +
        'Review in Cloister'
    );
    expect(screen.getByRole('link', { name: 'Review in Cloister: a' }).getAttribute('href')).toBe(
      '/c/main/cloister/hosts/host/a'
    );
    // the approval is not here, and the page does not promise a node of this cluster
    expect(within(part()!).queryAllByRole('button')).toHaveLength(0);
    expect(text()).toContain('Cloister gives an approved machine to a hosted cluster.');
  });

  it('are not the ones that somebody approved, or that a hosted cluster has', async () => {
    on();
    const claim = { cluster: 'c', pool: 'p', namespace: 'n', machine: 'm' };
    const waits = host('waits');
    cluster.hosts = [
      host('joined', 'Joined'),
      host('available', 'Available'),
      host('offline', 'Offline'),
      host('approved', 'Discovered', { spec: { approved: true } }),
      host('claimed', 'Discovered', { status: { ...waits.status, claimedBy: claim } }),
      waits,
    ];
    await open();
    expect(machines().map(m => /number: SN-(\w+)Network/.exec(m.textContent!)?.[1])).toEqual([
      'waits',
    ]);
  });

  it('come by themselves, and one that says nothing of itself has its name', async () => {
    on();
    await open();
    expect(text()).toContain('No machine waits. Make a boot media in Cloister');
    expect(screen.getByRole('link', { name: 'Boot media in Cloister' }).getAttribute('href')).toBe(
      '/c/main/cloister/hosts/media'
    );
    cluster.hosts = [host('host-1', 'Discovered', { status: { phase: 'Discovered' } })];
    await pass(10100);
    expect(machines()[0].textContent).toMatch(/^host-1Serial number: not reported/);
    expect(machines()[0].textContent).toContain('Last seen: not known');
  });
});

describe('a start from the network', () => {
  const VALUES = 'Cloister shows them at the boot media';
  const link = () => screen.queryByRole('link', { name: VALUES })?.getAttribute('href');

  it.each<[boolean | undefined, string]>([
    [true, 'shows the values for the DHCP server'],
    [false, 'is older'],
    [undefined, 'cannot be asked'],
  ])('with the way to its values only when Cloister has them (%s: it %s)', async network => {
    on();
    cluster.network = network;
    await open();
    expect(text()).toContain('No machine waits.');
    if (network) {
      expect(text()).toContain('set the values in your DHCP server by hand');
      expect(link()).toMatch(/\/cloister\/hosts\/media$/);
    } else {
      expect(text()).not.toContain('DHCP');
      expect(link()).toBeUndefined();
    }
  });

  it('is said beside its port too, before the boot server is turned on', async () => {
    cluster.cloister = { enabled: true };
    cluster.network = true;
    await open();
    await press('Turn on the boot server');
    expect(screen.getByRole('dialog').textContent).toMatch(/30080 too\..*in your DHCP server/);
    expect(link()).toMatch(/\/cloister\/hosts\/media$/);
  });
});

describe('the boot server is off', () => {
  it('and is turned on after a question that says what runs and which ports it needs', async () => {
    await open();
    expect(text()).toContain('a new machine starts from one ISO or from the network');
    expect(asked(HOSTS)).toBe(false);
    await press('Turn on the boot server');
    const dialog = screen.getByRole('dialog', { name: 'Turn on the boot server?' });
    for (const words of ['30443', '30080', '5 GiB', 'No hosted clusters', 'before somebody']) {
      expect(dialog.textContent).toContain(words);
    }
    expect(patches).toEqual([]);
    await press('Turn it on');
    await pass(500);
    expect(patches).toEqual([
      [
        { op: 'test', path: '/metadata/generation', value: 1 },
        { op: 'add', path: '/spec/features/cloister', value: { bootServer: { enabled: true } } },
      ],
    ]);
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(text()).toContain('The boot server is on, and not ready yetk4all-operator installs it.');
    expect(button('Turn on the boot server')).toBeNull();
  });

  it('and stays off when the question is not answered, or the change is refused', async () => {
    await open();
    await press('Turn on the boot server');
    await press('Cancel');
    await pass(500);
    expect(patches).toEqual([]);
    cluster.refuse = failed(403, 'denied');
    await press('Turn on the boot server');
    await press('Turn it on');
    expect(screen.getByRole('dialog').textContent).toContain('denied');
  });

  it('and a user without the right has no button', async () => {
    cluster.mayChange = false;
    await open();
    expect(text()).toContain('an administrator can turn it on');
    expect(button('Turn on the boot server')).toBeNull();
  });

  it('and is on its way out: the operator says how far', async () => {
    cluster.condition = { reason: 'Uninstalling', message: 'cloister-boot is Uninstalling' };
    await open();
    expect(text()).toContain('is being removedcloister-boot is Uninstalling');
    expect(button('Turn on the boot server')).toBeNull();
  });
});

describe('beside hosted clusters', () => {
  beforeEach(() => {
    cluster.cloister = { enabled: true };
  });

  it('one that an admin added is on: there is nothing to turn on', async () => {
    cluster.config = { status: 'True', message: 'Machines reach the boot server' };
    cluster.hosts = [host('a')];
    await open();
    expect(machines()).toHaveLength(1);
    expect(button('Turn on the boot server')).toBeNull();
  });

  it('none runs before it is turned on, and hosted clusters stay as they are', async () => {
    await open();
    await press('Turn on the boot server');
    expect(screen.getByRole('dialog').textContent).toContain(
      'beside your hosted clusters, which do not change'
    );
    await press('Turn it on');
    expect(patches[0][1]).toEqual({
      op: 'add',
      path: '/spec/features/cloister/bootServer',
      value: { enabled: true },
    });
  });

  it('the page offers nothing when the user may not see whether there is one', async () => {
    cluster.config = failed(403);
    await open();
    expect(text()).toContain('Your user may not see the machines that wait');
    expect(button('Turn on the boot server')).toBeNull();
  });
});

describe('the boot server is on, and not ready', () => {
  it.each([
    ['Installing', 'not ready yet', 'cloister-boot is Installing: 0 of 1 pods'],
    ['InstallFailed', 'not ready', 'cloister-boot is Failed: no default StorageClass'],
  ])('%s: in the words of the operator', async (reason, title, message) => {
    on(reason, message);
    await open();
    expect(text()).toContain(`The boot server is on, and ${title}${message}`);
    expect(text()).not.toContain('No machine waits');
    // machines that came before are still there
    cluster.hosts = [host('a')];
    await pass(10100);
    expect(machines()).toHaveLength(1);
  });

  it('it has no address for the machines: in the words of Cloister', async () => {
    on();
    cluster.config = { status: 'False', message: 'no node has an address' };
    await open();
    expect(text()).toContain('no node has an address');
  });

  it.each([
    ['turned on', true],
    ['off', false],
  ])('the release does not have it (%s): a newer k4all is needed', async (_, turnedOn) => {
    if (turnedOn) {
      on('NotInRelease', 'ReleaseManifest k4all has no component cloister-boot');
    }
    cluster.component = false;
    await open();
    expect(text()).toContain('It needs a newer k4all');
    expect(button('Turn on the boot server')).toBeNull();
  });
});

describe('nothing is said that the page does not know', () => {
  it('a user who may not read the machines: the right is missing', async () => {
    on();
    cluster.hosts = failed(403, 'hosts is forbidden');
    await open();
    expect(text()).toContain('Your user may not see the machines that wait');
    expect(text()).not.toContain('No machine waits');
    expect(text()).not.toContain('forbidden');
  });

  it('a cluster that stops answering does not look like one without machines', async () => {
    on();
    await open();
    cluster.hosts = failed(503);
    await pass(10100);
    expect(text()).toContain('The cluster does not say which machines wait');
    expect(text()).not.toContain('No machine waits');
  });

  it.each([
    ['without Cloister', undefined],
    ['with hosted clusters', { enabled: true }],
  ])('an operator without the setting, %s: the page is as before', async (_, cloister) => {
    cluster.setting = false;
    cluster.cloister = cloister;
    await open();
    expect(part()).toBeNull();
    expect(asked(HOSTS) || asked(CONFIG)).toBe(false);
  });

  it('a Cloister without the kind Host: the page is as before', async () => {
    on();
    cluster.hosts = failed(404);
    await open();
    expect(part()).toBeNull();
  });
});

describe('a machine that waits becomes a node of this cluster', () => {
  const KEY = 'ssh-ed25519 AAAAC3Nza admin@example';
  const DISKS: HostDisk[] = [
    {
      name: 'nvme0n1',
      size: '500107862016',
      model: 'Samsung 980',
      kind: 'NVMe',
      serial: 'S980-1',
      byID: '/dev/disk/by-id/nvme-Samsung_980_S980-1',
      hasData: true,
    },
    { name: 'sda', size: '4Ti', kind: 'HDD', byID: '/dev/disk/by-id/ata-HDD_1' },
  ];
  /** A machine of a Cloister that can give it to this cluster. */
  function ready(more: Partial<HostObject['status']> = {}, disks = DISKS): HostObject {
    const h = host('a');
    const inventory = { ...h.status!.inventory, disks };
    const status = { ...h.status, start: 'start-1', startedFrom: 'Media', inventory, ...more };
    return { ...h, status };
  }
  const MAKE = 'Make it a node of this cluster: a';
  const ERASE = 'Erase the disk and add the machine';
  const type = (name: string, value: string) =>
    fireEvent.change(within(part()!).getByRole('textbox', { name }), { target: { value } });
  const choose = (name: RegExp) => {
    fireEvent.click(within(part()!).getByRole('radio', { name }));
  };
  const requests = () => screen.getByRole('list', { name: 'Requests' }).textContent ?? '';

  beforeEach(() => {
    on();
    cluster.machine = true;
    cluster.hosts = [ready()];
  });

  async function filled() {
    await open();
    await press(MAKE);
    choose(/Samsung 980/);
    type('Your public SSH key', KEY);
  }

  it('after the form and one question, with the disk and the machine in it', async () => {
    await open();
    expect(text()).toContain('this cluster, with the button beside it, or a hosted cluster');
    await press(MAKE);
    expect(document.activeElement).toBe(part());
    // which machine it is stands on top
    expect(text()).toMatch(
      /This machine becomes a worker of this cluster:Dell Inc. OptiPlex 7060Serial number: SN-a/
    );
    expect(text()).toContain('466 GiB NVMe, serial number S980-1, holds data');
    // several disks: none is chosen, and nothing goes on without one
    expect(screen.getAllByRole('radio', { name: /disk\/by-id/, checked: false })).toHaveLength(2);
    await press('Add the machine');
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(text()).toContain('Choose the disk that k4all may erase.');
    expect(document.activeElement?.id).toBe('join-machine-disk');

    choose(/Samsung 980/);
    type('Name (optional)', 'worker-7');
    type('Your public SSH key', KEY);
    await press('Add the machine');
    const dialog = screen.getByRole('dialog', { name: 'Erase this disk?' });
    expect(dialog.textContent).toContain(
      'Everything on this disk is erasednvme0n1: Samsung 980, 466 GiB NVMe, serial number S980-1'
    );
    expect(dialog.textContent).toContain('Serial number: SN-a');
    expect(sent).toEqual([]);
    await press('Cancel');
    expect(sent).toEqual([]);
    await press('Add the machine');
    await press(ERASE);
    await pass(500);
    expect(sent.map(r => r.spec)).toEqual([
      {
        role: 'worker',
        ttl: '3h',
        form: 'machine',
        machine: {
          host: 'a',
          start: 'start-1',
          disk: { path: DISKS[0].byID, serial: 'S980-1', size: '500107862016' },
          name: 'worker-7',
          user: { sshKeys: [KEY] },
        },
      },
    ]);
    // back at the list, where the machine cannot be asked for twice
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(button(MAKE)).toBeNull();
    expect(text()).toContain('It becomes a node of this cluster: see the requests below.');
    expect(requests()).toContain(`Machine a as worker-7, disk ${DISKS[0].byID}`);
    expect(calls.some(c => c.includes('/secrets/'))).toBe(false);
  });

  it('not with the name of a Ready node; with the one of a node that is not Ready', async () => {
    await filled();
    type('Name (optional)', 'worker-1');
    await press('Add the machine');
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(text()).toContain('The cluster has a node worker-1 already, and it is Ready');
    expect(document.activeElement?.id).toBe('join-machine-name');
    type('Name (optional)', 'worker-3');
    expect(text()).toContain('Take the name only for the same machine, installed again.');
    await press('Add the machine');
    expect(screen.queryByRole('dialog')).not.toBeNull();
  });

  it('with a fixed address, for the card that reached Cloister', async () => {
    const h = ready();
    h.status!.inventory!.nics![1].uplink = true;
    cluster.hosts = [h];
    await filled();
    choose(/A fixed address/);
    expect(text()).toContain('eno2: a4:bb:6d:00:11:23, through which it reached Cloister');
    type('Address', '192.0.2.20/24');
    type('Gateway', '192.0.2.1');
    type('DNS servers', '192.0.2.1');
    await press('Add the machine');
    await press(ERASE);
    expect(sent[0].spec.machine?.network).toEqual({
      interface: 'a4:bb:6d:00:11:23',
      address: '192.0.2.20/24',
      gateway: '192.0.2.1',
      dns: ['192.0.2.1'],
    });
  });

  it('that started over the network: only after a box is ticked', async () => {
    cluster.hosts = [ready({ startedFrom: 'Network' })];
    await open();
    expect(machines()[0].textContent).toContain('Started: over the network');
    await press(MAKE);
    expect(text()).toContain('This machine started over the network');
    expect(text()).toContain('Nobody can tell whether somebody on the way changed what it runs');
    choose(/Samsung 980/);
    type('Your public SSH key', KEY);
    await press('Add the machine');
    expect(screen.queryByRole('dialog')).toBeNull();
    const box = screen.getByRole('checkbox', { name: 'I trust the network that it started from' });
    expect(document.activeElement).toBe(box);
    fireEvent.click(box);
    await press('Add the machine');
    await press(ERASE);
    expect(sent[0].spec.machine?.allowNetworkStart).toBe(true);
  });

  it('not when it started again since the page showed it', async () => {
    await filled();
    cluster.hosts = [ready({ start: 'start-2' })];
    await pass(10100);
    expect(text()).toContain('The machine started again since you opened this form');
    expect(button('Add the machine')).toBeNull();
    // the disk is chosen again, the rest stays
    await press('Look at it again');
    await press('Add the machine');
    expect(text()).toContain('Choose the disk that k4all may erase.');
    choose(/Samsung 980/);
    await press('Add the machine');
    await press(ERASE);
    expect(sent[0].spec.machine).toMatchObject({ start: 'start-2', user: { sshKeys: [KEY] } });
  });

  it.each<[string, () => HostObject[], string]>([
    ['started again', () => [ready({ start: 'start-2' })], 'The machine started again'],
    ['is gone', () => [], 'This machine does not wait any more'],
  ])('not when it %s while the question was open', async (_, now, words) => {
    await filled();
    await press('Add the machine');
    cluster.hosts = now(); // the list of the page is up to 10 s old
    await press(ERASE);
    expect(sent).toEqual([]);
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(text()).toContain(words);
  });

  it('and a refusal of the API server is said in the form, which keeps the answers', async () => {
    cluster.refuse = failed(422, 'spec.machine: no');
    await filled();
    await press('Add the machine');
    await press(ERASE);
    expect(text()).toContain('spec.machine: no');
    expect(
      (within(part()!).getByRole('textbox', { name: 'Your public SSH key' }) as HTMLInputElement)
        .value
    ).toBe(KEY);
  });

  it('two disks that look the same are told apart by their place', async () => {
    const twin = (n: number): HostDisk => ({
      name: `nvme0n${n}`,
      size: '1Ti',
      serial: 'X',
      byID: '/dev/disk/by-id/nvme-X',
      aliases: n < 3 ? [`/dev/disk/by-path/pci-0-nvme-${n}`] : [],
    });
    cluster.hosts = [ready({}, [twin(1), twin(2), twin(3)])];
    await open();
    await press(MAKE);
    expect(text()).toContain('known by its place in the machine: /dev/disk/by-path/pci-0-nvme-2');
    const third = screen.getByRole('radio', { name: /nvme0n3/ }) as HTMLInputElement;
    expect(third.disabled).toBe(true);
  });

  it.each<[string, () => void, string | null]>([
    ['the operator has no such field', () => (cluster.machine = false), null],
    [
      'a node is older than v2.8.6',
      () => (cluster.releases = ['v2.8.5', 'v2.8.6']),
      'When all your nodes run k4all v2.8.6 or later',
    ],
    [
      'Cloister does not say its start',
      () => (cluster.hosts = [ready({ start: undefined })]),
      'Cloister does not say how this machine started',
    ],
  ])('not when %s', async (_, change, words) => {
    change();
    await open();
    expect(machines()).toHaveLength(1);
    expect(button(MAKE)).toBeNull();
    expect(text()).toContain(words ?? 'use one of the ways above');
  });

  describe('as a control plane', () => {
    const ROLE = /^Control plane:/;
    const ADD = 'Add the machine';
    const YES = 'Yes, make it a control plane';
    const isOff = (name: string) => (button(name) as HTMLButtonElement).disabled;
    beforeEach(() => {
      cluster.control = true;
    });

    it('after two questions, each with an answer of its own', async () => {
      await filled();
      // a worker, if nobody says something else
      expect(text()).toContain('This machine becomes a worker of this cluster:');
      expect(asked('/kube-system/pods')).toBe(false);
      choose(ROLE);
      await pass(10);
      expect(text()).toContain('This machine becomes a control plane of this cluster:');
      expect(text()).toContain('For a control plane the join is open for 2 hours');
      expect(screen.queryByRole('combobox', { name: /How long the join is open/ })).toBeNull();

      await press(ADD);
      const first = screen.getByRole('dialog', { name: 'Make this machine a control plane?' });
      expect(first.textContent).toContain('It can reach everything in this cluster');
      expect(first.textContent).toContain('all Secrets');
      expect(first.textContent).toContain('Serial number: SN-a');
      expect(first.textContent).toContain('1 control plane now, and 2 with this one.');
      expect(button(ERASE)).toBeNull();
      await press('Cancel');
      expect(screen.queryByRole('dialog')).toBeNull();

      await press(ADD);
      await press(YES);
      expect(sent).toEqual([]);
      const second = screen.getByRole('dialog', { name: 'Erase this disk?' });
      expect(second.textContent).toContain('joins this cluster as a control plane.');
      await press('Cancel');
      expect(sent).toEqual([]);

      // no answer is kept for the next time
      await press(ADD);
      expect(button(ERASE)).toBeNull();
      await press(YES);
      await press(ERASE);
      await pass(500);
      expect(sent.map(r => [r.spec.role, r.spec.ttl, r.spec.form])).toEqual([
        ['control', '2h', 'machine'],
      ]);
      expect(sent[0].spec.machine).not.toHaveProperty('allowNetworkStart');
    });

    it('is not offered by an operator that cannot do it', async () => {
      cluster.control = false;
      await filled();
      expect(within(part()!).queryByRole('radio', { name: ROLE })).toBeNull();
      await press(ADD);
      expect(button(YES)).toBeNull();
      await press(ERASE);
      await pass(500);
      expect(sent.map(r => r.spec.role)).toEqual(['worker']);
    });

    it.each<[string, () => void, string]>([
      ['no shared address', () => (cluster.shared = false), 'Its API address belongs to one node.'],
      [
        'an upgrade',
        () => (cluster.upgrade = 'Progressing'),
        'An upgrade of the cluster is under way',
      ],
      [
        'a member of etcd that is away',
        () => (cluster.etcd = { 'cp-1': false }),
        'on cp-1 is not Ready',
      ],
      [
        'another request',
        () =>
          (cluster.requests = [
            { metadata: { name: 'join-c', uid: 'c' }, spec: { role: 'control' }, status: {} },
          ]),
        'The request join-c for a control plane is open',
      ],
      [
        'a start over the network',
        () => (cluster.hosts = [ready({ startedFrom: 'Network' })]),
        'It started over the network.',
      ],
    ])(
      'is not possible with %s: the page says why, and the button is off',
      async (_, so, words) => {
        so();
        await filled();
        expect(text()).not.toContain(words);
        expect(isOff(ADD)).toBe(false);
        choose(ROLE);
        await pass(10);
        expect(text()).toContain(words);
        expect(text()).not.toContain('I trust the network');
        expect(isOff(ADD)).toBe(true);
        // a worker can still be added
        choose(/^Worker:/);
        expect(isOff(ADD)).toBe(false);
      }
    );

    it('says all the reasons at once, not the first one only', async () => {
      cluster.shared = false;
      cluster.hosts = [ready({ startedFrom: 'Network' })];
      await filled();
      choose(ROLE);
      await pass(10);
      expect(text()).toContain('Its API address belongs to one node.');
      expect(text()).toContain('It started over the network.');
      expect(isOff(ADD)).toBe(true);
    });

    it('the question goes when the cluster cannot take one any more', async () => {
      await filled();
      choose(ROLE);
      await pass(10);
      await press(ADD);
      await press(YES);
      cluster.etcd = { 'cp-1': false };
      await pass(10100);
      expect(screen.queryByRole('dialog')).toBeNull();
      expect(text()).toContain('on cp-1 is not Ready');
      expect(isOff(ADD)).toBe(true);
      expect(sent).toEqual([]);
      // and does not come back by itself
      cluster.etcd = { 'cp-1': true };
      await pass(10100);
      expect(isOff(ADD)).toBe(false);
      expect(screen.queryByRole('dialog')).toBeNull();
    });
  });

  it('not by a user who may not make a request', async () => {
    cluster.mayCreate = false;
    await open();
    expect(part()).toBeNull();
    expect(button(MAKE)).toBeNull();
  });

  describe('its request', () => {
    const FETCHED = '2026-12-30T09:50:00Z';
    function request(
      phase: string,
      message: string,
      machine?: NonNullable<NodeJoinRequestObject['status']>['machine'],
      more: NodeJoinRequestObject['status'] = {}
    ) {
      const spec = {
        host: 'a',
        start: 'start-1',
        disk: { path: '/dev/disk/by-id/x', serial: 'S', size: '1' },
        user: { sshKeys: [KEY] },
      };
      cluster.requests = [
        {
          metadata: { name: 'join-1', uid: 'j1', creationTimestamp: '2026-12-30T09:45:00Z' },
          spec: { role: 'worker', ttl: '3h', form: 'machine', machine: spec },
          status: { phase, message, machine, expiresAt: '2026-12-30T12:45:00Z', ...more },
        },
      ];
    }

    it('can be taken back until the machine has its data', async () => {
      const message = 'Cloister does not give the machine a yet: it has SSH keys.';
      request('Ready', message, {
        phase: 'Refused',
        beginBefore: '2026-12-30T11:05:00Z',
        manufacturer: 'Dell Inc.',
        product: 'OptiPlex 7060',
        serialNumber: 'SN-a',
      });
      await open();
      expect(requests()).toContain('Refused for now');
      expect(requests()).toContain(message);
      expect(requests()).toContain(
        'Machine a (Dell Inc. OptiPlex 7060, serial number SN-a), disk /dev/disk/by-id/x, serial number S'
      );
      expect(requests()).toContain(
        'Nothing is erased yet. The machine can begin for another 1 h 04 min.'
      );
      expect(button('Show the request of join-1')).toBeNull();
      await press('Take back join-1');
      expect(calls).toContain(`DELETE ${JOINS}/join-1`);
      expect(snack.enqueueSnackbar.mock.calls[0][0]).toContain('Taken back.');
    });

    it('cannot after that: the page says so, with how far it is', async () => {
      const message = 'The machine is being installed (40 %). Writes the image.';
      request('Ready', message, { phase: 'Installing', progress: 40, fetchedAt: FETCHED });
      await open();
      expect(requests()).toContain('Installing');
      expect(requests()).toContain(message);
      expect(requests()).toContain('It cannot be taken back any more');
      const bar = screen.getByRole('progressbar', { name: 'Installation of a' });
      expect(bar.getAttribute('aria-valuenow')).toBe('40');
      expect(button('Take back join-1')).toBeNull();
    });

    it('says what to do after a failure, and can be deleted', async () => {
      const message = 'The installation failed: no space. Make a new request.';
      request('Failed', message, { phase: 'Failed', fetchedAt: FETCHED });
      await open();
      expect(requests()).toContain(message);
      expect(requests()).toContain('The disk can be partly written. Start the machine from its');
      expect(requests()).not.toContain('cannot be taken back');
      expect(button('Delete join-1 from the list')).not.toBeNull();
      // the machine waits again, and can be asked for again
      expect(button(MAKE)).not.toBeNull();
    });
  });
});
