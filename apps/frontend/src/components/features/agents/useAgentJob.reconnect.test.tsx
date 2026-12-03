// @vitest-environment jsdom
// A turn's event stream that cannot connect, or that the server refuses: what
// the turn view reads again meanwhile, how long it waits before it opens the
// stream again, and where that stream resumes. Each wait is drawn at random
// (`reconnectDelay`), so every test here says where in its range the draw falls.
import '@testing-library/jest-dom/vitest';

import { act, cleanup, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  getAgentJob,
  getAgentJobGitMetadata,
  getAgentJobThread,
  listAllAgentThreadEvents,
  streamAgentJob,
  type AgentJobApi,
  type AgentThreadApi,
  type AgentThreadEventApi,
} from '@/lib/api/agents';
import { StreamRefusedError } from '@/lib/api/reconnect';
import { drawReconnectsAt } from '@/lib/api/reconnectTestSupport';
import { APIError } from '@/lib/utils/errors';

import { PUSH_BATCH_MS, receiveJobChange, resetAgentPush, setAgentPushLive } from './agentPush';
import { STREAM_RETRY_MAX_MS, STREAM_RETRY_MIN_MS, useAgentJob } from './useAgentJobs';
import { jobRow } from '@/test/agentJobs';

vi.mock('@/lib/api/agents', () => ({
  getAgentJob: vi.fn(),
  getAgentJobGitMetadata: vi.fn(),
  getAgentJobThread: vi.fn(),
  listAllAgentThreadEvents: vi.fn(),
  streamAgentJob: vi.fn(),
}));

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(getAgentJobGitMetadata).mockResolvedValue({
    available: false,
  } as Awaited<ReturnType<typeof getAgentJobGitMetadata>>);
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

/** A turn's stream that stays open; one that returns without the turn ending could not connect. */
function stayOpen(): Promise<void> {
  return new Promise(() => undefined);
}

/** A turn's stream that the server answers with `status`, reported as `streamAgentJob` does. */
function refusedWith(status: number, retryAfterMs = 0): typeof streamAgentJob {
  return async (_id, options) => {
    const answer = new APIError('refused', 'The server refused the stream', status);
    options.onError?.(new StreamRefusedError(answer, retryAfterMs));
  };
}

function event(
  id: number,
  event_type: string,
  payload: Record<string, unknown>,
  attempt_id = 10,
): AgentThreadEventApi {
  return {
    id,
    seq: id,
    event_type,
    payload,
    attempt_id,
    job_id: 'live-job',
    turn_no: 1,
    created_at: `2026-09-11T10:00:0${id}.000Z`,
  } as AgentThreadEventApi;
}

const settled = jobRow({
  id: 'settled-job',
  state: 'succeeded',
  conversation_state: 'idle',
  thread_id: 'live-thread',
  turn_no: 1,
  task_prompt: 'Fix it',
  runtime: 'codex',
  model: 'test',
  title: 'Fix it',
  title_source: 'fallback',
  published_pr_url: null,
  revision: 2,
  thread_revision: 3,
});

function serve(job: AgentJobApi): void {
  vi.mocked(getAgentJob).mockResolvedValue(job);
  vi.mocked(getAgentJobThread).mockResolvedValue({
    thread_id: job.thread_id,
    jobs: [job],
    messages: [],
  } as unknown as AgentThreadApi);
  vi.mocked(listAllAgentThreadEvents).mockResolvedValue([]);
}

