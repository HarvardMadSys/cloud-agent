import { readdirSync, readFileSync } from 'node:fs';
import { resolve } from 'node:path';

import { describe, expect, it } from 'vitest';

import type { ToldSpan, TrajectoryRecord } from '@/lib/api/agents/spans';
import { apply } from './apply';

const EXAMPLES = resolve(__dirname, '../../../../../tests/fixtures/trajectory');

interface Example {
  why: string;
  records: Record<string, unknown>[];
  spans: Record<string, unknown>[];
  contents: Record<string, Record<string, unknown>>;
}

const examples = readdirSync(EXAMPLES)
  .filter((name) => name.endsWith('.json'))
  .map((name) => {
    const example = JSON.parse(readFileSync(resolve(EXAMPLES, name), 'utf8')) as Example;
    return { name, ...example };
  });

/** The spans that `records` add up to, by number. */
function told(records: readonly TrajectoryRecord[]): Map<number, ToldSpan> {
  const spans = new Map<number, ToldSpan>();
  for (const record of records) {
    const span = apply(spans.get(record.no), record);
    if (span) spans.set(record.no, span);
  }
  return spans;
}

describe('the examples that the server is held to as well', () => {
  it('finds them', () => {
    expect(examples.length).toBeGreaterThan(5);
  });

  it.each(examples)('$name: $why', ({ records, spans, contents }) => {
    const held = told(records as unknown as TrajectoryRecord[]);
    for (const { opened: _opened, ended: _ended, ...expected } of spans) {
      const no = expected.no as number;
      const span = held.get(no);
      // The attempt's own span is there for the server even when no record speaks of it.
      if (no === 0 && !span) continue;
      expect(span).toMatchObject(expected);
      const said = contents[String(no)] ?? {};
      expect({ input: span?.input, output: span?.output, data: span?.data }).toEqual({
        input: said.input ?? null,
        output: said.output ?? null,
        data: said.data ?? {},
      });
    }
    expect([...held.keys()].filter((no) => !spans.some((span) => span.no === no))).toEqual([]);
  });
});
