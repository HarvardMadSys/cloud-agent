import type { Page } from '@playwright/test';
import { answerTo } from './adminPages';
import { routeAdmin } from './adminTabFixtures';
import { settled } from './motion';
import { expect, test } from './network-change';

type Row = Record<string, unknown> & { id: string; state: string };
const at = (secondsAgo: number) => new Date(Date.now() - secondsAgo * 1000).toISOString();

const MODEL = (answerTo('sandboxes', 'many') as { sandboxes: Row[] }).sandboxes[0];
const row = (id: string, over: Record<string, unknown> = {}): Row => ({
  ...MODEL,
  id,
  title: `Task ${id}`,
  origin_thread_id: `thread-${id}`,
  container_id: `container-${id}`,
  active_attempt_count: 0,
  terminal_count: 0,
  terminal_count_observed_at: at(1),
  host_last_heartbeat_at: at(1),
  archived_at: null,
  deletion_retry_exhausted_at: null,
  restorable: false,
  last_incident: null,
  restore_failures: 0,
  idle_deadline: null,
  ...over,
});

/** Answers for this fleet, which a test may change, and keeps what was asked to be deleted. */
async function serve(page: Page, fleet: { rows: Row[] }) {
  const deleted: { id: string; body: Record<string, unknown> }[] = [];
  await routeAdmin(page);
  await page.route(/\/api\/admin\/agent\/sandboxes(\?.*)?$/, (route) => {
    const query = new URL(route.request().url()).searchParams;
    const state = query.get('state') ?? 'running';
    const rows = fleet.rows.filter(
      (one) =>
        (state === 'all' || one.state === state) &&
        (query.get('include_archived') === 'true' || !one.archived_at),
    );
    return route.fulfill({
      json: { sandboxes: rows, next_cursor: null, total_count: rows.length, observed_at: at(0) },
    });
  });
  await page.route(/\/api\/admin\/agent\/sandboxes\/[^/?]+(\/(history|delete).*)?$/, (route) => {
    const [, id] = /sandboxes\/([^/?]+)/.exec(route.request().url())!;
    const sandbox = fleet.rows.find((one) => one.id === id) ?? row(id);
    const shared = { sandbox, members: [], latest_checkpoint: null, observed_at: at(0) };
    if (/\/delete(\?|$)/.test(route.request().url())) {
      deleted.push({ id, body: route.request().postDataJSON() as Record<string, unknown> });
      const pending = { ...sandbox, deletion_state: 'pending' };
      return route.fulfill({
        json: {
          ...shared,
          sandbox: pending,
          deletion_attempts: [],
          terminal_activity_error: null,
        },
      });
    }
    if (!route.request().url().includes('/history'))
      return route.fulfill({
        json: { ...shared, deletion_attempts: [], terminal_activity_error: null },
      });
    const events = ['stopped', 'started', 'created'].map((event_type, index) => ({
      id: 3 - index,
      generation: 1,
      event_type,
      from_state: null,
      to_state: event_type,
      source: 'host',
      actor_id: null,
      created_at: at(3600 * (index + 1)),
      details: { image: 'sandbox:2026' },
    }));
    return route.fulfill({
      json: {
        ...shared,
        members: [],
        member_history_count: 0,
        member_history_truncated: false,
        events,
        next_cursor: null,
      },
    });
  });
  return deleted;
}

const three = () => ({ rows: ['a', 'b', 'c'].map((id) => row(id)) });
const refresh = (page: Page) =>
  page.getByRole('button', { name: 'Refresh', exact: true }).dispatchEvent('click');

