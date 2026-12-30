/*
 * The icons the plugin uses, registered with Headlamp's Iconify instance so
 * they render offline. Headlamp itself bundles only a few mdi icons and
 * fetches the others from api.iconify.design, which air-gapped k4all
 * clusters cannot reach. Keep in sync with the mdi: names used in src/
 * (src/icons.test.ts checks it).
 */

import mdiAlertCircleOutline from '@iconify/icons-mdi/alert-circle-outline';
import mdiAlertOctagonOutline from '@iconify/icons-mdi/alert-octagon-outline';
import mdiAlertOutline from '@iconify/icons-mdi/alert-outline';
import mdiApi from '@iconify/icons-mdi/api';
import mdiArrowCollapseVertical from '@iconify/icons-mdi/arrow-collapse-vertical';
import mdiArrowExpandVertical from '@iconify/icons-mdi/arrow-expand-vertical';
import mdiArrowRight from '@iconify/icons-mdi/arrow-right';
import mdiArrowRightBoldBoxOutline from '@iconify/icons-mdi/arrow-right-bold-box-outline';
import mdiArrowRightBoldOutline from '@iconify/icons-mdi/arrow-right-bold-outline';
import mdiArrowUpBoldCircleOutline from '@iconify/icons-mdi/arrow-up-bold-circle-outline';
import mdiBackupRestore from '@iconify/icons-mdi/backup-restore';
import mdiBridge from '@iconify/icons-mdi/bridge';
import mdiChartLine from '@iconify/icons-mdi/chart-line';
import mdiCheck from '@iconify/icons-mdi/check';
import mdiCheckCircle from '@iconify/icons-mdi/check-circle';
import mdiCheckCircleOutline from '@iconify/icons-mdi/check-circle-outline';
import mdiChevronDown from '@iconify/icons-mdi/chevron-down';
import mdiChevronRight from '@iconify/icons-mdi/chevron-right';
import mdiChevronUp from '@iconify/icons-mdi/chevron-up';
import mdiChip from '@iconify/icons-mdi/chip';
import mdiClipboardCheckOutline from '@iconify/icons-mdi/clipboard-check-outline';
import mdiClipboardListOutline from '@iconify/icons-mdi/clipboard-list-outline';
import mdiClockAlertOutline from '@iconify/icons-mdi/clock-alert-outline';
import mdiClose from '@iconify/icons-mdi/close';
import mdiCloseCircleOutline from '@iconify/icons-mdi/close-circle-outline';
import mdiCloudAlertOutline from '@iconify/icons-mdi/cloud-alert-outline';
import mdiCloudDownloadOutline from '@iconify/icons-mdi/cloud-download-outline';
import mdiCloudOutline from '@iconify/icons-mdi/cloud-outline';
import mdiCodeBraces from '@iconify/icons-mdi/code-braces';
import mdiCogOutline from '@iconify/icons-mdi/cog-outline';
import mdiContentCopy from '@iconify/icons-mdi/content-copy';
import mdiCubeOutline from '@iconify/icons-mdi/cube-outline';
import mdiDatabaseCheckOutline from '@iconify/icons-mdi/database-check-outline';
import mdiDatabaseOutline from '@iconify/icons-mdi/database-outline';
import mdiDatabasePlusOutline from '@iconify/icons-mdi/database-plus-outline';
import mdiDatabaseRemoveOutline from '@iconify/icons-mdi/database-remove-outline';
import mdiDeleteOutline from '@iconify/icons-mdi/delete-outline';
import mdiDownload from '@iconify/icons-mdi/download';
import mdiEthernet from '@iconify/icons-mdi/ethernet';
import mdiEyeOutline from '@iconify/icons-mdi/eye-outline';
import mdiFedora from '@iconify/icons-mdi/fedora';
import mdiFileCogOutline from '@iconify/icons-mdi/file-cog-outline';
import mdiFileLockOutline from '@iconify/icons-mdi/file-lock-outline';
import mdiFileQuestionOutline from '@iconify/icons-mdi/file-question-outline';
import mdiFolderNetworkOutline from '@iconify/icons-mdi/folder-network-outline';
import mdiFormatListNumbered from '@iconify/icons-mdi/format-list-numbered';
import mdiHandBackLeftOutline from '@iconify/icons-mdi/hand-back-left-outline';
import mdiHarddisk from '@iconify/icons-mdi/harddisk';
import mdiHelpCircleOutline from '@iconify/icons-mdi/help-circle-outline';
import mdiHelpNetworkOutline from '@iconify/icons-mdi/help-network-outline';
import mdiHelpRhombusOutline from '@iconify/icons-mdi/help-rhombus-outline';
import mdiHexagonMultipleOutline from '@iconify/icons-mdi/hexagon-multiple-outline';
import mdiHexagonOutline from '@iconify/icons-mdi/hexagon-outline';
import mdiHistory from '@iconify/icons-mdi/history';
import mdiInformationOutline from '@iconify/icons-mdi/information-outline';
import mdiIpNetworkOutline from '@iconify/icons-mdi/ip-network-outline';
import mdiKubernetes from '@iconify/icons-mdi/kubernetes';
import mdiLan from '@iconify/icons-mdi/lan';
import mdiLanConnect from '@iconify/icons-mdi/lan-connect';
import mdiLanDisconnect from '@iconify/icons-mdi/lan-disconnect';
import mdiLightningBolt from '@iconify/icons-mdi/lightning-bolt';
import mdiLinkVariant from '@iconify/icons-mdi/link-variant';
import mdiLinkVariantOff from '@iconify/icons-mdi/link-variant-off';
import mdiLockOutline from '@iconify/icons-mdi/lock-outline';
import mdiMagnify from '@iconify/icons-mdi/magnify';
import mdiMapMarkerOutline from '@iconify/icons-mdi/map-marker-outline';
import mdiMapMarkerPath from '@iconify/icons-mdi/map-marker-path';
import mdiMemory from '@iconify/icons-mdi/memory';
import mdiMinus from '@iconify/icons-mdi/minus';
import mdiMinusCircleOutline from '@iconify/icons-mdi/minus-circle-outline';
import mdiMonitorDashboard from '@iconify/icons-mdi/monitor-dashboard';
import mdiMonitorMultiple from '@iconify/icons-mdi/monitor-multiple';
import mdiNas from '@iconify/icons-mdi/nas';
import mdiOpenInNew from '@iconify/icons-mdi/open-in-new';
import mdiPackageVariant from '@iconify/icons-mdi/package-variant';
import mdiPackageVariantClosed from '@iconify/icons-mdi/package-variant-closed';
import mdiPackageVariantClosedRemove from '@iconify/icons-mdi/package-variant-closed-remove';
import mdiPause from '@iconify/icons-mdi/pause';
import mdiPauseCircleOutline from '@iconify/icons-mdi/pause-circle-outline';
import mdiPencilOutline from '@iconify/icons-mdi/pencil-outline';
import mdiPlay from '@iconify/icons-mdi/play';
import mdiPlus from '@iconify/icons-mdi/plus';
import mdiPlusCircleOutline from '@iconify/icons-mdi/plus-circle-outline';
import mdiProgressUpload from '@iconify/icons-mdi/progress-upload';
import mdiProgressWrench from '@iconify/icons-mdi/progress-wrench';
import mdiPuzzleOutline from '@iconify/icons-mdi/puzzle-outline';
import mdiRefresh from '@iconify/icons-mdi/refresh';
import mdiReplay from '@iconify/icons-mdi/replay';
import mdiRestart from '@iconify/icons-mdi/restart';
import mdiRestartAlert from '@iconify/icons-mdi/restart-alert';
import mdiRobotOutline from '@iconify/icons-mdi/robot-outline';
import mdiRocketLaunchOutline from '@iconify/icons-mdi/rocket-launch-outline';
import mdiRoutes from '@iconify/icons-mdi/routes';
import mdiServerNetwork from '@iconify/icons-mdi/server-network';
import mdiServerOff from '@iconify/icons-mdi/server-off';
import mdiServerOutline from '@iconify/icons-mdi/server-outline';
import mdiShieldAlertOutline from '@iconify/icons-mdi/shield-alert-outline';
import mdiShieldCheckOutline from '@iconify/icons-mdi/shield-check-outline';
import mdiShieldLockOutline from '@iconify/icons-mdi/shield-lock-outline';
import mdiShieldOffOutline from '@iconify/icons-mdi/shield-off-outline';
import mdiSitemapOutline from '@iconify/icons-mdi/sitemap-outline';
import mdiSourceBranchSync from '@iconify/icons-mdi/source-branch-sync';
import mdiSourceRepository from '@iconify/icons-mdi/source-repository';
import mdiStarOutline from '@iconify/icons-mdi/star-outline';
import mdiStop from '@iconify/icons-mdi/stop';
import mdiSwapHorizontal from '@iconify/icons-mdi/swap-horizontal';
import mdiSync from '@iconify/icons-mdi/sync';
import mdiTag from '@iconify/icons-mdi/tag';
import mdiTagOutline from '@iconify/icons-mdi/tag-outline';
import mdiTestTube from '@iconify/icons-mdi/test-tube';
import mdiTimerOutline from '@iconify/icons-mdi/timer-outline';
import mdiTimerSand from '@iconify/icons-mdi/timer-sand';
import mdiToggleSwitchOutline from '@iconify/icons-mdi/toggle-switch-outline';
import mdiTrafficLightOutline from '@iconify/icons-mdi/traffic-light-outline';
import mdiTransitConnectionVariant from '@iconify/icons-mdi/transit-connection-variant';
import mdiTrayArrowDown from '@iconify/icons-mdi/tray-arrow-down';
import mdiTuneVariant from '@iconify/icons-mdi/tune-variant';
import mdiTuneVertical from '@iconify/icons-mdi/tune-vertical';
import mdiUndoVariant from '@iconify/icons-mdi/undo-variant';
import mdiUpdate from '@iconify/icons-mdi/update';
import mdiVectorLink from '@iconify/icons-mdi/vector-link';
import mdiWrenchCheckOutline from '@iconify/icons-mdi/wrench-check-outline';
import { addCollection, IconifyIcon } from '@iconify/react';

