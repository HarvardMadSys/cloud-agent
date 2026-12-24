import { shortId } from '@/lib/shortId';

import type { ApiSchemas } from './generated';
import { getJson, withQuery } from './request';

export type AdminTeamPerson = ApiSchemas['TeamPerson'];

/**
 * Why an account may not use Agent now: its own state first, then access withdrawn, then the rest.
 */
export type AccountStanding = NonNullable<AdminTeamMember['standing']>;

export type AdminTeamSummary = ApiSchemas['AdminTeamSummary'];

type AdminTeamsPage = ApiSchemas['AdminTeamListResponse'];

export type AdminTeamMember = ApiSchemas['AdminTeamMember'];

export type AdminTeamDetail = ApiSchemas['AdminTeamDetailResponse'];

export type AdminTeamAuditEvent = ApiSchemas['AdminTeamAuditEvent'];

type AdminTeamAuditPage = ApiSchemas['AdminTeamAuditListResponse'];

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
