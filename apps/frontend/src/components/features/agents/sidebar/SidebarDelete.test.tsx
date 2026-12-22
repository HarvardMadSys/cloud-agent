// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import type { AgentConversationApi } from '@/lib/api/agents';
import { APIError } from '@/lib/utils/errors';
import { jobRow } from '@/test/agentJobs';

// Permanent deletion is in a row's More menu, never a button of the row, and
// nothing is sent before the owner confirms.

const api = vi.hoisted(() => ({
  list: vi.fn(),
  projects: vi.fn(),
  get: vi.fn(),
  thread: vi.fn(),
  deleteSessions: vi.fn(),
  replace: vi.fn(),
  pathname: '/',
}));
// The account menu loads the profile and has its own tests.
vi.mock('./AccountMenu', () => ({ AccountMenu: () => <div data-testid="account-menu" /> }));

vi.mock('next/navigation', () => ({
  usePathname: () => api.pathname,
  useSearchParams: () => new URLSearchParams(),
  useRouter: () => ({ replace: api.replace }),
}));
vi.mock('@/components/providers', async () => {
  const { translate } = await import('@/lib/i18n/translate');
  const t = (key: Parameters<typeof translate>[1], vars?: Parameters<typeof translate>[2]) =>
    translate('en', key, vars);
  return {
    useAuth: () => ({ state: { user: { id: 'delete-user' } } }),
    useT: () => t,
    useLocale: () => ({ locale: 'en', t }),
  };
});
vi.mock('@/lib/api/agents', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/agents')>()),
  listAgentConversations: api.list,
  listAgentProjects: api.projects,
  getAgentConfig: vi.fn(),
  getAgentJob: api.get,
  getAgentJobThread: api.thread,
  archiveAgentJob: vi.fn(),
  deleteAgentSessions: api.deleteSessions,
  pinAgentJob: vi.fn(),
  unpinAgentJob: vi.fn(),
}));
vi.mock('@/lib/api/agents/readReceipts', () => ({
  listAgentReadReceipts: vi.fn(async () => ({
    user_id: 'delete-user',
    receipts: [],
    next_cursor: null,
  })),
  saveAgentReadReceipts: vi.fn(async () => ({
    user_id: 'delete-user',
    receipts: [],
    next_cursor: null,
  })),
}));
import { AgentsSidebar } from './AgentsSidebar';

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
const base = [conversation('a'), conversation('b')];

/** Choose Permanently delete in a row's More menu; returns the More button. */
function chooseDelete(title: string, scope: HTMLElement = document.body) {
  const more = within(scope).getByRole('button', { name: `More actions for ${title}` });
  more.focus();
  fireEvent.click(more);
  fireEvent.click(screen.getByRole('menuitem', { name: 'Permanently delete…' }));
  return more;
}

beforeEach(() => {
  localStorage.clear();
  api.pathname = '/';
  api.list.mockResolvedValue({ conversations: base, next_cursor: null });
  api.projects.mockResolvedValue([
    { repo: 'owner/repo', task_count: 2, active_count: 0, last_activity_at: null },
  ]);
  api.get.mockRejectedValue(new Error('not a task'));
  api.thread.mockResolvedValue(null);
});
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

it('shows no delete button on a row', async () => {
  render(<AgentsSidebar />);
  await screen.findByText('Task a');
  expect(screen.queryByRole('button', { name: /delete/i })).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'More actions for Task a' })).toHaveAttribute(
    'aria-haspopup',
    'menu',
  );
});

it('permanently deletes an unarchived conversation after confirmation', async () => {
  api.pathname = '/a';
  let deleted = false;
  api.deleteSessions.mockImplementation(async (threadIds: string[]) => {
    deleted = true;
    return { thread_ids: threadIds };
  });
  api.list.mockImplementation(async () => ({
    conversations: deleted ? [base[1]] : base,
    next_cursor: null,
  }));
  render(<AgentsSidebar />);
  await screen.findByText('Task a');
  chooseDelete('Task a');
  const dialog = await screen.findByRole('dialog', { name: 'Permanently delete this task?' });
  expect(within(dialog).getByText(/view or restore this task,/)).toBeVisible();
  expect(within(dialog).getByText('Task: Task a')).toBeVisible();
  // A repository task's files are on GitHub: nothing to warn about or download.
  expect(within(dialog).queryByText(/no repository/)).not.toBeInTheDocument();
  expect(within(dialog).queryByRole('button', { name: 'Download workspace' })).toBeNull();
  // Nothing is sent before the owner confirms.
  expect(api.deleteSessions).not.toHaveBeenCalled();
  fireEvent.click(within(dialog).getByRole('button', { name: 'Permanently delete 1 task' }));
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  expect(api.deleteSessions).toHaveBeenCalledWith(['thread-a']);
  await waitFor(() => expect(screen.queryByText('Task a')).not.toBeInTheDocument());
  expect(api.replace).toHaveBeenCalledWith('/');
});

