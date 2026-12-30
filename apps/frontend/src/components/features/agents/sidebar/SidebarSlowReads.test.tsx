// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import type { AgentConversationApi } from '@/lib/api/agents';
import type { AgentProjectApi } from '@/lib/api/agents/threads';
import { announceAgentSessionsChanged } from '@/lib/api/agentSessionEvents';
import { jobRow } from '@/test/agentJobs';
import { readNothingAhead } from '@/test/readNothingAhead';

const api = vi.hoisted(() => ({ list: vi.fn(), projects: vi.fn() }));
// The account menu loads the profile and has its own tests.
vi.mock('./AccountMenu', () => ({ AccountMenu: () => <div data-testid="account-menu" /> }));
vi.mock('next/navigation', () => ({
  usePathname: () => '/',
  useSearchParams: () => new URLSearchParams(),
  useRouter: () => ({ replace: vi.fn(), prefetch: vi.fn() }),
}));
vi.mock('@/components/providers', async () => {
  const { translate } = await import('@/lib/i18n/translate');
  const t = (key: Parameters<typeof translate>[1], vars?: Parameters<typeof translate>[2]) =>
    translate('en', key, vars);
  return {
    useAuth: () => ({ state: { user: { id: 'alice' } } }),
    useT: () => t,
    useLocale: () => ({ locale: 'en', t }),
  };
});
vi.mock('@/lib/api/agents', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/agents')>()),
  listAgentConversations: api.list,
  listAgentProjects: api.projects,
}));
vi.mock('@/lib/api/agents/readReceipts', () => {
  const none = vi.fn(async () => ({ user_id: 'alice', receipts: [], next_cursor: null }));
  return { listAgentReadReceipts: none, saveAgentReadReceipts: none };
});
import { PUSH_BATCH_MS, receiveThreadChange, resetAgentPush, setAgentPushLive } from '../agentPush';
import { AgentsSidebar } from './AgentsSidebar';
import { DEFAULT_PREFERENCES, sidebarPreferencesKey } from './sidebarPreferences';

type ListOptions = { repo?: string; pinned?: boolean; cursor?: string; limit: number };

/** What the server holds: how many tasks each project has, and a word in all of their titles. */
let server: { projects: Record<string, number>; word: string };
/** How long an answer to a read sent now takes. */
let answerMs: number;
/** The same for a read of the projects, where that differs. */
let projectsMs: number | null;
let snapshots = 0;

function conversation(repo: string, index: number): AgentConversationApi {
  const id = `${repo.split('/')[1]}-${index}`;
  return {
    job: jobRow({
      id,
      thread_id: `thread-${id}`,
      turn_no: 1,
      repo,
      state: 'running',
      conversation_state: 'running',
      task_prompt: 'Follow-up',
    }),
    title: `${server.word} ${id}`,
    archived: false,
    last_activity_at: new Date(Date.UTC(2026, 8, 1) - index * 60_000).toISOString(),
  };
}

/** The server's answer as it was when the read was sent, unless the page gives it up first. */
async function answered<T>(answer: T, signal?: AbortSignal, ms = answerMs): Promise<T> {
  await new Promise<void>((resolve, reject) => {
    signal?.addEventListener('abort', () => reject(signal.reason), { once: true });
    if (ms) setTimeout(resolve, ms);
    else resolve();
  });
  return answer;
}

readNothingAhead();

beforeEach(() => {
  vi.useFakeTimers();
  resetAgentPush();
  localStorage.clear();
  server = { projects: { 'owner/repo': 2 }, word: 'Old' };
  answerMs = 0;
  projectsMs = null;
  api.projects.mockImplementation((_archived: boolean, signal?: AbortSignal) =>
    answered(
      Object.entries(server.projects).map(
        ([repo, count]): AgentProjectApi => ({
          repo,
          task_count: count,
          active_count: count,
          last_activity_at: '2026-09-01T00:00:00Z',
          // Its tasks run, so every read of the projects finds that they moved.
          refresh_token: `refresh-${(snapshots += 1)}`,
          membership_token: 'members',
        }),
      ),
      signal,
      projectsMs ?? answerMs,
    ),
  );
  api.list.mockImplementation(
    ({ repo, pinned, cursor, limit }: ListOptions, signal?: AbortSignal) => {
      const listed = Object.entries(pinned ? {} : server.projects).filter(
        ([name]) => !repo || name === repo,
      );
      const all = listed.flatMap(([name, count]) =>
        Array.from({ length: count }, (_, index) => conversation(name, index)),
      );
      const start = Number(cursor ?? 0);
      const end = start + limit;
      return answered(
        {
          conversations: all.slice(start, end),
          next_cursor: end < all.length ? String(end) : null,
        },
        signal,
      );
    },
  );
});
afterEach(() => {
  cleanup();
  resetAgentPush();
  vi.useRealTimers();
  vi.resetAllMocks();
});

