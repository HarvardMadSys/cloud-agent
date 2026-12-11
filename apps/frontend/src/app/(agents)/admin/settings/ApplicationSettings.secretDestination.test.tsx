// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { getAgentAdminSettings, setAgentAdminSettings } from '@/lib/api/adminSettings';

import ApplicationSettings from './ApplicationSettings';
import { accountProviderSnapshot } from './settingsTestFixtures';

vi.mock('@/lib/api/adminSettings', () => ({
  getAgentAdminSettings: vi.fn(),
  setAgentAdminSettings: vi.fn(),
}));

const read = vi.mocked(getAgentAdminSettings);
const write = vi.mocked(setAgentAdminSettings);

/** Mail through a saved host, with the SMTP password saved for it. */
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

function mailGroup(): HTMLElement {
  return screen.getByRole('form', { name: 'Account email' });
}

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
    fireEvent.click(screen.getByRole('button', { name: 'Edit Account email settings' }));
    fireEvent.change(within(mailGroup()).getByLabelText('SMTP host'), {
      target: { value: 'smtp.elsewhere.example' },
    });
    const review = within(mailGroup()).getByRole('button', {
      name: 'Review Account email changes',
    });

    fireEvent.click(review);

    // The saved password is not sent to the new host: the editor says so at its field.
    expect(screen.queryByRole('dialog', { name: 'Review changes' })).not.toBeInTheDocument();
    expect(within(mailGroup()).getByRole('alert')).toHaveTextContent(
      'Enter SMTP password again, or clear it, to change SMTP host: ' +
        'a saved secret is sent only where it was entered for.',
    );
    expect(write).not.toHaveBeenCalled();

    fireEvent.click(within(mailGroup()).getByRole('button', { name: 'Replace SMTP password' }));
    fireEvent.change(within(mailGroup()).getByLabelText('SMTP password'), {
      target: { value: 'entered-again' },
    });
    expect(within(mailGroup()).queryByRole('alert')).not.toBeInTheDocument();
    fireEvent.click(review);
    const dialog = screen.getByRole('dialog', { name: 'Review changes' });
    await act(async () => {
      fireEvent.click(within(dialog).getByRole('button', { name: 'Apply changes' }));
    });
    expect(write).toHaveBeenCalledExactlyOnceWith(
      { 'accounts.smtp_host': 'smtp.elsewhere.example', 'accounts.smtp_password': 'entered-again' },
      1,
      expect.anything(),
    );
  });

  it('needs nothing more for a change that sends the password nowhere new', async () => {
    render(<ApplicationSettings />);
    await screen.findByRole('heading', { name: 'Account email' });
    fireEvent.click(screen.getByRole('button', { name: 'Edit Account email settings' }));
    fireEvent.change(within(mailGroup()).getByLabelText('Sender address'), {
      target: { value: 'mail@example.edu' },
    });
    fireEvent.click(
      within(mailGroup()).getByRole('button', { name: 'Review Account email changes' }),
    );
    expect(screen.getByRole('dialog', { name: 'Review changes' })).toBeInTheDocument();
  });
});
