import { describe, expect, it } from 'vitest';
import { maySendSession, sessionCookieHeader, SESSION_COOKIE_NAMES } from './sessionCookie';

function jar(...names: string[]) {
  const held = new Set(names);
  return { has: (name: string) => held.has(name) };
}

describe('maySendSession', () => {
  it.each(['', '/api'])(
    'knows a same-origin request with no session cookie holds none (%j)',
    (base) => {
      expect(maySendSession(jar(), base)).toBe(false);
      expect(maySendSession(jar('theme', 'cloud_agent_signup'), base)).toBe(false);
    },
  );

  it.each(SESSION_COOKIE_NAMES)('takes the cookie %s as a session that may stand', (name) => {
    expect(maySendSession(jar(name), '/api')).toBe(true);
    expect(maySendSession(jar(name), '')).toBe(true);
  });

  it.each(['https://api.example.org', '//api.example.org'])(
    'cannot tell for an API on another origin (%s), whose cookie the page never sees',
    (base) => {
      expect(maySendSession(jar(), base)).toBe(true);
    },
  );
});

describe('sessionCookieHeader', () => {
  const values = (cookies: Record<string, string>) => ({
    has: (name: string) => name in cookies,
    get: (name: string) => (name in cookies ? { value: cookies[name] } : undefined),
  });

  it('presents the session cookies alone', () => {
    const cookies = values({ theme: 'dark', [SESSION_COOKIE_NAMES[1]]: 'cals1.a-b_c' });
    expect(sessionCookieHeader(cookies, '/api')).toBe(`${SESSION_COOKIE_NAMES[1]}=cals1.a-b_c`);
    expect(sessionCookieHeader(values({ theme: 'dark' }), '/api')).toBeNull();
  });

  it('presents nothing for a value no cookie can hold', () => {
    for (const value of ['', 'a;b=c', 'a\nb', 'a b', 'é']) {
      expect
        .soft(
          sessionCookieHeader(values({ [SESSION_COOKIE_NAMES[0]]: value }), '/api'),
          JSON.stringify(value),
        )
        .toBeNull();
    }
  });

  it('presents nothing where the browser API is on another origin', () => {
    const cookies = values({ [SESSION_COOKIE_NAMES[0]]: 'cals1.a' });
    expect(sessionCookieHeader(cookies, 'https://api.example.org')).toBeNull();
    expect(sessionCookieHeader(cookies, '//api.example.org')).toBeNull();
  });
});
