// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import * as accounts from '@/lib/api/accounts';
import type { AccountEntry } from '@/lib/api/accounts';
import * as admin from '@/lib/api/accountAdmin';
import { loadDictionary } from '@/lib/i18n/translate';
import { APIError } from '@/lib/utils/errors';
import { LanguageMenu } from '@/test/locale';
import { chooseOption } from '@/components/ui/__tests__/select';
import { openAbout } from '../../aboutTestFixtures';
import AccountPage from './page';
import { defaultRunningTurns } from '@/test/accounts';

const auth = vi.hoisted(() => ({
  state: { user: { id: 'admin' } },
  refreshUser: vi.fn(),
}));
const router = vi.hoisted(() => ({ push: vi.fn() }));
// The page's own query: `from` names the People view it was opened from.
const address = vi.hoisted(() => ({ query: '' }));
vi.mock('@/components/providers/AuthProvider', () => ({
  useAuth: () => auth,
  useSignedInAccount: () => auth.state.user.id,
}));
vi.mock('@/lib/api/accounts', () => ({ updateAccount: vi.fn() }));
vi.mock('@/lib/api/accountAdmin', () => ({
  getAccount: vi.fn(),
  listAccountCredentials: vi.fn(),
  listLoginEvents: vi.fn(),
  listOwnedTeams: vi.fn(),
}));
vi.mock('next/navigation', () => ({
  useParams: () => ({ accountId: '01WITHDRAWN' }),
  useRouter: () => router,
  useSearchParams: () => new URLSearchParams(address.query),
}));
vi.mock('@/lib/api/adminSettings', () => ({
  getAgentAdminSettings: async () => ({ setup: { required: false, groups: [] } }),
}));

const NOON = '2026-12-19T12:00:00Z';
// Access withdrawn from an account that is still active, the one People's
// views missed before Withdrawn.
const withdrawn: AccountEntry = {
  id: '01WITHDRAWN',
  email: 'former@example.test',
  email_verified: true,
  status: 'active',
  is_admin: false,
  waitlist: {
    status: 'revoked',
    purpose: 'Thesis experiments',
    review_reason: 'Project ended',
    version: 7,
    submitted_at: '2026-10-01T12:00:00Z',
    reviewed_at: '2026-12-01T12:00:00Z',
  },
  created_at: '2026-10-01T12:00:00Z',
  running_turns: defaultRunningTurns,
  last_login_at: '2026-12-11T12:00:00Z',
  last_active_at: NOON,
  identity: {
    locale: null,
    email: 'former@example.test',
    email_verified: true,
    login_name: null,
    phone: null,
    has_password: true,
    identity_verified: true,
    user_name: 'Former Member',
    label: 'former@example.test',
  },
  teams: [{ id: 'team-lab', name: 'Lab', role: 'member' }],
};

beforeAll(async () => {
  await loadDictionary('zh-CN');
});
beforeEach(() => {
  vi.resetAllMocks();
  address.query = '';
  window.localStorage.clear();
  vi.mocked(admin.getAccount).mockResolvedValue(withdrawn);
  vi.mocked(admin.listAccountCredentials).mockResolvedValue({
    credentials: [
      {
        kind: 'github',
        id: '42',
        name: 'former-gh',
        provider: null,
        identifier: null,
        enabled: true,
        added_at: '2026-10-02T12:00:00Z',
        last_used_at: null,
      },
    ],
  });
  auth.refreshUser.mockResolvedValue(undefined);
});
afterEach(() => cleanup());

