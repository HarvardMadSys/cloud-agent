// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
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
  purgeLoginEvents: vi.fn(),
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
  it('counts one deleted record in the singular', async () => {
    vi.mocked(admin.purgeLoginEvents).mockResolvedValue({ deleted: 1 });
    render(<AccountPolicyPage />);
    fireEvent.click(screen.getByRole('button', { name: 'Purge' }));
    fireEvent.change(screen.getByLabelText('Type the number of days to confirm'), {
      target: { value: '90' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Delete the records older than 90 days' }));
    expect(await screen.findByText('Deleted 1 sign-in record.')).toBeInTheDocument();
  });

  it('asks about records older than one day in the singular', () => {
    render(<AccountPolicyPage />);
    fireEvent.change(screen.getByLabelText('Older than (days)'), { target: { value: '1' } });
    fireEvent.click(screen.getByRole('button', { name: 'Purge' }));
    expect(
      screen.getByText(
        'Delete every account’s sign-in records older than 1 day? This cannot be undone.',
      ),
    ).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: 'Delete the records older than 1 day' }),
    ).toBeDisabled();
  });
});
