import {
  atLeast,
  capabilities,
  capabilitiesOf,
  CAPABILITY_SINCE,
  capabilityNote,
  operatorVersion,
} from './capabilities';
import { releaseManifest, releaseManifestNginx, releaseManifestV240 } from './fixtures';

describe('operator capabilities', () => {
  it('reads the installed operator version, then the version the release asks for', () => {
    expect(operatorVersion(releaseManifestNginx())).toBe('v0.5.0');
    const rm = releaseManifestNginx();
    delete rm.status!.components!['k4all-operator'];
    rm.spec!.components!['k4all-operator'].version = 'v0.6.1';
    expect(operatorVersion(rm)).toBe('v0.6.1');
    rm.spec!.components!['k4all-operator'].version = 'latest';
    expect(operatorVersion(rm)).toBeNull();
    expect(operatorVersion(null)).toBeNull();
  });

  it('compares versions; unknown means no capability', () => {
    expect(atLeast('v0.4.0', 'v0.4.0')).toBe(true);
    expect(atLeast('0.10.0', 'v0.5.0')).toBe(true);
    expect(atLeast('v0.4.9', 'v0.5.0')).toBe(false);
    expect(atLeast(null, 'v0.4.0')).toBe(false);
    expect(atLeast('main', 'v0.4.0')).toBe(false);
  });

  it('gives a pre-release of X.Y.Z the capabilities of X.Y.Z', () => {
    // A test build runs the release candidate of the operator its release pins.
    expect(atLeast('v0.6.0-rc.1', 'v0.6.0')).toBe(true);
    expect(atLeast('v0.6.0-rc.10', 'v0.6.0')).toBe(true);
    expect(atLeast('0.6.0-alpha.2', 'v0.6.0')).toBe(true);
    expect(atLeast('v0.6.0-rc.1+build.7', 'v0.6.0')).toBe(true);
    expect(atLeast('v0.6.1-rc.1', 'v0.6.0')).toBe(true);
    // Only the core version counts: a pre-release of an older release stays older.
    expect(atLeast('v0.5.99-rc.1', 'v0.6.0')).toBe(false);
    expect(atLeast('v0.5.7-rc.1', 'v0.6.0')).toBe(false);

    const rm = releaseManifestNginx();
    rm.status!.components!['k4all-operator'].installedVersion = 'v0.6.0-rc.1';
    expect(capabilities(rm)).toMatchObject({
      operatorVersion: 'v0.6.0-rc.1',
      virtSettings: true,
      nodeSettings: true,
      rookStorage: true,
      activeCNI: false,
    });
  });

  it('gates ClusterUpgrade on v0.4.0', () => {
    expect(capabilities(releaseManifest())).toMatchObject({
      operatorVersion: 'v0.3.0',
      clusterUpgrade: false,
    });
    expect(capabilities(releaseManifestV240())).toMatchObject({
      operatorVersion: 'v0.5.0',
      clusterUpgrade: true,
    });
  });

  it('opens no change of the CNI or of the main bridge by the version of the operator', () => {
    // Both gates stood at v0.8.0, and that operator refuses the two changes
    // (gpillon/k4all#127). The CNI switch shows itself by status.cniSwitch,
    // the main bridge is on the Network page: no version may open them.
    expect(Object.keys(CAPABILITY_SINCE)).not.toContain('cniSwitch');
    expect(Object.keys(CAPABILITY_SINCE)).not.toContain('ovsBridgeToggle');
  });

  it('reads status.activeCNI as what runs from v0.8.0, release candidates included', () => {
    expect(capabilitiesOf('v0.7.5').activeCNI).toBe(false);
    expect(capabilitiesOf('v0.8.0-rc.1').activeCNI).toBe(true);
    expect(capabilitiesOf('v0.8.0').activeCNI).toBe(true);
    expect(capabilitiesOf(null).activeCNI).toBe(false);
  });

  it('has the node network from v0.7.5', () => {
    expect(capabilitiesOf('v0.7.5').nodeNetwork).toBe(true);
    expect(capabilitiesOf('v0.7.4').nodeNetwork).toBe(false);
    expect(capabilityNote('nodeNetwork')).toBe('coming with k4all-operator v0.7.5 (k4all v2.7.7)');
  });

  it('has the k4all v2.7.0 settings from v0.6.0', () => {
    for (const v of ['v0.5.7', 'v0.5.99', 'v0.5.99-rc.1']) {
      expect(capabilitiesOf(v)).toMatchObject({
        virtSettings: false,
        nodeSettings: false,
        rookStorage: false,
      });
    }
    // v0.6.0-rc.1 is the operator of the v2.7.0 test builds: its CRD has the fields
    for (const v of ['v0.6.0-rc.1', 'v0.6.0']) {
      expect(capabilitiesOf(v)).toMatchObject({
        operatorVersion: v,
        virtSettings: true,
        nodeSettings: true,
        rookStorage: true,
      });
    }
    expect(capabilitiesOf(null).nodeSettings).toBe(false);
    expect(capabilityNote('nodeSettings')).toBe('coming with k4all-operator v0.6.0 (k4all v2.7.0)');
  });

  it('has the virtualization uninstall guard from v0.5.7 (k4all v2.6.6)', () => {
    // v0.5.6 was published without it: virt off still deletes KubeVirt and CDI
    expect(capabilitiesOf('v0.5.6').virtUninstallGuard).toBe(false);
    expect(capabilitiesOf('v0.5.7').virtUninstallGuard).toBe(true);
    expect(capabilitiesOf('v0.5.7-rc.1').virtUninstallGuard).toBe(true);
    expect(capabilityNote('virtUninstallGuard')).toBe(
      'coming with k4all-operator v0.5.7 (k4all v2.6.6)'
    );
  });

  it('retries one failed fix by its record from v0.7.1 (k4all v2.7.3)', () => {
    // gpillon/k4all-operator#100: v0.7.0 has only the wide retry annotation
    expect(capabilitiesOf('v0.7.0').retryRemediation).toBe(false);
    expect(capabilitiesOf('v0.7.1-rc.1').retryRemediation).toBe(true);
    expect(capabilitiesOf('v0.7.1').retryRemediation).toBe(true);
    expect(capabilityNote('retryRemediation')).toBe(
      'coming with k4all-operator v0.7.1 (k4all v2.7.3)'
    );
  });

  it('counts an Accept against a fix in auto from v0.8.3', () => {
    // gpillon/k4all-operator#231: before, the fix was applied all the same
    expect(capabilitiesOf('v0.8.2').acceptStopsAuto).toBe(false);
    expect(capabilitiesOf('v0.8.3').acceptStopsAuto).toBe(true);
    expect(capabilitiesOf(null).acceptStopsAuto).toBe(false);
  });

  it('knows cluster patches from v0.8.0, release candidates included (k4all v2.8.0)', () => {
    expect(capabilitiesOf('v0.7.5').clusterPatches).toBe(false);
    expect(capabilitiesOf('v0.7.6-rc.1').clusterPatches).toBe(false);
    expect(capabilitiesOf('v0.8.0-rc.1').clusterPatches).toBe(true);
    expect(capabilitiesOf('v0.8.0').clusterPatches).toBe(true);
    expect(capabilitiesOf(null).clusterPatches).toBe(false);
    expect(capabilityNote('clusterPatches')).toBe(
      'coming with k4all-operator v0.8.0 (k4all v2.8.0)'
    );
  });

  it('names the operator (and k4all release) that brings a capability', () => {
    expect(capabilityNote('clusterUpgrade')).toBe(
      'coming with k4all-operator v0.4.0 (k4all v2.4.0)'
    );
  });
});
