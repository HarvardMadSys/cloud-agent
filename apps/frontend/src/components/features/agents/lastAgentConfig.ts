import type { AgentConfigApi } from '@/lib/api/agents';
import { appQueryClient } from '@/lib/query/appQueryClient';

/** Where `useAgentConfig` keeps its answer. Apart from the hook, for what every page loads. */
export const agentConfigKey = (account: string | undefined) => ['agent-config', account ?? null];

/** The last answer read for `useAgentConfig`, or null. */
export const lastAgentConfig = (account: string): AgentConfigApi | null =>
  appQueryClient.getQueryData<AgentConfigApi>(agentConfigKey(account)) ?? null;

/** After a change to what `/config` says, such as a disconnected GitHub account. */
export const forgetAgentConfig = (account: string | undefined) =>
  appQueryClient.removeQueries({ queryKey: agentConfigKey(account), exact: true });
