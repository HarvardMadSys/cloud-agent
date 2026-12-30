// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { claimInvitation, listOwnJoinRequests, type OwnJoinRequest } from '@/lib/api/teams';
import { readInvitationToken, stashInvitationToken } from '@/lib/teamInvitation';
import { getUserProfile, saveUserProfile, type UserProfile } from '@/lib/api/userProfile';
import { APIError } from '@/lib/utils/errors';
import { cacheUserProfile } from '../profile/useUserProfile';
import { JoinTeamView } from './JoinTeamView';
import { expectReady, held } from '@/test/heldRequest';

const auth = vi.hoisted(() => ({
  signedIn: true,
  id: 'bob',
  identity: undefined as Record<string, unknown> | undefined,
}));
vi.mock('@/components/providers/AuthProvider', () => ({
  useAuth: () => ({
    state: {
      loading: false,
      isAuthenticated: auth.signedIn,
      user: auth.signedIn ? { id: auth.id, identity: auth.identity } : null,
    },
  }),
}));
vi.mock('@/lib/api/teams', () => ({
  claimInvitation: vi.fn(),
  listOwnJoinRequests: vi.fn(),
}));
vi.mock('@/lib/api/userProfile', () => ({ getUserProfile: vi.fn(), saveUserProfile: vi.fn() }));
vi.mock('@/components/providers/SiteConfigProvider', () => ({
  useSiteConfig: () => ({ branding: { appName: 'Cloud Agent' } }),
}));

const TOKEN = 'T'.repeat(43);
const pending: OwnJoinRequest = {
  id: 'atjr_1',
  team_id: 'ateam_1',
  team_name: 'Platform',
  inviter_display_name: 'Alice',
  state: 'pending',
  created_at: '2026-10-15T00:00:00Z',
  expires_at: '2026-10-16T00:00:00Z',
};

function view() {
  return render(
    <LocaleProvider>
      <JoinTeamView />
    </LocaleProvider>,
  );
}

