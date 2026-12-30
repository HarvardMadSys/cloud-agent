import { type BrowserContext, type Page } from '@playwright/test';

/** What Nimbo remembers of the fixture's account (`nimbo/seen.ts`). */
const KEY = 'agents.nimbo.seen.browser-owner';

/**
 * What Nimbo remembers of the reader as a test's page opens. `daysAway` is how long ago the last
 * visit was. A part given as null is forgotten, so that Nimbo says its line: `hello` who it is,
 * `late` the line of this night, `newYear` its wish for this year, `tricks` where it keeps its
 * tricks. `milestone` is the number of tasks it last cheered.
 */
export interface NimboMemory {
  daysAway?: number;
  hello?: null;
  late?: null;
  newYear?: null;
  tricks?: null;
  milestone?: number;
}

/**
 * Nimbo has met the reader before a page of `context` opens, so that it says none of its lines
 * about time unless `memory` leaves room for one. Every test starts so (`network-change.ts`), and
 * sets `nimboMemory` with `test.use` to have it otherwise. A reload keeps what the page has stored
 * since. It goes by the real time, whatever a test sets the page's clock to afterwards.
 */
export async function nimboKnowsReader(
  context: BrowserContext,
  { daysAway = 0, ...memory }: NimboMemory = {},
) {
  await context.addInitScript(
    ({ key, daysAway, memory }) => {
      if (window.localStorage.getItem(key) !== null) return;
      const now = new Date();
      const two = (part: number) => String(part).padStart(2, '0');
      const seen: Record<string, unknown> = {
        visit: now.getTime() - daysAway * 24 * 60 * 60_000,
        hello: true,
        late: `${now.getFullYear()}-${two(now.getMonth() + 1)}-${two(now.getDate())}`,
        newYear: now.getFullYear(),
        milestone: 1_000,
        tricks: true,
        ...memory,
      };
      for (const part of Object.keys(seen)) if (seen[part] === null) delete seen[part];
      window.localStorage.setItem(key, JSON.stringify(seen));
    },
    { key: KEY, daysAway, memory },
  );
}

/**
 * Keeps every look Nimbo has on the pages that `page` opens from now on, in order: its mood, and
 * ` landing` while it lands. Some last a second or two, which a slow machine can miss.
 */
export async function nimboLooks(page: Page): Promise<() => Promise<string[]>> {
  await page.addInitScript(() => {
    const looks: string[] = [];
    Object.assign(window, { nimboLooks: looks });
    new MutationObserver(() => {
      const nimbo = document.querySelector<HTMLElement>('button.ui-nimbo');
      if (!nimbo) return;
      const look = `${nimbo.dataset.mood}${'landing' in nimbo.dataset ? ' landing' : ''}`;
      if (look !== looks.at(-1)) looks.push(look);
    }).observe(document, {
      attributes: true,
      attributeFilter: ['data-mood', 'data-landing'],
      childList: true,
      subtree: true,
    });
  });
  return () => page.evaluate(() => (window as unknown as { nimboLooks: string[] }).nimboLooks);
}