describe('useAgentJob with the owner change stream', () => {
  afterEach(() => resetAgentPush());
  // Every pause at its ceiling: the fixed schedule these tests were written for.
  beforeEach(() => drawReconnectsAt(1));

  describe('when its stream cannot connect', () => {
    const running = { ...settled, state: 'running', conversation_state: 'running' } as AgentJobApi;
    const ended = { ...running, state: 'succeeded', conversation_state: 'idle', revision: 5 };
    const lastWords = { ...event(9, 'message', { text: 'The last words' }), job_id: settled.id };

    it('reads the conversation again, which ends a turn that has ended with its last events', async () => {
      vi.useFakeTimers();
      serve(running);
      vi.mocked(streamAgentJob).mockResolvedValue(undefined);
      vi.mocked(getAgentJob)
        .mockResolvedValueOnce(running)
        .mockResolvedValue(ended as AgentJobApi);
      vi.mocked(listAllAgentThreadEvents).mockResolvedValueOnce([]).mockResolvedValue([lastWords]);
      const { result } = renderHook(() => useAgentJob(settled.id));
      await act(async () => {});
      await act(async () => vi.advanceTimersByTimeAsync(0));

      expect(listAllAgentThreadEvents).toHaveBeenCalledTimes(2);
      expect(result.current.job?.state).not.toBe('running');
      expect(result.current.events.map((item) => item.payload?.text)).toContain('The last words');
      await act(async () => vi.advanceTimersByTimeAsync(STREAM_RETRY_MAX_MS));
      expect(streamAgentJob).toHaveBeenCalledTimes(1);
    });

    it('ends a turn that ends during the read that recovers it only with its last events', async () => {
      vi.useFakeTimers();
      serve(running);
      vi.mocked(streamAgentJob).mockResolvedValue(undefined);
      // What the database holds: the last message and the end commit together.
      const stored = { ended: false };
      let answerRow!: () => void;
      vi.mocked(getAgentJob)
        .mockResolvedValueOnce(running)
        .mockImplementationOnce(
          () =>
            new Promise((resolve) => {
              answerRow = () => resolve((stored.ended ? ended : running) as AgentJobApi);
            }),
        )
        .mockResolvedValue(ended as AgentJobApi);
      vi.mocked(listAllAgentThreadEvents).mockImplementation(async () =>
        stored.ended ? [lastWords] : [],
      );
      const { result } = renderHook(() => useAgentJob(settled.id));
      await act(async () => {});
      await act(async () => vi.advanceTimersByTimeAsync(0));
      expect(getAgentJob).toHaveBeenCalledTimes(2);

      // The turn stores its last message and ends while that read is under way.
      stored.ended = true;
      await act(async () => answerRow());
      await act(async () => vi.advanceTimersByTimeAsync(0));

      expect(result.current.job?.state).not.toBe('running');
      expect(result.current.events.map((item) => item.payload?.text)).toContain('The last words');
      await act(async () => vi.advanceTimersByTimeAsync(120_000));
      expect(result.current.events.map((item) => item.payload?.text)).toContain('The last words');
    });

    it('shows the last events of a turn that ends as the conversation opens', async () => {
      vi.useFakeTimers();
      serve(running);
      vi.mocked(streamAgentJob).mockImplementation(stayOpen);
      const stored = { ended: false };
      let answerRow!: () => void;
      vi.mocked(getAgentJob).mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            answerRow = () => resolve((stored.ended ? ended : running) as AgentJobApi);
          }),
      );
      vi.mocked(listAllAgentThreadEvents).mockImplementation(async () =>
        stored.ended ? [lastWords] : [],
      );
      const { result } = renderHook(() => useAgentJob(settled.id));
      await act(async () => {});

      stored.ended = true;
      await act(async () => answerRow());
      await act(async () => vi.advanceTimersByTimeAsync(0));

      expect(result.current.job?.state).not.toBe('running');
      expect(result.current.events.map((item) => item.payload?.text)).toContain('The last words');
      expect(streamAgentJob).not.toHaveBeenCalled();
    });

    it('opens it again after a growing pause while the turn runs', async () => {
      vi.useFakeTimers();
      serve(running);
      vi.mocked(streamAgentJob)
        .mockResolvedValueOnce(undefined)
        .mockResolvedValueOnce(undefined)
        .mockImplementation(stayOpen);
      const { result } = renderHook(() => useAgentJob(settled.id));
      await act(async () => {});
      expect(streamAgentJob).toHaveBeenCalledTimes(1);
      expect(listAllAgentThreadEvents).toHaveBeenCalledTimes(2);
      expect(result.current.job?.state).toBe('running');

      await act(async () => vi.advanceTimersByTimeAsync(STREAM_RETRY_MIN_MS));
      expect(streamAgentJob).toHaveBeenCalledTimes(2);
      // It failed again: twice the pause before the next try.
      await act(async () => vi.advanceTimersByTimeAsync(STREAM_RETRY_MIN_MS));
      expect(streamAgentJob).toHaveBeenCalledTimes(2);
      await act(async () => vi.advanceTimersByTimeAsync(STREAM_RETRY_MIN_MS));
      expect(streamAgentJob).toHaveBeenCalledTimes(3);
      await act(async () => vi.advanceTimersByTimeAsync(STREAM_RETRY_MAX_MS));
      expect(streamAgentJob).toHaveBeenCalledTimes(3);
    });

    it('reads the conversation again once it reconnects, clearing a read that failed meanwhile', async () => {
      vi.useFakeTimers();
      serve(running);
      let stream!: Parameters<typeof streamAgentJob>[1];
      vi.mocked(streamAgentJob)
        .mockResolvedValueOnce(undefined)
        .mockImplementation((_id, options) => {
          stream = options;
          return new Promise(() => undefined);
        });
      // The read that the failed connection prompts fails as well.
      vi.mocked(listAllAgentThreadEvents)
        .mockResolvedValueOnce([])
        .mockRejectedValueOnce(new Error('Failed to fetch'))
        .mockResolvedValue([]);
      const { result } = renderHook(() => useAgentJob(settled.id));
      await act(async () => {});
      expect(result.current.error).toBe('Failed to fetch');

      await act(async () => vi.advanceTimersByTimeAsync(STREAM_RETRY_MIN_MS));
      expect(streamAgentJob).toHaveBeenCalledTimes(2);
      // Connected, though the turn has said nothing new yet.
      await act(async () => {
        stream.onOpen?.();
        await vi.advanceTimersByTimeAsync(0);
      });
      expect(listAllAgentThreadEvents).toHaveBeenCalledTimes(3);
      expect(result.current.error).toBeNull();
      expect(result.current.job?.state).toBe('running');

      // Later connections of the same stream are its ordinary resumes.
      await act(async () => {
        stream.onOpen?.();
        await vi.advanceTimersByTimeAsync(0);
      });
      expect(listAllAgentThreadEvents).toHaveBeenCalledTimes(3);
      expect(streamAgentJob).toHaveBeenCalledTimes(2);
    });

    it('does not read the conversation again when its stream opens first time', async () => {
      vi.useFakeTimers();
      serve(running);
      let stream!: Parameters<typeof streamAgentJob>[1];
      vi.mocked(streamAgentJob).mockImplementation((_id, options) => {
        stream = options;
        return new Promise(() => undefined);
      });
      renderHook(() => useAgentJob(settled.id));
      await act(async () => {});
      await act(async () => {
        stream.onOpen?.();
        await vi.advanceTimersByTimeAsync(0);
      });
      expect(listAllAgentThreadEvents).toHaveBeenCalledTimes(1);
    });

    it('reads the conversation whole when a pushed end arrives before it is open again', async () => {
      vi.useFakeTimers();
      serve(running);
      vi.mocked(streamAgentJob).mockResolvedValueOnce(undefined).mockImplementation(stayOpen);
      const { result } = renderHook(() => useAgentJob(settled.id));
      await act(async () => {});
      expect(listAllAgentThreadEvents).toHaveBeenCalledTimes(2);

      vi.mocked(getAgentJob).mockResolvedValue(ended as AgentJobApi);
      vi.mocked(listAllAgentThreadEvents).mockResolvedValue([lastWords]);
      await act(async () => {
        receiveJobChange({
          id: settled.id,
          thread_id: 'live-thread',
          revision: 5,
          state: 'succeeded',
          conversation_state: 'idle',
        });
        await vi.advanceTimersByTimeAsync(PUSH_BATCH_MS);
      });

      expect(listAllAgentThreadEvents).toHaveBeenCalledTimes(3);
      expect(result.current.job?.state).not.toBe('running');
      expect(result.current.events.map((item) => item.payload?.text)).toContain('The last words');
      await act(async () => vi.advanceTimersByTimeAsync(STREAM_RETRY_MAX_MS));
      expect(streamAgentJob).toHaveBeenCalledTimes(1);
    });
  });
});

