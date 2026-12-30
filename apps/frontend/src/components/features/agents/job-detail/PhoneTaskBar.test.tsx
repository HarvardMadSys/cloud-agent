// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { useState, type ReactNode } from 'react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import { listAllAgentThreadEvents, listSideChats } from '@/lib/api/agents';
import { stubMedia } from '@/lib/mediaTestSupport';
import { PHONE_QUERY } from '@/lib/phoneQuery';
import { appQueryClient } from '@/lib/query/appQueryClient';
import { PhoneBarPlace } from '@/components/ui/phoneBar';
import { taskList } from '../taskList';
import type { AgentJob } from '../types';
import { header, job, type Lists } from './headerTestSupport';
import type { JobDetailPanels } from './useJobDetailPanels';

vi.mock('@/lib/api/agents', async (original) => ({
  ...(await original<object>()),
  listAllAgentThreadEvents: vi.fn(),
  listSideChats: vi.fn(async () => []),
}));
vi.mock('@/components/providers/AuthProvider', async (original) => ({
  ...(await original<object>()),
  useSignedInAccount: () => 'me',
}));
vi.mock('../trajectory/taskLog', () => ({ saveTaskLog: vi.fn() }));

const done: AgentJob = { ...job, state: 'done', conversationState: 'idle' };
const running: AgentJob = { ...job, state: 'running' };

/** The shell's bar, which the page's part is drawn in. */
function Shell({ children }: { children: ReactNode }) {
  const [place, setPlace] = useState<HTMLElement | null>(null);
  return (
    <>
      <div data-testid="bar" ref={setPlace} />
      <PhoneBarPlace value={place}>{children}</PhoneBarPlace>
    </>
  );
}

type HeaderArguments = Parameters<typeof header>;
const show = (
  shown: AgentJob = done,
  run: HeaderArguments[2] = 'done',
  tab: HeaderArguments[3] = 'chat',
  lists: Lists = {},
) => <Shell>{header('Fix the issue', shown, run, tab, false, vi.fn(), lists)}</Shell>;

const bar = () => within(screen.getByTestId('bar'));
async function openSheet() {
  fireEvent.click(bar().getByRole('button', { name: 'Task actions' }));
  await screen.findByRole('button', { name: 'Files' });
  return within(screen.getByRole('dialog', { name: 'Fix the issue' }));
}

beforeEach(() => {
  localStorage.clear();
  stubMedia((query) => query === PHONE_QUERY);
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  taskList.archive = undefined;
  taskList.remove = undefined;
  appQueryClient.clear();
});

it('has the title, the run and one button in the bar, and no header of its own', () => {
  const startedAt = new Date(Date.now() - 75_000).toISOString();
  render(show({ ...running, startedAt }, 'thinking'));
  expect(bar().getByRole('heading', { level: 1 })).toHaveTextContent('Fix the issue');
  expect(bar().getByRole('group', { name: 'Run status' })).toHaveTextContent(
    /Thinking·1m 1\ds·repository/,
  );
  expect(screen.getAllByRole('button')).toEqual([
    bar().getByRole('button', { name: 'Task actions' }),
  ]);
});

it('says that a task is archived, with the way to the others in the sheet', async () => {
  render(show({ ...done, archivedAt: '2026-01-01T00:00:00Z' }));
  expect(bar().getByRole('group', { name: 'Run status' })).toHaveTextContent('Archived');
  const sheet = await openSheet();
  expect(sheet.getByRole('link', { name: 'Archived tasks' })).toHaveAttribute('href', '/archived');
  expect(sheet.queryByRole('button', { name: 'Archive task' })).not.toBeInTheDocument();
});

it('closes the sheet before it opens a part, and says what is in each', async () => {
  const openPart = vi.fn(() =>
    expect(screen.queryByRole('dialog', { name: 'Fix the issue' })).not.toBeInTheDocument(),
  );
  render(show(done, 'done', 'chat', { panels: { openPart } }));
  const sheet = await openSheet();
  expect(sheet.getByText('owner/repository · agent/task')).toBeInTheDocument();
  expect(sheet.getByRole('button', { name: /^Changes\s*1\b.*file/ })).toBeInTheDocument();
  fireEvent.click(sheet.getByRole('button', { name: 'Files' }));
  await waitFor(() => expect(openPart).toHaveBeenCalledWith('files'));
});

it('shows a part under its own name, with the way back to Chat', () => {
  const setTab = vi.fn();
  render(show(done, 'done', 'trajectory', { panels: { setTab } }));
  expect(bar().getByRole('heading', { level: 1 })).toHaveTextContent('trajectory');
  expect(bar().getByText('Fix the issue')).toBeInTheDocument();
  fireEvent.click(bar().getByRole('button', { name: 'Back to chat' }));
  expect(setTab).toHaveBeenCalledWith('chat');
});

