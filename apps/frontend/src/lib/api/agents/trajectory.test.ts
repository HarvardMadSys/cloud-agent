import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { attemptLog, text } from '@/test/trajectories';
import * as client from '../client';
import { StreamRefusedError } from '../reconnect';
import { drawReconnectsAt } from '../reconnectTestSupport';
import {
  FINISHED,
  jsonResponse,
  recordFrame,
  sseResponse,
  turnFrame,
} from '../responseTestSupport';
import { readAttemptRecords, readTrajectory, streamTurn } from './trajectory';

let fetchWithAuth: ReturnType<typeof vi.spyOn>;

beforeEach(() => {
  fetchWithAuth = vi.spyOn(client, 'fetchWithAuth');
});

afterEach(() => {
  vi.restoreAllMocks();
});

const paths = () => fetchWithAuth.mock.calls.map(([path]: unknown[]) => String(path));
const STREAM = '/v1/agent/jobs/ajob_1/trajectory/stream';

function listener() {
  return {
    onAttempt: vi.fn(),
    onRecord: vi.fn(),
    onTurn: vi.fn(),
    onOpen: vi.fn(),
    onError: vi.fn(),
  };
}

const seqs = ({ onRecord }: ReturnType<typeof listener>) =>
  onRecord.mock.calls.map(([record]) => record.seq);

describe('a conversation read to its end', () => {
  const page = (attempts: unknown[], next: string | null = null) =>
    jsonResponse({ attempts, next });
  const older = attemptLog([text('one'), text('two')], { attempt_id: 1 });
  const newer = attemptLog([text('three')], { attempt_id: 2 });

  it('goes back page by page from the newest attempt, and tells of each page as it comes', async () => {
    fetchWithAuth
      .mockResolvedValueOnce(page([newer], '2.0.4'))
      .mockResolvedValueOnce(page([older]));
    const onRead = vi.fn();
    const { signal } = new AbortController();

    const read = await readTrajectory('job/one', { after: 7, onRead, signal });

    expect(read).toEqual([newer, older]);
    expect(onRead.mock.calls).toEqual([[[newer]], [[older]]]);
    expect(fetchWithAuth.mock.calls).toEqual([
      ['/v1/agent/jobs/job%2Fone/thread/trajectory?after=7', { signal }],
      ['/v1/agent/jobs/job%2Fone/thread/trajectory?after=7&before=2.0.4', { signal }],
    ]);
  });

  it('puts an attempt together that one page could not hold', async () => {
    const [first, second] = older.spans;
    fetchWithAuth
      .mockResolvedValueOnce(page([newer, { ...older, spans: [first] }], '1.1.2'))
      .mockResolvedValueOnce(page([{ ...older, spans: [second] }]));
    const onRead = vi.fn();

    expect(await readTrajectory('ajob_1', { onRead })).toEqual([newer, older]);
    expect(onRead).toHaveBeenLastCalledWith([older]);
  });

  it('goes on from a first page that was read ahead, and reads it itself where that failed', async () => {
    fetchWithAuth.mockResolvedValueOnce(page([older]));
    const first = Promise.resolve({ attempts: [newer], next: '2.0.4' });
    expect(await readTrajectory('ajob_1', { first })).toEqual([newer, older]);
    expect(paths()).toEqual(['/v1/agent/jobs/ajob_1/thread/trajectory?before=2.0.4']);

    fetchWithAuth.mockResolvedValueOnce(page([newer]));
    const failed = Promise.reject(new Error('offline'));
    expect(await readTrajectory('ajob_1', { after: 1, first: failed })).toEqual([newer]);
    expect(paths().at(-1)).toBe('/v1/agent/jobs/ajob_1/thread/trajectory?after=1');
  });

  it('gives up a conversation with more pages than are wanted', async () => {
    fetchWithAuth.mockImplementation(async () => page([newer], '2.0.4'));

    expect(await readTrajectory('ajob_1', { pages: 2 })).toBeNull();
    expect(fetchWithAuth).toHaveBeenCalledTimes(2);
  });

  it('asks for no further page, and tells of none, once its reader has left', async () => {
    const controller = new AbortController();
    const onRead = vi.fn();
    fetchWithAuth.mockImplementation(async () => {
      controller.abort();
      return page([newer], '2.0.4');
    });

    await expect(
      readTrajectory('ajob_1', { signal: controller.signal, onRead }),
    ).rejects.toMatchObject({ name: 'AbortError' });
    expect(fetchWithAuth).toHaveBeenCalledOnce();
    expect(onRead).not.toHaveBeenCalled();
  });

  it('reads the records of the spans that are asked for to their end', async () => {
    const records = [{ seq: 3 }, { seq: 8 }];
    fetchWithAuth
      .mockResolvedValueOnce(jsonResponse({ records: [records[0]], has_more: true, whole: true }))
      .mockResolvedValueOnce(jsonResponse({ records: [records[1]], has_more: false, whole: true }));

    const read = await readAttemptRecords('ajob_1', 4, { spans: [2, 5] });
    expect(read).toEqual({ records, whole: true });
    expect(paths()).toEqual([
      '/v1/agent/jobs/ajob_1/attempts/4/records?span=2&span=5',
      '/v1/agent/jobs/ajob_1/attempts/4/records?span=2&span=5&after=3',
    ]);
  });
});

