import { beforeEach, describe, expect, it, vi } from 'vitest';
import { APIError } from '@/lib/utils/errors';
import { fetchWithAuth } from './client';
import { createModelConnection, updateModelConnection } from './modelConnectionEdits';
import { refusedModels, VERIFICATION_FAILED } from './modelConnections';
import { jsonResponse, sseResponse } from './responseTestSupport';

vi.mock('./client', async (original) => ({
  ...(await original<typeof import('./client')>()),
  fetchWithAuth: vi.fn(),
}));

const INPUT = {
  name: 'Provider',
  base_url: 'https://provider.example/v1',
  api_key: 'private-key',
  models: ['a', 'b'],
};
const saved = { id: 'mconn_1', models: ['a', 'b'] };

function event(name: string, data: unknown): string {
  return `event: ${name}\ndata: ${JSON.stringify(data)}\n\n`;
}

function progress(a: string, b: string): string {
  return event('progress', {
    models: [
      { model: 'a', state: a },
      { model: 'b', state: b },
    ],
  });
}

function answers(response: Response) {
  vi.mocked(fetchWithAuth).mockResolvedValue(response);
}

beforeEach(() => vi.mocked(fetchWithAuth).mockReset());

describe('a save that is told how far it is', () => {
  it('tells each model’s state as it comes, and resolves with the answer', async () => {
    const second = progress('checking', 'waiting');
    // Cut inside a frame, as a network may.
    answers(
      sseResponse([
        progress('waiting', 'waiting') + second.slice(0, 20),
        second.slice(20),
        ': keepalive\n\n',
        progress('checked', 'checking'),
        event('answer', { status: 201, body: saved }),
      ]),
    );
    const onChecks = vi.fn();
    await expect(createModelConnection(INPUT, onChecks)).resolves.toEqual(saved);

    expect(onChecks.mock.calls.map(([checks]) => checks)).toEqual([
      { a: 'waiting', b: 'waiting' },
      { a: 'checking', b: 'waiting' },
      { a: 'checked', b: 'checking' },
    ]);
    const [path, init] = vi.mocked(fetchWithAuth).mock.calls[0];
    expect([path, init?.method]).toEqual(['/v1/agent/model-connections', 'POST']);
    const headers = new Headers(init?.headers);
    expect(headers.get('Accept')).toBe('text/event-stream');
    expect(headers.get('Content-Type')).toBe('application/json');
    expect(JSON.parse(String(init?.body))).toEqual(INPUT);
  });

  it('fails with a streamed refusal as with a plain one', async () => {
    const models = [{ model: 'a', runtimes: [] }];
    const body = { detail: { error: { type: VERIFICATION_FAILED, message: 'No.', models } } };
    const failure = async (response: Response) => {
      answers(response);
      return updateModelConnection('mconn_1', { api_key: 'k' }, vi.fn()).catch((cause) => cause);
    };
    const streamed = await failure(
      sseResponse([progress('checked', 'checked'), event('answer', { status: 422, body })]),
    );
    const plain = await failure(jsonResponse(body, 422));

    for (const cause of [streamed, plain]) {
      expect(cause).toBeInstanceOf(APIError);
      expect([cause.code, cause.message, cause.statusCode]).toEqual([
        VERIFICATION_FAILED,
        'No.',
        422,
      ]);
      expect(refusedModels(cause)).toEqual(models);
    }
  });

  it('is a lost connection when the stream ends before its answer', async () => {
    answers(sseResponse([progress('checking', 'waiting')]));
    await expect(createModelConnection(INPUT, vi.fn())).rejects.toMatchObject({
      code: 'NETWORK_ERROR',
    });
  });

  it('skips a state it does not know', async () => {
    answers(
      sseResponse([progress('checking', 'puzzled'), event('answer', { status: 201, body: saved })]),
    );
    const onChecks = vi.fn();
    await createModelConnection(INPUT, onChecks);
    expect(onChecks).toHaveBeenCalledExactlyOnceWith({ a: 'checking' });
  });

  it('asks for no stream when nobody listens', async () => {
    answers(jsonResponse(saved));
    await updateModelConnection('mconn_1', { enabled: false });
    const [, init] = vi.mocked(fetchWithAuth).mock.calls[0];
    expect(new Headers(init?.headers).get('Accept')).toBeNull();
  });
});
