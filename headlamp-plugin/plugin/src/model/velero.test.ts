/*
 * Velero backups (features.velero): the node agent, the volume method and
 * the backup lifetime as the draft writes them (never an empty velero: {}),
 * the rules the operator's CEL enforces, VeleroReady in words, Cellar's
 * route, and what the review says.
 */

import { capabilitiesOf } from './capabilities';
import { describeChanges, featureOffConsequence, needsAcknowledgement } from './changes';
import { componentActivation } from './components';
import { clusterConfigV270, releaseManifestVelero } from './fixtures';
import { setIn } from './objects';
import { Draft } from './settings';
import { ClusterConfigSpec, VeleroConfig } from './types';
import {
  cellarURL,
  effectiveVolumeMethod,
  formatBackupTTL,
  formatLifetime,
  nodeAgentOn,
  parseGoDuration,
  setBackupTTL,
  setNodeAgent,
  setVolumeMethod,
  veleroIssues,
  veleroReadyView,
  volumeMethodChoice,
} from './velero';

const withVelero = (velero: VeleroConfig | undefined): Draft =>
  setIn(clusterConfigV270().spec!, ['features', 'velero'], velero);

const NEW = capabilitiesOf('v0.7.3');

describe('the node agent (features.velero.nodeAgent, absent = on)', () => {
  it('is on unless false', () => {
    expect(nodeAgentOn(withVelero(undefined))).toBe(true);
    expect(nodeAgentOn(withVelero({ enabled: true }))).toBe(true);
    expect(nodeAgentOn(withVelero({ enabled: true, nodeAgent: true }))).toBe(true);
    expect(nodeAgentOn(withVelero({ enabled: true, nodeAgent: false }))).toBe(false);
  });

  it('writes off as false, and on back to absent unless the saved spec says true', () => {
    const base = withVelero({ enabled: true });
    const off = setNodeAgent(base, base, false);
    expect(off.features?.velero).toEqual({ enabled: true, nodeAgent: false });
    expect(setNodeAgent(off, base, true).features?.velero).toEqual({ enabled: true });
    const savedTrue = withVelero({ enabled: true, nodeAgent: true });
    expect(
      setNodeAgent(setNodeAgent(savedTrue, savedTrue, false), savedTrue, true).features?.velero
    ).toEqual({ enabled: true, nodeAgent: true });
  });

  it('never leaves velero: {} behind', () => {
    const base = withVelero({ nodeAgent: false });
    expect(setNodeAgent(base, base, true).features).not.toHaveProperty('velero');
  });
});

describe('the volume method (features.velero.defaults.volumeMethod)', () => {
  it('defaults to Snapshot, then copy with the node agent, Snapshot only without it', () => {
    expect(volumeMethodChoice(withVelero({ enabled: true }))).toBe('default');
    expect(effectiveVolumeMethod(withVelero({ enabled: true }))).toBe('SnapshotAndCopy');
    expect(effectiveVolumeMethod(withVelero({ enabled: true, nodeAgent: false }))).toBe('Snapshot');
    expect(
      effectiveVolumeMethod(withVelero({ enabled: true, defaults: { volumeMethod: 'FileCopy' } }))
    ).toBe('FileCopy');
  });

  it('writes a method, and the default as absent (no empty defaults left)', () => {
    const base = withVelero({ enabled: true });
    const set = setVolumeMethod(base, 'Snapshot');
    expect(set.features?.velero).toEqual({ enabled: true, defaults: { volumeMethod: 'Snapshot' } });
    expect(setVolumeMethod(set, 'default').features?.velero).toEqual({ enabled: true });
  });

  it('refuses a method that copies data without the node agent, as the CEL rule does', () => {
    for (const volumeMethod of ['SnapshotAndCopy', 'FileCopy']) {
      const issues = veleroIssues(
        withVelero({ enabled: true, nodeAgent: false, defaults: { volumeMethod } })
      );
      expect(issues.map(i => [i.field, i.severity])).toEqual([['veleroVolumeMethod', 'error']]);
      expect(issues[0].message).toMatch(/needs the node agent/);
    }
    expect(
      veleroIssues(
        withVelero({ enabled: true, nodeAgent: false, defaults: { volumeMethod: 'Snapshot' } })
      )
    ).toEqual([]);
    // absent: Snapshot without the node agent, nothing to refuse
    expect(veleroIssues(withVelero({ enabled: true, nodeAgent: false }))).toEqual([]);
    expect(veleroIssues(withVelero(undefined))).toEqual([]);
  });

  it('refuses a value the API does not know', () => {
    const issues = veleroIssues(withVelero({ enabled: true, defaults: { volumeMethod: 'Copy' } }));
    expect(issues).toEqual([
      {
        field: 'veleroVolumeMethod',
        severity: 'error',
        message: '"Copy" is not a volume method: SnapshotAndCopy, Snapshot or FileCopy.',
      },
    ]);
  });
});

