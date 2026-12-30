// @vitest-environment jsdom
import {
  act,
  cleanup,
  createEvent,
  fireEvent,
  render,
  renderHook,
  screen,
} from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ShownTask } from '@/lib/api/shownTasks';
import {
  conversationAt,
  useConversationOnPage,
  useTaskPageAddress,
} from './conversation/turnAddress';
import { AgentReadProvider, useAgentReads } from './AgentReadProvider';
import { TaskLink, useGoToTask, type TaskTarget } from './taskMove';
import { openTask, QUICK_MOVE_MS, resetTaskOpenings, useTaskOpening } from './taskOpening';

const push = vi.hoisted(() => vi.fn());
vi.mock('next/navigation', () => ({ useRouter: () => ({ push }) }));

const address = () => window.location.href.slice(window.location.origin.length);
const task = { jobId: 'job-b', threadId: 'thread-b', title: 'Other task' };

/** The task page at the turn `job-a` of the conversation `thread-a`. */
function showTaskPage() {
  renderHook(() => {
    useTaskPageAddress(true);
    useConversationOnPage('thread-a', 'job-a');
  });
}
function goTo(to: TaskTarget) {
  const { result } = renderHook(() => useGoToTask());
  act(() => result.current(to));
}

beforeEach(() => {
  push.mockReset();
  resetTaskOpenings();
  window.history.replaceState(null, '', '/job-a?view=context');
});
afterEach(cleanup);

describe('a move to a task', () => {
  it('is the router’s from any other page', () => {
    goTo(task);
    expect(push).toHaveBeenCalledExactlyOnceWith('/job-b');
    expect(address()).toBe('/job-a?view=context');
  });

  it('is made in place on a task page, under the name of the task', () => {
    showTaskPage();
    const opening = renderHook(() => useTaskOpening());
    const { length } = window.history;
    goTo(task);
    expect(address()).toBe('/job-b');
    expect(window.history.length).toBe(length + 1);
    expect(opening.result.current).toMatchObject({ jobId: 'job-b', title: 'Other task' });
    expect(push).not.toHaveBeenCalled();
  });

  it('to the task on screen leaves its page as it is, at its next turn too', () => {
    showTaskPage();
    window.history.replaceState(null, '', '/job-a');
    const opening = renderHook(() => useTaskOpening());
    const { length } = window.history;
    const written = vi.spyOn(window.history, 'replaceState');
    goTo({ jobId: 'job-a', threadId: 'thread-a' });
    expect(address()).toBe('/job-a');
    // Which is how the router learns to give up a page it was on its way to.
    expect(written).toHaveBeenCalledOnce();
    written.mockRestore();
    window.history.replaceState(null, '', '/job-a?view=context');
    goTo({ jobId: 'job-a2', threadId: 'thread-a' });
    expect(address()).toBe('/job-a2?view=context');
    expect(conversationAt('job-a2')).toBe(conversationAt('job-a'));
    expect(window.history.length).toBe(length);
    expect(opening.result.current).toBeNull();
    expect(push).not.toHaveBeenCalled();
  });

  it('to the task on screen keeps what its page draws until it has read it', () => {
    showTaskPage();
    window.history.replaceState(null, '', '/job-a');
    const opening = renderHook(() => useTaskOpening());
    act(() => openTask({ jobId: 'job-a', title: 'Task' }));
    goTo({ jobId: 'job-a', threadId: 'thread-a' });
    expect(opening.result.current).toMatchObject({ jobId: 'job-a', title: 'Task' });
  });
});

describe('the reads a move starts', () => {
  it('are left to the page of a task it has a copy of, in a reader’s quick clicks', () => {
    showTaskPage();
    const { result } = renderHook(() => ({ goTo: useGoToTask(), reads: useAgentReads() }), {
      wrapper: ({ children }) => <AgentReadProvider userId="alice">{children}</AgentReadProvider>,
    });
    const { reads } = result.current;
    const prefetch = vi.spyOn(reads, 'prefetch').mockReturnValue();
    vi.spyOn(reads.shownTasks, 'get').mockImplementation((jobId) =>
      jobId === 'kept' ? ({} as ShownTask) : undefined,
    );
    const read = (jobId: string) => {
      prefetch.mockClear();
      act(() => result.current.goTo({ jobId, threadId: `thread-${jobId}` }));
      return prefetch.mock.calls.length;
    };
    vi.useFakeTimers();
    expect(read('kept')).toBe(1);
    expect(read('new')).toBe(1);
    expect(read('kept')).toBe(0);
    vi.advanceTimersByTime(QUICK_MOVE_MS);
    expect(read('new')).toBe(1);
    vi.advanceTimersByTime(QUICK_MOVE_MS);
    expect(read('kept')).toBe(1);
    vi.useRealTimers();
  });
});

describe('a link to a task', () => {
  /** Clicks the link, and answers whether it was left to follow its address. */
  function followed(init?: MouseEventInit): boolean {
    const onClick = vi.fn();
    render(
      <TaskLink to={task} onClick={onClick}>
        Open
      </TaskLink>,
    );
    const link = screen.getByRole('link', { name: 'Open' });
    expect(link.getAttribute('href')).toBe('/job-b');
    const click = createEvent.click(link, { button: 0, ...init });
    // Last to hear of it, so that jsdom does not navigate.
    let left = false;
    const stop = (event: Event) => {
      left = !event.defaultPrevented;
      event.preventDefault();
    };
    window.addEventListener('click', stop);
    fireEvent(link, click);
    window.removeEventListener('click', stop);
    expect(onClick).toHaveBeenCalledOnce();
    return left;
  }

  it('moves a task page in place', () => {
    showTaskPage();
    expect(followed()).toBe(false);
    expect(address()).toBe('/job-b');
  });

  it('is left alone when it opens elsewhere, and on any other page', () => {
    expect(followed()).toBe(true);
    cleanup();
    showTaskPage();
    expect(followed({ metaKey: true })).toBe(true);
    expect(address()).toBe('/job-a?view=context');
  });
});
