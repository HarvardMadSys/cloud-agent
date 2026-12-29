import { type Locator, type Page } from '@playwright/test';
import { configure, noUnknownCalls, release, state } from './fixture';
import { expect, test } from './network-change';

const REPLY = 'I read [the contributing guide](https://example.com/contributing) first.';
const PROMPT = 'Run the tests again';

async function token(page: Page, name: string): Promise<string> {
  const value = await page.evaluate(
    (variable) => getComputedStyle(document.documentElement).getPropertyValue(variable),
    `--ui-${name}`,
  );
  return `rgb(${value.trim().split(/\s+/).join(', ')})`;
}

async function style(element: Locator, ...properties: string[]): Promise<Record<string, string>> {
  return element.evaluate((node, names) => {
    const computed = getComputedStyle(node);
    return Object.fromEntries(names.map((name) => [name, computed.getPropertyValue(name)]));
  }, properties);
}

test.beforeEach(async ({ request, page }) => {
  await page.addInitScript(() => localStorage.setItem('agents.locale', 'en'));
  const message = {
    id: 1,
    attempt_id: 1,
    seq: 1,
    event_type: 'message',
    payload: { text: REPLY },
    created_at: '2026-10-17T00:00:01Z',
    job_id: 'source',
    turn_no: 1,
  };
  await configure(request, { threadEvents: { source: [message] } });
});

test.afterEach(noUnknownCalls);

for (const theme of ['light', 'dark'] as const) {
  test(`${theme}: focus, links and errors are told apart from the accent`, async ({
    page,
    request,
  }) => {
    await page.addInitScript((value) => localStorage.setItem('agents.theme', value), theme);
    await page.setViewportSize({ width: 1084, height: 685 });
    await page.goto('/source');
    const link = page.getByRole('link', { name: 'the contributing guide' });
    await expect(link).toBeVisible();
    await expect(page.locator('html')).toHaveClass(
      theme === 'dark' ? /\bdark\b/ : /^(?!.*\bdark\b)/,
    );
    const accent = await token(page, 'accent');
    const focus = await token(page, 'focus');
    const error = await token(page, 'status-error');
    expect(new Set([accent, focus, error]).size).toBe(3);

    const drawnLink = await style(
      link,
      'color',
      'text-decoration-line',
      'text-decoration-color',
      'text-decoration-thickness',
    );
    expect(drawnLink).toEqual({
      color: await token(page, 'foreground'),
      'text-decoration-line': 'underline',
      'text-decoration-color': await token(page, 'foreground'),
      'text-decoration-thickness': '1px',
    });
    await link.hover();
    await expect
      .poll(
        async () => (await style(link, 'text-decoration-thickness'))['text-decoration-thickness'],
      )
      .toBe('2px');
    await page.mouse.move(0, 0);

    await page.getByRole('button', { name: 'Copy' }).first().focus();
    await page.keyboard.press('Shift+Tab');
    await page.keyboard.press('Tab');
    const focused = page.locator(':focus-visible');
    await expect(focused).toHaveCount(1);
    expect(await style(focused, 'outline-color', 'outline-style', 'outline-width')).toEqual({
      'outline-color': focus,
      'outline-style': 'solid',
      'outline-width': '2px',
    });

    const box = page.getByRole('textbox', { name: 'Add a follow-up' });
    await box.fill(PROMPT);
    const composer = box.locator(
      'xpath=ancestor::*[contains(concat(" ", normalize-space(@class), " "), " ui-composer ")][1]',
    );
    await expect
      .poll(async () => style(composer, 'border-top-color', 'box-shadow'))
      .toEqual({
        'border-top-color': focus,
        'box-shadow': expect.stringContaining(`${focus} 0px 0px 0px 1px`),
      });
    const send = composer.locator('.ui-button-primary');
    expect((await style(send, 'background-color'))['background-color']).toBe(
      await token(page, 'accent-fill'),
    );

    const files = await page.evaluateHandle(() => {
      const transfer = new DataTransfer();
      transfer.items.add(new File(['a,b'], 'report.csv', { type: 'text/csv' }));
      return transfer;
    });
    await box.dispatchEvent('dragover', { dataTransfer: files });
    await expect
      .poll(async () => style(composer, 'outline-style', 'border-top-color', 'box-shadow'))
      .toEqual({
        'outline-style': 'dashed',
        'border-top-color': focus,
        'box-shadow': expect.stringContaining(`${focus} 0px 0px 0px 1px`),
      });
    await box.dispatchEvent('dragleave', { dataTransfer: files });
    await expect
      .poll(async () => (await style(composer, 'outline-style'))['outline-style'])
      .toBe('none');

    await configure(request, { delayMessage: true });
    await box.press('Enter');
    await expect.poll(async () => (await state(request)).pending).toContain('message');
    await release(request, 'message', true);
    const alert = page.getByRole('alert').filter({ hasText: 'Delayed operation failed' });
    await expect(alert).toBeVisible();
    expect((await style(alert, 'color')).color).toBe(error);
    const mark = alert.locator('svg[data-error-icon]');
    await expect(mark).toHaveCount(1);
    await expect(mark).toHaveAttribute('aria-hidden', 'true');
  });
}

test('a field in error keeps its red border inside the focus ring', async ({ page }) => {
  await page.route('**/api/v1/agent/teams', (route) => route.fulfill({ json: { teams: [] } }));
  await page.goto('/settings/environments');
  await page.getByRole('button', { name: 'New environment', exact: true }).click();
  const name = page.getByRole('dialog').getByRole('textbox', { name: 'Name', exact: true });
  await name.focus();
  const focus = await token(page, 'focus');
  const drawn = () => style(name, 'border-top-color', 'box-shadow');
  const ring = expect.stringContaining(`${focus} 0px 0px 0px 1px`);
  await expect.poll(drawn).toEqual({ 'border-top-color': focus, 'box-shadow': ring });
  await name.evaluate((field) => field.setAttribute('aria-invalid', 'true'));
  const error = await token(page, 'status-error');
  await expect.poll(drawn).toEqual({ 'border-top-color': error, 'box-shadow': ring });
});
