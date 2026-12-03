// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import type { AgentConversationApi, AgentJobApi } from '@/lib/api/agents';
import type { AgentProjectApi } from '@/lib/api/agents/threads';
import { jobRow } from '@/test/agentJobs';

const api = vi.hoisted(() => ({
  list: vi.fn(),
  projects: vi.fn(),
  get: vi.fn(),
  thread: vi.fn(),
  pathname: '/',
}));
// The account menu loads the profile and has its own tests.
vi.mock('./AccountMenu', () => ({ AccountMenu: () => <div data-testid="account-menu" /> }));
// jsdom never prefetches, so the anchor shows the prefetch each link asked for.
vi.mock('next/link', () => ({
  default: ({
    href,
    prefetch,
    children,
    ...props
  }: React.ComponentProps<'a'> & { prefetch?: boolean | null }) => (
    <a href={typeof href === 'string' ? href : ''} data-prefetch={String(prefetch)} {...props}>
      {children}
    </a>
  ),
}));
vi.mock('next/navigation', () => ({
  usePathname: () => api.pathname,
  useSearchParams: () => new URLSearchParams(),
  useRouter: () => ({ replace: vi.fn() }),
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
  getAgentJob: api.get,
  getAgentJobThread: api.thread,
}));
vi.mock('@/lib/api/agents/readReceipts', () => ({
  listAgentReadReceipts: vi.fn(async () => ({ user_id: 'alice', receipts: [], next_cursor: null })),
  saveAgentReadReceipts: vi.fn(async () => ({ user_id: 'alice', receipts: [], next_cursor: null })),
}));
import { AgentsSidebar } from './AgentsSidebar';
import { receiveSync, resetAgentPush, setAgentPushLive } from '../agentPush';

function conversation(id: string): AgentConversationApi {
  return {
    job: jobRow({
      id,
      thread_id: `thread-${id}`,
      turn_no: 1,
      repo: 'owner/repo',
      state: 'succeeded',
      conversation_state: 'idle',
      task_prompt: 'Follow-up',
      created_at: '2026-09-01T00:00:00Z',
    }),
    title: `Task ${id}`,
    archived: false,
    last_activity_at: '2026-09-01T00:00:00Z',
  };
}
const rows = [conversation('a'), conversation('b')];
let projectReads = 0;
/** The project as the server lists it, each read with a new refresh token. */
const project = (): AgentProjectApi => ({
  repo: 'owner/repo',
  task_count: 2,
  active_count: 0,
  last_activity_at: '2026-09-01T00:00:00Z',
  refresh_token: `refresh-${(projectReads += 1)}`,
  membership_token: 'members',
});

beforeEach(() => {
  resetAgentPush();
  localStorage.clear();
  api.pathname = '/a';
  api.list.mockResolvedValue({ conversations: rows, next_cursor: null });
  api.projects.mockImplementation(async () => [project()]);
  api.get.mockImplementation(async (id: string) => rows.find((row) => row.job.id === id)!.job);
  api.thread.mockImplementation(async (id: string) => ({
    thread_id: `thread-${id}`,
    title: `Task ${id}`,
    jobs: [rows.find((row) => row.job.id === id)!.job as AgentJobApi],
  }));
});
afterEach(() => {
  cleanup();
  resetAgentPush();
  vi.resetAllMocks();
});

/** Render the sidebar on the first conversation and let its first reads land. */
async function shown() {
  const view = render(<AgentsSidebar />);
  await screen.findByRole('link', { name: 'Task b' });
  await waitFor(() => expect(api.get).toHaveBeenCalledWith('a'));
  await act(async () => {});
  api.list.mockClear();
  api.projects.mockClear();
  return view;
}

async function moveTo(view: ReturnType<typeof render>, pathname: string) {
  api.pathname = pathname;
  view.rerender(<AgentsSidebar />);
  await waitFor(() => expect(api.get).toHaveBeenCalledWith(pathname.slice(1)));
  await act(async () => {});
}

it('prefetches neither the archive nor a conversation', async () => {
  await shown();
  expect(screen.getByRole('link', { name: 'Archived' })).toHaveAttribute('data-prefetch', 'false');
  expect(screen.getByRole('link', { name: 'Task b' })).toHaveAttribute('data-prefetch', 'false');
});

it('reads neither list on a conversation switch while the change stream flows', async () => {
  setAgentPushLive(true);
  const view = await shown();
  await moveTo(view, '/b');
  await moveTo(view, '/a');
  expect(api.list).not.toHaveBeenCalled();
  expect(api.projects).not.toHaveBeenCalled();
});

it('reads both lists on a conversation switch while the change stream is down', async () => {
  const view = await shown();
  await moveTo(view, '/b');
  await waitFor(() => expect(api.projects).toHaveBeenCalledOnce());
  expect(api.list).toHaveBeenCalled();
});

it('reads both lists once the stream reconnects', async () => {
  setAgentPushLive(true);
  const view = await shown();
  await moveTo(view, '/b');
  act(() => setAgentPushLive(false));
  act(() => {
    setAgentPushLive(true);
    receiveSync();
  });
  await waitFor(() => expect(api.projects).toHaveBeenCalledOnce());
  expect(api.list).toHaveBeenCalled();
});

// The settings pages hide the sidebar, and no push refreshes it there. Its
// lists read again as they are enabled once more, not on the move: coming back
// to the page it left, the usual case, is no move at all.
it.each([
  ['the conversation it left', '/a'],
  ['another conversation', '/b'],
])('reads every list when the sidebar comes back from settings to %s', async (_, back) => {
  setAgentPushLive(true);
  const view = await shown();
  api.pathname = '/settings/plugins';
  view.rerender(<AgentsSidebar settingsNavigation={{ backHref: '/a' }} />);
  await act(async () => {});
  expect(api.projects).not.toHaveBeenCalled();
  expect(api.list).not.toHaveBeenCalled();
  await moveTo(view, back);
  await waitFor(() => {
    expect(api.projects).toHaveBeenCalled();
    expect(api.list).toHaveBeenCalledWith(
      expect.objectContaining({ pinned: true }),
      expect.any(AbortSignal),
    );
    expect(api.list).toHaveBeenCalledWith(
      expect.objectContaining({ repo: 'owner/repo' }),
      expect.any(AbortSignal),
    );
  });
});
