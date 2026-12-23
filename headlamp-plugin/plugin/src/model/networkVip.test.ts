/*
 * The cluster's API address when a control plane's main address moves: the
 * operator's rule, the form's refusal, and the lines of the review.
 */

import { Risk, RISK_LINE } from './networkRisk';
import { vipNotices, vipOutcome, vipRefusal } from './networkVip';

const KUBEVIP = { type: 'kubevip', apiControlEndpoint: '192.168.1.100' };
const kinds = { 'node-1': 'bootstrap', 'node-2': 'control', 'node-3': 'worker' };

function risk(onto: string[], back: string[] = []): Risk {
  return {
    risky: true,
    line: RISK_LINE,
    movesNodeAddress: onto.length > 0,
    addressMoves: [...onto, ...back],
    addressBack: back,
  };
}

describe('vipOutcome', () => {
  it('is nothing without a VIP, on a worker, or off the main interface', () => {
    expect(vipOutcome(undefined, 'control', 'defaultRoute').kind).toBe('none');
    expect(vipOutcome({}, 'control', 'defaultRoute').kind).toBe('none');
    expect(vipOutcome({ type: 'none' }, 'bootstrap', 'defaultRoute').kind).toBe('none');
    expect(vipOutcome({ type: 'kubevip' }, 'control', 'defaultRoute').kind).toBe('none');
    for (const ha of [KUBEVIP, { type: 'keepalived' }]) {
      expect(vipOutcome(ha, 'worker', 'defaultRoute').kind).toBe('none');
      expect(vipOutcome(ha, undefined, 'defaultRoute').kind).toBe('none');
      expect(vipOutcome(ha, 'control', 'interfaces').kind).toBe('none');
      expect(vipOutcome(ha, 'control', 'none').kind).toBe('none');
    }
  });

  it('moves with kube-vip on the automatic interface', () => {
    for (const ha of [
      KUBEVIP,
      { ...KUBEVIP, interface: '' },
      { ...KUBEVIP, interface: 'auto' },
    ]) {
      expect(vipOutcome(ha, 'bootstrap', 'defaultRoute')).toEqual({ kind: 'moves' });
      expect(vipOutcome(ha, 'control', 'defaultRoute')).toEqual({ kind: 'moves' });
    }
  });

  it('is refused with an interface set by hand, or keepalived, and says the way forward', () => {
    expect(
      vipOutcome({ ...KUBEVIP, interface: 'ens18' }, 'control', 'defaultRoute')
    ).toMatchObject({
      kind: 'refused',
      why: expect.stringContaining('on ens18, set by hand'),
      instead: expect.stringMatching(/^Use free NICs .* first set cluster\.ha\.interface to auto/),
    });
    for (const iface of [undefined, 'auto', 'ens18']) {
      expect(
        vipOutcome({ type: 'keepalived', interface: iface }, 'control', 'defaultRoute')
      ).toMatchObject({
        kind: 'refused',
        why: expect.stringContaining('keepalived'),
        instead: expect.stringMatching(/^Use free NICs .* worker nodes only\.$/),
      });
    }
  });
});

describe('in the form', () => {
  it('is an error that names the control planes, and marks their rows', () => {
    const r = vipRefusal(risk(['node-1', 'node-2', 'node-3']), { type: 'keepalived' }, kinds)!;
    expect(r.issue).toMatchObject({ field: 'uplink', severity: 'error' });
    expect(r.issue.message).toBe(
      'k4all-operator refuses the main interface of node-1 and node-2 (control planes): keepalived holds the API address on an interface written once, at installation, and k4all cannot move it. Use free NICs for the bridge instead, or put it on worker nodes only.'
    );
    expect(Object.keys(r.rows)).toEqual(['node-1', 'node-2']);
  });

  it('is nothing where the address follows, stays, or only leaves the bridge', () => {
    expect(vipRefusal(risk(['node-1']), KUBEVIP, kinds)).toBeUndefined();
    expect(vipRefusal(risk(['node-3']), { type: 'keepalived' }, kinds)).toBeUndefined();
    expect(vipRefusal(risk([]), { type: 'keepalived' }, kinds)).toBeUndefined();
    expect(vipRefusal(risk([], ['node-1']), { type: 'keepalived' }, kinds)).toBeUndefined();
  });
});

describe('in the review', () => {
  it('says, by name, where k4all moves the API address', () => {
    expect(vipNotices(risk(['node-1', 'node-2', 'node-3']), KUBEVIP, kinds)).toEqual([
      {
        severity: 'info',
        text: 'On node-1 and node-2 (control planes) k4all moves the API address to the bridge, with the main address, one control plane at a time.',
      },
    ]);
    // A bridge that goes from one control plane to another.
    expect(
      vipNotices(risk(['node-1'], ['node-2']), KUBEVIP, kinds).map(n => n.text)
    ).toEqual([
      'On node-1 (control plane) k4all moves the API address to the bridge, with the main address.',
      'On node-2 (control plane) k4all moves the API address off the bridge, back to the interface that gets the main address.',
    ]);
  });

  it('warns when the main address leaves a bridge and k4all cannot move the API address', () => {
    const [n, ...more] = vipNotices(risk([], ['node-1']), { type: 'keepalived' }, kinds);
    expect(more).toEqual([]);
    expect(n.severity).toBe('warning');
    expect(n.text).toMatch(
      /^On node-1 \(control plane\) .* only if the API address is on that NIC already: keepalived/
    );
    expect(n.text).toMatch(/leaves the node as it is, and says there what to change\.$/);
  });

  it('says nothing without a VIP, on workers, or when no main address moves', () => {
    expect(vipNotices(risk(['node-1']), { type: 'none' }, kinds)).toEqual([]);
    expect(vipNotices(risk(['node-1']), undefined, kinds)).toEqual([]);
    expect(vipNotices(risk(['node-3']), KUBEVIP, kinds)).toEqual([]);
    expect(vipNotices(risk([]), KUBEVIP, kinds)).toEqual([]);
  });
});
