// @vitest-environment jsdom
// On the real page of an account an erasure reads the account again, which closes the question, and
// its result (rows erased, the sandbox archive keys left in object storage) must still be there.
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import toast from 'react-hot-toast';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ToastProvider } from '@/components/providers/ToastProvider';
import * as admin from '@/lib/api/accountAdmin';
import type { AccountEntry } from '@/lib/api/accounts';
import { APIError } from '@/lib/utils/errors';
import AccountPage from './[accountId]/page';
import { ask } from './accessTestFixtures';
import { defaultRunningTurns } from '@/test/accounts';

const auth = vi.hoisted(() => ({
  state: { user: { id: 'admin' } },
  refreshUser: async () => undefined,
}));
vi.mock('@/components/providers/AuthProvider', () => ({
  useAuth: () => auth,
  useSignedInAccount: () => auth.state.user.id,
}));
vi.mock('@/lib/api/adminSettings', () => ({
  getAgentAdminSettings: async () => ({ setup: { required: false, groups: [] } }),
}));
vi.mock('@/lib/api/accounts', () => ({ updateAccount: vi.fn(), listAccounts: vi.fn() }));
vi.mock('@/lib/api/adminUsage', () => ({
  getAdminUsage: async () => ({ summary: { run_count: 0, totals: null } }),
}));
vi.mock('next/navigation', () => ({
  useParams: () => ({ accountId: '01ARZ3NDEKTSV4RRFFQ69G5FAV' }),
  useRouter: () => ({ push: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock('@/lib/api/accountAdmin', () => ({
  getAccount: vi.fn(),
  listAccountCredentials: vi.fn(async () => ({ credentials: [] })),
  eraseAccount: vi.fn(),
  saveAccountNotes: vi.fn(),
  listLoginEvents: vi.fn(),
  purgeLoginEvents: vi.fn(),
  listOwnedTeams: vi.fn(),
  transferOwnedTeam: vi.fn(),
  getAccountImpact: vi.fn(),
}));

const NO_IMPACT: admin.AccountImpact = {
  running_turns: 0,
  queued_turns: 0,
  waiting_messages: 0,
  active_goals: 0,
  live_sandboxes: 0,
  resident_chats: 0,
  environment_runs: 0,
  environment_actions: 0,
  sessions: 0,
  teams_alone: 0,
  teams_shared: 0,
  sandboxes: 0,
  unsettled_environment_runs: 0,
  retained_archives: 0,
  retained_snapshots: 0,
  hosts_to_clear: [],
  left_on_removed_hosts: [],
  team_environments: 0,
  termination_open: false,
};

const deleted: AccountEntry = {
  id: '01ARZ3NDEKTSV4RRFFQ69G5FAV',
  email: 'gone@example.edu',
  email_verified: true,
  status: 'deleted',
  is_admin: false,
  waitlist: {
    status: 'revoked',
    purpose: '',
    review_reason: null,
    version: 9,
    submitted_at: null,
    reviewed_at: null,
  },
  created_at: '2026-10-29T00:00:00Z',
  running_turns: defaultRunningTurns,
};
beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(admin.listOwnedTeams).mockResolvedValue({ teams: [] });
  vi.mocked(admin.getAccountImpact).mockResolvedValue(NO_IMPACT);
});
afterEach(cleanup);

describe("erasing from the account's page", () => {
  it('keeps what was erased and the retained archive keys after the account is read again', async () => {
    const erased = { ...deleted, erased_at: '2026-11-01T00:00:00Z' };
    vi.mocked(admin.listAccountCredentials).mockResolvedValue({ credentials: [] });
    vi.mocked(admin.getAccount).mockResolvedValueOnce(deleted).mockResolvedValue(erased);
    vi.mocked(admin.eraseAccount).mockResolvedValue({
      account: erased,
      deleted: { agent_jobs: 3 },
      retained_archives: ['sandbox-archives/x/archive.tar.zst'],
      retained_snapshots: ['sandbox/env/y.tar', 'sandbox/env/z.tar'],
      deleted_teams: [],
      handed_environments: [],
    });
    render(<AccountPage />);
    await screen.findByRole('heading', { level: 1, name: 'Unnamed user' });
    expect(screen.getAllByText('gone@example.edu')).not.toHaveLength(0);
    expect(screen.getByLabelText(/^Administrator note/)).toBeVisible();
    ask('Erase permanently');
    fireEvent.change(screen.getByLabelText('Type the account id to confirm'), {
      target: { value: deleted.id },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Erase account' }));
    await waitFor(() => expect(admin.getAccount).toHaveBeenCalledTimes(2));
    // The question closed; the result is the page's, and the name has the focus of the menu.
    await waitFor(() =>
      expect(screen.queryByLabelText('Type the account id to confirm')).toBeNull(),
    );
    const result = await screen.findByText(/Erased 3 rows/);
    // Nothing more can be done to it, and the page says so.
    expect(await screen.findByText(/^This account was erased/)).toBeInTheDocument();
    // Nothing can be set for it any more.
    expect(screen.queryByLabelText(/^Administrator note/)).toBeNull();
    expect(screen.queryByRole('button', { name: 'Change access' })).toBeNull();
    expect(screen.getByRole('heading', { level: 1 })).toHaveFocus();
    expect(result).toHaveTextContent('1 sandbox archive remains');
    const archives = screen.getByRole('list', { name: 'Retained archives' });
    expect(within(archives).getByText('sandbox-archives/x/archive.tar.zst')).toBeInTheDocument();
    expect(result).toHaveTextContent('2 environment snapshots remain');
    const snapshots = screen.getByRole('list', { name: 'Retained environment snapshots' });
    expect(within(snapshots).getByText('sandbox/env/z.tar')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Dismiss' }));
    expect(screen.queryByText(/Erased 3 rows/)).toBeNull();
  });

  const erase = () => {
    ask('Erase permanently');
    fireEvent.change(screen.getByLabelText('Type the account id to confirm'), {
      target: { value: deleted.id },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Erase account' }));
  };

  it('reads the teams it owns again once it was refused', async () => {
    vi.mocked(admin.getAccount).mockResolvedValue(deleted);
    vi.mocked(admin.eraseAccount).mockRejectedValue(new Error('It owns teams others use.'));
    render(<AccountPage />);
    await screen.findByRole('heading', { level: 1, name: 'Unnamed user' });
    await waitFor(() => expect(admin.listOwnedTeams).toHaveBeenCalledOnce());
    erase();
    expect(await screen.findByText('It owns teams others use.')).toBeInTheDocument();
    await waitFor(() => expect(admin.listOwnedTeams).toHaveBeenCalledTimes(2));
  });

  it('says what the account is now once the answer was lost', async () => {
    vi.mocked(admin.getAccount).mockResolvedValue(deleted);
    vi.mocked(admin.eraseAccount).mockRejectedValue(
      new APIError('NETWORK_ERROR', 'Failed to fetch'),
    );
    render(<AccountPage />);
    await screen.findByRole('heading', { level: 1, name: 'Unnamed user' });
    erase();
    const button = screen.getByRole('button', { name: 'Erase account' });
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'The answer was lost. gone@example.edu is now: Closed and Withdrawn.',
    );
    await waitFor(() => expect(button).toBeEnabled());
    vi.mocked(admin.getAccount).mockResolvedValue({
      ...deleted,
      email: null,
      erased_at: '2026-11-01T00:00:00Z',
    });
    fireEvent.click(button);
    await waitFor(() =>
      expect(screen.getByRole('alert')).toHaveTextContent(
        /is now: Erased\. Details in the Audit log$/,
      ),
    );
    expect(button).toBeDisabled();
  });

  describe('says how it ended after the page was left', () => {
    /** Leaves the page while the request is out, which then ends. */
    async function leaveAnd(end: () => void) {
      const { unmount } = render(<AccountPage />);
      await screen.findByRole('heading', { level: 1, name: 'Unnamed user' });
      erase();
      await waitFor(() => expect(admin.eraseAccount).toHaveBeenCalledOnce());
      unmount();
      render(<ToastProvider />);
      end();
      return screen.findByRole('status');
    }
    const record = () => screen.queryByRole('link', { name: 'Details in the Audit log' });
    let answer: (result: admin.ErasureResult) => void;
    let refuse: (cause: Error) => void;
    beforeEach(() => {
      vi.mocked(admin.getAccount).mockResolvedValue(deleted);
      vi.mocked(admin.eraseAccount).mockReturnValue(
        new Promise((resolve, reject) => {
          answer = resolve;
          refuse = reject;
        }),
      );
    });
    afterEach(() => act(() => toast.remove()));

    it('with the way to what was kept, once it is erased', async () => {
      const said = await leaveAnd(() =>
        answer({
          account: { ...deleted, erased_at: '2026-11-01T00:00:00Z' },
          deleted: { agent_jobs: 3 },
          retained_archives: ['sandbox-archives/x/archive.tar.zst'],
          retained_snapshots: [],
        }),
      );
      expect(said).toHaveTextContent('Erased the account of gone@example.edu.');
      expect(record()).toHaveAttribute('href', `/admin/audit?user=${deleted.id}`);
      expect(admin.getAccount).toHaveBeenCalledOnce();
    });

    it('with why it was refused', async () => {
      const said = await leaveAnd(() => refuse(new Error('It owns teams others use.')));
      expect(said).toHaveTextContent('gone@example.edu: It owns teams others use.');
      expect(record()).toBeNull();
      expect(admin.listOwnedTeams).toHaveBeenCalledOnce();
    });

    it.each([
      ['Closed and Withdrawn', deleted],
      ['Erased', { ...deleted, erased_at: '2026-11-01T00:00:00Z' }],
    ])('with what the account is now where the answer was lost: %s', async (state, now) => {
      const said = await leaveAnd(() => {
        vi.mocked(admin.getAccount).mockResolvedValue(now);
        refuse(new APIError('NETWORK_ERROR', 'Failed to fetch'));
      });
      expect(said).toHaveTextContent(`gone@example.edu is now: ${state}.`);
      expect(record() !== null).toBe(state === 'Erased');
    });
  });
});
