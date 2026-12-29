// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { clearAccountResources } from '@/components/features/profile/accountResource';
import {
  createTeam,
  decideJoinRequest,
  listInvitations,
  listJoinRequests,
  listMembers,
  listOwnJoinRequests,
  listTeams,
  transferOwnership,
  type Team,
  type TeamJoinRequest,
  type TeamMember,
} from '@/lib/api/teams';
import { APIError } from '@/lib/utils/errors';
import { expectReady, expectWaiting, held, press } from '@/test/heldRequest';
import { TeamsSettingsView } from './TeamsSettingsView';

const session = vi.hoisted(() => ({ account: 'alice' }));
vi.mock('@/components/providers/AuthProvider', () => ({
  useAuth: () => ({ state: { user: { id: session.account } } }),
  useSignedInAccount: () => session.account,
}));
vi.mock('@/lib/api/teams', async (original) => ({
  ...(await original<object>()),
  listTeams: vi.fn(),
  listOwnJoinRequests: vi.fn(),
  listMembers: vi.fn(),
  listInvitations: vi.fn(),
  listJoinRequests: vi.fn(),
  createTeam: vi.fn(),
  decideJoinRequest: vi.fn(),
  transferOwnership: vi.fn(),
}));

const TIME = '2026-10-15T00:00:00Z';
const team = (name: string, changes: Partial<Team> = {}): Team => ({
  id: name,
  name,
  role: 'owner',
  revision: 1,
  member_count: 1,
  owner_user_id: 'alice',
  created_at: TIME,
  ...changes,
});
const member = (name: string, changes: Partial<TeamMember> = {}): TeamMember => ({
  user_id: name,
  display_name: name,
  email: '',
  avatar_data_url: 'data:image/svg+xml,<svg/>',
  role: 'member',
  joined_at: TIME,
  you: false,
  ...changes,
});
const alice = member('Alice', { role: 'owner', you: true });
const asks: TeamJoinRequest = {
  ...member('Bob'),
  id: 'request-1',
  state: 'pending',
  created_at: TIME,
  expires_at: TIME,
};
const offline = new Error('offline');

/** The next read of the teams, or of a team's members, to be answered when the test chooses. */
function nextTeams() {
  const read = held<Team[]>();
  vi.mocked(listTeams).mockReturnValueOnce(read.promise);
  return read;
}
function nextMembers() {
  const read = held<TeamMember[]>();
  vi.mocked(listMembers).mockReturnValueOnce(read.promise);
  return read;
}

const row = (name: string) => screen.queryByRole('button', { name: new RegExp(`^${name}`) });
const members = () => screen.queryByRole('region', { name: 'Members' });
const retry = () => screen.getByRole('button', { name: 'Retry' });
async function opened() {
  const view = render(<TeamsSettingsView />);
  await screen.findByRole('region', { name: 'Members' });
  return view;
}
/** Sends the form that creates the team "Data". */
function createData() {
  press(screen.getByRole('button', { name: 'New team' }));
  // The new team's name comes first on the page, above that of the open one.
  const [name] = screen.getAllByRole('textbox', { name: 'Team name' });
  fireEvent.change(name, { target: { value: 'Data' } });
  fireEvent.submit(name.closest('form')!);
}

beforeEach(() => {
  clearAccountResources();
  session.account = 'alice';
  vi.mocked(listTeams).mockResolvedValue([team('Platform')]);
  vi.mocked(listOwnJoinRequests).mockResolvedValue([]);
  vi.mocked(listMembers).mockResolvedValue([alice]);
  vi.mocked(listInvitations).mockResolvedValue([]);
  vi.mocked(listJoinRequests).mockResolvedValue([]);
});
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

it('says that the first read failed, and Retry holds focus until the heading takes it', async () => {
  const first = nextTeams();
  render(<TeamsSettingsView />);
  expect(screen.getByText('Loading…')).toBeInTheDocument();
  await first.refuse(offline);
  expect(screen.getByRole('alert')).toHaveTextContent('Teams could not be loaded.');
  expect(screen.queryByText('Loading…')).toBeNull();

  const second = nextTeams();
  const button = retry();
  press(button);
  expectWaiting(button, listTeams, 2);
  await second.refuse(offline);
  expectReady(button);
  expect(button).toHaveFocus();

  const third = nextTeams();
  press(button);
  await third.answer([team('Platform'), team('Data')]);
  expect(screen.queryByRole('alert')).toBeNull();
  expect(screen.getByRole('heading', { name: 'Teams' })).toHaveFocus();
  expect(row('Data')).toBeInTheDocument();
});

