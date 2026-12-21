import { afterEach, describe, expect, it, vi } from 'vitest';
vi.mock('server-only', () => ({}));
vi.mock('next/server', () => ({ connection: vi.fn(async () => {}) }));
import { readRuntimeAuthConfig } from './auth.server';
afterEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});
describe('server-rendered sign-in settings', () => {
  it('leaves a web server without a control-plane address to the browser', async () => {
    vi.stubEnv('AGENT_CONTROL_PLANE_URL', '');
    await expect(readRuntimeAuthConfig()).resolves.toBeNull();
  });
  it('reads the settings on every request and copies only its public fields', async () => {
    vi.stubEnv('AGENT_CONTROL_PLANE_URL', 'http://control.test/');
    const fetch = vi
      .fn()
      .mockImplementation(
        async () =>
          new Response(
            JSON.stringify({ mode: 'gateway', signup_enabled: true, secret: 'never-copy' }),
          ),
      );
    vi.stubGlobal('fetch', fetch);
    // Only the public fields are copied, whatever else the answer carries.
    await expect(readRuntimeAuthConfig()).resolves.toEqual({ signup_enabled: true });
    await readRuntimeAuthConfig();
    expect(fetch).toHaveBeenCalledTimes(2);
    expect(fetch.mock.calls[0][0]).toBe('http://control.test/v1/auth/config');
  });
  it('copies the sign-in provider by its name alone, or says there is none', async () => {
    vi.stubEnv('AGENT_CONTROL_PLANE_URL', 'http://control.test');
    const answer = (body: unknown) =>
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify(body))));
    answer({
      signup_enabled: false,
      sign_in_provider: { name: 'Example Inference', client_id: 'never-copy' },
    });
    await expect(readRuntimeAuthConfig()).resolves.toEqual({
      signup_enabled: false,
      sign_in_provider: { name: 'Example Inference' },
    });
    answer({ signup_enabled: true, sign_in_provider: null });
    await expect(readRuntimeAuthConfig()).resolves.toEqual({
      signup_enabled: true,
      sign_in_provider: null,
    });
    // An answer that does not say, or says it oddly, leaves it to the browser's options.
    answer({ signup_enabled: true, sign_in_provider: { name: '' } });
    await expect(readRuntimeAuthConfig()).resolves.toEqual({ signup_enabled: true });
  });
  it('an unavailable control plane shows loading and retry rather than a guess', async () => {
    vi.stubEnv('AGENT_CONTROL_PLANE_URL', 'http://control.test');
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('', { status: 503 })));
    await expect(readRuntimeAuthConfig()).resolves.toBeNull();
  });
  it('bounds a stalled response body as well as response headers', async () => {
    vi.useFakeTimers();
    vi.stubEnv('AGENT_CONTROL_PLANE_URL', 'http://control.test');
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({ ok: true, status: 200, json: () => new Promise(() => {}) }),
    );
    const read = readRuntimeAuthConfig();
    await vi.advanceTimersByTimeAsync(401);
    await expect(read).resolves.toBeNull();
  });
});
