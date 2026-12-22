// @vitest-environment jsdom

// `client.ts` is the one file the move rewrote rather than copied, so it arrives
// with no inherited coverage. These cases pin the two things the rewrite changed:
// the credential is the cookie and nothing else, and a 401 is terminal.

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { APIError, getErrorMessage } from '@/lib/utils/errors';
import {
  AUTH_EXPIRED_EVENT,
  RATE_LIMIT_RETRIES,
  fetchWithAuth,
  jsonOrThrow,
  resetRateLimitHold,
  safeFetch,
} from './client';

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
    await fetchWithAuth('https://api.example.org', '/v1/agent/jobs');

    expect(fetchMock).toHaveBeenCalledOnce();
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('https://api.example.org/v1/agent/jobs');
    expect(init.credentials).toBe('include');
    expect(new Headers(init.headers ?? {}).get('Authorization')).toBeNull();
  });

  it('keeps credentials on a caller that supplied its own headers', async () => {
    await fetchWithAuth('', '/v1/agent/jobs', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
    });

    const init = fetchMock.mock.calls[0][1];
    expect(init.credentials).toBe('include');
    expect(init.method).toBe('POST');
  });

  it('announces an expired session once and does not retry it', async () => {
    fetchMock.mockResolvedValue(new Response('', { status: 401 }));
    const expired = vi.fn();
    window.addEventListener(AUTH_EXPIRED_EVENT, expired);

    const resp = await fetchWithAuth('', '/v1/agent/jobs');

    expect(resp.status).toBe(401);
    expect(expired).toHaveBeenCalledOnce();
    // The source client refreshed and replayed here. There is no refresh token
    // in this service, so a second attempt would only delay the redirect.
    expect(fetchMock).toHaveBeenCalledOnce();
    window.removeEventListener(AUTH_EXPIRED_EVENT, expired);
  });

  it('says nothing about the session on an ordinary failure', async () => {
    fetchMock.mockResolvedValue(new Response('', { status: 500 }));
    const expired = vi.fn();
    window.addEventListener(AUTH_EXPIRED_EVENT, expired);

    await fetchWithAuth('', '/v1/agent/jobs');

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

    const read = fetchWithAuth('', '/v1/agent/jobs/j1');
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

    const read = fetchWithAuth('', '/v1/agent/environments');
    await vi.advanceTimersByTimeAsync(4_900);
    expect(fetchMock).toHaveBeenCalledOnce();
    await vi.advanceTimersByTimeAsync(2_000);

    expect((await read).status).toBe(200);
  });

  it('holds other reads until the refused one may go again', async () => {
    fetchMock
      .mockResolvedValueOnce(limited({ 'Retry-After': '3' }))
      .mockResolvedValue(new Response('{}', { status: 200 }));

    const first = fetchWithAuth('', '/v1/agent/jobs/j1');
    await vi.advanceTimersByTimeAsync(0);
    const second = fetchWithAuth('', '/v1/agent/jobs/j2');
    await vi.advanceTimersByTimeAsync(2_900);
    expect(fetchMock).toHaveBeenCalledOnce();
    await vi.advanceTimersByTimeAsync(3_000);

    expect((await first).status).toBe(200);
    expect((await second).status).toBe(200);
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });

  it('returns the 429 once the read has been refused too often', async () => {
    fetchMock.mockImplementation(async () => limited());

    const read = fetchWithAuth('', '/v1/agent/jobs/j1');
    await vi.advanceTimersByTimeAsync(60_000);

    const resp = await read;
    expect(resp.status).toBe(429);
    expect(fetchMock).toHaveBeenCalledTimes(RATE_LIMIT_RETRIES + 1);
    await expect(jsonOrThrow(resp)).rejects.toMatchObject({ code: 'RATE_LIMIT_EXCEEDED' });
  });

  it('never repeats a write', async () => {
    fetchMock.mockResolvedValue(limited());

    const resp = await fetchWithAuth('', '/v1/agent/jobs', { method: 'POST', body: '{}' });

    expect(resp.status).toBe(429);
    expect(fetchMock).toHaveBeenCalledOnce();
  });

  it('leaves a stream to its own reconnect schedule', async () => {
    fetchMock.mockResolvedValue(limited());

    const resp = await fetchWithAuth('', '/v1/agent/changes', {
      headers: { Accept: 'text/event-stream' },
    });

    expect(resp.status).toBe(429);
    expect(fetchMock).toHaveBeenCalledOnce();
  });

  it('stops waiting when the caller aborts', async () => {
    fetchMock.mockResolvedValue(limited({ 'Retry-After': '5' }));
    const controller = new AbortController();

    const read = fetchWithAuth('', '/v1/agent/jobs/j1', { signal: controller.signal });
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
    // HTTP/2 carries no reason phrase; "HTTP 413: " read as a sentence cut off.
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
    // What the task search showed for a query over the API's 200 characters.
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

  // The control plane's own refusals, as it sends them. Their wording mentions
  // an expired page or a lost authorization; their type is what callers
  // recover on, and the wording must not swap it for a gateway sign-in code.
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

    // An APIError, so callers can narrow on it.
    expect(error).toBeInstanceOf(APIError);
    expect(error).toMatchObject({ code: 'UNKNOWN_ERROR', statusCode: 401 });
    expect(getErrorMessage(error)).toBe('Sign in again to continue.');
  });

  // The control plane's plain-detail refusals, as api/session.py and deps.py
  // raise them. Their wording mentions expiry or tokens; the sign-in flow they
  // belong to is carried by the status, and the wording is shown as sent.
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
