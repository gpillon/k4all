/*
 * What uses a bridge on the nodes: the list k4all-operator (v0.8.0) looks at
 * before it removes a NetworkBridge (network_inuse.go), read by the same
 * rules, so that the page can show it before it sends the delete:
 *
 *   - a ClusterNetwork on the bridge;
 *   - a NetworkAttachmentDefinition k4all did not make that names it;
 *   - a VirtualMachine whose spec names an attachment on it, running or not;
 *   - a pod attached through one (the pod of a running VM is one).
 *
 * Removing the bridge under them leaves their interface dead, and it does
 * not come back with the bridge.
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
/** On an attachment: the resource it needs; ovs-cni's is this prefix and the bridge. */
export const ATTACHMENT_RESOURCE_ANNOTATION = 'k8s.v1.cni.cncf.io/resourceName';
const OVS_CNI_RESOURCE = 'ovs-cni.network.kubevirt.io/';

/** NetworkBridge condition: True while the operator holds a delete, with what uses the bridge. */
export const CONDITION_IN_USE = 'InUse';

type Meta = ObjectMeta & { namespace?: string };
export interface PodLike {
  metadata: Meta;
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
  /** The kinds the user may not list, or that could not be read. */
  unread: string[];
}

export const NO_BRIDGE_USE: BridgeUse = {
  networks: [],
  attachments: [],
  machines: [],
  pods: [],
  unread: [],
};

const fullName = (o: { metadata: Meta }) => `${o.metadata.namespace ?? ''}/${o.metadata.name}`;

/** The bridges an attachment names: in its config, in each of its plugins, or by its resource. */
export function attachmentBridges(nad: AttachmentDefinitionObject): string[] {
  const out = new Set<string>();
  const resource = nad.metadata.annotations?.[ATTACHMENT_RESOURCE_ANNOTATION];
  if (resource?.startsWith(OVS_CNI_RESOURCE)) {
    out.add(resource.slice(OVS_CNI_RESOURCE.length));
  }
  try {
    const config = JSON.parse(nad.spec?.config ?? '');
    for (const c of [config, ...(Array.isArray(config?.plugins) ? config.plugins : [])]) {
      if (typeof c?.bridge === 'string') {
        out.add(c.bridge);
      }
    }
  } catch {
    // no config, or not JSON: it names nothing
  }
  out.delete('');
  return [...out];
}

/** "name", "namespace/name", either with "@interface": as namespace/name; '' for nothing. */
function attachmentRef(ref: unknown, namespace: string): string {
  const name = typeof ref === 'string' ? ref.trim().split('@')[0] : '';
  return !name || name.includes('/') ? name : `${namespace}/${name}`;
}

/** The attachments a pod asked for: its annotation is a JSON list, or names with commas. */
export function podAttachments(pod: PodLike): string[] {
  const raw = pod.metadata.annotations?.[POD_NETWORKS_ANNOTATION]?.trim() ?? '';
  const own = pod.metadata.namespace ?? '';
  if (!raw.startsWith('[')) {
    return raw
      .split(',')
      .map(r => attachmentRef(r, own))
      .filter(Boolean);
  }
  try {
    return (JSON.parse(raw) as { name?: string; namespace?: string }[])
      .map(n => attachmentRef(n?.name, n?.namespace || own))
      .filter(Boolean);
  } catch {
    return [];
  }
}

export function machineAttachments(vm: MachineLike): string[] {
  return (vm.spec?.template?.spec?.networks ?? [])
    .map(n => attachmentRef(n?.multus?.networkName, vm.metadata.namespace ?? ''))
    .filter(Boolean);
}

/** Something can be attached to the bridge: only then the pods and the VMs matter. */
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
  }
): BridgeUse {
  const on = lists.attachments.filter(n => attachmentBridges(n).includes(bridge));
  const through = new Set(on.map(fullName));
  const uses = (refs: string[]) => refs.some(r => through.has(r));
  return {
    networks: lists.networks
      .filter(n => n.spec?.bridge === bridge && !n.metadata.deletionTimestamp)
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
      .filter(p => uses(podAttachments(p)))
      .map(fullName)
      .sort(),
    unread: lists.unread ?? [],
  };
}

export function isInUse(u: BridgeUse): boolean {
  return u.networks.length + u.attachments.length + u.machines.length + u.pods.length > 0;
}

/** The operator holds the delete of the bridge: what it says uses it. */
export function heldMessage(bridge: NetworkBridgeObject): string | undefined {
  const c = bridge.status?.conditions?.find(
    x => x.type === CONDITION_IN_USE && x.status === 'True'
  );
  return c && bridge.metadata.deletionTimestamp
    ? c.message || 'Something uses the bridge.'
    : undefined;
}
