import type { Page } from '@playwright/test';
import { account, step, watchShifts } from './adminPages';
import { routeAdmin } from './adminTabFixtures';
import { expect, test } from './network-change';

// Announcements against made-up answers: nothing here reaches a mail server.
const entry = (id: string, subject: string, change = {}) => ({
  id,
  subject,
  status: 'sent',
  recipient_count: 121,
  sent_count: 119,
  failed_count: 2,
  scheduled_at: null,
  sent_at: '2026-11-27T14:00:00Z',
  created_by: 'admin:01LEAD',
  created_at: '2026-11-26T09:12:00Z',
  template_key: null,
  target_statuses: ['active'],
  target_admissions: ['approved'],
  ...change,
});
const planned = entry('mail-1', 'Planned maintenance on Thursday, 3 December', {
  status: 'scheduled',
  sent_at: null,
  scheduled_at: '2026-12-03T09:00:00Z',
  sent_count: 0,
  failed_count: 0,
});
const LIST = [
  planned,
  entry('mail-2', 'Goals: tasks that work toward a result', {
    target_admissions: ['approved', 'pending'],
    recipient_count: 134,
  }),
  entry('mail-3', 'Survey on the first month', { status: 'failed', recipient_count: 96 }),
  entry('mail-4', 'Sign-in page down for ten minutes', { status: 'cancelled', sent_at: null }),
];
const PEOPLE = ['sent', 'failed', 'skipped', 'pending'].map((status, at) => ({
  account_id: `01PERSON${at}`,
  email: `person${at}@example.test`,
  status,
  error:
    status === 'failed' ? 'Mailbox full. The server answered 552 and will not try again.' : null,
  sent_at: null,
}));

async function announcements(page: Page) {
  await routeAdmin(page);
  const sent: { message: unknown; scheduled_at: string | null }[] = [];
  await page.route(/\/api\/v1\/admin\/account-mail/, async (route) => {
    const { pathname } = new URL(route.request().url());
    if (pathname.endsWith('/preview'))
      return route.fulfill({
        json: {
          recipient_count: 121,
          subject: 'Planned maintenance',
          html: '<p style="font:15px sans-serif">The service is down from … for ….</p>',
          text: '',
          delivery_problem: null,
          sender: 'Example Lab <agent@example.test>',
          takes_request_key: true,
        },
      });
    if (pathname.endsWith('/audience'))
      return route.fulfill({
        json: {
          counts: [
            { status: 'active', admission: 'approved', count: 121 },
            { status: 'active', admission: 'pending', count: 13 },
          ],
        },
      });
    if (route.request().method() === 'POST') {
      sent.push(route.request().postDataJSON());
      return route.fulfill({ status: 201, json: planned });
    }
    if (pathname.endsWith('/mail-1') || pathname.endsWith('/mail-2'))
      return route.fulfill({
        json: {
          broadcast: LIST.find(({ id }) => pathname.endsWith(id)),
          recipients: PEOPLE,
          total_recipients: PEOPLE.length,
          html: '<p style="font:15px sans-serif">Tasks can work toward a result now.</p>',
          text: 'Tasks can work toward a result now.',
        },
      });
    return route.fulfill({ json: { broadcasts: LIST, total: LIST.length } });
  });
  return sent;
}

test('the old address leads to the announcements and keeps its query', async ({ page }) => {
  await announcements(page);
  await page.goto('/admin/users/mail?offset=50');
  await expect(page).toHaveURL(/\/admin\/users\/announcements\?offset=50$/);
  await expect(page.getByRole('link', { name: 'New announcement' })).toBeVisible();
});

test('an announcement is written, agreed to, and sent once', async ({ page }) => {
  const sent = await announcements(page);
  await page.goto('/admin/users/announcements');
  await page.getByRole('link', { name: 'New announcement' }).click();
  await page.getByLabel('Starts').fill('Thursday at 09:00');
  await page.getByLabel('Lasts').fill('two hours');
  await page.getByRole('button', { name: 'Send to 121 people' }).click();
  const question = page.getByRole('dialog');
  await expect(question.getByRole('button', { name: 'Back' })).toBeFocused();
  expect(sent).toHaveLength(0);
  await question.getByRole('button', { name: 'Send to 121 people' }).dblclick();
  await expect(page).toHaveURL(/\/admin\/users\/announcements$/);
  expect(sent).toHaveLength(1);
});

