// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { openReview, saveBar, saveIn } from '@/components/features/admin/values/editingTestHelpers';
import { getAgentAdminSettings, setAgentAdminSettings } from '@/lib/api/adminSettings';

import ApplicationSettings from './ApplicationSettings';
import { accountProviderSnapshot } from './settingsTestFixtures';

vi.mock('@/lib/api/adminSettings', () => ({
  getAgentAdminSettings: vi.fn(),
  setAgentAdminSettings: vi.fn(),
}));

const read = vi.mocked(getAgentAdminSettings);
const write = vi.mocked(setAgentAdminSettings);

function savedMail() {
  return accountProviderSnapshot(
    { 'accounts.smtp_host': 'smtp.example.edu' },
    {
      secret_configured: {
        'accounts.smtp_password': true,
        'accounts.tencent_secret_id': false,
        'accounts.tencent_secret_key': false,
      },
    },
  );
}

const type = (name: string, value: string) =>
  fireEvent.change(screen.getByLabelText(name), { target: { value } });

beforeEach(() => {
  window.history.replaceState(null, '', window.location.pathname);
  read.mockReset().mockResolvedValue(savedMail());
  write.mockReset().mockResolvedValue(savedMail());
});

afterEach(cleanup);

describe('a saved SMTP password and a new SMTP host', () => {
  it('asks for the password again before a review, and saves both together', async () => {
    render(<ApplicationSettings />);
    await screen.findByRole('heading', { name: 'Account email' });
    type('SMTP host', 'smtp.elsewhere.example');
    expect(screen.getByRole('alert')).toHaveTextContent(
      'Enter SMTP password again, or remove it, to change SMTP host: ' +
        'a saved secret is sent only where it was entered for.',
    );
    fireEvent.click(within(saveBar()).getByRole('button', { name: 'Review' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    // The bar leads to what is missing.
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Replace SMTP password' })).toHaveFocus(),
    );
    expect(write).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('button', { name: 'Replace SMTP password' }));
    type('SMTP password', 'entered-again');
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    saveIn(await openReview());
    await waitFor(() =>
      expect(write).toHaveBeenCalledExactlyOnceWith(
        {
          'accounts.smtp_host': 'smtp.elsewhere.example',
          'accounts.smtp_password': 'entered-again',
        },
        1,
        expect.anything(),
        undefined,
      ),
    );
  });

  it('needs nothing more for a change that sends the password nowhere new', async () => {
    render(<ApplicationSettings />);
    await screen.findByRole('heading', { name: 'Account email' });
    type('Sender address', 'mail@example.edu');
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(await openReview()).toHaveAccessibleName('Review 1 change');
  });
});
