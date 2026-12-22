/*
 * The rules the bridge and network forms share: names.
 */

import { bridgeNameError, networkNameError } from './networkFields';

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