test('a send without an answer is still said after a look at the list', async ({ page }) => {
  await announcements(page);
  await page.route(/\/account-mail$/, (route) =>
    route.request().method() === 'POST' ? route.fulfill({ status: 502 }) : route.fallback(),
  );
  await page.goto('/admin/users/announcements/new');
  await page.getByLabel('Starts').fill('Thursday at 09:00');
  await page.getByLabel('Lasts').fill('two hours');
  await page.getByRole('button', { name: 'Send to 121 people' }).click();
  await page.getByRole('dialog').getByRole('button', { name: 'Send to 121 people' }).click();
  const doubt = page.getByText('An earlier attempt may already have been sent.');
  await expect(doubt).toContainText('does not send it twice');
  await doubt.getByRole('link', { name: 'Announcements' }).click();
  await expect(page).toHaveURL(/\/admin\/users\/announcements$/);
  await page.getByRole('link', { name: 'New announcement' }).click();
  await expect(page.getByLabel('Lasts')).toHaveValue('two hours');
  await expect(doubt).toBeVisible();
  await page.reload();
  await expect(page.getByLabel('Starts')).toHaveValue('Thursday at 09:00');
  await expect(doubt).toBeVisible();
});

test('a scheduled one that was accepted without an answer is found again after its time', async ({
  page,
}) => {
  await page.clock.install({ time: new Date('2026-12-01T09:00:00Z') });
  await announcements(page);
  const asked: Record<string, unknown>[] = [];
  await page.route(/\/account-mail$/, (route) => {
    if (route.request().method() !== 'POST') return route.fallback();
    asked.push(route.request().postDataJSON());
    return asked.length === 1
      ? route.fulfill({ status: 502 })
      : route.fulfill({ status: 201, json: LIST[1] });
  });
  await page.goto('/admin/users/announcements/new');
  await page.getByLabel('Starts').fill('Thursday at 09:00');
  await page.getByLabel('Lasts').fill('two hours');
  await page.getByText('At a time', { exact: true }).click();
  await page.getByLabel('Date and time', { exact: true }).fill('2026-12-01T10:00');
  await page.getByRole('button', { name: 'Schedule for 121 people' }).click();
  await page.getByRole('dialog').getByRole('button', { name: 'Schedule for 121 people' }).click();
  await expect(page.getByText('does not send it twice')).toBeVisible();
  await page.clock.setSystemTime(new Date('2026-12-01T12:00:00Z'));
  await page.getByRole('button', { name: 'Schedule for 121 people' }).click();
  // Nothing is sent, so nothing is asked.
  await expect(page).toHaveURL(/\/admin\/users\/announcements\/mail-2$/);
  await expect(page.getByText('Nothing was sent again.')).toBeVisible();
  const [first, second] = asked;
  expect(second).toEqual({ ...first, repeat_only: true });
});

for (const width of [1024, 1440])
  test(`at ${width} px the mail is seen before Send, or beside it`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await announcements(page);
    await page.goto('/admin/users/announcements/new');
    const send = page.getByRole('button', { name: 'Send to 121 people' });
    await expect(send).toBeVisible();
    const mail = (await page.getByTitle('Message preview').boundingBox())!;
    const button = (await send.boundingBox())!;
    if (width < 1280) expect(mail.y + mail.height).toBeLessThan(button.y);
    else expect(mail.x).toBeGreaterThan(button.x + button.width);
  });

