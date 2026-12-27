import type { AgentConfigApi } from '@/lib/api/agents';

/** Whether the agent can work toward a goal. True until /config answers: nothing says otherwise. */
export function takesGoals(
  config: Pick<AgentConfigApi, 'goal_runtimes'> | null | undefined,
  runtime: string | null | undefined,
): boolean {
  return !runtime || config?.goal_runtimes.includes(runtime) !== false;
}
