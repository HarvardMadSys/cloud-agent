// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import {
  cancelAgentJob,
  deleteAgentSessions,
  getAgentJobThread,
  listSideChats,
  type AgentThreadApi,
  type SideChatApi,
} from '@/lib/api/agents';
import { announceAgentSessionsChanged } from '@/lib/api/agentSessionEvents';
import { appQueryClient } from '@/lib/query/appQueryClient';
import { REVIEW_OPENING } from './reviewPrompt';
import { keepSideChat, sideChatKeys, sideChatTabOf } from './sideChatStorage';
import { SideChatsMenu } from './SideChatsMenu';
import type { SideChatTab } from '../workspace/useWorkspaceTabs';

vi.mock('@/lib/api/agents', () => ({
  cancelAgentJob: vi.fn(),
  deleteAgentSessions: vi.fn(),
  getAgentJobThread: vi.fn(),
  listSideChats: vi.fn(),
}));

vi.mock('@/components/providers/AuthProvider', async (original) => ({
  ...(await original<typeof import('@/components/providers/AuthProvider')>()),
  useSignedInAccount: () => 'me',
}));

function sideChat(thread_id: string, over: Partial<SideChatApi> = {}): SideChatApi {
  return {
    thread_id,
    job_id: `${thread_id}-job`,
    state: 'succeeded',
    first_message: `Question of ${thread_id}`,
    sandbox_id: 'box',
    fork_anchor_job_id: 'anchor',
    last_activity_at: '2026-12-29T10:00:00Z',
    ...over,
  };
}

const onOpen = vi.fn();
const onClose = vi.fn();

const menu = (shown: boolean, chats: SideChatTab[] = []) => (
  <SideChatsMenu
    threadId="main"
    userId="me"
    shown={shown}
    chats={chats}
    onOpen={onOpen}
    onClose={onClose}
  />
);

function show(listed: SideChatApi[], chats: SideChatTab[] = []) {
  vi.mocked(listSideChats).mockResolvedValue(listed);
  return render(menu(true, chats));
}

const openMenu = async () =>
  fireEvent.click(await screen.findByRole('button', { name: /^Side chats/ }));

const record = (id: string) =>
  JSON.parse(localStorage.getItem(sideChatKeys('me', 'main', id).session) ?? 'null') as unknown;

const kept = (thread: string) => ({
  anchorJobId: 'anchor',
  sandboxId: 'box',
  jobId: `${thread}-job`,
  threadId: thread,
  reviewSent: false,
});

