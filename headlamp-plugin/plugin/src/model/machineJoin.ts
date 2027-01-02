/*
 * A machine that waits in Cloister becomes a node of this cluster
 * (NodeJoinRequest with the form machine): what the form of the Add node
 * page offers for a Host, why it cannot become a control plane, what is wrong
 * with the answers, the request, and how far the machine of a request is. The rules are the ones of
 * k4all-operator (its CRD, machineHost, machineDisk and machineCard):
 * nothing is sent that it refuses at once.
 */

import { atLeast, CAPABILITY_RELEASE } from './capabilities';
import { FileAnswers, fileErrors, FileField, NO_ANSWERS, profileOf } from './nodeFile';
import {
  isOpen,
  JoinRole,
  NodeJoinMachine,
  NodeJoinRequestObject,
  SharedAddress,
} from './nodeJoin';
import { parseQuantity } from './nodeSettings';
import type { NodeLike } from './types';
import { CLOISTER_NAMESPACE, HostDisk, HostObject, isWaiting } from './waitingHosts';

/** The first release whose files Cloister can give to a machine. */
export const MACHINE_SINCE = CAPABILITY_RELEASE.machineJoin!;

/** no: the operator cannot. later: a node runs a release that a machine cannot be installed with. */
export type HereFrom = 'no' | 'later' | 'yes';

export function machineHere(served: boolean, releases: string[]): HereFrom {
  if (!served) {
    return 'no';
  }
  return releases.length > 0 && releases.every(r => atLeast(r, MACHINE_SINCE)) ? 'yes' : 'later';
}

/** How long a request is open. The operator keeps the end of it for the installation. */
export const MACHINE_TTLS = [
  { value: '2h', label: '2 hours' },
  { value: '3h', label: '3 hours' },
  { value: '8h', label: '8 hours' },
  { value: '24h', label: '24 hours' },
];
export const MACHINE_TTL = '3h';
/** The operator takes no other: a machine needs two hours, and a control plane has at most two. */
const CONTROL_TTL = '2h';

export const machineTtl = (role: JoinRole, chosen: string) =>
  role === 'control' ? CONTROL_TTL : chosen;

/** Why a machine that waits cannot be asked for; null when it can. */
export function whyNotHere(h: HostObject): string | null {
  if (!h.status?.start || !h.status.startedFrom) {
    return 'Cloister does not say how this machine started, so it cannot become a node of this cluster. Start it again from its boot media. If this stays, the Cloister of this cluster is too old: upgrade the cluster.';
  }
  return h.status.inventory?.disks?.length
    ? null
    : 'Cloister knows no disk of this machine, so it cannot become a node of this cluster.';
}

/** How a machine started, when that was not from a boot media in somebody's hands. */
export function networkStart(h: HostObject): string | null {
  switch (h.status?.startedFrom) {
    case undefined:
    case '':
    case 'Media':
      return null;
    case 'Network':
      return 'over the network';
    case 'Baseboard':
      return 'through its baseboard controller, which fetched the boot media over the network';
    default:
      return `in a way that this page does not know (${h.status!.startedFrom})`;
  }
}

/**
 * How a machine must have started to become a control plane: the operator's
 * rule (networkStartAllowed), and the one place for it on this page.
 */
const CONTROL_STARTS = ['Media'];

/** A pod of etcd in kube-system: what counts of it here. */
export interface EtcdPod {
  spec?: { nodeName?: string };
  status?: { conditions?: { type: string; status: string }[] };
}

export const isControlPlane = (n: NodeLike) =>
  'node-role.kubernetes.io/control-plane' in (n.metadata.labels ?? {});

/** The nodes whose member of etcd is not Ready, or not there; none when no node has one. */
export function etcdAway(pods: EtcdPod[], nodes: NodeLike[]): string[] {
  const members = pods.filter(p => p.spec?.nodeName);
  if (members.length === 0) {
    return [];
  }
  const ready = new Set(
    members
      .filter(p => p.status?.conditions?.some(c => c.type === 'Ready' && c.status === 'True'))
      .map(p => p.spec!.nodeName!)
  );
  const all = [
    ...members.map(p => p.spec!.nodeName!),
    ...nodes.filter(isControlPlane).map(n => n.metadata.name),
  ];
  return Array.from(new Set(all))
    .filter(n => !ready.has(n))
    .sort();
}

/** What the page knows of the cluster that would take a control plane. */
export interface ControlPlaneFacts {
  shared: SharedAddress;
  /** The phase of the ClusterUpgrade. */
  upgrade?: string;
  requests: NodeJoinRequestObject[];
  /** null: not known. */
  etcd: EtcdPod[] | null;
  nodes: NodeLike[];
}
export interface ControlPlaneNo {
  title: string;
  text: string;
  /** The text ends with the way to an address that the control planes share. */
  address?: boolean;
}

/**
 * All the reasons why this machine cannot become a control plane now; none when
 * it can, and when the page does not know: the operator looks at the same before
 * anything is erased. First what does not pass by itself.
 */
