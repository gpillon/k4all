/*
 * A machine that waits in Cloister becomes a worker of this cluster
 * (NodeJoinRequest with the form machine): what the form of the Add node
 * page offers for a Host, what is wrong with the answers, the request, and
 * how far the machine of a request is. The rules are the ones of
 * k4all-operator (its CRD, machineHost, machineDisk and machineCard):
 * nothing is sent that it refuses at once.
 */

import { atLeast, CAPABILITY_RELEASE } from './capabilities';
import { FileAnswers, fileErrors, FileField, NO_ANSWERS, profileOf } from './nodeFile';
import type { NodeJoinMachine, NodeJoinRequestObject } from './nodeJoin';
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
  return hasBegun(r)
    ? 'The disk can be partly written. Start the machine from its boot media again: when it waits on this page, you can make it a node once more.'
    : 'Nothing on the machine was erased. When it waits on this page, you can make it a node again.';
}
