// @vitest-environment jsdom
import { act, cleanup, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { forgetOwnTasks, noteKeptTasks, type OwnTask } from '../ownTasks';
import { BAND } from '../reactions';
import {
  KEPT_AGAIN_MS,
  ENDED_TOGETHER_MS,
  ENDED_WAITS_MS,
  endedLine,
  useJuggling,
  useTasksEnded,
} from './ownTasks';

const goToTask = vi.hoisted(() => vi.fn());
vi.mock('../../../taskMove', () => ({ useGoToTask: () => goToTask }));

const task = (threadId: string, state: OwnTask['state'], title = `Task ${threadId}`): OwnTask => ({
  threadId,
  jobId: `job-${threadId}`,
  title,
  state,
});
const row = (key: string, state: string, title = `Task ${key}`) => ({
  job: {
    id: `job-${key}`,
    thread_id: key,
    title,
    state: state === 'done' ? 'succeeded' : state,
    conversation_state: state === 'running' || state === 'queued' ? state : 'idle',
  },
});
/** What the page keeps, as `shownTasks` hands it out. */
const page = vi.hoisted(() => ({ kept: [] as { job: { id: string } }[] }));
vi.mock('../../../AgentReadProvider', () => ({
  useAgentReads: () => ({
    shownTasks: {
      recent: () => page.kept.map(({ job }) => job.id),
      get: (jobId: string) => page.kept.find(({ job }) => job.id === jobId),
    },
  }),
}));
const pass = (ms: number) => act(() => vi.advanceTimersByTime(ms));
const listed = (...rows: ReturnType<typeof row>[]) => act(() => noteKeptTasks('me', rows));

beforeEach(() => {
  vi.useFakeTimers();
  forgetOwnTasks();
  page.kept = [];
  goToTask.mockClear();
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

it('names one finished task', () => {
  expect(endedLine([task('a', 'done')])).toMatchObject({
    mood: 'happy',
    says: 'nimbo.task.done',
    values: { title: 'Task a' },
  });
});

it('cuts a long title to 28 letters with an ellipsis, and does without one that is missing', () => {
  const long = endedLine([task('a', 'done', 'Rewrite the billing exports for the new ledger')]);
  expect(long.values?.title).toBe('Rewrite the billing exports…');
  expect(String(long.values?.title).length).toBeLessThanOrEqual(28);
  expect(endedLine([task('a', 'done', 'x'.repeat(28))]).values?.title).toBe('x'.repeat(28));
  expect(endedLine([task('a', 'done', '')]).says).toBe('nimbo.task.oneDone');
  expect(endedLine([task('a', 'failed', ' ')]).says).toBe('nimbo.task.oneFailed');
});

it('is sad about a failure, which comes before what finished with it', () => {
  expect(endedLine([task('a', 'failed')])).toMatchObject({
    mood: 'sad',
    says: 'nimbo.task.failed',
    values: { title: 'Task a' },
  });
  const mixed = endedLine([task('a', 'failed'), task('b', 'done')]);
  expect(mixed).toMatchObject({ mood: 'sad', says: 'nimbo.task.failed' });
  expect(mixed.opens.threadId).toBe('a');
  expect(endedLine([task('a', 'failed'), task('b', 'failed')])).toMatchObject({
    says: 'nimbo.task.manyFailed',
    values: { n: 2 },
  });
});

it('counts several that finished together, and opens the most recent', () => {
  const line = endedLine([task('a', 'done'), task('b', 'done'), task('c', 'done')]);
  expect(line).toMatchObject({ mood: 'happy', says: 'nimbo.task.manyDone', values: { n: 3 } });
  expect(line.opens.threadId).toBe('c');
});

it('tells of a task that finished while the page was open, in a line that opens it', () => {
  listed(row('a', 'running'));
  const { result } = renderHook(() => useTasksEnded('me', false));
  expect(result.current).toBeNull();
  listed(row('a', 'done'));
  expect(result.current).toBeNull();
  pass(ENDED_TOGETHER_MS);
  expect(result.current).toMatchObject({
    mood: 'happy',
    moodMs: 1_800,
    values: { title: 'Task a' },
    informs: true,
    repeats: true,
  });
  expect(result.current?.priority).toBeGreaterThanOrEqual(BAND.SERVICE);
  result.current?.onPress?.();
  expect(goToTask).toHaveBeenCalledWith({ jobId: 'job-a', threadId: 'a', title: 'Task a' });
  pass(ENDED_WAITS_MS);
  expect(result.current).toBeNull();
});

it('tells of several in one line', () => {
  listed(row('a', 'running'), row('b', 'running'));
  const { result } = renderHook(() => useTasksEnded('me', false));
  listed(row('a', 'done'));
  pass(ENDED_TOGETHER_MS - 1);
  listed(row('b', 'done'));
  pass(ENDED_TOGETHER_MS);
  expect(result.current).toMatchObject({ says: 'nimbo.task.manyDone', values: { n: 2 } });
  result.current?.onPress?.();
  expect(goToTask).toHaveBeenCalledWith(expect.objectContaining({ jobId: 'job-b' }));
});

it('says nothing of a task that ended before the page was open, or that its owner stopped', () => {
  listed(row('a', 'running'), row('b', 'running'));
  listed(row('a', 'done'));
  const { result } = renderHook(() => useTasksEnded('me', false));
  listed(row('b', 'cancelled'));
  pass(ENDED_TOGETHER_MS);
  expect(result.current).toBeNull();
});

it('says nothing while a task is being started, nor after that start has failed', () => {
  listed(row('a', 'running'), row('b', 'running'));
  const { result, rerender } = renderHook(({ starting }) => useTasksEnded('me', starting), {
    initialProps: { starting: false },
  });
  // Told before the start: it does not come back after it as a second happening.
  listed(row('a', 'done'));
  pass(ENDED_TOGETHER_MS);
  expect(result.current).not.toBeNull();
  rerender({ starting: true });
  expect(result.current).toBeNull();
  listed(row('b', 'failed'));
  pass(ENDED_TOGETHER_MS);
  rerender({ starting: false });
  expect(result.current).toBeNull();
});

it('juggles a ball for each running task, up to three, and none when nothing runs', () => {
  const { result } = renderHook(() => useJuggling());
  expect(result.current).toBeNull();
  listed(row('a', 'running'));
  expect(result.current).toMatchObject({ wears: 'juggling1' });
  expect(result.current?.mood).toBeUndefined();
  expect(result.current?.says).toBeUndefined();
  expect(result.current?.priority).toBeGreaterThanOrEqual(BAND.AMBIENT);
  expect(result.current?.priority).toBeLessThan(BAND.PROMPT);
  listed(row('b', 'running'));
  expect(result.current).toMatchObject({ wears: 'juggling2' });
  listed(row('c', 'queued'), row('d', 'running'), row('e', 'running'));
  expect(result.current).toMatchObject({ wears: 'juggling3' });
  listed(row('a', 'done'), row('b', 'done'), row('c', 'done'), row('d', 'done'), row('e', 'done'));
  expect(result.current).toBeNull();
});

it('looks at what the page keeps when it opens, and again a moment later, and asks nothing', () => {
  page.kept = [row('a', 'running')];
  const juggling = renderHook(() => useJuggling());
  const { result } = renderHook(() => useTasksEnded('me', false));
  expect(juggling.result.current).toMatchObject({ wears: 'juggling1' });
  // The page read the task again, which had finished.
  page.kept = [row('a', 'done')];
  pass(KEPT_AGAIN_MS[0]);
  expect(juggling.result.current).toBeNull();
  pass(ENDED_TOGETHER_MS);
  expect(result.current).toMatchObject({ says: 'nimbo.task.done', values: { title: 'Task a' } });
});
