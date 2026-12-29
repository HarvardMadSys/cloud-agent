// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { clearAccountResources } from '@/components/features/profile/accountResource';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import {
  createInvitation,
  createTeam,
  decideJoinRequest,
  deleteTeam,
  leaveTeam,
  listInvitations,
  listJoinRequests,
  listMembers,
  listOwnJoinRequests,
  listTeams,
  renameTeam,
  revokeInvitation,
  setTeamMemberRole,
  transferOwnership,
  type Team,
  type TeamInvitation,
  type TeamJoinRequest,
  type TeamMember,
} from '@/lib/api/teams';
import { APIError } from '@/lib/utils/errors';
import { deferred } from '@/test/deferred';
import { expectReady, expectWaiting, held, press } from '@/test/heldRequest';
import { TeamsSettingsView } from './TeamsSettingsView';

vi.mock('@/components/providers/AuthProvider', () => ({
  useAuth: () => ({ state: { loading: false, isAuthenticated: true, user: { id: 'alice' } } }),
  useSignedInAccount: () => 'alice',
}));
vi.mock('@/components/providers/SiteConfigProvider', () => ({
  useSiteConfig: () => ({ branding: { docsUrl: '' } }),
}));
vi.mock('@/lib/api/teams', async (original) => ({
  ...(await original<typeof import('@/lib/api/teams')>()),
  listTeams: vi.fn(),
  listOwnJoinRequests: vi.fn(),
  createTeam: vi.fn(),
  listMembers: vi.fn(),
  listInvitations: vi.fn(),
  listJoinRequests: vi.fn(),
  createInvitation: vi.fn(),
  decideJoinRequest: vi.fn(),
  deleteTeam: vi.fn(),
  leaveTeam: vi.fn(),
  renameTeam: vi.fn(),
  revokeInvitation: vi.fn(),
  setTeamMemberRole: vi.fn(),
  transferOwnership: vi.fn(),
}));

const owned: Team = {
  id: 'ateam_1',
  name: 'Platform',
  role: 'owner',
  revision: 1,
  member_count: 1,
  owner_user_id: 'alice',
  created_at: '2026-10-15T00:00:00Z',
};
const bobAsks: TeamJoinRequest = {
  id: 'atjr_1',
  user_id: 'bob',
  display_name: '',
  email: 'bob@example.com',
  avatar_data_url: 'data:image/svg+xml,<svg/>',
  state: 'pending',
  created_at: '2026-10-15T00:00:00Z',
  expires_at: '2026-10-16T00:00:00Z',
};
const alice: TeamMember = {
  user_id: 'alice',
  display_name: 'Alice',
  email: 'alice@example.com',
  avatar_data_url: 'data:image/svg+xml,<svg/>',
  role: 'owner',
  joined_at: '2026-10-15T00:00:00Z',
  you: true,
};
const openInvitation: TeamInvitation = {
  id: 'ativ_1',
  status: 'open',
  created_at: '2026-10-15T00:00:00Z',
  expires_at: '2026-10-16T00:00:00Z',
  request_state: null,
  claimed_by_user_id: null,
  created_by_user_id: 'alice',
};

function view() {
  return render(
    <LocaleProvider>
      <TeamsSettingsView />
    </LocaleProvider>,
  );
}

