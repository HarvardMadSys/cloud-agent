import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { APIError } from '@/lib/utils/errors';
import * as client from './client';
import { streamPreTaskSignIn } from './preTaskSignIn';

type Answer = string | number | Error;

let answers: Answer[];
let paths: string[];

/** One answer per request: an SSE body that then ends, a refusal's status, or a lost connection. */
beforeEach(() => {
  answers = [];
  paths = [];
  vi.useFakeTimers();
  vi.spyOn(client, 'fetchWithAuth').mockImplementation(async (path) => {
    paths.push(path);
    const answer = answers.shift();
    if (answer === undefined) throw new Error('Not asked for');
    if (answer instanceof Error) throw answer;
    if (typeof answer === 'string') return new Response(answer);
    const error = { type: 'sign_in_not_found', message: 'Gone.' };
    return new Response(JSON.stringify({ detail: { error } }), { status: answer });
  });
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.useRealTimers();
});

const ATTACHED = 'event: attached\ndata: {"seq":9}\n\n';
const output = (seq: number, text: string) =>
  `id: ${seq}\nevent: output\ndata: ${JSON.stringify({ seq, data: btoa(text) })}\n\n`;
const exit = (seq: number, code: number) =>
  `id: ${seq}\nevent: exit\ndata: ${JSON.stringify({ seq, exit_code: code })}\n\n`;

function stream(signal?: AbortSignal) {
  const seen: string[] = [];
  const onExit = vi.fn();
  const done = streamPreTaskSignIn('codex', 'sgn_1', {
    signal,
    onOutput: (text) => seen.push(text),
    onExit,
  });
  return { seen, onExit, done };
}

describe('streamPreTaskSignIn', () => {
  it('goes on from the last event when the stream ends, drops or is refused for now', async () => {
    answers = [
      ATTACHED + output(1, 'open ') + output(2, 'the link'),
      new TypeError('Failed to fetch'),
      503,
      ATTACHED + output(2, 'the link') + output(3, ' done') + exit(4, 0),
    ];
    const { seen, onExit, done } = stream();
    await vi.runAllTimersAsync();
    await done;
    expect(seen).toEqual(['open ', 'the link', ' done']);
    expect(onExit).toHaveBeenCalledExactlyOnceWith(0);
    expect(paths.map((path) => path.split('after=')[1])).toEqual(['0', '2', '2', '2']);
  });

  it('fails when the session is gone', async () => {
    answers = [output(1, 'code'), 404];
    const { onExit, done } = stream();
    const failed = expect(done).rejects.toBeInstanceOf(APIError);
    await vi.runAllTimersAsync();
    await failed;
    expect(onExit).not.toHaveBeenCalled();
    expect(paths).toHaveLength(2);
  });

  it('asks no more once its caller has left', async () => {
    const caller = new AbortController();
    answers = [output(1, 'code')];
    const { done } = stream(caller.signal);
    await vi.advanceTimersByTimeAsync(0);
    caller.abort();
    await done;
    await vi.runAllTimersAsync();
    expect(paths).toHaveLength(1);
  });
});
