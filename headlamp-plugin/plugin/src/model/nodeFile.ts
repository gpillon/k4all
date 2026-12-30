/*
 * The file for a new machine (NodeJoinRequest with the form profile): a join
 * volume, with which a k4all ISO installs the machine and joins it, and asks
 * nothing. This file says when the page offers it, checks what the admin
 * typed with the rules of the operator (checkProfile and the CRD of
 * k4all-operator) before a request is made, and reads the volume out of the
 * Secret. The format is k4all's: docs/join-volume.md.
 */

import { atLeast } from './capabilities';
import { findCondition } from './health';
import type { NodeJoinRequestObject } from './nodeJoin';
import type { NodeLike } from './types';

/** The first release whose ISO reads the file. The one place that says it. */
export const FILE_SINCE = 'v2.8.6';
export const FILE_DOCS_URL = 'https://github.com/gpillon/k4all/blob/main/docs/join-volume.md';
/** Any ISO takes the file. This one erases nothing when it does not find it. */
export const FILE_ISO = 'k4all-attended';

export interface NodeProfile {
  /** Without it the installer makes one. */
  name?: string;
  /** The disk that is erased. */
  disk: string;
  /** Without it, DHCP. */
  network?: NodeNetwork;
  user: { sshKeys: string[] };
}

export interface NodeNetwork {
  /** The card, by its name or its MAC address. */
  interface?: string;
  address: string;
  gateway: string;
  dns: string[];
}

/** The answers as they are typed. */
export interface FileAnswers {
  name: string;
  disk: string;
  fixed: boolean;
  address: string;
  gateway: string;
  dns: string;
  sshKeys: string;
}
export type FileField = Exclude<keyof FileAnswers, 'fixed'>;
export type FileErrors = Partial<Record<FileField, string>>;

export const NO_ANSWERS: FileAnswers = {
  name: '',
  disk: '',
  fixed: false,
  address: '',
  gateway: '',
  dns: '',
  sshKeys: '',
};

/**
 * Whether the page offers the file: the kind has the fields for it, and
 * every node runs a release whose ISO reads it.
 */
export function fileWorks(served: boolean, releases: string[]): boolean {
  return served && releases.length > 0 && releases.every(r => atLeast(r, FILE_SINCE));
}

/** Whether a NodeJoinRequest of this CustomResourceDefinition can have a profile, or a machine. */
export function servesForm(crd: unknown, form: 'profile' | 'machine'): boolean {
  type Schema = { properties?: Record<string, Schema> };
  const versions = (crd as { spec?: { versions?: unknown } } | null)?.spec?.versions;
  return (
    Array.isArray(versions) &&
    versions.some(
      (v: { name?: string; schema?: { openAPIV3Schema?: Schema } }) =>
        v?.name === 'v1alpha1' && !!v.schema?.openAPIV3Schema?.properties?.spec?.properties?.[form]
    )
  );
}

/**
 * Whether a machine of Cloister can also become a control plane. An operator
 * that cannot do it has a rule in the kind that such a machine is a worker.
 */
export function servesMachineControl(crd: unknown): boolean {
  type Schema = {
    properties?: { spec?: { 'x-kubernetes-validations'?: { rule?: string }[] } };
  };
  const versions = (
    crd as {
      spec?: { versions?: { name?: string; schema?: { openAPIV3Schema?: Schema } }[] };
    } | null
  )?.spec?.versions;
  if (!servesForm(crd, 'machine')) {
    return false;
  }
  const rules =
    versions?.find(v => v.name === 'v1alpha1')?.schema?.openAPIV3Schema?.properties?.spec?.[
      'x-kubernetes-validations'
    ] ?? [];
  return (
    rules.length > 0 &&
    !rules.some(
      ({ rule = '' }) => rule.includes("self.form != 'machine'") && rule.includes("'worker'")
    )
  );
}

