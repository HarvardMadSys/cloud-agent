import { getAgentGoal, setAgentGoal } from '@/lib/api/agents';
import { APIError } from '@/lib/utils/errors';

export function isGoalRevisionConflict(cause: unknown): boolean {
  return cause instanceof APIError && cause.code === 'goal_revision_conflict';
}

/**
 * Write the goal, proving the revision it was read at. `max_rounds` is left out on purpose: the
 * server then keeps the bound, and only an explicit `null` lifts it. With no goal read yet, one is
 * read first, because a write without a revision overwrites an edit made in another tab.
 */
export async function writeGoal(
  threadId: string,
  objective: string,
  knownRevision?: number,
): Promise<void> {
  const revision = knownRevision ?? (await getAgentGoal(threadId)).revision;
  await setAgentGoal(threadId, { goal: { objective }, revision });
}
