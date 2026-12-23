import { afterEach, describe, expect, it, vi } from 'vitest';
import { ACCOUNT_SWITCHED_EVENT, pinAccount } from './client';
import { endSession, getSessionUser } from './session';

afterEach(() => vi.unstubAllGlobals());

describe('session failure classification', () => {
  it('treats only a 401 as signed out', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(null, { status: 401 })));
    expect(await getSessionUser()).toBeNull();
  });

  it.each([403, 500])('propagates HTTP %i instead of inventing a sign-out', async (status) => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('Unavailable', { status })));
    await expect(getSessionUser()).rejects.toMatchObject({ statusCode: status });
  });

  it.each(['Agent sign-in is not configured correctly. Contact the service administrator.'])(
    'preserves a typed configuration failure regardless of its message: %s',
    async (message) => {
      vi.stubGlobal(
        'fetch',
        vi.fn().mockResolvedValue(
          new Response(
            JSON.stringify({
              detail: {
                error: { type: 'agent_configuration_error', message },
              },
            }),
            { status: 503 },
          ),
        ),
      );
      await expect(getSessionUser()).rejects.toMatchObject({
        code: 'agent_configuration_error',
        statusCode: 503,
      });
    },
  );

  it.each(['<html>Wrong service</html>', 'null', '{"id":""}'])(
    'rejects an invalid successful response: %s',
    async (body) => {
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(body)));
      await expect(getSessionUser()).rejects.toMatchObject({ code: 'invalid_session_response' });
    },
  );
});

describe('ending the session', () => {
  it('resolves once the server has dropped the cookie', async () => {
    const fetch = vi.fn().mockResolvedValue(new Response('{"ok":true}', { status: 200 }));
    vi.stubGlobal('fetch', fetch);
    await expect(endSession()).resolves.toBeUndefined();
    expect(fetch).toHaveBeenCalledWith(expect.stringMatching(/\/v1\/session\/logout$/), {
      method: 'POST',
      credentials: 'include',
    });
  });

  it('names the account this tab shows, so that a stale tab ends no other session', async () => {
    const fetch = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ detail: { error: { type: 'account_switched' } } }), {
        status: 409,
      }),
    );
    const events = new EventTarget();
    const switched = vi.fn();
    events.addEventListener(ACCOUNT_SWITCHED_EVENT, switched);
    vi.stubGlobal('fetch', fetch);
    vi.stubGlobal('window', events);
    pinAccount('shown');
    try {
      await expect(endSession()).rejects.toMatchObject({ statusCode: 409 });
    } finally {
      pinAccount(null);
    }
    expect(new Headers(fetch.mock.calls[0][1].headers).get('X-Agent-Account')).toBe('shown');
    expect(switched).toHaveBeenCalledOnce();
  });

  it.each([502])('reports HTTP %i, which left the cookie in place', async (status) => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(new Response('<html>Bad gateway</html>', { status })),
    );
    await expect(endSession()).rejects.toMatchObject({ statusCode: status });
  });

  it('reports a request that never reached the server', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')));
    await expect(endSession()).rejects.toMatchObject({ code: 'NETWORK_ERROR' });
  });
});
