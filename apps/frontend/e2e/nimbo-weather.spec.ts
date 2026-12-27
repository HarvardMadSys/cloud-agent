import { type Page } from '@playwright/test';
import { part } from './buildParts';
import { noUnknownCalls } from './fixture';
import { settled } from './motion';
import { expect, test } from './network-change';

test.afterEach(noUnknownCalls);

const RAIN = { sky: 'rain', heavy: false, is_day: true, temperature_c: 12, wind_kmh: 9 };

/** Serves this weather, and counts how often it is read. */
async function weather(page: Page, now: object | null = RAIN): Promise<{ reads: number }> {
  const seen = { reads: 0 };
  await page.route('**/api/v1/agent/config*', async (route) => {
    const response = await route.fetch();
    await route.fulfill({ response, json: { ...(await response.json()), weather_enabled: true } });
  });
  await page.route('**/api/v1/agent/weather', (route) => {
    seen.reads += 1;
    return route.fulfill({ json: { weather: now } });
  });
  return seen;
}

async function arrive(page: Page) {
  await page.goto('/');
  await expect(page.getByRole('button', { name: 'Agent, model and reasoning' })).toBeVisible();
  const nimbo = page.getByRole('button', { name: 'Play with Nimbo' });
  await expect(nimbo).toBeVisible();
  await settled(page.locator('body'));
  return nimbo;
}

test('Nimbo shows the weather without asking for the place, until the reader turns it off', async ({
  page,
}) => {
  await page.addInitScript(() => {
    for (const ask of ['getCurrentPosition', 'watchPosition'])
      Object.defineProperty(navigator.geolocation, ask, {
        value: () => document.documentElement.setAttribute('data-asked', ''),
      });
  });
  const seen = await weather(page);
  const nimbo = await arrive(page);
  await expect(nimbo).toHaveAttribute('data-sky', 'rain');
  await nimbo.click();
  await expect(
    page.getByRole('group', { name: 'Nimbo' }).getByText('Rain, 12 °C / 54 °F'),
  ).toBeVisible();
  await expect(page.locator('html[data-asked]')).toHaveCount(0);
  await page.keyboard.press('Escape');
  await expect(
    page.getByRole('group', { name: 'Nimbo' }).getByText('Rain, 12 °C / 54 °F'),
  ).toBeHidden();

  await page.goto('/settings/my-settings');
  const setting = page.getByRole('switch', { name: 'Local weather' });
  await expect(setting).toBeChecked();
  await setting.click();
  await expect(setting).not.toBeChecked();
  const before = seen.reads;
  await arrive(page);
  await expect(nimbo).not.toHaveAttribute('data-sky');
  expect(seen.reads).toBe(before);
});

test('Nimbo only plays where there is no weather', async ({ page }) => {
  const seen = await weather(page, null);
  const nimbo = await arrive(page);
  await expect.poll(() => seen.reads).toBe(1);
  await nimbo.click();
  await expect(nimbo).toHaveAttribute('data-mood', 'happy');
  await expect(page.getByRole('group', { name: 'Nimbo' })).toHaveCount(0);
});

test('the note in what Nimbo says can be read and left without losing the weather', async ({
  page,
}) => {
  await weather(page);
  const nimbo = await arrive(page);
  await expect(nimbo).toHaveAttribute('data-sky', 'rain');
  await nimbo.click();
  const said = page.getByRole('group', { name: 'Nimbo' }).getByText('Rain, 12 °C / 54 °F');
  await page.getByRole('button', { name: /^About Local weather/ }).click();
  const note = page.getByRole('dialog', { name: /^About Local weather/ });
  await expect(note).toBeInViewport({ ratio: 1 });
  await note.getByText(/estimated from your internet address/).click();
  await expect(said).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(note).toBeHidden();
  await expect(said).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(said).toBeHidden();
});

test('what Nimbo says fits the narrowest phone, and Tab leads into it', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 640 });
  await weather(page, { ...RAIN, sky: 'thunder', heavy: true });
  const nimbo = await arrive(page);
  await expect(nimbo).toHaveAttribute('data-sky', 'thunder');
  await nimbo.click();
  const bubble = page.getByRole('group', { name: 'Nimbo' });
  await expect(bubble).toBeVisible();
  await settled(bubble);
  const said = (await bubble.boundingBox())!;
  const seat = (await nimbo.boundingBox())!;
  expect(said.x).toBeGreaterThanOrEqual(0);
  expect(said.y).toBeGreaterThanOrEqual(0);
  expect(said.x + said.width).toBeLessThanOrEqual(seat.x);
  await nimbo.focus();
  await page.keyboard.press('Tab');
  await expect(page.getByRole('link', { name: 'Weather data by Open-Meteo.com' })).toBeFocused();
  await page.keyboard.press('Tab');
  await expect(page.getByRole('button', { name: /^About Local weather/ })).toBeFocused();
});

test('New task stays up, and Nimbo plays, without the parts of it that cannot be downloaded', async ({
  page,
}) => {
  const parts = [part('NimboMind'), part('WeatherDrawing')];
  const refused = new Set<string>();
  await page.route('**/_next/static/chunks/**', (route) => {
    const file = parts.flat().find((name) => route.request().url().endsWith(name));
    if (!file) return route.fallback();
    refused.add(file);
    return route.abort('internetdisconnected');
  });
  await weather(page);
  const nimbo = await arrive(page);
  // The weather is told, and what it would wear for it does not come. Nor do its reactions,
  // which are asked for soon after the page.
  await expect(nimbo).toHaveAttribute('data-sky', 'rain');
  for (const files of parts)
    await expect.poll(() => files.some((file) => refused.has(file))).toBe(true);

  await expect(page.getByRole('textbox', { name: 'What shall we build?' })).toBeVisible();
  await expect(page.getByText('could not be displayed')).toBeHidden();
  await nimbo.click();
  await expect(nimbo).toHaveAttribute('data-mood', 'happy');
  await expect(page.getByRole('group', { name: 'Nimbo' })).toBeVisible();
});

for (const width of [320, 390]) {
  test(`the heading makes way for what Nimbo says and keeps its place, ${width} px wide`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: 700 });
    await weather(page);
    const nimbo = await arrive(page);
    await expect(nimbo).toHaveAttribute('data-sky', 'rain');
    const heading = page.getByRole('heading', { name: 'What shall we build?' });
    await expect(heading).toHaveCSS('opacity', '1');
    const place = await heading.boundingBox();
    await nimbo.click();
    await expect(page.getByRole('group', { name: 'Nimbo' })).toBeVisible();
    // Still a heading to a screen reader, and in the same place.
    await expect(heading).toHaveCSS('opacity', '0');
    expect(await heading.boundingBox()).toEqual(place);
    await page.keyboard.press('Escape');
    await expect(heading).toHaveCSS('opacity', '1');
  });
}
