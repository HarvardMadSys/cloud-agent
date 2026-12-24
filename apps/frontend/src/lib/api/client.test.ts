// @vitest-environment jsdom

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { APIError, getErrorMessage } from '@/lib/utils/errors';
import { downloadAgentWorkspace } from './agents/workspace';
import {
  ADMIN_REQUEST_EVENT,
  AUTH_EXPIRED_EVENT,
  RATE_LIMIT_RETRIES,
  fetchWithAuth,
  jsonOrThrow,
  resetRateLimitHold,
  safeFetch,
  type AdminRequest,
} from './client';

vi.mock('@/config/env', () => ({ agentApiBase: 'https://api.example.org' }));

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

describe('fetchWithAuth', () => {
  let fetchMock: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    fetchMock = vi.fn().mockResolvedValue(new Response('{}', { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);
  });

  it('sends the session cookie and no bearer token', async () => {
    await fetchWithAuth('/v1/agent/jobs');

    expect(fetchMock).toHaveBeenCalledOnce();
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('https://api.example.org/v1/agent/jobs');
    expect(init.credentials).toBe('include');
    expect(new Headers(init.headers ?? {}).get('Authorization')).toBeNull();
  });

  // `adminKept.ts` makes the admin pages' kept answers outdated on this word alone.
  it('tells of each request of the admin console, and whether it changes anything', async () => {
    const told: AdminRequest[] = [];
    const listen = (event: Event) => told.push((event as CustomEvent<AdminRequest>).detail);
    window.addEventListener(ADMIN_REQUEST_EVENT, listen);
    try {
      const reads = [
        fetchWithAuth('/admin/agent/overview'),
        fetchWithAuth('/admin/agent/database/query', { method: 'POST' }),
        fetchWithAuth('/admin/agent/database-backup', { method: 'POST' }),
      ];
      const changes = [
        fetchWithAuth('/v1/admin/accounts/one', { method: 'PATCH' }),
        fetchWithAuth('/admin/agent/runner-hosts/one', { method: 'DELETE' }),
      ];
      const others = [fetchWithAuth('/v1/agent/jobs', { method: 'POST' })];
      await Promise.all([...reads, ...changes, ...others]);
      expect(told.map((request) => request.changes)).toEqual([false, false, false, true, true]);
      expect((await told[0].answer).status).toBe(200);
    } finally {
      window.removeEventListener(ADMIN_REQUEST_EVENT, listen);
    }
  });

  it('keeps credentials on a caller that supplied its own headers', async () => {
    await fetchWithAuth('/v1/agent/jobs', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
    });

    const init = fetchMock.mock.calls[0][1];
    expect(init.credentials).toBe('include');
    expect(init.method).toBe('POST');
  });

  // Under the default, a page opened with Back is given stored answers without asking the server.
  it('has the browser ask the server on every read, streams included', async () => {
    await fetchWithAuth('/v1/agent/jobs');
    await fetchWithAuth('/v1/agent/changes', { headers: { Accept: 'text/event-stream' } });
    await fetchWithAuth('/v1/agent/insights', { cache: 'no-store' });
    await fetchWithAuth('/v1/agent/jobs', { method: 'POST' });

    const modes = fetchMock.mock.calls.map(([, init]) => init.cache);
    expect(modes).toEqual(['no-cache', 'no-cache', 'no-store', undefined]);
  });

  it('announces an expired session once and does not retry it', async () => {
    fetchMock.mockResolvedValue(new Response('', { status: 401 }));
    const expired = vi.fn();
    window.addEventListener(AUTH_EXPIRED_EVENT, expired);

    const resp = await fetchWithAuth('/v1/agent/jobs');

    expect(resp.status).toBe(401);
    expect(expired).toHaveBeenCalledOnce();
    expect(fetchMock).toHaveBeenCalledOnce();
    window.removeEventListener(AUTH_EXPIRED_EVENT, expired);
  });

  it('says nothing about the session on an ordinary failure', async () => {
    fetchMock.mockResolvedValue(new Response('', { status: 500 }));
    const expired = vi.fn();
    window.addEventListener(AUTH_EXPIRED_EVENT, expired);

    await fetchWithAuth('/v1/agent/jobs');

    expect(expired).not.toHaveBeenCalled();
    window.removeEventListener(AUTH_EXPIRED_EVENT, expired);
  });
});

