// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import type { AgentConversationApi, AgentJobApi } from '@/lib/api/agents';
import type { AgentProjectApi } from '@/lib/api/agents/threads';
import { jobRow } from '@/test/agentJobs';
import { readNothingAhead } from '@/test/readNothingAhead';

const api = vi.hoisted(() => ({
  list: vi.fn(),
  projects: vi.fn(),
  get: vi.fn(),
  thread: vi.fn(),
  changes: vi.fn(),
  pathname: '/',
}));
// The account menu loads the profile and has its own tests.
vi.mock('./AccountMenu', () => ({ AccountMenu: () => <div data-testid="account-menu" /> }));
// jsdom never prefetches, so the anchor shows the prefetch each link asked for.
vi.mock('next/link', () => ({
  default: ({
    href,
    prefetch,
    onNavigate: _onNavigate,
    children,
    ...props
  }: React.ComponentProps<'a'> & { prefetch?: boolean | null; onNavigate?: unknown }) => (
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
vi.mock('@/lib/api/client', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/client')>()),
  fetchWithAuth: api.changes,
}));
vi.mock('@/lib/api/agents/readReceipts', () => ({
  listAgentReadReceipts: vi.fn(async () => ({ user_id: 'alice', receipts: [], next_cursor: null })),
  saveAgentReadReceipts: vi.fn(async () => ({ user_id: 'alice', receipts: [], next_cursor: null })),
}));
import { AgentsSidebar } from './AgentsSidebar';
import {
  receiveJobChange,
  receiveSync,
  receiveThreadChange,
  resetAgentPush,
  setAgentPushLive,
  useAgentChangeStream,
} from '../agentPush';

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
/** When the server says each pinned conversation was pinned, by its turn. */
const pins = new Map<string, string>();
/** A conversation's turn as the server returns it now. */
const job = (id: string): AgentJobApi => ({
  ...rows.find((row) => row.job.id === id)!.job,
  pinned_at: pins.get(id) ?? null,
});
let projectReads = 0;
/** A project as the server lists it, each read with a new refresh token. */
const project = (fields: Partial<AgentProjectApi> = {}): AgentProjectApi => ({
  repo: 'owner/repo',
  task_count: 2,
  active_count: 0,
  last_activity_at: '2026-09-01T00:00:00Z',
  refresh_token: `refresh-${(projectReads += 1)}`,
  membership_token: 'members',
  ...fields,
});

readNothingAhead();

beforeEach(() => {
  resetAgentPush();
  localStorage.clear();
  pins.clear();
  api.pathname = '/a';
  api.list.mockImplementation(async ({ pinned }: { pinned?: boolean }) => ({
    conversations: rows
      .map((row) => ({ ...row, job: job(row.job.id) }))
      .filter((row) => pinned === undefined || Boolean(row.job.pinned_at) === pinned),
    next_cursor: null,
  }));
  api.projects.mockImplementation(async () => [project()]);
  api.get.mockImplementation(async (id: string) => job(id));
  api.thread.mockImplementation(async (id: string) => ({
    thread_id: `thread-${id}`,
    title: `Task ${id}`,
    jobs: [job(id)],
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
  expect(screen.getByRole('link', { name: 'Archived' })).toHaveAttribute('data-prefetch', 'true');
  expect(screen.getByRole('link', { name: 'Task b' })).toHaveAttribute('data-prefetch', 'false');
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

// The settings pages hide the sidebar, and no push refreshes it there: its lists read again once
// enabled.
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

// While the stream flows a switch reads nothing, so what another tab changes
// reaches the sidebar only through the push: its own refresh reads the lists.
it('shows a pin made in another tab while the stream flows, with no switch', async () => {
  setAgentPushLive(true);
  const view = await shown();
  expect(screen.queryByRole('region', { name: 'Pinned' })).not.toBeInTheDocument();
  pins.set('b', '2026-09-02T00:00:00Z');
  act(() =>
    receiveThreadChange({ id: 'thread-b', revision: 1, title: 'Task b', pinned_at: pins.get('b') }),
  );
  const pinned = await screen.findByRole('region', { name: 'Pinned' });
  expect(within(pinned).getByRole('link', { name: /Task b/ })).toBeInTheDocument();
  expect(screen.getAllByRole('link', { name: /Task b/ })).toHaveLength(1);
  // The push's refresh read each list once: the pins, the projects, and the
  // expanded project, whose refresh token the projects' read moved.
  await waitFor(() =>
    expect(api.list).toHaveBeenCalledWith(
      expect.objectContaining({ repo: 'owner/repo' }),
      expect.any(AbortSignal),
    ),
  );
  await act(async () => {});
  expect(api.list).toHaveBeenCalledTimes(2);
  expect(api.list).toHaveBeenCalledWith(
    expect.objectContaining({ pinned: true }),
    expect.any(AbortSignal),
  );
  expect(api.projects).toHaveBeenCalledOnce();
  api.list.mockClear();
  api.projects.mockClear();
  await moveTo(view, '/b');
  expect(
    within(screen.getByRole('region', { name: 'Pinned' })).getByRole('link', { name: /Task b/ }),
  ).toHaveAttribute('aria-current', 'page');
  expect(api.list).not.toHaveBeenCalled();
  expect(api.projects).not.toHaveBeenCalled();
});

it('adds the project another tab starts a conversation in, and drops it once that is archived', async () => {
  setAgentPushLive(true);
  await shown();
  const folders = () =>
    [...document.querySelectorAll<HTMLElement>('[data-reorder-project]')].map(
      (folder) => folder.title,
    );
  expect(folders()).toEqual(['owner/repo']);
  api.projects.mockImplementation(async () => [
    project({
      repo: 'owner/other',
      task_count: 1,
      active_count: 1,
      last_activity_at: '2026-09-02T00:00:00Z',
      membership_token: 'other',
    }),
    project(),
  ]);
  act(() => {
    receiveThreadChange({ id: 'thread-c', revision: 1, title: 'Task c' });
    receiveJobChange({ id: 'c', thread_id: 'thread-c', revision: 1, state: 'queued' });
  });
  await waitFor(() => expect(folders()).toEqual(['owner/other', 'owner/repo']));
  expect(
    within(screen.getByTitle('owner/other')).getByLabelText('1 running or queued'),
  ).toBeInTheDocument();
  expect(api.projects).toHaveBeenCalledOnce();
  api.projects.mockImplementation(async () => [project()]);
  act(() =>
    receiveThreadChange({
      id: 'thread-c',
      revision: 2,
      title: 'Task c',
      archived_at: '2026-09-02T00:05:00Z',
    }),
  );
  await waitFor(() => expect(folders()).toEqual(['owner/repo']));
  expect(api.projects).toHaveBeenCalledTimes(2);
});

/** The API's change stream: it knows when the owner's last change was, and pushes later ones. */
function changeStream() {
  const encoder = new TextEncoder();
  const connections: ReadableStreamDefaultController<Uint8Array>[] = [];
  let changedAt = -10_000;
  api.changes.mockImplementation(
    async () =>
      new Response(
        new ReadableStream<Uint8Array>({
          start: (connection) => void connections.push(connection),
        }),
      ),
  );
  const send = (event: string, data: object) =>
    act(async () =>
      connections
        .at(-1)!
        .enqueue(encoder.encode(`event: ${event}\ndata: ${JSON.stringify(data)}\n\n`)),
    );
  return {
    connections,
    changed: () => (changedAt = performance.now()),
    hello: () => send('hello', { live: true, quiet_ms: Math.floor(performance.now() - changedAt) }),
    push: (data: object) => send('thread', data),
  };
}

/** Open the page: the sidebar reads its lists while the change stream still connects. */
async function opened() {
  function Page() {
    useAgentChangeStream('alice');
    return <AgentsSidebar />;
  }
  render(<Page />);
  await screen.findByRole('link', { name: 'Task b' });
  await waitFor(() => expect(api.changes).toHaveBeenCalledOnce());
  await act(async () => {});
}
/** Longer than changes are held to be delivered together. */
const delivered = () => act(async () => new Promise((resolve) => setTimeout(resolve, 400)));
const pinB = () => pins.set('b', '2026-09-02T00:00:00Z');

it('reads the lists once as the page opens, and shows what changes from then on', async () => {
  const stream = changeStream();
  await opened();
  const reads = [api.list.mock.calls.length, api.projects.mock.calls.length];
  await stream.hello();
  await delivered();
  expect([api.list.mock.calls.length, api.projects.mock.calls.length]).toEqual(reads);

  pinB();
  await stream.push({ id: 'thread-b', revision: 1, title: 'Task b', pinned_at: pins.get('b') });
  expect(await screen.findByRole('region', { name: 'Pinned' })).toBeInTheDocument();
});

it('shows a change made after the first read and before the stream was up', async () => {
  const stream = changeStream();
  await opened();
  pinB();
  stream.changed();
  await delivered();
  expect(screen.queryByRole('region', { name: 'Pinned' })).not.toBeInTheDocument();
  await stream.hello();
  expect(await screen.findByRole('region', { name: 'Pinned' })).toBeInTheDocument();
});

it('reads the lists again after a break, whatever the stream says of it', async () => {
  const stream = changeStream();
  await opened();
  await stream.hello();
  await delivered();
  // No quiet time is taken for a connection that comes after a break.
  pinB();
  await act(async () => stream.connections[0].close());
  await waitFor(() => expect(stream.connections).toHaveLength(2), { timeout: 3_000 });
  await stream.hello();
  expect(await screen.findByRole('region', { name: 'Pinned' })).toBeInTheDocument();
});