// Where the files of a task without a repository are lost is the one place to
// say so: not on every new task, as the composer once did.
it('warns that a task without a repository takes its files with it, and offers them', async () => {
  const scratch = conversation('s');
  scratch.job = { ...scratch.job, repo: null };
  api.list.mockResolvedValue({ conversations: [scratch, ...base], next_cursor: null });
  api.projects.mockResolvedValue([
    { repo: null, task_count: 1, active_count: 0, last_activity_at: null },
    { repo: 'owner/repo', task_count: 2, active_count: 0, last_activity_at: null },
  ]);
  render(<AgentsSidebar />);
  await screen.findByText('Task s');
  chooseDelete('Task s');
  const dialog = await screen.findByRole('dialog', { name: 'Permanently delete this task?' });
  expect(
    within(dialog).getByText(/no repository, so its files are only in its workspace/),
  ).toBeVisible();
  expect(dialog).toHaveAccessibleDescription(expect.stringContaining('no repository'));
  expect(within(dialog).getByRole('button', { name: 'Download workspace' })).toBeEnabled();
  expect(api.deleteSessions).not.toHaveBeenCalled();
});

it('sends nothing when the confirmation is cancelled, and gives focus back to More', async () => {
  render(<AgentsSidebar />);
  await screen.findByText('Task a');
  const more = chooseDelete('Task a');
  const dialog = await screen.findByRole('dialog', { name: 'Permanently delete this task?' });
  expect(within(dialog).getByRole('button', { name: 'Cancel' })).toHaveFocus();
  fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }));
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  expect(more).toHaveFocus();
  expect(api.deleteSessions).not.toHaveBeenCalled();
  expect(screen.getByText('Task a')).toBeInTheDocument();
});

it('keeps the confirmation open with the reason when deletion is refused', async () => {
  api.deleteSessions.mockRejectedValueOnce(
    new APIError('fork_in_progress', 'Server conflict', 409),
  );
  render(<AgentsSidebar />);
  await screen.findByText('Task a');
  chooseDelete('Task a');
  const dialog = await screen.findByRole('dialog');
  fireEvent.click(within(dialog).getByRole('button', { name: 'Permanently delete 1 task' }));
  expect(await within(dialog).findByRole('alert')).toHaveTextContent('being forked');
  expect(screen.getByText('Task a')).toBeInTheDocument();
});

it('keeps the arrow keys in a search result’s menu, away from the result list', async () => {
  render(<AgentsSidebar />);
  await screen.findByText('Task a');
  fireEvent.click(screen.getByRole('button', { name: 'Search and filter tasks' }));
  fireEvent.change(screen.getByRole('textbox', { name: 'Search tasks' }), {
    target: { value: 'Task' },
  });
  const result = await screen.findByRole('link', { name: 'Task a · owner/repo' });
  const more = within(result.parentElement!).getByRole('button', {
    name: 'More actions for Task a',
  });
  more.focus();
  fireEvent.keyDown(more, { key: 'ArrowUp' });
  const remove = screen.getByRole('menuitem', { name: 'Permanently delete…' });
  expect(remove).toHaveFocus();
  // The menu's arrow wraps to its first item; the result list does not take it.
  fireEvent.keyDown(remove, { key: 'ArrowDown' });
  expect(screen.getByRole('menuitem', { name: 'Pin task' })).toHaveFocus();
  fireEvent.click(remove);
  const dialog = await screen.findByRole('dialog', { name: 'Permanently delete this task?' });
  expect(within(dialog).getByText('Task: Task a')).toBeVisible();
  expect(api.deleteSessions).not.toHaveBeenCalled();
});
