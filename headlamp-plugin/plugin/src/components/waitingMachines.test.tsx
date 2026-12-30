/*
 * "Machines that wait" on the Add node page, against a small API server:
 * the boot server off, on its way, on; what an admin sees of a machine; and
 * the clusters and the users for which there is nothing to show.
 */

import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ClusterConfigObject, Condition, ReleaseManifestObject } from '../model/types';
import { HostObject } from '../model/waitingHosts';
import { AddNodePage } from './nodes/AddNodePage';

const http = vi.hoisted(() => ({ request: vi.fn() }));
const live = vi.hoisted(() => ({ data: {} as Record<string, unknown> }));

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
vi.mock('notistack', () => ({ useSnackbar: () => ({ enqueueSnackbar: vi.fn() }) }));
vi.mock('../api/hooks', () => ({
  useK4allData: () => live.data,
  useClusterUpgrade: () => ({ cu: null }),
}));

const NOW = Date.parse('2026-12-30T10:00:00Z');
const CC = '/apis/k4all.magesgate.com/v1alpha1/clusterconfigs/k4all-cluster-config';
const CLOISTER = '/apis/cloister.magesgate.com/v1alpha1';
const HOSTS = `${CLOISTER}/namespaces/cloister-system/hosts`;
const CONFIG = `${CLOISTER}/cloisterconfigs/cloister`;
const failed = (status: number, message = 'no') => Object.assign(new Error(message), { status });

type Cloister = NonNullable<NonNullable<ClusterConfigObject['spec']>['features']>['cloister'];

/** What the cluster has and allows; the tests change it. */
let cluster: {
  cloister: Cloister;
  /** The served ClusterConfig has features.cloister.bootServer. */
  setting: boolean;
  /** The release has the component cloister-boot. */
  component: boolean;
  condition?: Partial<Condition>;
  /** The condition BootServerReady of Cloister's own settings; an error; undefined: none. */
  config?: Partial<Condition> | Error;
  hosts: HostObject[] | Error;
  mayChange: boolean;
  refuse?: Error;
};
let calls: string[];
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
    return { status: { allowed: a.resource !== 'clusterconfigs' || cluster.mayChange } };
  }
  if (path.endsWith('/clusterconfigs.k4all.magesgate.com')) {
    const cloister = {
      properties: { enabled: {}, ...(cluster.setting ? { bootServer: {} } : {}) },
    };
    const spec = { properties: { features: { properties: { cloister } } } };
    const openAPIV3Schema = { properties: { spec } };
    return { spec: { versions: [{ name: 'v1alpha1', schema: { openAPIV3Schema } }] } };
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
  if (path.endsWith('/nodejoinrequests')) {
    return { items: [] };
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
    nodes: [],
    nodeConfigs: [],
    loading: false,
    crdsMissing: false,
    error: null,
  };
  render(<AddNodePage />);
  await pass(20);
  // The page itself is there in every case.
  expect(screen.getByRole('button', { name: 'Make the code' })).toBeTruthy();
}

beforeEach(() => {
  vi.useFakeTimers({ now: NOW });
  calls = [];
  patches = [];
  cluster = { cloister: undefined, setting: true, component: true, hosts: [], mayChange: true };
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
