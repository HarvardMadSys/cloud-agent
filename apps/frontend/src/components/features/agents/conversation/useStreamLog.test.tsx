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

// Both effects in useAgentJobs depend on `ops` alone: a new identity would
// abort and reopen the stream, and read the conversation again, on a render.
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