describe('useAgentJob when the server refuses its stream', () => {
  afterEach(() => resetAgentPush());

  // A turn whose title has settled, so nothing reads its row on a clock.
  const running = {
    ...settled,
    state: 'running',
    conversation_state: 'running',
    title_source: 'manual',
  } as AgentJobApi;
  const ended = { ...running, state: 'succeeded', conversation_state: 'idle', revision: 5 };
  const lastWords = { ...event(9, 'message', { text: 'The last words' }), job_id: running.id };

  /** The reads of the conversation so far: its row, turns, events and workspace status. */
  function conversationReads(): number[] {
    return [getAgentJob, getAgentJobThread, listAllAgentThreadEvents, getAgentJobGitMetadata].map(
      (read) => vi.mocked(read).mock.calls.length,
    );
  }

  it('waits out a 429 without reading the conversation again, no sooner than it asks', async () => {
    vi.useFakeTimers();
    // Each pause: the Retry-After, then half of its ceiling.
    drawReconnectsAt(0);
    serve(running);
    let stream!: Parameters<typeof streamAgentJob>[1];
    vi.mocked(streamAgentJob)
      .mockImplementationOnce(refusedWith(429, 5_000))
      .mockImplementationOnce(refusedWith(429, 5_000))
      .mockImplementation((_id, options) => {
        stream = options;
        return stayOpen();
      });
    renderHook(() => useAgentJob(running.id));
    await act(async () => {});
    expect(streamAgentJob).toHaveBeenCalledTimes(1);

    await act(async () => vi.advanceTimersByTimeAsync(5_000 + STREAM_RETRY_MIN_MS / 2 - 1));
    expect(streamAgentJob).toHaveBeenCalledTimes(1);
    await act(async () => vi.advanceTimersByTimeAsync(1));
    expect(streamAgentJob).toHaveBeenCalledTimes(2);
    // Refused again: the same floor, then half of a ceiling twice as high.
    await act(async () => vi.advanceTimersByTimeAsync(5_000 + STREAM_RETRY_MIN_MS - 1));
    expect(streamAgentJob).toHaveBeenCalledTimes(2);
    await act(async () => vi.advanceTimersByTimeAsync(1));
    expect(streamAgentJob).toHaveBeenCalledTimes(3);

    // Admitted at last. Only the turn's row was read while it waited, once
    // after each refusal, and nothing is read now.
    await act(async () => {
      stream.onOpen?.();
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(conversationReads()).toEqual([3, 1, 1, 1]);
  });

  it('reads the conversation again after any other refusal, as a 502 during a restart', async () => {
    vi.useFakeTimers();
    drawReconnectsAt(0);
    serve(running);
    vi.mocked(streamAgentJob).mockImplementationOnce(refusedWith(502)).mockImplementation(stayOpen);
    renderHook(() => useAgentJob(running.id));
    await act(async () => {});
    expect(conversationReads()).toEqual([2, 2, 2, 2]);

    // Nothing to wait out first: half of the first ceiling.
    await act(async () => vi.advanceTimersByTimeAsync(STREAM_RETRY_MIN_MS / 2 - 1));
    expect(streamAgentJob).toHaveBeenCalledTimes(1);
    await act(async () => vi.advanceTimersByTimeAsync(1));
    expect(streamAgentJob).toHaveBeenCalledTimes(2);
  });

  it('reads the conversation again after a 503, then waits at least its Retry-After', async () => {
    vi.useFakeTimers();
    // The least a draw gives: the Retry-After, then half the first ceiling.
    drawReconnectsAt(0);
    serve(running);
    vi.mocked(streamAgentJob)
      .mockImplementationOnce(refusedWith(503, 5_000))
      .mockImplementation(stayOpen);
    renderHook(() => useAgentJob(running.id));
    await act(async () => {});
    expect(conversationReads()).toEqual([2, 2, 2, 2]);

    await act(async () => vi.advanceTimersByTimeAsync(5_000 + STREAM_RETRY_MIN_MS / 2 - 1));
    expect(streamAgentJob).toHaveBeenCalledTimes(1);
    await act(async () => vi.advanceTimersByTimeAsync(1));
    expect(streamAgentJob).toHaveBeenCalledTimes(2);
  });

  it('reads once more on opening when a read made while it was down failed, 429s between', async () => {
    vi.useFakeTimers();
    drawReconnectsAt(0);
    serve(running);
    let stream!: Parameters<typeof streamAgentJob>[1];
    vi.mocked(streamAgentJob)
      .mockImplementationOnce(refusedWith(502))
      .mockImplementationOnce(refusedWith(429, 5_000))
      .mockImplementation((_id, options) => {
        stream = options;
        return stayOpen();
      });
    // The read the 502 prompts fails as well.
    vi.mocked(listAllAgentThreadEvents)
      .mockResolvedValueOnce([])
      .mockRejectedValueOnce(new Error('Failed to fetch'))
      .mockResolvedValue([]);
    const { result } = renderHook(() => useAgentJob(running.id));
    await act(async () => {});
    expect(result.current.error).toBe('Failed to fetch');

    await act(async () => vi.advanceTimersByTimeAsync(STREAM_RETRY_MIN_MS / 2));
    expect(streamAgentJob).toHaveBeenCalledTimes(2);
    await act(async () => vi.advanceTimersByTimeAsync(5_000 + STREAM_RETRY_MIN_MS));
    expect(streamAgentJob).toHaveBeenCalledTimes(3);
    expect(listAllAgentThreadEvents).toHaveBeenCalledTimes(2);

    await act(async () => {
      stream.onOpen?.();
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(listAllAgentThreadEvents).toHaveBeenCalledTimes(3);
    expect(result.current.error).toBeNull();
  });

  it('ends a turn that ends while every request for its stream gets a 429', async () => {
    vi.useFakeTimers();
    drawReconnectsAt(0);
    serve(running);
    vi.mocked(streamAgentJob).mockImplementation(refusedWith(429, 5_000));
    const { result } = renderHook(() => useAgentJob(running.id));
    await act(async () => {});
    expect(result.current.job?.state).toBe('running');

    // The turn stores its last message and ends, and the next request is refused too.
    vi.mocked(getAgentJob).mockResolvedValue(ended as AgentJobApi);
    vi.mocked(listAllAgentThreadEvents).mockResolvedValue([lastWords]);
    await act(async () => vi.advanceTimersByTimeAsync(5_000 + STREAM_RETRY_MIN_MS / 2));
    expect(streamAgentJob).toHaveBeenCalledTimes(2);

    // The row read after that refusal says so, and reads the conversation again.
    expect(result.current.job?.state).not.toBe('running');
    expect(result.current.events.map((item) => item.payload?.text)).toContain('The last words');
    expect(listAllAgentThreadEvents).toHaveBeenCalledTimes(2);
    await act(async () => vi.advanceTimersByTimeAsync(5_000 + STREAM_RETRY_MAX_MS));
    expect(streamAgentJob).toHaveBeenCalledTimes(2);
  });

  it('ends a turn whose pushed end was left to a request that then gets a 429', async () => {
    vi.useFakeTimers();
    drawReconnectsAt(0);
    serve(running);
    setAgentPushLive(true);
    let refuse!: () => void;
    vi.mocked(streamAgentJob)
      .mockImplementationOnce(
        (id, options) =>
          new Promise<void>((resolve) => {
            refuse = () => resolve(refusedWith(429, 5_000)(id, options));
          }),
      )
      .mockImplementation(refusedWith(429, 5_000));
    const { result } = renderHook(() => useAgentJob(running.id));
    await act(async () => {});
    expect(streamAgentJob).toHaveBeenCalledTimes(1);

    // The turn ends, and the change stream says so while that request is out.
    vi.mocked(getAgentJob).mockResolvedValue(ended as AgentJobApi);
    vi.mocked(listAllAgentThreadEvents).mockResolvedValue([lastWords]);
    await act(async () => {
      receiveJobChange({
        id: running.id,
        thread_id: 'live-thread',
        revision: 5,
        state: 'succeeded',
        conversation_state: 'idle',
      });
      await vi.advanceTimersByTimeAsync(PUSH_BATCH_MS);
    });
    // Its row says the turn ended, which is left to the stream being opened.
    expect(getAgentJob).toHaveBeenCalledTimes(2);
    expect(result.current.job?.state).toBe('running');

    await act(async () => {
      refuse();
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(result.current.job?.state).not.toBe('running');
    expect(result.current.events.map((item) => item.payload?.text)).toContain('The last words');
    await act(async () => vi.advanceTimersByTimeAsync(5_000 + STREAM_RETRY_MAX_MS));
    expect(streamAgentJob).toHaveBeenCalledTimes(1);
  });

  it('opens it again after the last event it delivered, not the last read', async () => {
    vi.useFakeTimers();
    drawReconnectsAt(0);
    serve(running);
    const read = { ...event(5, 'message', { text: 'Read' }), job_id: running.id };
    vi.mocked(listAllAgentThreadEvents).mockResolvedValue([read]);
    vi.mocked(streamAgentJob)
      .mockImplementationOnce(async (jobId, options) => {
        for (const id of [6, 7, 8]) options.onEvent(event(id, 'message', { text: `Event ${id}` }));
        // It dropped, and the request that resumes it was refused.
        await refusedWith(429, 5_000)(jobId, options);
      })
      .mockImplementation(stayOpen);
    const { result } = renderHook(() => useAgentJob(running.id));
    await act(async () => {});
    await act(async () => vi.advanceTimersByTimeAsync(5_000 + STREAM_RETRY_MIN_MS / 2));

    expect(streamAgentJob).toHaveBeenCalledTimes(2);
    const resumes = vi.mocked(streamAgentJob).mock.calls.map(([, options]) => options.lastEventId);
    expect(resumes).toEqual([5, 8]);
    expect(result.current.events.map((item) => item.id)).toEqual([5, 6, 7, 8]);
  });
});
