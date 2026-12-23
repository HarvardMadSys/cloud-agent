// How one request's composition reads. The provider's reported input, the CLI's own account and the
// content reconstructed from stored events stay apart. A category the CLI does not expose has no
// size, never 0, and no difference between two totals is given a category.

import type {
  CompositionEntryApi,
  EventContentApi,
  NativeSnapshotApi,
  NativeSnapshotCategoryApi,
} from '@/lib/api/agents';
import type { TranslationKey } from '@/lib/i18n/translate';
import { PALETTE } from './dashboard/palette';

const CATEGORY_KEYS = [
  'system_prompt',
  'tool_definitions',
  'mcp_tools',
  'instructions',
  'skills',
  'agents',
  'injected',
  'compaction_summary',
  'turn_prompts',
  'platform_context',
  'user_messages',
  'assistant',
  'reasoning',
  'tool_calls',
  'tool_results',
  'messages',
  'other',
] as const;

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

export function categoryLabel(key: string): TranslationKey {
  const known = (CATEGORY_KEYS as readonly string[]).includes(key) ? key : 'other';
  return `contextRequest.category.${known}` as TranslationKey;
}

export interface BarSegment {
  key: string;
  tokens: number;
  share: number;
}

/** Bar segments of the categories that have a size; shares of their sum. */
export function barSegments(
  categories: Array<{ key: string; tokens: number | null }>,
): BarSegment[] {
  const sized = categories.filter(
    (category): category is { key: string; tokens: number } =>
      typeof category.tokens === 'number' && category.tokens > 0,
  );
  const total = sized.reduce((sum, category) => sum + category.tokens, 0);
  return sized.map((category) => ({
    key: category.key,
    tokens: category.tokens,
    share: total > 0 ? category.tokens / total : 0,
  }));
}

/** The CLI categories with a size, and those it does not expose. */
export function nativeCategories(snapshot: NativeSnapshotApi): {
  sized: NativeSnapshotCategoryApi[];
  hidden: string[];
} {
  const categories = snapshot.categories ?? [];
  return {
    sized: categories.filter((category) => category.exposed !== false),
    hidden: categories.filter((category) => category.exposed === false).map((c) => c.key),
  };
}

/** Entries of one category (or all) whose label or preview holds `query`, largest first as sent. */
export function filterEntries(
  entries: CompositionEntryApi[],
  category: string | null,
  query: string,
  order: EntryOrder,
): CompositionEntryApi[] {
  const needle = query.trim().toLowerCase();
  const kept = entries.filter(
    (entry) =>
      (!category || entry.category === category) &&
      (!needle ||
        entry.label.toLowerCase().includes(needle) ||
        entry.preview.toLowerCase().includes(needle)),
  );
  if (order === 'largest') return kept;
  // Transcript order: the turn, then the stored event; a turn's prompt leads it.
  return [...kept].sort((a, b) => a.turn_no - b.turn_no || (a.event_id ?? -1) - (b.event_id ?? -1));
}

export type EntryOrder = 'largest' | 'transcript';

/** Excluded-content reasons with something in them, in a fixed order. */
export const EXCLUDED_REASONS = [
  'compacted',
  'superseded_attempts',
  'subagent',
  'this_request_output',
] as const;

/**
 * The text read so far with one more window: a first window starts it over, a later one joins only
 * where the text ends. A window that does not join returns `pages` itself.
 */
export function withPage(pages: EventContentApi[], page: EventContentApi): EventContentApi[] {
  if (page.offset === 0) return [page];
  const last = pages[pages.length - 1];
  return last !== undefined && last.next_offset === page.offset ? [...pages, page] : pages;
}
