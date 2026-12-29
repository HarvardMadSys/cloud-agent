// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { getProviderLinks, type ProviderLinks } from '@/lib/api/accountAdmin';
import {
  getAgentAdminSettings,
  setAgentAdminSettings,
  type AgentAdminSettings,
} from '@/lib/api/adminSettings';
import { APIError } from '@/lib/utils/errors';

import ApplicationSettings from './ApplicationSettings';
import { unlinkSentence } from './IssuerChangeImpact';
import { openReview } from '@/components/features/admin/values/editingTestHelpers';
import { appQueryClient } from '@/lib/query/appQueryClient';
import { deferred } from '@/test/deferred';
import { expectReady } from '@/test/heldRequest';

vi.mock('@/lib/api/adminSettings', () => ({
  getAgentAdminSettings: vi.fn(),
  setAgentAdminSettings: vi.fn(),
}));
vi.mock('@/lib/api/accountAdmin', () => ({ getProviderLinks: vi.fn() }));

const read = vi.mocked(getAgentAdminSettings);
const links = vi.mocked(getProviderLinks);

const ISSUER = 'https://id.example.edu';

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
    accounts: 0,
    administrators: 0,
    provider_only: 0,
    includes_you: false,
    issuer: ISSUER,
    ...over,
  };
}

async function review(label: string, value: string): Promise<HTMLElement> {
  fireEvent.change(await screen.findByLabelText(label), { target: { value } });
  return openReview();
}
const saveButton = (dialog: HTMLElement) => within(dialog).getByRole('button', { name: 'Save' });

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
  it('is counted at the saved issuer in the review of the change, and Save waits for it', async () => {
    const answer = deferred<ProviderLinks>();
    links.mockReturnValue(answer.promise);
    render(<ApplicationSettings />);
    const dialog = await review('Issuer', 'https://login.example.edu');
    expect(within(dialog).getByRole('status')).toHaveTextContent('Counting accounts');
    expect(saveButton(dialog)).toHaveAttribute('aria-disabled', 'true');
    answer.resolve(counted({ accounts: 12, administrators: 3, includes_you: true }));
    expect(
      await within(dialog).findByText(
        'Unlinks 12 accounts, including 3 administrators (you are one).',
      ),
    ).toBeVisible();
    expectReady(saveButton(dialog));
    expect(links).toHaveBeenCalledExactlyOnceWith(ISSUER, expect.any(AbortSignal));
  });
  it('says when the count failed, and leaves Save to the administrator', async () => {
    links.mockRejectedValue(new Error('Service unavailable'));
    render(<ApplicationSettings />);
    const dialog = await review('Issuer', 'https://login.example.edu');
    expect(
      await within(dialog).findByText(
        'Could not count the accounts linked at the current issuer: Service unavailable',
      ),
    ).toBeVisible();
    // The administrator has been told the count is missing.
    expectReady(saveButton(dialog));
  });
  it('counts again when the review is opened again', async () => {
    links.mockResolvedValue(counted({ accounts: 2 }));
    render(<ApplicationSettings />);
    let dialog = await review('Issuer', 'https://login.example.edu');
    expect(await within(dialog).findByText('Unlinks 2 accounts.')).toBeVisible();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }));
    const answer = deferred<ProviderLinks>();
    links.mockReturnValue(answer.promise);
    dialog = await openReview();
    expect(links).toHaveBeenCalledTimes(2);
    expect(saveButton(dialog)).toHaveAttribute('aria-disabled', 'true');
    answer.resolve(counted({ accounts: 3 }));
    expect(await within(dialog).findByText('Unlinks 3 accounts.')).toBeVisible();
    expectReady(saveButton(dialog));
  });
  it('is counted at the issuer somebody else saved meanwhile, before Save goes on', async () => {
    const [first, second] = [deferred<ProviderLinks>(), deferred<ProviderLinks>()];
    links.mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise);
    render(<ApplicationSettings />);
    const dialog = await review('Issuer', 'https://login.example.edu');
    first.resolve(counted({ accounts: 2 }));
    expect(await within(dialog).findByText('Unlinks 2 accounts.')).toBeVisible();
    vi.mocked(setAgentAdminSettings).mockRejectedValue(
      new APIError('conflict', 'Settings changed.', 409),
    );
    const theirs = 'https://theirs.example.edu';
    read.mockResolvedValue({ ...provider(theirs), revision: 2 });
    fireEvent.click(saveButton(dialog));
    fireEvent.click(await within(dialog).findByRole('button', { name: 'Keep mine' }));
    expect(links).toHaveBeenLastCalledWith(theirs, expect.any(AbortSignal));
    expect(within(dialog).getByRole('status')).toHaveTextContent('Counting accounts');
    expect(saveButton(dialog)).toHaveAttribute('aria-disabled', 'true');
    second.resolve(counted({ accounts: 5, issuer: theirs }));
    expect(await within(dialog).findByText('Unlinks 5 accounts.')).toBeVisible();
    expectReady(saveButton(dialog));
  });
  it('is not counted for another setting, or an issuer set for the first time', async () => {
    render(<ApplicationSettings />);
    let dialog = await review('Client ID', 'another-client');
    expect(within(dialog).queryByRole('status')).not.toBeInTheDocument();
    cleanup();
    appQueryClient.clear();
    read.mockResolvedValue(provider(''));
    render(<ApplicationSettings />);
    dialog = await review('Issuer', ISSUER);
    expect(within(dialog).queryByRole('status')).not.toBeInTheDocument();
    expectReady(saveButton(dialog));
    expect(links).not.toHaveBeenCalled();
  });
});
