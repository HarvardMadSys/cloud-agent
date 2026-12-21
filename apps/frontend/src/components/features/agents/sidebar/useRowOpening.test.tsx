// @vitest-environment jsdom
import { act, cleanup, renderHook } from '@testing-library/react';
import type { MouseEvent, PointerEvent } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { AgentJob } from '../types';
import { resetTaskOpenings, useShownTaskOpening } from '../taskOpening';
import type { SidebarConversation } from './useConversationList';
import { ROW_PREFETCH_MS, useRowOpening } from './useRowOpening';

const prefetch = vi.hoisted(() => vi.fn());
vi.mock('../AgentReadProvider', () => ({ useAgentReads: () => ({ prefetch }) }));

const row = {
  key: 'thread-b',
  job: { id: 'job-b', title: 'Other task', repo: 'owner/repo' } as AgentJob,
  jobIds: ['job-b'],
  archived: false,
  lastActivityAt: null,
} satisfies SidebarConversation;

function pointer(pointerType: string) {
  return { pointerType } as PointerEvent<HTMLElement>;
}
function click(init: Partial<MouseEvent<HTMLElement>> = {}) {
  return { defaultPrevented: false, button: 0, ...init } as MouseEvent<HTMLElement>;
}

beforeEach(() => {
  vi.useFakeTimers();
  prefetch.mockReset();
  resetTaskOpenings();
  window.history.replaceState(null, '', '/job-a');
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe('a sidebar row before it opens', () => {
  it('reads its conversation ahead once a mouse has rested on it', () => {
    const { result } = renderHook(() => useRowOpening(row, false));
    act(() => result.current.onPointerEnter(pointer('mouse')));
    act(() => vi.advanceTimersByTime(ROW_PREFETCH_MS - 1));
    expect(prefetch).not.toHaveBeenCalled();
    act(() => vi.advanceTimersByTime(1));
    expect(prefetch).toHaveBeenCalledWith('job-b');
  });

  it('reads nothing for a pointer passing over it, a finger, or the open conversation', () => {
    const passing = renderHook(() => useRowOpening(row, false));
    act(() => passing.result.current.onPointerEnter(pointer('mouse')));
    act(() => vi.advanceTimersByTime(ROW_PREFETCH_MS / 2));
    act(() => passing.result.current.onPointerLeave());
    act(() => passing.result.current.onPointerEnter(pointer('touch')));
    act(() => passing.result.current.onPointerEnter(pointer('pen')));
    const open = renderHook(() => useRowOpening(row, true));
    act(() => open.result.current.onPointerEnter(pointer('mouse')));
    act(() => vi.advanceTimersByTime(ROW_PREFETCH_MS * 4));
    expect(prefetch).not.toHaveBeenCalled();
  });

  it('opens on a click: reads at once and names the task to the page it leaves', () => {
    const page = renderHook(() => useShownTaskOpening('job-a', true));
    const { result } = renderHook(() => useRowOpening(row, false));
    act(() => result.current.open(click()));
    expect(prefetch).toHaveBeenCalledWith('job-b', { opening: true });
    expect(page.result.current).toMatchObject({
      jobId: 'job-b',
      title: 'Other task',
      repo: 'owner/repo',
    });
  });

  it('leaves a click alone that opens elsewhere or stays on this conversation', () => {
    const page = renderHook(() => useShownTaskOpening('job-a', true));
    const { result } = renderHook(() => useRowOpening(row, false));
    for (const modified of [{ metaKey: true }, { ctrlKey: true }, { shiftKey: true }]) {
      act(() => result.current.open(click(modified)));
    }
    act(() => result.current.open(click({ button: 1 })));
    act(() => result.current.open(click({ defaultPrevented: true })));
    window.history.replaceState(null, '', '/job-b');
    act(() => result.current.open(click()));
    expect(prefetch).not.toHaveBeenCalled();
    expect(page.result.current).toBeNull();
  });
});
