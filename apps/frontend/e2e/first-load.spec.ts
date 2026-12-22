import { readFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { gzipSync } from 'node:zlib';
import { expect, test } from './network-change';

// What a page downloads before it can be used, read from the build that the specs run against. A
// step up is most often one import that brings a whole feature with it: put the feature behind
// `onDemand` or `next/dynamic`, or move the shared piece to a file of its own. Raise a limit only
// for code that the page needs at once, and lower it when the page shrinks well below it.

const BUILD = resolve(__dirname, '../.next');

function manifest<T>(name: string): T {
  return JSON.parse(readFileSync(join(BUILD, name), 'utf8')) as T;
}

/** The scripts of a page and of the layouts around it. */
function scripts(page: string): string[] {
  const { pages } = manifest<{ pages: Record<string, string[]> }>('app-build-manifest.json');
  const files = ['/layout', '/(agents)/layout', page].flatMap((entry) => pages[entry]);
  return [...new Set(files)].filter((file) => file.endsWith('.js'));
}

/** In kilobytes, as they are sent. */
function firstLoad(page: string): number {
  const sent = scripts(page).map((file) => gzipSync(readFileSync(join(BUILD, file))).length);
  return Math.round(sent.reduce((total, bytes) => total + bytes, 0) / 1000);
}

for (const [name, page, limit] of [
  ['New task', '/(agents)/page', 340],
  ['a task', '/(agents)/[jobId]/page', 550],
] as const) {
  test(`${name} loads at most ${limit} KB of scripts first`, () => {
    expect(firstLoad(page)).toBeLessThanOrEqual(limit);
  });
}

test("a signed-in reader gets the visitors' home page with signing out, not before", async ({
  page,
}) => {
  const parts = manifest<Record<string, { files: string[] }>>('react-loadable-manifest.json');
  const shared = scripts('/(agents)/page');
  const landing = Object.entries(parts)
    .filter(([part]) => part.endsWith('/LandingPage'))
    .flatMap(([, { files }]) => files)
    .filter((file) => file.endsWith('.js') && !shared.includes(file));
  expect(landing.length).toBeGreaterThan(0);
  const requested = new Set<string>();
  page.on('request', (request) => {
    const file = landing.find((name) => request.url().endsWith(name));
    if (file) requested.add(file);
  });

  await page.goto('/');
  await expect(page.getByRole('textbox', { name: 'What shall we build?' })).toBeVisible();
  expect([...requested]).toEqual([]);

  // While the service still ends the session.
  await page.route('**/api/v1/session/logout', () => undefined);
  await page.getByRole('button', { name: /^Account menu/ }).click();
  await page.getByRole('menuitem', { name: 'Log out', exact: true }).click();
  await expect.poll(() => landing.filter((file) => !requested.has(file))).toEqual([]);
});
