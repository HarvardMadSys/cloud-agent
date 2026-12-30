// The colours of the Context page: what a request is made of, where its time goes and what its
// tokens cost.

export interface Swatch {
  bg: string;
  fill: string;
}

const swatch = (bg: string, fill: string): Swatch => ({ bg, fill });

/**
 * Content categories, by the server's keys. A family of parts shares a hue: teal the reader, gold
 * the agent, blue its tools, plum what the platform adds, grey the fixed parts. Within a hue the
 * parts differ by lightness, and `dataPalette.test.ts` measures how far apart they stay, to a
 * reader with red-green colour blindness too.
 */
export const PALETTE: Record<string, Swatch> = {
  system_prompt: swatch('bg-context-system-prompt', 'fill-context-system-prompt'),
  tool_schemas: swatch('bg-context-tool-schemas', 'fill-context-tool-schemas'),
  user: swatch('bg-context-user', 'fill-context-user'),
  inject: swatch('bg-context-inject', 'fill-context-inject'),
  skill: swatch('bg-context-skill', 'fill-context-skill'),
  summary: swatch('bg-context-summary', 'fill-context-summary'),
  assistant: swatch('bg-context-assistant', 'fill-context-assistant'),
  reasoning: swatch('bg-context-reasoning', 'fill-context-reasoning'),
  tool_calls: swatch('bg-context-tool-calls', 'fill-context-tool-calls'),
  tool_results: swatch('bg-context-tool-results', 'fill-context-tool-results'),
  other: swatch('bg-context-other', 'fill-context-other'),
  /** A DNA column's earliest items, folded into one band by the server. */
  folded: swatch('bg-context-folded', 'fill-context-folded'),
};

/**
 * The part of a reported input that no record itemizes: hatched, with no size
 * and no category. The trend draws the same marks as an SVG pattern.
 */
export const HATCH =
  'bg-[repeating-linear-gradient(45deg,transparent_0_3px,rgb(var(--ui-data-idle))_3px_5px)]';
export const HATCH_FILL = 'fill-data-idle';

/** A compaction in the trend, in the colour of the summary it leaves. */
export const COMPACTION = { stroke: 'stroke-context-summary', fill: 'fill-context-summary' };

/** How long each request took, under the trend. */
export const DURATION = swatch('bg-data-idle', 'fill-data-idle');

/** Events that are about no kind of content. */
export const EVENT_MARK = {
  prune: 'bg-data-in-use',
  model_switch: 'bg-data-idle',
  mode: 'border border-muted bg-transparent',
};

export const TIMING_SWATCH: Record<string, Swatch> = {
  reasoning: PALETTE.reasoning,
  text: PALETTE.assistant,
  toolarg: PALETTE.tool_calls,
  tools: PALETTE.tool_results,
  unsplit: swatch('bg-data-lease', 'fill-data-lease'),
  // Start-up and wrap-up: Elapsed outside the recorded spans, lighter than their slices.
  overhead: PALETTE.folded,
};

/** The same as values, for a gradient: classes cannot be put into one. */
export const TIMING_CSS = {
  reasoning: 'rgb(var(--ui-context-reasoning))',
  text: 'rgb(var(--ui-context-assistant))',
  toolarg: 'rgb(var(--ui-context-tool-calls))',
  tools: 'rgb(var(--ui-context-tool-results))',
  unsplit: 'rgb(var(--ui-data-lease))',
};

/** What the input cost: one hue, stronger as a token costs more. The output is another thing. */
export const BILLING_SWATCH = {
  uncached: swatch('bg-ramp-7', 'fill-ramp-7'),
  cache_read: swatch('bg-ramp-3', 'fill-ramp-3'),
  cache_write: swatch('bg-ramp-5', 'fill-ramp-5'),
  output: PALETTE.reasoning,
};

/** Bar and dot colours: the dashboard's for the categories it has, others for the CLI's own. */
export const CATEGORY_COLOR: Record<string, string> = {
  system_prompt: PALETTE.system_prompt.bg,
  tool_definitions: PALETTE.tool_schemas.bg,
  mcp_tools: 'bg-context-mcp-tools',
  instructions: 'bg-context-instructions',
  skills: PALETTE.skill.bg,
  agents: 'bg-context-agents',
  injected: PALETTE.inject.bg,
  compaction_summary: PALETTE.summary.bg,
  turn_prompts: 'bg-context-turn-prompts',
  platform_context: 'bg-context-platform-context',
  user_messages: PALETTE.user.bg,
  assistant: PALETTE.assistant.bg,
  reasoning: PALETTE.reasoning.bg,
  tool_calls: PALETTE.tool_calls.bg,
  tool_results: PALETTE.tool_results.bg,
  messages: 'bg-context-messages',
  other: PALETTE.other.bg,
};
