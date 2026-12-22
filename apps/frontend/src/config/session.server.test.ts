import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
vi.mock('server-only', () => ({}));
import { readRequestSession } from './session.server';

const PLAIN = 'cloud_agent_local_session';
const SECURE = '__Host-cloud_agent_local_session';
const TOKEN = `cals1.${'a'.repeat(43)}`;

/** A page request's cookies, as Next hands them to the server. */
function jar(cookies: Record<string, string>) {
  const held = new Map(Object.entries(cookies));
  return {
    has: (name: string) => held.has(name),
    get: (name: string) => (held.has(name) ? { value: held.get(name)! } : undefined),
  };
}

const answers = (body: unknown, status = 200) =>
  vi.fn().mockImplementation(async () => new Response(JSON.stringify(body), { status }));

const ALICE = {
  id: 'alice',
  email: 'alice@example.com',
  agent_access: { allowed: true, permissions: ['agent.use'] },
  identity: { label: 'alice@example.com', locale: 'zh-CN' },
  is_local_admin: false,
};

beforeEach(() => vi.stubEnv('AGENT_CONTROL_PLANE_URL', 'http://control.test/'));
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
});

describe('the session of a page request, read by the web server', () => {
  it('sends the control plane the session cookie and nothing else the request carried', async () => {
    const fetch = answers(ALICE);
    vi.stubGlobal('fetch', fetch);
    const cookies = jar({
      agents_locale: 'en',
      [PLAIN]: TOKEN,
      cloud_agent_signup: 'signup-secret',
    });

    await expect(readRequestSession(cookies, '/api')).resolves.toMatchObject({ signedIn: true });

    expect(fetch).toHaveBeenCalledTimes(1);
    expect(fetch).toHaveBeenCalledWith('http://control.test/v1/session/me', {
      headers: { cookie: `${PLAIN}=${TOKEN}` },
      cache: 'no-store',
      redirect: 'error',
      signal: expect.any(AbortSignal),
    });
  });

  it('presents each session cookie under its own name', async () => {
    const fetch = answers(ALICE);
    vi.stubGlobal('fetch', fetch);
    await readRequestSession(jar({ [PLAIN]: 'plain', [SECURE]: TOKEN }), '');
    expect(fetch.mock.calls[0][1].headers).toEqual({
      cookie: `${SECURE}=${TOKEN}; ${PLAIN}=plain`,
    });
  });

  it('copies only the documented identity fields into the page', async () => {
    vi.stubGlobal('fetch', answers({ ...ALICE, session_token: 'never-copy', ip: '192.0.2.1' }));
    const session = await readRequestSession(jar({ [PLAIN]: TOKEN }), '/api');
    expect(session).toEqual({ signedIn: true, user: ALICE });
  });

  it('asks anew for every request, and answers each with its own account', async () => {
    const waiting = new Map<string, (response: Response) => void>();
    vi.stubGlobal(
      'fetch',
      vi.fn(
        (_url: string, init: { headers: { cookie: string } }) =>
          new Promise<Response>((resolve) => waiting.set(init.headers.cookie, resolve)),
      ),
    );
    const read = (token: string) => readRequestSession(jar({ [PLAIN]: token }), '/api');
    const [alice, bob] = [read('alice-token'), read('bob-token')];
    // The later request is answered first.
    const answer = (token: string, id: string) =>
      waiting.get(`${PLAIN}=${token}`)!(new Response(JSON.stringify({ id })));
    answer('bob-token', 'bob');
    answer('alice-token', 'alice');
    await expect(alice).resolves.toMatchObject({ user: { id: 'alice' } });
    await expect(bob).resolves.toMatchObject({ user: { id: 'bob' } });

    const again = read('alice-token');
    expect(fetch).toHaveBeenCalledTimes(3);
    waiting.get(`${PLAIN}=alice-token`)!(new Response('{}', { status: 401 }));
    await expect(again).resolves.toEqual({ signedIn: false });
  });

  it('says signed out for no cookie, without asking, and for a session that has ended', async () => {
    const fetch = answers({ error: 'unauthenticated' }, 401);
    vi.stubGlobal('fetch', fetch);
    await expect(readRequestSession(jar({ agents_locale: 'en' }), '/api')).resolves.toEqual({
      signedIn: false,
    });
    expect(fetch).not.toHaveBeenCalled();
    await expect(readRequestSession(jar({ [PLAIN]: TOKEN }), '/api')).resolves.toEqual({
      signedIn: false,
    });
  });

  it.each([
    ['an outage', () => answers({}, 503)],
    ['a server error', () => answers({}, 500)],
    ['no answer', () => vi.fn().mockRejectedValue(new Error('connection refused'))],
    ['a redirect', () => vi.fn().mockRejectedValue(new TypeError('unexpected redirect'))],
    ['an answer that is not JSON', () => vi.fn(async () => new Response('<html>'))],
    ['an answer that names no account', () => answers({ email: 'nobody@example.com' })],
  ])('leaves it to the browser after %s', async (_case, stub) => {
    vi.stubGlobal('fetch', stub());
    await expect(readRequestSession(jar({ [PLAIN]: TOKEN }), '/api')).resolves.toBeNull();
  });

  it('leaves it to the browser when the control plane is slow, headers or body', async () => {
    vi.useFakeTimers();
    for (const stalled of [
      () => new Promise(() => {}),
      async () => ({ ok: true, status: 200, json: () => new Promise(() => {}) }),
    ]) {
      vi.stubGlobal('fetch', vi.fn(stalled));
      const read = readRequestSession(jar({ [PLAIN]: TOKEN }), '/api');
      await vi.advanceTimersByTimeAsync(401);
      await expect(read).resolves.toBeNull();
    }
  });

  it('never asks without a control-plane address, for an API elsewhere or with a malformed cookie', async () => {
    const fetch = answers(ALICE);
    vi.stubGlobal('fetch', fetch);
    const signedIn = jar({ [PLAIN]: TOKEN });
    await expect(readRequestSession(signedIn, 'https://api.example.org')).resolves.toBeNull();
    for (const value of ['', 'a; other=b', 'a\r\nX-Agent-Account: bob', 'a,b', 'a b']) {
      await expect(readRequestSession(jar({ [PLAIN]: value }), '/api')).resolves.toBeNull();
    }
    vi.stubEnv('AGENT_CONTROL_PLANE_URL', '');
    await expect(readRequestSession(signedIn, '/api')).resolves.toBeNull();
    expect(fetch).not.toHaveBeenCalled();
  });
});
