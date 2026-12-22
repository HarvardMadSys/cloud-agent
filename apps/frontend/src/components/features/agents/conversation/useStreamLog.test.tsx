// @vitest-environment jsdom
import { act, cleanup, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import type { AgentThreadEventApi } from '@/lib/api/agents';
import { STREAM_BATCH_MS } from './eventLog';
import { useStreamLog } from './useStreamLog';

beforeEach(() => {
  vi.useFakeTimers();
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

function row(id: number, jobId = 'a'): AgentThreadEventApi {
  return {
    id,
    attempt_id: 1,
    seq: id,
    event_type: 'message',
    payload: { text: `event ${id}` },
    created_at: null,
    job_id: jobId,
    turn_no: 1,
  };
}

// Both effects in useAgentJob depend on `ops` alone: a new identity would reopen the stream on a
// render.
it('keeps the ops object across commits and a turn switch', () => {
  const { result, rerender } = renderHook(({ jobId }) => useStreamLog(jobId), {
    initialProps: { jobId: 'a' },
  });
  const ops = result.current.ops;

  act(() => {
    const event = row(1);
    result.current.ops.queue(event, event);
    vi.advanceTimersByTime(STREAM_BATCH_MS);
  });
  expect(result.current.log.thread.map((item) => item.id)).toEqual([1]);
  expect(result.current.ops).toBe(ops);

  act(() => {
    result.current.ops.merge({ live: [row(2)], thread: [row(2)] });
    result.current.ops.settle({ live: [row(3)], thread: [row(3)] });
  });
  rerender({ jobId: 'a' });
  expect(result.current.ops).toBe(ops);

  rerender({ jobId: 'b' });
  act(() => {
    result.current.ops.reset();
  });
  expect(result.current.log.thread).toEqual([]);
  expect(result.current.ops).toBe(ops);
});

const ids = (rows: { id: number }[]) => rows.map((item) => item.id);

// The stream marks a frame read when it buffers it, so a turn switch inside the window must keep
// it.
it('keeps a left turn’s buffered frames for when the reader comes back', () => {
  const { result, rerender } = renderHook(({ jobId }) => useStreamLog(jobId), {
    initialProps: { jobId: 'b' },
  });
  act(() => {
    result.current.ops.open([row(1, 'b'), row(2, 'b')], new Set(['b']));
    result.current.ops.queue(row(3, 'b'), row(3, 'b'));
    result.current.ops.queue(row(4, 'b'), row(4, 'b'));
  });

  rerender({ jobId: 'a' });
  expect(ids(result.current.log.live)).toEqual([1, 2, 3, 4]);
  rerender({ jobId: 'b' });
  act(() => {
    vi.advanceTimersByTime(STREAM_BATCH_MS);
  });

  expect(ids(result.current.log.live)).toEqual([1, 2, 3, 4]);
  expect(ids(result.current.log.thread)).toEqual([1, 2, 3, 4]);
});

it('focuses a turn switched to on its own rows of the conversation, not the left turn’s', () => {
  const thread = [row(1, 'a'), row(2, 'a'), row(3, 'b'), row(4, 'b')];
  const { result, rerender } = renderHook(({ jobId }) => useStreamLog(jobId), {
    initialProps: { jobId: 'b' },
  });
  act(() => {
    result.current.ops.open(thread, new Set(['a', 'b']));
  });

  rerender({ jobId: 'a' });
  // The turn being left stays on screen until the next one's row is read.
  expect(ids(result.current.log.live)).toEqual([3, 4]);
  act(() => {
    result.current.ops.focus();
  });

  expect(ids(result.current.log.live)).toEqual([1, 2]);
  expect(result.current.log.thread).toBe(thread);
});

it('opens the next turn over what the conversation streamed since it was read', () => {
  const { result, rerender } = renderHook(({ jobId }) => useStreamLog(jobId), {
    initialProps: { jobId: 'a' },
  });
  act(() => {
    result.current.ops.settle({ live: [row(1, 'a')], thread: [row(1, 'a')] });
    result.current.ops.queue(row(2, 'a'), row(2, 'a'));
    result.current.ops.flush();
  });

  rerender({ jobId: 'b' });
  act(() => {
    result.current.ops.open([row(1, 'a')], new Set(['a', 'b']));
  });
  expect(ids(result.current.log.live)).toEqual([]);
  expect(ids(result.current.log.thread)).toEqual([1, 2]);

  rerender({ jobId: 'other' });
  act(() => {
    result.current.ops.open([], new Set(['other']));
  });
  expect(ids(result.current.log.thread)).toEqual([]);
});

it('commits a lifecycle frame’s window at once, with the frames before it', () => {
  const { result } = renderHook(() => useStreamLog('a'));
  const lifecycle = { ...row(2), event_type: 'lifecycle', payload: { phase: 'started' } };
  act(() => {
    result.current.ops.queue(row(1), row(1));
    result.current.ops.queue(lifecycle, lifecycle);
  });

  expect(ids(result.current.log.live)).toEqual([1, 2]);
});
