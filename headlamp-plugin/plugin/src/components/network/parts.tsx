/*
 * Small pieces the tabs of the Network page share: the phase pill, field
 * messages, a snippet with a copy button, a YAML dialog, rollout notes,
 * and the side panel that opens below Headlamp's app bar.
 */

import { Icon } from '@iconify/react';
import {
  Box,
  Button,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  Drawer,
  IconButton,
  Stack,
  Tooltip,
  Typography,
  useTheme,
} from '@mui/material';
import React from 'react';
import { PhaseView, reasonLook, ReasonView, Rollout } from '../../model/network';
import { toYaml } from '../../model/textDiff';
import { toneColor, TonePill } from '../common/ui';

/** A phase with its icon: the state is never told by colour alone. */
export function PhasePill(props: { view: PhaseView; title?: string }) {
  const theme = useTheme();
  const { view } = props;
  return (
    <TonePill
      tone={view.tone}
      busy={view.busy}
      title={props.title}
      label={
        <Box component="span" sx={{ display: 'inline-flex', alignItems: 'center', gap: 0.5 }}>
          <Icon
            icon={view.icon}
            width={14}
            height={14}
            color={toneColor(theme, view.tone)}
            aria-hidden
          />
          {view.label}
        </Box>
      }
    />
  );
}

/**
 * The icon of a node's reason, named for screen readers and on hover:
 * from REASON_VIEW, or views for another kind's reasons. Neutral for a
 * reason the page does not know, nothing without a reason.
 */
export function ReasonMark(props: { reason?: string; views?: Record<string, ReasonView> }) {
  const view = reasonLook(props.reason, props.views);
  if (!view) {
    return null;
  }
  return (
    <Box
      component="span"
      role="img"
      aria-label={view.label}
      title={view.label}
      sx={{ display: 'inline-flex', verticalAlign: '-2px', mr: 0.5 }}
    >
      <Icon icon={view.icon} width={13} height={13} />
    </Box>
  );
}

/**
 * Where a rollout is, and for each node not done or failed its message as
 * the operator words it, after the icon of its reason.
 */
export function RolloutNote(props: { rollout: Rollout; message?: string }) {
  const { rollout } = props;
  if (rollout.total === 0 && rollout.removing.length === 0 && !props.message) {
    return null;
  }
  return (
    <Stack spacing={0.5} sx={{ mt: 0.5 }}>
      {rollout.applying.length > 0 && (
        <Typography variant="caption" color="text.secondary">
          {rollout.ready} of {rollout.total} nodes done · now {rollout.applying.join(', ')}
        </Typography>
      )}
      {rollout.removingLines.map(line => (
        <Typography key={line} variant="caption" color="text.secondary">
          {line}
        </Typography>
      ))}
      {rollout.notes.map(n => (
        <Typography
          key={n.node}
          variant="caption"
          color="text.secondary"
          sx={{ wordBreak: 'break-word' }}
        >
          <ReasonMark reason={n.reason} />
          {n.node}: {n.message}
        </Typography>
      ))}
      {rollout.failed.map(f => (
        <Typography key={f.node} variant="caption" color="error" sx={{ wordBreak: 'break-word' }}>
          <ReasonMark reason={f.reason} />
          {f.node} {f.phase === 'RolledBack' ? 'rolled back' : 'failed'}
          {f.message ? `: ${f.message}` : ''}
        </Typography>
      ))}
      {rollout.failed.length === 0 && props.message && (
        <Typography variant="caption" color="text.secondary" sx={{ wordBreak: 'break-word' }}>
          {props.message}
        </Typography>
      )}
    </Stack>
  );
}

/**
 * The MGMT mark of the node's main interface, wherever it is drawn. explain
 * adds a native tooltip, for a box whose own tooltip does not say it.
 */
export function MainBadge(props: { explain?: boolean }) {
  return (
    <Box
      component="span"
      title={props.explain ? "The main interface: the node's main address is on it" : undefined}
      sx={{
        flexShrink: 0,
        px: 0.5,
        borderRadius: 0.75,
        fontSize: '0.6rem',
        fontWeight: 700,
        letterSpacing: '0.04em',
        lineHeight: 1.5,
        color: 'primary.contrastText',
        bgcolor: 'primary.main',
      }}
    >
      MGMT
    </Box>
  );
}

