// The names of the Context page's categories; their colours are in `design/colors/context.ts`. The
// structure follows bowenliang123/dsh-context `src/client/categories.ts` (`CATS`, Apache-2.0,
// commit 32982aa6aa2c70fbda6b81281de98a72ea625001); keys and colours are ours.

import { PALETTE, type Swatch } from '@/design/colors/context';
import type { TranslationKey } from '@/lib/i18n/translate';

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
  return PALETTE[key] ?? PALETTE.other;
}

export function labelOf(key: string): TranslationKey {
  return CATEGORY_LABEL[key] ?? CATEGORY_LABEL.other;
}

/** The category that `key` is drawn as. */
export function partOf(key: string): string {
  return key in PALETTE ? key : 'other';
}
