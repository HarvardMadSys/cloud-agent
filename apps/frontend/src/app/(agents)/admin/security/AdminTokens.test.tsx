// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('@/components/providers/AuthProvider', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/components/providers/AuthProvider')>()),
  useSignedInAccount: () => 'admin-1',
}));
const push = vi.hoisted(() => vi.fn());
vi.mock('next/navigation', async (importOriginal) => ({
  ...(await importOriginal<typeof import('next/navigation')>()),
  useRouter: () => ({ push }),
}));
vi.mock('@/lib/api/adminTokens', () => ({
  listAdminTokens: vi.fn(),
  createAdminToken: vi.fn(),
  revokeAdminToken: vi.fn(),
}));

import type { AdminToken } from '@/lib/api/adminTokens';
import { createAdminToken, listAdminTokens, revokeAdminToken } from '@/lib/api/adminTokens';
import { APIError } from '@/lib/utils/errors';

import { chooseOption, optionNames } from '@/components/ui/__tests__/select';
import { deferred } from '@/test/deferred';

import { AdminTokens, useAdminTokens } from './AdminTokens';

const list = vi.mocked(listAdminTokens);
const create = vi.mocked(createAdminToken);
const revoke = vi.mocked(revokeAdminToken);

const SECRET = `caat1.${'A'.repeat(43)}`;

function token(over: Partial<AdminToken> = {}): AdminToken {
  return {
    id: 'atk_1',
    name: 'deploy-bot',
    purpose: 'Holds the host fence during deploys.',
    scope: 'deploy',
    owner: { account_id: '01KQGM0E6VEG598F', label: 'ada', deleted: false },
    created_at: '2026-12-01T12:00:00Z',
    created_by: 'ada',
    expires_at: '2027-03-01T12:00:00Z',
    revoked_at: null,
    revoked_by: null,
    last_used_at: null,
    last_used_ip: null,
    state: 'active',
    ...over,
  };
}

function answer(tokens: AdminToken[]) {
  return { tokens, default_expiry_days: 90, max_expiry_days: 365 };
}

const onDenied = vi.fn();
function Tokens() {
  return <AdminTokens {...useAdminTokens(onDenied)} />;
}

const NOW = Date.parse('2026-12-20T12:00:00Z');
const rowOf = (name: string) => screen.getByRole('button', { name }).closest('tr')!;
const findRow = async (name: string) =>
  (await screen.findByRole('button', { name })).closest('tr')!;

async function choose(name: string, item: string) {
  fireEvent.click(await screen.findByRole('button', { name: `Actions for ${name}` }));
  fireEvent.click(screen.getByRole('menuitem', { name: item }));
}

/** What the row leaves out. */
function details(name: string): HTMLElement {
  fireEvent.click(screen.getByRole('button', { name }));
  return screen.getByRole('dialog', { name });
}

