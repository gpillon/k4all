/*
 * The time, for "x minutes ago", countdowns and staleness checks. Kept
 * apart from the data hooks, which need Headlamp's runtime, so that any
 * component (and its tests) can use it.
 */

import React from 'react';

/** Re-renders every interval ms with the current time. */
export function useNow(intervalMs = 30000): number {
  const [now, setNow] = React.useState(() => Date.now());
  React.useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), intervalMs);
    return () => clearInterval(id);
  }, [intervalMs]);
  return now;
}
