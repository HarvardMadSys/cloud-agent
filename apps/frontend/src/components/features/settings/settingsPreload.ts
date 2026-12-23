// Reads what each settings page opens with before it is opened. The sidebar loads this file once
// Settings is on screen (`usePreloadedSettings.ts`), so the pages of the tasks do not download it.

import { mcpServers } from '@/components/features/agents/mcp/keptMcpConnections';
import { getAgentConfig } from '@/lib/api/agents';
import { listKeptModels, listModelConnections } from '@/lib/api/modelConnections';
import { listSkills } from '@/lib/api/skills';
import { keptRead } from '@/lib/query/keptRead';
import {
  FIRST_USAGE_RANGE,
  authOptions,
  environments,
  integrations,
  keptSignIns,
  manages,
  memoryProjects,
  memoryScope,
  ownAccount,
  ownTeams,
  sshServers,
  teamDetails,
  usageContainers,
  usageResources,
  usageTokens,
} from './settingsReads';

// Kept by hooks of their own (`useAgentConfig`, `useSkillLibrary`, `lastModelAnswers.ts`), whose
// answers these put there.
const agentConfig = keptRead('agent-config', () => getAgentConfig());
const skills = keptRead('skills', () => listSkills());
const modelConnections = keptRead('model-connections', () => listModelConnections());
const keptModels = keptRead('kept-models', (signal) => listKeptModels(signal));

type Preload = (account: string) => Promise<unknown>;

/**
 * In the order of the pages' links, the slow ones last. Not the context insights: they are the
 * heaviest read, and stand below what the Usage page opens on.
 */
const PRELOADS: Preload[] = [
  (account) => ownAccount.preload(account),
  (account) => authOptions.preload(account),
  (account) => agentConfig.preload(account),
  (account) => modelConnections.preload(account),
  (account) => keptModels.preload(account),
  (account) => keptSignIns.preload(account),
  (account) => memoryScope.preload(account, null),
  async (account) => {
    const [first] = (await memoryProjects.preload(account)) ?? [];
    if (first) await memoryScope.preload(account, first);
  },
  (account) => mcpServers.preload(account),
  (account) => skills.preload(account),
  (account) => sshServers.preload(account),
  (account) => environments.preload(account),
  async (account) => {
    // The page opens the details of a team that is the only one.
    const { teams } = (await ownTeams.preload(account)) ?? { teams: [] };
    if (teams.length === 1) await teamDetails.preload(account, teams[0].id, manages(teams[0]));
  },
  (account) => usageContainers.preload(account),
  (account) => usageTokens.preload(account, FIRST_USAGE_RANGE),
  (account) => usageResources.preload(account, FIRST_USAGE_RANGE),
  (account) => integrations.preload(account),
];

/** Half of what a browser opens to one server over HTTP/1.1, so a page's own reads never queue. */
const AT_ONCE = 3;

/**
 * Reads what the account's settings pages open with and is not kept yet. The function returned
 * sends no more; what is under way ends.
 */
export function preloadSettings(account: string): () => void {
  let stopped = false;
  const waiting = [...PRELOADS];
  const work = async () => {
    while (!stopped && waiting.length) await waiting.shift()?.(account);
  };
  for (let line = 0; line < AT_ONCE; line += 1) void work();
  return () => {
    stopped = true;
  };
}
