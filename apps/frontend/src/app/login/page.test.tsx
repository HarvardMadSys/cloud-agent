// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import * as api from '@/lib/api/accounts';

vi.mock('next/navigation', () => ({ useSearchParams: () => new URLSearchParams() }));
vi.mock('@/lib/auth/sessionSync', () => ({ announceSession: vi.fn() }));
vi.mock('@/lib/api/accounts', () => ({
  getAuthConfig: vi.fn(),
  getAuthOptions: vi.fn(() => new Promise(() => {})),
  listBrowserAccounts: vi.fn(() => new Promise(() => {})),
  loginAccount: vi.fn(),
}));

import LoginPage from '@/components/features/auth/LoginPageClient';

describe('the login page', () => {
  afterEach(() => {
    cleanup();
    vi.mocked(api.getAuthConfig).mockReset();
  });

  it('is the account sign-in form, with no other authority to go to', async () => {
    vi.mocked(api.getAuthConfig).mockResolvedValue({ signup_enabled: true });
    render(<LoginPage />);
    expect(await screen.findByLabelText('Password')).toBeInTheDocument();
    expect(
      screen
        .queryAllByRole('link')
        .some((link) => /session\/login|authorize/.test(link.getAttribute('href') ?? '')),
    ).toBe(false);
  });

  it('shows the form at once from the settings the server read for the first document', () => {
    vi.mocked(api.getAuthConfig).mockReturnValue(new Promise(() => {}));
    render(<LoginPage initialConfig={{ signup_enabled: false }} />);
    expect(screen.getByLabelText('Password')).toBeInTheDocument();
  });

  it('reads the settings again on a return the router answers from its cache', async () => {
    const cached = { signup_enabled: true };
    vi.mocked(api.getAuthConfig).mockResolvedValue({ signup_enabled: false });
    render(<LoginPage initialConfig={cached} />);
    expect(screen.getByRole('link', { name: 'Create account' })).toBeInTheDocument();
    expect(api.getAuthConfig).not.toHaveBeenCalled();
    cleanup();

    render(<LoginPage initialConfig={cached} />);
    expect(screen.getByLabelText('Password')).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByRole('link', { name: 'Create account' })).toBeNull());
  });

  it('offers the provider the server read with the form, not a moment after it', () => {
    vi.mocked(api.getAuthConfig).mockReturnValue(new Promise(() => {}));
    render(
      <LoginPage
        initialConfig={{ signup_enabled: true, sign_in_provider: { name: 'Example Inference' } }}
      />,
    );
    // The options are never read here, yet the line is already under the form (#1679).
    expect(screen.getByRole('button', { name: 'Continue with Example Inference' })).toBeVisible();
  });

  it('says the sign-in settings could not be read and offers a retry', async () => {
    vi.mocked(api.getAuthConfig)
      .mockRejectedValueOnce(new Error('Cannot load sign-in options.'))
      .mockResolvedValueOnce({ signup_enabled: false });
    render(<LoginPage />);
    fireEvent.click(await screen.findByRole('button', { name: 'Retry' }));
    expect(await screen.findByLabelText('Password')).toBeInTheDocument();
  });
});
