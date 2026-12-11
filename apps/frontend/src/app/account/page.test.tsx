// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import AccountPage from './page';

const auth = vi.hoisted(() => ({
  state: { loading: false, user: null as { is_local_admin?: boolean } | null },
}));

vi.mock('@/components/providers', async () => {
  const { translate } = await import('@/lib/i18n/translate');
  return {
    useAuth: () => auth,
    useT: () => (key: Parameters<typeof translate>[1]) => translate('en', key),
  };
});
// The gate waits for the deployment's sign-in settings; what this page offers
// once it opens is what is under test.
vi.mock('@/components/features/auth/LocalAccountGate', () => ({
  LocalAccountGate: ({ children }: { children: ReactNode }) => children,
}));
vi.mock('@/components/features/auth/AccountSecurity', () => ({
  AccountSecurity: () => <p>Account security controls</p>,
}));

afterEach(() => {
  cleanup();
  auth.state = { loading: false, user: null };
});

describe('the account page outside the Agent shell', () => {
  it('signs a signed-out reader in and brings them back here', () => {
    render(<AccountPage />);

    expect(screen.getByRole('link', { name: 'Sign in' })).toHaveAttribute(
      'href',
      '/login?return_to=%2Faccount',
    );
  });

  it('shows the signed-in account its security settings instead', () => {
    auth.state = { loading: false, user: { is_local_admin: false } };
    render(<AccountPage />);

    expect(screen.getByText('Account security controls')).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Sign in' })).not.toBeInTheDocument();
  });
});
