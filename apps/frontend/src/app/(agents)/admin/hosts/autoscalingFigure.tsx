import { StatusText } from '@/components/ui/StatusText';
import type { CloudLabAutoscalingSnapshot } from '@/lib/api/compute';

import type { Shown } from '../Figure';
import { countOf } from '../shared';
import { mostOf, poolReasons, poolState } from './autoscalingWords';

/**
 * "3 servers, 6 at most": those that are there or on their way. The drawer names the others, which
 * failed.
 */
function heldServers(pool: CloudLabAutoscalingSnapshot): string | undefined {
  const held = pool.members.filter(
    ({ state, given_up: failed }) => !failed && !['released', 'blocked'].includes(state),
  );
  const servers = countOf(held.length, 'server', 'servers');
  if (pool.policy.enabled) return `${servers}, ${mostOf(pool)} at most`;
  return held.length > 0 ? servers : undefined;
}

/**
 * Auto-scaling as one figure: off, on with the servers it holds, what it is doing, or why it adds
 * none. The whole reason shows under the pointer, and in what the figure opens.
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
    title: poolReasons(pool).join(' ') || undefined,
  };
}
