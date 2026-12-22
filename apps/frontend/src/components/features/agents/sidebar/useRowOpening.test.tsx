// @vitest-environment jsdom
import { act, cleanup, renderHook } from '@testing-library/react';
import type { MouseEvent, PointerEvent } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { AgentJob } from '../types';
import { useTaskPageAddress } from '../conversation/turnAddress';
import { resetTaskOpenings, useShownTaskOpening, useTaskOpening } from '../taskOpening';
import type { SidebarConversation } from './useConversationList';
import { ROW_PREFETCH_MS, ROW_TOUCH_PREFETCH_MS, useRowOpening } from './useRowOpening';

const { prefetch, kept, route } = vi.hoisted(() => ({
  prefetch: vi.fn(),
  kept: new Set<string>(),
  route: vi.fn(),
}));
vi.mock('../AgentReadProvider', () => ({
  useAgentReads: () => ({
    prefetch,
    shownTasks: { get: (jobId: string) => (kept.has(jobId) ? {} : undefined) },
  }),
}));
vi.mock('next/navigation', () => ({ useRouter: () => ({ prefetch: route }) }));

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
  return {
    defaultPrevented: false,
    button: 0,
    preventDefault: vi.fn(),
    ...init,
  } as MouseEvent<HTMLElement>;
}
function rowHandlers(current = false) {
  const { result } = renderHook(() => useRowOpening(row, current));
  return result.current.handlers;
}
function rest(ms = ROW_PREFETCH_MS) {
  act(() => vi.advanceTimersByTime(ms));
}
/** The signal the last read ahead was given. */
function signal(): AbortSignal {
  return prefetch.mock.lastCall![1].signal;
}

