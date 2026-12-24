import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { getErrorMessage } from '@/lib/utils/errors';

import { uploadAttachment } from './attachments';

const file = (name: string) => new File(['x'], name);
const wanted = () => true;

function answer(status: number, body: unknown, headers?: HeadersInit): Response {
  return new Response(JSON.stringify(body), { status, headers });
}

const busy = () =>
  answer(
    503,
    { detail: { error: { type: 'busy', message: 'Other large requests are in progress.' } } },
    { 'Retry-After': '5' },
  );

const sent: string[] = [];
let respond: (path: string) => Promise<Response>;

beforeEach(() => {
  sent.length = 0;
  vi.stubGlobal(
    'fetch',
    vi.fn((_url: string, init: RequestInit) => {
      const { path } = JSON.parse(String(init.body)) as { path: string };
      sent.push(path);
      return respond(path);
    }),
  );
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe('uploadAttachment', () => {
  it('sends two files at a time, in order, and the rest after them', async () => {
    const open: (() => void)[] = [];
    respond = () => new Promise((resolve) => open.push(() => resolve(answer(201, { id: 1 }))));
    const all = ['a', 'b', 'c', 'd'].map((name) => uploadAttachment(file(name), name, wanted));
    await vi.waitFor(() => expect(sent).toEqual(['a', 'b']));
    open.shift()!();
    await vi.waitFor(() => expect(sent).toEqual(['a', 'b', 'c']));
    open.shift()!();
    await vi.waitFor(() => expect(sent).toEqual(['a', 'b', 'c', 'd']));
    open.forEach((finish) => finish());
    await expect(Promise.all(all)).resolves.toHaveLength(4);
  });

  it('gives its turn on after a failure, and skips a file removed while it waited', async () => {
    respond = async (path) =>
      path === 'ok' ? answer(201, { id: 7 }) : answer(400, { detail: 'refused' });
    const failures = ['a', 'b'].map((name) => uploadAttachment(file(name), name, wanted));
    const removed = uploadAttachment(file('gone'), 'gone', () => false);
    const last = uploadAttachment(file('ok'), 'ok', wanted);
    for (const refused of [...failures, removed]) await expect(refused).rejects.toThrow();
    await expect(last).resolves.toEqual({ id: 7 });
    expect(sent).toEqual(['a', 'b', 'ok']);
  });

  it('sends a file again when the service was busy', async () => {
    vi.useFakeTimers();
    let refusals = 0;
    respond = async () => ((refusals += 1) <= 2 ? busy() : answer(201, { id: 3 }));
    const upload = uploadAttachment(file('a'), 'a', wanted);
    await vi.advanceTimersByTimeAsync(4_900);
    expect(sent).toEqual(['a']);
    await vi.advanceTimersByTimeAsync(20_000);
    await expect(upload).resolves.toEqual({ id: 3 });
    expect(sent).toEqual(['a', 'a', 'a']);
  });

  it('says so when the service stays busy, and repeats no other failure', async () => {
    vi.useFakeTimers();
    respond = async () => busy();
    const failure = uploadAttachment(file('a'), 'a', wanted).catch(getErrorMessage);
    await vi.advanceTimersByTimeAsync(60_000);
    await expect(failure).resolves.toBe('the service is busy, attach it again in a moment');
    expect(sent).toHaveLength(4);

    respond = async () => answer(503, { detail: 'down' }, { 'Retry-After': '5' });
    await expect(uploadAttachment(file('b'), 'b', wanted)).rejects.toThrow('down');
    expect(sent).toHaveLength(5);
  });
});
