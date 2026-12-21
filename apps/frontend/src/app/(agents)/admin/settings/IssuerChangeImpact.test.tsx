// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { getProviderLinks, type ProviderLinks } from '@/lib/api/accountAdmin';
import { getAgentAdminSettings, type AgentAdminSettings } from '@/lib/api/adminSettings';

import ApplicationSettings from './ApplicationSettings';
import { unlinkSentence } from './IssuerChangeImpact';

vi.mock('@/lib/api/adminSettings', () => ({
  getAgentAdminSettings: vi.fn(),
  setAgentAdminSettings: vi.fn(),
}));
vi.mock('@/lib/api/accountAdmin', () => ({ getProviderLinks: vi.fn() }));

const read = vi.mocked(getAgentAdminSettings);
const links = vi.mocked(getProviderLinks);

const ISSUER = 'https://id.example.edu';

/** The sign-in provider's Issuer and Client ID, as the registry names them. */
function provider(issuer: string): AgentAdminSettings {
  return {
    revision: 1,
    definitions: [
      {
        key: 'sign_in_provider.issuer',
        label: 'Issuer',
        description:
          'Tokens must name this issuer. Changing it unlinks every account, and their owners must link again.',
        category: 'Sign-in provider',
        kind: 'string',
        default: '',
        secret: false,
      },
      {
        key: 'sign_in_provider.client_id',
        label: 'Client ID',
        description: '',
        category: 'Sign-in provider',
        kind: 'string',
        default: 'cloud-agent',
        secret: false,
      },
    ],
    values: { 'sign_in_provider.issuer': issuer, 'sign_in_provider.client_id': 'cloud-agent' },
    secret_configured: {},
  };
}

function counted(over: Partial<ProviderLinks>): ProviderLinks {
  return {
    issuer: ISSUER,
    accounts: 0,
    administrators: 0,
    provider_only: 0,
    includes_you: false,
    ...over,
  };
}

/** Change `label` to `value` and open the review of the Sign-in provider group. */
async function review(label: string, value: string): Promise<HTMLElement> {
  await screen.findByRole('heading', { name: 'Sign-in provider' });
  fireEvent.click(screen.getByRole('button', { name: 'Edit Sign-in provider settings' }));
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
  fireEvent.click(screen.getByRole('button', { name: 'Review Sign-in provider changes' }));
  return screen.getByRole('dialog', { name: 'Review changes' });
}

beforeEach(() => {
  window.history.replaceState(null, '', window.location.pathname);
  read.mockReset().mockResolvedValue(provider(ISSUER));
  links.mockReset();
});
afterEach(cleanup);

describe('how many accounts an Issuer change unlinks', () => {
  it('names the accounts, the administrators among them, and the reviewer', () => {
    expect(unlinkSentence(counted({ accounts: 12, administrators: 3, includes_you: true }))).toBe(
      'Unlinks 12 accounts, including 3 administrators (you are one).',
    );
    expect(unlinkSentence(counted({ accounts: 1, administrators: 1 }))).toBe(
      'Unlinks 1 account, including 1 administrator.',
    );
    expect(unlinkSentence(counted({ accounts: 2 }))).toBe('Unlinks 2 accounts.');
    expect(unlinkSentence(counted({}))).toBe(
      'No account is linked at the current issuer, so none is unlinked.',
    );
  });
  it('says which of them cannot sign in another way to link again', () => {
    expect(unlinkSentence(counted({ accounts: 5, provider_only: 2 }))).toBe(
      'Unlinks 5 accounts. 2 of them sign in only with the provider, so cannot sign in to link again.',
    );
    expect(unlinkSentence(counted({ accounts: 3, provider_only: 1 }))).toBe(
      'Unlinks 3 accounts. 1 of them signs in only with the provider, so cannot sign in to link again.',
    );
    expect(unlinkSentence(counted({ accounts: 1, provider_only: 1 }))).toBe(
      'Unlinks 1 account. It signs in only with the provider, so cannot sign in to link again.',
    );
    expect(unlinkSentence(counted({ accounts: 2, provider_only: 2 }))).toBe(
      'Unlinks 2 accounts. They all sign in only with the provider, so cannot sign in to link again.',
    );
  });
  it('is counted at the saved issuer in the review of the change, with Apply held until it is', async () => {
    let answer!: (value: ProviderLinks) => void;
    links.mockReturnValue(new Promise((resolve) => (answer = resolve)));
    render(<ApplicationSettings />);
    const dialog = await review('Issuer', 'https://login.example.edu');
    expect(within(dialog).getByRole('status')).toHaveTextContent(
      'Counting the accounts linked at the current issuer…',
    );
    const apply = within(dialog).getByRole('button', { name: 'Apply changes' });
    expect(apply).toBeDisabled();
    answer(counted({ accounts: 12, administrators: 3, includes_you: true }));
    expect(
      await within(dialog).findByText(
        'Unlinks 12 accounts, including 3 administrators (you are one).',
      ),
    ).toBeVisible();
    expect(apply).toBeEnabled();
    expect(links).toHaveBeenCalledExactlyOnceWith(ISSUER, expect.any(AbortSignal));
  });
  it('says when the count failed, and leaves Apply to the administrator', async () => {
    links.mockRejectedValue(new Error('Service unavailable'));
    render(<ApplicationSettings />);
    const dialog = await review('Issuer', 'https://login.example.edu');
    expect(within(dialog).getByRole('button', { name: 'Apply changes' })).toBeDisabled();
    expect(
      await within(dialog).findByText(
        'Could not count the accounts linked at the current issuer: Service unavailable',
      ),
    ).toBeVisible();
    // The save checks nothing about links; the administrator has been told the count is missing.
    expect(within(dialog).getByRole('button', { name: 'Apply changes' })).toBeEnabled();
  });
  it('counts again when the review is opened again', async () => {
    links.mockResolvedValue(counted({ accounts: 2 }));
    render(<ApplicationSettings />);
    let dialog = await review('Issuer', 'https://login.example.edu');
    expect(await within(dialog).findByText('Unlinks 2 accounts.')).toBeVisible();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Back to editing' }));
    let answer!: (value: ProviderLinks) => void;
    links.mockReturnValue(new Promise((resolve) => (answer = resolve)));
    fireEvent.click(screen.getByRole('button', { name: 'Review Sign-in provider changes' }));
    dialog = screen.getByRole('dialog', { name: 'Review changes' });
    expect(links).toHaveBeenCalledTimes(2);
    expect(within(dialog).getByRole('button', { name: 'Apply changes' })).toBeDisabled();
    answer(counted({ accounts: 3 }));
    expect(await within(dialog).findByText('Unlinks 3 accounts.')).toBeVisible();
    expect(within(dialog).getByRole('button', { name: 'Apply changes' })).toBeEnabled();
  });
  it('is not counted for another setting, a cleared Issuer, or one set for the first time', async () => {
    render(<ApplicationSettings />);
    let dialog = await review('Client ID', 'another-client');
    expect(within(dialog).queryByRole('status')).not.toBeInTheDocument();
    cleanup();
    render(<ApplicationSettings />);
    dialog = await review('Issuer', '');
    expect(within(dialog).queryByRole('status')).not.toBeInTheDocument();
    cleanup();
    read.mockResolvedValue(provider(''));
    render(<ApplicationSettings />);
    dialog = await review('Issuer', ISSUER);
    expect(within(dialog).queryByRole('status')).not.toBeInTheDocument();
    expect(within(dialog).getByRole('button', { name: 'Apply changes' })).toBeEnabled();
    expect(links).not.toHaveBeenCalled();
  });
});
