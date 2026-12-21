import { type APIRequestContext, type Locator, type Page } from '@playwright/test';
import { expect, test } from './network-change';

// The accent marks the brand and the primary action. A focused control is
// ringed in the focus colour, a link is drawn in the foreground ink, and an
// error is the error colour with a mark before it. Only a browser resolves the
// tokens each theme sets, so what is drawn is read here.

const REPLY = 'I read [the contributing guide](https://example.com/contributing) first.';
const PROMPT = 'Run the tests again';

async function configure(request: APIRequestContext, settings: Record<string, unknown>) {
  expect((await request.post('/__fixture/config', { data: settings })).ok()).toBe(true);
}

/** The theme's `--ui-<name>` token as the browser draws it. */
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
  expect((await request.post('/__fixture/reset')).ok()).toBe(true);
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

test.afterEach(async ({ request }) => {
  expect((await (await request.get('/__fixture/state')).json()).unknown).toEqual([]);
});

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

    // A link: the foreground ink, underlined in the same ink, since the
    // underline is all that marks it. Under the pointer the line thickens.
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

    // A control reached from the keyboard: a 2px outline in the focus colour.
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

    // The prompt box with the caret in it takes the focus colour; its send
    // button, the primary action, keeps the accent.
    const box = page.getByRole('textbox', { name: 'Add a follow-up' });
    await box.fill(PROMPT);
    const composer = box.locator(
      'xpath=ancestor::*[contains(concat(" ", normalize-space(@class), " "), " ui-composer ")][1]',
    );
    // The frame eases into its focused colours, so wait for it to settle.
    await expect
      .poll(async () => style(composer, 'border-top-color', 'box-shadow'))
      .toEqual({
        'border-top-color': focus,
        'box-shadow': expect.stringContaining(`${focus} 0px 0px 0px 1px`),
      });
    const send = composer.locator('.ui-button-primary');
    expect((await style(send, 'background-color'))['background-color']).toBe(accent);

    // Files held over the focused box: a dashed outline beside it, and the
    // focus ring stays.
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

    // A send that fails: the error colour, with its mark.
    await configure(request, { delayMessage: true });
    await box.press('Enter');
    await expect
      .poll(async () => (await (await request.get('/__fixture/state')).json()).pending)
      .toContain('message');
    expect(
      (await request.post('/__fixture/release', { data: { key: 'message', fail: true } })).ok(),
    ).toBe(true);
    const alert = page.getByRole('alert').filter({ hasText: 'Delayed operation failed' });
    await expect(alert).toBeVisible();
    expect((await style(alert, 'color')).color).toBe(error);
    const mark = alert.locator('svg[data-error-icon]');
    await expect(mark).toHaveCount(1);
    await expect(mark).toHaveAttribute('aria-hidden', 'true');
  });
}
