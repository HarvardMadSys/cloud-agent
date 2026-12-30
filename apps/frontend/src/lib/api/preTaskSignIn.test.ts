import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { APIError } from '@/lib/utils/errors';
import * as client from './client';
import {
  cancelPreTaskSignIn,
  completePreTaskSignIn,
  sendPreTaskSignInInput,
  streamPreTaskSignIn,
} from './preTaskSignIn';

type Answer = string | number | Error;

const REFUSAL_TYPES: Record<number, string> = {
  410: 'sign_in_replaced',
  503: 'sign_in_being_replaced',
};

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
    const type = REFUSAL_TYPES[answer] ?? 'sign_in_not_found';
    const error = { type, message: 'Gone.' };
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
/** Output of raw bytes, so that a character can be split. */
const bytes = (seq: number, ...values: number[]) => output(seq, String.fromCharCode(...values));
const RESET = 'event: reset\ndata: {"seq":2,"reason":"output_truncated"}\n\n';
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

  it('reads a character split over two chunks, also when the stream drops between them', async () => {
    // Two box-drawing characters of three bytes each, as `btoa` takes them.
    const [first, second, third] = ['\xe2\x95', '\xad\xe2', '\x94\x80'];
    answers = [output(1, first) + output(2, second), output(3, third) + exit(4, 0)];
    const { seen, done } = stream();
    await vi.runAllTimersAsync();
    await done;
    expect(seen.join('')).toBe('╭─');
  });

  it('does not complete a character with what follows dropped output', async () => {
    answers = [bytes(1, 0xc3) + RESET + bytes(3, 0xa9, 0x61) + exit(4, 0)];
    const { seen, done } = stream();
    await vi.runAllTimersAsync();
    await done;
    expect(seen.join('')).toBe('\ufffda');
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

  it('says why when the sign-in gave way to another', async () => {
    answers = [output(1, 'code'), 410];
    const { onExit, done } = stream();
    const failed = expect(done).rejects.toMatchObject({
      wording: 'subscription.guidedReplaced',
    });
    await vi.runAllTimersAsync();
    await failed;
    expect(onExit).not.toHaveBeenCalled();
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

describe('completePreTaskSignIn', () => {
  async function complete() {
    const done = completePreTaskSignIn('codex', 'sgn_1').then(
      (value) => ({ value }),
      (cause: unknown) => ({ cause }),
    );
    await vi.runAllTimersAsync();
    return done;
  }

  it('asks again when the answer is lost or the server is in trouble', async () => {
    answers = [new TypeError('Failed to fetch'), 503, '{"kept":true}'];
    expect(await complete()).toEqual({ value: { kept: true } });
    expect(paths).toHaveLength(3);
  });

  it('gives up on a refusal at once, and on trouble after six requests', async () => {
    answers = [404];
    expect(await complete()).toMatchObject({ cause: { statusCode: 404 } });
    expect(paths).toHaveLength(1);
    answers = Array<Answer>(6).fill(503);
    expect(await complete()).toMatchObject({ cause: { statusCode: 503 } });
    expect(paths).toHaveLength(7);
  });
});

it('says why input and completion are refused when the sign-in gave way to another', async () => {
  const wording = 'subscription.guidedReplaced';
  answers = [410, 410];
  await expect(sendPreTaskSignInInput('codex', 'sgn_1', 'x')).rejects.toMatchObject({ wording });
  await expect(completePreTaskSignIn('codex', 'sgn_1')).rejects.toMatchObject({ wording });
  expect(paths).toHaveLength(2);
});

it('says why input and completion are refused while the sign-in gives way to another', async () => {
  const wording = 'subscription.guidedBeingReplaced';
  answers = Array<Answer>(7).fill(503);
  await expect(sendPreTaskSignInInput('codex', 'sgn_1', 'x')).rejects.toMatchObject({ wording });
  const failed = expect(completePreTaskSignIn('codex', 'sgn_1')).rejects.toMatchObject({ wording });
  await vi.runAllTimersAsync();
  await failed;
  expect(paths).toHaveLength(7);
});

it('sends a cancel that outlives the page', async () => {
  answers = ['{}'];
  await cancelPreTaskSignIn('codex', 'sgn_1');
  expect(client.fetchWithAuth).toHaveBeenCalledWith(
    expect.stringContaining('/codex/sign-in/sgn_1'),
    expect.objectContaining({ method: 'DELETE', keepalive: true }),
  );
});