test.describe('the head of a sandbox', () => {
  // As long as a real one, so that it is on two lines of a phone where Copy stands beside it.
  const ID = `asbx_${'0123456789abcdef'.repeat(2)}`;
  const LONG = 'Find out why the nightly export of the results leaves out the last day';
  /** Where the ID and what can be pressed in the head are. */
  const places = (page: Page) =>
    page
      .getByRole('heading', { level: 1 })
      .locator('xpath=ancestor::header')
      .evaluate((head, id) => {
        const text = [...head.querySelectorAll('*')].filter(
          (it) => it.children.length === 0 && it.textContent === id,
        );
        return Object.fromEntries(
          [...head.querySelectorAll('a, button'), ...text].map((it) => {
            const { x, y } = it.getBoundingClientRect();
            return [it.getAttribute('aria-label') ?? it.textContent, [x, y].map(Math.round)];
          }),
        );
      }, ID);
  /** The reads of the sandbox's own page wait until this is called. */
  async function hold(page: Page) {
    let answer = () => {};
    const open = new Promise<void>((resolve) => (answer = resolve));
    await page.route(
      new RegExp(`/api/admin/agent/sandboxes/${ID}(/history.*)?$`),
      async (route) => {
        await open;
        return route.fallback();
      },
    );
    return answer;
  }

  for (const [where, options] of [
    ['on a wide screen', { viewport: { width: 1440, height: 900 } }],
    ['on a phone', { viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true }],
  ] as const) {
    test.describe(where, () => {
      test.use(options);

      test('has nothing that moves as the sandbox is read', async ({ page }) => {
        await serve(page, { rows: [row(ID, { title: LONG })] });
        const answer = await hold(page);
        await page.goto(`/admin/sandboxes/${ID}`);
        await expect(page.getByRole('heading', { name: 'Sandbox', level: 1 })).toBeVisible();
        const before = await places(page);
        answer();
        await expect(page.getByRole('region', { name: 'History' })).toBeVisible();
        expect(await places(page)).toMatchObject(before);
        await expect(page.getByText(ID, { exact: true })).toBeVisible();
      });

      test('is whole at once for one opened from the list', async ({ page }) => {
        await serve(page, { rows: [row(ID, { title: LONG })] });
        const answer = await hold(page);
        await page.goto('/admin/sandboxes');
        await page.getByRole('link', { name: LONG }).click();
        await expect(page.getByRole('heading', { name: LONG, level: 1 })).toBeVisible();
        const stop = page.getByRole('button', { name: 'Stop', exact: true });
        await expect(stop).toBeDisabled();
        const before = await places(page);
        answer();
        await expect(page.getByRole('region', { name: 'History' })).toBeVisible();
        await expect(stop).toBeEnabled();
        expect(await places(page)).toEqual(before);
      });
    });
  }
});

