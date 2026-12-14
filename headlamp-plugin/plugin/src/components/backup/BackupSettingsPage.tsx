/*
 * /k4all/settings/backup: Velero backups (features.velero, the k4all-operator
 * that brings it). The Velero switch, which installs Velero and Cellar (kept
 * while a backup or a restore runs: the reason under the switch), the node
 * agent, the volume method and the backup lifetime, the VeleroReady
 * condition, what turning Velero off does, and Open Cellar while Headlamp
 * has Cellar's route. k4all owns only Velero's install: storage locations,
 * schedules, backups and restores are Cellar's, and this page reads no
 * Velero object (the condition says what the operator saw).
 */

import { Icon } from '@iconify/react';
import { Box, Button, Grid, Typography } from '@mui/material';
import React from 'react';
import { K4allData, useK4allData } from '../../api/hooks';
import { findCondition } from '../../model/health';
import { CONDITION_VELERO_READY } from '../../model/types';
import { hasErrors, Issue, validateSettings } from '../../model/validation';
import { VELERO_COMPONENT, veleroIssues, veleroReadyView } from '../../model/velero';
import { useCellarURL, useHashScroll } from '../common/nav';
import { K4allGate, ReadOnlyNotice } from '../common/states';
import { Mono, PageHeader } from '../common/ui';
import { ReviewDialog } from '../review/ReviewDialog';
import { StaleDraftNotice, UnsavedBar, useSettingsEditor } from '../settings/editorShell';
import { FeatureCard, VELERO_FEATURE } from '../settings/FeaturesSection';
import { CapabilityNotice } from '../settings/settingsLinks';
import { ConditionViewAlert } from '../storage/rookSections';
import { CellarNote, VeleroOffPanel, VeleroSettingsPanel } from './veleroSections';

export function BackupSettingsPage() {
  const data = useK4allData();
  return (
    <Box sx={{ p: { xs: 1, md: 3 }, pb: 12 }}>
      <K4allGate data={data}>{data.cc && <BackupEditor data={data} />}</K4allGate>
    </Box>
  );
}

export function BackupEditor({ data }: { data: K4allData }) {
  const editor = useSettingsEditor(data);
  const cellarURL = useCellarURL();
  useHashScroll(!!editor.state.base);
  if (!editor.state.base) {
    return null;
  }
  const { caps, draft, base } = editor;
  const issues: Issue[] = [...validateSettings(draft), ...veleroIssues(draft)];
  const blocking = hasErrors(issues);
  const sectionProps = {
    draft,
    base,
    update: editor.update,
    disabled: editor.disabled || !caps.velero,
    issues,
    status: editor.status,
    caps,
  };
  const ready = findCondition(editor.status?.conditions, CONDITION_VELERO_READY);
  const enabled = draft.features?.velero?.enabled === true;
  const showSettings = enabled || base.features?.velero?.enabled === true;
  const name = editor.state.base.metadata.name;

  return (
    <>
      <PageHeader
        icon="mdi:backup-restore"
        title="Backups"
        subtitle={
          <>
            Velero with the Cellar console · ClusterConfig <Mono>{name}</Mono>
          </>
        }
        actions={
          cellarURL ? (
            <Button variant="outlined" href={cellarURL} startIcon={<Icon icon="mdi:open-in-new" />}>
              Open Cellar
            </Button>
          ) : undefined
        }
      />
      <ReadOnlyNotice show={editor.readOnly} what="the cluster settings" />
      <StaleDraftNotice editor={editor} />
      <CapabilityNotice caps={caps} id="velero" what="Velero backups" />
      <ConditionViewAlert view={veleroReadyView(ready)} label={CONDITION_VELERO_READY} />
      <Grid container spacing={2}>
        <Grid item xs={12} md={6}>
          <FeatureCard
            {...sectionProps}
            def={VELERO_FEATURE}
            components={editor.components}
            statuses={data.rm?.status?.components}
            ready={data.rm?.status?.components?.[VELERO_COMPONENT]?.state === 'Installed'}
          >
            <CellarNote enabled={enabled} cellarURL={cellarURL} />
          </FeatureCard>
        </Grid>
        <Grid item xs={12} md={6}>
          <VeleroOffPanel />
        </Grid>
        {showSettings ? (
          <Grid item xs={12}>
            <VeleroSettingsPanel {...sectionProps} />
          </Grid>
        ) : (
          <Grid item xs={12}>
            <Typography variant="body2" color="text.secondary">
              With Velero on, this page also sets the node agent, what a backup does with the data
              of volumes, and how long backups are kept.
            </Typography>
          </Grid>
        )}
      </Grid>
      <UnsavedBar editor={editor} blocking={blocking} />
      <ReviewDialog
        flow={editor.flow}
        title={`Apply backup settings to ${name}`}
        warnings={issues.filter(i => i.severity === 'warning')}
      />
    </>
  );
}
