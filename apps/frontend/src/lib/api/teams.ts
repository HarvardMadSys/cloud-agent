import { getJson, jsonRequest, requestJson, requestOk } from './request';

const TEAMS = '/v1/agent/teams';

type TeamRole = 'owner' | 'admin' | 'member';
type InvitationStatus = 'open' | 'claimed' | 'revoked' | 'expired';
type JoinRequestState = 'pending' | 'approved' | 'declined' | 'cancelled' | 'expired';

export interface Team {
  id: string;
  name: string;
  role: TeamRole;
  /**
   * Sent with a rename, transfer or delete, so that a stale page cannot overwrite a newer change.
   */
  revision: number;
  member_count: number;
}

export interface TeamPerson {
  user_id: string;
  /** The profile name, else the account email; may be empty. */
  display_name: string;
  email: string | null;
  avatar_data_url: string;
}

export interface TeamMember extends TeamPerson {
  role: TeamRole;
}

export interface TeamInvitation {
  id: string;
  status: InvitationStatus;
  created_at: string;
  expires_at: string;
  request_state: JoinRequestState | null;
}

interface CreatedInvitation {
  invitation: TeamInvitation;
  /** Only in the response that created the link; never retrievable again. */
  token: string | null;
}

export interface TeamJoinRequest extends TeamPerson {
  id: string;
  state: JoinRequestState;
  created_at: string;
  expires_at: string;
}

export interface OwnJoinRequest {
  id: string;
  team_id: string;
  team_name: string;
  inviter_display_name: string;
  state: JoinRequestState;
  created_at: string;
  expires_at: string;
}

function team(teamId: string, suffix = ''): string {
  return `${TEAMS}/${encodeURIComponent(teamId)}${suffix}`;
}

/** Resending the same request never creates a second team or link. */
export function newRequestKey(): string {
  return crypto.randomUUID();
}

export async function listTeams(signal?: AbortSignal): Promise<Team[]> {
  return (await getJson<{ teams: Team[] }>(TEAMS, signal)).teams;
}

export async function createTeam(name: string, requestKey: string): Promise<Team> {
  return requestJson(TEAMS, jsonRequest('POST', { name, request_key: requestKey }));
}

export async function renameTeam(current: Team, name: string): Promise<Team> {
  return requestJson(
    team(current.id),
    jsonRequest('PATCH', { name, expected_revision: current.revision }),
  );
}

export async function deleteTeam(current: Team): Promise<void> {
  const path = `${team(current.id)}?expected_revision=${current.revision}`;
  await requestOk(path, { method: 'DELETE' });
}

export async function listMembers(teamId: string, signal?: AbortSignal): Promise<TeamMember[]> {
  return (await getJson<{ members: TeamMember[] }>(team(teamId, '/members'), signal)).members;
}

export async function leaveTeam(teamId: string): Promise<void> {
  await requestOk(team(teamId, '/leave'), { method: 'POST' });
}

export async function removeMember(teamId: string, userId: string): Promise<void> {
  await requestOk(team(teamId, `/members/${encodeURIComponent(userId)}`), { method: 'DELETE' });
}

export async function transferOwnership(current: Team, userId: string): Promise<Team> {
  return requestJson(
    team(current.id, '/transfer-ownership'),
    jsonRequest('POST', { user_id: userId, expected_revision: current.revision }),
  );
}

export async function setTeamMemberRole(
  current: Team,
  userId: string,
  role: Exclude<TeamRole, 'owner'>,
): Promise<Team> {
  return requestJson(
    team(current.id, `/members/${encodeURIComponent(userId)}/role`),
    jsonRequest('PATCH', { role, expected_revision: current.revision }),
  );
}

export async function createInvitation(
  teamId: string,
  requestKey: string,
): Promise<CreatedInvitation> {
  return requestJson(
    team(teamId, '/invitations'),
    jsonRequest('POST', { request_key: requestKey }),
  );
}

export async function listInvitations(
  teamId: string,
  signal?: AbortSignal,
): Promise<TeamInvitation[]> {
  return (await getJson<{ invitations: TeamInvitation[] }>(team(teamId, '/invitations'), signal))
    .invitations;
}

export async function revokeInvitation(teamId: string, invitationId: string): Promise<void> {
  await requestOk(team(teamId, `/invitations/${encodeURIComponent(invitationId)}`), {
    method: 'DELETE',
  });
}

export async function listJoinRequests(
  teamId: string,
  signal?: AbortSignal,
): Promise<TeamJoinRequest[]> {
  return (await getJson<{ requests: TeamJoinRequest[] }>(team(teamId, '/join-requests'), signal))
    .requests;
}

export async function decideJoinRequest(
  teamId: string,
  requestId: string,
  approve: boolean,
): Promise<TeamJoinRequest> {
  return requestJson(
    team(teamId, `/join-requests/${encodeURIComponent(requestId)}/decision`),
    jsonRequest('POST', { approve }),
  );
}

export async function claimInvitation(token: string): Promise<OwnJoinRequest> {
  return requestJson('/v1/agent/team-invitations/claim', jsonRequest('POST', { token }));
}

export async function listOwnJoinRequests(signal?: AbortSignal): Promise<OwnJoinRequest[]> {
  return (await getJson<{ requests: OwnJoinRequest[] }>('/v1/agent/team-join-requests', signal))
    .requests;
}

/**
 * The token rides in the fragment, which browsers send to no server, so it never reaches logs or a
 * referrer.
 */
export function invitationLink(token: string): string {
  return `${window.location.origin}/teams/join#token=${encodeURIComponent(token)}`;
}
