/*
 * What the forms of the Network page share: the rules for the names of
 * bridges and networks, the numbers and lists they read, and the MTU bounds.
 */

// ------------------------------------------------------------------ names

export const DNS_LABEL = /^[a-z0-9]([-a-z0-9]*[a-z0-9])?$/;
/** Lowercase, starts with a letter: valid as a Kubernetes name and as a Linux interface. */
const BRIDGE_NAME = /^[a-z]([-a-z0-9]*[a-z0-9])?$/;

export const BRIDGE_NAME_MAX = 15;

/** Why a bridge name cannot be used; null when it can. */
export function bridgeNameError(name: string): string | null {
  if (!name) {
    return 'Give the bridge a name.';
  }
  if (name.length > BRIDGE_NAME_MAX) {
    return `A bridge name has at most ${BRIDGE_NAME_MAX} characters: it is also the interface name on the nodes.`;
  }
  if (!BRIDGE_NAME.test(name)) {
    return 'Use lowercase letters, digits and "-"; start with a letter and end with a letter or a digit.';
  }
  return null;
}

/** Why a network name cannot be used; null when it can. */
export function networkNameError(name: string): string | null {
  if (!name) {
    return 'Give the network a name.';
  }
  if (name.length > 63) {
    return 'A network name has at most 63 characters.';
  }
  if (!DNS_LABEL.test(name)) {
    return 'Use lowercase letters, digits and "-"; start and end with a letter or a digit.';
  }
  return null;
}

export function intIn(text: string, min: number, max: number): number | null {
  if (!/^\d+$/.test(text.trim())) {
    return null;
  }
  const n = Number(text.trim());
  return n >= min && n <= max ? n : null;
}

/**
 * A list typed as text, split on commas and white space: "a, b c" is
 * [a, b, c], each once, in the order typed.
 */
export function splitList(text: string): string[] {
  return [
    ...new Set(
      text
        .split(/[\s,]+/)
        .map(s => s.trim())
        .filter(Boolean)
    ),
  ];
}

export const MTU_MIN = 576;
export const MTU_MAX = 9216;
