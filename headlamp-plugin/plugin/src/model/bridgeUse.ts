/*
 * What uses a bridge on the nodes: the list k4all-operator (v0.8.0) looks at
 * before it removes a NetworkBridge (network_inuse.go), read by the same
 * rules, so that the page can show it before it sends the delete:
 *
 *   - a ClusterNetwork on the bridge, also one that is being deleted and held;
 *   - a NetworkAttachmentDefinition k4all did not make that names it, as its
 *     bridge, as the master of a macvlan, ipvlan or vlan, or by its resource;
 *   - a VirtualMachine whose spec names an attachment on it, running or not;
 *   - a pod attached through one (the pod of a running VM is one), or that
 *     asks for the bridge's resource.
 *
 * Not seen, by the operator neither: a pod whose attachment was deleted while
 * it ran and that does not ask for the resource. The pod of a VM does not ask
 * for it.
 *
 * Removing the bridge under them leaves their interface dead, and it does
 * not come back with the bridge.
 *
 * A held delete is not refused: it waits, it cannot be taken back, and the
 * object goes by itself with its last user. Taking the finalizer off by hand
 * removes it from the nodes at once.
 */

import {
  AttachmentDefinitionObject,
  ClusterNetworkObject,
  NETWORK_MANAGED_LABEL,
  NetworkBridgeObject,
} from './networkTypes';
import { ObjectMeta } from './types';

/** How a pod asks Multus for its attachments. */
export const POD_NETWORKS_ANNOTATION = 'k8s.v1.cni.cncf.io/networks';
/** On a pod: the attachment it has in place of the cluster's pod network. */
export const POD_DEFAULT_NETWORK_ANNOTATION = 'v1.multus-cni.io/default-network';
/** Multus's own namespace: where it looks for a default network without a namespace. */
const MULTUS_NAMESPACE = 'kube-system';
/** On an attachment: the resource it needs; ovs-cni's is this prefix and the bridge. */
export const ATTACHMENT_RESOURCE_ANNOTATION = 'k8s.v1.cni.cncf.io/resourceName';
const OVS_CNI_RESOURCE = 'ovs-cni.network.kubevirt.io/';

/** Condition of a bridge or a network: True while the operator holds its delete, with what uses it. */
export const CONDITION_IN_USE = 'InUse';

type Meta = ObjectMeta & { namespace?: string };
interface ContainerLike {
  resources?: { requests?: Record<string, unknown>; limits?: Record<string, unknown> };
}
export interface PodLike {
  metadata: Meta;
  spec?: { containers?: ContainerLike[]; initContainers?: ContainerLike[] };
  status?: { phase?: string };
}
export interface MachineLike {
  metadata: Meta;
  spec?: { template?: { spec?: { networks?: { multus?: { networkName?: string } }[] } } };
}

export interface BridgeUse {
  networks: string[];
  /** namespace/name, each sorted. */
  attachments: string[];
  machines: string[];
  pods: string[];
  /** The kinds the user may not list, or that could not be read: never the same as none. */
  unread: string[];
  /**
   * The user may not list pods, and no attachment names the bridge: only a
   * pod whose attachment was deleted can be on it, and is not seen.
   */
  podsUnseen?: boolean;
}

export const NO_BRIDGE_USE: BridgeUse = {
  networks: [],
  attachments: [],
  machines: [],
  pods: [],
  unread: [],
};

const fullName = (o: { metadata: Meta }) => `${o.metadata.namespace ?? ''}/${o.metadata.name}`;

/**
 * The bridges an attachment names: the bridge or the master of its config, or
 * of each of its plugins, or its resource. A master is any interface; the
 * bridge's own has the bridge's name.
 */
export function attachmentBridges(nad: AttachmentDefinitionObject): string[] {
  const out = new Set<string>();
  const resource = nad.metadata.annotations?.[ATTACHMENT_RESOURCE_ANNOTATION];
  if (resource?.startsWith(OVS_CNI_RESOURCE)) {
    out.add(resource.slice(OVS_CNI_RESOURCE.length));
  }
  try {
    const config = JSON.parse(nad.spec?.config ?? '');
    for (const c of [config, ...(Array.isArray(config?.plugins) ? config.plugins : [])]) {
      for (const name of [c?.bridge, c?.master]) {
        if (typeof name === 'string') {
          out.add(name);
        }
      }
    }
  } catch {
    // no config, or not JSON: it names nothing
  }
  out.delete('');
  return [...out];
}

/**
 * "name", "namespace/name", either with "@interface": as namespace/name; ''
 * for nothing. White space around each part does not count, as for Multus.
 */