const NAME = /^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)*$/;
const DISK = /^\/dev\/[A-Za-z0-9][A-Za-z0-9/_.:+=@-]*$/;
const KEY = /^((ssh|ecdsa|sk-ssh|sk-ecdsa)-[A-Za-z0-9@.-]+ [A-Za-z0-9+/]+={0,3})( (.*))?$/;
const KEY_COMMENT = /^[A-Za-z0-9@._+:/ -]*$/;

/** An IPv4 address as a number; null when it is none. */
function ipv4(text: string): number | null {
  const parts = text.split('.');
  return parts.length === 4 && parts.every(p => /^(0|[1-9]\d{0,2})$/.test(p) && Number(p) < 256)
    ? parts.reduce((n, p) => n * 256 + Number(p), 0)
    : null;
}

interface Network {
  ip: number;
  first: number;
  last: number;
}

/** An address with its prefix, 1 to 30. */
function network(text: string): Network | null {
  const [address, prefix, ...more] = text.split('/');
  const ip = ipv4(address);
  if (ip === null || more.length > 0 || !/^([1-9]|[12]\d|30)$/.test(prefix ?? '')) {
    return null;
  }
  const size = 2 ** (32 - Number(prefix));
  const first = ip - (ip % size);
  return { ip, first, last: first + size - 1 };
}

/** The first and the last address of a network belong to no machine. */
const isHostOf = (n: Network, ip: number) => ip > n.first && ip < n.last;

const servers = (dns: string) => dns.split(/[\s,;]+/).filter(Boolean);

/** The keys, one a line. A comment that the operator refuses is left out: it is only a note. */
function keyLines(text: string): string[] {
  return text
    .split('\n')
    .map(line => line.trim().replace(/\s+/g, ' '))
    .filter(Boolean)
    .map(line => {
      const m = KEY.exec(line);
      return m && m[4] !== undefined && !KEY_COMMENT.test(m[4]) ? m[1] : line;
    });
}

function nameError(name: string): string | undefined {
  if (name.startsWith('localhost')) {
    return 'Every machine calls itself localhost. Take another name.';
  }
  return !name || (name.length <= 63 && NAME.test(name))
    ? undefined
    : 'Only small letters, digits, "-" and ".", at most 63, and a letter or a digit at the start and at the end.';
}

function diskError(disk: string): string | undefined {
  if (!disk) {
    return 'Say which disk k4all may erase.';
  }
  return DISK.test(disk) && disk.length <= 255 && !disk.includes('..')
    ? undefined
    : 'This is not the path of a disk. It begins with /dev/, such as /dev/sda.';
}

function keysError(text: string): string | undefined {
  if (/PRIVATE KEY/.test(text)) {
    return 'This is a private key: show it to nobody. Paste the public one, from the file that ends in .pub.';
  }
  const keys = keyLines(text);
  if (keys.length === 0) {
    return 'Without a key nobody can log in to the new machine.';
  }
  if (keys.length > 10) {
    return 'At most 10 keys.';
  }
  return keys.every(k => KEY.test(k) && k.length <= 2048)
    ? undefined
    : 'This is not a public SSH key. It is one line, such as: ssh-ed25519 AAAA... you@laptop';
}

function networkErrors(a: FileAnswers): FileErrors {
  const errors: FileErrors = {};
  const net = network(a.address.trim());
  if (!net) {
    errors.address = 'An IPv4 address with its prefix, such as 192.0.2.20/24.';
  } else if (!isHostOf(net, net.ip)) {
    errors.address =
      'No machine can have this address: it is the first or the last of its network.';
  }
  const gateway = ipv4(a.gateway.trim());
  if (gateway === null) {
    errors.gateway = 'An IPv4 address, such as 192.0.2.1.';
  } else if (net && gateway === net.ip) {
    errors.gateway = 'This is the address of the new machine itself.';
  } else if (net && !isHostOf(net, gateway)) {
    errors.gateway = 'The gateway has to be in the network of the address.';
  }
  const dns = servers(a.dns);
  if (dns.length === 0) {
    errors.dns = 'The machine needs a DNS server. Often it is the gateway.';
  } else if (dns.length > 3) {
    errors.dns = 'At most 3 servers.';
  } else if (dns.some(s => ipv4(s) === null)) {
    errors.dns = 'Only IPv4 addresses, with a comma or a space between them.';
  }
  return errors;
}

