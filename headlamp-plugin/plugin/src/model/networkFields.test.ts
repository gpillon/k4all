/*
 * What the forms of the Network page share: names, and lists typed as text.
 */

import { bridgeNameError, networkNameError, splitList } from './networkFields';

describe('names', () => {
  it('takes bridge names that are Kubernetes names and Linux interfaces', () => {
    for (const ok of ['br0', 'br-data', 'vmbr1', 'a', 'fifteen-chars-x']) {
      expect([ok, bridgeNameError(ok)]).toEqual([ok, null]);
    }
    expect(bridgeNameError('')).toMatch(/Give the bridge a name/);
    expect(bridgeNameError('sixteen-chars-xx')).toMatch(/at most 15 characters/);
    for (const bad of ['Br0', '0br', 'br_0', 'br.0', 'br-', 'br 0', 'br/0']) {
      expect([bad, bridgeNameError(bad) !== null]).toEqual([bad, true]);
    }
  });

  it('takes network names that are DNS labels', () => {
    expect(networkNameError('storage')).toBeNull();
    expect(networkNameError('vm-30')).toBeNull();
    expect(networkNameError('')).toMatch(/Give the network a name/);
    expect(networkNameError('Storage')).not.toBeNull();
    expect(networkNameError('a'.repeat(64))).toMatch(/at most 63/);
  });
});

describe('lists typed as text', () => {
  it('splits on commas and white space, each item once, in the order typed', () => {
    expect(splitList('10.0.0.0/24, 10.0.1.0/24\n 10.0.0.0/24  ns-a,,ns-b')).toEqual([
      '10.0.0.0/24',
      '10.0.1.0/24',
      'ns-a',
      'ns-b',
    ]);
    expect(splitList('  ,  ')).toEqual([]);
  });
});
