/*
 * The notice of a new release, in Headlamp's app bar on every page of the
 * cluster: the newest release that the cluster can take, with a link to the
 * Upgrades page. Who puts it away sees it again with the next release.
 *
 * In a narrow window Headlamp moves the actions of the app bar into a menu,
 * where one that is empty at first never shows: the notice stays out of it,
 * and the Overview names the release.
 */

import { Icon } from '@iconify/react';
import { Router, Utils } from '@kinvolk/headlamp-plugin/lib';
import { Box, Button, IconButton, Tooltip, useMediaQuery, useTheme } from '@mui/material';
import React from 'react';
import { Link as RouterLink, useLocation } from 'react-router-dom';
import { useClusterUpgradeOutside } from '../../api/hooks';
import { releaseNews } from '../../model/upgrades';

/** The release put away, per cluster, in this browser. */
export const PUT_AWAY_KEY = 'k4all-release-notice-put-away';

function storedPutAway(cluster: string): string | null {
  try {
    return localStorage.getItem(`${PUT_AWAY_KEY}/${cluster}`);
  } catch {
    return null; // the browser keeps nothing for this site
  }
}

function storePutAway(cluster: string, version: string) {
  try {
    localStorage.setItem(`${PUT_AWAY_KEY}/${cluster}`, version);
  } catch {
    // put away until the page is loaded again
  }
}

export function ReleaseNotice() {
  const { pathname } = useLocation();
  const narrow = useMediaQuery(useTheme().breakpoints.down('sm'));
  const [putAway, setPutAway] = React.useState<Record<string, string>>({});
  const cluster = Utils.getCluster();
  const upgrades = cluster ? Router.createRouteURL('k4all-upgrades') : null;
  const wanted = !!cluster && !narrow && pathname !== upgrades;
  // Read again on each page: a login, or an upgrade that was started, shows at once.
  const cu = useClusterUpgradeOutside(wanted ? pathname : null);
  const news = cu ? releaseNews(cu) : null;
  if (!wanted || !news || news.version === (putAway[cluster] ?? storedPutAway(cluster))) {
    return null;
  }
  const focusRing = { '&.Mui-focusVisible': { outline: '2px solid currentColor' } };
  return (
    <Box
      role="group"
      aria-label="New k4all release"
      sx={{
        display: 'flex',
        alignItems: 'center',
        flexShrink: 0,
        mx: 1,
        border: '1px solid currentColor',
        borderRadius: 1,
      }}
    >
      <Tooltip describeChild title="Open the Upgrades page">
        <Button
          component={RouterLink}
          to={upgrades}
          color="inherit"
          size="small"
          startIcon={<Icon icon="mdi:arrow-up-bold-circle-outline" />}
          sx={{ textTransform: 'none', whiteSpace: 'nowrap', ...focusRing }}
        >
          k4all {news.version} is available
          {news.newMinor && ' (new minor)'}
        </Button>
      </Tooltip>
      <Tooltip title="Hide this notice until the next release">
        <IconButton
          color="inherit"
          size="small"
          aria-label="Hide this notice until the next release"
          onClick={() => {
            storePutAway(cluster, news.version);
            setPutAway(prev => ({ ...prev, [cluster]: news.version }));
          }}
          sx={focusRing}
        >
          <Icon icon="mdi:close" width={18} height={18} />
        </IconButton>
      </Tooltip>
    </Box>
  );
}
