// One palette for every Context surface: the Token Stats ring, the trend's
// areas, the window card's bar, the browser's accordion and the events' dots.
// The structure follows bowenliang123/dsh-context `src/client/categories.ts`
// (`CATS`, Apache-2.0, commit 32982aa6aa2c70fbda6b81281de98a72ea625001); keys
// and colours are ours.

import type { TranslationKey } from '@/lib/i18n/translate';

interface Swatch {
  bg: string;
  fill: string;
  stroke: string;
}

const swatch = (bg: string, fill: string, stroke: string): Swatch => ({ bg, fill, stroke });

/**
 * Content categories, by the keys the server uses. No other kind of number on
 * the Context tab takes one of these hues. The steps were picked per theme with
 * a script, so that every two differ (OKLab ΔE at least 14) and those drawn next
 * to each other also differ to a reader with red-green colour blindness (at
 * least 8). Change one, and measure the set again.
 */
export const PALETTE: Record<string, Swatch> = {
  system_prompt: swatch(
    'bg-indigo-500 dark:bg-indigo-400',
    'fill-indigo-500 dark:fill-indigo-400',
    'stroke-indigo-500 dark:stroke-indigo-400',
  ),
  tool_schemas: swatch(
    'bg-amber-600 dark:bg-amber-300',
    'fill-amber-600 dark:fill-amber-300',
    'stroke-amber-600 dark:stroke-amber-300',
  ),
  user: swatch(
    'bg-green-500 dark:bg-green-700',
    'fill-green-500 dark:fill-green-700',
    'stroke-green-500 dark:stroke-green-700',
  ),
  inject: swatch('bg-pink-400', 'fill-pink-400', 'stroke-pink-400'),
  skill: swatch(
    'bg-orange-800 dark:bg-orange-400',
    'fill-orange-800 dark:fill-orange-400',
    'stroke-orange-800 dark:stroke-orange-400',
  ),
  summary: swatch(
    'bg-rose-600 dark:bg-rose-600',
    'fill-rose-600 dark:fill-rose-600',
    'stroke-rose-600 dark:stroke-rose-600',
  ),
  assistant: swatch(
    'bg-blue-400 dark:bg-blue-700',
    'fill-blue-400 dark:fill-blue-700',
    'stroke-blue-400 dark:stroke-blue-700',
  ),
  reasoning: swatch(
    'bg-violet-800 dark:bg-violet-300',
    'fill-violet-800 dark:fill-violet-300',
    'stroke-violet-800 dark:stroke-violet-300',
  ),
  tool_calls: swatch(
    'bg-cyan-800 dark:bg-cyan-700',
    'fill-cyan-800 dark:fill-cyan-700',
    'stroke-cyan-800 dark:stroke-cyan-700',
  ),
  tool_results: swatch(
    'bg-teal-600 dark:bg-teal-300',
    'fill-teal-600 dark:fill-teal-300',
    'stroke-teal-600 dark:stroke-teal-300',
  ),
  other: swatch(
    'bg-slate-400 dark:bg-slate-500',
    'fill-slate-400 dark:fill-slate-500',
    'stroke-slate-400 dark:stroke-slate-500',
  ),
  /** A DNA column's earliest items, folded into one band by the server. */
  folded: swatch(
    'bg-slate-300 dark:bg-slate-600',
    'fill-slate-300 dark:fill-slate-600',
    'stroke-slate-300 dark:stroke-slate-600',
  ),
};

/**
 * The part of a reported input that no record itemizes: hatched, with no size
 * and no category. The trend draws the same marks as an SVG pattern.
 */
export const HATCH =
  'bg-[repeating-linear-gradient(45deg,transparent_0_3px,rgb(148_163_184/0.6)_3px_5px)]';

/** The reconstruction's (and Insights') category names, as the dashboard keys them. */
const RECONSTRUCTED_KEY: Record<string, string> = {
  user_messages: 'user',
  turn_prompts: 'user',
  injected: 'inject',
  platform_context: 'inject',
  skills: 'skill',
  compaction_summary: 'summary',
  assistant: 'assistant',
  reasoning: 'reasoning',
  tool_calls: 'tool_calls',
  tool_results: 'tool_results',
  system_prompt: 'system_prompt',
  tool_definitions: 'tool_schemas',
};

const CATEGORY_LABEL: Record<string, TranslationKey> = {
  system_prompt: 'dashboard.cat.system_prompt',
  tool_schemas: 'dashboard.cat.tool_schemas',
  user: 'dashboard.cat.user',
  inject: 'dashboard.cat.inject',
  skill: 'dashboard.cat.skill',
  summary: 'dashboard.cat.summary',
  assistant: 'dashboard.cat.assistant',
  reasoning: 'dashboard.cat.reasoning',
  tool_calls: 'dashboard.cat.tool_calls',
  tool_results: 'dashboard.cat.tool_results',
  other: 'dashboard.cat.other',
  folded: 'dashboard.cat.folded',
};

export function swatchOf(key: string): Swatch {
  return PALETTE[RECONSTRUCTED_KEY[key] ?? key] ?? PALETTE.other;
}

export function labelOf(key: string): TranslationKey {
  return CATEGORY_LABEL[RECONSTRUCTED_KEY[key] ?? key] ?? CATEGORY_LABEL.other;
}

/** Timing kinds: what a content category names keeps its colour here. */
export const TIMING_SWATCH: Record<string, Swatch> = {
  reasoning: PALETTE.reasoning,
  text: PALETTE.assistant,
  toolarg: PALETTE.tool_calls,
  tools: PALETTE.tool_results,
  unsplit: swatch(
    'bg-slate-500 dark:bg-slate-400',
    'fill-slate-500 dark:fill-slate-400',
    'stroke-slate-500 dark:stroke-slate-400',
  ),
  // Start-up and wrap-up: Elapsed outside the recorded spans, lighter than their slices.
  overhead: swatch(
    'bg-slate-300 dark:bg-slate-600',
    'fill-slate-300 dark:fill-slate-600',
    'stroke-slate-300 dark:stroke-slate-600',
  ),
};

/** How the reported tokens were billed: one hue for the input's parts, another for the output. */
export const BILLING_SWATCH = {
  uncached: swatch(
    'bg-lime-700 dark:bg-lime-200',
    'fill-lime-700 dark:fill-lime-200',
    'stroke-lime-700 dark:stroke-lime-200',
  ),
  cache_read: swatch(
    'bg-lime-300 dark:bg-lime-800',
    'fill-lime-300 dark:fill-lime-800',
    'stroke-lime-300 dark:stroke-lime-800',
  ),
  cache_write: swatch('bg-lime-500', 'fill-lime-500', 'stroke-lime-500'),
  output: swatch(
    'bg-fuchsia-600 dark:bg-fuchsia-500',
    'fill-fuchsia-600 dark:fill-fuchsia-500',
    'stroke-fuchsia-600 dark:stroke-fuchsia-500',
  ),
};
