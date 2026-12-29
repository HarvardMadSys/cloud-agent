import { StatusText } from '@/components/ui/StatusText';
import type { CloudLabAutoscalingSnapshot } from '@/lib/api/compute';

import type { Shown } from '../Figure';
import { mostOf, poolReason, poolState } from './autoscalingWords';

/** "3 added, 6 at most": what the pool has, without a server that is still being added. */
function heldServers(pool: CloudLabAutoscalingSnapshot): string | undefined {
  const held = pool.members.filter(({ state }) => !['released', 'provisioning'].includes(state));
  if (pool.policy.enabled) return `${held.length} added, ${mostOf(pool)} at most`;
  return held.length > 0 ? `${held.length} added` : undefined;
}

/**
 * Auto-scaling as one figure: off, on with the servers it holds, what it is doing, or why it adds
 * none. The controller's own sentence shows under the pointer, and in what the figure opens.
 */
export function autoscalingFigure(pool: CloudLabAutoscalingSnapshot): Shown {
  const { tone, state, why } = poolState(pool);
  return {
    words: true,
    value: (
      <StatusText tone={tone}>
        <span className="[button:hover_&]:underline">{state}</span>
      </StatusText>
    ),
    note: why ?? heldServers(pool),
    title: poolReason(pool),
  };
}
