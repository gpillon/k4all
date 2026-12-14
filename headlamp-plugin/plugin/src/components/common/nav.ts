/*
 * Links to the consoles k4all installs (Hangar, Cairn, Cellar) and anchors
 * within a page. The consoles document their stable URLs
 * (/c/<cluster>/hangar/..., /c/<cluster>/ceph/...); Hangar's and Cairn's are
 * built by hand, so a link works whether or not that plugin is loaded in
 * this Headlamp. Cellar's is shown only when Headlamp has its route.
 */

import { Utils } from '@kinvolk/headlamp-plugin/lib';
import React from 'react';
import { useSelector } from 'react-redux';
import { useLocation } from 'react-router-dom';
import { cellarURL, StoreRoute } from '../../model/velero';

/** A URL of another plugin's route in the current cluster ("/hangar", "/ceph/osds"). */
export function clusterURL(path: string): string {
  const cluster = Utils.getCluster();
  return cluster ? `/c/${encodeURIComponent(cluster)}${path}` : path;
}

export const HANGAR_URL = '/hangar';
export const HANGAR_SETTINGS_URL = '/hangar/settings';
export const CAIRN_URL = '/ceph';
export const CAIRN_OSDS_URL = '/ceph/osds';
export const CAIRN_POOLS_URL = '/ceph/pools';

/**
 * The URL of Cellar, Velero's console, while Headlamp has its route
 * registered (plugins may register after this one: the store is read
 * live); null without it.
 */
export function useCellarURL(): string | null {
  const routes = useSelector(
    (s: { routes?: { routes?: Record<string, StoreRoute> } } | undefined) => s?.routes?.routes
  );
  return cellarURL(routes, Utils.getCluster());
}

/** Scrolls to the element named by the URL hash (#feature-gates) once ready is true. */
export function useHashScroll(ready: boolean) {
  const location = useLocation();
  const done = React.useRef<string | null>(null);
  React.useEffect(() => {
    const id = location.hash?.replace(/^#/, '');
    if (!ready || !id || done.current === id) {
      return;
    }
    const el = document.getElementById(id);
    if (el) {
      done.current = id;
      el.scrollIntoView?.({ behavior: 'smooth', block: 'start' });
    }
  }, [ready, location.hash]);
}
