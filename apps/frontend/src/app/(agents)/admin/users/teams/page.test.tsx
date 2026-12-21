// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

vi.mock('next/navigation', () => ({
  useSearchParams: () => new URLSearchParams(window.location.search),
}));
vi.mock('@/lib/api/adminSettings', () => ({
  getAgentAdminSettings: async () => ({
    revision: 1,
    definitions: [],
    values: {},
    secret_configured: {},
    setup: { required: false, groups: [], bootstrap_missing: [] },
  }),
}));

import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { listAdminTeams, type AdminTeamSummary } from '@/lib/api/adminTeams';
import { APIError } from '@/lib/utils/errors';

vi.mock('@/lib/api/adminTeams', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/adminTeams')>()),
  listAdminTeams: vi.fn(),
}));

import AdminTeamsPage from './page';

function team(overrides: Partial<AdminTeamSummary> = {}): AdminTeamSummary {
  return {
    id: 'ateam_1',
    name: 'Platform',
    state: 'active',
    owner: {
      user_id: 'alice',
      display_name: 'Alice Liddell',
      email: 'alice@example.com',
      avatar_data_url: 'data:image/svg+xml,<svg/>',
    },
    owner_standing: 'active',
    member_count: 3,
    admin_count: 1,
    pending_request_count: 2,
    created_at: '2026-10-15T12:00:00Z',
    deleted_at: null,
    ...overrides,
  };
}

beforeEach(() => {
  vi.mocked(listAdminTeams).mockReset();
  window.history.replaceState(null, '', '/admin/users/teams');
});

afterEach(() => cleanup());

