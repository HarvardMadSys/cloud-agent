// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import toast, { Toaster } from 'react-hot-toast';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import type { AgentConversationApi } from '@/lib/api/agents';
import { announceAgentSessionsChanged } from '@/lib/api/agentSessionEvents';
import { jobRow } from '@/test/agentJobs';
import { chooseRowAction } from '@/test/sidebarRows';

const api = vi.hoisted(() => ({
  list: vi.fn(),
  projects: vi.fn(),
  archive: vi.fn(),
  restore: vi.fn(),
}));
vi.mock('./AccountMenu', () => ({ AccountMenu: () => null }));
vi.mock('next/navigation', () => ({
  usePathname: () => '/',
  useSearchParams: () => new URLSearchParams(),
  useRouter: () => ({ replace: vi.fn() }),
}));
vi.mock('@/components/providers', async () => {
  const { translate } = await import('@/lib/i18n/translate');
  const t = (key: Parameters<typeof translate>[1], vars?: Parameters<typeof translate>[2]) =>
    translate('en', key, vars);
  return { useAuth: () => ({ state: { user: { id: 'ada' } } }), useT: () => t };
});
vi.mock('@/lib/api/agents', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/agents')>()),
  listAgentConversations: api.list,
  listAgentProjects: api.projects,
  archiveAgentJob: api.archive,
  restoreAgentJob: api.restore,
}));
vi.mock('@/lib/api/agents/readReceipts', () => ({
  listAgentReadReceipts: vi.fn(async () => ({ user_id: 'ada', receipts: [], next_cursor: null })),
  saveAgentReadReceipts: vi.fn(async () => ({ user_id: 'ada', receipts: [], next_cursor: null })),
}));
import { AgentsSidebar } from './AgentsSidebar';

const conversation = (id: string): AgentConversationApi => ({
  job: jobRow({
    id,
    thread_id: `thread-${id}`,
    turn_no: 1,
    repo: 'owner/repo',
    state: 'succeeded',
    task_prompt: 'Follow-up',
    created_at: '2026-09-01T00:00:00Z',
  }),
  title: `Task ${id}`,
  archived: false,
  last_activity_at: '2026-09-01T00:00:00Z',
});

let archived: string[] = [];
let reads = 0;

beforeEach(() => {
  // The toaster asks it about reduced motion.
  vi.stubGlobal('matchMedia', () => ({ matches: true }));
  localStorage.clear();
  archived = [];
  api.list.mockImplementation(async ({ pinned }: { pinned?: boolean }) => ({
    conversations: pinned
      ? []
      : ['a', 'b'].filter((id) => !archived.includes(id)).map(conversation),
    next_cursor: null,
  }));
  api.projects.mockImplementation(async () => [
    {
      repo: 'owner/repo',
      task_count: 2,
      active_count: 0,
      last_activity_at: null,
      refresh_token: `read-${(reads += 1)}`,
      membership_token: 'members',
    },
  ]);
  api.archive.mockImplementation(async (id: string) => {
    archived.push(id);
    announceAgentSessionsChanged({ threadIds: [`thread-${id}`], archived: true });
  });
  api.restore.mockImplementation(async (id: string) => {
    archived = archived.filter((one) => one !== id);
    announceAgentSessionsChanged({ threadIds: [`thread-${id}`], archived: false });
  });
});
afterEach(() => {
  act(() => toast.remove());
  cleanup();
  vi.unstubAllGlobals();
  vi.resetAllMocks();
});

async function archiveFirst() {
  render(
    <>
      <AgentsSidebar />
      <Toaster />
    </>,
  );
  await screen.findByRole('link', { name: 'Task a' });
  chooseRowAction('Task a', 'Archive task');
  await waitFor(() => expect(screen.queryByRole('link', { name: 'Task a' })).toBeNull());
  return screen.findByRole('button', { name: 'Undo' });
}

it('offers Undo after an archive, which puts the row back', async () => {
  const undo = await archiveFirst();
  expect(screen.getByText('Task archived')).toBeInTheDocument();
  fireEvent.click(undo);
  expect(api.restore).toHaveBeenCalledWith('a');
  expect(await screen.findByRole('link', { name: 'Task a' })).toBeInTheDocument();
});

it('says when Undo failed, and tries again', async () => {
  api.restore.mockRejectedValueOnce(new Error('refused'));
  fireEvent.click(await archiveFirst());
  fireEvent.click(await screen.findByRole('button', { name: 'Retry' }));
  expect(api.restore).toHaveBeenCalledTimes(2);
  expect(await screen.findByRole('link', { name: 'Task a' })).toBeInTheDocument();
});

it('keeps the rows it has read while collapsed, reads none there, and shows them at once', async () => {
  const view = render(<AgentsSidebar />);
  await screen.findByRole('link', { name: 'Task a' });
  view.rerender(<AgentsSidebar collapsed />);
  expect(screen.queryByText('Task a')).toBeNull();
  expect(document.getElementById('agents-sidebar')).toBeNull();
  api.list.mockClear();
  await act(async () => announceAgentSessionsChanged({ threadIds: [], title: 'Changed' }));
  expect(api.list).not.toHaveBeenCalledWith(
    expect.objectContaining({ repo: 'owner/repo' }),
    expect.anything(),
  );

  // Before any read can finish.
  api.list.mockImplementation(() => new Promise(() => {}));
  view.rerender(<AgentsSidebar />);
  expect(screen.getByRole('link', { name: 'Task a' })).toBeInTheDocument();
  expect(screen.queryByText('Loading…')).toBeNull();
});