test.describe('at the width an administrator reads it', () => {
  test.use({ viewport: { width: 1280, height: 800 } });

  test('a row opens its sandbox, and Back comes to the same list at that row', async ({ page }) => {
    const fleet = three();
    fleet.rows.push(row('d', { state: 'stopped' }), row('e', { state: 'stopped' }));
    await serve(page, fleet);
    await page.goto('/admin/sandboxes');
    await page.getByRole('button', { name: 'Stopped 2' }).click();
    await expect(page).toHaveURL(/\?state=stopped$/);
    // A press beside the name opens it too.
    const opened = page.getByRole('row').filter({ hasText: 'Task e' });
    await opened.getByText('Stopped').filter({ visible: true }).click();
    await expect(page).toHaveURL(/\/admin\/sandboxes\/e$/);
    await expect(page.getByRole('heading', { name: 'Task e', level: 1 })).toBeVisible();
    await page.goBack();
    await expect(page).toHaveURL(/\?state=stopped$/);
    await expect(page.getByRole('link', { name: 'Task e' })).toBeFocused();
  });

  test('what was asked about is deleted, though its row has gone meanwhile', async ({ page }) => {
    const fleet = three();
    const deleted = await serve(page, fleet);
    await page.goto('/admin/sandboxes');
    await page.getByRole('button', { name: 'Actions for Task a' }).click();
    await page.getByRole('menuitem', { name: 'Delete without archive' }).click();
    const dialog = page.getByRole('dialog', { name: 'Delete this sandbox without archive?' });
    const phrase = dialog.getByLabel('Type the phrase below to confirm');
    await expect(phrase).toBeFocused();
    await page.keyboard.type('delete 1 sandbox');

    fleet.rows = [row('b'), row('c'), row('new')];
    await refresh(page);
    await expect(page.getByText('Task new')).toBeVisible();
    await expect(page.getByText('Task a', { exact: true })).toHaveCount(1);
    await expect(dialog).toContainText('Task a');
    await expect(phrase).toHaveValue('delete 1 sandbox');

    await page.keyboard.press('Enter');
    await expect(dialog).toBeHidden();
    await expect(page.getByText('Deletion requested. Waiting for the server.')).toBeVisible();
    expect(deleted.map(({ id }) => id)).toEqual(['a']);
    expect(JSON.stringify(deleted[0].body)).toContain('container-a');
  });

  test('nothing moves as the rows arrive', async ({ page }) => {
    await serve(page, three());
    let answer = () => {};
    const held = new Promise<void>((resolve) => {
      answer = resolve;
    });
    await page.route('**/api/admin/agent/sandboxes*', async (route) => {
      await held;
      return route.fallback();
    });
    const places = (table: string) =>
      page.locator(table).evaluate((element) =>
        [...element.querySelectorAll('thead th')].map((cell) => {
          const { x, y, width } = cell.getBoundingClientRect();
          return [x, y, width].map(Math.round);
        }),
      );
    await page.goto('/admin/sandboxes');
    await expect(page.locator('[data-outline="admin:sandboxes"]')).toBeVisible();
    const outlined = await places('[data-outline="admin:sandboxes"] table');
    // The ticks and seven columns.
    expect(outlined).toHaveLength(8);
    answer();
    await expect(page.getByRole('link', { name: 'Task a' })).toBeVisible();
    await expect(page.locator('[data-outline]')).toHaveCount(0);
    expect(await places('table[aria-label="Sandboxes"]')).toEqual(outlined);
  });

  test('the search shows its whole hint, and the bar over ticked rows takes its place', async ({
    page,
  }) => {
    await serve(page, three());
    await page.goto('/admin/sandboxes');
    await expect(page.getByRole('link', { name: 'Task a' })).toBeVisible();
    const table = page.getByRole('table', { name: 'Sandboxes' });
    const before = await table.boundingBox();
    await page.getByRole('checkbox', { name: 'Select Task a' }).click();
    await page.getByRole('checkbox', { name: 'Select Task b' }).click();
    const bar = page.getByRole('group', { name: '2 selected' });
    await expect(bar.getByRole('button', { name: 'Delete without archive' })).toBeVisible();
    expect(await table.boundingBox()).toEqual(before);
    await bar.getByRole('button', { name: 'Archive and delete' }).click();
    const dialog = page.getByRole('dialog', { name: 'Archive and delete 2 sandboxes?' });
    await expect(dialog.getByRole('listitem')).toHaveCount(2);
    await page.keyboard.press('Escape');
    await expect(dialog).toBeHidden();
    await expect(bar).toBeVisible();
  });

  test('an event of the history opens beside it, and Back closes it', async ({ page }) => {
    await serve(page, three());
    await page.goto('/admin/sandboxes');
    await page.goto('/admin/sandboxes/a');
    const history = page.getByRole('table', { name: 'History' });
    await expect(history.getByRole('rowheader')).toHaveCount(3);
    await history.getByRole('button', { name: 'Started' }).click();
    const drawer = page.getByRole('dialog', { name: 'Started' });
    await expect(drawer).toContainText('sandbox:2026');
    await expect(page).toHaveURL(/\?event=2$/);
    await page.goBack();
    await expect(drawer).toBeHidden();
    await expect(page).toHaveURL(/\/admin\/sandboxes\/a$/);
    await expect(history.getByRole('button', { name: 'Started' })).toBeFocused();
  });
});

test.describe('on a phone', () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true });

  test('the link over the heading returns to the row, past what was open over the page', async ({
    page,
  }) => {
    await serve(page, three());
    await page.goto('/admin/sandboxes?state=all');
    await page.getByRole('link', { name: 'Task b' }).click();
    await page.getByRole('button', { name: 'Stop', exact: true }).click();
    await page.getByRole('dialog').getByRole('button', { name: 'Cancel' }).click();
    await expect(page.getByRole('dialog')).toBeHidden();
    await page.getByRole('link', { name: 'Sandboxes', exact: true }).click();
    await expect(page).toHaveURL('/admin/sandboxes?state=all');
    await expect(page.getByRole('link', { name: 'Task b' })).toBeFocused();
  });
});

