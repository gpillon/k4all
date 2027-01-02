/*
 * The notice of a new release in the app bar: what it says and where it leads,
 * who does not see it, putting it away for one release, and when it asks the
 * cluster again.
 */

import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import React from 'react';
import { MemoryRouter, useHistory } from 'react-router-dom';
import { vi } from 'vitest';
import { clusterUpgrade, clusterUpgradeInProgress } from '../../model/fixtures';
import { ClusterUpgradeObject } from '../../model/types';
import { PUT_AWAY_KEY, ReleaseNotice } from './ReleaseNotice';

const api = vi.hoisted(() => ({
  cluster: 'main' as string | null,
  answer: (): Promise<unknown> => Promise.reject(new Error('no answer set')),
  requests: [] as string[],
}));

vi.mock('@iconify/react', () => ({ Icon: () => null }));
vi.mock('@kinvolk/headlamp-plugin/lib', () => ({
  ApiProxy: {
    request: (path: string) => {
      api.requests.push(path);
      return api.answer();
    },
  },
  Router: { createRouteURL: () => `/c/${api.cluster}/k4all/upgrades` },
  Utils: { getCluster: () => api.cluster },
}));
vi.mock('../../api/live', () => ({}));
vi.mock('../../api/discovery', () => ({}));
vi.mock('../../api/resources', () => ({
  apiPath: (plural: string, name: string) => `/apis/k4all/${plural}/${name}`,
}));

function withRelease(version: string): ClusterUpgradeObject {
  const cu = clusterUpgrade();
  cu.status = {
    ...cu.status,
    currentRelease: 'v2.8.5',
    availableReleases: [{ version, path: [version] }],
  };
  return cu;
}

const answers = (cu: ClusterUpgradeObject) => {
  api.answer = () => Promise.resolve(cu);
};
const refuses = (status?: number) => {
  api.answer = () => Promise.reject(Object.assign(new Error('refused'), { status }));
};

/** The notice in the app bar of a page; go moves to another page. */
function show(path = '/c/main/pods') {
  let go: (to: string) => void = () => undefined;
  function Page() {
    const history = useHistory();
    go = to => history.push(to);
    return <ReleaseNotice />;
  }
  const view = render(
    <MemoryRouter initialEntries={[path]}>
      <Page />
    </MemoryRouter>
  );
  return { go: (to: string) => act(() => go(to)), ...view };
}

/** The answer has come, and there is no notice. */
async function silent(requests = 1) {
  await waitFor(() => expect(api.requests).toHaveLength(requests));
  await act(async () => undefined);
  expect(screen.queryByRole('group')).toBeNull();
}

const LINK = { name: 'k4all v2.8.6 is available' };
const HIDE = { name: 'Hide this notice until the next release' };

beforeEach(() => {
  api.cluster = 'main';
  api.requests = [];
  localStorage.clear();
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('ReleaseNotice', () => {
  it('names the release in words and links the Upgrades page', async () => {
    answers(withRelease('v2.8.6'));
    show();
    const link = await screen.findByRole('link', LINK);
    expect(link.getAttribute('href')).toBe('/c/main/k4all/upgrades');
    const notice = screen.getByRole('group', { name: 'New k4all release' });
    expect(notice.contains(link)).toBe(true);
    expect(within(notice).getByRole('button', HIDE).tabIndex).toBe(0);
    expect(api.requests).toEqual(['/apis/k4all/clusterupgrades/k4all']);
  });

  it('says that the release is of a new minor', async () => {
    answers(withRelease('v2.9.0'));
    show();
    await screen.findByRole('link', { name: 'k4all v2.9.0 is available (new minor)' });
  });

  it('shows nothing while an upgrade is under way', async () => {
    answers(clusterUpgradeInProgress());
    show();
    await silent();
  });

  it.each([401, 403, 404, undefined])('shows nothing when the read fails (%s)', async status => {
    refuses(status);
    show();
    await silent();
  });

  it('stays out of the Upgrades page, and reads again on the page after it', async () => {
    answers(withRelease('v2.8.6'));
    const { go } = show('/c/main/k4all/upgrades');
    await silent(0);
    go('/c/main/k4all');
    await screen.findByRole('link', LINK);
    // The upgrade is started there: the notice does not wait for the next minute.
    go('/c/main/k4all/upgrades');
    answers(clusterUpgradeInProgress());
    go('/c/main/pods');
    await silent(2);
  });

  it('shows up after the login, and goes with the logout', async () => {
    refuses(401);
    const { go } = show('/c/main/token');
    await silent();
    answers(withRelease('v2.8.6'));
    go('/c/main/');
    await screen.findByRole('link', LINK);
    refuses(401);
    go('/c/main/login');
    await silent(3);
  });

  it('reads again every minute, and stays while the cluster does not answer', async () => {
    vi.useFakeTimers();
    answers(withRelease('v2.8.6'));
    show();
    await act(async () => undefined);
    expect(screen.queryByRole('link', LINK)).not.toBeNull();
    refuses(502);
    await act(async () => vi.advanceTimersByTime(60_000));
    expect(api.requests).toHaveLength(2);
    expect(screen.queryByRole('link', LINK)).not.toBeNull();
    answers(clusterUpgrade({ status: { phase: 'Idle', currentRelease: 'v2.8.6' } }));
    await act(async () => vi.advanceTimersByTime(60_000));
    expect(screen.queryByRole('group')).toBeNull();
  });

  it('asks nothing and shows nothing outside a cluster and in a narrow window', async () => {
    answers(withRelease('v2.8.6'));
    api.cluster = null;
    show('/settings');
    await silent(0);
    api.cluster = 'main';
    vi.stubGlobal('matchMedia', () => ({
      matches: true,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
      addListener: () => undefined,
      removeListener: () => undefined,
    }));
    show();
    await silent(0);
  });

  it('does not carry the release of one cluster to another', async () => {
    answers(withRelease('v2.8.6'));
    const { go } = show();
    await screen.findByRole('link', LINK);
    api.cluster = 'other';
    refuses(502);
    go('/c/other/pods');
    await silent(2);
  });
});

describe('putting the notice away', () => {
  it('is for that release only, and for the next visits too', async () => {
    answers(withRelease('v2.8.6'));
    const first = show();
    fireEvent.click(await screen.findByRole('button', HIDE));
    expect(screen.queryByRole('group')).toBeNull();
    first.unmount();

    const second = show();
    await silent(2);
    second.unmount();

    answers(withRelease('v2.8.7'));
    show();
    await screen.findByRole('link', { name: 'k4all v2.8.7 is available' });
  });

  it('is for that cluster only', async () => {
    localStorage.setItem(`${PUT_AWAY_KEY}/other`, 'v2.8.6');
    answers(withRelease('v2.8.6'));
    show();
    await screen.findByRole('link', LINK);
  });

  it('works for the visit when the browser keeps nothing', async () => {
    const no = () => {
      throw new Error('denied');
    };
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(no);
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(no);
    answers(withRelease('v2.8.6'));
    const { go } = show();
    fireEvent.click(await screen.findByRole('button', HIDE));
    expect(screen.queryByRole('group')).toBeNull();
    go('/c/main/nodes');
    await silent(2);
  });
});