describe('the backup lifetime (features.velero.defaults.backupTTL, a Go duration)', () => {
  it('parses what Go parses, and nothing else', () => {
    expect(parseGoDuration('720h')).toBe(720 * 3_600_000);
    expect(parseGoDuration('1h30m')).toBe(90 * 60_000);
    expect(parseGoDuration('1.5h')).toBe(90 * 60_000);
    expect(parseGoDuration('90s')).toBe(90_000);
    expect(parseGoDuration('0')).toBe(0);
    expect(parseGoDuration(' 168h ')).toBe(168 * 3_600_000);
    for (const bad of ['30d', '720', 'h', '1h 30m', '', '-', 'abc', '1w']) {
      expect([bad, parseGoDuration(bad)]).toEqual([bad, null]);
    }
  });

  it('reads in words', () => {
    expect(formatLifetime(parseGoDuration('720h')!)).toBe('30 days');
    expect(formatLifetime(parseGoDuration('168h')!)).toBe('1 week');
    expect(formatLifetime(parseGoDuration('336h')!)).toBe('2 weeks');
    expect(formatLifetime(parseGoDuration('30h')!)).toBe('1 day and 6 hours');
    expect(formatLifetime(parseGoDuration('12h')!)).toBe('12 hours');
    expect(formatLifetime(parseGoDuration('90m')!)).toBe('1 hour and 30 minutes');
    expect(formatLifetime(parseGoDuration('1m')!)).toBe('1 minute');
    expect(formatBackupTTL(undefined)).toBe("Velero's 30 days");
    expect(formatBackupTTL('168h')).toBe('168h (1 week)');
  });

  it('writes the text, and an empty one as absent', () => {
    const base = withVelero({ enabled: true });
    const set = setBackupTTL(base, ' 168h ');
    expect(set.features?.velero?.defaults).toEqual({ backupTTL: '168h' });
    expect(setBackupTTL(set, '').features?.velero).toEqual({ enabled: true });
  });

  it('refuses a text that is not a duration or is under a minute, and warns under a day', () => {
    const issues = (backupTTL: string) =>
      veleroIssues(withVelero({ enabled: true, defaults: { backupTTL } })).map(
        i => `${i.severity}: ${i.message}`
      );
    expect(issues('30d')).toEqual([
      'error: "30d" is not a duration: write hours and minutes, such as 720h for 30 days or 168h ' +
        'for a week (there is no unit for days).',
    ]);
    expect(issues('30s')).toEqual(['error: A backup is kept at least 1 minute (1m).']);
    expect(issues('12h')).toEqual([
      'warning: Backups that set no lifetime are deleted after 12 hours, with their data in the ' +
        'storage location.',
    ]);
    expect(issues('720h')).toEqual([]);
  });
});

describe('VeleroReady in words', () => {
  const cond = (status: string, reason: string) => ({
    type: 'VeleroReady',
    status,
    reason,
    message: 'as written',
  });

  it('reads every reason of the operator, with its message as written', () => {
    const cases: [string, string, string][] = [
      ['True', 'Ready', 'success'],
      ['True', 'SomeStorageLocationsUnavailable', 'warning'],
      ['False', 'NoStorageLocation', 'info'],
      ['False', 'StorageLocationsUnavailable', 'error'],
      ['False', 'NodeAgentsNotReady', 'warning'],
      ['False', 'ServerUnavailable', 'error'],
      ['False', 'VeleroInstalling', 'info'],
      ['False', 'InstallFailed', 'error'],
      ['False', 'NotManaged', 'info'],
      ['False', 'NotInRelease', 'warning'],
      ['Unknown', 'CheckFailed', 'warning'],
      ['False', 'UninstallRefused', 'warning'],
      ['False', 'VeleroUninstalling', 'info'],
    ];
    for (const [status, reason, severity] of cases) {
      const view = veleroReadyView(cond(status, reason))!;
      expect([reason, view.severity, view.message]).toEqual([reason, severity, 'as written']);
      expect(view.title).not.toContain(reason);
    }
    expect(veleroReadyView(cond('False', 'NoStorageLocation'))!.hint).toMatch(/Add one in Cellar/);
  });

  it('reads a reason it does not know as written, and nothing without the condition', () => {
    expect(veleroReadyView(cond('False', 'SomethingNew'))).toEqual({
      title: 'Velero: SomethingNew',
      severity: 'warning',
      message: 'as written',
    });
    expect(veleroReadyView(cond('True', 'Fine'))!.severity).toBe('success');
    expect(veleroReadyView(undefined)).toBeNull();
  });
});