describe('JoinTeamView', () => {
  beforeEach(() => {
    auth.signedIn = true;
    auth.identity = undefined;
    vi.mocked(claimInvitation).mockReset();
    vi.mocked(listOwnJoinRequests).mockReset();
    window.history.replaceState(null, '', `/teams/join#token=${TOKEN}`);
  });
  afterEach(() => {
    cleanup();
    window.sessionStorage.clear();
  });

  it('moves the token out of the address bar before anything else', async () => {
    auth.signedIn = false;
    view();
    expect(await screen.findByRole('button', { name: 'Sign in' })).toBeInTheDocument();
    expect(window.location.hash).toBe('');
    expect(window.location.href).not.toContain(TOKEN);
    expect(readInvitationToken()).toBe(TOKEN);
    expect(claimInvitation).not.toHaveBeenCalled();
  });

  it('claims only when asked, then forgets the token and shows where the request stands', async () => {
    vi.mocked(claimInvitation).mockResolvedValue(pending);
    view();
    fireEvent.click(await screen.findByRole('button', { name: 'Ask to join' }));
    expect(await screen.findByRole('heading', { name: 'Request sent' })).toBeVisible();
    expect(screen.getByRole('heading', { name: 'Platform' })).toBeVisible();
    expect(screen.getByText('Invited by Alice')).toBeVisible();
    expect(claimInvitation).toHaveBeenCalledExactlyOnceWith(TOKEN);
    expect(readInvitationToken()).toBeNull();
    expect(screen.getByRole('button', { name: 'Refresh status' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Go to Teams' })).toHaveAttribute(
      'href',
      '/settings/teams',
    );
  });

  it('resumes from tab storage after the sign-in round trip', async () => {
    window.history.replaceState(null, '', '/teams/join');
    stashInvitationToken(TOKEN);
    vi.mocked(claimInvitation).mockResolvedValue(pending);
    view();
    fireEvent.click(await screen.findByRole('button', { name: 'Ask to join' }));
    expect(claimInvitation).toHaveBeenCalledExactlyOnceWith(TOKEN);
  });

  it.each([
    [
      'no_longer_member',
      'You are no longer a member of this team. Ask an owner or admin for a new invitation link.',
    ],
    ['already_member', 'You are already a member of this team.'],
  ])('answers %s once, in place of the link hint', async (code, sentence) => {
    vi.mocked(claimInvitation).mockRejectedValue(new APIError(code, 'Refused.', 409));
    view();
    fireEvent.click(await screen.findByRole('button', { name: 'Ask to join' }));
    expect(await screen.findByRole('status')).toHaveTextContent(sentence);
    expect(screen.getAllByText(sentence)).toHaveLength(1);
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(screen.queryByText(/full invitation link/)).not.toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'Welcome to the team' })).not.toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Join a team' })).toBeVisible();
    expect(readInvitationToken()).toBeNull();
    expect(screen.queryByRole('button', { name: 'Ask to join' })).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Go to Teams' })).toHaveAttribute(
      'href',
      '/settings/teams',
    );
  });

  it('keeps the link for a retry when the failure is temporary', async () => {
    vi.mocked(claimInvitation).mockRejectedValue(new APIError('unavailable', 'Later.', 503));
    view();
    fireEvent.click(await screen.findByRole('button', { name: 'Ask to join' }));
    expect(await screen.findByRole('alert')).toBeVisible();
    expect(readInvitationToken()).toBe(TOKEN);
    expectReady(screen.getByRole('button', { name: 'Ask to join' }));
  });

  it('takes the link when it is then opened in this tab, as the page asks', async () => {
    window.history.replaceState(null, '', '/teams/join');
    vi.mocked(claimInvitation).mockResolvedValue(pending);
    view();
    expect(await screen.findByText(/full invitation link/)).toBeVisible();

    // Only the fragment changes: a same-document navigation, not a new page.
    window.location.hash = `#token=${TOKEN}`;
    fireEvent.click(await screen.findByRole('button', { name: 'Ask to join' }));

    expect(claimInvitation).toHaveBeenCalledExactlyOnceWith(TOKEN);
    expect(window.location.href).not.toContain(TOKEN);
  });

  it('ignores an earlier claim that finishes after a new link is opened', async () => {
    const fresh = 'F'.repeat(43);
    const finishOld = held<OwnJoinRequest>();
    vi.mocked(claimInvitation).mockReturnValueOnce(finishOld.promise);
    view();
    fireEvent.click(await screen.findByRole('button', { name: 'Ask to join' }));

    window.location.hash = `#token=${fresh}`;
    expectReady(await screen.findByRole('button', { name: 'Ask to join' }));
    await finishOld.answer(pending);

    expect(screen.queryByRole('heading', { name: 'Request sent' })).not.toBeInTheDocument();
    expectReady(screen.getByRole('button', { name: 'Ask to join' }));
    expect(readInvitationToken()).toBe(fresh);
  });

  it('drops a dead link and says so, then starts over with a new link opened after it', async () => {
    const fresh = 'F'.repeat(43);
    vi.mocked(claimInvitation)
      .mockRejectedValueOnce(new APIError('invitation_unavailable', 'Gone.', 410))
      .mockResolvedValueOnce(pending);
    view();
    fireEvent.click(await screen.findByRole('button', { name: 'Ask to join' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(/no longer valid/);
    expect(readInvitationToken()).toBeNull();
    expect(screen.queryByRole('button', { name: 'Ask to join' })).not.toBeInTheDocument();

    window.location.hash = `#token=${fresh}`;
    fireEvent.click(await screen.findByRole('button', { name: 'Ask to join' }));

    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(claimInvitation).toHaveBeenLastCalledWith(fresh);
    expect(await screen.findByRole('heading', { name: 'Request sent' })).toBeVisible();
  });

  it.each([
    ['approved', 'Welcome to the team'],
    ['declined', 'Request not approved'],
    ['cancelled', 'Invitation withdrawn'],
    ['expired', 'Invitation expired'],
  ] as const)('refreshes a pending request into the %s state', async (state, heading) => {
    vi.mocked(claimInvitation).mockResolvedValue(pending);
    vi.mocked(listOwnJoinRequests).mockResolvedValue([{ ...pending, state }]);
    view();
    fireEvent.click(await screen.findByRole('button', { name: 'Ask to join' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Refresh status' }));
    expect(await screen.findByRole('heading', { name: heading })).toBeVisible();
    expect(screen.getByRole('heading', { name: 'Platform' })).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Refresh status' })).not.toBeInTheDocument();
    expect(screen.queryByText('Awaiting approval')).not.toBeInTheDocument();
  });
});

describe('an applicant the team would know only by an id', () => {
  const PROFILE: UserProfile = {
    first_name: '',
    last_name: '',
    image_data_url: null,
    revision: 4,
    email: '',
    companion: 'pikachu',
    companion_chosen: false,
    companion_data_url: 'data:image/svg+xml;base64,PHN2Zy8+',
  };

  beforeEach(() => {
    vi.resetAllMocks();
    auth.signedIn = true;
    auth.id = 'bob';
    auth.identity = { label: 'bob', provider_linked: true };
    cacheUserProfile('bob', PROFILE);
    vi.mocked(getUserProfile).mockResolvedValue(PROFILE);
    vi.mocked(saveUserProfile).mockResolvedValue({ ...PROFILE, first_name: 'Bob' });
    vi.mocked(claimInvitation).mockResolvedValue(pending);
    window.history.replaceState(null, '', `/teams/join#token=${TOKEN}`);
  });
  afterEach(() => {
    cleanup();
    window.sessionStorage.clear();
  });

  it('gives a name, saved before the request is sent', async () => {
    view();
    const button = await screen.findByRole('button', { name: 'Ask to join' });
    const name = screen.getByLabelText('Your name');
    for (const blank of ['', '   ']) {
      fireEvent.change(name, { target: { value: blank } });
      fireEvent.click(button);
    }
    expect(saveUserProfile).not.toHaveBeenCalled();
    expect(claimInvitation).not.toHaveBeenCalled();

    fireEvent.change(name, { target: { value: 'Bob van Dyke' } });
    fireEvent.click(button);
    expect(await screen.findByRole('heading', { name: 'Request sent' })).toBeVisible();
    expect(saveUserProfile).toHaveBeenCalledExactlyOnceWith({
      first_name: 'Bob',
      last_name: 'van Dyke',
      expected_revision: 4,
    });
    expect(vi.mocked(saveUserProfile).mock.invocationCallOrder[0]).toBeLessThan(
      vi.mocked(claimInvitation).mock.invocationCallOrder[0],
    );
  });

  it('sends nothing without a name even where the browser does not check the field', async () => {
    view();
    const name = await screen.findByLabelText('Your name');
    fireEvent.change(name, { target: { value: '   ' } });
    fireEvent.submit(name.closest('form')!);
    await act(async () => {});
    expect(saveUserProfile).not.toHaveBeenCalled();
    expect(claimInvitation).not.toHaveBeenCalled();
  });

  it('sends nothing when the name could not be saved, and keeps the link', async () => {
    vi.mocked(saveUserProfile).mockRejectedValue(new APIError('conflict', 'Changed.', 409));
    view();
    fireEvent.change(await screen.findByLabelText('Your name'), { target: { value: 'Bob' } });
    fireEvent.click(screen.getByRole('button', { name: 'Ask to join' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Could not save your name');
    expect(claimInvitation).not.toHaveBeenCalled();
    expect(readInvitationToken()).toBe(TOKEN);
    expectReady(screen.getByRole('button', { name: 'Ask to join' }));

    fireEvent.change(screen.getByLabelText('Your name'), { target: { value: 'Bobby' } });
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('asks nothing with the old link when another is opened while the name is saved', async () => {
    const saving = held<UserProfile>();
    vi.mocked(saveUserProfile).mockReturnValueOnce(saving.promise);
    view();
    fireEvent.change(await screen.findByLabelText('Your name'), { target: { value: 'Bob' } });
    fireEvent.click(screen.getByRole('button', { name: 'Ask to join' }));
    await waitFor(() => expect(saveUserProfile).toHaveBeenCalledOnce());
    window.location.hash = `#token=${'F'.repeat(43)}`;
    expectReady(await screen.findByRole('button', { name: 'Ask to join' }));
    await saving.answer({ ...PROFILE, first_name: 'Bob' });
    expect(claimInvitation).not.toHaveBeenCalled();
  });

  it.each([
    ['an email', { label: 'bob@example.org', email: 'bob@example.org' }, PROFILE],
    ['a sign-up name', { label: 'bob', user_name: 'Bob' }, PROFILE],
    ['a login name', { label: 'bob', login_name: 'bob' }, PROFILE],
    ['a profile name', { label: 'bob' }, { ...PROFILE, first_name: 'Bob' }],
  ])('is not asked with %s', async (_what, identity, profile) => {
    auth.identity = identity;
    cacheUserProfile('bob', profile);
    vi.mocked(getUserProfile).mockResolvedValue(profile);
    view();
    fireEvent.click(await screen.findByRole('button', { name: 'Ask to join' }));
    expect(await screen.findByRole('heading', { name: 'Request sent' })).toBeVisible();
    expect(screen.queryByLabelText('Your name')).not.toBeInTheDocument();
    expect(saveUserProfile).not.toHaveBeenCalled();
  });

  it('may still ask to join when the profile cannot be read', async () => {
    auth.id = 'eve';
    auth.identity = { label: 'eve' };
    vi.mocked(getUserProfile).mockRejectedValue(new APIError('unavailable', 'Later.', 503));
    view();
    fireEvent.click(await screen.findByRole('button', { name: 'Ask to join' }));
    expect(await screen.findByRole('heading', { name: 'Request sent' })).toBeVisible();
  });
});
