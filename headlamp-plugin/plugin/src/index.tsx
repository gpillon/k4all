/*
 * k4all Headlamp plugin: manage a k4all cluster (ClusterConfig, ReleaseManifest,
 * ClusterUpgrade) from the Headlamp UI.
 */

import {
  DetailsViewSectionProps,
  registerAppBarAction,
  registerDetailsViewSection,
  registerRoute,
  registerSidebarEntry,
} from '@kinvolk/headlamp-plugin/lib';
import React from 'react';
import { K4allLive } from './api/live';
import { BackupSettingsPage } from './components/backup/BackupSettingsPage';
import { ComponentDetailPage } from './components/components/ComponentDetailPage';
import { ComponentsPage } from './components/components/ComponentsPage';
import NetworkPage from './components/network/NetworkPage';
import { AddNodePage } from './components/nodes/AddNodePage';
import { NodeSection } from './components/nodes/NodeSection';
import { NodeSettingsPage } from './components/nodes/NodeSettingsPage';
import { OverviewPage } from './components/overview/OverviewPage';
import { SettingsPage } from './components/settings/SettingsPage';
import { StorageSettingsPage } from './components/storage/StorageSettingsPage';
import { ReleaseNotice } from './components/upgrades/ReleaseNotice';
import { UpgradesPage } from './components/upgrades/UpgradesPage';
import { VirtualizationPage } from './components/virtualization/VirtualizationPage';
import { registerIcons } from './icons';
import { NodeLike } from './model/types';

registerIcons();

registerSidebarEntry({
  parent: null,
  name: 'k4all',
  label: 'k4all',
  url: '/k4all',
  icon: 'mdi:hexagon-multiple-outline',
});

registerSidebarEntry({ parent: 'k4all', name: 'k4all-overview', label: 'Overview', url: '/k4all' });
registerSidebarEntry({
  parent: 'k4all',
  name: 'k4all-upgrades',
  label: 'Upgrades',
  url: '/k4all/upgrades',
});
registerSidebarEntry({
  parent: 'k4all',
  name: 'k4all-network',
  label: 'Network',
  url: '/k4all/network',
});
registerSidebarEntry({
  parent: 'k4all',
  name: 'k4all-settings',
  label: 'Settings',
  url: '/k4all/settings',
});
// The k4all v2.7.0 settings pages; Hangar and Cairn link to these paths.
registerSidebarEntry({
  parent: 'k4all',
  name: 'k4all-settings-virtualization',
  label: 'Virtualization',
  url: '/k4all/settings/virtualization',
});
registerSidebarEntry({
  parent: 'k4all',
  name: 'k4all-settings-nodes',
  label: 'Node settings',
  url: '/k4all/settings/nodes',
});
registerSidebarEntry({
  parent: 'k4all',
  name: 'k4all-add-node',
  label: 'Add node',
  url: '/k4all/add-node',
});
registerSidebarEntry({
  parent: 'k4all',
  name: 'k4all-settings-storage',
  label: 'Storage',
  url: '/k4all/settings/storage',
});
registerSidebarEntry({
  parent: 'k4all',
  name: 'k4all-settings-backup',
  label: 'Backups',
  url: '/k4all/settings/backup',
});
registerSidebarEntry({
  parent: 'k4all',
  name: 'k4all-components',
  label: 'Components',
  url: '/k4all/components',
});

registerRoute({
  path: '/k4all',
  exact: true,
  name: 'k4all-overview',
  sidebar: 'k4all-overview',
  component: () => (
    <K4allLive>
      <OverviewPage />
    </K4allLive>
  ),
});

registerRoute({
  path: '/k4all/upgrades',
  exact: true,
  name: 'k4all-upgrades',
  sidebar: 'k4all-upgrades',
  component: () => (
    <K4allLive>
      <UpgradesPage />
    </K4allLive>
  ),
});

registerRoute({
  path: '/k4all/network',
  exact: true,
  name: 'k4all-network',
  sidebar: 'k4all-network',
  component: () => (
    <K4allLive>
      <NetworkPage />
    </K4allLive>
  ),
});

registerRoute({
  path: '/k4all/settings',
  exact: true,
  name: 'k4all-settings',
  sidebar: 'k4all-settings',
  component: () => (
    <K4allLive>
      <SettingsPage />
    </K4allLive>
  ),
});

registerRoute({
  path: '/k4all/settings/virtualization',
  exact: true,
  name: 'k4all-settings-virtualization',
  sidebar: 'k4all-settings-virtualization',
  component: () => (
    <K4allLive>
      <VirtualizationPage />
    </K4allLive>
  ),
});

registerRoute({
  path: '/k4all/settings/nodes',
  exact: true,
  name: 'k4all-settings-nodes',
  sidebar: 'k4all-settings-nodes',
  component: () => (
    <K4allLive>
      <NodeSettingsPage />
    </K4allLive>
  ),
});

registerRoute({
  path: '/k4all/add-node',
  exact: true,
  name: 'k4all-add-node',
  sidebar: 'k4all-add-node',
  component: () => (
    <K4allLive>
      <AddNodePage />
    </K4allLive>
  ),
});

registerRoute({
  path: '/k4all/settings/storage',
  exact: true,
  name: 'k4all-settings-storage',
  sidebar: 'k4all-settings-storage',
  component: () => (
    <K4allLive>
      <StorageSettingsPage />
    </K4allLive>
  ),
});

// Velero backups; Cellar links to this path for what k4all owns.
registerRoute({
  path: '/k4all/settings/backup',
  exact: true,
  name: 'k4all-settings-backup',
  sidebar: 'k4all-settings-backup',
  component: () => (
    <K4allLive>
      <BackupSettingsPage />
    </K4allLive>
  ),
});

registerRoute({
  path: '/k4all/components',
  exact: true,
  name: 'k4all-components',
  sidebar: 'k4all-components',
  component: () => (
    <K4allLive>
      <ComponentsPage />
    </K4allLive>
  ),
});

registerRoute({
  path: '/k4all/components/:name',
  exact: true,
  name: 'k4all-component',
  sidebar: 'k4all-components',
  component: () => (
    <K4allLive>
      <ComponentDetailPage />
    </K4allLive>
  ),
});

registerDetailsViewSection(({ resource }: DetailsViewSectionProps) => {
  if (resource?.kind !== 'Node') {
    return null;
  }
  return <NodeSection node={resource.jsonData as NodeLike} />;
});

// Headlamp takes a function with one parameter for a processor: it has none.
registerAppBarAction(ReleaseNotice);