describe('the stream of a turn', () => {
  it('tells what its frames say until the turn is over', async () => {
    const attempt = { attempt_id: 1, status: 'running' };
    fetchWithAuth.mockResolvedValue(
      sseResponse([
        `event: attempt\ndata: ${JSON.stringify(attempt)}\n\n: keepalive\n\n`,
        recordFrame(1) + turnFrame('running'),
        recordFrame(2) + FINISHED + recordFrame(3),
      ]),
    );
    const told = listener();

    await streamTurn('ajob_1', { after: '0.0', ...told });

    expect(told.onOpen).toHaveBeenCalledOnce();
    expect(told.onAttempt).toHaveBeenCalledExactlyOnceWith(attempt);
    expect(seqs(told)).toEqual([1, 2]);
    expect(told.onTurn.mock.calls.map(([turn]) => turn.state)).toEqual(['running', 'succeeded']);
    expect(told.onError).not.toHaveBeenCalled();
    expect(paths()).toEqual([`${STREAM}?after=0.0`]);
  });

  it('reads a frame that comes in pieces', async () => {
    const whole = recordFrame(1, { text: 'split' }) + FINISHED;
    fetchWithAuth.mockResolvedValue(sseResponse([whole.slice(0, 25), whole.slice(25)]));
    const told = listener();

    await streamTurn('ajob_1', { after: '0.0', ...told });

    expect(told.onRecord.mock.calls[0][0]).toMatchObject({ seq: 1, text: 'split' });
  });

  it('ends quietly for a reader who left before it began', async () => {
    const controller = new AbortController();
    controller.abort();
    const told = listener();

    await streamTurn('ajob_1', { after: '0.0', signal: controller.signal, ...told });

    expect(fetchWithAuth).not.toHaveBeenCalled();
    expect(told.onError).not.toHaveBeenCalled();
  });

  it('goes on after its last record once a connection ends, and sooner again after a record', async () => {
    drawReconnectsAt(1);
    vi.useFakeTimers();
    try {
      fetchWithAuth
        .mockResolvedValueOnce(sseResponse([]))
        .mockResolvedValueOnce(
          sseResponse([': keepalive\n\n', 'id: 1.11\nevent: record\ndata: {broken\n\n']),
        )
        .mockResolvedValueOnce(sseResponse([recordFrame(11)]))
        .mockResolvedValueOnce(sseResponse([]))
        .mockResolvedValueOnce(sseResponse([FINISHED]));
      const told = listener();
      const stream = streamTurn('ajob_1', { after: '1.10', ...told });

      for (const [index, wait] of [100, 200, 100, 200].entries()) {
        await vi.advanceTimersByTimeAsync(wait - 1);
        expect(fetchWithAuth).toHaveBeenCalledTimes(index + 1);
        await vi.advanceTimersByTimeAsync(1);
        expect(fetchWithAuth).toHaveBeenCalledTimes(index + 2);
      }
      await stream;

      expect(paths()).toEqual(
        ['1.10', '1.10', '1.10', '1.11', '1.11'].map((place) => `${STREAM}?after=${place}`),
      );
      expect(seqs(told)).toEqual([11]);
      expect(told.onOpen).toHaveBeenCalledTimes(5);
      expect(vi.getTimerCount()).toBe(0);
    } finally {
      vi.useRealTimers();
    }
  });

  it.each([
    ['at the longest', 1, [100, 200, 400, 800, 1_600, 3_200, 5_000, 5_000]],
    ['at the shortest', 0, [50, 100, 200, 400, 800, 1_600, 2_500, 2_500]],
  ])('waits longer after each connection that brings nothing, %s', async (_name, draw, waits) => {
    drawReconnectsAt(draw);
    vi.useFakeTimers();
    try {
      const dropped = new Error('connection dropped');
      fetchWithAuth.mockImplementation(
        async () =>
          new Response(new ReadableStream({ start: (controller) => controller.error(dropped) })),
      );
      const controller = new AbortController();
      const told = listener();
      const stream = streamTurn('ajob_1', { after: '1.4', signal: controller.signal, ...told });

      await vi.advanceTimersByTimeAsync(0);
      for (const [index, wait] of waits.entries()) {
        await vi.advanceTimersByTimeAsync(wait - 1);
        expect(fetchWithAuth).toHaveBeenCalledTimes(index + 1);
        await vi.advanceTimersByTimeAsync(1);
        expect(fetchWithAuth).toHaveBeenCalledTimes(index + 2);
      }
      expect(told.onError).toHaveBeenCalledTimes(waits.length + 1);
      expect(told.onError).toHaveBeenCalledWith(dropped);

      controller.abort();
      await stream;
      expect(vi.getTimerCount()).toBe(0);
    } finally {
      vi.useRealTimers();
    }
  });

  it('leaves a refusal to its caller, with the wait that a 429 asks for', async () => {
    const detail = { error: { type: 'too_many_streams', message: 'Close a tab or two.' } };
    fetchWithAuth.mockResolvedValueOnce(
      new Response(JSON.stringify({ detail }), {
        status: 429,
        headers: { 'Content-Type': 'application/json', 'Retry-After': '5' },
      }),
    );
    fetchWithAuth.mockResolvedValueOnce(
      new Response('<html>Bad Gateway</html>', { status: 502, headers: { 'Retry-After': '30' } }),
    );
    const told = listener();

    await streamTurn('ajob_1', { after: '0.0', ...told });
    await streamTurn('ajob_1', { after: '0.0', ...told });

    expect(fetchWithAuth).toHaveBeenCalledTimes(2);
    expect(told.onOpen).not.toHaveBeenCalled();
    const [[busy], [gone]] = told.onError.mock.calls;
    expect(busy).toBeInstanceOf(StreamRefusedError);
    expect(busy).toMatchObject({
      statusCode: 429,
      retryAfterMs: 5_000,
      code: 'too_many_streams',
      message: 'Close a tab or two.',
    });
    expect(gone).toBeInstanceOf(StreamRefusedError);
    expect(gone).toMatchObject({ statusCode: 502, retryAfterMs: 0, code: 'SERVICE_UNAVAILABLE' });
  });
});
