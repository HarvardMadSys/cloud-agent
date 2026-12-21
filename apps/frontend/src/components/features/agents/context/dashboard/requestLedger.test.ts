import { describe, expect, it } from 'vitest';

import type { MeasuredPrefixApi, RequestCompositionApi } from '@/lib/api/agents';
import { requestLedger } from './requestLedger';

const PREFIX: MeasuredPrefixApi = {
  source: 'member_request_meter',
  token_basis: 'chars_cjk_v1',
  event_id: 7,
  protocol: 'anthropic_messages',
  mode: 'passthrough',
  system_chars: 12_000,
  system_tokens: 3_000,
  system_parts: 1,
  tool_count: 2,
  tool_chars: 80_000,
  tool_tokens: 20_000,
  tools: [],
  tools_omitted: 0,
  other_prefixes: 0,
};

function composition(overrides: Partial<RequestCompositionApi> = {}): RequestCompositionApi {
  return {
    reconstructed: {
      categories: [
        { key: 'tool_results', entries: 2, chars: 800, tokens: 200, truncated_entries: 0 },
        { key: 'injected', entries: 1, chars: 40, tokens: 10, truncated_entries: 0 },
        { key: 'user_messages', entries: 1, chars: 16, tokens: 4, truncated_entries: 0 },
      ],
    },
    ...overrides,
  } as RequestCompositionApi;
}

describe('requestLedger', () => {
  it('lists the parts in the browser’s order, the measured prefix last, and sums them', () => {
    const ledger = requestLedger(composition({ prefix: PREFIX }));
    expect(ledger.prefixMeasured).toBe(true);
    expect(ledger.parts).toEqual([
      { key: 'injected', tokens: 10 },
      { key: 'user_messages', tokens: 4 },
      { key: 'tool_results', tokens: 200 },
      { key: 'system_prompt', tokens: 3_000 },
      { key: 'tool_schemas', tokens: 20_000 },
    ]);
    expect(ledger.estimate).toBe(23_214);
    // The browser lists the prefix in its own rows, not among the categories.
    expect(ledger.categories.map((category) => category.key)).toEqual([
      'injected',
      'user_messages',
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
    const injected = ledger.categories.find((category) => category.key === 'injected')!;
    expect(injected).toMatchObject({ entries: 1, tokens: 40, platform: 30 });
    // Skills had no stored item: a category of its own, with no items, in the server's order.
    const skills = ledger.categories.find((category) => category.key === 'skills')!;
    expect(skills).toMatchObject({ entries: 0, tokens: 50, platform: 50 });
    expect(ledger.categories.map((category) => category.key)).toEqual([
      'injected',
      'skills',
      'user_messages',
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
    expect(read.reconstructed.categories.find((c) => c.key === 'injected')!.tokens).toBe(10);
  });
});