function attachmentRef(ref: unknown, namespace: string): string {
  const raw = typeof ref === 'string' ? ref.split('@')[0] : '';
  const slash = raw.indexOf('/');
  const name = raw.slice(slash + 1).trim();
  return name && `${slash < 0 ? namespace : raw.slice(0, slash).trim()}/${name}`;
}

/** The attachments an annotation names: a JSON list, or names with commas. */
function namedAttachments(annotation: string | undefined, namespace: string): string[] {
  const raw = annotation?.trim() ?? '';
  if (!raw.startsWith('[')) {
    return raw
      .split(',')
      .map(r => attachmentRef(r, namespace))
      .filter(Boolean);
  }
  try {
    return (JSON.parse(raw) as { name?: string; namespace?: string }[])
      .map(n => attachmentRef(n?.name, n?.namespace || namespace))
      .filter(Boolean);
  } catch {
    return []; // not JSON: it names nothing
  }
}

/**
 * The attachments a pod asked for, and the one in place of the pod network. A
 * name without a namespace is in the pod's own. For the one in place of the
 * pod network Multus looks in its own namespace instead: both count, as for
 * the operator, which can only find more.
 */
export function podAttachments(pod: PodLike): string[] {
  const own = pod.metadata.namespace ?? '';
  const instead = pod.metadata.annotations?.[POD_DEFAULT_NETWORK_ANNOTATION];
  return [
    ...new Set([
      ...namedAttachments(instead, own),
      ...namedAttachments(instead, MULTUS_NAMESPACE),
      ...namedAttachments(pod.metadata.annotations?.[POD_NETWORKS_ANNOTATION], own),
    ]),
  ];
}

/**
 * The pod asks for the bridge's ovs-cni resource, which stays on it when the
 * attachment is deleted. Few pods do: KubeVirt does not write it on the pod of
 * a VM (seen on v1.9.1), so a VM is found by its attachment only.
 */
export function asksForBridge(pod: PodLike, bridge: string): boolean {
  const resource = OVS_CNI_RESOURCE + bridge;
  return [...(pod.spec?.initContainers ?? []), ...(pod.spec?.containers ?? [])].some(c =>
    [c.resources?.requests, c.resources?.limits].some(r => r?.[resource] !== undefined)
  );
}

export function machineAttachments(vm: MachineLike): string[] {
  return (vm.spec?.template?.spec?.networks ?? [])
    .map(n => attachmentRef(n?.multus?.networkName, vm.metadata.namespace ?? ''))
    .filter(Boolean);
}

/** Something can be attached to the bridge through an attachment: only then the VMs matter. */
export function hasAttachment(bridge: string, nads: AttachmentDefinitionObject[]): boolean {
  return nads.some(n => attachmentBridges(n).includes(bridge));
}

export function bridgeUse(
  bridge: string,
  lists: {
    networks: ClusterNetworkObject[];
    attachments: AttachmentDefinitionObject[];
    pods: PodLike[];
    machines: MachineLike[];
    unread?: string[];
    podsUnseen?: boolean;
  }
): BridgeUse {
  const on = lists.attachments.filter(n => attachmentBridges(n).includes(bridge));
  const through = new Set(on.map(fullName));
  const uses = (refs: string[]) => refs.some(r => through.has(r));
  return {
    networks: lists.networks
      .filter(n => n.spec?.bridge === bridge && (!n.metadata.deletionTimestamp || heldMessage(n)))
      .map(n => n.metadata.name)
      .sort(),
    attachments: on
      .filter(n => n.metadata.labels?.[NETWORK_MANAGED_LABEL] !== 'true')
      .map(fullName)
      .sort(),
    machines: lists.machines
      .filter(vm => uses(machineAttachments(vm)))
      .map(fullName)
      .sort(),
    // a pod that has ended uses nothing
    pods: lists.pods
      .filter(p => p.status?.phase !== 'Succeeded' && p.status?.phase !== 'Failed')
      .filter(p => uses(podAttachments(p)) || asksForBridge(p, bridge))
      .map(fullName)
      .sort(),
    unread: lists.unread ?? [],
    ...(lists.podsUnseen ? { podsUnseen: true } : {}),
  };
}

export function isInUse(u: BridgeUse): boolean {
  return u.networks.length + u.attachments.length + u.machines.length + u.pods.length > 0;
}

/**
 * The operator holds the delete of the bridge or the network: what it says
 * uses it. Undefined with an operator that does not hold it: for a bridge
 * before v0.8.0, for a network also where only bridges are held.
 */
export function heldMessage(o: NetworkBridgeObject | ClusterNetworkObject): string | undefined {
  const c = o.status?.conditions?.find(x => x.type === CONDITION_IN_USE && x.status === 'True');
  return c && o.metadata.deletionTimestamp ? c.message || 'something uses it' : undefined;
}