it('gives focus to the team once Retry has read its details', async () => {
  vi.mocked(listMembers).mockRejectedValueOnce(offline);
  render(<TeamsSettingsView />);
  await screen.findByRole('alert');
  const read = nextMembers();
  press(retry());
  await read.answer([alice]);
  expect(members()).toHaveTextContent('Alice');
  expect(row('Platform')).toHaveFocus();
});

it('drops the teams from before one was created when they cannot be read again', async () => {
  const view = await opened();
  vi.mocked(createTeam).mockResolvedValue(team('Data'));
  const read = nextTeams();
  createData();
  await waitFor(() => expect(listTeams).toHaveBeenCalledTimes(2));
  expect(row('Platform')).toBeInTheDocument();
  await read.refuse(offline);
  expect(row('Platform')).toBeNull();

  // Nor do they come back while Retry reads, or on the next visit.
  nextTeams();
  press(retry());
  expect(row('Platform')).toBeNull();
  view.unmount();
  nextTeams();
  render(<TeamsSettingsView />);
  expect(row('Platform')).toBeNull();
  expect(screen.getByText('Loading…')).toBeInTheDocument();
});

it('shows the details read after a change, not the read that was out before it', async () => {
  vi.mocked(listJoinRequests).mockResolvedValue([asks]);
  (await opened()).unmount();
  const before = nextMembers();
  const after = held<TeamMember[]>();
  vi.mocked(listMembers).mockReturnValue(after.promise);
  vi.mocked(decideJoinRequest).mockResolvedValue(undefined as never);
  render(<TeamsSettingsView />);
  fireEvent.click(screen.getByRole('button', { name: 'Approve' }));
  await waitFor(() => expect(vi.mocked(listMembers).mock.calls.length).toBeGreaterThan(2));
  await before.answer([alice]);
  vi.mocked(listJoinRequests).mockResolvedValue([]);
  expect(members()).not.toHaveTextContent('Bob');
  await after.answer([alice, member('Bob')]);
  expect(members()).toHaveTextContent('Bob');
});

it('shows the members as they were until a team handed over is read as a member', async () => {
  vi.mocked(listMembers).mockResolvedValue([alice, member('Bob')]);
  await opened();
  vi.mocked(transferOwnership).mockResolvedValue({} as never);
  vi.mocked(listTeams).mockResolvedValue([team('Platform', { role: 'member' })]);
  const read = nextMembers();
  fireEvent.click(screen.getByRole('button', { name: 'More actions for Bob' }));
  fireEvent.click(screen.getByRole('menuitem', { name: 'Make owner' }));
  const confirm = await screen.findByRole('alertdialog');
  fireEvent.click(within(confirm).getByRole('button', { name: 'Make owner' }));
  await screen.findByRole('button', { name: 'Leave team' });
  expect(members()).toHaveTextContent('Bob');
  await read.refuse(offline);
  expect(members()).toBeNull();
  expect(screen.getByRole('alert')).toHaveTextContent('Teams could not be loaded.');
});

it('reads the list again once for each refusal to read a team', async () => {
  vi.mocked(listMembers).mockRejectedValue(new APIError('forbidden', 'Not a member.', 403));
  const [first, second] = [nextTeams(), nextTeams()];
  render(<TeamsSettingsView />);
  await first.answer([team('Platform')]);
  await waitFor(() => expect(listTeams).toHaveBeenCalledTimes(2));
  await second.answer([]);
  expect(row('Platform')).toBeNull();
  expect(listTeams).toHaveBeenCalledTimes(2);
});

it('shows no team of an account once another has signed in', async () => {
  const view = await opened();
  session.account = 'bob';
  nextTeams();
  view.rerender(<TeamsSettingsView />);
  expect(row('Platform')).toBeNull();
  expect(screen.getByText('Loading…')).toBeInTheDocument();
});

it('keeps the sole team closed when the read behind it answers, and opens it after a Retry', async () => {
  (await opened()).unmount();
  const behind = nextTeams();
  render(<TeamsSettingsView />);
  fireEvent.click(row('Platform')!);
  await behind.refuse(offline);
  expect(row('Platform')).toHaveAttribute('aria-expanded', 'false');
  press(retry());
  await waitFor(() => expect(row('Platform')).toHaveAttribute('aria-expanded', 'true'));
});

