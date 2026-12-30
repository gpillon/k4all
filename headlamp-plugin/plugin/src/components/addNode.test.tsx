/*
 * The Add node page against a small API server: what is asked for and when,
 * what the page shows, and that the code of a join is nowhere but on the
 * page while the join is open. Time is faked, icons are stubbed.
 */

import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { NodeJoinRequestObject } from '../model/nodeJoin';
import { AddNodeView } from './nodes/AddNodePage';

const http = vi.hoisted(() => ({ request: vi.fn() }));
const snack = vi.hoisted(() => ({ enqueueSnackbar: vi.fn() }));

vi.mock('@iconify/react', () => ({ Icon: () => null }));
vi.mock('@kinvolk/headlamp-plugin/lib', () => ({
  Utils: { getCluster: () => 'main' },
  ApiProxy: { request: http.request },
}));
vi.mock('@kinvolk/headlamp-plugin/lib/CommonComponents', () => ({
  Link: (p: { params?: { name: string }; children: React.ReactNode }) => (
    <a href={`/node/${p.params?.name}`}>{p.children}</a>
  ),
}));
vi.mock('notistack', () => ({ useSnackbar: () => snack }));
vi.mock('../api/hooks', () => ({ useK4allData: vi.fn(), useClusterUpgrade: vi.fn() }));

const CODE = btoa('kubeadm join 10.0.0.1:6443 --token abcdef.0123456789abcdef');
const JOINS = '/apis/k4all.magesgate.com/v1alpha1/nodejoinrequests';
const NOW = Date.parse('2026-12-30T10:00:00Z');
const status = (code: number, message = 'no') =>
  Object.assign(new Error(message), { status: code });

/** What the cluster has and allows; the tests change it. */
let cluster: {
  served: boolean;
  down: boolean;
  requests: NodeJoinRequestObject[];
  denied: string[];
  kubeadm: string;
  secret: () => unknown;
};
let calls: string[];

function join(
  name: string,
  st: NodeJoinRequestObject['status'],
  role = 'worker',
  minutesAgo = 1
): NodeJoinRequestObject {
  return {
    metadata: {
      name,
      uid: `uid-${name}`,
      creationTimestamp: new Date(NOW - minutesAgo * 60000).toISOString(),
    },
    spec: { role, ttl: '30m' },
    status: st,
  };
}
const READY = {
  phase: 'Ready',
  secretRef: { namespace: 'k4all-operator-system', name: 'node-join-1' },
  expiresAt: '2026-12-30T10:30:00Z',
  message: 'Waits for the new worker until 10:30. Run sudo ... kubectl',
};

async function server(url: string, init?: { method?: string; body?: string }): Promise<unknown> {
  const method = init?.method ?? 'GET';
  const path = url.split('?')[0];
  calls.push(`${method} ${path}`);
  if (path.endsWith('/selfsubjectaccessreviews')) {
    const a = JSON.parse(init!.body!).spec.resourceAttributes;
    return { status: { allowed: !cluster.denied.includes(`${a.verb} ${a.resource}`) } };
  }
  if (cluster.down) {
    throw status(503);
  }
  if (path.endsWith('/kubeadm-config')) {
    return { data: { ClusterConfiguration: cluster.kubeadm } };
  }
  if (path.includes('/secrets/')) {
    return cluster.secret();
  }
  if (!cluster.served) {
    throw status(404);
  }
  if (method === 'POST') {
    const body = JSON.parse(init!.body!);
    const made = join('join-new', undefined, body.spec.role, 0);
    made.spec = body.spec;
    cluster.requests = [made, ...cluster.requests];
    return made;
  }
  if (method === 'DELETE') {
    cluster.requests = cluster.requests.filter(r => !path.endsWith(`/${r.metadata.name}`));
    return {};
  }
  return { items: cluster.requests };
}

const pass = (ms: number) => act(async () => void (await vi.advanceTimersByTimeAsync(ms)));
const page = () => document.body.textContent ?? '';
const press = async (name: string | RegExp) => {
  fireEvent.click(screen.getByRole('button', { name }));
  await pass(10);
};
const secretReads = () => calls.filter(c => c.includes('/secrets/')).length;
const posts = () => calls.filter(c => c === `POST ${JOINS}`).length;

