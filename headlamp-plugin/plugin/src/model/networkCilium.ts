/*
 * A bridge that takes a node's address waits for Cilium: Cilium must name
 * it among its devices, and its agent on the node must have restarted
 * since, before the address moves (k4all-operator, hooks/cilium_devices.go).
 * When k4all manages Cilium it does both itself, a node's agent in the
 * node's turn (reason RestartsCilium). When it does not, the
 * admin does them and says so with an annotation on the bridge
 * (CILIUM_DEVICE_ADDED_ANNOTATION): this module finds the bridges that
 * wait so, and words the steps.
 */

import { managementOf } from './components';
import { nodeReasonOf } from './network';
import {
  CILIUM_DEVICE_ADDED_ANNOTATION,
  CILIUM_DEVICE_ADDED_VALUE,
  NetworkBridgeObject,
  NODE_REASONS,
} from './networkTypes';
import { natural } from './nodeSelection';
import { ReleaseManifestObject } from './types';

/** Where Cilium runs, when the cluster's CNI is Cilium. */
export interface CiliumInfo {
  /**
   * k4all installs and configures it (the release's component is
   * Managed): it adds a bridge to Cilium's devices itself. false: someone
   * else does; null: not known yet (no ReleaseManifest read).
   */
  managed: boolean | null;
  /** The namespace of cilium-config and of the agents. */
  namespace: string;
}

/** The namespace k4all-operator reads Cilium in when the release names none. */
export const CILIUM_NAMESPACE = 'kube-system';

/** Cilium on this cluster; undefined when its CNI is not Cilium. */
export function ciliumOf(
  cni: string | undefined,
  rm: ReleaseManifestObject | null | undefined
): CiliumInfo | undefined {
  if (cni?.toLowerCase() !== 'cilium') {
    return undefined;
  }
  const spec = rm?.spec?.components?.cilium;
  const state = rm?.status?.components?.cilium?.state;
  return {
    managed: !rm ? null : !!spec && managementOf(spec) === 'Managed' && state !== 'Unmanaged',
    namespace: spec?.namespace || CILIUM_NAMESPACE,
  };
}

/** A bridge that waits on some nodes for Cilium, which k4all does not manage. */
export interface CiliumWait {
  bridge: string;
  /** The nodes where it waits, in name order. */
  nodes: string[];
  /** The operator's message on the first of them, as it words it. */
  message?: string;
  /** The admin said Cilium names the bridge already (the annotation is set). */
  declared: boolean;
}

/** Whether the admin said Cilium names the bridge among its devices. */
export function ciliumDeviceDeclared(bridge: NetworkBridgeObject): boolean {
  return (
    bridge.metadata.annotations?.[CILIUM_DEVICE_ADDED_ANNOTATION] === CILIUM_DEVICE_ADDED_VALUE
  );
}

/**
 * The bridges that wait (Pending, reason WaitsForCilium) for a Cilium that
 * k4all does not manage. Only the operator's reason counts: an operator
 * that gives none does not read the annotation either, so nothing is
 * offered there. None when k4all manages Cilium (it does the steps) or
 * when that is not known yet.
 */
export function ciliumWaits(
  bridges: NetworkBridgeObject[],
  cilium: CiliumInfo | undefined
): CiliumWait[] {
  if (!cilium || cilium.managed !== false) {
    return [];
  }
  const out: CiliumWait[] = [];
  for (const b of bridges) {
    const waiting = (b.status?.nodes ?? [])
      .filter(n => n.phase === 'Pending' && nodeReasonOf(n) === NODE_REASONS.waitsForCilium)
      .sort((x, y) => natural(x.name, y.name));
    if (waiting.length > 0) {
      out.push({
        bridge: b.metadata.name,
        nodes: waiting.map(n => n.name),
        message: waiting.find(n => n.message)?.message,
        declared: ciliumDeviceDeclared(b),
      });
    }
  }
  return out.sort((x, y) => natural(x.bridge, y.bridge));
}

/**
 * The steps that restart cilium-operator, then the agents: k4all-operator's
 * CiliumRestartCommand. The text is here and only here; docs/networking.md
 * quotes it. cilium-operator comes first: agents on a new configuration wait
 * for the CRDs that it registers, and one pod of it is enough. Its pods are
 * deleted, not rolled out: on a cluster of one node the second replica is
 * always Pending, so a rollout never stops the old pod and never ends.
 */
const CILIUM_RESTART = [
  'delete pods -l io.cilium/app=operator --timeout=2m',
  'wait --for=condition=Available deploy/cilium-operator --timeout=5m',
  'rollout restart ds/cilium',
  'rollout status ds/cilium --timeout=30m',
];

/** The command that restarts cilium-operator, then the agents, in one line to copy. */
export function ciliumRestartCommand(namespace: string): string {
  return CILIUM_RESTART.map(step => `kubectl -n ${namespace} ${step}`).join(' && ');
}

/** One step of what the admin does, with a command to copy when there is one. */
export interface CiliumStep {
  text: string;
  command?: string;
}

/**
 * What the admin does so that the bridge can take the node's address,
 * in order: name the bridge among Cilium's devices, keep the automatic
 * detection of the others, restart cilium-operator and the agents, check,
 * and say so on the page.
 */
export function ciliumSteps(bridge: string, namespace: string): CiliumStep[] {
  return [
    {
      text:
        `Add ${bridge} to Cilium's devices, keeping the ones it has: the Helm value "devices" ` +
        `(or "devices" in the ConfigMap ${namespace}/cilium-config, names separated by spaces). ` +
        `Cilium does not find an Open vSwitch bridge by itself.`,
    },
    {
      text:
        'Keep the automatic detection of the other devices: the Helm value ' +
        '"forceDeviceDetection: true" (in the ConfigMap, force-device-detection: "true").',
    },
    {
      text: 'Restart cilium-operator, then the agents: an agent reads its devices only when it starts.',
      command: ciliumRestartCommand(namespace),
    },
    {
      text: `Check that Cilium names ${bridge}:`,
      command: `kubectl -n ${namespace} get configmap cilium-config -o jsonpath='{.data.devices}'`,
    },
    {
      text: `Then say so here, with "I added it to Cilium's devices": k4all-operator moves the node's address onto ${bridge}, one node at a time.`,
    },
  ];
}
