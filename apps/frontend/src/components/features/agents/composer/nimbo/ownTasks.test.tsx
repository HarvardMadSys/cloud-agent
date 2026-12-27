// @vitest-environment jsdom
import { act, cleanup, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import {
  PUSH_BATCH_MS,
  receiveJobChange,
  receiveSync,
  receiveThreadChange,
  resetAgentPush,
} from '../../agentPush';
import {
  forgetOwnTasks,
  noteKeptTasks,
  onOwnTaskEnded,
  ownTaskState,
  useRunningTasks,
} from './ownTasks';

const kept = (thread: string, state: string, archived = false) => ({
  // Another object for each read of the task.
  thread: {},
  job: {
    id: `job-${thread}`,
    thread_id: thread,
    title: `Title of ${thread}`,
    state,
    conversation_state: state === 'running' || state === 'queued' ? state : 'idle',
    archived_at: archived ? '2026-12-26T00:00:00Z' : null,
  },
});
const pushes = () => act(() => vi.advanceTimersByTime(PUSH_BATCH_MS));
let revision = 1;
const push = (thread: string, state: 'running' | 'succeeded' | 'failed' | 'cancelled') =>
  receiveJobChange({
    id: `job-${thread}`,
    thread_id: thread,
    revision: (revision += 1),
    state,
    conversation_state: state === 'running' ? 'running' : 'idle',
  });

const ended = vi.fn();
let unlisten = () => {};

beforeEach(() => {
  vi.useFakeTimers();
  resetAgentPush();
  forgetOwnTasks();
  ended.mockClear();
  unlisten = onOwnTaskEnded(ended);
});
afterEach(() => {
  unlisten();
  cleanup();
  vi.useRealTimers();
});

it('names a state by the turn and by the conversation, which may have more to run', () => {
  expect(ownTaskState('running')).toBe('active');
  expect(ownTaskState('succeeded', 'queued')).toBe('active');
  expect(ownTaskState('succeeded', 'idle')).toBe('done');
  expect(ownTaskState('failed', 'failed')).toBe('failed');
  expect(ownTaskState('cancelled', 'idle')).toBe('stopped');
});

it('counts the tasks that run, from what the page keeps and from the change stream', () => {
  const { result } = renderHook(() => useRunningTasks());
  expect(result.current).toBe(0);
  act(() =>
    noteKeptTasks('me', [kept('a', 'running'), kept('b', 'succeeded'), kept('c', 'queued')]),
  );
  expect(result.current).toBe(2);
  push('d', 'running');
  pushes();
  expect(result.current).toBe(3);
  push('a', 'succeeded');
  pushes();
  expect(result.current).toBe(2);
});

it('tells of a task that ends, with the title the page kept', () => {
  noteKeptTasks('me', [kept('a', 'running')]);
  push('a', 'succeeded');
  pushes();
  expect(ended).toHaveBeenCalledTimes(1);
  expect(ended).toHaveBeenCalledWith({
    threadId: 'a',
    jobId: 'job-a',
    title: 'Title of a',
    state: 'done',
  });
});

it('takes a pushed title, and tells of a failure', () => {
  noteKeptTasks('me', [kept('a', 'running')]);
  receiveThreadChange({ id: 'a', revision: 5, title: 'Renamed' });
  push('a', 'failed');
  pushes();
  expect(ended).toHaveBeenCalledWith(
    expect.objectContaining({ title: 'Renamed', state: 'failed' }),
  );
});

it('tells of an end that only a kept copy shows, of a task a later read still showed running', () => {
  noteKeptTasks('me', [kept('a', 'running')]);
  // The page has read the task again.
  noteKeptTasks('me', [kept('a', 'running')]);
  noteKeptTasks('me', [kept('a', 'succeeded')]);
  expect(ended).toHaveBeenCalledTimes(1);
  noteKeptTasks('me', [kept('a', 'succeeded')]);
  expect(ended).toHaveBeenCalledTimes(1);
});

it('tells nothing of a task whose first copy was old: it had ended before anyone looked', () => {
  const { result } = renderHook(() => useRunningTasks());
  const old = kept('a', 'running');
  act(() => noteKeptTasks('me', [old]));
  expect(result.current).toBe(1);
  // The same copy, looked at again, says nothing new.
  act(() => noteKeptTasks('me', [old]));
  // Its title changed in this tab, which is no read of the task.
  act(() => noteKeptTasks('me', [{ ...old, job: { ...old.job, title: 'Renamed' } }]));
  act(() => noteKeptTasks('me', [kept('a', 'succeeded')]));
  expect(result.current).toBe(0);
  expect(ended).not.toHaveBeenCalled();
  // From here on its state is known: a turn that starts and ends is told.
  push('a', 'running');
  pushes();
  push('a', 'failed');
  pushes();
  expect(ended).toHaveBeenCalledTimes(1);
});

it('tells of an end the change stream brings, also of a task only one copy showed running', () => {
  noteKeptTasks('me', [kept('a', 'running')]);
  push('a', 'succeeded');
  pushes();
  expect(ended).toHaveBeenCalledWith(expect.objectContaining({ threadId: 'a', state: 'done' }));
});

it('does not tell of a later turn that one old copy showed running', () => {
  noteKeptTasks('me', [kept('a', 'succeeded')]);
  const turn = kept('a', 'running');
  turn.job.id = 'job-a-2';
  noteKeptTasks('me', [turn]);
  const over = kept('a', 'succeeded');
  over.job.id = 'job-a-2';
  noteKeptTasks('me', [over]);
  expect(ended).not.toHaveBeenCalled();
});

it('takes the word of the change stream over an older kept copy, but its title', () => {
  const { result } = renderHook(() => useRunningTasks());
  push('a', 'running');
  pushes();
  push('a', 'succeeded');
  pushes();
  expect(ended).toHaveBeenCalledWith(expect.objectContaining({ title: undefined }));
  // The page has not read the task again yet.
  act(() => noteKeptTasks('me', [kept('a', 'running')]));
  expect(result.current).toBe(0);
  push('a', 'running');
  pushes();
  push('a', 'failed');
  pushes();
  expect(ended).toHaveBeenLastCalledWith(
    expect.objectContaining({ title: 'Title of a', state: 'failed' }),
  );
});

it('tells nothing of a task it never saw running', () => {
  noteKeptTasks('me', [kept('a', 'succeeded')]);
  push('a', 'succeeded');
  push('z', 'failed');
  pushes();
  expect(ended).not.toHaveBeenCalled();
});

it('forgets a task that is archived or deleted, and another account’s', () => {
  const { result } = renderHook(() => useRunningTasks());
  act(() =>
    noteKeptTasks('me', [kept('a', 'running'), kept('b', 'running'), kept('c', 'running')]),
  );
  receiveThreadChange({ id: 'a', revision: 2, archived_at: '2026-12-26T00:00:00Z' });
  receiveJobChange({ id: 'job-b', deleted: true });
  pushes();
  expect(result.current).toBe(1);
  act(() => noteKeptTasks('me', [kept('c', 'running', true)]));
  expect(result.current).toBe(0);
  act(() => noteKeptTasks('me', [kept('d', 'running')]));
  act(() => noteKeptTasks('you', []));
  expect(result.current).toBe(0);
  expect(ended).not.toHaveBeenCalled();
});

it('trusts a kept copy again after the change stream had a gap', () => {
  const { result } = renderHook(() => useRunningTasks());
  push('a', 'running');
  pushes();
  expect(result.current).toBe(1);
  // The task ended while nothing was pushed.
  receiveSync();
  pushes();
  act(() => noteKeptTasks('me', [kept('a', 'succeeded')]));
  expect(result.current).toBe(0);
  expect(ended).toHaveBeenCalledWith(expect.objectContaining({ threadId: 'a', state: 'done' }));
});
