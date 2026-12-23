// One palette for every Context surface. The structure follows bowenliang123/dsh-context
// `src/client/categories.ts` (`CATS`, Apache-2.0, commit 32982aa6aa2c70fbda6b81281de98a72ea625001);
// keys and colours are ours.

import type { TranslationKey } from '@/lib/i18n/translate';

interface Swatch {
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

/** The category a key of the ledger, or of the reconstruction, is drawn as. */
export function partOf(key: string): string {
  const known = RECONSTRUCTED_KEY[key] ?? key;
  return known in PALETTE ? known : 'other';
}