export function whyNoControlPlane(h: HostObject, f: ControlPlaneFacts): ControlPlaneNo[] {
  const title = 'This cluster cannot take another control plane';
  const reasons: ControlPlaneNo[] = [];
  if (f.shared === 'no') {
    reasons.push({
      title,
      text: 'Its API address belongs to one node. Control planes need an address that they share, from kube-vip or from a load balancer of your own.',
      address: true,
    });
  }
  if (!CONTROL_STARTS.includes(h.status?.startedFrom ?? '')) {
    reasons.push({
      title: 'This machine cannot become a control plane',
      text: `It started ${
        networkStart(h) ?? 'in a way that Cloister does not name'
      }. Nobody can tell whether somebody on the way changed what it runs, and a control plane gets the certificates of the cluster. Start it from a boot media that you made, downloaded and wrote yourself, or add it as a worker.`,
    });
  }
  const other = f.requests.find(r => r.spec.role === 'control' && isOpen(r));
  if (other) {
    reasons.push({
      title: `${title} now`,
      text: `The request ${other.metadata.name} for a control plane is open, and one joins at a time. Wait until it ends, or close it below.`,
    });
  }
  if (f.upgrade === 'Progressing' || f.upgrade === 'Paused') {
    reasons.push({
      title: `${title} now`,
      text: `An upgrade of the cluster is ${
        f.upgrade === 'Paused' ? 'paused' : 'under way'
      }. Add the control plane when it is over.`,
    });
  }
  const away = etcdAway(f.etcd ?? [], f.nodes);
  if (away.length > 0) {
    reasons.push({
      title: `${title} now`,
      text: `etcd, the database of the cluster, takes a new member only when all of its members are there, and the one on ${away.join(
        ', '
      )} is not Ready. If that node is gone for good, take it out of etcd and delete its Node.`,
    });
  }
  return reasons;
}

/** How many control planes there are with one more, and what that means. Nothing is refused for it. */
export function countWords(nodes: NodeLike[]): string {
  const now = nodes.filter(isControlPlane).length;
  if (now === 0) {
    return 'Have one control plane or three, not two: with two, the cluster stops each time one of them is away.';
  }
  const then = now + 1;
  const words = `The cluster has ${now} control plane${
    now === 1 ? '' : 's'
  } now, and ${then} with this one.`;
  if (then === 2) {
    return `${words} With two, it stops each time one of them is away: add a third one soon.`;
  }
  return then % 2 === 0
    ? `${words} ${then} bear the loss of no more than ${now} do: an odd number is better.`
    : words;
}

/** What became of the machine that a person looked at: it is another start, or it does not wait. */
export function changeOf(seen: HostObject, now: HostObject | null): 'gone' | 'again' | null {
  if (!now || now.metadata.uid !== seen.metadata.uid || !isWaiting(now)) {
    return 'gone';
  }
  return now.status?.start === seen.status?.start ? null : 'again';
}

const DISK_NAME = /^\/dev\/disk\/by-(id|path)\/[A-Za-z0-9][A-Za-z0-9+=@_.:-]*$/;
const BY_PATH = '/dev/disk/by-path/';

const namesOf = (d: HostDisk) => [d.byID, ...(d.aliases ?? [])].filter((n): n is string => !!n);

/** The operator's comparison: the same serial number, also none, and the same size. */
function looksLike(a: HostDisk, b: HostDisk): boolean {
  const [x, y] = [a, b].map(d => parseQuantity(String(d.size ?? '')) ?? String(d.size));
  return (a.serial ?? '') === (b.serial ?? '') && x === y;
}

export interface DiskChoice {
  disk: HostDisk;
  /** The name that leads to this disk and to no other; null: it has none. */
  path: string | null;
  /** Another disk looks the same: only its place tells them apart. */
  twin: boolean;
}

export function diskChoices(h: HostObject): DiskChoice[] {
  const disks = h.status?.inventory?.disks ?? [];
  return disks.map((disk, i) => {
    const others = disks.filter((_, j) => j !== i);
    const taken = new Set(others.flatMap(namesOf));
    const twin = others.some(o => looksLike(o, disk));
    const names = namesOf(disk).filter(
      n => DISK_NAME.test(n) && n.length <= 255 && !n.includes('..') && !taken.has(n)
    );
    const place = names.find(n => n.startsWith(BY_PATH));
    const name = twin ? place : names.find(n => !n.startsWith(BY_PATH)) ?? place;
    return { disk, path: name ?? null, twin };
  });
}

const MAC = /^[0-9A-Fa-f]{2}(:[0-9A-Fa-f]{2}){5}$/;
const CARD_NAME = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,14}$/;

