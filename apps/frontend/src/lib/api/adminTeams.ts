import { getJson } from './request';

/** Someone a team page names: their profile name, else their account email. */
export interface AdminTeamPerson {
  user_id: string;
  display_name: string;
  /** Read per request; null when it could not be read. */
  email: string | null;
  avatar_data_url: string;
}

/**
 * Whether an account may use Agent now and, when it may not, why: its own
 * state first, then access withdrawn, then anything else (an application not
 * approved, an identity not verified).
 */
export type AccountStanding = 'active' | 'suspended' | 'deleted' | 'access_withdrawn' | 'no_access';

export interface AdminTeamSummary {
  id: string;
  name: string;
  state: 'active' | 'deleted';
  owner: AdminTeamPerson;
  /** The owner's account's standing; null when it could not be read. */
  owner_standing: AccountStanding | null;
  member_count: number;
  /** Active admins, not counting the owner. */
  admin_count: number;
  /** Join requests waiting for a decision. */
  pending_request_count: number;
  created_at: string;
  deleted_at: string | null;
}

interface AdminTeamsPage {
  teams: AdminTeamSummary[];
  /** The last team on this page; pass it as `before` for the next, or null when none follow. */
  next_before: string | null;
}

export interface AdminTeamMember extends AdminTeamPerson {
  role: 'owner' | 'admin' | 'member';
  state: 'active' | 'left' | 'removed';
  /** An active member's account's standing; null for one who left or was removed, or not read. */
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
  /** Everyone who left or was removed, including those `members` leaves out. */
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
 * Teams newest first; `q` matches part of a name, a team id, or a member's user id.
 * `before` is the last team a previous page showed: the page starts after it, so
 * teams created or deleted in the meantime neither repeat nor go missing.
 */
export function listAdminTeams(
  filters: { q?: string; state?: AdminTeamStateFilter; before?: string | null },
  signal?: AbortSignal,
): Promise<AdminTeamsPage> {
  const params = new URLSearchParams();
  if (filters.q?.trim()) params.set('q', filters.q.trim());
  if (filters.state) params.set('state', filters.state);
  if (filters.before) params.set('before', filters.before);
  return getJson(`/admin/agent/teams${params.size ? `?${params}` : ''}`, signal);
}

export function getAdminTeam(teamId: string, signal?: AbortSignal): Promise<AdminTeamDetail> {
  return getJson(`/admin/agent/teams/${encodeURIComponent(teamId)}`, signal);
}

export function listAdminTeamAudit(
  teamId: string,
  before: number | null,
  signal?: AbortSignal,
): Promise<AdminTeamAuditPage> {
  const suffix = before === null ? '' : `?before=${before}`;
  return getJson(`/admin/agent/teams/${encodeURIComponent(teamId)}/audit-events${suffix}`, signal);
}

/** What an admin page calls someone who has no name: never their bare id. */
export const UNNAMED_PERSON = 'Unnamed user';

/**
 * Someone's own name, or null when they have none. The server fills
 * `display_name` with the email of a person without a profile name.
 */
export function personName(person: AdminTeamPerson): string | null {
  const name = person.display_name.trim();
  return name && name !== person.email ? name : null;
}

/**
 * Someone in a sentence: their name, else their email, else Unnamed user with
 * the short id the audit log uses, so two such people read differently.
 */
export function personLabel(person: AdminTeamPerson): string {
  const id = person.user_id;
  const short = id.length > 10 ? `${id.slice(0, 8)}…` : id;
  return personName(person) ?? (person.email || `${UNNAMED_PERSON} (${short})`);
}
