'use client';

import { useQuery, type UseQueryResult } from '@tanstack/react-query';
import { useSignedInAccount } from '@/components/providers/AuthProvider';
import { getAgentConfig, type AgentConfigApi } from '@/lib/api/agents';
import { appQueryClient } from '@/lib/query/appQueryClient';
import { agentConfigKey } from './lastAgentConfig';

/**
 * What this deployment accepts (`/config`), read once for every view that
 * mounts together and kept for the next. A view that needs GitHub asked again
 * for the owner's repositories still calls `getAgentConfig({ fresh: true })`.
 */
export function useAgentConfig(): UseQueryResult<AgentConfigApi> {
  const account = useSignedInAccount();
  return useQuery(
    { queryKey: agentConfigKey(account), queryFn: () => getAgentConfig() },
    appQueryClient,
  );
}
