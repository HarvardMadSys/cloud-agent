import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import * as client from '../client';
import { StreamRefusedError } from '../reconnect';
import { drawReconnectsAt } from '../reconnectTestSupport';
import { listAllAgentThreadEvents, streamAgentJob } from './events';
import { FINISHED, frame, sseResponse } from '../responseTestSupport';

let fetchWithAuth: ReturnType<typeof vi.spyOn>;

beforeEach(() => {
  fetchWithAuth = vi.spyOn(client, 'fetchWithAuth');
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe('streamAgentJob with every wait at its ceiling', () => {
  beforeEach(() => drawReconnectsAt(1));

  it.each(['EOF', 'read error'])(
    'backs off repeatedly short job streams ending in %s',
    async (end) => {
      vi.useFakeTimers();
      try {
        const error = new Error('connection dropped');
        const responses: Response[] = [];
        fetchWithAuth.mockImplementation(async () => {
          let response: Response;
          if (end === 'EOF') {
            response = sseResponse([]);
          } else {
            response = new Response(
              new ReadableStream<Uint8Array>({
                start(controller) {
                  controller.error(error);
                },
              }),
            );
          }
          responses.push(response);
          return response;
        });
        const controller = new AbortController();
        const onError = vi.fn();
        const stream = streamAgentJob('ajob_1', {
          lastEventId: 42,
          signal: controller.signal,
          onEvent: vi.fn(),
          onError,
        });

        await vi.advanceTimersByTimeAsync(0);
        expect(fetchWithAuth).toHaveBeenCalledOnce();
        const delays = [100, 200, 400, 800, 1_600, 3_200, 5_000, 5_000];
        for (const [index, delay] of delays.entries()) {
          await vi.advanceTimersByTimeAsync(delay - 1);
          expect(fetchWithAuth).toHaveBeenCalledTimes(index + 1);
          await vi.advanceTimersByTimeAsync(1);
          expect(fetchWithAuth).toHaveBeenCalledTimes(index + 2);
        }

        expect(vi.getTimerCount()).toBe(1);
        controller.abort();
        await expect(stream).resolves.toBeUndefined();
        expect(vi.getTimerCount()).toBe(0);
        await vi.advanceTimersByTimeAsync(5_000);
        expect(fetchWithAuth).toHaveBeenCalledTimes(delays.length + 1);
        for (const request of fetchWithAuth.mock.calls) {
          expect(request[0]).toBe('/v1/agent/jobs/ajob_1/stream?after=42');
        }
        expect(responses.every((response) => !response.body?.locked)).toBe(true);
        if (end === 'read error') {
          expect(onError).toHaveBeenCalledTimes(delays.length + 1);
          expect(onError).toHaveBeenCalledWith(error);
        } else {
          expect(onError).not.toHaveBeenCalled();
        }
      } finally {
        vi.useRealTimers();
      }
    },
  );

  it('resets job-stream backoff on event progress and keeps the resume cursor', async () => {
    vi.useFakeTimers();
    try {
      fetchWithAuth
        .mockResolvedValueOnce(sseResponse([]))
        .mockResolvedValueOnce(
          sseResponse([': keepalive\n\n', 'id: 11\nevent: message\ndata: {broken\n\n']),
        )
        .mockResolvedValueOnce(sseResponse([frame(11, 'message', {})]))
        .mockResolvedValueOnce(sseResponse([]))
        .mockResolvedValueOnce(sseResponse([FINISHED]));
      const onEvent = vi.fn();
      const onFinished = vi.fn();
      const stream = streamAgentJob('ajob_1', { lastEventId: 10, onEvent, onFinished });

      await vi.advanceTimersByTimeAsync(100);
      expect(fetchWithAuth).toHaveBeenCalledTimes(2);
      await vi.advanceTimersByTimeAsync(199);
      expect(fetchWithAuth).toHaveBeenCalledTimes(2);
      await vi.advanceTimersByTimeAsync(1);
      expect(fetchWithAuth).toHaveBeenCalledTimes(3);
      expect(onEvent.mock.calls.map(([event]) => event.id)).toEqual([11]);
      await vi.advanceTimersByTimeAsync(99);
      expect(fetchWithAuth).toHaveBeenCalledTimes(3);
      await vi.advanceTimersByTimeAsync(1);
      expect(fetchWithAuth).toHaveBeenCalledTimes(4);
      await vi.advanceTimersByTimeAsync(199);
      expect(fetchWithAuth).toHaveBeenCalledTimes(4);
      await vi.advanceTimersByTimeAsync(1);
      await expect(stream).resolves.toBeUndefined();

      expect(fetchWithAuth.mock.calls.map((request: unknown[]) => request[0])).toEqual([
        '/v1/agent/jobs/ajob_1/stream?after=10',
        '/v1/agent/jobs/ajob_1/stream?after=10',
        '/v1/agent/jobs/ajob_1/stream?after=10',
        '/v1/agent/jobs/ajob_1/stream?after=11',
        '/v1/agent/jobs/ajob_1/stream?after=11',
      ]);
      expect(onFinished).toHaveBeenCalledOnce();
      expect(vi.getTimerCount()).toBe(0);
    } finally {
      vi.useRealTimers();
    }
  });
});

describe('streamAgentJob reconnecting', () => {
  it('draws each wait at random below its ceiling, the first after a drop included', async () => {
    vi.useFakeTimers();
    try {
      drawReconnectsAt(0);
      fetchWithAuth.mockImplementation(async () => sseResponse([]));
      const controller = new AbortController();
      const stream = streamAgentJob('ajob_1', { signal: controller.signal, onEvent: vi.fn() });

      await vi.advanceTimersByTimeAsync(0);
      expect(fetchWithAuth).toHaveBeenCalledOnce();
      const delays = [50, 100, 200, 400, 800, 1_600, 2_500, 2_500];
      for (const [index, delay] of delays.entries()) {
        await vi.advanceTimersByTimeAsync(delay - 1);
        expect(fetchWithAuth).toHaveBeenCalledTimes(index + 1);
        await vi.advanceTimersByTimeAsync(1);
        expect(fetchWithAuth).toHaveBeenCalledTimes(index + 2);
      }

      controller.abort();
      await expect(stream).resolves.toBeUndefined();
      expect(vi.getTimerCount()).toBe(0);
    } finally {
      vi.useRealTimers();
    }
  });

  it('reports a 429 with the wait its Retry-After asks for, and leaves the retry to its caller', async () => {
    const detail = { error: { type: 'too_many_streams', message: 'Close a tab or two.' } };
    fetchWithAuth.mockResolvedValue(
      new Response(JSON.stringify({ detail }), {
        status: 429,
        headers: { 'Content-Type': 'application/json', 'Retry-After': '5' },
      }),
    );
    const onError = vi.fn();

    await expect(streamAgentJob('ajob_1', { onEvent: vi.fn(), onError })).resolves.toBeUndefined();

    expect(fetchWithAuth).toHaveBeenCalledOnce();
    expect(onError).toHaveBeenCalledOnce();
    const [refusal] = onError.mock.calls[0];
    expect(refusal).toBeInstanceOf(StreamRefusedError);
    expect(refusal).toMatchObject({
      statusCode: 429,
      retryAfterMs: 5_000,
      code: 'too_many_streams',
      message: 'Close a tab or two.',
    });
  });

  it('reports any other refusal with nothing to wait out, as a proxy page for a 502', async () => {
    fetchWithAuth.mockResolvedValue(
      new Response('<html>Bad Gateway</html>', {
        status: 502,
        statusText: 'Bad Gateway',
        headers: { 'Retry-After': '30' },
      }),
    );
    const onError = vi.fn();

    await streamAgentJob('ajob_1', { onEvent: vi.fn(), onError });

    expect(fetchWithAuth).toHaveBeenCalledOnce();
    const [refusal] = onError.mock.calls[0];
    expect(refusal).toBeInstanceOf(StreamRefusedError);
    expect(refusal).toMatchObject({
      statusCode: 502,
      retryAfterMs: 0,
      code: 'SERVICE_UNAVAILABLE',
    });
  });
});

describe('listAllAgentThreadEvents with its first page read ahead', () => {
  const pageOf = (count: number, from = 1, has_more = false) => ({
    events: Array.from({ length: count }, (_, index) => ({ id: from + index })),
    next_cursor: from + count - 1,
    has_more,
  });
  const answers = (body: unknown) => async () => Response.json(body);
  const paths = () => fetchWithAuth.mock.calls.map(([path]: unknown[]) => String(path));

  it('goes on from it, and shows it as any other page', async () => {
    fetchWithAuth.mockImplementation(answers(pageOf(2, 1001)));
    const onPage = vi.fn();
    const first = Promise.resolve(pageOf(1000, 1, true) as never);
    const events = await listAllAgentThreadEvents('ajob_1', { onPage, first });
    expect(events).toHaveLength(1002);
    expect(onPage).toHaveBeenCalledTimes(2);
    expect(paths()).toEqual([expect.stringContaining('after=1000')]);
  });

  it('goes on from a page of large events, which is shorter', async () => {
    fetchWithAuth.mockImplementation(answers(pageOf(2, 21)));
    const first = Promise.resolve(pageOf(20, 1, true) as never);
    const events = await listAllAgentThreadEvents('ajob_1', { first });
    expect(events).toHaveLength(22);
    expect(paths()).toEqual([expect.stringContaining('after=20')]);
  });

  it('reads the page itself when that failed', async () => {
    fetchWithAuth.mockImplementation(answers(pageOf(3, 6)));
    const first = Promise.reject(new Error('offline'));
    const events = await listAllAgentThreadEvents('ajob_1', { after: 5, first });
    expect(events).toHaveLength(3);
    expect(paths()).toEqual([expect.stringContaining('after=5')]);
  });
});