export const ICONS: Record<string, IconifyIcon> = {
  'alert-circle-outline': mdiAlertCircleOutline,
  'alert-octagon-outline': mdiAlertOctagonOutline,
  'alert-outline': mdiAlertOutline,
  api: mdiApi,
  'arrow-collapse-vertical': mdiArrowCollapseVertical,
  'arrow-expand-vertical': mdiArrowExpandVertical,
  'arrow-right': mdiArrowRight,
  'arrow-right-bold-box-outline': mdiArrowRightBoldBoxOutline,
  'arrow-right-bold-outline': mdiArrowRightBoldOutline,
  'arrow-up-bold-circle-outline': mdiArrowUpBoldCircleOutline,
  'backup-restore': mdiBackupRestore,
  bridge: mdiBridge,
  'chart-line': mdiChartLine,
  check: mdiCheck,
  'check-circle': mdiCheckCircle,
  'check-circle-outline': mdiCheckCircleOutline,
  'chevron-down': mdiChevronDown,
  'chevron-right': mdiChevronRight,
  'chevron-up': mdiChevronUp,
  chip: mdiChip,
  'clipboard-check-outline': mdiClipboardCheckOutline,
  'clipboard-list-outline': mdiClipboardListOutline,
  'clock-alert-outline': mdiClockAlertOutline,
  close: mdiClose,
  'close-circle-outline': mdiCloseCircleOutline,
  'cloud-alert-outline': mdiCloudAlertOutline,
  'cloud-download-outline': mdiCloudDownloadOutline,
  'cloud-outline': mdiCloudOutline,
  'code-braces': mdiCodeBraces,
  'cog-outline': mdiCogOutline,
  'content-copy': mdiContentCopy,
  'cube-outline': mdiCubeOutline,
  'database-check-outline': mdiDatabaseCheckOutline,
  'database-outline': mdiDatabaseOutline,
  'database-plus-outline': mdiDatabasePlusOutline,
  'database-remove-outline': mdiDatabaseRemoveOutline,
  'delete-outline': mdiDeleteOutline,
  download: mdiDownload,
  ethernet: mdiEthernet,
  'eye-outline': mdiEyeOutline,
  fedora: mdiFedora,
  'file-cog-outline': mdiFileCogOutline,
  'file-lock-outline': mdiFileLockOutline,
  'file-question-outline': mdiFileQuestionOutline,
  'folder-network-outline': mdiFolderNetworkOutline,
  'format-list-numbered': mdiFormatListNumbered,
  'hand-back-left-outline': mdiHandBackLeftOutline,
  harddisk: mdiHarddisk,
  'help-circle-outline': mdiHelpCircleOutline,
  'help-network-outline': mdiHelpNetworkOutline,
  'help-rhombus-outline': mdiHelpRhombusOutline,
  'hexagon-multiple-outline': mdiHexagonMultipleOutline,
  'hexagon-outline': mdiHexagonOutline,
  history: mdiHistory,
  'information-outline': mdiInformationOutline,
  'ip-network-outline': mdiIpNetworkOutline,
  kubernetes: mdiKubernetes,
  lan: mdiLan,
  'lan-connect': mdiLanConnect,
  'lan-disconnect': mdiLanDisconnect,
  'lightning-bolt': mdiLightningBolt,
  'link-variant': mdiLinkVariant,
  'link-variant-off': mdiLinkVariantOff,
  'lock-outline': mdiLockOutline,
  magnify: mdiMagnify,
  'map-marker-outline': mdiMapMarkerOutline,
  'map-marker-path': mdiMapMarkerPath,
  memory: mdiMemory,
  minus: mdiMinus,
  'minus-circle-outline': mdiMinusCircleOutline,
  'monitor-dashboard': mdiMonitorDashboard,
  'monitor-multiple': mdiMonitorMultiple,
  nas: mdiNas,
  'open-in-new': mdiOpenInNew,
  'package-variant': mdiPackageVariant,
  'package-variant-closed': mdiPackageVariantClosed,
  'package-variant-closed-remove': mdiPackageVariantClosedRemove,
  pause: mdiPause,
  'pause-circle-outline': mdiPauseCircleOutline,
  'pencil-outline': mdiPencilOutline,
  play: mdiPlay,
  plus: mdiPlus,
  'plus-circle-outline': mdiPlusCircleOutline,
  'progress-upload': mdiProgressUpload,
  'progress-wrench': mdiProgressWrench,
  'puzzle-outline': mdiPuzzleOutline,
  refresh: mdiRefresh,
  replay: mdiReplay,
  restart: mdiRestart,
  'restart-alert': mdiRestartAlert,
  'robot-outline': mdiRobotOutline,
  'rocket-launch-outline': mdiRocketLaunchOutline,
  routes: mdiRoutes,
  'server-network': mdiServerNetwork,
  'server-off': mdiServerOff,
  'server-outline': mdiServerOutline,
  'shield-alert-outline': mdiShieldAlertOutline,
  'shield-check-outline': mdiShieldCheckOutline,
  'shield-lock-outline': mdiShieldLockOutline,
  'shield-off-outline': mdiShieldOffOutline,
  'sitemap-outline': mdiSitemapOutline,
  'source-branch-sync': mdiSourceBranchSync,
  'source-repository': mdiSourceRepository,
  'star-outline': mdiStarOutline,
  stop: mdiStop,
  'swap-horizontal': mdiSwapHorizontal,
  sync: mdiSync,
  tag: mdiTag,
  'tag-outline': mdiTagOutline,
  'test-tube': mdiTestTube,
  'timer-outline': mdiTimerOutline,
  'timer-sand': mdiTimerSand,
  'toggle-switch-outline': mdiToggleSwitchOutline,
  'traffic-light-outline': mdiTrafficLightOutline,
  'transit-connection-variant': mdiTransitConnectionVariant,
  'tray-arrow-down': mdiTrayArrowDown,
  'tune-variant': mdiTuneVariant,
  'tune-vertical': mdiTuneVertical,
  'undo-variant': mdiUndoVariant,
  update: mdiUpdate,
  'vector-link': mdiVectorLink,
  'wrench-check-outline': mdiWrenchCheckOutline,
};

export function registerIcons(): void {
  addCollection({ prefix: 'mdi', icons: ICONS });
}
