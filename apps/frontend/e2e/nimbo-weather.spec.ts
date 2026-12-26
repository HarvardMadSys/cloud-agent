import { type Page } from '@playwright/test';
import { noUnknownCalls } from './fixture';
import { settled } from './motion';
import { expect, test } from './network-change';

test.afterEach(noUnknownCalls);

const RAIN = { sky: 'rain', heavy: false, is_day: true, temperature_c: 12, wind_kmh: 9 };

/** The places the browser sent to the service. */
async function weather(page: Page, now: object = RAIN): Promise<unknown[]> {
  const places: unknown[] = [];
  await page.route('**/api/v1/agent/config*', async (route) => {
    const response = await route.fetch();
    await route.fulfill({ response, json: { ...(await response.json()), weather_enabled: true } });
  });
  await page.route('**/api/v1/agent/weather', (route) => {
    places.push(route.request().postDataJSON());
    return route.fulfill({ json: { weather: now } });
  });
  return places;
}

async function arrive(page: Page) {
  await page.goto('/');
  await expect(page.getByRole('button', { name: 'Agent, model and reasoning' })).toBeVisible();
  const nimbo = page.getByRole('button', { name: 'Play with Nimbo' });
  await expect(nimbo).toBeVisible();
  await settled(page.locator('body'));
  return nimbo;
}

test.describe('with a browser that shares its place', () => {
  test.use({ geolocation: { latitude: 42.3736, longitude: -71.1097 } });

  test('Nimbo shows the weather there once the reader says yes, and until they turn it off', async ({
    page,
    context,
  }) => {
    await context.grantPermissions(['geolocation']);
    const places = await weather(page);
    const nimbo = await arrive(page);
    expect(places).toEqual([]);

    await nimbo.click();
    await page.getByRole('button', { name: 'Show it' }).click();
    await expect(page.getByText('Rain, 12 °C / 54 °F')).toBeVisible();
    await expect(nimbo).toHaveAttribute('data-sky', 'rain');
    expect(places).toEqual([{ latitude: 42.4, longitude: -71.1 }]);
    await page.keyboard.press('Escape');
    await expect(page.getByText('Rain, 12 °C / 54 °F')).toBeHidden();

    await page.reload();
    await expect(nimbo).toHaveAttribute('data-sky', 'rain');

    await page.goto('/settings/my-settings');
    const setting = page.getByRole('switch', { name: 'Local weather' });
    await expect(setting).toBeChecked();
    await setting.click();
    await expect(setting).not.toBeChecked();
    const before = places.length;
    await arrive(page);
    await expect(nimbo).not.toHaveAttribute('data-sky');
    expect(places).toHaveLength(before);
  });
});

test('Nimbo says so when the browser keeps its place to itself', async ({ page }) => {
  const places = await weather(page);
  const nimbo = await arrive(page);
  await nimbo.click();
  await page.getByRole('button', { name: 'Show it' }).click();
  await expect(page.getByText(/did not share your location/)).toBeVisible();
  expect(places).toEqual([]);
});

test('Nimbo does not wait forever for a browser that never finds the place', async ({
  page,
  context,
}) => {
  await context.grantPermissions(['geolocation']);
  await page.addInitScript(() => {
    Object.defineProperty(navigator.geolocation, 'watchPosition', { value: () => 1 });
  });
  await page.clock.install();
  await weather(page);
  const nimbo = await arrive(page);
  await nimbo.click();
  await page.getByRole('button', { name: 'Show it' }).click();
  await expect(page.getByText(/Finding where you are/)).toBeVisible();
  await page.clock.fastForward(15_000);
  await expect(page.getByText(/could not find where you are/)).toBeVisible();
  await expect(page.getByRole('button', { name: 'Try again' })).toBeEnabled();
});

test('the note in what Nimbo says can be read and left without losing the question', async ({
  page,
}) => {
  await weather(page);
  const nimbo = await arrive(page);
  await nimbo.click();
  const show = page.getByRole('button', { name: 'Show it' });
  await page.getByRole('button', { name: /^About Local weather/ }).click();
  const note = page.getByRole('dialog', { name: /^About Local weather/ });
  await expect(note).toBeInViewport({ ratio: 1 });
  await note.getByText(/Your browser rounds your location/).click();
  await expect(show).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(note).toBeHidden();
  await expect(show).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(show).toBeHidden();
});

test('what Nimbo says fits the narrowest phone, and Tab leads into it', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 640 });
  await weather(page);
  const nimbo = await arrive(page);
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
  await expect(page.getByRole('button', { name: /^About Local weather/ })).toBeFocused();
  await page.keyboard.press('Tab');
  await expect(page.getByRole('button', { name: 'Show it' })).toBeFocused();
});