/** Let `seconds` pass. The page draws only between two steps. */
async function pass(seconds: number) {
  for (let second = 0; second < seconds; second += 1)
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1_000);
    });
}

const prefer = (preferences: Partial<typeof DEFAULT_PREFERENCES>) =>
  localStorage.setItem(
    sidebarPreferencesKey('alice'),
    JSON.stringify({ ...DEFAULT_PREFERENCES, ...preferences }),
  );

/** The sidebar with its first lists read, which the server answered at once. */
async function shown() {
  render(<AgentsSidebar />);
  for (let step = 0; step < 4; step += 1) await act(async () => vi.advanceTimersByTimeAsync(0));
  expect(screen.getByText('Old repo-0')).toBeInTheDocument();
  api.list.mockClear();
  api.projects.mockClear();
}

const showMore = () =>
  act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Show more' }));
  });

it.each(['project', 'flat'] as const)(
  'shows answers that take longer than its timer, with the list by %s',
  async (group) => {
    prefer({ group });
    await shown();
    server = { projects: { 'owner/repo': 2, 'owner/new': 1 }, word: 'New' };
    answerMs = 15_000;
    await pass(60);
    expect(screen.getByText('New repo-0')).toBeInTheDocument();
    if (group === 'project') expect(screen.getByTitle('owner/new')).toBeInTheDocument();
  },
);

it('waits for the search, though the projects are answered sooner', async () => {
  await shown();
  fireEvent.click(screen.getByRole('button', { name: 'Search and filter tasks' }));
  fireEvent.change(screen.getByRole('textbox', { name: 'Search tasks' }), {
    target: { value: 'repo' },
  });
  await pass(3);
  expect(screen.getByRole('link', { name: /Old repo-1/ })).toBeInTheDocument();
  server.word = 'New';
  answerMs = 15_000;
  projectsMs = 100;
  await pass(40);
  expect(screen.getByRole('link', { name: /New repo-1/ })).toBeInTheDocument();
});

it('waits for every project whose list is still queued', async () => {
  const names = Array.from({ length: 12 }, (_, index) => `owner/p${index}`);
  server.projects = { 'owner/repo': 1, ...Object.fromEntries(names.map((name) => [name, 1])) };
  prefer({ expanded: Object.fromEntries(names.map((name) => [name, true])) });
  await shown();
  await pass(2);
  server.word = 'New';
  answerMs = 14_000;
  // The projects, and then thirteen lists, two at a time.
  await pass(10 + 14 + 7 * 14 + 2);
  expect(screen.queryByText(/^Old/)).not.toBeInTheDocument();
  expect(api.projects).toHaveBeenCalledTimes(1);
});

it('reads at once for a change, though a read is still out, and shows only the newer answer', async () => {
  await shown();
  answerMs = 15_000;
  await pass(12);
  expect(api.projects).toHaveBeenCalledTimes(1);
  server.word = 'New';
  await act(async () => {
    receiveThreadChange({ id: 'thread-repo-0', revision: 1, title: 'New repo-0' });
    await vi.advanceTimersByTimeAsync(PUSH_BATCH_MS);
  });
  expect(api.projects).toHaveBeenCalledTimes(2);
  // When the first answer would have come, and past the timer's next turn.
  await pass(14);
  expect(screen.getByText('Old repo-1')).toBeInTheDocument();
  expect(api.projects).toHaveBeenCalledTimes(2);
  await pass(20);
  expect(screen.getByText('New repo-1')).toBeInTheDocument();
});

