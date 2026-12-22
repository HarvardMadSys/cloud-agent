import { shortId } from '@/lib/shortId';

import { getJson, withQuery } from './request';

export interface AdminTeamPerson {
  user_id: string;
  display_name: string;
  email: string | null;
  avatar_data_url: string;
}

/**
 * Why an account may not use Agent now: its own state first, then access withdrawn, then the rest.
 */
export type AccountStanding = 'active' | 'suspended' | 'deleted' | 'access_withdrawn' | 'no_access';

export interface AdminTeamSummary {
  id: string;
  name: string;
  state: 'active' | 'deleted';
  owner: AdminTeamPerson;
  /** Null when it could not be read. */
  owner_standing: AccountStanding | null;
  member_count: number;
  admin_count: number;
  pending_request_count: number;
  created_at: string;
  deleted_at: string | null;
}

interface AdminTeamsPage {
  teams: AdminTeamSummary[];
  next_before: string | null;
}

export interface AdminTeamMember extends AdminTeamPerson {
  role: 'owner' | 'admin' | 'member';
  state: 'active' | 'left' | 'removed';
  /** Null for one who left or was removed, or not read. */
  standing: AccountStanding | null;
  joined_at: string;
  departed_at: string | null;
}

interface AdminTeamJoinRequest extends AdminTeamPerson {
  id: string;
  state: string;
  created_at: string;
  expires_at: string;
}

export interface AdminTeamDetail {
  team: AdminTeamSummary;
  /** Every active member, and only the latest of those who left or were removed. */
  members: AdminTeamMember[];
  join_requests: AdminTeamJoinRequest[];
  invitations: { open: number; expired: number; claimed: number; revoked: number };
  /** Includes those that `members` leaves out. */
  departed_member_count: number;
}

export interface AdminTeamAuditEvent {
  id: number;
  action: string;
  actor: AdminTeamPerson;
  target_user: AdminTeamPerson | null;
  target_id: string | null;
  created_at: string;
}

interface AdminTeamAuditPage {
  events: AdminTeamAuditEvent[];
  next_before: number | null;
}

export type AdminTeamStateFilter = 'active' | 'deleted' | 'all';

/**
 * `q` matches a name, a team id or a member's user id. `before` is the last team shown, so that
 * teams created or deleted meanwhile neither repeat nor go missing.
 */
export function listAdminTeams(
  filters: { q?: string; state?: AdminTeamStateFilter; before?: string | null },
  signal?: AbortSignal,
): Promise<AdminTeamsPage> {
  return getJson(withQuery('/admin/agent/teams', { ...filters, q: filters.q?.trim() }), signal);
}

export function getAdminTeam(teamId: string, signal?: AbortSignal): Promise<AdminTeamDetail> {
  return getJson(`/admin/agent/teams/${encodeURIComponent(teamId)}`, signal);
}

export function listAdminTeamAudit(
  teamId: string,
  before: number | null,
  signal?: AbortSignal,
): Promise<AdminTeamAuditPage> {
  const path = `/admin/agent/teams/${encodeURIComponent(teamId)}/audit-events`;
  return getJson(withQuery(path, { before }), signal);
}

const UNNAMED_PERSON = 'Unnamed user';

/** Null when they have none: the server fills `display_name` with the email of such a person. */
export function personName(person: AdminTeamPerson): string | null {
  const name = person.display_name.trim();
  return name && name !== person.email ? name : null;
}

/**
 * A name, an email, or Unnamed user with the end of the id, so that two such people read
 * differently.
 */
export function personLabel(person: AdminTeamPerson): string {
  return personName(person) ?? (person.email || `${UNNAMED_PERSON} (${shortId(person.user_id)})`);
}
