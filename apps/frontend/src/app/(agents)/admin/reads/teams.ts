import {
  getAdminTeam,
  listAdminTeamAudit,
  listAdminTeams,
  type AdminTeamAuditEvent,
  type AdminTeamDetail,
  type AdminTeamStateFilter,
} from '@/lib/api/adminTeams';

import { namesRead } from '../accountNames';
import { adminKept } from '../adminKept';
import { orNone } from './orNone';

/** `read_at`, here and below, says how old an answer is once a later read fails. */
export const teams = adminKept('teams', async (signal, q: string, state: AdminTeamStateFilter) => {
  const page = await listAdminTeams({ q, state, before: null }, signal);
  return {
    teams: page.teams,
    next_cursor: page.next_before,
    read_at: Date.now(),
  };
});
/** A team with the newest of its history. `detail` is null where there is no such team. */
export interface TeamRead {
  detail: AdminTeamDetail | null;
  events: AdminTeamAuditEvent[];
  next_cursor: number | null;
  read_at: number;
}
export const team = adminKept('team', async (signal, id: string): Promise<TeamRead> => {
  const [detail, audit] = await Promise.all([
    orNone(getAdminTeam(id, signal), null),
    orNone(listAdminTeamAudit(id, null, signal), {
      events: [],
      next_before: null,
    }),
  ]);
  await namesRead([detail?.team.owner.user_id]);
  return {
    detail,
    events: audit.events,
    next_cursor: audit.next_before,
    read_at: Date.now(),
  };
});