it('shows nothing read in a role from before once that role has come back', async () => {
  // Read as a member first, then as the owner: the older answer is kept beside the newer one.
  vi.mocked(listTeams).mockResolvedValue([team('Platform', { role: 'member' })]);
  vi.mocked(listMembers).mockResolvedValue([alice, member('Stale')]);
  (await opened()).unmount();
  vi.mocked(listTeams).mockResolvedValue([team('Platform')]);
  vi.mocked(listMembers).mockResolvedValue([alice, member('Fresh')]);
  await opened();
  await waitFor(() => expect(members()).toHaveTextContent('Fresh'));

  vi.mocked(listTeams).mockResolvedValue([team('Platform', { role: 'member' })]);
  vi.mocked(transferOwnership).mockResolvedValue({} as never);
  fireEvent.click(screen.getByRole('button', { name: 'More actions for Fresh' }));
  fireEvent.click(screen.getByRole('menuitem', { name: 'Make owner' }));
  const read = nextMembers();
  const confirm = await screen.findByRole('alertdialog');
  fireEvent.click(within(confirm).getByRole('button', { name: 'Make owner' }));
  await screen.findByRole('button', { name: 'Leave team' });
  expect(members()).toHaveTextContent('Fresh');
  await read.refuse(offline);
  expect(members()).toBeNull();
});

it('gives focus to the heading when a change was made while Retry read', async () => {
  vi.mocked(listTeams).mockRejectedValueOnce(offline);
  render(<TeamsSettingsView />);
  await screen.findByRole('alert');
  const dropped = nextTeams();
  press(retry());
  // The change leaves focus where it was, on Retry.
  const after = nextTeams();
  vi.mocked(createTeam).mockResolvedValue(team('Data'));
  createData();
  await waitFor(() => expect(listTeams).toHaveBeenCalledTimes(3));
  retry().focus();
  await dropped.answer([team('Platform')]);
  expect(retry()).toHaveFocus();
  await after.answer([team('Platform'), team('Data')]);
  expect(screen.getByRole('heading', { name: 'Teams' })).toHaveFocus();
});

it('keeps the members on screen while a team is handed over, after a failure that Retry mended', async () => {
  vi.mocked(listMembers).mockRejectedValueOnce(offline);
  render(<TeamsSettingsView />);
  await screen.findByRole('alert');
  vi.mocked(listMembers).mockResolvedValue([alice, member('Bob')]);
  press(retry());
  await waitFor(() => expect(members()).toHaveTextContent('Bob'));

  vi.mocked(transferOwnership).mockResolvedValue({} as never);
  nextTeams();
  fireEvent.click(screen.getByRole('button', { name: 'More actions for Bob' }));
  fireEvent.click(screen.getByRole('menuitem', { name: 'Make owner' }));
  const confirm = await screen.findByRole('alertdialog');
  fireEvent.click(within(confirm).getByRole('button', { name: 'Make owner' }));
  await waitFor(() => expect(listTeams).toHaveBeenCalledTimes(2));
  expect(members()).toHaveTextContent('Bob');
});

it('hides the members only when the read after a change fails, not one before it', async () => {
  vi.mocked(listJoinRequests).mockResolvedValue([asks]);
  (await opened()).unmount();
  const before = nextMembers();
  const approval = held<void>();
  vi.mocked(decideJoinRequest).mockReturnValue(approval.promise as never);
  render(<TeamsSettingsView />);
  fireEvent.click(screen.getByRole('button', { name: 'Approve' }));
  await before.refuse(offline);
  expect(screen.getByRole('alert')).toBeInTheDocument();

  const after = nextMembers();
  await approval.answer(undefined);
  await waitFor(() => expect(listMembers).toHaveBeenCalledTimes(3));
  expect(members()).toHaveTextContent('Alice');
  await after.refuse(offline);
  expect(members()).toBeNull();
});

it('keeps members read after a change when a later one is refused and cannot be read', async () => {
  vi.mocked(listJoinRequests).mockResolvedValue([asks]);
  await opened();
  vi.mocked(decideJoinRequest).mockResolvedValue(undefined as never);
  // The read after the approval stays out while the role goes and comes back.
  nextMembers();
  vi.mocked(listTeams).mockResolvedValue([team('Platform', { role: 'member' })]);
  fireEvent.click(screen.getByRole('button', { name: 'Approve' }));
  await screen.findByRole('button', { name: 'Leave team' });
  vi.mocked(listTeams).mockResolvedValue([team('Platform')]);
  vi.mocked(listMembers).mockResolvedValue([alice, member('Bob')]);
  vi.mocked(createTeam).mockResolvedValue(team('Data'));
  createData();
  await screen.findByRole('button', { name: 'Approve' });
  await waitFor(() => expect(members()).toHaveTextContent('Bob'));

  vi.mocked(decideJoinRequest).mockRejectedValue(offline);
  const read = nextMembers();
  fireEvent.click(screen.getByRole('button', { name: 'Approve' }));
  await waitFor(() => expect(decideJoinRequest).toHaveBeenCalledTimes(2));
  await read.refuse(offline);
  expect(retry()).toBeInTheDocument();
  expect(members()).toHaveTextContent('Bob');
});
