import type { ApiSchemas } from './generated';
import { getJson, jsonRequest, requestJson, requestOk } from './request';

const TEAMS = '/v1/agent/teams';

type TeamRole = ApiSchemas['TeamResponse']['role'];

/** `revision` goes with a rename, transfer or delete: a stale page cannot overwrite a newer one. */
export type Team = ApiSchemas['TeamResponse'];

/** `display_name` is the profile name, else the account email; may be empty. */
export type TeamPerson = ApiSchemas['TeamPerson'];

export type TeamMember = ApiSchemas['TeamMemberResponse'];

export type TeamInvitation = ApiSchemas['InvitationResponse'];

/** `token` is only in the response that created the link; never retrievable again. */
type CreatedInvitation = ApiSchemas['InvitationCreatedResponse'];

export type TeamJoinRequest = ApiSchemas['JoinRequestResponse'];

export type OwnJoinRequest = ApiSchemas['OwnJoinRequestResponse'];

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
