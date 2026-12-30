// @vitest-environment jsdom
import { act, cleanup, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import type { AgentJobApi } from '@/lib/api/agents';
import { TEMPORARY_WORKSPACE } from '@/lib/temporaryWorkspace';
import type { AgentJob } from '../types';
import { useWorkspaceTabs, type SideChatTab } from './useWorkspaceTabs';

const source = { id: 'main-1', threadId: 'main', sandboxId: 'group' } as AgentJob;
const row = { id: 'main-1', thread_id: 'main', turn_no: 1, state: 'succeeded' } as AgentJobApi;
beforeEach(() => sessionStorage.clear());
afterEach(cleanup);

it('opens with no side chat, numbers the tabs the + button creates and pins each to its creation boundary while later main turns advance', () => {
  const { result, rerender } = renderHook(({ jobs }) => useWorkspaceTabs('owner', source, jobs), {
    initialProps: { jobs: [row] },
  });
  expect(result.current.chats).toEqual([]);
  expect(result.current.selected).toBe('git');
  act(() => {
    result.current.add();
  });
  const [first] = result.current.chats;
  expect(result.current.chats).toEqual([
    {
      id: expect.stringMatching(/^side-chat-/),
      number: 1,
      anchor: { jobId: 'main-1', sandboxId: 'group' },
    },
  ]);
  expect(result.current.selected).toBe(first.id);
  const running = { ...row, id: 'main-2', turn_no: 2, state: 'running' as const };
  const queued = { ...row, id: 'main-3', turn_no: 3, state: 'queued' as const };
  rerender({ jobs: [row, running, queued] });
  act(() => {
    result.current.add();
  });
  expect(result.current.chats.at(-1)?.number).toBe(2);
  expect(result.current.chats.at(-1)?.id).not.toBe(first.id);
  expect(result.current.chats.find((chat) => chat.id === first.id)?.anchor?.jobId).toBe('main-1');
  expect(result.current.chats.at(-1)?.anchor).toEqual({ jobId: 'main-2', sandboxId: 'group' });
});

it('keeps a side chat that is added and then selected before the page is drawn again', () => {
  const { result } = renderHook(() => useWorkspaceTabs('owner', source, [row]));
  act(() => {
    const { add, select } = result.current;
    select(add());
  });
  expect(result.current.chats).toHaveLength(1);
  expect(result.current.selected).toBe(result.current.chats[0].id);
});

it('opens a side chat that is known already once, and then only shows it', () => {
  const { result } = renderHook(() => useWorkspaceTabs('owner', source, [row]));
  const known = {
    id: 'side-chat-known' as const,
    anchor: { jobId: 'main-0', sandboxId: 'group' },
    reviewPrompt: 'Review it',
  };
  act(() => void result.current.add(known));
  act(() => result.current.select('git'));
  act(() => void result.current.add(known));
  expect(result.current.selected).toBe(known.id);
  expect(result.current.chats).toEqual([{ ...known, number: 1 }]);
});

it('isolates open tabs and selection by account and main conversation, restoring them on return', () => {
  const open = (userId: string, job: AgentJob) =>
    renderHook(() => useWorkspaceTabs(userId, job, [])).result;
  const first = open('owner', source);
  act(() => {
    first.current.add();
  });
  const other = open('other', source);
  expect(other.current.chats).toEqual([]);
  expect(other.current.selected).toBe('git');
  expect(open('owner', { ...source, threadId: 'different' }).current.chats).toEqual([]);
  const again = open('owner', source);
  expect(again.current.chats).toHaveLength(1);
  expect(again.current.selected).toBe(first.current.selected);
});

it('falls back to Git from a selection that names no tab, keeping the open chats', () => {
  const key = 'agents.workspace.tabs.owner:main';
  const chat = { id: 'side-chat-1', number: 1, anchor: { jobId: 'main-1', sandboxId: 'group' } };
  sessionStorage.setItem(
    key,
    JSON.stringify({ selected: 'no-such-tab', chats: [chat], nextNumber: 2 }),
  );
  const { result } = renderHook(() => useWorkspaceTabs('owner', source, [row]));
  expect(result.current.selected).toBe('git');
  expect(result.current.chats).toEqual([chat]);
});

describe('a conversation without a repository', () => {
  const scratch = { ...source, repo: TEMPORARY_WORKSPACE };
  const key = 'agents.workspace.tabs.owner:main';

  it('opens on Files, while a repository keeps Git', () => {
    expect(
      renderHook(() => useWorkspaceTabs('owner', scratch, [row])).result.current.selected,
    ).toBe('files');
    sessionStorage.clear();
    const repository = { ...source, repo: 'owner/repo' };
    expect(
      renderHook(() => useWorkspaceTabs('owner', repository, [row])).result.current.selected,
    ).toBe('git');
  });

  it('keeps the tab the reader chose, Git included, when the conversation is opened again', () => {
    const first = renderHook(() => useWorkspaceTabs('owner', scratch, [row]));
    act(() => first.result.current.select('git'));
    first.unmount();

    const again = renderHook(() => useWorkspaceTabs('owner', scratch, [row]));
    expect(again.result.current.selected).toBe('git');
  });

  it('falls back to Files from a selection that names no tab, and after its last side chat closes', () => {
    sessionStorage.setItem(key, JSON.stringify({ selected: 'gone', chats: [], nextNumber: 1 }));
    const { result } = renderHook(() => useWorkspaceTabs('owner', scratch, [row]));
    expect(result.current.selected).toBe('files');

    let chat = '';
    act(() => {
      chat = result.current.add();
    });
    expect(result.current.selected).toBe(chat);
    let next = '';
    act(() => {
      next = result.current.close(chat as SideChatTab['id']);
    });
    expect(next).toBe('files');
    expect(result.current.selected).toBe('files');
  });
});