beforeEach(() => {
  vi.useFakeTimers();
  prefetch.mockReset();
  route.mockReset();
  kept.clear();
  resetTaskOpenings();
  window.history.replaceState(null, '', '/job-a');
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe('a sidebar row before it opens', () => {
  it('reads its conversation ahead once a mouse has rested on it', () => {
    const handlers = rowHandlers();
    act(() => handlers.onPointerEnter(pointer('mouse')));
    rest(ROW_PREFETCH_MS - 1);
    expect(prefetch).not.toHaveBeenCalled();
    rest(1);
    expect(prefetch).toHaveBeenCalledWith('job-b', { signal: expect.any(AbortSignal) });
    expect(signal().aborted).toBe(false);
    act(() => handlers.onPointerLeave());
    expect(signal().aborted).toBe(true);
  });

  it('reads nothing for a pointer passing over it or the open conversation', () => {
    const passing = rowHandlers();
    act(() => passing.onPointerEnter(pointer('mouse')));
    rest(ROW_PREFETCH_MS / 2);
    act(() => passing.onPointerLeave());
    act(() => passing.onPointerEnter(pointer('touch')));
    act(() => passing.onPointerEnter(pointer('pen')));
    const open = rowHandlers(true);
    act(() => open.onPointerEnter(pointer('mouse')));
    act(() => open.onMouseDown(click()));
    act(() => open.onFocus());
    rest(ROW_PREFETCH_MS * 4);
    expect(prefetch).not.toHaveBeenCalled();
    expect(route).not.toHaveBeenCalled();
  });

  it('reads once keyboard focus has rested on it, and not for Tab passing through', () => {
    const handlers = rowHandlers();
    act(() => handlers.onFocus());
    rest(ROW_PREFETCH_MS / 2);
    act(() => handlers.onBlur());
    rest();
    expect(prefetch).not.toHaveBeenCalled();
    act(() => handlers.onFocus());
    rest();
    expect(prefetch).toHaveBeenCalledOnce();
  });

  it('reads at a mouse press, once', () => {
    const handlers = rowHandlers();
    act(() => handlers.onPointerEnter(pointer('mouse')));
    act(() => handlers.onMouseDown(click({ button: 2 })));
    expect(prefetch).not.toHaveBeenCalled();
    act(() => handlers.onMouseDown(click()));
    expect(prefetch).toHaveBeenCalledOnce();
    // The press focuses the link, and the pointer goes on resting.
    act(() => handlers.onFocus());
    rest(ROW_PREFETCH_MS * 4);
    expect(prefetch).toHaveBeenCalledOnce();
  });

  it('reads for a finger that stays, and not for one that scrolls the list', () => {
    const handlers = rowHandlers();
    act(() => handlers.onTouchStart());
    act(() => handlers.onTouchMove());
    rest(ROW_TOUCH_PREFETCH_MS);
    act(() => handlers.onTouchStart());
    act(() => handlers.onTouchCancel());
    rest(ROW_TOUCH_PREFETCH_MS);
    expect(prefetch).not.toHaveBeenCalled();
    act(() => handlers.onTouchStart());
    rest(ROW_TOUCH_PREFETCH_MS);
    expect(prefetch).toHaveBeenCalledOnce();
  });

  it('asks for the route ahead too, except from the task page, which needs none', () => {
    const handlers = rowHandlers();
    act(() => handlers.onMouseDown(click()));
    expect(route).toHaveBeenCalledExactlyOnceWith('/job-b');
    act(() => handlers.onPointerLeave());
    renderHook(() => useTaskPageAddress());
    act(() => handlers.onMouseDown(click()));
    expect(prefetch).toHaveBeenCalledTimes(2);
    expect(route).toHaveBeenCalledOnce();
  });
});

describe('a click on a sidebar row', () => {
  it('reads at once and names the task to the page it leaves', () => {
    const page = renderHook(() => useShownTaskOpening('job-a', true, vi.fn()));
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
    const page = renderHook(() => useShownTaskOpening('job-a', true, vi.fn()));
    renderHook(() => useTaskPageAddress());
    const { result } = renderHook(() => useRowOpening(row, false));
    const elsewhere = [
      { metaKey: true },
      { ctrlKey: true },
      { shiftKey: true },
      { button: 1 },
      { defaultPrevented: true },
    ].map(click);
    for (const event of elsewhere) {
      act(() => result.current.open(event));
      expect(event.preventDefault).not.toHaveBeenCalled();
    }
    expect(window.location.pathname).toBe('/job-a');
    window.history.replaceState(null, '', '/job-b');
    act(() => result.current.open(click()));
    expect(prefetch).not.toHaveBeenCalled();
    expect(page.result.current).toBeNull();
  });

  it('is the link’s from any other page', () => {
    const { result } = renderHook(() => useRowOpening(row, false));
    const event = click();
    act(() => result.current.open(event));
    expect(event.preventDefault).not.toHaveBeenCalled();
    expect(window.location.pathname).toBe('/job-a');
  });

  it('moves the task page’s own address, with an entry to go back to', () => {
    renderHook(() => useTaskPageAddress());
    window.history.replaceState(null, '', '/job-a?view=context#latest');
    const { length } = window.history;
    const { result } = renderHook(() => useRowOpening(row, false));
    const event = click();
    act(() => result.current.open(event));
    expect(event.preventDefault).toHaveBeenCalledOnce();
    expect(window.location.href).toBe(`${window.location.origin}/job-b`);
    expect(window.history.length).toBe(length + 1);
    // Clicked again, it is the page on screen.
    act(() => result.current.open(click()));
    expect(window.history.length).toBe(length + 1);
  });

  it('says that the task is at hand, so that the page it leaves stays until it shows', () => {
    const opening = renderHook(() => useTaskOpening());
    const page = renderHook(() => useShownTaskOpening('job-a', true, vi.fn()));
    kept.add('job-b');
    const { result } = renderHook(() => useRowOpening(row, false));
    act(() => result.current.open(click()));
    expect(opening.result.current).toMatchObject({ jobId: 'job-b', shown: true });
    expect(page.result.current).toBeNull();
  });
});
