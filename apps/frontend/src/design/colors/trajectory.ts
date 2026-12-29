import type { TrajectoryLane } from '@/components/features/agents/trajectory/trajectory';
import type { TrajectoryStep } from '@/components/features/agents/trajectory/trajectorySteps';

/**
 * The lanes' tones, for every drawing of them: the colours the list's rows name their steps in
 * (`ACTOR_INK`). Red is left for a failed step alone.
 */
export const LANE_TONE: Record<TrajectoryLane, string> = {
  input: 'bg-sky-400',
  model: 'bg-violet-400',
  tools: 'bg-amber-400',
  other: 'bg-gray-300 dark:bg-gray-600',
};

/** The swatch beside a time breakdown number: the lane its time is spent on. */
export const TIME_SWATCH = { tools: LANE_TONE.tools, other: LANE_TONE.model } as const;

/**
 * Each clears AA on the page and on a hovered row, which amber-700 does not: a tool's name is
 * orange-700.
 */
export const ACTOR_INK: Record<TrajectoryStep['actor'], string> = {
  user: 'text-sky-700 dark:text-sky-400',
  assistant: 'text-violet-700 dark:text-violet-400',
  tool: 'text-orange-700 dark:text-amber-400',
  system: 'text-muted',
  runtime: 'text-muted',
  workspace: 'text-muted',
};

export const TOOL_INK = ACTOR_INK.tool;