beforeEach(() => {
  localStorage.clear();
  appQueryClient.clear();
  vi.clearAllMocks();
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

it('shows nothing for a task without side chats, and a button once it has one', async () => {
  const { container } = show([]);
  await waitFor(() => expect(listSideChats).toHaveBeenCalledWith('main'));
  expect(container).toBeEmptyDOMElement();

  vi.mocked(listSideChats).mockResolvedValue([sideChat('one')]);
  announceAgentSessionsChanged({ threadIds: ['one'] });

  expect(await screen.findByRole('button', { name: 'Side chats' })).toBeVisible();
});

it('reads the list as the workspace opens, and again only while there is a side chat', async () => {
  vi.useFakeTimers();
  const wait = (ms: number) => act(async () => void (await vi.advanceTimersByTimeAsync(ms)));
  vi.mocked(listSideChats).mockResolvedValue([]);
  const { rerender } = render(menu(false));
  announceAgentSessionsChanged({ threadIds: ['one'] });
  await wait(120_000);
  expect(listSideChats).not.toHaveBeenCalled();

  rerender(menu(true));
  await wait(120_000);
  expect(listSideChats).toHaveBeenCalledOnce();

  vi.mocked(listSideChats).mockResolvedValue([sideChat('one')]);
  announceAgentSessionsChanged({ threadIds: ['one'] });
  await wait(0);
  await wait(20_000);
  expect(listSideChats).toHaveBeenCalledTimes(3);

  rerender(menu(false));
  await wait(120_000);
  expect(listSideChats).toHaveBeenCalledTimes(3);
});

it('shows the list of the last visit at once, and as it was if it cannot be read', async () => {
  show([sideChat('one')]);
  await screen.findByRole('button', { name: 'Side chats' });
  cleanup();

  vi.mocked(listSideChats).mockRejectedValue(new Error('offline'));
  render(menu(true));
  expect(screen.getByRole('button', { name: 'Side chats' })).toBeVisible();

  await openMenu();
  await waitFor(() => expect(listSideChats).toHaveBeenCalledTimes(3));
  expect(screen.getByRole('menuitem', { name: 'Question of one' })).toBeVisible();
});

it('tells side chats without a text of their own apart by their time', async () => {
  const untold = { first_message: null, last_activity_at: '2026-12-29T10:00:00' };
  const review = `${REVIEW_OPENING} o/r.`;
  show([
    sideChat('one', untold),
    sideChat('two', { first_message: review, last_activity_at: '2026-12-28T09:05:00' }),
  ]);
  await openMenu();

  const names = screen.getAllByRole('menuitem').map((item) => item.getAttribute('aria-label'));
  expect(names).toContain('Delete Side chat · Dec 29, 10:00 AM');
  expect(names).toContain('Delete Review · Dec 28, 9:05 AM');
});

it('opens a side chat this browser does not know in a tab of its own', async () => {
  show([sideChat('one')]);
  await openMenu();

  fireEvent.click(screen.getByRole('menuitem', { name: 'Question of one' }));

  await waitFor(() => expect(onOpen).toHaveBeenCalledOnce());
  const tab = onOpen.mock.calls[0][0] as SideChatTab;
  expect(tab.anchor).toEqual({ jobId: 'anchor', sandboxId: 'box' });
  expect(record(tab.id)).toMatchObject(kept('one'));
  expect(screen.queryByRole('menu')).not.toBeInTheDocument();
});

it('goes to the tab that has the side chat, also one that was closed', async () => {
  keepSideChat('me', 'main', 'side-chat-a', kept('one'));
  keepSideChat('me', 'main', 'side-chat-b', kept('two'));
  const tab: SideChatTab = { id: 'side-chat-a', number: 1 };
  show([sideChat('one'), sideChat('two')], [tab]);

  await openMenu();
  fireEvent.click(screen.getByRole('menuitem', { name: 'Question of one' }));
  await waitFor(() => expect(onOpen).toHaveBeenLastCalledWith(tab));

  await openMenu();
  fireEvent.click(screen.getByRole('menuitem', { name: 'Question of two' }));
  await waitFor(() =>
    expect(onOpen).toHaveBeenLastCalledWith(expect.objectContaining({ id: 'side-chat-b' })),
  );
});

it.each(['sandbox_id', 'fork_anchor_job_id'] as const)(
  'says why a side chat without its %s cannot be opened',
  async (missing) => {
    show([sideChat('one', { [missing]: null })]);
    await openMenu();

    fireEvent.click(screen.getByRole('menuitem', { name: 'Question of one' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('its workspace is gone');
    expect(screen.getByRole('menu')).toBeVisible();
    expect(onOpen).not.toHaveBeenCalled();
    expect(localStorage.length).toBe(0);
  },
);

it('names a review as one, and opens it with the prompt its fix needs', async () => {
  const prompt = `${REVIEW_OPENING} o/r. Review it.`;
  vi.mocked(getAgentJobThread).mockResolvedValue({
    jobs: [{ task_prompt: 'Main' }, { task_prompt: prompt }],
  } as unknown as AgentThreadApi);
  show([sideChat('one', { first_message: prompt.slice(0, 60) })]);
  await openMenu();

  fireEvent.click(screen.getByRole('menuitem', { name: /^Review · / }));

  await waitFor(() =>
    expect(onOpen).toHaveBeenCalledWith(expect.objectContaining({ reviewPrompt: prompt })),
  );
  const tab = onOpen.mock.calls[0][0] as SideChatTab;
  expect(record(tab.id)).toMatchObject({ reviewSent: true });
});

it('shows on the button that one runs, and stops it', async () => {
  show([sideChat('one', { state: 'running' }), sideChat('two')]);
  fireEvent.click(await screen.findByRole('button', { name: 'Side chats, 1 running' }));
  expect(screen.getByRole('menuitem', { name: 'Question of one, running' })).toBeVisible();
  expect(screen.queryByRole('menuitem', { name: 'Stop Question of two' })).toBeNull();

  vi.mocked(listSideChats).mockResolvedValue([sideChat('one', { state: 'cancelled' })]);
  fireEvent.click(screen.getByRole('menuitem', { name: 'Stop Question of one' }));

  expect(await screen.findByRole('button', { name: 'Side chats' })).toBeVisible();
  expect(cancelAgentJob).toHaveBeenCalledWith('one-job');
  expect(screen.getByRole('menu')).toHaveFocus();
});

it('deletes one after a yes, and closes its tab', async () => {
  keepSideChat('me', 'main', 'side-chat-a', kept('one'));
  show([sideChat('one'), sideChat('two')], [{ id: 'side-chat-a', number: 1 }]);
  await openMenu();
  fireEvent.click(screen.getByRole('menuitem', { name: 'Delete Question of one' }));
  expect(deleteAgentSessions).not.toHaveBeenCalled();

  vi.mocked(deleteAgentSessions).mockRejectedValueOnce(new Error('It is being forked.'));
  fireEvent.click(screen.getByRole('button', { name: 'Delete' }));
  expect(await screen.findByText('It is being forked.')).toBeVisible();
  expect(onClose).not.toHaveBeenCalled();

  fireEvent.click(screen.getByRole('button', { name: 'Delete' }));
  await waitFor(() => expect(onClose).toHaveBeenCalledWith('side-chat-a'));
  expect(deleteAgentSessions).toHaveBeenLastCalledWith(['one']);
  expect(sideChatTabOf('me', 'main', 'one')).toBeNull();
  // Another window that has it open must not take it for one yet to be made.
  expect(record('side-chat-a')).toEqual({ deletedAt: expect.any(Number) });
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  await openMenu();
  expect(screen.queryByRole('menuitem', { name: 'Question of one' })).toBeNull();
});