async function open(props: { operator?: string; releases?: string[] } = {}) {
  const view = render(
    <AddNodeView operator={props.operator ?? 'v0.9.0'} releases={props.releases ?? ['v2.8.3']} />
  );
  await pass(10);
  return view;
}
/** The operator's next step on the request that the page made. */
async function operatorSays(st: NodeJoinRequestObject['status'], name = 'join-new') {
  cluster.requests = cluster.requests.map(r =>
    r.metadata.name === name ? { ...r, status: st } : r
  );
  await pass(2100);
}

beforeEach(() => {
  vi.useFakeTimers({ now: NOW });
  calls = [];
  cluster = {
    served: true,
    down: false,
    requests: [],
    denied: [],
    kubeadm: 'controlPlaneEndpoint: 10.0.0.9:6443\n',
    secret: () => ({ data: { code: btoa(CODE) } }),
  };
  http.request.mockImplementation(server);
  snack.enqueueSnackbar.mockClear();
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe('a worker', () => {
  it('gets a code, a time that runs, and is shown when it has joined and when it is Ready', async () => {
    await open();
    expect(page()).toContain('Install the new machine first, with the ISO k4all-worker of v2.8.3');
    await press('Make the code');
    expect(posts()).toBe(1);
    expect(cluster.requests[0].spec).toEqual({ role: 'worker', ttl: '30m' });
    expect(page()).toContain('k4all-operator makes the code');
    expect(secretReads()).toBe(0);
    await operatorSays(READY);
    expect(screen.getByLabelText('Code').textContent).toBe(CODE);
    expect(page()).toContain('k4all-worker of v2.8.3, the release that your nodes run');
    const left = screen.getAllByRole('timer')[0].textContent;
    expect(left).toMatch(/^Open for another 29 min \d\d s$/);
    await pass(5000);
    expect(screen.getAllByRole('timer')[0].textContent).not.toBe(left);
    expect(secretReads()).toBe(1);
    await operatorSays({ phase: 'Joined', nodeName: 'kube-worker-1', message: 'Its pods start.' });
    expect(page()).not.toContain(CODE);
    expect(page()).toContain('kube-worker-1 has joined, and is not Ready yetIts pods start.');
    await operatorSays({ phase: 'Joined', nodeName: 'kube-worker-1', nodeReady: true });
    expect(page()).toContain('kube-worker-1 has joined and is Ready');
    expect(screen.getAllByRole('link', { name: 'kube-worker-1' })[0].getAttribute('href')).toBe(
      '/node/kube-worker-1'
    );
  });

  it('is told when nobody used the code, and why a join failed', async () => {
    await open();
    await press('Make the code');
    await operatorSays({ phase: 'Expired' });
    expect(page()).toContain('No machine used the code in time');
    // a machine that used it in the last moment
    await pass(10000);
    await operatorSays({ phase: 'Failed', message: 'No such Node appeared.' });
    await pass(10000);
    expect(page()).toContain('The join failedNo such Node appeared.');
    await press('Make another code');
    expect(screen.getByRole('radiogroup', { name: 'What it is for' })).toBeTruthy();
  });

  it('shows what the operator says of a machine that waits', async () => {
    cluster.requests = [join('j', { ...READY, message: 'The node a waits for its approval.' })];
    await open();
    await press(/^Show the code of j/);
    expect(page()).toContain('The node a waits for its approval.');
  });
});

describe('what to type', () => {
  const COMMAND = 'sudo /var/opt/k4all/bin/join_cluster.sh';
  const LINE = `${COMMAND} '${CODE}'`;
  const command = () => screen.queryByLabelText('Command for the new machine')?.textContent;
  const line = () => screen.queryByLabelText('Line for the new machine')?.textContent;
  const question = () => screen.queryByRole('radiogroup', { name: 'The release of your ISO is' });
  const checked = () => screen.queryAllByRole('radio', { checked: true }).length;
  const other = () => screen.queryByRole('button', { name: 'My ISO has another release' });
  const show = async (releases: string[]) => {
    cluster.requests = [join('j', READY)];
    const view = await open({ releases });
    await press(/^Show the code of j/);
    return view;
  };

  it.each([
    [['v2.8.3'], COMMAND, undefined],
    [['v2.8.3', 'v2.8.6'], COMMAND, undefined],
    [['v2.8.2'], undefined, LINE],
    [['v2.7.8', 'v2.8.2'], undefined, LINE],
  ])('follows the nodes on %s, and asks nothing', async (releases, asks, has) => {
    await show(releases);
    expect([command(), line()]).toEqual([asks, has]);
    expect(question()).toBeNull();
    expect(other()?.getAttribute('aria-expanded')).toBe('false');
    expect(page()).toContain(
      releases.length > 1
        ? `k4all-worker of ${releases[0]}, the oldest release that your nodes run`
        : `k4all-worker of ${releases[0]}, the release that your nodes run`
    );
  });

  it('is for another release while the admin says so', async () => {
    await show(['v2.8.3']);
    await press('My ISO has another release');
    expect(other()?.getAttribute('aria-expanded')).toBe('true');
    expect(question()).toBeTruthy();
    expect(screen.getByLabelText('v2.8.3 or later')).toHaveProperty('checked', true);
    expect(command()).toBe(COMMAND);
    fireEvent.click(screen.getByLabelText('before v2.8.3'));
    expect([command(), line()]).toEqual([undefined, LINE]);
    await press('My ISO has another release');
    expect(question()).toBeNull();
    expect([command(), line()]).toEqual([COMMAND, undefined]);
    // the choice from before is not kept behind the button
    await press('My ISO has another release');
    expect(command()).toBe(COMMAND);
  });

  it.each([
    [[], 'This page does not know which release your nodes run.'],
    [['v2.8.2', 'v2.8.3'], 'Your nodes run different releases, from v2.8.2 to v2.8.3.'],
  ])('is asked for, with the reason, when the nodes on %j do not say it', async (releases, why) => {
    await show(releases);
    expect(page()).toContain(why);
    expect(page()).toContain('it shows the line that works with every release');
    expect(question()).toBeTruthy();
    expect(checked()).toBe(0);
    expect(other()).toBeNull();
    expect(line()).toBe(LINE);
    fireEvent.click(screen.getByLabelText('v2.8.3 or later'));
    expect([command(), line()]).toEqual([COMMAND, undefined]);
  });

  it('keeps what the admin chose when the nodes say something later', async () => {
    const view = await show([]);
    fireEvent.click(screen.getByLabelText('before v2.8.3'));
    view.rerender(<AddNodeView operator="v0.9.0" releases={['v2.8.3']} />);
    expect(line()).toBe(LINE);
    expect(question()).toBeTruthy();
    await press('My ISO has another release');
    expect(command()).toBe(COMMAND);
  });
});

describe('the code', () => {
  it('is read only when somebody asks to see it', async () => {
    cluster.requests = [join('j', READY)];
    await open();
    await pass(10000);
    expect(secretReads()).toBe(0);
    await press(/^Show the code of j/);
    expect(secretReads()).toBe(1);
    expect(page()).toContain(CODE);
  });

  it.each(['Joined', 'Expired', 'Failed', 'Pending'])('goes from the page with %s', async phase => {
    cluster.requests = [join('j', READY)];
    await open();
    await press(/^Show the code of j/);
    expect(page()).toContain(CODE);
    await operatorSays({ ...READY, phase }, 'j');
    expect(document.documentElement.outerHTML).not.toContain(CODE);
  });

  it('goes when the request is deleted elsewhere, also while it is only being deleted', async () => {
    cluster.requests = [join('j', READY)];
    await open();
    await press(/^Show the code of j/);
    cluster.requests[0].metadata.deletionTimestamp = '2026-12-30T10:00:01Z';
    await operatorSays(READY, 'j');
    expect(page()).not.toContain(CODE);
    cluster.requests = [];
    await pass(2100);
    expect(page()).toContain('The request for a worker was deleted.');
  });

  it('goes at its time when the cluster does not answer any more', async () => {
    cluster.requests = [join('j', { ...READY, expiresAt: '2026-12-30T10:00:20Z' })];
    await open();
    await press(/^Show the code of j/);
    cluster.down = true;
    await pass(10000);
    expect(page()).toContain(CODE);
    await pass(15000);
    expect(page()).not.toContain(CODE);
    expect(page()).toContain('the time of this code is over');
  });

  it('is kept nowhere: not in the address, a storage, a log, an attribute', async () => {
    const logs = (['log', 'info', 'warn', 'error', 'debug'] as const).map(m =>
      vi.spyOn(console, m).mockImplementation(() => undefined)
    );
    const stored = vi.spyOn(Storage.prototype, 'setItem');
    cluster.requests = [join('j', READY)];
    await open({ releases: ['v2.8.2'] });
    await press(/^Show the code of j/);
    expect(page()).toContain(CODE);
    await press('Copy line');
    expect(window.location.href).not.toContain(CODE);
    expect(JSON.stringify(stored.mock.calls)).not.toContain(CODE);
    expect(JSON.stringify(logs.map(l => l.mock.calls))).not.toContain(CODE);
    expect(JSON.stringify(snack.enqueueSnackbar.mock.calls)).not.toContain(CODE);
    for (const el of Array.from(document.querySelectorAll('*'))) {
      expect(Array.from(el.attributes).some(a => a.value.includes(CODE))).toBe(false);
    }
  });

  it('is not in the message when reading it fails', async () => {
    cluster.requests = [join('j', READY)];
    cluster.secret = () => {
      throw new Error(`Unexpected token in "${CODE}"`);
    };
    await open();
    await press(/^Show the code of j/);
    expect(page()).toContain('The code could not be read. Try again.');
    expect(page()).not.toContain(CODE);
    cluster.secret = () => ({ data: { code: btoa(CODE) } });
    await press('Try again');
    expect(page()).toContain(CODE);
  });

  it('is copied, also by a browser without the clipboard API', async () => {
    cluster.requests = [join('j', READY)];
    await open();
    await press(/^Show the code of j/);
    document.execCommand = vi.fn(() => true);
    await press('Copy code');
    expect(document.execCommand).toHaveBeenCalledWith('copy');
    expect(window.getSelection()?.toString()).toBe(CODE);
    expect(page()).toContain('Copied.');
    document.execCommand = vi.fn(() => false);
    await press('Copy code');
    expect(page()).toContain('press Ctrl+C');
    const writeText = vi.fn(async () => undefined);
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } });
    await press('Copy command');
    expect(writeText).toHaveBeenCalledWith('sudo /var/opt/k4all/bin/join_cluster.sh');
    vi.unstubAllGlobals();
  });
});