describe("an account's own page", () => {
  it('shows what its row in People opens, with its state and days', async () => {
    render(<AccountPage />);
    expect(await screen.findByText('Former Member')).toBeInTheDocument();
    expect(admin.getAccount).toHaveBeenCalledWith('01WITHDRAWN', expect.any(AbortSignal));
    expect(screen.getByText('former@example.test · 01WITHDRAWN')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Back to users' })).toHaveAttribute(
      'href',
      '/admin/users',
    );
    // The row's columns: its two states under its name, each with what it is
    // the state of, then its teams and days, and what Last active counts
    // behind its (i).
    const states = within(screen.getByRole('banner')).getByText('Access').closest('dl')!;
    expect(within(states).getByText('Access withdrawn')).toBeInTheDocument();
    expect(within(states).getByText('Active')).toBeInTheDocument();
    expect(screen.getByRole('heading', { level: 1, name: 'Former Member' })).toBeInTheDocument();
    const summary = screen.getByText('Last active').closest('dl')!;
    expect(within(summary).getByRole('link', { name: 'Lab' })).toHaveAttribute(
      'href',
      '/admin/users/teams/team-lab',
    );
    expect(within(summary).getByText('12/11/2026')).toBeInTheDocument();
    expect(within(summary).getByText('12/19/2026')).toBeInTheDocument();
    expect(openAbout('Last active')).toHaveTextContent(
      /^When this account last signed in, .*started a run/,
    );
    // What the open row shows: the facts, the decision, the notes and the history.
    expect(screen.getByText('Thesis experiments')).toBeInTheDocument();
    expect(screen.getByText('Project ended')).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Review former@example.test' })).toBeInTheDocument();
    expect(screen.getByLabelText('Administrator note (never shown to the account)')).toBeVisible();
    expect(screen.getByRole('link', { name: 'Show audit history' })).toHaveAttribute(
      'href',
      '/admin/audit?user=01WITHDRAWN',
    );
    // What it connected, read for this account.
    const connected = await screen.findByRole('region', { name: 'Connected credentials' });
    expect(await within(connected).findByText('former-gh')).toBeInTheDocument();
    expect(admin.listAccountCredentials).toHaveBeenCalledWith(
      '01WITHDRAWN',
      expect.any(AbortSignal),
    );
  });

  it('reads the account again after an action, and Close returns to People', async () => {
    vi.mocked(accounts.updateAccount).mockResolvedValue(withdrawn);
    render(<AccountPage />);
    chooseOption(await screen.findByRole('combobox', { name: 'Action' }), 'Approve access');
    fireEvent.click(screen.getByRole('button', { name: 'Approve access' }));
    await waitFor(() =>
      expect(accounts.updateAccount).toHaveBeenCalledWith(withdrawn, 'approve', ''),
    );
    await waitFor(() => expect(admin.getAccount).toHaveBeenCalledTimes(2));
    expect(auth.refreshUser).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Close' }));
    expect(router.push).toHaveBeenCalledWith('/admin/users');
  });

  it('goes back to the People view it was opened from, and only to People', async () => {
    vi.mocked(accounts.updateAccount).mockResolvedValue(withdrawn);
    address.query = `from=${encodeURIComponent('status=revoked&state=active&q=former')}`;
    render(<AccountPage />);
    const back = await screen.findByRole('link', { name: 'Back to users' });
    expect(back).toHaveAttribute('href', '/admin/users?status=revoked&state=active&q=former');
    chooseOption(await screen.findByRole('combobox', { name: 'Action' }), 'Approve access');
    fireEvent.click(screen.getByRole('button', { name: 'Approve access' }));
    await waitFor(() => expect(admin.getAccount).toHaveBeenCalledTimes(2));
    fireEvent.click(screen.getByRole('button', { name: 'Close' }));
    expect(router.push).toHaveBeenCalledWith('/admin/users?status=revoked&state=active&q=former');
    cleanup();
    // What People does not offer drops out, as it does in People's own address.
    address.query = `from=${encodeURIComponent('status=bogus&next=https://example.test')}`;
    render(<AccountPage />);
    expect(await screen.findByRole('link', { name: 'Back to users' })).toHaveAttribute(
      'href',
      '/admin/users',
    );
  });

  it('says so when no account has the id', async () => {
    vi.mocked(admin.getAccount).mockRejectedValue(
      new APIError('not_found', 'No such account.', 404),
    );
    render(<AccountPage />);
    expect(await screen.findByText('There is no account with this id.')).toBeInTheDocument();
    expect(screen.queryByRole('status')).toBeNull();
  });

  it("follows the administrator's language", async () => {
    render(
      <LocaleProvider>
        <LanguageMenu />
        <AccountPage />
      </LocaleProvider>,
    );
    await screen.findByText('Former Member');
    fireEvent.click(screen.getByRole('button', { name: '简体中文' }));
    expect(screen.getByText('最近活动')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '关于最近活动' }));
    expect(screen.getByRole('dialog')).toHaveTextContent(/^该账号最近一次登录/);
    expect(screen.getByText('已撤销权限')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: '返回用户列表' })).toBeInTheDocument();
    expect(screen.getByText('2026/12/19')).toBeInTheDocument();
    expect(await screen.findByRole('region', { name: '已连接的凭据' })).toHaveTextContent(
      '2026/10/2',
    );
  });
});