/** A block of text to paste, with a Copy button. */
export function CopyBlock(props: { label: string; text: string }) {
  const [copied, setCopied] = React.useState(false);
  const copy = () => {
    const done = () => {
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    };
    const clip = navigator.clipboard?.writeText(props.text);
    if (clip) {
      clip.then(done, () => undefined);
    }
  };
  return (
    <Box>
      <Stack direction="row" alignItems="center" justifyContent="space-between">
        <Typography variant="caption" color="text.secondary">
          {props.label}
        </Typography>
        <Tooltip title={copied ? 'Copied' : 'Copy'}>
          <IconButton size="small" onClick={copy} aria-label={`Copy: ${props.label}`}>
            <Icon icon={copied ? 'mdi:check' : 'mdi:content-copy'} width={16} height={16} />
          </IconButton>
        </Tooltip>
      </Stack>
      <Box
        component="pre"
        sx={{
          m: 0,
          p: 1.25,
          borderRadius: 1,
          fontSize: '0.8rem',
          overflow: 'auto',
          backgroundColor: 'action.hover',
        }}
      >
        {props.text}
      </Box>
    </Box>
  );
}

/** An object as YAML, read-only. */
export function YamlDialog(props: {
  title: string;
  object: unknown | null;
  onClose: () => void;
  link?: { href: string; label: string };
}) {
  return (
    <Dialog open={props.object !== null} onClose={props.onClose} maxWidth="md" fullWidth>
      <DialogTitle>{props.title}</DialogTitle>
      <DialogContent dividers>
        <Box component="pre" sx={{ m: 0, fontSize: '0.8rem', overflow: 'auto' }}>
          {props.object !== null ? toYaml(props.object) : ''}
        </Box>
      </DialogContent>
      <DialogActions>
        {props.link && (
          <Button href={props.link.href} startIcon={<Icon icon="mdi:open-in-new" />}>
            {props.link.label}
          </Button>
        )}
        <Button onClick={props.onClose}>Close</Button>
      </DialogActions>
    </Dialog>
  );
}

/** A short line above a table: what it is, and the button that adds to it. */
export function TabIntro(props: { children: React.ReactNode; action?: React.ReactNode }) {
  return (
    <Stack
      direction={{ xs: 'column', md: 'row' }}
      spacing={2}
      alignItems={{ md: 'center' }}
      justifyContent="space-between"
      sx={{ mb: 2 }}
    >
      <Typography variant="body2" color="text.secondary" sx={{ maxWidth: 820 }}>
        {props.children}
      </Typography>
      {props.action && <Box sx={{ flexShrink: 0 }}>{props.action}</Box>}
    </Stack>
  );
}

/**
 * Where Headlamp's app bar ends, in px from the top of the window: the
 * bottom of the app bar at the top of the window (Headlamp's is static,
 * with a z-index above drawers, so a drawer from the top of the window
 * slides under it). 0 without one: a route that hides it, or tests.
 */
export function appBarBottom(doc: Document = document): number {
  let bottom = 0;
  for (const bar of Array.from(doc.querySelectorAll<HTMLElement>('.MuiAppBar-root'))) {
    const r = bar.getBoundingClientRect();
    if (r.height > 0 && r.top <= 1 && r.bottom > bottom) {
      bottom = r.bottom;
    }
  }
  return Math.max(0, Math.round(bottom));
}

function useAppBarBottom(active: boolean): number {
  const [bottom, setBottom] = React.useState(0);
  React.useLayoutEffect(() => {
    if (!active) {
      return;
    }
    const update = () => setBottom(appBarBottom());
    update();
    window.addEventListener('resize', update);
    return () => window.removeEventListener('resize', update);
  }, [active]);
  return bottom;
}

/**
 * A panel from the right that starts below Headlamp's app bar: its top
 * (the element's name, the close button) is never hidden behind it, and
 * the backdrop leaves the app bar alone.
 */
export function SidePanel(props: {
  open: boolean;
  onClose: () => void;
  children: React.ReactNode;
}) {
  const top = useAppBarBottom(props.open);
  return (
    <Drawer
      anchor="right"
      open={props.open}
      onClose={props.onClose}
      sx={{ top }}
      ModalProps={{ BackdropProps: { sx: { top } } }}
      PaperProps={
        {
          sx: { top, height: `calc(100% - ${top}px)`, borderTopLeftRadius: 8 },
          'data-testid': 'side-panel',
        } as never
      }
    >
      {props.children}
    </Drawer>
  );
}
