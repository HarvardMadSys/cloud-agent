// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { AgentConversationApi, AgentJobApi } from '@/lib/api/agents';
import { jobRow } from '@/test/agentJobs';
import { chooseRowAction, openViewOptions } from '@/test/sidebarRows';

const api = vi.hoisted(() => ({
  list: vi.fn(),
  projects: vi.fn(),
  pin: vi.fn(),
  pathname: '/',
  waiting: new Set<string>(),
}));
vi.mock('./AccountMenu', () => ({ AccountMenu: () => <div data-testid="account-menu" /> }));
vi.mock('./useSessionReview', () => ({
  useSessionReview: ({ id, state }: { id: string; state: string }) =>
    state === 'running' && api.waiting.has(id),
}));
vi.mock('next/navigation', () => ({
  usePathname: () => api.pathname,
  useSearchParams: () => new URLSearchParams(),
  useRouter: () => ({ replace: vi.fn(), prefetch: vi.fn() }),
}));
vi.mock('@/components/providers', async () => {
  const { translate } = await import('@/lib/i18n/translate');
  return {
    useAuth: () => ({ state: { user: { id: 'phone-user' } } }),
    useT: () => (key: Parameters<typeof translate>[1], vars?: Parameters<typeof translate>[2]) =>
      translate('en', key, vars),
  };
});
vi.mock('@/lib/api/agents', () => ({
  listAgentConversations: api.list,
  listAgentProjects: api.projects,
  pinAgentJob: api.pin,
  unpinAgentJob: vi.fn(),
  archiveAgentJob: vi.fn(),
  getAgentJob: vi.fn().mockRejectedValue(new Error('No selection')),
  getAgentJobThread: vi.fn().mockResolvedValue(null),
}));
const receipts = vi.hoisted(() => ({ read: [] as string[] }));
vi.mock('@/lib/api/agents/readReceipts', () => {
  const page = async () => ({
    user_id: 'phone-user',
    receipts: receipts.read.map((id) => ({
      thread_id: id,
      job_id: id,
      attempt_id: 99,
      turn_no: 99,
    })),
    next_cursor: null,
  });
  return { listAgentReadReceipts: vi.fn(page), saveAgentReadReceipts: vi.fn(page) };
});
import { AgentsSidebar } from './AgentsSidebar';
import { useTasksForYou } from './forYou';
import { DEFAULT_PREFERENCES, sidebarPreferencesKey } from './sidebarPreferences';

type Task = Partial<AgentJobApi> & { minutes?: number };

/** The first is the one that moved last. */
function tasks(list: Record<string, Task>): AgentConversationApi[] {
  return Object.entries(list).map(([id, { minutes, ...job }], index) => {
    const at = new Date(Date.now() - (minutes ?? index + 1) * 60_000).toISOString();
    return {
      job: jobRow({
        id,
        thread_id: id,
        repo: 'owner/site',
        state: 'succeeded',
        conversation_state: 'idle',
        task_prompt: id,
        ...job,
      }),
      title: id,
      archived: false,
      last_activity_at: at,
    };
  });
}

let rows: AgentConversationApi[];
beforeEach(() => {
  localStorage.clear();
  api.pathname = '/';
  api.waiting.clear();
  receipts.read = [];
  api.projects.mockResolvedValue([
    { repo: 'owner/site', task_count: 3, active_count: 0, last_activity_at: '2026-09-10' },
  ]);
  api.list.mockImplementation(
    async ({ pinned, repo, q }: { pinned?: boolean; repo?: string; q?: string }) => ({
      conversations: rows
        .filter(
          (row) =>
            (pinned === undefined || Boolean(row.job.pinned_at) === pinned) &&
            (!repo || row.job.repo === repo) &&
            (!q || row.title.includes(q)),
        )
        .map((row) => ({ ...row, job: { ...row.job } })),
      next_cursor: null,
    }),
  );
});
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

function Number() {
  const { count, waits } = useTasksForYou();
  return <output>{`${count}${waits ? ' waits' : ''}`}</output>;
}

