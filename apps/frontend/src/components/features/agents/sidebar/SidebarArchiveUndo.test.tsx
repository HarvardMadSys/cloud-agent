// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import toast, { Toaster } from 'react-hot-toast';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { AgentConversationApi } from '@/lib/api/agents';
import { announceAgentSessionsChanged } from '@/lib/api/agentSessionEvents';
import { expectReady, held } from '@/test/heldRequest';
import { jobRow } from '@/test/agentJobs';
import { chooseRowAction } from '@/test/sidebarRows';
import { readNothingAhead } from '@/test/readNothingAhead';

const api = vi.hoisted(() => ({
  list: vi.fn(),
  projects: vi.fn(),
  archive: vi.fn(),
  pin: vi.fn(),
  restore: vi.fn(),
  replace: vi.fn(),
  get: vi.fn(),
  user: 'ada',
  pathname: '/',
}));
vi.mock('./AccountMenu', () => ({ AccountMenu: () => null }));
vi.mock('next/navigation', () => ({
  usePathname: () => api.pathname,
  useSearchParams: () => new URLSearchParams(),
  useRouter: () => ({ replace: api.replace, prefetch: vi.fn() }),
}));
vi.mock('@/components/providers', async () => {
  const { translate } = await import('@/lib/i18n/translate');
  const t = (key: Parameters<typeof translate>[1], vars?: Parameters<typeof translate>[2]) =>
    translate('en', key, vars);
  return { useAuth: () => ({ state: { user: { id: api.user } } }), useT: () => t };
});
vi.mock('@/lib/api/agents', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/agents')>()),
  listAgentConversations: api.list,
  listAgentProjects: api.projects,
  archiveAgentJob: api.archive,
  pinAgentJob: api.pin,
  restoreAgentJob: api.restore,
  getAgentJob: api.get,
  getAgentJobThread: async () => null,
}));
vi.mock('@/lib/api/agents/readReceipts', () => ({
  listAgentReadReceipts: vi.fn(async () => ({ user_id: 'ada', receipts: [], next_cursor: null })),
  saveAgentReadReceipts: vi.fn(async () => ({ user_id: 'ada', receipts: [], next_cursor: null })),
}));
import { taskList } from '../taskList';
import type { AgentJob } from '../types';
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

readNothingAhead();

