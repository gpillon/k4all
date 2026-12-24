/*
 * A bridge that waits for a Cilium k4all does not manage: whether k4all
 * manages Cilium, which bridges wait, the steps, and the annotation that
 * says they are done.
 */

import { releaseManifestV270 } from './fixtures';
import {
  ciliumDeviceDeclared,
  CiliumInfo,
  ciliumOf,
  ciliumRestartCommand,
  ciliumSteps,
  ciliumWaits,
} from './networkCilium';
import { ciliumDevicePatch } from './networkConfirm';
import {
  CILIUM_DEVICE_ADDED_ANNOTATION,
  CILIUM_DEVICE_ADDED_VALUE,
  NetworkBridgeObject,
} from './networkTypes';
import { ReleaseManifestObject } from './types';

const WAITS =
  'waits for Cilium: kube-system/cilium-config has no k4all.magesgate.com/config-hash, so k4all cannot tell whether the agents run a configuration that names the bridge (k4all does not manage Cilium here)';

function bridge(
  name: string,
  nodes: NonNullable<NetworkBridgeObject['status']>['nodes'],
  annotations?: Record<string, string>
): NetworkBridgeObject {
  return {
    metadata: { name, ...(annotations ? { annotations } : {}) },
    spec: { uplink: { defaultRoute: true } },
    status: { phase: 'Pending', nodes },
  };
}

const unmanaged: CiliumInfo = { managed: false, namespace: 'kube-system' };

describe('whether k4all manages Cilium', () => {
  it('is a question only when the CNI is Cilium', () => {
    expect(ciliumOf('calico', releaseManifestV270())).toBeUndefined();
    expect(ciliumOf(undefined, releaseManifestV270())).toBeUndefined();
  });

  it("reads the release's component: Managed, Unmanaged, or not there", () => {
    expect(ciliumOf('cilium', releaseManifestV270())).toEqual({
      managed: true,
      namespace: 'kube-system',
    });
    expect(ciliumOf('Cilium', releaseManifestV270())?.managed).toBe(true);
    const off = releaseManifestV270();
    off.spec!.components!.cilium.management = 'Unmanaged';
    off.spec!.components!.cilium.namespace = 'cilium';
    expect(ciliumOf('cilium', off)).toEqual({ managed: false, namespace: 'cilium' });
    // The operator says Unmanaged before the spec does (the bridge's patch).
    const state = releaseManifestV270();
    state.status = { components: { cilium: { state: 'Unmanaged' } } };
    expect(ciliumOf('cilium', state)?.managed).toBe(false);
    // Installed by someone else: no component at all.
    const none: ReleaseManifestObject = releaseManifestV270();
    delete none.spec!.components!.cilium;
    expect(ciliumOf('cilium', none)?.managed).toBe(false);
    // Not read yet.
    expect(ciliumOf('cilium', null)).toEqual({ managed: null, namespace: 'kube-system' });
  });
});

describe('the bridges that wait for Cilium', () => {
  const waiting = bridge('br-mgmt', [
    { name: 'node-2', phase: 'Pending', reason: 'WaitsForCilium', message: WAITS },
    { name: 'node-1', phase: 'Pending', reason: 'WaitsForCilium', message: WAITS },
    { name: 'node-3', phase: 'Ready', reason: 'WaitsForCilium' },
  ]);

  it('are the Pending nodes with the reason WaitsForCilium', () => {
    expect(ciliumWaits([waiting], unmanaged)).toEqual([
      { bridge: 'br-mgmt', nodes: ['node-1', 'node-2'], message: WAITS, declared: false },
    ]);
  });

  it('are none when k4all manages Cilium, or when that is not known yet', () => {
    expect(ciliumWaits([waiting], { managed: true, namespace: 'kube-system' })).toEqual([]);
    expect(ciliumWaits([waiting], { managed: null, namespace: 'kube-system' })).toEqual([]);
    expect(ciliumWaits([waiting], undefined)).toEqual([]);
  });

  it('are none for an operator that gives no reason: it would not read the annotation', () => {
    const old = bridge('br-mgmt', [{ name: 'node-1', phase: 'Pending', message: WAITS }]);
    expect(ciliumWaits([old], unmanaged)).toEqual([]);
  });

  it('say when the admin declared the bridge among the devices already', () => {
    const declared = bridge('br-mgmt', waiting.status!.nodes, {
      [CILIUM_DEVICE_ADDED_ANNOTATION]: CILIUM_DEVICE_ADDED_VALUE,
    });
    expect(ciliumDeviceDeclared(declared)).toBe(true);
    expect(ciliumWaits([declared], unmanaged)[0].declared).toBe(true);
    expect(ciliumDeviceDeclared(waiting)).toBe(false);
  });
});

describe('the steps', () => {
  it('name the bridge, keep the detection, restart operator then agents, check', () => {
    const steps = ciliumSteps('br-mgmt', 'cilium');
    expect(steps.map(s => s.text)).toEqual([
      expect.stringMatching(
        /^Add br-mgmt to Cilium's devices, keeping the ones it has: .*cilium\/cilium-config/
      ),
      expect.stringMatching(/forceDeviceDetection: true/),
      expect.stringMatching(/^Restart cilium-operator, then the agents/),
      'Check that Cilium names br-mgmt:',
      expect.stringMatching(/^Then say so here, with "I added it to Cilium's devices"/),
    ]);
    expect(steps[2].command).toBe(ciliumRestartCommand('cilium'));
    // Not the words, which are k4all-operator's: what they must do.
    const restart = ciliumRestartCommand('cilium').split(' && ');
    expect(restart.every(c => c.startsWith('kubectl -n cilium '))).toBe(true);
    // a rollout of cilium-operator never ends on a cluster of one node
    expect(restart.join('\n')).not.toMatch(/rollout (restart|status) \S*cilium-operator/);
    // every wait has an end
    for (const c of restart.filter(x => / (wait|rollout status) /.test(x))) {
      expect(c).toMatch(/ --timeout=\d+m$/);
    }
    // cilium-operator is back before an agent restarts
    const at = (what: RegExp) => restart.findIndex(c => what.test(c));
    expect(at(/io\.cilium\/app=operator/)).toBe(0);
    expect(at(/Available deploy\/cilium-operator/)).toBeGreaterThan(0);
    expect(at(/rollout restart ds\/cilium$/)).toBeGreaterThan(at(/Available/));
    expect(steps[3].command).toBe(
      "kubectl -n cilium get configmap cilium-config -o jsonpath='{.data.devices}'"
    );
  });

  it('end with one merge patch on the one annotation', () => {
    expect(ciliumDevicePatch()).toEqual({
      metadata: { annotations: { [CILIUM_DEVICE_ADDED_ANNOTATION]: CILIUM_DEVICE_ADDED_VALUE } },
    });
  });
});
