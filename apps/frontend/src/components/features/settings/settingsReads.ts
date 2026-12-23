// What the settings pages read. A page shows the last answer the account got at once and reads
// again behind it, so moving between the pages waits for the server at most once. Opening Settings
// reads the pages' first answers ahead (`settingsPreload.ts`).

import { getAgentIntegrations } from '@/lib/api/agents';
import { getMemories, getMemoryProjects } from '@/lib/api/agentMemory';
import { getAuthOptions } from '@/lib/api/accounts';
import { getOwnAccount } from '@/lib/api/accountSelf';
import { listEnvironments } from '@/lib/api/environments';
import {
  getContextInsights,
  getOwnerContainers,
  getOwnerResources,
  getOwnerTokens,
  type UsageRangePreset,
} from '@/lib/api/ownerUsage';
import { listSshServers } from '@/lib/api/sshServers';
import { listKeptSignIns } from '@/lib/api/subscriptionLogins';
import {
  listInvitations,
  listJoinRequests,
  listMembers,
  listOwnJoinRequests,
  listTeams,
} from '@/lib/api/teams';
import { keptRead } from '@/lib/query/keptRead';
import { NO_FILTERS } from './contextInsightsPresent';

export const ownAccount = keptRead('own-account', () => getOwnAccount());
export const authOptions = keptRead('auth-options', (signal) => getAuthOptions(signal));

/** `repo` null for the memories of every project. */
export const memoryScope = keptRead('memory-scope', (signal, repo: string | null) =>
  getMemories(repo, signal),
);
export const memoryProjects = keptRead('memory-projects', (signal) => getMemoryProjects(signal));

export const integrations = keptRead('integrations', () => getAgentIntegrations());
export const sshServers = keptRead('ssh-servers', () => listSshServers());
export const environments = keptRead('environments', () => listEnvironments());
export const keptSignIns = keptRead('kept-sign-ins', (signal) => listKeptSignIns(signal));

export const ownTeams = keptRead('own-teams', async (signal) => {
  const [teams, requests] = await Promise.all([listTeams(signal), listOwnJoinRequests(signal)]);
  return { teams, requests };
});
/** Whether the account runs the team. */
export const manages = ({ role }: { role: string }) => role === 'owner' || role === 'admin';
/** `manager`: only a team's owner and admins may read who asked to join and its invitations. */
export const teamDetails = keptRead(
  'team-details',
  async (signal, teamId: string, manager: boolean) => {
    const [members, requests, invitations] = await Promise.all([
      listMembers(teamId, signal),
      manager ? listJoinRequests(teamId, signal) : [],
      manager ? listInvitations(teamId, signal) : [],
    ]);
    return { members, requests, invitations };
  },
);

/** How many rows a list of the Usage page starts with. */
export const CONTAINERS_PAGE = 50;
export const INSIGHTS_PAGE = 25;
/** The range the Usage page opens with. */
export const FIRST_USAGE_RANGE: UsageRangePreset = '7d';
export const usageContainers = keptRead('usage-containers', () =>
  getOwnerContainers({ limit: CONTAINERS_PAGE }),
);
export const usageTokens = keptRead('usage-tokens', (signal, range: UsageRangePreset) =>
  getOwnerTokens(range, signal),
);
export const usageResources = keptRead('usage-resources', (signal, range: UsageRangePreset) =>
  getOwnerResources(range, signal),
);
/** The first page of a range as the section opens: the newest first, nothing filtered. */
export const usageInsights = keptRead('usage-insights', (signal, range: UsageRangePreset) =>
  getContextInsights({ range, sort: 'recent', filters: NO_FILTERS, limit: INSIGHTS_PAGE, signal }),
);