it('names a part of the workspace, and the way back to what is under it', () => {
  const toggleWorkspace = vi.fn();
  const review = { id: 'side-chat-2', number: 2, reviewPrompt: 'Review this' } as const;
  const workspaceTabs = { chats: [review] } as unknown as JobDetailPanels['workspaceTabs'];
  const open = { workspaceOpen: true, workspaceTabs, toggleWorkspace };
  const { rerender } = render(show(done, 'done', 'chat', { panels: open }));
  expect(bar().getByRole('heading', { level: 1 })).toHaveTextContent('Changes');
  fireEvent.click(bar().getByRole('button', { name: 'Back to chat' }));
  expect(toggleWorkspace).toHaveBeenCalled();
  const panels = { ...open, workspaceTab: review.id };
  rerender(show(done, 'done', 'trajectory', { panels }));
  expect(bar().getByRole('heading', { level: 1 })).toHaveTextContent('Review 2');
  expect(bar().getByRole('button', { name: 'Back' })).toBeInTheDocument();
});

it('starts a side chat from the sheet, and lists them once there are some', async () => {
  const openPart = vi.fn();
  const { unmount } = render(show(done, 'done', 'chat', { panels: { openPart } }));
  fireEvent.click((await openSheet()).getByRole('button', { name: 'New side chat' }));
  await waitFor(() => expect(openPart).toHaveBeenCalledWith('side-chat-new'));
  unmount();

  const unsent = { id: 'side-chat-1', number: 1 } as const;
  vi.mocked(listSideChats).mockResolvedValue([
    {
      thread_id: 'side',
      job_id: 'side-job',
      state: 'running',
      first_message: 'Why is it slow?',
      sandbox_id: 'box',
      fork_anchor_job_id: 'job-a',
      last_activity_at: '2026-12-29T10:00:00Z',
    },
  ]);
  const closeSideChat = vi.fn();
  const panels = {
    openPart,
    closeSideChat,
    workspaceTabs: { chats: [unsent] } as unknown as JobDetailPanels['workspaceTabs'],
  };
  render(show(done, 'done', 'chat', { panels }));
  const sheet = await openSheet();
  fireEvent.click(await sheet.findByRole('button', { name: /^Side chats\s*2/ }));
  const list = within(screen.getByRole('dialog', { name: 'Side chats' }));
  expect(list.getByRole('button', { name: 'Back' })).toHaveFocus();
  expect(list.getByRole('button', { name: 'Why is it slow?, running' })).toBeInTheDocument();
  expect(list.getByRole('button', { name: /^Stop/ })).toBeInTheDocument();
  expect(list.getByRole('button', { name: /^Delete/ })).toBeInTheDocument();
  fireEvent.click(list.getByRole('button', { name: 'Close Side chat' }));
  expect(closeSideChat).toHaveBeenCalledWith(unsent.id);
  fireEvent.click(list.getByRole('button', { name: 'Side chat' }));
  await waitFor(() => expect(openPart).toHaveBeenLastCalledWith('side-chat-new'));
});

it('puts the focus on a part that opens, and on the actions once it is closed', () => {
  const { rerender } = render(show());
  rerender(show(done, 'done', 'context'));
  expect(bar().getByRole('heading', { level: 1 })).toHaveFocus();
  rerender(show());
  expect(bar().getByRole('button', { name: 'Task actions' })).toHaveFocus();
});

it('marks the run beside a part’s task, and says all of it in the sheet', async () => {
  render(show(done, 'failed', 'context'));
  expect(bar().getByText('Failed')).toBeInTheDocument();
  expect(bar().queryByRole('group', { name: 'Run status' })).not.toBeInTheDocument();
  const sheet = await openSheet();
  expect(sheet.getByRole('group', { name: 'Run status' })).toHaveTextContent('Failed·repository');
});

it('counts a run with no start time on, whatever else the bar shows meanwhile', () => {
  vi.useFakeTimers();
  try {
    const { rerender } = render(show(running, 'thinking'));
    act(() => vi.advanceTimersByTime(30_000));
    rerender(show(running, 'thinking', 'context'));
    act(() => vi.advanceTimersByTime(30_000));
    rerender(show(running, 'thinking'));
    expect(bar().getByRole('group', { name: 'Run status' })).toHaveTextContent('1m 00s');
  } finally {
    vi.useRealTimers();
  }
});

