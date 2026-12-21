// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

// Activity keeps what it shows in the address bar, so Back from a session or a
// turn, a reload or a link opens the same rows. The address bar is the real
// one here: what the page writes is what it reads again.

vi.mock('@/lib/api/adminSettings', () => ({
  getAgentAdminSettings: async () => ({
    revision: 1,
    definitions: [],
    values: {},
    secret_configured: {},
    setup: { required: false, groups: [], bootstrap_missing: [] },
  }),
}));
vi.mock('@/components/providers', () => ({
  useAuth: () => ({
    state: {
      user: {
        id: 'admin',
        agent_access: { allowed: true, permissions: ['agent.use', 'agent.admin'] },
      },
    },
  }),
}));
// The user filter names the applied user through the account search.
vi.mock('@/lib/api/accounts', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/accounts')>()),
  listAccounts: vi.fn(async () => ({ accounts: [], total: 0 })),
}));
vi.mock('next/navigation', () => ({
  useSearchParams: () => new URLSearchParams(window.location.search),
}));
vi.mock('@/lib/api/adminConversations', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/adminConversations')>()),
  getAdminConversations: vi.fn(),
}));
vi.mock('@/lib/api/adminRuns', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/adminRuns')>()),
  getAdminRuns: vi.fn(),
}));

import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { getAdminConversations } from '@/lib/api/adminConversations';
import { getAdminRuns } from '@/lib/api/adminRuns';
import { chooseOption } from '@/components/ui/__tests__/select';

import ActivityList from '../activity/page';
import { queryFromSelection, selectionFromQuery } from './filters';

const since = '2026-09-10T08:00:00Z';
const until = '2026-09-17T08:00:00Z';
const DAY = 86_400_000;

/** How many days the window of the latest request spans. */
function requestedDays(request: { since?: string; until?: string }): number {
  return Math.round((Date.parse(request.until!) - Date.parse(request.since!)) / DAY);
}

beforeEach(() => {
  vi.clearAllMocks();
  window.history.replaceState(null, '', '/admin/activity');
  vi.mocked(getAdminConversations).mockResolvedValue({
    conversations: [],
    since,
    until,
    next_cursor: null,
  });
  vi.mocked(getAdminRuns).mockResolvedValue({ runs: [], next_cursor: null, since, until });
});
afterEach(cleanup);

describe('Activity in the address bar', () => {
  it('keeps the level, the window and the turn result there, without reading the list again', async () => {
    render(<ActivityList />);
    await screen.findByText('No sessions match these filters.');
    chooseOption(screen.getByLabelText('Turn created'), 'Last 30 days');
    chooseOption(screen.getByLabelText('Turn result'), 'Has a turn that is queued');
    await waitFor(() => expect(getAdminConversations).toHaveBeenCalledTimes(3));
    expect(window.location.search).toBe('?days=30&state=queued');

    fireEvent.click(screen.getByRole('button', { name: 'Turns' }));
    expect(window.location.search).toBe('?level=turns&days=30&state=queued');
    await waitFor(() => expect(getAdminRuns).toHaveBeenCalledTimes(1));
    // Writing the address is not a new selection: nothing was read twice.
    expect(getAdminConversations).toHaveBeenCalledTimes(3);
  });

  it('opens with the selection the address bar holds, as on Back from a turn', async () => {
    window.history.replaceState(null, '', '/admin/activity?level=turns&days=30&state=queued');
    render(<ActivityList />);
    await waitFor(() => expect(getAdminRuns).toHaveBeenCalledTimes(1));
    const request = vi.mocked(getAdminRuns).mock.lastCall![0];
    expect(request.state).toBe('queued');
    expect(requestedDays(request)).toBe(30);
    expect(Math.abs(Date.parse(request.until!) - Date.now())).toBeLessThan(60_000);
    expect(screen.getByRole('button', { name: 'Turns', pressed: true })).toBeInTheDocument();
    expect(screen.getByLabelText('Turn created')).toHaveTextContent('Last 30 days');
    expect(screen.getByLabelText('Turn result')).toHaveTextContent('queued');
    expect(getAdminConversations).not.toHaveBeenCalled();
  });

  it('keeps a linked window absolute until another window is chosen', async () => {
    window.history.replaceState(null, '', `/admin/activity?since=${since}&until=${until}&model=m`);
    render(<ActivityList />);
    await screen.findByText('No sessions match these filters.');
    chooseOption(screen.getByLabelText('Turn result'), 'Has a turn that failed');
    expect(new URLSearchParams(window.location.search).toString()).toBe(
      new URLSearchParams({ since, until, model: 'm', state: 'failed' }).toString(),
    );
    chooseOption(screen.getByLabelText('Turn created'), 'Last 90 days');
    expect(window.location.search).toBe('?days=90&model=m&state=failed');
  });

  it('follows an address it did not write, as Back and Forward on the page do', async () => {
    const view = render(<ActivityList />);
    await screen.findByText('No sessions match these filters.');
    window.history.replaceState(null, '', '/admin/activity?days=90&state=failed');
    view.rerender(<ActivityList />);
    await waitFor(() => expect(getAdminConversations).toHaveBeenCalledTimes(2));
    const request = vi.mocked(getAdminConversations).mock.lastCall![0];
    expect(request.state).toBe('failed');
    expect(requestedDays(request)).toBe(90);
    expect(screen.getByLabelText('Turn created')).toHaveTextContent('Last 90 days');
  });
});

describe('the selection as a query', () => {
  const now = new Date('2026-09-17T08:00:00Z');

  it('reads back what it writes', () => {
    for (const query of ['', 'level=turns', 'days=30', 'level=sandboxes&days=7&state=failed']) {
      expect(queryFromSelection(selectionFromQuery(query, now))).toBe(query);
    }
    const linked = `since=${encodeURIComponent(since)}&until=${encodeURIComponent(until)}&model=m`;
    expect(queryFromSelection(selectionFromQuery(linked, now))).toBe(linked);
  });

  it.each([
    'days=14',
    'days=30&since=2026-09-01T00:00:00Z',
    'days=7&unsupported=yes',
    'state=failed',
  ])('refuses a window or filter the page does not offer: %s', (query) => {
    expect(selectionFromQuery(query, now).error).not.toBeNull();
  });
});