beforeEach(() => {
  vi.spyOn(Date, 'now').mockReturnValue(NOW);
  onDenied.mockReset();
  push.mockReset();
  list.mockReset().mockResolvedValue(answer([]));
  create.mockReset();
  revoke.mockReset();
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe('Admin tokens', () => {
  it('lists each token with its owner, scope, dates and state, revoked and expired ones marked', async () => {
    list.mockResolvedValue(
      answer([
        token({ last_used_at: new Date(NOW).toISOString() }),
        token({ id: 'atk_2', name: 'nightly-read', scope: 'read', state: 'expired' }),
        token({
          id: 'atk_3',
          name: 'old-servers',
          scope: 'servers',
          state: 'revoked',
          revoked_at: '2026-12-10T08:00:00Z',
        }),
        token({
          id: 'atk_4',
          name: 'orphan',
          state: 'owner_not_admin',
          owner: { account_id: '01KQHVXBB167G0EJ', label: 'grace', deleted: true },
        }),
        token({ id: 'atk_5', name: 'before-rotation', state: 'key_rotated' }),
      ]),
    );
    render(<Tokens />);

    const live = await findRow('deploy-bot');
    expect(live).toHaveTextContent('Deploy');
    expect(live).toHaveTextContent('just now');
    expect(live).toHaveTextContent('in 71 days');
    expect(within(live).getByRole('link', { name: 'ada' })).toHaveAttribute(
      'href',
      '/admin/users/01KQGM0E6VEG598F',
    );
    expect(rowOf('nightly-read')).toHaveTextContent(/Never.*Expired/);
    expect(rowOf('old-servers')).toHaveTextContent('Revoked');
    expect(rowOf('before-rotation')).toHaveTextContent('Ended');
    expect(rowOf('orphan')).toHaveTextContent('Owner is not an admin');
    expect(
      within(rowOf('orphan')).getByRole('link', { name: 'grace, since closed' }),
    ).toBeInTheDocument();
  });

  it('tells the rest of a token beside the list', async () => {
    list.mockResolvedValue(
      answer([
        token({ last_used_at: new Date(NOW).toISOString(), last_used_ip: '203.0.113.9' }),
        token({
          id: 'atk_3',
          name: 'old-servers',
          state: 'revoked',
          revoked_at: '2026-12-10T08:00:00Z',
        }),
        token({ id: 'atk_5', name: 'before-rotation', state: 'key_rotated' }),
      ]),
    );
    render(<Tokens />);
    await findRow('deploy-bot');

    const live = details('deploy-bot');
    expect(live).toHaveTextContent('Holds the host fence during deploys.');
    expect(live).toHaveTextContent('Active');
    expect(live).toHaveTextContent(
      'settings and the audit log, and pauses and resumes new work on a server.',
    );
    expect(live).toHaveTextContent('just now from 203.0.113.9');
    expect(live).toHaveTextContent('Dec 1, 2026');
    expect(live).toHaveTextContent('Mar 1, 2027');
    expect(within(live).getByRole('link', { name: 'Show in audit log' })).toHaveAttribute(
      'href',
      '/admin/audit?actor=token%3Aatk_1',
    );
    fireEvent.click(within(live).getByRole('button', { name: 'Revoke' }));
    expect(screen.getByRole('dialog', { name: 'Revoke deploy-bot?' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    fireEvent.click(within(live).getByRole('button', { name: 'Close' }));

    const revoked = details('old-servers');
    expect(revoked).toHaveTextContent('Revoked Dec 10, 2026.');
    expect(within(revoked).queryByRole('button', { name: 'Revoke' })).not.toBeInTheDocument();
    fireEvent.click(within(revoked).getByRole('button', { name: 'Close' }));

    const rotated = details('before-rotation');
    expect(rotated).toHaveTextContent('Ended: the session secret was rotated');
    expect(rotated).toHaveTextContent('Its requests are refused.');
  });

  it('opens what a token did in the audit log', async () => {
    list.mockResolvedValue(answer([token()]));
    render(<Tokens />);
    await choose('deploy-bot', 'Show in audit log');
    expect(push).toHaveBeenCalledWith('/admin/audit?actor=token%3Aatk_1');
  });

  it('says that access is gone when the list is refused', async () => {
    list.mockRejectedValue(new APIError('forbidden', 'Not an administrator', 403));
    render(<Tokens />);
    await waitFor(() => expect(onDenied).toHaveBeenCalled());
  });

  it('says a rotated-out token has ended already when asked to revoke it', async () => {
    list.mockResolvedValue(answer([token({ name: 'before-rotation', state: 'key_rotated' })]));
    render(<Tokens />);
    await choose('before-rotation', 'Revoke');

    const dialog = screen.getByRole('dialog', { name: 'Revoke before-rotation?' });
    expect(dialog).toHaveTextContent(
      'Its requests are refused already. Revoking it frees its name for a new token.',
    );
  });

  it('says when there is no token yet, and retries a failed read', async () => {
    list.mockRejectedValueOnce(new APIError('unavailable', 'Service unavailable', 503));
    render(<Tokens />);
    expect(await screen.findByRole('alert')).toHaveTextContent('Service unavailable');

    fireEvent.click(screen.getByRole('button', { name: 'Retry the tokens' }));

    expect(await screen.findByText('No admin tokens yet.')).toBeInTheDocument();
  });

  it('creates a token and shows its secret once, with a way to copy it', async () => {
    const writeText = vi.fn(async () => undefined);
    Object.assign(navigator, { clipboard: { writeText } });
    const created = token({ id: 'atk_9' });
    create.mockResolvedValue({ token: created, secret: SECRET });
    list.mockResolvedValueOnce(answer([])).mockResolvedValue(answer([created]));
    render(<Tokens />);
    fireEvent.click(await screen.findByRole('button', { name: 'Create token' }));

    const dialog = screen.getByRole('dialog', { name: 'Create admin token' });
    expect(dialog.closest('[lang]')).toHaveAttribute('lang', 'en');
    const submit = within(dialog).getByRole('button', { name: 'Create token' });
    expect(submit).toBeDisabled();
    fireEvent.change(within(dialog).getByLabelText('Name'), { target: { value: 'deploy-bot' } });
    fireEvent.change(within(dialog).getByLabelText('Purpose'), {
      target: { value: '  Holds the host fence during deploys. ' },
    });
    fireEvent.click(within(dialog).getByRole('radio', { name: /^Deploy/ }));
    const expiry = within(dialog).getByLabelText('Expires after');
    expect(expiry).toHaveTextContent('90 days');
    expect(optionNames(expiry)).toEqual(['7 days', '30 days', '90 days', '180 days', '1 year']);
    chooseOption(expiry, '30 days');
    fireEvent.click(submit);

    const secret = await screen.findByRole('dialog', { name: 'Copy deploy-bot now' });
    expect(create).toHaveBeenCalledWith({
      name: 'deploy-bot',
      purpose: 'Holds the host fence during deploys.',
      scope: 'deploy',
      expires_in_days: 30,
    });
    expect(within(secret).getByRole('note')).toHaveTextContent(
      'This is the only time it is shown.',
    );
    expect(within(secret).getByText(SECRET)).toBeInTheDocument();
    fireEvent.click(within(secret).getByRole('button', { name: 'Copy' }));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith(SECRET));
    expect(within(secret).getByRole('button', { name: 'Copied' })).toBeInTheDocument();

    fireEvent.click(within(secret).getByRole('button', { name: 'Done' }));

    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(screen.queryByText(SECRET)).not.toBeInTheDocument();
    expect(rowOf('deploy-bot')).toBeInTheDocument();
  });

  it('refuses a name the Audit log cannot show, and says why the server refused one', async () => {
    create.mockRejectedValue(
      new APIError(
        'admin_token_name_taken',
        'A token named deploy-bot is still in use. Choose another name, or revoke it first.',
        409,
      ),
    );
    render(<Tokens />);
    fireEvent.click(await screen.findByRole('button', { name: 'Create token' }));
    const dialog = screen.getByRole('dialog', { name: 'Create admin token' });
    fireEvent.change(within(dialog).getByLabelText('Purpose'), { target: { value: 'Deploys' } });

    fireEvent.change(within(dialog).getByLabelText('Name'), { target: { value: 'has space' } });
    expect(within(dialog).getByLabelText('Name')).toHaveAttribute('aria-invalid', 'true');
    expect(within(dialog).getByRole('button', { name: 'Create token' })).toBeDisabled();

    fireEvent.change(within(dialog).getByLabelText('Name'), { target: { value: 'deploy-bot' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Create token' }));

    expect(await within(dialog).findByRole('alert')).toHaveTextContent('still in use');
    expect(screen.queryByRole('dialog', { name: /Copy/ })).not.toBeInTheDocument();
  });

  it('revokes a token once confirmed, and keeps it listed as revoked', async () => {
    const revoked = token({ state: 'revoked', revoked_at: '2026-12-21T09:00:00Z' });
    list.mockResolvedValueOnce(answer([token()])).mockResolvedValue(answer([revoked]));
    revoke.mockResolvedValue(revoked);
    render(<Tokens />);
    await choose('deploy-bot', 'Revoke');

    const dialog = screen.getByRole('dialog', { name: 'Revoke deploy-bot?' });
    expect(dialog).toHaveTextContent('Its next request is refused');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }));
    expect(revoke).not.toHaveBeenCalled();

    await choose('deploy-bot', 'Revoke');
    fireEvent.click(
      within(screen.getByRole('dialog', { name: 'Revoke deploy-bot?' })).getByRole('button', {
        name: 'Revoke token',
      }),
    );

    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(revoke).toHaveBeenCalledWith('atk_1');
    expect(rowOf('deploy-bot')).toHaveTextContent('Revoked');
    fireEvent.click(screen.getByRole('button', { name: 'Actions for deploy-bot' }));
    expect(screen.queryByRole('menuitem', { name: 'Revoke' })).not.toBeInTheDocument();
  });

  it('reads the list again after a change made while the kept one was shown', async () => {
    list.mockResolvedValue(answer([token()]));
    const visit = render(<Tokens />);
    await findRow('deploy-bot');
    visit.unmount();

    // Someone else made a token since; the read that would bring it is still under way.
    const elsewhere = token({ id: 'atk_2', name: 'nightly-read' });
    const revoked = token({ state: 'revoked', revoked_at: '2026-12-21T09:00:00Z' });
    const reading = deferred<ReturnType<typeof answer>>();
    list.mockReturnValueOnce(reading.promise);
    revoke.mockResolvedValue(revoked);
    render(<Tokens />);
    await choose('deploy-bot', 'Revoke');
    fireEvent.click(
      within(screen.getByRole('dialog', { name: 'Revoke deploy-bot?' })).getByRole('button', {
        name: 'Revoke token',
      }),
    );
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    list.mockResolvedValue(answer([revoked, elsewhere]));
    await act(async () => reading.resolve(answer([revoked, elsewhere])));
    expect(await findRow('nightly-read')).toBeInTheDocument();
    expect(rowOf('deploy-bot')).toHaveTextContent('Revoked');
  });

  it('says that the tokens are old when they cannot be read again', async () => {
    list.mockResolvedValueOnce(answer([token()]));
    const visit = render(<Tokens />);
    await findRow('deploy-bot');
    visit.unmount();
    list.mockRejectedValueOnce(new Error('Out of reach'));
    render(<Tokens />);
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Out of reach. The tokens below are from the previous read.',
    );
    expect(rowOf('deploy-bot')).toBeInTheDocument();
  });
});