/** The network cards that a fixed address can be for: by the MAC address, which stays. */
export function cardChoices(h: HostObject): { value: string; name: string; uplink: boolean }[] {
  const nics = h.status?.inventory?.nics ?? [];
  return nics
    .map(n => {
      const own = nics.filter(o => o.mac?.toLowerCase() === n.mac?.toLowerCase()).length === 1;
      return {
        value: own && MAC.test(n.mac ?? '') ? n.mac! : CARD_NAME.test(n.name) ? n.name : '',
        name: n.name,
        uplink: n.uplink === true,
      };
    })
    .filter(c => c.value);
}

/** The answers as they are given. disk is the path of a DiskChoice. */
export interface MachineAnswers extends FileAnswers {
  /** The value of a card, for a fixed address. */
  card: string;
  /** The box for a machine that started over the network. */
  trusted: boolean;
}
export type MachineField = FileField | 'card' | 'trusted';
export type MachineErrors = Partial<Record<MachineField, string>>;

/** What follows from the machine: its only disk, and the card through which it reached Cloister. */
export function answersFor(h: HostObject): Pick<MachineAnswers, 'disk' | 'card' | 'trusted'> {
  const disks = diskChoices(h);
  const cards = cardChoices(h);
  const card = cards.find(c => c.uplink) ?? (cards.length === 1 ? cards[0] : undefined);
  return {
    disk: (disks.length === 1 && disks[0].path) || '',
    card: card?.value ?? '',
    trusted: false,
  };
}

export const newAnswers = (h: HostObject): MachineAnswers => ({ ...NO_ANSWERS, ...answersFor(h) });

/** What is wrong, by field, in the order of the form; empty when the request can be sent. */
export function machineErrors(
  h: HostObject,
  a: MachineAnswers,
  nodes: NodeLike[] = []
): MachineErrors {
  const typed = fileErrors(a, nodes);
  const cards = cardChoices(h);
  const all: MachineErrors = {
    trusted: networkStart(h) && !a.trusted ? 'Without this the machine is refused.' : undefined,
    disk: diskChoices(h).some(c => c.path && c.path === a.disk)
      ? undefined
      : 'Choose the disk that k4all may erase.',
    name: typed.name,
    card:
      a.fixed && cards.length > 0 && !cards.some(c => c.value === a.card)
        ? 'Choose the network card that gets the address.'
        : undefined,
    address: typed.address,
    gateway: typed.gateway,
    dns: typed.dns,
    sshKeys: typed.sshKeys,
  };
  return Object.fromEntries(Object.entries(all).filter(([, text]) => !!text));
}

/** spec.machine of answers without an error. start and the disk are copies of what the Host says. */
export function machineOf(h: HostObject, a: MachineAnswers): NodeJoinMachine {
  const { name, network, user } = profileOf(a);
  const { disk } = diskChoices(h).find(c => c.path === a.disk)!;
  return {
    host: h.metadata.name,
    start: h.status!.start!,
    disk: {
      path: a.disk,
      ...(disk.serial ? { serial: disk.serial } : {}),
      size: String(disk.size),
    },
    ...(name ? { name } : {}),
    ...(network ? { network: { ...(a.card ? { interface: a.card } : {}), ...network } } : {}),
    user,
    ...(networkStart(h) && a.trusted ? { allowNetworkStart: true } : {}),
  };
}

/** The machine has the join data: from then on the disk is erased, and nobody can take it back. */
export const hasBegun = (r: NodeJoinRequestObject) => !!r.status?.machine?.fetchedAt;

/** Until when the machine can begin; undefined when it has begun, or when it is not known. */
export function beginsUntil(r: NodeJoinRequestObject): string | undefined {
  return r.status?.phase !== 'Ready' || hasBegun(r) ? undefined : r.status.machine?.beginBefore;
}

/** "Dell Inc. OptiPlex 7060, serial number S1": the machine itself, or nothing. */
export function machineWords(r: NodeJoinRequestObject): string {
  const m = r.status?.machine;
  const model = [m?.manufacturer, m?.product].filter(Boolean).join(' ');
  return [model, m?.serialNumber && `serial number ${m.serialNumber}`].filter(Boolean).join(', ');
}

/**
 * What to do after a request that ended without a node. The operator's
 * message has the reason. With a node in it, it is an alarm of its own, and
 * nothing is added to it.
 */
export function afterwards(r: NodeJoinRequestObject): string | null {
  const status = r.status;
  if (!r.spec.machine || !['Failed', 'Expired'].includes(status?.phase ?? '') || status?.nodeName) {
    return null;
  }
  if (status?.machine?.installedAt) {
    return `To use the machine again, delete it in Cloister first (kubectl -n ${CLOISTER_NAMESPACE} delete host ${r.spec.machine.host}), and then start it from its boot media.`;
  }
  if (!hasBegun(r)) {
    return 'Nothing on the machine was erased. When it waits on this page, you can make it a node again.';
  }
  // The installer can stop before it writes, for a registry that it does not
  // reach for one: then the message says that nothing was erased.
  const written = (status?.message ?? '').includes('Nothing was erased')
    ? ''
    : 'The disk can be partly written. ';
  return `${written}Start the machine from its boot media again: when it waits on this page, you can make it a node once more.`;
}
