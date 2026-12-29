// The colours of the Context page: what a request is made of, where its time goes and what its
// tokens cost.

export interface Swatch {
  bg: string;
  fill: string;
}

const swatch = (bg: string, fill: string): Swatch => ({ bg, fill });

/**
 * Content categories, by the server's keys. The steps were picked per theme with a script: every
 * two differ by an OKLab ΔE of at least 15, and neighbours by at least 8 to a reader with red-green
 * colour blindness. Change one, and measure the set again.
 */
export const PALETTE: Record<string, Swatch> = {
  system_prompt: swatch('bg-indigo-800 dark:bg-indigo-700', 'fill-indigo-800 dark:fill-indigo-700'),
  tool_schemas: swatch('bg-amber-500', 'fill-amber-500'),
  user: swatch('bg-emerald-600 dark:bg-green-500', 'fill-emerald-600 dark:fill-green-500'),
  inject: swatch('bg-orange-600', 'fill-orange-600'),
  skill: swatch('bg-lime-500 dark:bg-lime-300', 'fill-lime-500 dark:fill-lime-300'),
  summary: swatch('bg-rose-700 dark:bg-rose-700', 'fill-rose-700'),
  assistant: swatch('bg-fuchsia-400 dark:bg-pink-500', 'fill-fuchsia-400 dark:fill-pink-500'),
  reasoning: swatch('bg-purple-600 dark:bg-purple-500', 'fill-purple-600 dark:fill-purple-500'),
  tool_calls: swatch('bg-sky-500 dark:bg-sky-400', 'fill-sky-500 dark:fill-sky-400'),
  tool_results: swatch('bg-blue-600 dark:bg-blue-500', 'fill-blue-600 dark:fill-blue-500'),
  other: swatch('bg-slate-400 dark:bg-slate-500', 'fill-slate-400 dark:fill-slate-500'),
  /** A DNA column's earliest items, folded into one band by the server. */
  folded: swatch('bg-slate-300 dark:bg-slate-600', 'fill-slate-300 dark:fill-slate-600'),
};

/**
 * The part of a reported input that no record itemizes: hatched, with no size
 * and no category. The trend draws the same marks as an SVG pattern.
 */
export const HATCH =
  'bg-[repeating-linear-gradient(45deg,transparent_0_3px,rgb(148_163_184/0.6)_3px_5px)]';

export const TIMING_SWATCH: Record<string, Swatch> = {
  reasoning: PALETTE.reasoning,
  text: PALETTE.assistant,
  toolarg: PALETTE.tool_calls,
  tools: PALETTE.tool_results,
  unsplit: swatch('bg-slate-500 dark:bg-slate-400', 'fill-slate-500 dark:fill-slate-400'),
  // Start-up and wrap-up: Elapsed outside the recorded spans, lighter than their slices.
  overhead: swatch('bg-slate-300 dark:bg-slate-600', 'fill-slate-300 dark:fill-slate-600'),
};

/** What the input cost: one hue, stronger as a token costs more. The output is another thing. */
export const BILLING_SWATCH = {
  uncached: swatch('bg-teal-800 dark:bg-teal-200', 'fill-teal-800 dark:fill-teal-200'),
  cache_read: swatch('bg-teal-300 dark:bg-teal-800', 'fill-teal-300 dark:fill-teal-800'),
  cache_write: swatch('bg-teal-500', 'fill-teal-500'),
  output: swatch('bg-fuchsia-500', 'fill-fuchsia-500'),
};

/** Bar and dot colours: the dashboard's for the categories it has, others for the CLI's own. */
export const CATEGORY_COLOR: Record<string, string> = {
  system_prompt: PALETTE.system_prompt.bg,
  tool_definitions: PALETTE.tool_schemas.bg,
  mcp_tools: 'bg-yellow-400 dark:bg-yellow-600',
  instructions: 'bg-stone-600 dark:bg-stone-300',
  skills: PALETTE.skill.bg,
  agents: 'bg-emerald-300 dark:bg-emerald-600',
  injected: PALETTE.inject.bg,
  compaction_summary: PALETTE.summary.bg,
  turn_prompts: 'bg-green-800 dark:bg-green-800',
  platform_context: 'bg-rose-300 dark:bg-pink-200',
  user_messages: PALETTE.user.bg,
  assistant: PALETTE.assistant.bg,
  reasoning: PALETTE.reasoning.bg,
  tool_calls: PALETTE.tool_calls.bg,
  tool_results: PALETTE.tool_results.bg,
  messages: 'bg-slate-600 dark:bg-slate-300',
  other: PALETTE.other.bg,
};