beforeEach(() => {
  // The toaster asks it about reduced motion.
  vi.stubGlobal('matchMedia', () => ({ matches: true }));
  localStorage.clear();
  archived = [];
  api.user = 'ada';
  api.pathname = '/';
  api.list.mockImplementation(async ({ pinned }: { pinned?: boolean }) => ({
    conversations: pinned
      ? []
      : ['a', 'b'].filter((id) => !archived.includes(id)).map(conversation),
    next_cursor: null,
  }));
  api.get.mockImplementation(async (id: string) => conversation(id).job);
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

// Removed as soon as it is dismissed: the library's timer would otherwise
// outlast a test and take the next one's toast.
const toaster = <Toaster toastOptions={{ removeDelay: 0 }} />;
const page = (
  <>
    <AgentsSidebar />
    {toaster}
  </>
);

/** The words of each notice, the newest first. */
const notices = () =>
  [...document.querySelectorAll('[role="status"], [role="alert"]')]
    .map((notice) => notice.textContent)
    .filter((words) => /(Retry|Undo)$/.test(words ?? ''));

async function archiveFirst() {
  render(page);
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

/** The service refuses an Undo once the notice it was pressed in has gone. */
function refuseUndo() {
  const undoing = held<void>();
  api.restore.mockReturnValueOnce(undoing.promise);
  return async () => {
    await waitFor(() => expect(screen.queryByText('Task archived')).toBeNull());
    await undoing.refuse(new Error('refused'));
  };
}

it('says when Undo failed, and tries again', async () => {
  const refuse = refuseUndo();
  fireEvent.click(await archiveFirst());
  await refuse();
  fireEvent.click(await screen.findByRole('button', { name: 'Retry' }));
  expect(api.restore).toHaveBeenCalledTimes(2);
  expect(await screen.findByRole('link', { name: 'Task a' })).toBeInTheDocument();
});

it('gives focus to a row when Undo and Retry are used from the keyboard, and to none after a click', async () => {
  const refuse = refuseUndo();
  const undo = await archiveFirst();
  act(() => undo.focus());
  fireEvent.click(undo, { detail: 1 });
  await refuse();
  const retry = await screen.findByRole('button', { name: 'Retry' });
  expect(document.activeElement?.closest('#agents-sidebar')).toBeNull();

  act(() => retry.focus());
  fireEvent.click(retry, { detail: 0 });
  expect(document.activeElement?.closest('#agents-sidebar')).not.toBeNull();
  expect(await screen.findByRole('link', { name: 'Task a' })).toBeInTheDocument();
});

it('offers each of two archives its own Undo, the next row’s menu working at once', async () => {
  await archiveFirst();
  const more = screen.getByRole('button', { name: 'More actions for Task b' });
  expectReady(more);
  // The buttons that came to rest under the pointer are off for a moment.
  expect(screen.getByRole('button', { name: 'Archive task' })).toBeDisabled();
  chooseRowAction('Task b', 'Archive task');
  await waitFor(() => expect(screen.getAllByRole('button', { name: 'Undo' })).toHaveLength(2));

  // The newest is first, and each says which task it is about.
  const toasts = screen.getAllByRole('status').map((one) => one.textContent);
  expect(toasts.filter((text) => text?.includes('Undo'))).toEqual([
    'Task archivedTask bUndo',
    'Task archivedTask aUndo',
  ]);
  fireEvent.click(screen.getAllByRole('button', { name: 'Undo' })[1]);
  expect(await screen.findByRole('link', { name: 'Task a' })).toBeInTheDocument();
  expect(screen.queryByRole('link', { name: 'Task b' })).toBeNull();
  fireEvent.click(screen.getAllByRole('button', { name: 'Undo' })[0]);
  expect(await screen.findByRole('link', { name: 'Task b' })).toBeInTheDocument();
  expect(api.restore.mock.calls).toEqual([['a'], ['b']]);
});

it('holds each of two rows until its own archive is answered, and names the one that failed', async () => {
  const first = held<void>();
  const second = held<void>();
  api.archive.mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise);
  render(page);
  await screen.findByRole('link', { name: 'Task a' });
  const more = (title: string) => screen.getByRole('button', { name: `More actions for ${title}` });
  chooseRowAction('Task a', 'Archive task');
  chooseRowAction('Task b', 'Archive task');
  expect(more('Task a')).toHaveAttribute('aria-disabled', 'true');
  expect(more('Task b')).toHaveAttribute('aria-disabled', 'true');

  await first.refuse(new Error('refused'));
  expectReady(more('Task a'));
  expect(more('Task b')).toHaveAttribute('aria-disabled', 'true');
  expect(notices()).toEqual(['refusedTask aRetry']);

  await second.answer();
  expect(screen.queryByRole('link', { name: 'Task b' })).toBeNull();
  expect(notices()).toEqual(['Task archivedTask bUndo', 'refusedTask aRetry']);
});

it('says each of two failures by itself, in a list out of sight too, and tries the right one again', async () => {
  const [first, second] = [held<void>(), held<void>()];
  api.archive.mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise);
  const view = render(page);
  await screen.findByRole('link', { name: 'Task a' });
  chooseRowAction('Task a', 'Archive task');
  chooseRowAction('Task b', 'Archive task');
  view.rerender(
    <>
      <AgentsSidebar collapsed />
      {toaster}
    </>,
  );
  await first.refuse(new Error('refused'));
  await second.refuse(new Error('refused'));
  expect(notices()).toEqual(['refusedTask bRetry', 'refusedTask aRetry']);

  const again = held<void>();
  api.archive.mockReturnValueOnce(again.promise);
  fireEvent.click(screen.getAllByRole('button', { name: 'Retry' })[1]);
  await waitFor(() => expect(notices()).toEqual(['refusedTask bRetry']));
  expect(api.archive).toHaveBeenLastCalledWith('a');
  await again.answer();
  expect(notices()).toEqual(['Task archivedTask aUndo', 'refusedTask bRetry']);
});

it('takes a failure away as the row is archived again', async () => {
  api.archive.mockRejectedValueOnce(new Error('refused'));
  render(page);
  await screen.findByRole('link', { name: 'Task a' });
  chooseRowAction('Task a', 'Archive task');
  await waitFor(() => expect(notices()).toEqual(['refusedTask aRetry']));
  api.archive.mockReturnValueOnce(new Promise(() => {}));
  chooseRowAction('Task a', 'Archive task');
  await waitFor(() => expect(notices()).toEqual([]));
});

it.each([
  { at: '/a', then: '/a', leaves: true, says: 'leaves the page of the task that is archived' },
  { at: '/b', then: '/a', leaves: true, says: 'leaves it where the task was opened before Retry' },
  { at: '/a', then: '/b', leaves: false, says: 'keeps a reader who went on to another task' },
  {
    at: '/a',
    then: '/usage',
    leaves: false,
    says: 'keeps a reader who went on to a page of no task',
  },
])('$says', async ({ at, then, leaves }) => {
  api.pathname = at;
  api.archive.mockRejectedValueOnce(new Error('refused'));
  const view = render(page);
  await screen.findByRole('link', { name: 'Task a' });
  chooseRowAction('Task a', 'Archive task');
  const retry = await screen.findByRole('button', { name: 'Retry' });
  api.pathname = then;
  view.rerender(
    <>
      <AgentsSidebar />
      {toaster}
    </>,
  );
  fireEvent.click(retry);
  await screen.findByText('Task archived');
  expect(api.replace.mock.calls).toEqual(leaves ? [['/']] : []);
});

/** Escape, on the button of the notice that says `words`. */
async function leave(words: string) {
  const notice = (await screen.findByText(words)).closest<HTMLElement>('[role]')!;
  const button = within(notice).getByRole('button');
  act(() => button.focus());
  fireEvent.keyDown(button, { key: 'Escape' });
}

it('gives focus back to the row’s menu button after an archive from its menu was refused', async () => {
  api.archive.mockRejectedValueOnce(new Error('refused'));
  render(page);
  await screen.findByRole('link', { name: 'Task a' });
  chooseRowAction('Task a', 'Archive task');
  await leave('refused');
  expect(screen.getByRole('button', { name: 'More actions for Task a' })).toHaveFocus();
});

describe('focus after an archive that was started with the mouse, and refused', () => {
  const click = (button: HTMLElement) => {
    act(() => button.focus());
    fireEvent.click(button, { detail: 1 });
  };
  beforeEach(async () => {
    api.archive.mockRejectedValueOnce(new Error('refused'));
    render(page);
    await screen.findByRole('link', { name: 'Task a' });
    click(screen.getAllByRole('button', { name: 'Archive task' })[0]);
    await screen.findByRole('button', { name: 'Retry' });
  });

  it('goes to the row, as only the pointer shows the button that was used', async () => {
    await leave('refused');
    expect(screen.getByRole('link', { name: 'Task a' })).toHaveFocus();
  });

  it('goes to the row after a Retry that was clicked, too', async () => {
    api.archive.mockRejectedValueOnce(new Error('refused again'));
    click(screen.getByRole('button', { name: 'Retry' }));
    await leave('refused again');
    expect(screen.getByRole('link', { name: 'Task a' })).toHaveFocus();
  });

  it('goes to the row beside it once that Retry has archived it', async () => {
    click(screen.getByRole('button', { name: 'Retry' }));
    await leave('Task archived');
    expect(screen.getByRole('link', { name: 'Task b' })).toHaveFocus();
  });
});

it('holds a row pinned here and archived from its page until both are answered', async () => {
  const [pin, archive] = [held<void>(), held<void>()];
  api.pin.mockReturnValueOnce(pin.promise);
  api.archive.mockReturnValueOnce(archive.promise);
  render(page);
  await screen.findByRole('link', { name: 'Task a' });
  const more = screen.getByRole('button', { name: 'More actions for Task a' });
  chooseRowAction('Task a', 'Pin task');
  act(() => taskList.archive?.({ id: 'a', threadId: 'thread-a', title: 'Task a' } as AgentJob));
  await pin.refuse(new Error('refused'));
  expect(more).toHaveAttribute('aria-disabled', 'true');
  await archive.refuse(new Error('refused'));
  expectReady(more);
});

it('takes its toast with it when another account signs in', async () => {
  const view = render(page);
  await screen.findByRole('link', { name: 'Task a' });
  chooseRowAction('Task a', 'Archive task');
  await screen.findByRole('button', { name: 'Undo' });
  api.user = 'bob';
  view.rerender(
    <>
      <AgentsSidebar />
      {toaster}
    </>,
  );
  await waitFor(() => expect(screen.queryByRole('button', { name: 'Undo' })).toBeNull());
});

it('shows no toast for an archive answered after sign-out', async () => {
  let answer = () => {};
  api.archive.mockImplementation(() => new Promise<void>((resolve) => (answer = resolve)));
  const view = render(page);
  await screen.findByRole('link', { name: 'Task a' });
  chooseRowAction('Task a', 'Archive task');
  view.rerender(toaster);
  await act(async () => answer());
  expect(screen.queryByRole('button', { name: 'Undo' })).toBeNull();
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

it('says in a notice that a task was not archived, where the list is out of sight', async () => {
  api.archive.mockRejectedValueOnce(new Error('refused'));
  render(
    <>
      <AgentsSidebar collapsed />
      {toaster}
    </>,
  );
  act(() => taskList.archive?.({ id: 'a', threadId: 'thread-a', title: 'Task a' } as AgentJob));
  await screen.findByText('refused');
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
  await screen.findByText('Task archived');
  expect(api.archive).toHaveBeenCalledTimes(2);
});
