// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import * as admin from '@/lib/api/accountAdmin';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';
import AccountPolicyPage from './page';

vi.mock('@/lib/api/adminSettings', () => ({
  getAgentAdminSettings: async () => ({ setup: { required: false, groups: [] } }),
}));
vi.mock('@/lib/api/accountAdmin', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/accountAdmin')>()),
  listSignupDomains: vi.fn(),
}));

beforeEach(() => {
  vi.mocked(admin.listSignupDomains).mockResolvedValue({ domains: [], approval_policy: 'manual' });
});
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
  localStorage.clear();
});

describe('the signup domain field', () => {
  it('shows its example in the administrator’s language, with the same domains', async () => {
    render(<AccountPolicyPage />);
    expect(screen.getByRole('textbox', { name: 'Domain to add' })).toHaveAttribute(
      'placeholder',
      'example.edu or *.example.edu',
    );
    cleanup();

    await loadDictionary('zh-CN');
    localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    render(
      <LocaleProvider>
        <AccountPolicyPage />
      </LocaleProvider>,
    );
    expect(await screen.findByRole('textbox', { name: '要添加的域名' })).toHaveAttribute(
      'placeholder',
      'example.edu 或 *.example.edu',
    );
  });
});

describe('sign-in records', () => {
  it('leads to where they are deleted now, from the address it had', () => {
    render(<AccountPolicyPage />);
    const section = screen.getByRole('region', { name: 'Sign-in records' });
    expect(within(section).getByRole('heading')).toHaveAttribute('id', 'signin-records');
    expect(
      within(section).getByRole('link', {
        name: 'Delete old sign-in records on the Security page',
      }),
    ).toHaveAttribute('href', '/admin/security#sign-in-records');
    expect(within(section).queryByRole('button')).not.toBeInTheDocument();
  });
});
