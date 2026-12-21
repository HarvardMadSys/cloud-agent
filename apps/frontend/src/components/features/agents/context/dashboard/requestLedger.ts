// One request's token ledger: every part the Context tab says the request
// carried, in one list. The window card's bar and the browser's bar, totals and
// rows are all drawn from it, so they add up to the same estimate, and each
// category has the size the trend gives it for the same request:
//
// - the system prompt and tool schemas, as the member's request meter measured
//   them (`composition.prefix`), when it did;
// - what the platform wrapped the runs' prompts in (`composition.platform`),
//   counted in its category as the Context view counts it: skills apart, the
//   rest injected context. Sizes only; the platform stores no such text;
// - the stored items, by category (`composition.reconstructed`).
//
// Every number is an estimate from characters. The provider's reported input
// is the other kind of number and is never added to these.

import type { CompositionCategoryApi, RequestCompositionApi } from '@/lib/api/agents';

/** A stored category, with the platform's wrapping counted in it. */
export interface LedgerCategory extends CompositionCategoryApi {
  /** Of `tokens`, what the platform wrapped the prompts in: no items, sizes only. */
  platform: number;
}

export interface RequestLedger {
  /** Every part with a size, in the browser's order (measured prefix last): what a bar draws. */
  parts: { key: string; tokens: number }[];
  /** The categories the browser lists above the measured prefix's rows. */
  categories: LedgerCategory[];
  /** The parts summed. */
  estimate: number;
  /** Whether the request meter measured the system prompt and tool schemas. */
  prefixMeasured: boolean;
}

/** The reconstruction's category each part of the platform's wrapping counts in. */
const PLATFORM_CATEGORY = { inject: 'injected', skill: 'skills' } as const;

/** The server's order of the categories, skills beside the injected context. */
const ORDER = [
  'compaction_summary',
  'injected',
  'skills',
  'user_messages',
  'assistant',
  'reasoning',
  'tool_calls',
  'tool_results',
];

function rank(key: string): number {
  const at = ORDER.indexOf(key);
  return at < 0 ? ORDER.length : at;
}

export function requestLedger(composition: RequestCompositionApi): RequestLedger {
  const categories: LedgerCategory[] = composition.reconstructed.categories.map((category) => ({
    ...category,
    platform: 0,
  }));
  for (const part of composition.platform ?? []) {
    if (part.tokens <= 0) continue;
    const key = PLATFORM_CATEGORY[part.key];
    const known = categories.find((category) => category.key === key);
    if (known) {
      known.tokens += part.tokens;
      known.platform += part.tokens;
    } else {
      categories.push({
        key,
        entries: 0,
        chars: 0,
        tokens: part.tokens,
        truncated_entries: 0,
        platform: part.tokens,
      });
    }
  }
  categories.sort((a, b) => rank(a.key) - rank(b.key));
  const prefix = composition.prefix ?? null;
  const measured: RequestLedger['parts'] = [];
  if (prefix) {
    measured.push({ key: 'system_prompt', tokens: prefix.system_tokens });
    measured.push({ key: 'tool_schemas', tokens: prefix.tool_tokens });
  }
  const parts = [...categories.map(({ key, tokens }) => ({ key, tokens })), ...measured].filter(
    (part) => part.tokens > 0,
  );
  return {
    parts,
    categories,
    estimate: parts.reduce((sum, part) => sum + part.tokens, 0),
    prefixMeasured: prefix !== null,
  };
}
