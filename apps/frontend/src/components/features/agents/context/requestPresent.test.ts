import { describe, expect, it } from 'vitest';

import type { CarriedContentApi } from '@/lib/api/agents';
import { compositionEntry, promptEntry } from '@/test/threadContext';
import { filterEntries, withPage } from './requestPresent';

// As the server sends them: largest first.
const ENTRIES = [
  compositionEntry({ name: 'bash', turn_no: 2, position: 3, preview: 'npm test: 3 failed' }),
  compositionEntry({ category: 'assistant', name: null, position: 1, preview: 'I will run them' }),
  promptEntry({ turn_no: 2, position: 2, preview: 'Fix the LOGIN redirect' }),
  compositionEntry({
    category: 'tool_calls',
    name: 'read_file',
    position: 0,
    preview: 'src/login.ts',
  }),
];
const [bash, answer, prompt, read] = ENTRIES;

describe('filterEntries', () => {
  it('searches names and previews without case, within a category', () => {
    expect(filterEntries(ENTRIES, null, 'login', 'largest')).toEqual([prompt, read]);
    expect(filterEntries(ENTRIES, 'tool_calls', 'login', 'largest')).toEqual([read]);
    expect(filterEntries(ENTRIES, null, 'BASH', 'largest')).toEqual([bash]);
    expect(filterEntries(ENTRIES, null, '  ', 'largest')).toEqual(ENTRIES);
  });

  it('lists in transcript order on request', () => {
    expect(filterEntries(ENTRIES, null, '', 'transcript')).toEqual([read, answer, prompt, bash]);
  });
});

describe('withPage', () => {
  const page = (offset: number, text: string, next: number | null): CarriedContentApi => ({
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
