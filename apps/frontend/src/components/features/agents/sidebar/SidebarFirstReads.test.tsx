// @vitest-environment jsdom
// The page's own requests, answered by a stand-in for the API: whether a first read succeeded is
// known only where it is sent.
import '@testing-library/jest-dom/vitest';
import { act, cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { OPENING_READ_LOST_MS } from '@/lib/api/openingReads';
import { jobRow } from '@/test/agentJobs';
import { readNothingAhead } from '@/test/readNothingAhead';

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
  usePathname: () => '/',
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
vi.mock('@/lib/api/agents/readReceipts', () => ({
  listAgentReadReceipts: vi.fn(async () => ({ user_id: 'alice', receipts: [], next_cursor: null })),
  saveAgentReadReceipts: vi.fn(async () => ({ user_id: 'alice', receipts: [], next_cursor: null })),
}));
import { AgentsSidebar } from './AgentsSidebar';
import { resetAgentPush, useAgentChangeStream } from '../agentPush';

readNothingAhead();

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
const conversation = {
  job: jobRow({
    id: 'a',
    thread_id: 'thread-a',
    turn_no: 1,
    repo: 'owner/repo',
    state: 'succeeded',
    conversation_state: 'idle',
    task_prompt: 'Task a',
    created_at: '2026-09-01T00:00:00Z',
    pinned_at: '2026-09-01T00:00:00Z',
  }),
  title: 'Task a',
  archived: false,
  last_activity_at: '2026-09-01T00:00:00Z',
};
const project = {
  repo: 'owner/repo',
  task_count: 1,
  active_count: 0,
  last_activity_at: '2026-09-01T00:00:00Z',
  refresh_token: 'refresh',
  membership_token: 'members',
};

/** The lists the sidebar asked for, in order. */
const lists: string[] = [];
/** What answers a list in place of the healthy server. */
let instead: ((init?: RequestInit) => Promise<Response>) | null = null;
let hello: () => Promise<void>;

beforeEach(() => {
  resetAgentPush();
  localStorage.clear();
  lists.length = 0;
  instead = null;
  const connected: ReadableStreamDefaultController<Uint8Array>[] = [];
  hello = () =>
    act(async () => {
      const said = { live: true, quiet_ms: Math.ceil(performance.now()) + 60_000 };
      connected[0].enqueue(
        new TextEncoder().encode(`event: hello\ndata: ${JSON.stringify(said)}\n\n`),
      );
    });
  vi.stubGlobal('fetch', async (input: string, init?: RequestInit) => {
    const { pathname, searchParams } = new URL(input, 'http://page.test');
    if (pathname.endsWith('/changes'))
      return new Response(
        new ReadableStream<Uint8Array>({ start: (stream) => void connected.push(stream) }),
      );
    if (pathname.endsWith('/task-groups') || pathname.endsWith('/search/tasks')) {
      lists.push(pathname);
      if (instead) return instead(init);
      if (pathname.endsWith('/task-groups')) return json({ projects: [project] });
      const pinned = searchParams.get('pinned') === 'true';
      return json({ conversations: pinned ? [conversation] : [], next_cursor: null });
    }
    return json({ detail: 'Not found' }, 404);
  });
});
afterEach(() => {
  cleanup();
  resetAgentPush();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

function open() {
  function Page() {
    useAgentChangeStream('alice');
    return <AgentsSidebar />;
  }
  render(<Page />);
}
const later = (ms: number) => act(async () => vi.advanceTimersByTimeAsync(ms));

it('reads the lists again at a quiet hello if their first reads failed', async () => {
  instead = async () => json({ detail: 'Internal error' }, 500);
  open();
  expect((await screen.findAllByRole('alert')).length).toBeGreaterThan(0);
  // The server is well again, and nothing of the owner's changed meanwhile.
  instead = null;
  await hello();
  expect(await screen.findByRole('link', { name: /Task a/ })).toBeInTheDocument();
  expect(await screen.findByTitle('owner/repo')).toBeInTheDocument();
  await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument());
});

it('replaces first reads that hang, and only once they are taken as lost', async () => {
  vi.useFakeTimers();
  instead = (init) =>
    new Promise((_, reject) =>
      init?.signal?.addEventListener('abort', () =>
        reject(new DOMException('aborted', 'AbortError')),
      ),
    );
  open();
  await later(0);
  const asked = lists.length;
  expect(asked).toBeGreaterThan(0);
  await hello();
  instead = null;
  await later(OPENING_READ_LOST_MS - 1);
  expect(lists).toHaveLength(asked);
  await later(5_000);
  expect(screen.getByRole('link', { name: /Task a/ })).toBeInTheDocument();
  expect(screen.getByTitle('owner/repo')).toBeInTheDocument();
});