async function open({ collapsed = false } = {}) {
  const view = render(
    <>
      <AgentsSidebar phone collapsed={collapsed} />
      <Number />
    </>,
  );
  await act(async () => {});
  return view;
}
const names = (section: string) =>
  within(screen.getByRole('region', { name: section }))
    .getAllByRole('link')
    .map((link) => link.getAttribute('aria-label')!.split(' · ')[0]);

function viewMenu() {
  openViewOptions();
  return screen.getByRole('menu', { name: 'View options' });
}

const RUNNING = { state: 'running', conversation_state: 'running' } as const;

describe('AgentsSidebar on a phone', () => {
  it('has the tasks for the reader first: those that wait, failed ones, new results', async () => {
    rows = tasks({
      result: {},
      quiet: {},
      failed: { state: 'failed', conversation_state: 'failed' },
      working: RUNNING,
      asks: RUNNING,
      stopped: { state: 'cancelled' },
    });
    receipts.read = ['quiet'];
    api.waiting.add('asks');
    await open();
    await waitFor(() => expect(names('For you')).toEqual(['asks', 'failed', 'result']));
    // Each task once.
    expect(names('Latest')).toEqual(['quiet', 'working', 'stopped']);
    expect(document.querySelector('output')).toHaveTextContent('3 waits');
  });

  it('keeps a task that has forks with them, and its fold', async () => {
    rows = tasks({ parent: {}, fork: {}, quiet: {} });
    rows[1].forked_from_thread_id = 'parent';
    receipts.read = ['fork', 'quiet'];
    await open();
    await waitFor(() => expect(names('For you')).toEqual(['parent']));
    expect(names('Latest')).toEqual(['parent', 'fork, a fork of parent', 'quiet']);
    fireEvent.click(screen.getByRole('button', { name: 'Forks of parent' }));
    expect(names('Latest')).toEqual(['parent', 'quiet']);
  });

  it('keeps its rows as the first task for the reader comes, with the focus in them', async () => {
    rows = tasks({ quiet: {}, asks: RUNNING });
    receipts.read = ['quiet'];
    const view = await open();
    const row = await screen.findByRole('link', { name: /^quiet/ });
    expect(screen.queryByRole('region', { name: 'Latest' })).toBeNull();
    row.focus();
    api.waiting.add('asks');
    view.rerender(
      <>
        <AgentsSidebar phone collapsed={false} />
        <Number />
      </>,
    );
    await waitFor(() => expect(names('For you')).toEqual(['asks']));
    expect(names('Latest')).toEqual(['quiet']);
    expect(row).toHaveFocus();
  });

  it('says in a row’s second line what its mark means', async () => {
    rows = tasks({
      failed: { state: 'failed', conversation_state: 'failed' },
      working: RUNNING,
      asks: RUNNING,
    });
    api.waiting.add('asks');
    await open();
    const line = (name: string) => screen.getByRole('link', { name: new RegExp(`^${name}`) });
    await waitFor(() => expect(line('asks')).toHaveTextContent('asksWaiting for your answer'));
    expect(line('failed')).toHaveTextContent('failedFailed · site · 1m');
    expect(line('working')).toHaveTextContent('workingRunning · site · 2m');
  });

  it('leaves out the open task, counts pinned ones where they are, and lists five', async () => {
    rows = tasks({
      open: {},
      pinned: { pinned_at: '2026-09-10T00:00:00Z' },
      ...Object.fromEntries(Array.from({ length: 6 }, (_, index) => [`new-${index}`, {}])),
    });
    api.pathname = '/open';
    await open();
    await waitFor(() =>
      expect(names('For you')).toEqual(['new-0', 'new-1', 'new-2', 'new-3', 'new-4']),
    );
    expect(names('Pinned')).toEqual(['pinned']);
    expect(names('Latest')).toEqual(['open', 'new-5']);
    expect(document.querySelector('output')).toHaveTextContent('7');
  });

  it('counts while the list is closed, and draws no row', async () => {
    rows = tasks({ result: {}, asks: RUNNING });
    api.waiting.add('asks');
    await open({ collapsed: true });
    await waitFor(() => expect(document.querySelector('output')).toHaveTextContent('2 waits'));
    expect(screen.queryByRole('link', { name: /^result/ })).toBeNull();
  });

  it('is one list until the reader asks for projects, which keep all of their tasks', async () => {
    rows = tasks({ result: {}, quiet: {} });
    receipts.read = ['quiet'];
    await open();
    await waitFor(() => expect(names('Latest')).toEqual(['quiet']));
    const menu = viewMenu();
    fireEvent.click(within(menu).getByRole('menuitemradio', { name: 'Project' }));
    // The first project is open.
    await waitFor(() => expect(screen.getAllByRole('link', { name: /^result/ })).toHaveLength(2));
    expect(names('For you')).toEqual(['result']);
    expect(localStorage.getItem(sidebarPreferencesKey('phone-user'))).toContain(
      '"groupChosen":true',
    );
  });

  it('keeps a view chosen before', async () => {
    rows = tasks({ quiet: {} });
    receipts.read = ['quiet'];
    localStorage.setItem(
      sidebarPreferencesKey('phone-user'),
      JSON.stringify({ ...DEFAULT_PREFERENCES, group: 'project', groupChosen: true }),
    );
    await open();
    expect(await screen.findByRole('button', { name: 'site' })).toBeInTheDocument();
  });

  it('has New project and Archived in the menu of its head', async () => {
    rows = tasks({ quiet: {} });
    await open();
    const menu = viewMenu();
    expect(within(menu).getByRole('menuitem', { name: 'Archived' })).toHaveAttribute(
      'href',
      '/archived',
    );
    expect(within(menu).getByRole('menuitem', { name: 'New project' })).toBeEnabled();
  });

  it('searches from its foot, and ends the search where New task comes back', async () => {
    rows = tasks({ alpha: {}, beta: {} });
    await open();
    expect(screen.getByRole('link', { name: 'New task' })).toHaveAttribute('href', '/');
    const field = screen.getByRole('textbox', { name: 'Search tasks' });
    fireEvent.focus(field);
    expect(screen.getByRole('button', { name: 'Include archived' })).toBeInTheDocument();
    fireEvent.change(field, { target: { value: 'bet' } });
    await waitFor(() => expect(screen.queryByRole('link', { name: /^alpha/ })).toBeNull());
    expect(await screen.findByRole('link', { name: /^beta/ })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Close search' }));
    expect(await screen.findByRole('link', { name: /^alpha/ })).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole('link', { name: 'New task' })).toHaveFocus());
    expect(field).toHaveValue('');
  });

  it('has as many pinned tasks after a search as before', async () => {
    const pinned_at = '2026-09-10T00:00:00Z';
    rows = tasks(
      Object.fromEntries(Array.from({ length: 17 }, (_, index) => [`pin-${index}`, { pinned_at }])),
    );
    await open();
    await waitFor(() => expect(names('Pinned')).toHaveLength(15));
    fireEvent.click(screen.getByRole('button', { name: 'Show more' }));
    expect(names('Pinned')).toHaveLength(17);
    const field = screen.getByRole('textbox', { name: 'Search tasks' });
    fireEvent.focus(field);
    fireEvent.change(field, { target: { value: 'pin-3' } });
    await waitFor(() => expect(screen.queryByRole('region', { name: 'Pinned' })).toBeNull());
    const found = await screen.findByRole('link', { name: /^pin-3/ });
    found.focus();
    fireEvent.keyDown(found, { key: 'Escape' });
    expect(screen.getByRole('heading', { name: 'Tasks' })).toHaveFocus();
    await waitFor(() => expect(names('Pinned')).toHaveLength(17));
  });

  it('moves a task that is pinned out of the others', async () => {
    rows = tasks({ result: {}, quiet: {} });
    receipts.read = ['quiet'];
    api.pin.mockImplementation(async (id: string) => {
      const pinned_at = '2026-09-10T12:00:00Z';
      rows.find((row) => row.job.id === id)!.job.pinned_at = pinned_at;
      return { thread_id: id, pinned: true, pinned_at };
    });
    await open();
    await waitFor(() => expect(names('For you')).toEqual(['result']));
    chooseRowAction('result', 'Pin task');
    await waitFor(() => expect(names('Pinned')).toEqual(['result']));
    expect(screen.queryByRole('region', { name: 'For you' })).toBeNull();
  });
});
