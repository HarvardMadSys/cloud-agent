// @vitest-environment jsdom
import { act, cleanup, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { AgentJobApi } from '@/lib/api/agents';
import {
  onceRested,
  openCreatedTask,
  openTask,
  QUICK_MOVE_MS,
  QUICK_MOVE_REST_MS,
  resetTaskOpenings,
  useShownTaskOpening,
  type TaskOpening,
} from './taskOpening';

beforeEach(resetTaskOpenings);
afterEach(cleanup);

const reread = vi.fn();
function page(jobId: string, settled: boolean) {
  return renderHook(
    (props: { settled: boolean }) => useShownTaskOpening(jobId, props.settled, reread),
    { initialProps: { settled } },
  );
}

describe('the task being opened', () => {
  it('replaces the conversation a page leaves, from the click on', () => {
    const source = page('job-a', true);
    expect(source.result.current).toBeNull();
    act(() => openTask({ jobId: 'job-b', title: 'Other task', repo: 'owner/repo' }));
    expect(source.result.current).toMatchObject({ jobId: 'job-b', title: 'Other task' });
    // A second click before the route answered: the newer task is the one shown.
    act(() => openTask({ jobId: 'job-c', title: 'Third task' }));
    expect(source.result.current?.title).toBe('Third task');
  });

  it('names the page it led to until that page has read the task, and is then forgotten', () => {
    act(() => openTask({ jobId: 'job-b', title: 'Other task' }));
    const destination = page('job-b', false);
    expect(destination.result.current?.title).toBe('Other task');
    destination.rerender({ settled: true });
    expect(destination.result.current).toBeNull();
    const later = page('job-b', false);
    expect(later.result.current).toBeNull();
  });

  it('is not shown by a page it did not lead to', () => {
    act(() => openTask({ jobId: 'job-b', title: 'Other task' }));
    const elsewhere = page('job-d', false);
    expect(elsewhere.result.current).toBeNull();
  });

  it('is forgotten when the page it led to could not read the task', () => {
    act(() => openTask({ jobId: 'job-b', title: 'Other task' }));
    const destination = page('job-b', true);
    expect(destination.result.current).toBeNull();
    expect(page('job-b', false).result.current).toBeNull();
  });
});

describe('a page that shows another task at once', () => {
  it('stays on screen until then', () => {
    const source = page('job-a', true);
    act(() => openTask({ jobId: 'job-b', title: 'Other task', shown: true }));
    expect(source.result.current).toBeNull();
    // Of two clicks the later one counts, and its task is not at hand.
    act(() => openTask({ jobId: 'job-c', title: 'Third task' }));
    expect(source.result.current?.title).toBe('Third task');
  });
});

describe('coming back before the page has left', () => {
  it('shows the task again, and reads it again once', () => {
    reread.mockClear();
    const source = page('job-a', true);
    act(() => openTask({ jobId: 'job-b', title: 'Other task' }));
    expect(source.result.current?.jobId).toBe('job-b');
    expect(reread).not.toHaveBeenCalled();
    act(() => openTask({ jobId: 'job-a', title: 'First task' }));
    expect(source.result.current).toBeNull();
    source.rerender({ settled: true });
    expect(reread).toHaveBeenCalledOnce();
    // Forgotten, so the next load of the task is not named by it.
    source.rerender({ settled: false });
    expect(source.result.current).toBeNull();
  });
});

describe('a task just created', () => {
  const created = { id: 'job-new', title: null, repo: 'owner/repo' } as unknown as AgentJobApi;

  function shown(): TaskOpening | null {
    return page('job-new', false).result.current;
  }

  it('is named by the first line of what was sent until it has a title, and draws it when asked', () => {
    openCreatedTask(created, 'Fix the flaky test\nIt fails on CI', { firstMessage: true });
    expect(shown()).toMatchObject({
      title: 'Fix the flaky test',
      repo: 'owner/repo',
      prompt: 'Fix the flaky test\nIt fails on CI',
    });
  });

  it('keeps a title the creation answered with, and draws no message unless asked', () => {
    openCreatedTask({ ...created, title: 'Flaky test' }, 'Fix the flaky test');
    expect(shown()).toMatchObject({ title: 'Flaky test', prompt: undefined });
  });
});

describe('what a page reads beside its conversation', () => {
  const open = (jobId: string) => openTask({ jobId, title: jobId });
  beforeEach(() => void vi.useFakeTimers());
  afterEach(() => void vi.useRealTimers());

  it('is read at once on a task opened by itself', () => {
    const read = vi.fn();
    onceRested(read);
    expect(read).toHaveBeenCalledTimes(1);
    open('job-a');
    onceRested(read);
    expect(read).toHaveBeenCalledTimes(2);
    vi.advanceTimersByTime(QUICK_MOVE_MS);
    open('job-b');
    onceRested(read);
    expect(read).toHaveBeenCalledTimes(3);
  });

  it('waits on a task opened right after another, and is not read once that is left', () => {
    const [passed, stayed] = [vi.fn(), vi.fn()];
    open('job-a');
    vi.advanceTimersByTime(200);
    open('job-b');
    const leave = onceRested(passed);
    vi.advanceTimersByTime(200);
    leave();
    open('job-c');
    onceRested(stayed);
    vi.advanceTimersByTime(QUICK_MOVE_REST_MS - 1);
    expect(stayed).not.toHaveBeenCalled();
    vi.advanceTimersByTime(1);
    expect(stayed).toHaveBeenCalledOnce();
    // The page goes on reading as before.
    onceRested(stayed);
    expect(stayed).toHaveBeenCalledTimes(2);
    expect(passed).not.toHaveBeenCalled();
  });
});
