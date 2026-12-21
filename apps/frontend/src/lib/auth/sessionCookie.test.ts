import { describe, expect, it } from 'vitest';
import { maySendSession, SESSION_COOKIE_NAMES } from './sessionCookie';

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
