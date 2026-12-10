// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import * as admin from '@/lib/api/accountAdmin';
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
});

describe('sign-in records', () => {
  it('counts one deleted record in the singular', async () => {
    vi.mocked(admin.purgeLoginEvents).mockResolvedValue({ deleted: 1 });
    render(<AccountPolicyPage />);
    fireEvent.click(screen.getByRole('button', { name: 'Purge' }));
    fireEvent.click(screen.getByRole('button', { name: 'Delete them' }));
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
  });
});