describe("Cellar's route", () => {
  it("links Cellar's overview while Headlamp has its route, in the cluster", () => {
    const routes = {
      '/k4all': { path: '/k4all', name: 'k4all-overview' },
      '/backup/:view?/:a?/:b?/:c?': { path: '/backup/:view?/:a?/:b?/:c?', name: 'cellar' },
    };
    expect(cellarURL(routes, 'main')).toBe('/c/main/backup');
    expect(cellarURL(routes, 'my cluster')).toBe('/c/my%20cluster/backup');
    expect(cellarURL({ x: { path: ['/backup'] } }, 'main')).toBe('/c/main/backup');
    expect(cellarURL({ x: { path: '/backup', useClusterURL: false } }, 'main')).toBe('/backup');
    expect(cellarURL(routes, null)).toBe('/backup');
  });

  it('links nothing without it: never a dead link', () => {
    expect(cellarURL({ '/ceph/:view?': { path: '/ceph/:view?' } }, 'main')).toBeNull();
    expect(cellarURL({ '/backups': { path: '/backups' } }, 'main')).toBeNull();
    expect(cellarURL({ '/backup/:id': { path: '/backup/:id' } }, 'main')).toBeNull();
    expect(cellarURL(undefined, 'main')).toBeNull();
  });
});

describe('the gate and the review', () => {
  const rm = releaseManifestVelero();
  const components = rm.spec!.components!;
  const off: ClusterConfigSpec = clusterConfigV270().spec!;
  const plain = setIn(off, ['features', 'virt', 'enabled'], false);
  const on = setIn(plain, ['features', 'velero'], { enabled: true });

  it('installs velero, cellar and the snapshot controller with features.velero.enabled', () => {
    expect(componentActivation('velero', components.velero, plain)).toEqual({
      active: false,
      feature: 'velero',
      reason: 'Velero backups is off.',
    });
    expect(componentActivation('cellar', components.cellar, on)).toEqual({
      active: true,
      feature: 'velero',
    });
    expect(
      componentActivation('snapshot-controller', components['snapshot-controller'], on)
    ).toEqual({ active: true, anyOf: ['virt', 'rook', 'nfs', 'velero'] });
  });

  it('says what turning it on and off installs and keeps', () => {
    const up = describeChanges(plain, on, components, NEW);
    expect(up.map(i => [i.key, i.from, i.to, i.severity])).toEqual([
      ['features.velero.enabled', 'off', 'on', 'info'],
    ]);
    expect(up[0].consequence).toBe(
      'Installs cellar, snapshot-controller, velero. This takes a few minutes.'
    );
    const down = describeChanges(
      on,
      setIn(on, ['features', 'velero', 'enabled'], false),
      components,
      NEW
    );
    expect(down[0].severity).toBe('danger');
    expect(down[0].consequence).toMatch(/^Uninstalls cellar, snapshot-controller, velero\. /);
    expect(down[0].consequence).toMatch(/while a backup or a restore runs/);
    expect(down[0].consequence).toMatch(/every backup in the storage locations/);
    expect(needsAcknowledgement(down)).toBe(true);
    expect(featureOffConsequence('velero', 'velero, cellar')).toMatch(
      /^Uninstalls velero, cellar\. k4all-operator keeps Velero installed/
    );
  });

  it('names the settings in words, and says the server restarts', () => {
    const items = describeChanges(
      on,
      setIn(
        setIn(on, ['features', 'velero', 'nodeAgent'], false),
        ['features', 'velero', 'defaults'],
        { volumeMethod: 'Snapshot', backupTTL: '168h' }
      ),
      components,
      NEW
    );
    expect(items.map(i => [i.label, i.from, i.to, i.severity])).toEqual([
      ['Keep backups for', "Velero's 30 days", '168h (1 week)', 'warning'],
      [
        'Volume method',
        'not set (Snapshot, then copy with the node agent)',
        'Snapshot only',
        'warning',
      ],
      ['Node agent', 'on (default)', 'off', 'warning'],
    ]);
    expect(items[0].consequence).toMatch(/existing ones keep their expiry/);
    expect(items[1].consequence).toMatch(/^Backups that set no method keep .* only in snapshots/);
    expect(items[1].consequence).toMatch(/The Velero server restarts/);
    expect(items[2].consequence).toMatch(/^Removes the node agent from every node/);
  });
});
