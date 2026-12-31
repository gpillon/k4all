/*
 * The colours of the pills in Headlamp's own themes: its dark warning colour is
 * written "rgb(255 181 104)", which MUI's alpha() does not read.
 */

import { alpha, createTheme } from '@mui/material';
import { vi } from 'vitest';
import { toneColor } from './ui';

vi.mock('@iconify/react', () => ({ Icon: () => null }));

describe('toneColor', () => {
  it('gives the warning colour of the dark theme in a form that alpha() reads', () => {
    const dark = createTheme({
      palette: { mode: 'dark', warning: { main: 'rgb(255 181 104)', contrastText: '#000' } },
    });
    expect(alpha(toneColor(dark, 'warning'), 0.2)).toBe('rgba(255, 181, 104, 0.2)');
  });

  it('leaves the other forms alone', () => {
    for (const main of ['rgb(196, 69, 0)', '#c44500']) {
      const theme = createTheme({ palette: { warning: { main } } });
      expect(toneColor(theme, 'warning')).toBe(main);
    }
  });
});