describe('a control plane', () => {
  const choose = () => fireEvent.click(screen.getByLabelText(/^Control plane/));

  it('needs a second confirmation that says what the code can do', async () => {
    await open();
    choose();
    await press('Make the code');
    expect(posts()).toBe(0);
    const dialog = screen.getByRole('dialog');
    expect(dialog.textContent).toContain('can take over the whole cluster');
    expect(dialog.textContent).toContain('in the next 30 minutes');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }));
    await pass(500);
    expect(posts()).toBe(0);
    await press('Make the code');
    await press('I understand, make the code');
    await pass(500);
    expect(cluster.requests[0].spec).toEqual({ role: 'control', ttl: '30m' });
    await operatorSays(READY);
    expect(page()).toContain('take over the whole cluster, for good');
    expect(page()).toContain('k4all-control');
  });

  it('is refused before anything is made when the control planes share no address', async () => {
    cluster.kubeadm = 'clusterName: kubernetes\n';
    await open();
    choose();
    expect(page()).toContain('This cluster cannot take another control plane');
    expect(screen.getByRole('button', { name: 'Make the code' })).toHaveProperty('disabled', true);
    fireEvent.click(screen.getByLabelText(/^Worker/));
    expect(screen.getByRole('button', { name: 'Make the code' })).toHaveProperty('disabled', false);
  });

  it('does not keep a time that is too long for it', async () => {
    await open();
    fireEvent.mouseDown(screen.getByRole('combobox'));
    fireEvent.click(screen.getByRole('option', { name: '24 hours' }));
    await pass(500);
    choose();
    expect(screen.getByRole('combobox').textContent).toBe('30 minutes');
  });
});