it('gives the focus back to its button, which a tap may not have focused', async () => {
  render(show());
  await openSheet();
  fireEvent.keyDown(document.activeElement!, { key: 'Escape' });
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  expect(bar().getByRole('button', { name: 'Task actions' })).toHaveFocus();
});

it('leaves Stop to the message box, and has it while no message box shows', async () => {
  const { unmount } = render(show(running, 'thinking'));
  expect((await openSheet()).queryByRole('button', { name: 'Stop' })).not.toBeInTheDocument();
  unmount();
  const onStop = vi.fn();
  const subagent = { jobId: 'job-a', key: 'one' };
  render(show(running, 'thinking', 'chat', { subagent, props: { onStop } }));
  fireEvent.click((await openSheet()).getByRole('button', { name: 'Stop' }));
  await waitFor(() => expect(onStop).toHaveBeenCalled());
});

it('opens the to-dos and the subagents from the sheet once there are some', async () => {
  const toggleActivity = vi.fn();
  const activity = {
    toggleActivity,
    hasSubagents: true,
    subagentCount: 2,
    todosDone: 1,
    todosTotal: 3,
  };
  render(show(done, 'done', 'chat', { activity }));
  const sheet = await openSheet();
  expect(sheet.getByRole('button', { name: /Subagents/ })).toHaveTextContent('2');
  fireEvent.click(sheet.getByRole('button', { name: /To-dos/ }));
  await waitFor(() => expect(toggleActivity).toHaveBeenCalledWith('todos'));
});

it('sets how much of the steps Chat shows, and only there', async () => {
  const onPresentationChange = vi.fn();
  const { unmount } = render(show(done, 'done', 'chat', { props: { onPresentationChange } }));
  const sheet = await openSheet();
  fireEvent.click(sheet.getByRole('radio', { name: 'Detailed' }));
  fireEvent.click(sheet.getByRole('switch', { name: 'This task only' }));
  expect(onPresentationChange.mock.calls).toEqual([[{ mode: 'detailed' }], [{ taskOnly: true }]]);
  unmount();
  render(show(done, 'done', 'context'));
  expect((await openSheet()).queryByRole('radio')).not.toBeInTheDocument();
});

it('says why the task cannot be forked, and forks one that can', async () => {
  const onFork = vi.fn();
  const { unmount } = render(show(done, 'done', 'chat', { props: { onFork } }));
  const blocked = (await openSheet()).getByRole('button', { name: /^Fork/ });
  expect(blocked).toHaveAttribute('aria-disabled', 'true');
  expect(blocked.textContent!.length).toBeGreaterThan('Fork'.length);
  fireEvent.click(blocked);
  unmount();
  render(show(done, 'done', 'chat', { props: { onFork, forkBlocked: null } }));
  fireEvent.click((await openSheet()).getByRole('button', { name: 'New chat in this workspace' }));
  await waitFor(() => expect(onFork.mock.calls).toEqual([['join']]));
});

it('asks for a new name once the sheet is gone', async () => {
  render(show());
  fireEvent.click((await openSheet()).getByRole('button', { name: 'Rename' }));
  const dialog = within(await screen.findByRole('dialog', { name: 'Rename task' }));
  expect(dialog.getByRole('textbox', { name: 'Task name' })).toHaveValue('Fix the issue');
});

it('keeps a name being typed as the log it was asked for before arrives', async () => {
  let arrive = (_events: never[]) => {};
  vi.mocked(listAllAgentThreadEvents).mockReturnValue(
    new Promise((resolve) => {
      arrive = resolve;
    }),
  );
  render(show());
  const sheet = await openSheet();
  fireEvent.click(sheet.getByRole('button', { name: 'Download log' }));
  fireEvent.click(sheet.getByRole('button', { name: 'Rename' }));
  const name = await screen.findByRole('textbox', { name: 'Task name' });
  fireEvent.change(name, { target: { value: 'half typed' } });
  await act(async () => arrive([]));
  expect(name).toBeInTheDocument();
  expect(name).toHaveValue('half typed');
});

it('archives and deletes the task as the task list does', async () => {
  const archive = vi.fn();
  const remove = vi.fn();
  Object.assign(taskList, { archive, remove });
  render(show());
  fireEvent.click((await openSheet()).getByRole('button', { name: 'Archive task' }));
  await waitFor(() =>
    expect(archive).toHaveBeenCalledWith(expect.objectContaining({ id: 'job-a' })),
  );
  fireEvent.click((await openSheet()).getByRole('button', { name: 'Permanently delete…' }));
  await waitFor(() =>
    expect(remove).toHaveBeenCalledWith(expect.objectContaining({ id: 'job-a' })),
  );
});
