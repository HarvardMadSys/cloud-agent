import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import * as client from '../client';
import { FINISHED, recordFrame, sseResponse } from '../responseTestSupport';
import {
  isJobStreamOpen,
  onJobStreamActivity,
  reportJobStreamClosed,
  reportJobStreamEvent,
  reportJobStreamOpened,
  type JobStreamActivity,
} from './streamActivity';
import { streamTurn } from './trajectory';

const quiet = { after: '0.0', onAttempt: () => {}, onRecord: () => {}, onTurn: () => {} };

function record(jobId = 'ajob_1') {
  const seen: JobStreamActivity[] = [];
  const stop = onJobStreamActivity(jobId, (activity) => seen.push(activity));
  return { seen, stop };
}

describe('job stream activity', () => {
  const unsubscribes: Array<() => void> = [];

  afterEach(() => {
    for (const stop of unsubscribes.splice(0)) stop();
  });

  it('reports the first stream of a job opening and its last one closing, and ignores a close that no open preceded', () => {
    const { seen, stop } = record();
    unsubscribes.push(stop);

    reportJobStreamOpened('ajob_1');
    reportJobStreamOpened('ajob_1');
    reportJobStreamClosed('ajob_1');
    expect(isJobStreamOpen('ajob_1')).toBe(true);
    reportJobStreamClosed('ajob_1');

    expect(isJobStreamOpen('ajob_1')).toBe(false);
    expect(seen).toEqual(['open', 'closed']);

    reportJobStreamClosed('ajob_1');

    expect(seen).toEqual(['open', 'closed']);
    expect(isJobStreamOpen('ajob_1')).toBe(false);
  });

  it('tells each job’s listeners about that job only, until they stop listening', () => {
    const first = record('ajob_1');
    const second = record('ajob_2');
    unsubscribes.push(second.stop);

    reportJobStreamEvent('ajob_1');
    first.stop();
    reportJobStreamEvent('ajob_1');
    reportJobStreamEvent('ajob_2');

    expect(first.seen).toEqual(['event']);
    expect(second.seen).toEqual(['event']);
  });

  it('keeps telling the other listeners when one of them throws', () => {
    unsubscribes.push(
      onJobStreamActivity('ajob_1', () => {
        throw new Error('listener bug');
      }),
    );
    const { seen, stop } = record();
    unsubscribes.push(stop);

    expect(() => reportJobStreamEvent('ajob_1')).not.toThrow();
    expect(seen).toEqual(['event']);
  });
});

describe('streamTurn reporting its activity', () => {
  let fetchWithAuth: ReturnType<typeof vi.spyOn>;
  const unsubscribes: Array<() => void> = [];

  beforeEach(() => {
    fetchWithAuth = vi.spyOn(client, 'fetchWithAuth');
  });

  afterEach(() => {
    for (const stop of unsubscribes.splice(0)) stop();
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it('is open from the accepted connection to its end, with each record in between, even when a listener throws', async () => {
    fetchWithAuth.mockResolvedValue(sseResponse([recordFrame(1), recordFrame(2), FINISHED]));
    unsubscribes.push(
      onJobStreamActivity('ajob_1', () => {
        throw new Error('listener bug');
      }),
    );
    const { seen, stop } = record();
    unsubscribes.push(stop);
    const ids: number[] = [];
    const openDuringEvents: boolean[] = [];

    await streamTurn('ajob_1', {
      ...quiet,
      onRecord: (record) => {
        ids.push(record.seq);
        openDuringEvents.push(isJobStreamOpen('ajob_1'));
      },
    });

    expect(ids).toEqual([1, 2]);
    expect(seen).toEqual(['open', 'event', 'event', 'closed']);
    expect(openDuringEvents).toEqual([true, true]);
    expect(isJobStreamOpen('ajob_1')).toBe(false);
  });

  it('reports neither keepalives nor frames it could not read as events', async () => {
    fetchWithAuth.mockResolvedValue(
      sseResponse([': keepalive\n\n', 'id: 1.1\nevent: record\ndata: {broken\n\n', FINISHED]),
    );
    const { seen, stop } = record();
    unsubscribes.push(stop);

    await streamTurn('ajob_1', quiet);

    expect(seen).toEqual(['open', 'closed']);
  });

  it('never reports a connection the server refused as open', async () => {
    fetchWithAuth.mockResolvedValue(
      new Response(JSON.stringify({ detail: 'busy' }), {
        status: 429,
        headers: { 'Content-Type': 'application/json' },
      }),
    );
    const { seen, stop } = record();
    unsubscribes.push(stop);

    await streamTurn('ajob_1', quiet);

    expect(seen).toEqual([]);
  });

  it('closes and opens again across a mid-stream drop', async () => {
    vi.useFakeTimers();
    fetchWithAuth
      .mockResolvedValueOnce(sseResponse([recordFrame(1)]))
      .mockResolvedValueOnce(sseResponse([recordFrame(2), FINISHED]));
    const { seen, stop } = record();
    unsubscribes.push(stop);

    const stream = streamTurn('ajob_1', quiet);
    // The first wait to reconnect is at most 100 ms.
    await vi.advanceTimersByTimeAsync(100);
    await stream;

    expect(seen).toEqual(['open', 'event', 'closed', 'open', 'event', 'closed']);
  });

  it('reports closed when the stream is aborted mid-read', async () => {
    const controller = new AbortController();
    fetchWithAuth.mockImplementation(
      async () =>
        new Response(
          new ReadableStream<Uint8Array>({
            start(stream) {
              stream.enqueue(new TextEncoder().encode(recordFrame(1)));
              controller.signal.addEventListener('abort', () =>
                stream.error(new DOMException('aborted', 'AbortError')),
              );
            },
          }),
          { status: 200 },
        ),
    );
    const { seen, stop } = record();
    unsubscribes.push(stop);
    let delivered!: () => void;
    const firstEvent = new Promise<void>((resolve) => {
      delivered = resolve;
    });

    const stream = streamTurn('ajob_1', {
      ...quiet,
      signal: controller.signal,
      onRecord: () => delivered(),
    });
    await firstEvent;
    controller.abort();
    await stream;

    expect(seen).toEqual(['open', 'event', 'closed']);
    expect(isJobStreamOpen('ajob_1')).toBe(false);
  });
});