describe('the requests', () => {
  it('are closed and deleted, and the keyboard goes on from the form', async () => {
    cluster.requests = [join('j', READY), join('old', { phase: 'Expired' })];
    await open();
    await press(/^Show the code of j/);
    expect(document.activeElement).toBe(screen.getByRole('region', { name: 'Add node' }));
    await press('Cancel: close the join');
    expect(calls).toContain(`DELETE ${JOINS}/j`);
    expect(page()).not.toContain(CODE);
    expect(screen.getByRole('button', { name: 'Make the code' })).toBeTruthy();
    expect(document.activeElement).toBe(screen.getByRole('region', { name: 'Add node' }));
    await press('Delete old from the list');
    expect(calls).toContain(`DELETE ${JOINS}/old`);
    expect(page()).toContain('None yet.');
  });

  it('are a short list, and one with an alarm is always in it', async () => {
    cluster.requests = Array.from({ length: 9 }, (_, i) =>
      join(`e${i}`, { phase: 'Expired' }, 'worker', i)
    );
    cluster.requests[8].status = { phase: 'Failed', nodeName: 'a', otherNodeNames: ['b'] };
    await open();
    const rows = () =>
      within(screen.getByRole('list', { name: 'Requests' })).getAllByRole('listitem');
    expect(rows()).toHaveLength(6);
    expect(rows()[5].textContent).toContain('e8');
    await press('Show 3 older');
    expect(rows()).toHaveLength(9);
  });

  it('raise an alarm when more than one machine used a code', async () => {
    cluster.requests = [
      join('j', { phase: 'Failed', nodeName: 'mine', otherNodeNames: ['stranger'] }, 'control'),
    ];
    await open();
    const alarm = screen.getAllByRole('alert')[0];
    expect(alarm.textContent).toContain('More than one machine joined with the same code');
    expect(alarm.textContent).toContain('mine, stranger');
    expect(alarm.textContent).toContain('whoever has them keeps control');
    expect(within(alarm).getByText('remove that node').getAttribute('href')).toMatch(
      /#remove-a-node$/
    );
  });
});

