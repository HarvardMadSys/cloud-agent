import { describe, expect, it } from 'vitest';

import { OVERVIEW_NOW as NOW, quietOverview } from '@/test/adminOverview';
import { inTimeZone } from '@/test/timeZone';

import { attentionItems } from './attention';

const DAY = 86_400_000;
const iso = (time: number) => new Date(time).toISOString();

/** For `count` people who wait, the first since three days ago, and for the turns that failed. */
function hints(count: number, oldest: string | null = iso(NOW - 3 * DAY)) {
  const overview = quietOverview({
    pending_applications: { count, oldest_submitted_at: oldest, names: [] },
    failed_turns: { count: 2, since: iso(NOW - DAY), until: iso(NOW), most_on: null },
  });
  const unread = { queue: null, servers: null, operations: null, pool: null };
  const read = { ...unread, security: null, settings: null, audit: null, overview };
  return attentionItems(read, NOW).map(({ hint }) => hint?.replaceAll('\u202f', ' '));
}

describe('where the reader is in another time zone', () => {
  inTimeZone('America/New_York');

  it('has when the first applied in both, and from when to when the failed turns count', () => {
    const [waiting, failed] = hints(2);
    expect(waiting).toBe(
      'The first applied Dec 18, 2026, 7:00:00 AM EST\nDec 18, 2026, 12:00:00 PM UTC',
    );
    expect(failed).toBe(
      'Turns created from Dec 20, 2026, 7:00:00 AM EST to Dec 21, 2026, 7:00:00 AM EST',
    );
    expect(hints(1)[0]).toMatch(/^Applied /);
    expect(hints(2, null)[0]).toBeUndefined();
  });
});

describe('where the reader’s time is UTC', () => {
  inTimeZone('UTC');

  it('says it once', () => {
    expect(hints(2)[0]).toBe('The first applied Dec 18, 2026, 12:00:00 PM UTC');
  });
});
