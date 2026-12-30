import { capabilitiesOf } from './capabilities';
import {
  asksForCode,
  codeSecret,
  decodeCode,
  isOpen,
  joinLine,
  machineMessage,
  newJoinRequest,
  NodeJoinRequestObject,
  nodeReleases,
  nodesOfSharedCode,
  phaseView,
  sharedAddress,
  sortRequests,
  timeLeft,
  ttlChoices,
  ttlFor,
} from './nodeJoin';

const ref = { namespace: 'k4all-operator-system', name: 'node-join-1' };
function request(
  status: NodeJoinRequestObject['status'],
  metadata: Partial<NodeJoinRequestObject['metadata']> = {}
): NodeJoinRequestObject {
  return { metadata: { name: 'join-1', uid: 'u1', ...metadata }, spec: { role: 'worker' }, status };
}

describe('a join request', () => {
  it('asks for the times that the operator takes for the role', () => {
    expect(ttlChoices('worker').map(t => t.value)).toContain('24h');
    expect(ttlChoices('control').map(t => t.value)).toEqual(['15m', '30m', '1h', '2h']);
    expect(ttlFor('control', '24h')).toBe('30m');
    expect(ttlFor('worker', null)).toBe('30m');
    expect(ttlFor('control', '2h')).toBe('2h');
    expect(newJoinRequest('worker', '1h')).toEqual({
      apiVersion: 'k4all.magesgate.com/v1alpha1',
      kind: 'NodeJoinRequest',
      metadata: { generateName: 'join-worker-' },
      spec: { role: 'worker', ttl: '1h' },
    });
  });

  it('has a code to show only in the phase Ready, and not when it is being deleted', () => {
    expect(codeSecret(request({ phase: 'Ready', secretRef: ref }))).toEqual(ref);
    for (const phase of ['Pending', 'Joined', 'Expired', 'Failed', 'Later']) {
      expect(codeSecret(request({ phase, secretRef: ref }))).toBeNull();
    }
    const going = { deletionTimestamp: '2026-12-30T10:00:00Z' };
    expect(codeSecret(request({ phase: 'Ready', secretRef: ref }, going))).toBeNull();
    expect(phaseView(request({ phase: 'Ready' }, going)).label).toBe('Closing');
    expect(codeSecret(null)).toBeNull();
  });

  it('is open until it ended', () => {
    expect([undefined, 'Pending', 'Ready'].map(phase => isOpen(request({ phase })))).toEqual([
      true,
      true,
      true,
    ]);
    expect(['Joined', 'Expired', 'Failed'].map(phase => isOpen(request({ phase })))).toEqual([
      false,
      false,
      false,
    ]);
  });

  it('puts open requests first, and the newest first', () => {
    const r = (name: string, phase: string, day: number) =>
      request({ phase }, { name, creationTimestamp: `2026-12-0${day}T00:00:00Z` });
    const { open, closed } = sortRequests([
      r('a', 'Joined', 1),
      r('b', 'Ready', 2),
      r('c', 'Expired', 3),
      r('d', 'Pending', 4),
    ]);
    expect(open.map(x => x.metadata.name)).toEqual(['d', 'b']);
    expect(closed.map(x => x.metadata.name)).toEqual(['c', 'a']);
  });

  it('names every node of a code that more than one used', () => {
    expect(nodesOfSharedCode(request({ nodeName: 'a' }))).toEqual([]);
    expect(nodesOfSharedCode(request({ nodeName: 'a', otherNodeNames: ['b', 'c'] }))).toEqual([
      'a',
      'b',
      'c',
    ]);
  });

  it('repeats what the operator says of a machine, not its words for kubectl', () => {
    const ready = (message: string) => request({ phase: 'Ready', secretRef: ref, message });
    expect(machineMessage(ready('Waits for the new worker until 10:30. Run sudo ...'))).toBeNull();
    expect(machineMessage(ready('The node a has its certificate. Waits for its Node.'))).toMatch(
      /its certificate/
    );
  });
});

describe('the code', () => {
  const code = btoa('kubeadm join 10.0.0.1:6443 --token x');

  it('is what the Secret has, decoded once', () => {
    expect(decodeCode(btoa(`${code}\n`))).toBe(code);
    expect(joinLine(code)).toBe(`sudo /var/opt/k4all/bin/join_cluster.sh '${code}'`);
  });

  it('is refused when it is not base64: it goes into a root shell', () => {
    for (const bad of [`${code}'; reboot #`, 'short', '']) {
      expect(() => decodeCode(btoa(bad))).toThrow('no code that a node can use');
    }
    expect(() => decodeCode('%%%secret%%%')).toThrow(/^The Secret has no code/);
    expect(() => decodeCode(undefined)).toThrow('no code');
  });

  it('is asked for by the script from v2.8.3; null when the nodes do not say it', () => {
    const on = (...releases: string[]) => asksForCode(releases);
    expect([on('v2.8.3'), on('v2.8.3-rc.1'), on('v2.8.3', 'v2.9.0')]).toEqual([true, true, true]);
    expect([on('v2.8.2'), on('v2.7.12', 'v2.8.2')]).toEqual([false, false]);
    expect([on(), on('v2.8.2', 'v2.8.3')]).toEqual([null, null]);
  });

  it('follows the releases of the nodes, not the one of the cluster', () => {
    const nodes = ['v2.8.10', 'v2.8.3', undefined, 'main', 'v2.8.10'].map((release, i) => ({
      name: `n${i}`,
      phase: 'Pending',
      release,
    }));
    expect(nodeReleases({ nodeRelease: 'v2.8.3', nodes })).toEqual(['v2.8.3', 'v2.8.10']);
    expect(nodeReleases({ currentRelease: 'v2.8.4', nodeRelease: 'v2.8.0' })).toEqual(['v2.8.0']);
    expect(nodeReleases({ currentRelease: 'v2.8.4' })).toEqual([]);
    expect(nodeReleases(undefined)).toEqual([]);
  });
});

it('says the time that is left', () => {
  const now = Date.parse('2026-12-30T10:00:00Z');
  expect(timeLeft('2026-12-30T10:29:12Z', now)).toBe('29 min 12 s');
  expect(timeLeft('2026-12-30T11:05:59Z', now)).toBe('1 h 05 min');
  expect(timeLeft('2026-12-30T10:00:09Z', now)).toBe('9 s');
  expect(timeLeft('2026-12-30T10:00:00Z', now)).toBeNull();
  expect(timeLeft(undefined, now)).toBeNull();
});

it('reads from kubeadm whether the control planes share an address', () => {
  expect(sharedAddress('controlPlaneEndpoint: 10.0.0.9:6443\n')).toBe('yes');
  expect(sharedAddress('clusterName: kubernetes\n')).toBe('no');
  expect(sharedAddress('controlPlaneEndpoint: ""\n')).toBe('no');
  expect(sharedAddress(undefined)).toBe('unknown');
  expect(sharedAddress('a: [')).toBe('unknown');
});

it('comes with k4all-operator v0.9.0', () => {
  expect(capabilitiesOf('v0.8.4').nodeJoin).toBe(false);
  expect(capabilitiesOf('v0.9.0').nodeJoin).toBe(true);
});
