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

/** The scripts of a part loaded on its own, without those that `/` has anyway. */
function part(name: string): string[] {
  const parts = manifest<Record<string, { files: string[] }>>('react-loadable-manifest.json');
  const shared = scripts('/(agents)/page');
  const files = Object.entries(parts)
    .filter(([id]) => id.endsWith(`/${name}`))
    .flatMap(([, { files }]) => files)
    .filter((file) => file.endsWith('.js') && !shared.includes(file));
  expect(files.length).toBeGreaterThan(0);
  return [...new Set(files)];
}

test("a signed-in reader gets the visitors' home page with signing out, not before", async ({
  page,
}) => {
  const landing = part('LandingPage');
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

test('the environment editor says that its download failed, over the page, and tries again', async ({
  page,
}) => {
  const editor = part('EnvironmentDialog');
  await page.route('**/api/v1/agent/environments?**', (route) =>
    route.fulfill({
      json: {
        environments: [],
        globals: {
          id: null,
          name: 'Global',
          repo: null,
          revision: 0,
          variables: [],
          setup_script: '',
          start_script: '',
          verify_script: '',
          actions: [],
        },
      },
    }),
  );
  let refused = 0;
  let offline = true;
  await page.route('**/_next/static/chunks/**', async (route) => {
    if (!offline || !editor.some((file) => route.request().url().endsWith(file))) {
      return route.fallback();
    }
    refused += 1;
    return route.abort('internetdisconnected');
  });

  await page.goto('/?repo=fixture%2Frepository');
  const message = page.getByRole('textbox', { name: 'What shall we build?' });
  await message.fill('Keep this draft');
  await page.getByRole('button', { name: 'Add to message' }).click();
  await page.getByRole('menuitem', { name: /^Environment/ }).click();
  // Asked for with the picker, before anything opens the editor.
  await expect.poll(() => refused).toBeGreaterThan(0);

  const opener = page.getByRole('button', { name: 'New environment', exact: true });
  await opener.click();
  const failure = page.getByRole('dialog').getByRole('alert');
  await expect(failure).toContainText('could not be loaded');
  await expect(message).toHaveValue('Keep this draft');
  await page.keyboard.press('Escape');
  await expect(failure).toBeHidden();
  await expect(opener).toBeFocused();

  await opener.click();
  await expect(failure).toBeVisible();
  offline = false;
  await page.getByRole('button', { name: 'Retry', exact: true }).click();
  await expect(page.getByRole('dialog', { name: 'New environment' })).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(opener).toBeFocused();
});
