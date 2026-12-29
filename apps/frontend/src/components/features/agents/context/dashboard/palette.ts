// The names of the Context page's categories; their colours are in `design/colors/context.ts`. The
// structure follows bowenliang123/dsh-context `src/client/categories.ts` (`CATS`, Apache-2.0,
// commit 32982aa6aa2c70fbda6b81281de98a72ea625001); keys and colours are ours.

import { PALETTE, type Swatch } from '@/design/colors/context';
import type { TranslationKey } from '@/lib/i18n/translate';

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

/** The category a key of the ledger, or of the reconstruction, is drawn as. */
export function partOf(key: string): string {
  const known = RECONSTRUCTED_KEY[key] ?? key;
  return known in PALETTE ? known : 'other';
}