describe('who and where it does not work', () => {
  it('an operator without the kind: which one brings it', async () => {
    cluster.served = false;
    await open({ operator: 'v0.8.2' });
    expect(page()).toContain('Adding a node from here comes with k4all v2.8.6');
    expect(page()).toContain('this cluster runs v0.8.2');
    expect(screen.queryByRole('button')).toBeNull();
    cleanup();
    await open({ operator: 'v0.9.0' });
    expect(page()).toContain('the cluster does not have it');
  });

  it('a user who is no administrator', async () => {
    cluster.denied = ['create nodejoinrequests'];
    await open();
    expect(page()).toContain('Only a cluster administrator can add a node');
    expect(screen.queryByRole('button')).toBeNull();
  });

  it('a user who may not read the code makes none', async () => {
    cluster.denied = ['get secrets'];
    cluster.requests = [join('j', READY)];
    await open();
    expect(page()).toContain('Your user may not read Secrets');
    expect(screen.getByRole('button', { name: 'Make the code' })).toHaveProperty('disabled', true);
    await press(/^Show the code of j/);
    expect(secretReads()).toBe(0);
  });

  it('a cluster that does not answer, and a refused request', async () => {
    cluster.down = true;
    await open();
    expect(page()).toContain('The cluster does not answer.');
    cluster.down = false;
    await pass(10000);
    http.request.mockImplementation((url: string, init?: { method?: string }) =>
      init?.method === 'POST' ? Promise.reject(status(403, 'denied')) : server(url, init)
    );
    await press('Make the code');
    expect(page()).toContain('Your user is not allowed to make this change. denied');
  });
});
