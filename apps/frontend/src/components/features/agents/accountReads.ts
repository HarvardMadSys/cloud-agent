// What an account has, as its settings pages read it. A page shows the last answer the account got
// at once and reads again behind it, so moving between the pages waits for the server at most once.
// Opening Settings reads the pages' first answers ahead (`features/settings/settingsPreload.ts`).

import { getAgentIntegrations } from '@/lib/api/agents';
import { getMemories, getMemoryProjects } from '@/lib/api/agentMemory';
import { getAuthOptions } from '@/lib/api/accounts';
import { getOwnAccount, getProviderModels } from '@/lib/api/accountSelf';
import { listEnvironments } from '@/lib/api/environments';
import { listSshServers } from '@/lib/api/sshServers';
import {
  listInvitations,
  listJoinRequests,
  listMembers,
  listOwnJoinRequests,
  listTeams,
} from '@/lib/api/teams';
import { keptRead } from '@/lib/query/keptRead';

export const ownAccount = keptRead('own-account', () => getOwnAccount());
/** Whether the linked provider account serves the owner's models. */
export const providerModels = keptRead('provider-models', (signal) => getProviderModels(signal));
export const authOptions = keptRead('auth-options', (signal) => getAuthOptions(signal));

/** `repo` null for the memories of every project. */
export const memoryScope = keptRead('memory-scope', (signal, repo: string | null) =>
  getMemories(repo, signal),
);
export const memoryProjects = keptRead('memory-projects', (signal) => getMemoryProjects(signal));

export const integrations = keptRead('integrations', () => getAgentIntegrations());
export const sshServers = keptRead('ssh-servers', () => listSshServers());
export const environments = keptRead('environments', () => listEnvironments());
export { subscriptionState } from './subscriptionState';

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