for (const width of [390, 1440]) {
  test(`at ${width} px none of the people moves as the names arrive`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await announcements(page);
    const people = [0, 1, 2, 3].map((at) => ({ ...PEOPLE[0], account_id: account(at).id }));
    await page.route(/\/account-mail\/mail-2/, (route) =>
      route.fulfill({
        json: { broadcast: LIST[1], recipients: people, total_recipients: 4, html: '', text: '' },
      }),
    );
    let answer = () => {};
    const asked = new Promise<void>((resolve) => (answer = resolve));
    await page.route('**/api/v1/admin/accounts/lookup?*', async (route) => {
      await asked;
      await route.fallback();
    });
    await page.goto('/admin/users/announcements/mail-2');
    const rows = page.getByRole('table', { name: 'People' }).getByRole('row');
    await expect(rows).toHaveCount(5);
    const places = () =>
      rows.evaluateAll((all) =>
        all.map((row) => {
          const { y, height } = row.getBoundingClientRect();
          return [Math.round(y), Math.round(height)];
        }),
      );
    const before = await places();
    answer();
    await expect(rows.last().getByRole('link', { name: 'Researcher 3' })).toBeVisible();
    expect(await places()).toEqual(before);
  });

  test(`at ${width} px nothing moves as a message from the list is read`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await announcements(page);
    let answer = () => {};
    const asked = new Promise<void>((resolve) => (answer = resolve));
    await page.route(/\/account-mail\/mail-/, async (route) => {
      await asked;
      await route.fallback();
    });
    await watchShifts(page);
    await page.goto('/admin/users/announcements');
    await page.getByRole('link', { name: LIST[1].subject }).click();
    // On a phone it takes two lines.
    await expect(page.getByRole('heading', { level: 1, name: LIST[1].subject })).toBeVisible();
    await expect(page.locator('[data-outline]')).toBeVisible();
    await step(page, 'read');
    answer();
    await expect(page.getByRole('table', { name: 'People' }).getByRole('row')).toHaveCount(5);
    await expect(page.locator('[data-outline]')).toHaveCount(0);
    await step(page, 'end');
    const shifts = await page.evaluate(() => window.layoutShifts);
    expect(shifts.filter(({ after }) => after === 'read')).toEqual([]);
  });

  /** The mail of a new announcement before its first preview, and then with that answer. */
  const previewed = async (page: Page, change: object) => {
    await page.setViewportSize({ width, height: 900 });
    await announcements(page);
    let answer = () => {};
    const asked = new Promise<void>((resolve) => (answer = resolve));
    await page.route(/\/account-mail\/preview$/, async (route) => {
      await asked;
      await route.fulfill({
        json: {
          recipient_count: 121,
          subject: 'Planned maintenance',
          html: '<p>The service is down from … for ….</p>',
          text: '',
          delivery_problem: null,
          sender: 'Example Lab <agent@example.test>',
          takes_request_key: true,
          ...change,
        },
      });
    });
    await page.goto('/admin/users/announcements/new');
    const mail = page.getByRole('region', { name: 'Preview' }).locator('dl').locator('..');
    await expect(mail).toBeVisible();
    const top = async (label: string) =>
      (await mail.getByText(label, { exact: true }).boundingBox())?.y;
    const places = async () => [await mail.boundingBox(), await top('Subject'), await top('From')];
    const before = await places();
    answer();
    await expect(mail.locator('iframe')).toBeVisible();
    return { mail, places, before };
  };

  test(`at ${width} px the mail stays in its place where none can be sent`, async ({ page }) => {
    const { mail, places, before } = await previewed(page, {
      delivery_problem: 'Account mail is not configured, so this message cannot be sent.',
      sender: null,
    });
    await expect(page.getByText(/^Account mail is not configured/)).toBeVisible();
    expect(await places()).toEqual(before);
    await expect(mail).toContainText('FromNot set up');
  });

  test(`at ${width} px a long sender does not move the mail`, async ({ page }) => {
    const sender = 'The Example Laboratory Agent <announcements@agent.lab.example.test>';
    const { mail, places, before } = await previewed(page, { sender });
    await expect(mail.getByText(sender)).toBeVisible();
    expect(await places()).toEqual(before);
  });

  test(`at ${width} px the longest subject leaves sender and text to read`, async ({ page }) => {
    const { mail, before } = await previewed(page, { subject: '云'.repeat(300) });
    expect(await mail.boundingBox()).toEqual(before[0]);
    for (const part of [
      mail.getByText('Example Lab <agent@example.test>'),
      mail.locator('iframe'),
    ]) {
      await part.scrollIntoViewIfNeeded();
      await expect(part).toBeInViewport({ ratio: 1 });
    }
    expect((await mail.locator('iframe').boundingBox())!.height).toBeGreaterThan(180);
    const wider = await mail.evaluate((box) => box.scrollWidth - box.clientWidth);
    expect(wider).toBe(0);
  });
}

test.describe('on a phone', () => {
  test.use({ hasTouch: true, isMobile: true, viewport: { width: 390, height: 844 } });

  test('every page fits, and every button is large enough for a finger', async ({ page }) => {
    await announcements(page);
    for (const [path, ready] of [
      ['/admin/users/announcements', 'Survey on the first month'],
      ['/admin/users/announcements/new', 'Send me a test'],
      ['/admin/users/announcements/mail-1', 'person1@example.test'],
      ['/admin/users', 'Researcher 2'],
    ]) {
      await page.goto(path);
      await expect(page.getByText(ready).first()).toBeVisible();
      const main = page.locator('#agents-workspace');
      expect(await main.evaluate((box) => box.scrollWidth - box.clientWidth)).toBe(0);
      const low = await main
        .locator('.ui-button:visible')
        .evaluateAll((buttons) =>
          buttons
            .filter((button) => button.getBoundingClientRect().height < 44)
            .map((button) => button.textContent),
        );
      expect(low, path).toEqual([]);
    }
  });
});