/** A task's stored answers move only its activity, once its first push is known. */
let revision = 0;
const answers = () =>
  act(async () => {
    revision += 1;
    receiveThreadChange({
      id: 'thread-repo-0',
      revision,
      title: 'Old repo-0',
      updated_at: new Date(Date.UTC(2026, 8, 2) + revision * 1_000).toISOString(),
    });
    await vi.advanceTimersByTimeAsync(PUSH_BATCH_MS);
  });

it('shows answers slower than the window for activity while a task keeps answering', async () => {
  setAgentPushLive(true);
  await shown();
  await answers();
  server = { projects: { 'owner/repo': 2, 'owner/new': 1 }, word: 'New' };
  answerMs = 20_000;
  for (let seconds = 0; seconds < 55; seconds += 5) {
    await answers();
    await pass(5);
  }
  expect(screen.getByTitle('owner/new')).toBeInTheDocument();
});

it('reads for activity that came while another read was out, once that is answered', async () => {
  setAgentPushLive(true);
  await shown();
  answerMs = 20_000;
  // The first push of a task may change its row, so it reads at once.
  await answers();
  expect(api.projects).toHaveBeenCalledTimes(1);
  await answers();
  await pass(16);
  expect(api.projects).toHaveBeenCalledTimes(1);
  await pass(35);
  expect(api.projects).toHaveBeenCalledTimes(2);
});

it.each([
  ['the timer', false, 10],
  ['activity', true, 15],
])('reads at once in a tab shown again after %s came due in it', async (_, pushLive, due) => {
  const visibility = vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('visible');
  setAgentPushLive(pushLive);
  await shown();
  await answers();
  answerMs = 30_000;
  await answers();
  if (pushLive) act(() => announceAgentSessionsChanged({ threadIds: ['thread-elsewhere'] }));
  else await pass(11);
  api.projects.mockClear();

  visibility.mockReturnValue('hidden');
  fireEvent(document, new Event('visibilitychange'));
  await pass(due);
  expect(api.projects).not.toHaveBeenCalled();
  await act(async () => {
    visibility.mockReturnValue('visible');
    fireEvent(document, new Event('visibilitychange'));
  });
  expect(api.projects).toHaveBeenCalledTimes(1);
  visibility.mockRestore();
});

it('does not wait for a read of the projects that a newer one replaced', async () => {
  await shown();
  projectsMs = 60 * 60_000;
  await pass(12);
  expect(api.projects).toHaveBeenCalledTimes(1);
  projectsMs = 0;
  await act(async () => {
    receiveThreadChange({ id: 'thread-repo-0', revision: 1, title: 'New repo-0' });
    await vi.advanceTimersByTimeAsync(PUSH_BATCH_MS);
  });
  expect(api.projects).toHaveBeenCalledTimes(2);
  await pass(10);
  expect(api.projects).toHaveBeenCalledTimes(3);
});

it('gives a read up that has no answer after a minute', async () => {
  await shown();
  answerMs = 60 * 60_000;
  await pass(12);
  expect(api.projects).toHaveBeenCalledTimes(1);
  answerMs = 0;
  server.word = 'New';
  await pass(50);
  expect(api.projects).toHaveBeenCalledTimes(1);
  await pass(10);
  expect(screen.getByText('New repo-1')).toBeInTheDocument();
});

it.each(['project', 'flat'] as const)(
  'keeps a "show more" under way as the timer comes round, with the list by %s',
  async (group) => {
    prefer({ group });
    server.projects = { 'owner/repo': 120 };
    await shown();
    // A project draws the rows it has, fifteen at a time, before it reads more.
    if (group === 'project') for (let page = 0; page < 2; page += 1) await showMore();
    expect(api.list).not.toHaveBeenCalled();
    answerMs = 15_000;
    await pass(8);
    await showMore();
    expect(api.list).toHaveBeenCalledTimes(1);
    await pass(16);
    expect(screen.getByText('Old repo-55')).toBeInTheDocument();
  },
);

it('reads the page a "show more" asked for along with the project that moved meanwhile', async () => {
  server.projects = { 'owner/repo': 120 };
  await shown();
  for (let page = 0; page < 2; page += 1) await showMore();
  answerMs = 15_000;
  // The timer's read of the projects is out, and will find that this one's tasks moved.
  await pass(12);
  await showMore();
  await pass(30);
  expect(screen.getByText('Old repo-55')).toBeInTheDocument();
});
