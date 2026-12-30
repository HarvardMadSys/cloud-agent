import { describe, expect, it } from 'vitest';

import type { MeasuredPrefixApi } from '@/lib/api/agents';
import { compositionCategory, contextPoint, requestComposition } from '@/test/threadContext';
import { requestLedger } from './requestLedger';

const PREFIX: MeasuredPrefixApi = {
  system_chars: 12_000,
  system_tokens: 3_000,
  system_parts: 1,
  tool_count: 2,
  tool_tokens: 20_000,
  tools: [],
  tools_omitted: 0,
  other_prefixes: 0,
};

const composition = (fields: Parameters<typeof requestComposition>[2] = {}) =>
  requestComposition(contextPoint(0), [], {
    reconstructed: {
      categories: [
        compositionCategory('tool_results', 200, 2),
        compositionCategory('inject', 10),
        compositionCategory('user', 4),
      ],
    },
    ...fields,
  });

describe('requestLedger', () => {
  it('lists the parts in the browser’s order, the measured prefix last, and sums them', () => {
    const ledger = requestLedger(composition({ prefix: PREFIX }));
    expect(ledger.prefixMeasured).toBe(true);
    expect(ledger.parts).toEqual([
      { key: 'inject', tokens: 10 },
      { key: 'user', tokens: 4 },
      { key: 'tool_results', tokens: 200 },
      { key: 'system_prompt', tokens: 3_000 },
      { key: 'tool_schemas', tokens: 20_000 },
    ]);
    expect(ledger.estimate).toBe(23_214);
    expect(ledger.categories.map((category) => category.key)).toEqual([
      'inject',
      'user',
      'tool_results',
    ]);
  });

  it('counts the platform’s wrapping in the category the trend counts it in', () => {
    const ledger = requestLedger(
      composition({
        platform: [
          { key: 'inject', tokens: 30 },
          { key: 'skill', tokens: 50 },
        ],
      }),
    );
    const injected = ledger.categories.find((category) => category.key === 'inject')!;
    expect(injected).toMatchObject({ entries: 1, tokens: 40, platform: 30 });
    // Skills had no stored item: a category of its own, with no items, in the server's order.
    const skills = ledger.categories.find((category) => category.key === 'skill')!;
    expect(skills).toMatchObject({ entries: 0, tokens: 50, platform: 50 });
    expect(ledger.categories.map((category) => category.key)).toEqual([
      'inject',
      'skill',
      'user',
      'tool_results',
    ]);
    expect(ledger.estimate).toBe(294);
  });

  it('leaves out what nothing measured, and says so', () => {
    const ledger = requestLedger(composition({ prefix: null }));
    expect(ledger.prefixMeasured).toBe(false);
    expect(ledger.parts.map((part) => part.key)).not.toContain('system_prompt');
    expect(ledger.estimate).toBe(214);
  });

  it('does not change the composition it reads', () => {
    const read = composition({ platform: [{ key: 'inject', tokens: 30 }] });
    requestLedger(read);
    expect(read.reconstructed.categories.find((c) => c.key === 'inject')!.tokens).toBe(10);
  });
});