/**
 * Whether a node has the name already. The operator refuses the name of a
 * Ready one (nameTaken); one that is not Ready can be this machine, which is
 * installed again.
 */
export function nameUse(name: string, nodes: NodeLike[]): 'ready' | 'notReady' | null {
  const node = nodes.find(n => n.metadata.name === name);
  if (!node) {
    return null;
  }
  return findCondition(node.status?.conditions, 'Ready')?.status === 'True' ? 'ready' : 'notReady';
}

/** What is wrong, by field, in the order of the page; empty when a request can be made. */
export function fileErrors(a: FileAnswers, nodes: NodeLike[] = []): FileErrors {
  const name = a.name.trim();
  const all: FileErrors = {
    name:
      nameError(name) ||
      (nameUse(name, nodes) === 'ready'
        ? `The cluster has a node ${name} already, and it is Ready: choose another name.`
        : undefined),
    disk: diskError(a.disk.trim()),
    ...(a.fixed ? networkErrors(a) : {}),
    sshKeys: keysError(a.sshKeys),
  };
  return Object.fromEntries(Object.entries(all).filter(([, text]) => !!text));
}

/** The profile of answers without an error. */
export function profileOf(a: FileAnswers): NodeProfile {
  const name = a.name.trim();
  return {
    ...(name ? { name } : {}),
    disk: a.disk.trim(),
    ...(a.fixed
      ? {
          network: {
            address: a.address.trim(),
            gateway: a.gateway.trim(),
            dns: servers(a.dns),
          },
        }
      : {}),
    user: { sshKeys: keyLines(a.sshKeys) },
  };
}

/** Whether the request makes a file, and not only a code. */
export function hasFile(r: NodeJoinRequestObject): boolean {
  return r.spec.form === 'profile';
}

/** What the join of a request opens with, in the words of the page. A machine gets it by itself. */
export const keyOf = (r: NodeJoinRequestObject) =>
  hasFile(r) ? 'file' : r.spec.machine ? 'request' : 'code';

/** The name of the file on the admin's computer: it names the node, or the request. */
export function fileName(r: NodeJoinRequestObject): string {
  return r.spec.profile?.name ? `join-${r.spec.profile.name}.iso` : `${r.metadata.name}.iso`;
}

/**
 * The release of the ISO for an open file. The operator wrote it into the
 * file, and says it in its message; an upgrade of the nodes after that
 * changes neither. null: not known, the message of the page says it so.
 */
export function fileRelease(r: NodeJoinRequestObject, releases: string[]): string | null {
  const said = /\bISO of k4all (v\d+\.\d+\.\d+(-[0-9A-Za-z.-]+)?)/.exec(r.status?.message ?? '');
  return said?.[1] ?? (releases.length === 1 ? releases[0] : null);
}

const DESCRIPTOR = 16 * 2048;

/**
 * The volume of a Secret's data. Anything but an ISO 9660 image with the
 * label that the installer looks for is refused, and the error does not
 * repeat what was read.
 */
export function decodeVolume(data: string | undefined): Uint8Array {
  let raw = '';
  try {
    raw = atob(data ?? '');
  } catch {
    // no base64: the same answer as an empty one
  }
  if (
    raw.slice(DESCRIPTOR + 1, DESCRIPTOR + 6) !== 'CD001' ||
    raw.slice(DESCRIPTOR + 40, DESCRIPTOR + 72).trim() !== 'K4ALLNODE'
  ) {
    throw new Error('The Secret has no file that a new machine can use.');
  }
  return Uint8Array.from(raw, c => c.charCodeAt(0));
}
