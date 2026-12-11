// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { AUTH_EXPIRED_EVENT } from './client';
import {
  getAuthConfig,
  loginAccount,
  resetPassword,
  updateAccount,
  verifyAccountEmail,
  type AccountEntry,
} from './accounts';
afterEach(() => vi.unstubAllGlobals());
describe('local account HTTP contract', () => {
  it('uses HttpOnly cookies and JSON, without storing bearer credentials', async () => {
    const fetch = vi
      .fn()
      .mockResolvedValue(
        new Response(
          JSON.stringify({ id: 'u', agent_access: { allowed: false, permissions: [] } }),
        ),
      );
    vi.stubGlobal('fetch', fetch);
    await loginAccount('user@example.test', 'Password123');
    const [url, init] = fetch.mock.calls[0];
    expect(url).toContain('/v1/auth/login');
    expect(init.credentials).toBe('include');
    expect(init.headers).toEqual({ 'Content-Type': 'application/json' });
    expect(JSON.parse(init.body)).toEqual({
      identifier: 'user@example.test',
      password: 'Password123',
    });
  });
  it('bad login credentials do not sign out a different existing session', async () => {
    const expired = vi.fn();
    window.addEventListener(AUTH_EXPIRED_EVENT, expired);
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        new Response(
          JSON.stringify({
            detail: { error: { type: 'invalid_credentials', message: 'Invalid credentials.' } },
          }),
          { status: 401 },
        ),
      ),
    );
    await expect(loginAccount('user@example.test', 'wrong')).rejects.toMatchObject({
      code: 'invalid_credentials',
    });
    expect(expired).not.toHaveBeenCalled();
    window.removeEventListener(AUTH_EXPIRED_EVENT, expired);
  });
  it('reports an unavailable sign-in settings service instead of guessing', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('', { status: 503 })));
    await expect(getAuthConfig()).rejects.toMatchObject({ statusCode: 503 });
  });
  it('refuses a control plane without the sign-in settings route rather than guessing', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('', { status: 404 })));
    await expect(getAuthConfig()).rejects.toMatchObject({ statusCode: 404 });
  });
  it('keeps reset tokens in a JSON body, never the request URL', async () => {
    const fetch = vi.fn().mockResolvedValue(new Response('{"ok":true}'));
    vi.stubGlobal('fetch', fetch);
    await resetPassword('mail-token', 'Newpass123');
    expect(fetch.mock.calls[0][0]).not.toContain('mail-token');
    expect(JSON.parse(fetch.mock.calls[0][1].body)).toEqual({
      token: 'mail-token',
      password: 'Newpass123',
    });
  });
  it('sends a verification link the password only when one is given, and with credentials', async () => {
    const fetch = vi.fn().mockImplementation(async () => new Response('{"ok":true}'));
    vi.stubGlobal('fetch', fetch);
    await verifyAccountEmail('mail-token');
    await verifyAccountEmail('mail-token', 'Goodpass123');
    expect(fetch.mock.calls[0][0]).toContain('/v1/auth/verify-email');
    expect(fetch.mock.calls[0][0]).not.toContain('mail-token');
    expect(fetch.mock.calls[0][1].credentials).toBe('include');
    expect(JSON.parse(fetch.mock.calls[0][1].body)).toEqual({ token: 'mail-token' });
    expect(JSON.parse(fetch.mock.calls[1][1].body)).toEqual({
      token: 'mail-token',
      password: 'Goodpass123',
    });
  });
  it('sends the exact reviewed version with admin actions and preserves conflicts', async () => {
    const fetch = vi
      .fn()
      .mockResolvedValue(
        new Response(
          JSON.stringify({ detail: { error: { type: 'version_conflict', message: 'Changed' } } }),
          { status: 409 },
        ),
      );
    vi.stubGlobal('fetch', fetch);
    const account = { id: 'u', waitlist: { version: 7 } } as AccountEntry;
    await expect(updateAccount(account, 'approve', '')).rejects.toMatchObject({
      code: 'version_conflict',
    });
    expect(JSON.parse(fetch.mock.calls[0][1].body)).toEqual({
      action: 'approve',
      reason: '',
      expected_version: 7,
    });
  });
});
