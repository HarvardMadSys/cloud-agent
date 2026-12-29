import {
  getAdminTeam,
  listAdminTeamAudit,
  listAdminTeams,
  type AdminTeamAuditEvent,
  type AdminTeamDetail,
  type AdminTeamStateFilter,
} from '@/lib/api/adminTeams';

import { adminKept } from '../adminKept';
import { orNone } from './orNone';

export const teams = adminKept('teams', async (signal, q: string, state: AdminTeamStateFilter) => {
  const page = await listAdminTeams({ q, state, before: null }, signal);
  // `read_at` says how old the rows are once a later read fails.
  return { teams: page.teams, next_cursor: page.next_before, read_at: Date.now() };
});
/** A team with the newest of its history. `detail` is null where there is no such team. */
export interface TeamRead {
  detail: AdminTeamDetail | null;
  events: AdminTeamAuditEvent[];
  next_cursor: number | null;
}
export const team = adminKept('team', async (signal, id: string): Promise<TeamRead> => {
  const [detail, audit] = await Promise.all([
    orNone(getAdminTeam(id, signal), null),
    orNone(listAdminTeamAudit(id, null, signal), { events: [], next_before: null }),
  ]);
  return { detail, events: audit.events, next_cursor: audit.next_before };
});