describe('fetchWithAuth on a 429', () => {
  let fetchMock: ReturnType<typeof vi.fn>;
  const limited = (headers: Record<string, string> = {}) =>
    new Response('<html>Too Many Requests</html>', { status: 429, headers });

  beforeEach(() => {
    vi.useFakeTimers();
    resetRateLimitHold();
    fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('sends a read again after a wait and returns its answer', async () => {
    fetchMock
      .mockResolvedValueOnce(limited())
      .mockResolvedValue(new Response('{"ok":true}', { status: 200 }));

    const read = fetchWithAuth('/v1/agent/jobs/j1');
    await vi.advanceTimersByTimeAsync(400);
    // Not at once: the limit has not cleared yet.
    expect(fetchMock).toHaveBeenCalledOnce();
    await vi.advanceTimersByTimeAsync(2_000);

    expect((await read).status).toBe(200);
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it('waits at least as long as Retry-After asks', async () => {
    fetchMock
      .mockResolvedValueOnce(limited({ 'Retry-After': '5' }))
      .mockResolvedValue(new Response('{}', { status: 200 }));

    const read = fetchWithAuth('/v1/agent/environments');
    await vi.advanceTimersByTimeAsync(4_900);
    expect(fetchMock).toHaveBeenCalledOnce();
    await vi.advanceTimersByTimeAsync(2_000);

    expect((await read).status).toBe(200);
  });

  it('holds other reads until the refused one may go again', async () => {
    fetchMock
      .mockResolvedValueOnce(limited({ 'Retry-After': '3' }))
      .mockResolvedValue(new Response('{}', { status: 200 }));

    const first = fetchWithAuth('/v1/agent/jobs/j1');
    await vi.advanceTimersByTimeAsync(0);
    const second = fetchWithAuth('/v1/agent/jobs/j2');
    await vi.advanceTimersByTimeAsync(2_900);
    expect(fetchMock).toHaveBeenCalledOnce();
    await vi.advanceTimersByTimeAsync(3_000);

    expect((await first).status).toBe(200);
    expect((await second).status).toBe(200);
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });

  it('returns the 429 once the read has been refused too often', async () => {
    fetchMock.mockImplementation(async () => limited());

    const read = fetchWithAuth('/v1/agent/jobs/j1');
    await vi.advanceTimersByTimeAsync(60_000);

    const resp = await read;
    expect(resp.status).toBe(429);
    expect(fetchMock).toHaveBeenCalledTimes(RATE_LIMIT_RETRIES + 1);
    await expect(jsonOrThrow(resp)).rejects.toMatchObject({ code: 'RATE_LIMIT_EXCEEDED' });
  });

  // How the API refuses a workspace download, for either reason below.
  const refused = (type: string, message: string, headers: Record<string, string> = {}) =>
    new Response(JSON.stringify({ detail: { error: { type, message } } }), {
      status: 429,
      headers: { 'Content-Type': 'application/json', ...headers },
    });

  it('shows at once that an account has too many downloads open, and holds no read', async () => {
    const message = 'This account already has 2 workspace downloads open.';
    fetchMock.mockImplementation(async (url: string) =>
      url.endsWith('/workspace/archive')
        ? refused('too_many_downloads', message, { 'Retry-After': '5' })
        : new Response('{}', { status: 200 }),
    );

    const shown = expect(downloadAgentWorkspace('j1')).rejects.toMatchObject({
      code: 'too_many_downloads',
      message,
    });
    await vi.advanceTimersByTimeAsync(0);
    const other = fetchWithAuth('/v1/agent/jobs/j2');
    await vi.advanceTimersByTimeAsync(0);
    expect(fetchMock).toHaveBeenCalledTimes(2);

    await shown;
    expect((await other).status).toBe(200);
    await vi.advanceTimersByTimeAsync(60_000);
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it('waits out a host that is too busy to start a download', async () => {
    fetchMock
      .mockResolvedValueOnce(refused('workspace_unavailable', 'too many workspace commands'))
      .mockResolvedValue(new Response('archive', { status: 200 }));

    const download = downloadAgentWorkspace('j1');
    await vi.advanceTimersByTimeAsync(400);
    expect(fetchMock).toHaveBeenCalledOnce();
    await vi.advanceTimersByTimeAsync(2_000);

    expect((await download).blob.size).toBe('archive'.length);
  });

  it('never repeats a write', async () => {
    fetchMock.mockResolvedValue(limited());

    const resp = await fetchWithAuth('/v1/agent/jobs', { method: 'POST', body: '{}' });

    expect(resp.status).toBe(429);
    expect(fetchMock).toHaveBeenCalledOnce();
  });

  it('leaves a stream to its own reconnect schedule', async () => {
    fetchMock.mockResolvedValue(limited());

    const resp = await fetchWithAuth('/v1/agent/changes', {
      headers: { Accept: 'text/event-stream' },
    });

    expect(resp.status).toBe(429);
    expect(fetchMock).toHaveBeenCalledOnce();
  });

  it('stops waiting when the caller aborts', async () => {
    fetchMock.mockResolvedValue(limited({ 'Retry-After': '5' }));
    const controller = new AbortController();

    const read = fetchWithAuth('/v1/agent/jobs/j1', { signal: controller.signal });
    const settled = expect(read).rejects.toMatchObject({ name: 'AbortError' });
    await vi.advanceTimersByTimeAsync(100);
    controller.abort();

    await settled;
    expect(fetchMock).toHaveBeenCalledOnce();
  });
});

describe('safeFetch', () => {
  it('turns a connectivity failure into NETWORK_ERROR', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')));

    await expect(safeFetch('/x')).rejects.toMatchObject({ code: 'NETWORK_ERROR' });
  });

  it('lets a deliberate abort through unchanged', async () => {
    const abort = new Error('aborted');
    abort.name = 'AbortError';
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(abort));

    await expect(safeFetch('/x')).rejects.toBe(abort);
  });
});

describe('jsonOrThrow', () => {
  it('returns the body of a successful response', async () => {
    await expect(jsonOrThrow(jsonResponse(200, { id: 'ajob_1' }))).resolves.toEqual({
      id: 'ajob_1',
    });
  });

  it('classifies a non-JSON error page by status', async () => {
    const resp = new Response('<html>bad gateway</html>', { status: 502 });

    await expect(jsonOrThrow(resp)).rejects.toMatchObject({
      code: 'SERVICE_UNAVAILABLE',
      statusCode: 502,
    });
  });

  it('writes a status line that ends at the status when there is no reason phrase', async () => {
    const bare = new Response('<html>too large</html>', { status: 413 });
    await expect(jsonOrThrow(bare)).rejects.toMatchObject({ message: 'HTTP 413' });
    const phrased = new Response('<html>too large</html>', {
      status: 413,
      statusText: 'Payload Too Large',
    });
    await expect(jsonOrThrow(phrased)).rejects.toMatchObject({
      message: 'HTTP 413: Payload Too Large',
    });
  });

  it('says what a rejected request got wrong instead of printing the validation list', async () => {
    const resp = jsonResponse(422, {
      detail: [
        {
          type: 'string_too_long',
          loc: ['query', 'q'],
          msg: 'String should have at most 200 characters',
          input: 'secret-looking text the user typed',
          ctx: { max_length: 200 },
        },
      ],
    });

    const error = await jsonOrThrow(resp).catch((cause: unknown) => cause);
    expect(error).toMatchObject({
      message: 'q: String should have at most 200 characters',
      statusCode: 422,
    });
    expect(getErrorMessage(error)).not.toContain('secret-looking');
    expect(getErrorMessage(error)).not.toContain('{');
  });

  it.each([
    [
      'names each field once, counting from one inside a list',
      [
        { loc: ['body', 'name'], msg: 'Value error, Server names are 2-32 characters' },
        { loc: ['body', 'variables', 0], msg: 'Invalid variable name' },
        { loc: ['body', 'variables', 0], msg: 'Invalid variable name' },
        { loc: ['body', 'task_prompt'], msg: 'String should have at most 100000 characters' },
      ],
      'name: Server names are 2-32 characters; variables 1: Invalid variable name; ' +
        'task prompt: String should have at most 100000 characters',
    ],
    [
      'counts the fields past the third rather than listing them all',
      ['a', 'b', 'c', 'd', 'e'].map((field) => ({ loc: ['body', field], msg: 'Field required' })),
      'a: Field required; b: Field required; c: Field required (and 2 more)',
    ],
    [
      'leaves a whole-body refusal unnamed',
      [{ loc: ['body'], msg: 'Field required' }],
      'Field required',
    ],
  ])('%s', async (_name, detail, message) => {
    await expect(jsonOrThrow(jsonResponse(422, { detail }))).rejects.toMatchObject({ message });
  });

  it('still shows a list it does not recognize as it was sent', async () => {
    const resp = jsonResponse(400, { detail: ['first', 'second'] });

    await expect(jsonOrThrow(resp)).rejects.toMatchObject({ message: '["first","second"]' });
  });

  // The wording mentions an expired page or a lost authorization, but the type is what callers
  // recover on.
  it.each([
    [409, 'request_cursor_expired', 'That page expired. Load the first page again.'],
    [401, 'permission_error', 'This MCP session is no longer authorized.'],
  ])('keeps the type of a %i %s refusal and shows its message', async (status, type, message) => {
    const error = await jsonOrThrow(
      jsonResponse(status, { detail: { error: { type, message } } }),
    ).catch((caught: unknown) => caught);

    expect(error).toMatchObject({ code: type, message, statusCode: status });
    expect(getErrorMessage(error)).toBe(message);
  });

  it('does not report an untyped 401 as a wrong password', async () => {
    const error = await jsonOrThrow(
      jsonResponse(401, { error: { message: 'Sign in again to continue.' } }),
    ).catch((caught: unknown) => caught);

    expect(error).toBeInstanceOf(APIError);
    expect(error).toMatchObject({ code: 'UNKNOWN_ERROR', statusCode: 401 });
    expect(getErrorMessage(error)).toBe('Sign in again to continue.');
  });

  // Plain-detail refusals, as api/session.py and deps.py raise them.
  it.each([
    [400, 'This sign-in has expired. Please start again.'],
    [401, 'Invalid identity token.'],
  ])('shows a %i plain detail verbatim instead of a gateway code', async (status, detail) => {
    const error = await jsonOrThrow(jsonResponse(status, { detail })).catch(
      (caught: unknown) => caught,
    );

    expect(error).toMatchObject({ code: 'UNKNOWN_ERROR', message: detail, statusCode: status });
    expect(getErrorMessage(error)).toBe(detail);
  });
});
