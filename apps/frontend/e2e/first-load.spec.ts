import { readFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { gzipSync } from 'node:zlib';
import { expect, test } from './network-change';
import { NO_SESSION } from './session';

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
  ['New task', '/(agents)/page', 335],
  ['a task', '/(agents)/[jobId]/page', 532],
] as const) {
  test(`${name} loads at most ${limit} KB of scripts first`, () => {
    expect(firstLoad(page)).toBeLessThanOrEqual(limit);
  });
}

/**
 * The scripts of a part loaded on its own, without those that `/` has anyway. A part that several
 * files import lists for each `importer` what the pages with that file still lack.
 */
function part(name: string, importer = ''): string[] {
  const parts = manifest<Record<string, { files: string[] }>>('react-loadable-manifest.json');
  const shared = scripts('/(agents)/page');
  const files = Object.entries(parts)
    .filter(([id]) => id.startsWith(importer) && id.endsWith(`/${name}`))
    .flatMap(([, { files }]) => files)
    .filter((file) => file.endsWith('.js') && !shared.includes(file));
  expect(files.length).toBeGreaterThan(0);
  return [...new Set(files)];
}

test("a signed-in reader gets the visitors' home page with signing out, not before", async ({
  page,
}) => {
  // As the signed-in app needs it. The waiting list's own page has less of it loaded already.
  const landing = part('LandingPage', 'app/(agents)/layout.tsx -> ');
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

test.describe('an account that waits for access', () => {
  test.use({ storageState: NO_SESSION });

  test('leaves the home page of visitors while its own page downloads, and may try that again', async ({
    page,
  }) => {
    const form = part('WaitlistPanel');
    const waitlist = {
      status: 'pending',
      purpose: 'Research tooling',
      review_reason: null,
      version: 1,
      submitted_at: '2026-10-28T00:00:00Z',
      reviewed_at: null,
    };
    const applicant = {
      id: 'local-applicant',
      email: 'applicant@example.test',
      agent_access: { allowed: false, permissions: [] },
      waitlist,
    };
    let signIn = () => {};
    const signedIn = new Promise<void>((resolve) => (signIn = resolve));
    await page.route('**/api/v1/session/me', async (route) => {
      await signedIn;
      await route.fulfill({ json: applicant });
    });
    await page.route('**/api/v1/waitlist', (route) => route.fulfill({ json: waitlist }));
    let offline = true;
    let fail = () => {};
    const failed = new Promise<void>((resolve) => (fail = resolve));
    await page.route('**/_next/static/chunks/**', async (route) => {
      if (!offline || !form.some((file) => route.request().url().endsWith(file))) {
        return route.fallback();
      }
      await failed;
      return route.abort('internetdisconnected');
    });

    await page.goto('/');
    const visitors = page.getByRole('link', { name: 'Sign in' }).first();
    await expect(visitors).toBeVisible();
    signIn();
    await expect(page.getByRole('status').filter({ hasText: 'Loading' })).toBeVisible();
    await expect(visitors).toBeHidden();

    fail();
    await expect(page.getByRole('alert').filter({ hasText: 'could not be loaded' })).toBeVisible();
    offline = false;
    await page.getByRole('button', { name: 'Retry', exact: true }).click();
    await expect(page.getByText('Waiting for review', { exact: true })).toBeVisible();
  });
});
