import { beforeEach, describe, expect, it, vi } from 'vitest';
import { expectRequestsMatchContract } from './__tests__/contract';
import {
  bindPhone,
  changePassword,
  deleteOwnAccount,
  removePhone,
  requestEmailBind,
  startProviderLink,
  unlinkProvider,
} from './accountSelf';
import { fetchWithAuth } from './client';

vi.mock('./client', async (original) => ({
  ...(await original<typeof import('./client')>()),
  fetchWithAuth: vi.fn(),
}));

function lastCall() {
  const [, path, init] = vi.mocked(fetchWithAuth).mock.calls.at(-1)!;
  return { path, method: init?.method, body: JSON.parse(String(init?.body)) as unknown };
}

describe('the account’s own changes', () => {
  beforeEach(() => {
    vi.mocked(fetchWithAuth).mockReset();
    vi.mocked(fetchWithAuth).mockImplementation(
      async () => new Response(JSON.stringify({ authorization_url: 'https://provider.example' })),
    );
  });

  it('sends only requests the server accepts', async () => {
    await changePassword({ old_password: 'Oldpass123', new_password: 'Newpass123' });
    await requestEmailBind('new@example.edu', { password: 'Oldpass123' });
    await bindPhone('+8613800138000', '123456', { password: 'Oldpass123' });
    await removePhone({ phone_code: '654321' });
    await unlinkProvider({ password: 'Oldpass123' });
    await startProviderLink({ phone_code: '123456' });
    await deleteOwnAccount('me@example.edu', { password: 'Oldpass123' });
    expectRequestsMatchContract();
  });

  it('carries the owner’s proof with every change of how the account signs in', async () => {
    await bindPhone('+8613800138000', '123456', { password: 'Oldpass123' });
    expect(lastCall()).toEqual({
      path: '/v1/auth/account/phone',
      method: 'POST',
      body: { phone: '+8613800138000', code: '123456', password: 'Oldpass123' },
    });
    await removePhone({ phone_code: '654321' });
    expect(lastCall()).toEqual({
      path: '/v1/auth/account/phone',
      method: 'DELETE',
      body: { phone_code: '654321' },
    });
    await unlinkProvider({ password: 'Oldpass123' });
    expect(lastCall()).toEqual({
      path: '/v1/auth/account/provider',
      method: 'DELETE',
      body: { password: 'Oldpass123' },
    });
  });
});