for (const width of [1440, 1280, 1024, 390])
  test(`every fact stands beside its label, whole, at ${width} px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await serve(page, three());
    await page.goto('/admin/sandboxes/a');
    const facts = page.getByLabel('Sandbox facts');
    await expect(facts.locator('[data-initial="R"]')).toBeVisible();
    const placed = await facts.locator('dt').evaluateAll((labels) =>
      labels.map((label) => {
        const value = label.nextElementSibling!;
        const cut = [value, ...value.querySelectorAll('*')].some(
          (part) =>
            part.scrollWidth - part.clientWidth > 1 &&
            getComputedStyle(part).overflowX !== 'visible',
        );
        const apart = value.getBoundingClientRect().left - label.getBoundingClientRect().right;
        return `${label.textContent}: ${apart >= 0 ? 'beside' : 'below'}${cut ? ', cut' : ''}`;
      }),
    );
    expect(placed.length).toBeGreaterThan(5);
    expect(placed.filter((place) => !place.endsWith(': beside'))).toEqual([]);
  });

test('a yes from the bar over ticked rows gives the focus to the box for all of them', async ({
  page,
}) => {
  const fleet = three();
  const deleted = await serve(page, fleet);
  await page.goto('/admin/sandboxes?state=all');
  await page.getByRole('checkbox', { name: 'Select Task a' }).click();
  await page.getByRole('checkbox', { name: 'Select Task b' }).click();
  await page.getByRole('button', { name: 'Archive and delete' }).click();
  const dialog = page.getByRole('dialog', { name: 'Archive and delete 2 sandboxes?' });
  await dialog.locator('button[data-confirm]').click();
  await expect(dialog.getByText('2 of 2 sandboxes accepted.')).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(dialog).toBeHidden();
  await expect(page.getByRole('checkbox', { name: 'Select all' })).toBeFocused();
  expect(deleted.map(({ id }) => id).sort()).toEqual(['a', 'b']);
});

for (const width of [1440, 1024, 390])
  test(`a large total has its unit beside it at ${width}`, async ({ page }) => {
    await page.setViewportSize({ width, height: 844 });
    const resource_usage = {
      age_seconds: 5,
      stale: false,
      cpu_cores: 64.25,
      memory_bytes: 210.4 * 1024 ** 3,
      memory_limit_bytes: 256 * 1024 ** 3,
    };
    await serve(page, { rows: ['a', 'b'].map((id) => row(id, { resource_usage })) });
    await page.goto('/admin/sandboxes');
    const figure = (label: string) =>
      page
        .getByRole('main')
        .locator('dt', { hasText: new RegExp(`^${label}$`) })
        .locator('xpath=following-sibling::dd[1]');
    await expect(figure('CPU in use')).toHaveText('129 cores');
    const { height } = (await figure('Running').boundingBox())!;
    for (const label of ['CPU in use', 'Memory in use']) {
      expect((await figure(label).boundingBox())!.height).toBe(height);
      const room = await figure(label).evaluate((dd) => dd.scrollWidth <= dd.clientWidth);
      expect(room).toBe(true);
    }
  });

test.describe('under a finger', () => {
  test.use({ hasTouch: true, isMobile: true, viewport: { width: 390, height: 844 } });

  test('what is pressed is 44px in both directions', async ({ page }) => {
    await serve(page, three());
    const small = (selectors: string[]) =>
      page.evaluate(
        (all) =>
          all.flatMap((selector) => {
            const found = [...document.querySelectorAll(selector)];
            if (found.length === 0) return [`${selector}: none`];
            return found.flatMap((element) => {
              const { width, height } = element.getBoundingClientRect();
              return width < 44 || height < 44 ? [`${selector}: ${width} by ${height}`] : [];
            });
          }),
        selectors,
      );
    await page.goto('/admin/sandboxes');
    await expect(page.getByRole('link', { name: 'Task a' })).toBeVisible();
    expect(
      await small(['a[aria-label="Sandbox settings"]', 'table[aria-label="Sandboxes"] label']),
    ).toEqual([]);
    await page.goto('/admin/sandboxes/a');
    await expect(page.getByRole('table', { name: 'History' })).toBeVisible();
    await expect(page.locator('dl button[aria-label^="About "]')).toBeVisible();
    expect(
      await small(['button[aria-label="Copy sandbox ID"]', 'dl button[aria-label^="About "]']),
    ).toEqual([]);
    const audit = await page.getByRole('link', { name: 'Audit log' }).last().boundingBox();
    expect(audit!.height).toBeGreaterThanOrEqual(44);
  });

  test('a search leads to what it finds under another tab', async ({ page }) => {
    const stopped = row('report', { state: 'stopped' });
    const removed = row('report-old', { state: 'stopped', archived_at: at(3600) });
    await serve(page, { rows: [...three().rows, stopped, removed] });
    await page.goto('/admin/sandboxes');
    await page.getByRole('searchbox', { name: 'Search sandboxes' }).fill('report');
    await expect(page.getByText('No sandboxes match')).toBeVisible();
    const there = page.getByRole('button', { name: '1 under Stopped' });
    expect((await there.boundingBox())!.height).toBeGreaterThanOrEqual(44);
    await there.tap();
    await expect(page.getByRole('link', { name: 'Task report', exact: true })).toBeVisible();
    const others = page.getByRole('button', { name: '1 under Removed' });
    await expect(others).toBeVisible();
    expect((await others.boundingBox())!.height).toBeGreaterThanOrEqual(44);
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390);
  });
});

for (const [name, width, columns] of [
  ['wide', 1440, ['Task', 'Owner', 'Server', 'State', 'CPU', 'Memory']],
  ['narrow', 1024, ['Task', 'Owner', 'Server', 'State', 'Memory']],
  ['phone', 390, ['Task']],
] as const)
  test.describe(name, () => {
    test.use({ viewport: { width, height: 844 }, hasTouch: name === 'phone' });

    test('the list and the page fit, and no value is lost where a column folds', async ({
      page,
    }) => {
      const quiet = { host: 'quiet', host_last_heartbeat_at: at(2520) };
      const fleet = { rows: [row('a', quiet), row('b')] };
      await serve(page, fleet);
      await page.goto('/admin/sandboxes');
      await expect(page.getByRole('link', { name: 'Task a' })).toBeVisible();
      const headings = page.getByRole('columnheader').filter({ visible: true });
      const shown = (await headings.allInnerTexts()).map((text) => text.trim());
      expect(shown.filter((text) => text && text !== 'Actions')).toEqual(columns);
      const table = page.getByRole('table', { name: 'Sandboxes' });
      await expect(table.getByText('Idle').filter({ visible: true })).toHaveCount(2);
      const silent = name === 'phone' ? 'Server silent 42m' : 'Silent 42m';
      await expect(table.getByText(silent, { exact: true }).filter({ visible: true })).toHaveCount(
        1,
      );
      const within = () =>
        page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth);
      expect(await within()).toBe(true);

      await page.goto('/admin/sandboxes/a');
      await expect(page.getByRole('table', { name: 'History' })).toBeVisible();
      await expect(page.getByText(/has not answered for 42 minutes/)).toBeVisible();
      await page.getByText('More readings').click();
      await settled(page.getByText('Container ID'));
      await expect(page.getByText('container-a')).toBeVisible();
      expect(await within()).toBe(true);
    });

    test('the bar over ticked rows has every action, and Cancel leads back to its button', async ({
      page,
    }) => {
      await serve(page, { rows: [row('a'), row('b', { archived_at: at(100) })] });
      await page.goto('/admin/sandboxes?state=all&archived=1');
      await page.getByRole('checkbox', { name: 'Select all' }).check();
      const bar = page.getByRole('group', { name: '2 selected' });
      const others = [
        'Remove from the list',
        'Put back on the list',
        'Archive and delete',
        'Delete without archive',
      ];
      const folded = name !== 'wide';
      await expect(bar.getByRole('button')).toHaveText([
        'Stop',
        ...(folded ? ['More'] : others),
        'Clear',
      ]);
      for (const button of await bar.getByRole('button').all()) {
        const box = (await button.boundingBox())!;
        expect(box.x).toBeGreaterThanOrEqual(0);
        expect(box.x + box.width).toBeLessThanOrEqual(width);
      }
      expect((await bar.getByRole('status').boundingBox())!.height).toBeLessThan(24);

      const opener = bar.getByRole('button', { name: folded ? 'More' : 'Archive and delete' });
      await opener.click();
      if (folded) {
        await expect(page.getByRole('menuitem')).toHaveText(others);
        await page.getByRole('menuitem', { name: 'Archive and delete' }).click();
      }
      const dialog = page.getByRole('dialog', { name: 'Archive and delete 2 sandboxes?' });
      await expect(dialog.getByRole('listitem')).toHaveCount(2);
      await dialog.getByRole('button', { name: 'Cancel' }).click();
      await expect(opener).toBeFocused();
    });
  });

test.describe('the map of the running sandboxes', () => {
  /** Seven servers: a full one, then six with one sandbox each, of which the first runs a turn. */
  const fleet = () => ({
    rows: [
      ...Array.from({ length: 90 }, (_, at) => row(`full-${at}`, { host: 'elm' })),
      ...['ash', 'birch', 'cedar', 'hazel', 'maple', 'oak'].map((host, at) =>
        row(host, { host, active_attempt_count: at === 0 ? 1 : 0 }),
      ),
    ],
  });
  const map = (page: Page) => page.getByRole('region', { name: 'By server' });

  test.describe('with a mouse', () => {
    test.use({ viewport: { width: 1440, height: 900 } });

    test('what is folded opens in place and keeps the focus on its server', async ({ page }) => {
      await serve(page, fleet());
      await page.goto('/admin/sandboxes');
      await map(page)
        .getByRole('button', { name: /^\+\d+ more on elm$/ })
        .press('Enter');
      const elm = map(page).getByRole('button', { name: 'elm', exact: true });
      await expect(elm).toBeFocused();
      await expect(elm).toHaveAttribute('aria-pressed', 'true');
      await expect(map(page).locator('a[data-id^="full-"]')).toHaveCount(90);
      await expect(page).toHaveURL(/host=elm/);
      await expect(page.getByRole('link', { name: 'Task birch' })).toHaveCount(0);
    });
  });

  test.describe('with a finger', () => {
    test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

    test('a server shows its rows, and all there is to press is 44 px high', async ({ page }) => {
      await serve(page, fleet());
      await page.goto('/admin/sandboxes');
      await expect(map(page).getByRole('button', { name: /^Show all/ })).toBeVisible();
      const heights = await map(page)
        .getByRole('button', { name: /Show all|Running a turn|In use|Idle|Silent|Incident/ })
        .evaluateAll((all) => all.map((one) => one.getBoundingClientRect().height));
      expect(heights).toHaveLength(3);
      expect(Math.min(...heights)).toBeGreaterThanOrEqual(44);
      await map(page)
        .getByRole('button', { name: /^Show all/ })
        .tap();
      await map(page).getByRole('button', { name: 'birch', exact: true }).tap();
      await expect(page.getByRole('link', { name: 'Task birch' })).toBeInViewport();
      await expect(page.getByRole('link', { name: 'Task cedar' })).toHaveCount(0);

      // The block of this one grows by many lines above the list.
      await map(page).getByRole('button', { name: 'elm', exact: true }).tap();
      await expect(map(page).locator('a[data-id^="full-"]')).toHaveCount(90);
      await expect(page.getByRole('link', { name: 'Task full-0', exact: true })).toBeInViewport();
    });
  });

  test.describe('with a finger on a wide screen', () => {
    test.use({ viewport: { width: 1180, height: 820 }, hasTouch: true, isMobile: true });

    test('a whole block is there to press', async ({ page }) => {
      await serve(page, fleet());
      await page.goto('/admin/sandboxes');
      await map(page)
        .getByRole('button', { name: /^Show all/ })
        .tap();
      const oak = map(page).getByRole('button', { name: 'oak', exact: true });
      const block = (await oak.locator('xpath=../..').boundingBox())!;
      expect(block.height).toBeGreaterThanOrEqual(44);
      await page.touchscreen.tap(block.x + 12, block.y + block.height - 12);
      await expect(oak).toHaveAttribute('aria-pressed', 'true');
      await expect(page).toHaveURL(/host=oak/);
    });
  });
});