describe('TeamsSettingsView', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(listTeams).mockResolvedValue([owned]);
    vi.mocked(listOwnJoinRequests).mockResolvedValue([]);
    vi.mocked(listMembers).mockResolvedValue([alice]);
    vi.mocked(listInvitations).mockResolvedValue([]);
    vi.mocked(listJoinRequests).mockResolvedValue([]);
  });
  afterEach(cleanup);

  it('counts a team of one as 1 member, and a larger team in the plural', async () => {
    vi.mocked(listTeams).mockResolvedValue([
      owned,
      { ...owned, id: 'ateam_2', name: 'Data', role: 'member', member_count: 3 },
    ]);
    view();
    expect(await screen.findByText('1 member')).toBeVisible();
    expect(screen.getByText('3 members')).toBeVisible();
  });

  it('opens a sole team by itself, and one of several when asked', async () => {
    view();
    const sole = await screen.findByRole('button', { name: /^Platform/ });
    expect(sole).toHaveAttribute('aria-expanded', 'true');
    expect(await screen.findByRole('region', { name: 'Members' })).toBeVisible();
    cleanup();
    clearAccountResources();

    vi.mocked(listTeams).mockResolvedValue([
      owned,
      { ...owned, id: 'ateam_2', name: 'Data', role: 'member', member_count: 3 },
    ]);
    view();
    const data = await screen.findByRole('button', { name: /^Data/ });
    expect(data).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByRole('region', { name: 'Members' })).not.toBeInTheDocument();
    fireEvent.click(data);
    expect(data).toHaveAttribute('aria-expanded', 'true');
    const members = await screen.findByRole('region', { name: 'Members' });
    expect(within(members).getAllByRole('list')).toHaveLength(1);
    expect(document.querySelector('.ui-card')).toBeNull();
    fireEvent.click(data);
    expect(screen.queryByRole('region', { name: 'Members' })).not.toBeInTheDocument();
  });

  it('opens with the last answers, and leaves a team closed that was closed meanwhile', async () => {
    view();
    expect(await screen.findByRole('region', { name: 'Members' })).toBeVisible();
    cleanup();

    const teams = deferred<Team[]>();
    vi.mocked(listTeams).mockReturnValue(teams.promise);
    vi.mocked(listMembers).mockReturnValue(new Promise(() => undefined));
    view();
    expect(screen.getByRole('region', { name: 'Members' })).toHaveTextContent('Alice');
    fireEvent.click(screen.getByRole('button', { name: /^Platform/ }));

    await act(async () => teams.resolve([{ ...owned, name: 'Platform tools' }]));
    expect(screen.getByRole('button', { name: /^Platform tools/ })).toHaveAttribute(
      'aria-expanded',
      'false',
    );
  });

  it('keeps the last teams on screen when reading them again fails', async () => {
    view();
    expect(await screen.findByRole('region', { name: 'Members' })).toBeVisible();
    cleanup();

    vi.mocked(listTeams).mockRejectedValue(new Error('offline'));
    view();
    fireEvent.click(await screen.findByRole('button', { name: 'Retry' }));
    expect(await screen.findByRole('button', { name: 'Retry' })).toBeVisible();
    expect(screen.getByRole('button', { name: /^Platform/ })).toBeVisible();
  });

  it('keeps an open team’s last details on screen when reading them again fails', async () => {
    view();
    expect(await screen.findByRole('region', { name: 'Members' })).toBeVisible();
    cleanup();

    vi.mocked(listMembers).mockRejectedValueOnce(new Error('offline'));
    view();
    expect(await screen.findByRole('alert')).toHaveTextContent('Teams could not be loaded.');
    expect(screen.getByRole('region', { name: 'Members' })).toHaveTextContent('Alice');

    // Retry keeps its focus while the team is read, and when it still cannot be.
    const again = held<TeamMember[]>();
    vi.mocked(listMembers).mockReturnValueOnce(again.promise);
    const retry = screen.getByRole('button', { name: 'Retry' });
    press(retry);
    expectWaiting(retry, listMembers, 3);
    await again.refuse(new Error('offline'));
    expectReady(retry);
    expect(retry).toHaveFocus();

    press(retry);
    await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument());
    expect(screen.getByRole('region', { name: 'Members' })).toHaveTextContent('Alice');
  });

  it('says why a change failed when the team cannot be read again either', async () => {
    vi.mocked(listJoinRequests).mockResolvedValue([bobAsks]);
    vi.mocked(decideJoinRequest).mockRejectedValue(new Error('offline'));
    view();
    const approve = await screen.findByRole('button', { name: 'Approve' });
    vi.mocked(listMembers).mockRejectedValueOnce(new Error('offline'));
    fireEvent.click(approve);
    expect(await screen.findByRole('button', { name: 'Retry' })).toBeVisible();
    expect(screen.getAllByRole('alert')).toHaveLength(2);
    expect(screen.getByRole('region', { name: 'Members' })).toBeVisible();
  });

  it('says why a change was refused also when the team may no longer be read', async () => {
    vi.mocked(listJoinRequests).mockResolvedValue([bobAsks]);
    vi.mocked(decideJoinRequest).mockRejectedValue(
      new APIError('forbidden', 'Only a team’s admins may answer requests.', 403),
    );
    view();
    const approve = await screen.findByRole('button', { name: 'Approve' });
    vi.mocked(listMembers).mockRejectedValue(new APIError('not_found', 'No such team.', 404));
    // Until the list of teams is read again, which closes the team.
    vi.mocked(listTeams).mockReturnValue(new Promise(() => undefined));
    fireEvent.click(approve);
    await screen.findByText('Teams could not be loaded.');
    expect(screen.queryByRole('region', { name: 'Members' })).not.toBeInTheDocument();
    expect(screen.getAllByRole('alert')).toHaveLength(2);
  });

  it('does not show a team as it was before a change that went through', async () => {
    vi.mocked(listJoinRequests).mockResolvedValue([bobAsks]);
    vi.mocked(decideJoinRequest).mockResolvedValue(undefined as never);
    view();
    const approve = await screen.findByRole('button', { name: 'Approve' });
    vi.mocked(listMembers).mockRejectedValueOnce(new Error('offline'));
    fireEvent.click(approve);
    expect(await screen.findByRole('button', { name: 'Retry' })).toBeVisible();
    expect(screen.queryByRole('region', { name: 'Members' })).not.toBeInTheDocument();
  });

  it('lists your own requests that wait for approval', async () => {
    vi.mocked(listOwnJoinRequests).mockResolvedValue([
      {
        id: 'atjr_9',
        team_id: 'ateam_9',
        team_name: 'Research',
        state: 'pending',
        created_at: '2026-10-15T00:00:00Z',
        expires_at: '2026-10-16T00:00:00Z',
      },
    ] as never);
    view();
    const waiting = await screen.findByRole('region', { name: 'Waiting for approval' });
    expect(within(waiting).getByText('Research')).toBeVisible();
    expect(within(waiting).getByText('Awaiting approval')).toBeVisible();
    expect(within(waiting).getByText(/^Valid until /)).toBeVisible();
  });

  it('shows a new invitation link once, with the token only in its fragment', async () => {
    vi.mocked(createInvitation).mockResolvedValue({
      invitation: openInvitation,
      token: 'K'.repeat(43),
    });
    view();
    fireEvent.click(await screen.findByRole('button', { name: 'Create invitation link' }));
    const link = await screen.findByLabelText('New invitation link');
    expect(link).toHaveValue(`http://localhost:3000/teams/join#token=${'K'.repeat(43)}`);
    fireEvent.click(screen.getByRole('button', { name: 'Done' }));
    expect(screen.queryByLabelText('New invitation link')).not.toBeInTheDocument();
  });

  it('says what to do when the browser refuses to copy a new link', async () => {
    const writeText = vi.fn().mockRejectedValue(new Error('refused'));
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
    vi.mocked(createInvitation).mockResolvedValue({
      invitation: openInvitation,
      token: 'K'.repeat(43),
    });
    view();
    fireEvent.click(await screen.findByRole('button', { name: 'Create invitation link' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Copy link' }));
    expect(await screen.findByText('Could not copy. Select the link and copy it.')).toHaveAttribute(
      'role',
      'alert',
    );
    vi.unstubAllGlobals();
  });

  it.each(['revoked', 'claimed', 'expired'] as const)(
    'takes the new link away once its invitation is %s',
    async (status) => {
      const other = { ...openInvitation, id: 'ativ_2' };
      vi.mocked(createInvitation).mockImplementation(async () => {
        vi.mocked(listInvitations).mockResolvedValue([openInvitation, other]);
        return { invitation: openInvitation, token: 'token-value' };
      });
      view();
      fireEvent.click(await screen.findByRole('button', { name: 'Create invitation link' }));
      await waitFor(() =>
        expect(screen.getAllByRole('button', { name: 'Revoke' })).toHaveLength(2),
      );
      expect(screen.getByRole('button', { name: 'Copy link' })).toBeVisible();

      // Another invitation ending leaves the new link on screen.
      vi.mocked(revokeInvitation).mockImplementation(async () => {
        vi.mocked(listInvitations).mockResolvedValue([
          openInvitation,
          { ...other, status: 'revoked' },
        ]);
      });
      fireEvent.click(screen.getAllByRole('button', { name: 'Revoke' })[1]);
      expect(await screen.findByText('Revoked')).toBeVisible();
      expect(screen.getByRole('button', { name: 'Copy link' })).toBeVisible();

      vi.mocked(revokeInvitation).mockImplementation(async () => {
        vi.mocked(listInvitations).mockResolvedValue([{ ...openInvitation, status }]);
      });
      fireEvent.click(screen.getByRole('button', { name: 'Revoke' }));
      await waitFor(() =>
        expect(screen.queryByRole('button', { name: 'Revoke' })).not.toBeInTheDocument(),
      );
      expect(screen.queryByRole('button', { name: 'Copy link' })).not.toBeInTheDocument();
    },
  );

  it('asks the owner to revoke and recreate when a replayed link cannot be shown', async () => {
    vi.mocked(createInvitation).mockResolvedValue({
      invitation: openInvitation,
      token: null,
    });
    view();
    fireEvent.click(await screen.findByRole('button', { name: 'Create invitation link' }));
    expect(await screen.findByText(/cannot be shown again/)).toBeVisible();
  });

  it('lets the owner approve a request and refreshes the roster', async () => {
    vi.mocked(listJoinRequests).mockResolvedValueOnce([bobAsks]);
    vi.mocked(decideJoinRequest).mockResolvedValue({} as never);
    view();
    const requests = await screen.findByRole('region', { name: 'Join requests' });
    expect(within(requests).getByText('bob@example.com')).toBeVisible();
    fireEvent.click(within(requests).getByRole('button', { name: 'Approve' }));
    await waitFor(() =>
      expect(decideJoinRequest).toHaveBeenCalledExactlyOnceWith('ateam_1', 'atjr_1', true),
    );
    await waitFor(() => expect(listMembers).toHaveBeenCalledTimes(2));
  });

  it('does not show an answered request again in a team closed before the answer was sent', async () => {
    vi.mocked(listJoinRequests).mockResolvedValue([bobAsks]);
    const decided = deferred<Awaited<ReturnType<typeof decideJoinRequest>>>();
    vi.mocked(decideJoinRequest).mockReturnValue(decided.promise);
    view();
    fireEvent.click(await screen.findByRole('button', { name: 'Approve' }));
    fireEvent.click(screen.getByRole('button', { name: /^Platform/ }));
    vi.mocked(listJoinRequests).mockReturnValue(new Promise(() => undefined));
    await act(async () => decided.resolve({} as never));

    // The change reads the list again, which opens a sole team.
    await waitFor(() =>
      expect(screen.getByRole('button', { name: /^Platform/ })).toHaveAttribute(
        'aria-expanded',
        'true',
      ),
    );
    expect(screen.queryByRole('button', { name: 'Approve' })).not.toBeInTheDocument();
  });

  it('shows a member Leave, not Delete, and explains a refusal', async () => {
    vi.mocked(listTeams).mockResolvedValue([{ ...owned, role: 'member' }]);
    vi.mocked(leaveTeam).mockRejectedValue(new APIError('not_found', 'No such team.', 404));
    view();
    expect(await screen.findByRole('button', { name: 'Leave team' })).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Delete team' })).not.toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: 'Create invitation link' }),
    ).not.toBeInTheDocument();
    expect(listInvitations).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Leave team' }));
    const confirm = await screen.findByRole('alertdialog', { name: 'Leave Platform?' });
    fireEvent.click(within(confirm).getByRole('button', { name: 'Leave team' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(/no longer exists/);
  });

  it('creates a team once even when the response is retried', async () => {
    vi.mocked(listTeams).mockResolvedValue([]);
    vi.mocked(createTeam).mockRejectedValueOnce(new Error('network')).mockResolvedValue(owned);
    view();
    const open = await screen.findByRole('button', { name: 'New team' });
    expect(open).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(open);
    expect(open).toHaveAttribute('aria-expanded', 'true');
    const input = screen.getByLabelText('Team name');
    expect(input).toHaveFocus();
    fireEvent.change(input, { target: { value: '  Platform  ' } });
    fireEvent.click(screen.getByRole('button', { name: 'Create team' }));
    expect(await screen.findByRole('alert')).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Create team' }));
    await waitFor(() => expect(createTeam).toHaveBeenCalledTimes(2));
    const [first, second] = vi.mocked(createTeam).mock.calls;
    expect(first[0]).toBe('Platform');
    expect(second[1]).toBe(first[1]);
    await waitFor(() => expect(open).toHaveAttribute('aria-expanded', 'false'));
    expect(open).toHaveFocus();
  });

  it('asks for another team when the name changed after a lost response', async () => {
    vi.mocked(listTeams).mockResolvedValue([]);
    vi.mocked(createTeam).mockRejectedValueOnce(new Error('network')).mockResolvedValue(owned);
    view();
    fireEvent.click(await screen.findByRole('button', { name: 'New team' }));
    const input = screen.getByLabelText('Team name');
    fireEvent.change(input, { target: { value: 'Platform' } });
    fireEvent.click(screen.getByRole('button', { name: 'Create team' }));
    expect(await screen.findByRole('alert')).toBeVisible();
    fireEvent.change(input, { target: { value: 'Research' } });
    fireEvent.click(screen.getByRole('button', { name: 'Create team' }));
    await waitFor(() => expect(createTeam).toHaveBeenCalledTimes(2));
    const [first, second] = vi.mocked(createTeam).mock.calls;
    expect(second[0]).toBe('Research');
    expect(second[1]).not.toBe(first[1]);
  });

  it('says that a refused team name has an invisible character', async () => {
    vi.mocked(createTeam).mockRejectedValue(new APIError('invalid_name_characters', 'No', 422));
    view();
    fireEvent.click(await screen.findByRole('button', { name: 'New team' }));
    fireEvent.change(screen.getAllByLabelText('Team name')[0], { target: { value: 'a\u200bb' } });
    fireEvent.click(screen.getByRole('button', { name: 'Create team' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(/invisible or text-direction/);
  });

  it('gives admins daily management but no ownership or role controls', async () => {
    vi.mocked(listTeams).mockResolvedValue([{ ...owned, role: 'admin' }]);
    vi.mocked(listMembers).mockResolvedValue([
      { ...alice, user_id: 'bob', display_name: 'Bob', role: 'owner', you: false },
      { ...alice, role: 'admin' },
      { ...alice, user_id: 'carol', display_name: 'Carol', role: 'admin', you: false },
      { ...alice, user_id: 'dave', display_name: 'Dave', role: 'member', you: false },
    ]);
    view();
    expect(await screen.findByRole('button', { name: 'Create invitation link' })).toBeVisible();
    expect(screen.getByLabelText('Team name')).toBeVisible();
    expect(screen.getByRole('region', { name: 'Join requests' })).toBeVisible();
    expect(screen.getAllByRole('button', { name: 'Remove' })).toHaveLength(1);
    expect(screen.queryByRole('button', { name: /^More actions for/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Delete team' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Leave team' })).toBeVisible();
  });

  it('lets the owner explicitly confirm an admin promotion and refreshes roles', async () => {
    const bob = {
      ...alice,
      user_id: 'bob',
      display_name: 'Bob',
      role: 'member' as const,
      you: false,
    };
    vi.mocked(listMembers).mockResolvedValue([alice, bob]);
    vi.mocked(setTeamMemberRole).mockImplementation(async () => {
      vi.mocked(listMembers).mockResolvedValue([alice, { ...bob, role: 'admin' }]);
      return { ...owned, revision: 2 };
    });
    view();
    fireEvent.click(await screen.findByRole('button', { name: 'More actions for Bob' }));
    expect(screen.getAllByRole('menuitem').map((item) => item.textContent)).toEqual([
      'Make admin',
      'Make owner',
      'Remove',
    ]);
    fireEvent.click(screen.getByRole('menuitem', { name: 'Make admin' }));
    expect(setTeamMemberRole).not.toHaveBeenCalled();
    const confirmation = await screen.findByRole('alertdialog', { name: 'Make Bob an admin?' });
    fireEvent.click(within(confirmation).getByRole('button', { name: 'Make admin' }));
    await waitFor(() =>
      expect(setTeamMemberRole).toHaveBeenCalledExactlyOnceWith(owned, 'bob', 'admin'),
    );
    await waitFor(() => expect(listMembers).toHaveBeenCalledTimes(2));
    await waitFor(() =>
      expect(
        screen.queryByRole('alertdialog', { name: 'Make Bob an admin?' }),
      ).not.toBeInTheDocument(),
    );
    fireEvent.click(screen.getByRole('button', { name: 'More actions for Bob' }));
    expect(await screen.findByRole('menuitem', { name: 'Remove admin role' })).toBeVisible();
    expect(screen.queryByRole('button', { name: 'More actions for Alice' })).toBeNull();
  });

  it('re-reads the team list when a demoted admin opens the team', async () => {
    const forbidden = new APIError('forbidden', 'Owner or admin only.', 403);
    vi.mocked(listTeams)
      .mockResolvedValueOnce([{ ...owned, role: 'admin' }])
      .mockResolvedValue([{ ...owned, role: 'member' }]);
    vi.mocked(listJoinRequests).mockRejectedValue(forbidden);
    vi.mocked(listInvitations).mockRejectedValue(forbidden);
    view();
    expect(await screen.findByRole('button', { name: 'Leave team' })).toBeVisible();
    expect(screen.queryByText('Teams could not be loaded.')).not.toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: 'Create invitation link' }),
    ).not.toBeInTheDocument();
  });

  it('drops a team the viewer was removed from instead of a dead-end error', async () => {
    vi.mocked(listTeams)
      .mockResolvedValueOnce([{ ...owned, role: 'member' }])
      .mockResolvedValue([]);
    vi.mocked(listMembers).mockRejectedValue(new APIError('not_found', 'No such team.', 404));
    view();
    expect(await screen.findByText(/^No teams yet/)).toBeVisible();
    expect(screen.queryByText('Teams could not be loaded.')).not.toBeInTheDocument();
  });

  it('drops a deleted team without asking for it again', async () => {
    // Asked again, the deleted team answers 404, and the card showed
    // "Teams could not be loaded." until the list dropped it.
    vi.mocked(deleteTeam).mockImplementation(async () => {
      vi.mocked(listTeams).mockResolvedValue([]);
      vi.mocked(listMembers).mockRejectedValue(new APIError('not_found', 'No such team.', 404));
    });
    view();
    fireEvent.click(await screen.findByRole('button', { name: 'Delete team' }));
    const confirm = await screen.findByRole('alertdialog', { name: 'Delete Platform?' });
    fireEvent.click(within(confirm).getByRole('button', { name: 'Delete team' }));
    expect(await screen.findByText(/^No teams yet/)).toBeVisible();
    expect(listMembers).toHaveBeenCalledTimes(1);
    expect(listJoinRequests).toHaveBeenCalledTimes(1);
    expect(listInvitations).toHaveBeenCalledTimes(1);
  });

  it('reads a handed-over team as a member, never again as its owner', async () => {
    const bob = {
      ...alice,
      user_id: 'bob',
      display_name: 'Bob',
      role: 'member' as const,
      you: false,
    };
    vi.mocked(listMembers).mockResolvedValue([alice, { ...bob }]);
    vi.mocked(transferOwnership).mockImplementation(async () => {
      // Only owners and admins may read requests and invitations: as a
      // member, the old owner is refused with 403.
      const forbidden = new APIError('forbidden', 'Owner or admin only.', 403);
      vi.mocked(listJoinRequests).mockRejectedValue(forbidden);
      vi.mocked(listInvitations).mockRejectedValue(forbidden);
      vi.mocked(listTeams).mockResolvedValue([{ ...owned, role: 'member', revision: 2 }]);
      return { ...owned, role: 'member', revision: 2 };
    });
    view();
    fireEvent.click(await screen.findByRole('button', { name: 'More actions for Bob' }));
    fireEvent.click(screen.getByRole('menuitem', { name: 'Make owner' }));
    const confirm = await screen.findByRole('alertdialog', { name: 'Make Bob the owner?' });
    fireEvent.click(within(confirm).getByRole('button', { name: 'Make owner' }));
    expect(await screen.findByRole('button', { name: 'Leave team' })).toBeVisible();
    await waitFor(() => expect(listMembers).toHaveBeenCalledTimes(2));
    expect(listJoinRequests).toHaveBeenCalledTimes(1);
    expect(listInvitations).toHaveBeenCalledTimes(1);
    expect(screen.queryByText('Teams could not be loaded.')).not.toBeInTheDocument();
  });

  it('refreshes the team revision after a conflict so a retry can succeed', async () => {
    vi.mocked(renameTeam)
      .mockImplementationOnce(async () => {
        vi.mocked(listTeams).mockResolvedValue([{ ...owned, revision: 2 }]);
        throw new APIError('revision_conflict', 'Stale', 409);
      })
      .mockResolvedValue({ ...owned, name: 'Infra', revision: 3 });
    view();
    fireEvent.change(await screen.findByLabelText('Team name'), { target: { value: 'Infra' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save name' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(/changed in the meantime/);
    await waitFor(() => expect(listTeams).toHaveBeenCalledTimes(2));
    fireEvent.click(screen.getByRole('button', { name: 'Save name' }));
    await waitFor(() =>
      expect(renameTeam).toHaveBeenLastCalledWith(
        expect.objectContaining({ revision: 2 }),
        'Infra',
      ),
    );
  });
});
