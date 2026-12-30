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
    expect(waiting).toBe('The first applied 18 Dec 2026, 07:00:00 EST\n18 Dec 2026, 12:00:00 UTC');
    expect(failed).toBe(
      'Turns created from 20 Dec 2026, 07:00:00 EST to 21 Dec 2026, 07:00:00 EST\n' +
        '20 Dec 2026, 12:00:00 UTC to 21 Dec 2026, 12:00:00 UTC',
    );
    expect(hints(1)[0]).toMatch(/^Applied /);
    expect(hints(2, null)[0]).toBeUndefined();
  });
});

describe('where the reader’s time is UTC', () => {
  inTimeZone('UTC');

  it('says it once', () => {
    expect(hints(2)).toEqual([
      'The first applied 18 Dec 2026, 12:00:00 UTC',
      'Turns created from 20 Dec 2026, 12:00:00 UTC to 21 Dec 2026, 12:00:00 UTC',
    ]);
  });
});
