import type { cancelAgentJob } from '@/lib/api/agents';

/** What the server answers a Stop: the turn runs until its host has ended it. */
export function stopAnswer(id: string): Awaited<ReturnType<typeof cancelAgentJob>> {
  return { id, state: 'running', cancel_requested: true };
}
