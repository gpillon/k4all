/*
 * The version a component runs, on its page and in the Components table. An
 * Unmanaged component has no installedVersion in k4all-operator's status:
 * it reads "not tracked", never "not installed" (gpillon/k4all#202).
 */

import { Icon } from '@iconify/react';
import { Box, Stack, Tooltip, Typography } from '@mui/material';
import React from 'react';
import {
  ComponentRow,
  installedVersionText,
  installedView,
  UNTRACKED_VERSION_TITLE,
} from '../../model/components';
import { sameVersion } from '../../model/semver';
import { Mono } from '../common/ui';

/** The Installed field of the component page. */
export function InstalledVersionText({ row }: { row: ComponentRow }) {
  const view = installedView(row);
  if (view.kind === 'version') {
    return <Mono>{view.version}</Mono>;
  }
  const text = installedVersionText(view);
  return view.kind === 'untracked' ? (
    <Tooltip title={UNTRACKED_VERSION_TITLE}>
      <span>{text}</span>
    </Tooltip>
  ) : (
    <>{text}</>
  );
}

/** The Version cell of the Components table: installed, or installed → release. */
export function VersionCell({ row }: { row: ComponentRow }) {
  const installed = row.installedVersion;
  const desired = row.spec.version;
  // Off by design (kube-vip without HA kube-vip): the release version, as any component that is off.
  if (installedView(row).kind === 'untracked' && !row.activation.notUsed) {
    return (
      <Tooltip title={`${UNTRACKED_VERSION_TITLE} The release has ${desired}.`}>
        <Typography variant="body2" color="text.secondary">
          not tracked
        </Typography>
      </Tooltip>
    );
  }
  if (!installed || sameVersion(installed, desired)) {
    return (
      <Typography sx={{ fontFamily: 'monospace', fontSize: '0.875rem' }}>
        {installed ?? desired}
      </Typography>
    );
  }
  return (
    <Tooltip
      title={
        row.upgrade && row.upgrade.remaining.length > 1
          ? `Upgrade path: ${row.upgrade.remaining.join(' → ')}`
          : ''
      }
    >
      <Stack
        direction="row"
        spacing={0.5}
        alignItems="center"
        sx={{ fontFamily: 'monospace', fontSize: '0.875rem' }}
      >
        <span>{installed}</span>
        <Icon icon="mdi:arrow-right" width={14} height={14} />
        <Box component="span" sx={{ fontWeight: 600 }}>
          {desired}
        </Box>
      </Stack>
    </Tooltip>
  );
}
