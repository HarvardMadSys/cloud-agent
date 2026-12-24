import { describe, expect, it } from 'vitest';

import type { CompositionEntryApi } from '@/lib/api/agents';
import { filterEntries, withPage } from './requestPresent';

function entry(
  event_id: number | null,
  turn_no: number,
  category: string,
  label: string,
  preview = '',
): CompositionEntryApi {
  return {
    category,
    label,
    event_id,
    job_id: `j${turn_no}`,
    turn_no,
    chars: 12,
    tokens: 3,
    truncated: false,
    preview,
  };
}

// As the server sends them: largest first.
const ENTRIES = [
  entry(30, 2, 'tool_results', 'bash', 'npm test: 3 failed'),
  entry(12, 1, 'assistant', 'answer', 'I will run the tests'),
  entry(null, 2, 'user_messages', 'prompt', 'Fix the LOGIN redirect'),
  entry(11, 1, 'tool_calls', 'read_file', 'src/login.ts'),
];

describe('filterEntries', () => {
  it('searches names and previews without case, within a category', () => {
    expect(filterEntries(ENTRIES, null, 'login', 'largest').map((e) => e.label)).toEqual([
      'prompt',
      'read_file',
    ]);
    expect(filterEntries(ENTRIES, 'tool_calls', 'login', 'largest').map((e) => e.label)).toEqual([
      'read_file',
    ]);
    expect(filterEntries(ENTRIES, null, '  ', 'largest')).toEqual(ENTRIES);
  });

  it('lists in transcript order on request, a turn’s prompt first', () => {
    expect(filterEntries(ENTRIES, null, '', 'transcript').map((e) => e.label)).toEqual([
      'read_file',
      'answer',
      'prompt',
      'bash',
    ]);
  });
});

describe('withPage', () => {
  const page = (offset: number, text: string, next: number | null) => ({
    event_id: 41,
    event_type: 'user_message',
    phase: null,
    offset,
    text,
    total_chars: 6,
    truncated: false,
    next_offset: next,
  });

  it('starts the text over at its first window and joins a later one only where it ends', () => {
    const first = page(0, 'abc', 3);
    const second = page(3, 'def', null);
    expect(withPage([], first)).toEqual([first]);
    expect(withPage([first], second)).toEqual([first, second]);
    expect(withPage([first, second], first)).toEqual([first]);
    const read = [first, second];
    expect(withPage(read, second)).toBe(read);
    const none: (typeof first)[] = [];
    expect(withPage(none, second)).toBe(none);
  });
});
