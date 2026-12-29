// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { getProviderLinks, type ProviderLinks } from '@/lib/api/accountAdmin';
import * as api from '@/lib/api/adminConfiguration';
import { APIError } from '@/lib/utils/errors';

import { ConfigurationSetup } from './ConfigurationSetup';
import { unlinkSentence } from './IssuerChangeImpact';
import { openReview } from '@/components/features/admin/values/editingTestHelpers';
import { deferred } from '@/test/deferred';
import { settingsServer } from '@/test/settings';
import { expectReady } from '@/test/heldRequest';

vi.mock('@/lib/api/adminConfiguration', async (original) => ({
  ...(await original<typeof import('@/lib/api/adminConfiguration')>()),
  getConfiguration: vi.fn(),
  saveConfiguration: vi.fn(),
}));
vi.mock('@/lib/api/adminSettings', () => ({
  getAgentAdminSettings: () => Promise.reject(new Error('not part of this test')),
}));
vi.mock('@/lib/api/accountAdmin', async (original) => ({
  ...(await original<typeof import('@/lib/api/accountAdmin')>()),
  getProviderLinks: vi.fn(),
}));

const links = vi.mocked(getProviderLinks);

const ISSUER = 'https://id.example.edu';

let server = settingsServer();
const provider = (issuer: string) =>
  settingsServer({
    'application/sign_in_provider.issuer': { value: issuer },
    'application/sign_in_provider.client_id': { value: 'cloud-agent' },
  });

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

function openSettings() {
  render(<ConfigurationSetup recoveryToken="recovery" onDenied={vi.fn()} />);
}

async function review(label: string, value: string): Promise<HTMLElement> {
  fireEvent.click(await screen.findByRole('button', { name: 'Sign-in' }));
  fireEvent.change(await screen.findByLabelText(label), { target: { value } });
  return openReview();
}
const saveButton = (dialog: HTMLElement) => within(dialog).getByRole('button', { name: 'Save' });

beforeEach(() => {
  server = provider(ISSUER);
  vi.mocked(api.getConfiguration).mockImplementation(async () => server.read());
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
    openSettings();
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
    openSettings();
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
    openSettings();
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
    openSettings();
    const dialog = await review('Issuer', 'https://login.example.edu');
    first.resolve(counted({ accounts: 2 }));
    expect(await within(dialog).findByText('Unlinks 2 accounts.')).toBeVisible();
    const theirs = 'https://theirs.example.edu';
    vi.mocked(api.saveConfiguration).mockRejectedValue(
      new APIError(api.CONFIGURATION_CHANGED, 'Settings changed.', 409, {
        settings: [
          {
            document: 'application',
            key: 'sign_in_provider.issuer',
            value: theirs,
            revision: 2,
            by: 'Ada Marsh',
            at: '2026-12-29T12:00:00Z',
          },
        ],
      }),
    );
    server = provider(theirs);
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
    openSettings();
    let dialog = await review('Client ID', 'another-client');
    expect(within(dialog).queryByRole('status')).not.toBeInTheDocument();
    cleanup();
    server = provider('');
    openSettings();
    dialog = await review('Issuer', ISSUER);
    expect(within(dialog).queryByRole('status')).not.toBeInTheDocument();
    expectReady(saveButton(dialog));
    expect(links).not.toHaveBeenCalled();
  });
});