describe('Admin → Teams', () => {
  it('lists each team with its owner, counts and a link to it', async () => {
    vi.mocked(listAdminTeams).mockResolvedValue({ teams: [team()], next_before: null });

    render(<AdminTeamsPage />);

    const link = await screen.findByRole('link', { name: 'Platform' });
    expect(link).toHaveAttribute('href', '/admin/users/teams/ateam_1');
    // The member count opens the team's members in the People view.
    expect(screen.getByRole('link', { name: '3 members of Platform' })).toHaveAttribute(
      'href',
      '/admin/users?team=ateam_1',
    );
    expect(screen.getByRole('link', { name: 'Users' })).toHaveAttribute('aria-current', 'page');
    const row = link.closest('tr')!;
    expect(within(row).getByText('Alice Liddell')).toBeInTheDocument();
    expect(within(row).getByText('alice@example.com')).toBeInTheDocument();
    expect(
      within(row)
        .getAllByRole('cell')
        .map((cell) => cell.textContent),
    ).toEqual(expect.arrayContaining(['3', '1', '2']));
    expect(listAdminTeams).toHaveBeenCalledWith(
      { q: '', state: 'active', before: null },
      expect.any(AbortSignal),
    );
    expect(screen.getByRole('link', { name: 'Teams' })).toHaveAttribute('aria-current', 'page');
  });

  it('calls an owner with no profile name Unnamed user, over the email or else the id', async () => {
    const owner = team().owner;
    vi.mocked(listAdminTeams).mockResolvedValue({
      teams: [
        // As the server sends it: the email stands in for the missing name.
        team({ owner: { ...owner, display_name: 'bob@example.com', email: 'bob@example.com' } }),
        team({
          id: 'ateam_2',
          name: 'Data',
          owner: { ...owner, user_id: '01CAROL', display_name: '', email: null },
        }),
      ],
      next_before: null,
    });
    render(<AdminTeamsPage />);
    const ownerCell = async (name: string) =>
      within((await screen.findByRole('link', { name })).closest('tr')!).getAllByRole('cell')[1];
    expect(await ownerCell('Platform')).toHaveTextContent(/^Unnamed userbob@example\.com$/);
    const carol = await ownerCell('Data');
    expect(carol).toHaveTextContent(/^Unnamed user01CAROL$/);
    expect(within(carol).getByText('01CAROL')).toHaveClass('font-mono');
  });

  it('says beside the owner of an active team when the owner cannot use Agent', async () => {
    vi.mocked(listAdminTeams).mockResolvedValue({
      teams: [
        team({ owner_standing: 'suspended' }),
        team({ id: 'ateam_2', name: 'Data', owner_standing: 'access_withdrawn' }),
        // An owner whose account could not be read is not flagged.
        team({ id: 'ateam_3', name: 'Ops', owner_standing: null }),
        // A deleted team needs no owner.
        team({
          id: 'ateam_4',
          name: 'Old',
          state: 'deleted',
          deleted_at: '2026-10-16T00:00:00Z',
          owner_standing: 'deleted',
        }),
      ],
      next_before: null,
    });
    render(<AdminTeamsPage />);
    const ownerCell = async (name: string) =>
      within((await screen.findByRole('link', { name })).closest('tr')!).getAllByRole('cell')[1];

    expect(within(await ownerCell('Platform')).getByText('Suspended')).toHaveAttribute(
      'title',
      'The owner cannot use Agent. Only the owner can appoint or remove admins, transfer ownership or delete the team.',
    );
    expect(await ownerCell('Data')).toHaveTextContent(/^Alice LiddellAccess withdrawnalice@/);
    expect(await ownerCell('Ops')).toHaveTextContent(/^Alice Liddellalice@example\.com$/);
    expect(await ownerCell('Old')).toHaveTextContent(/^Alice Liddellalice@example\.com$/);
  });

  it('names the member count of a team of one in the singular', async () => {
    vi.mocked(listAdminTeams).mockResolvedValue({
      teams: [team({ member_count: 1 }), team({ id: 'ateam_2', name: 'Data', member_count: 0 })],
      next_before: null,
    });
    render(<AdminTeamsPage />);
    expect(await screen.findByRole('link', { name: '1 member of Platform' })).toBeVisible();
    expect(screen.getByRole('link', { name: '0 members of Data' })).toBeVisible();
  });

  it('searches, filters by state and shows more', async () => {
    vi.mocked(listAdminTeams).mockResolvedValue({
      teams: [team({ state: 'deleted', deleted_at: '2026-10-16T00:00:00Z' })],
      next_before: 'ateam_1',
    });
    render(<AdminTeamsPage />);
    await screen.findByText('Deleted');

    fireEvent.change(screen.getByRole('searchbox', { name: 'Search teams' }), {
      target: { value: '  bob  ' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Search' }));
    await waitFor(() =>
      expect(listAdminTeams).toHaveBeenLastCalledWith(
        { q: 'bob', state: 'active', before: null },
        expect.any(AbortSignal),
      ),
    );
    fireEvent.click(screen.getByRole('button', { name: 'All' }));
    await waitFor(() =>
      expect(listAdminTeams).toHaveBeenLastCalledWith(
        { q: 'bob', state: 'all', before: null },
        expect.any(AbortSignal),
      ),
    );
    // The next page starts after the last team shown, not after a row count.
    fireEvent.click(await screen.findByRole('button', { name: 'Show more' }));
    await waitFor(() =>
      expect(listAdminTeams).toHaveBeenLastCalledWith(
        { q: 'bob', state: 'all', before: 'ateam_1' },
        expect.any(AbortSignal),
      ),
    );
    await waitFor(() => expect(screen.getAllByRole('link', { name: 'Platform' })).toHaveLength(2));
  });

  it('keeps the search and the state shown in the address bar', async () => {
    vi.mocked(listAdminTeams).mockResolvedValue({ teams: [team()], next_before: null });
    render(<AdminTeamsPage />);
    await screen.findByRole('link', { name: 'Platform' });

    fireEvent.change(screen.getByRole('searchbox', { name: 'Search teams' }), {
      target: { value: '  bob  ' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Search' }));
    fireEvent.click(screen.getByRole('button', { name: 'Deleted' }));
    await waitFor(() => expect(window.location.search).toBe('?q=bob&state=deleted'));
  });

  it('opens with the search and state the address bar holds, as on Back from a team', async () => {
    window.history.replaceState(null, '', '/admin/users/teams?q=bob&state=all');
    vi.mocked(listAdminTeams).mockResolvedValue({ teams: [], next_before: null });
    render(<AdminTeamsPage />);

    expect(await screen.findByText('No team matches “bob”.')).toBeInTheDocument();
    expect(listAdminTeams).toHaveBeenCalledExactlyOnceWith(
      { q: 'bob', state: 'all', before: null },
      expect.any(AbortSignal),
    );
    expect(screen.getByRole('searchbox', { name: 'Search teams' })).toHaveValue('bob');
    expect(screen.getByRole('button', { name: 'All' })).toHaveAttribute('aria-pressed', 'true');
  });

  it('names the filter that found nothing', async () => {
    vi.mocked(listAdminTeams).mockResolvedValue({ teams: [], next_before: null });
    render(<AdminTeamsPage />);
    expect(await screen.findByText('No active teams.')).toBeInTheDocument();

    // Active teams may well exist; none of them is deleted.
    fireEvent.click(screen.getByRole('button', { name: 'Deleted' }));
    expect(await screen.findByText('No deleted teams.')).toBeInTheDocument();

    fireEvent.change(screen.getByRole('searchbox', { name: 'Search teams' }), {
      target: { value: 'bob' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Search' }));
    expect(await screen.findByText('No deleted team matches “bob”.')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'All' }));
    expect(await screen.findByText('No team matches “bob”.')).toBeInTheDocument();

    fireEvent.change(screen.getByRole('searchbox', { name: 'Search teams' }), {
      target: { value: '' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Search' }));
    expect(await screen.findByText('No teams yet.')).toBeInTheDocument();
  });

  it('shows the admin notice when access is refused', async () => {
    vi.mocked(listAdminTeams).mockRejectedValue(new APIError('forbidden', 'Forbidden', 403));
    render(<AdminTeamsPage />);
    expect(await screen.findByText('Admin access required')).toBeInTheDocument();
    expect(screen.queryByRole('table')).not.toBeInTheDocument();
  });
});
