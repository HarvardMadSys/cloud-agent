/**
 * The lanes' tones, for every drawing of them: the colours the list's rows name their steps in
 * (`ACTOR_INK`), and the hues of the same parts in Context. The error colour is left for a failed
 * step alone.
 */
export const LANE_TONE = {
  input: 'bg-context-user',
  model: 'bg-context-reasoning',
  tools: 'bg-context-tool-results',
  other: 'bg-gray-300 dark:bg-gray-600',
} as const;

/** The swatch beside a time breakdown number: the lane its time is spent on. */
export const TIME_SWATCH = { tools: LANE_TONE.tools, other: LANE_TONE.model } as const;

/** Each clears AA on the page and on a hovered row. */
export const ACTOR_INK = {
  user: 'text-hue-teal',
  assistant: 'text-hue-gold',
  tool: 'text-status-info',
  system: 'text-muted',
  runtime: 'text-muted',
  workspace: 'text-muted',
} as const;

export const TOOL_INK = ACTOR_INK.tool;

/** The badge of a message sent while a turn ran: the reader's hue. */
export const STEER_CHIP = 'bg-hue-teal-tint text-hue-teal';

/** A subagent's icon and name, and the rule beside what it did. */
export const SUBAGENT_INK = 'text-hue-plum';
export const SUBAGENT_RULE = 'border-hue-plum/30';
