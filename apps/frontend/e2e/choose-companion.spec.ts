import { type Page } from '@playwright/test';
import { messageBox, noUnknownCalls } from './fixture';
import { settled } from './motion';
import { expect, test } from './network-change';

// A newcomer picks the companion that stands for them, on New task and later in My settings.

const NAMES = ['pikachu', 'bulbasaur', 'charmander', 'squirtle', 'eevee', 'gengar', 'jigglypuff'];
/** A plain disc for each: which picture is where is all these tests look at. */
const picture = (name: string) =>
  `data:image/svg+xml,${encodeURIComponent(
    `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 8 8" id="${name}"><circle cx="4" cy="4" r="4" fill="hsl(${NAMES.indexOf(name) * 51} 50% 70%)"/></svg>`,
  )}`;

/** Keeps the pick as the server does. `fail` refuses the next one. */
async function account(page: Page, { newcomer }: { newcomer: boolean }) {
  const server = { companion: 'pikachu', chosen: false, fail: false };
  const answer = () => ({
    companion: server.companion,
    companion_chosen: server.chosen,
    companion_data_url: picture(server.companion),
  });
  await page.addInitScript(() => localStorage.setItem('agents.locale', 'en'));
  await page.route('**/api/v1/agent/profile', (route) =>
    route.fulfill({
      json: {
        ...answer(),
        email: 'browser@example.invalid',
        first_name: 'Browser',
        last_name: '',
        image_data_url: null,
        revision: 1,
      },
    }),
  );
  await page.route('**/api/v1/agent/profile/companions', (route) =>
    route.fulfill({
      json: { companions: NAMES.map((name) => ({ companion: name, data_url: picture(name) })) },
    }),
  );
  await page.route('**/api/v1/agent/profile/companion', (route) => {
    if (server.fail) return route.fulfill({ status: 503, json: { detail: 'Try again.' } });
    server.companion = route.request().postDataJSON().companion;
    server.chosen = true;
    return route.fulfill({ json: answer() });
  });
  await page.route('**/api/v1/agent/insights', (route) =>
    route.fulfill({
      json: {
        suggestions: [],
        avatar: {
          data_url: picture(server.companion),
          species: server.companion,
          style: 'illustrated',
        },
      },
    }),
  );
  if (newcomer) {
    await page.route('**/api/v1/agent/conversations?*', (route) =>
      route.fulfill({ json: { conversations: [], next_cursor: null } }),
    );
  }
  return server;
}

const top = async (page: Page) => (await messageBox(page).boundingBox())!.y;

test.afterEach(noUnknownCalls);

for (const { name, viewport, rows } of [
  { name: 'a laptop', viewport: { width: 1084, height: 685 }, rows: 1 },
  { name: 'a phone', viewport: { width: 390, height: 844 }, rows: 2 },
]) {
  test(`on ${name} a newcomer picks a companion in two presses, and nothing moves`, async ({
    page,
  }) => {
    await page.setViewportSize(viewport);
    await account(page, { newcomer: true });
    await page.goto('/');
    const offer = page.getByRole('button', { name: 'Choose your Pokémon' });
    await expect(offer).toBeVisible();
    await expect(page.getByRole('heading', { name: 'What shall we build?' })).toBeInViewport({
      ratio: 1,
    });
    await settled(page.locator('body'));
    const before = await top(page);

    await offer.click();
    const shelf = page.getByRole('dialog', { name: 'Choose your Pokémon' });
    await expect(shelf.locator('img')).toHaveCount(7);
    await settled(shelf);
    const places = await shelf
      .locator('label')
      .evaluateAll((labels) => labels.map((label) => label.getBoundingClientRect().toJSON()));
    expect(new Set(places.map(({ y }) => Math.round(y))).size).toBe(rows);
    for (const { left, right, width, height } of places) {
      expect(left).toBeGreaterThanOrEqual(0);
      expect(right).toBeLessThanOrEqual(viewport.width);
      expect(Math.min(width, height)).toBeGreaterThanOrEqual(44);
    }
    expect(
      await shelf.evaluate((panel) => panel.scrollHeight - panel.clientHeight),
    ).toBeLessThanOrEqual(0);

    await shelf.getByText('Eevee').click();
    await expect(page.getByRole('dialog')).toHaveCount(0);
    const chosen = page.getByRole('button', { name: 'Eevee, change your Pokémon' });
    await expect(chosen).toHaveText('Eevee');
    await expect(chosen.locator('img')).toHaveAttribute('src', picture('eevee'));
    await settled(page.locator('body'));
    expect(await top(page)).toBe(before);

    await page.reload();
    await expect(chosen).toHaveText('Eevee');
  });
}

test('with the keyboard alone, and Escape leaves the companion as it was', async ({ page }) => {
  const server = await account(page, { newcomer: false });
  await page.goto('/');
  const avatar = page.getByRole('button', { name: 'Choose your Pokémon' });
  await expect(avatar).toBeEnabled();
  await avatar.focus();
  await page.keyboard.press('Enter');
  const shelf = page.getByRole('dialog', { name: 'Choose your Pokémon' });
  await expect(shelf.getByRole('radio', { name: 'Pikachu' })).toBeFocused();
  await page.keyboard.press('ArrowRight');
  await page.keyboard.press('Escape');
  await expect(shelf).toHaveCount(0);
  await expect(avatar).toBeFocused();
  expect(server.chosen).toBe(false);

  await page.keyboard.press('Enter');
  await expect(shelf.getByRole('radio', { name: 'Pikachu' })).toBeFocused();
  await expect(shelf.locator('img')).toHaveCount(7);
  await page.keyboard.press('ArrowLeft');
  await page.keyboard.press('Enter');
  await expect(page.getByRole('button', { name: 'Jigglypuff, change your Pokémon' })).toBeFocused();
  expect(server.companion).toBe('jigglypuff');
});

test('a pick that is not saved is taken back and said', async ({ page }) => {
  const server = await account(page, { newcomer: true });
  server.fail = true;
  await page.goto('/');
  await page.getByRole('button', { name: 'Choose your Pokémon' }).click();
  await page.getByRole('dialog').getByText('Gengar').click();
  await expect(page.getByText('Your Pokémon was not saved. Try again.')).toBeVisible();
  const offer = page.getByRole('button', { name: 'Choose your Pokémon' });
  await expect(offer.locator('img')).toHaveAttribute('src', picture('pikachu'));
});

const nimbo = (page: Page) => page.locator('button.ui-nimbo');
const said = (page: Page) => page.locator('.ui-nimbo-line');

for (const { name, viewport } of [
  { name: 'a laptop', viewport: { width: 1084, height: 685 } },
  { name: 'a phone', viewport: { width: 390, height: 844 } },
]) {
  test(`on ${name} Nimbo looks over the edge of the shelf and is glad of the pick`, async ({
    page,
  }) => {
    await page.setViewportSize(viewport);
    await account(page, { newcomer: true });
    await page.goto('/');
    const offer = page.getByRole('button', { name: 'Choose your Pokémon' });
    await expect(offer).toBeVisible();
    await settled(page.locator('body'));
    // Its reactions come after the page, with this for screen readers.
    await expect(page.locator('.ui-nimbo ~ [aria-live="polite"]')).toBeAttached();
    const seat = (await nimbo(page).boundingBox())!;

    await offer.click();
    const shelf = page.getByRole('dialog', { name: 'Choose your Pokémon' });
    await expect(nimbo(page)).toHaveAttribute('data-away', '');
    await expect(nimbo(page)).toHaveAttribute('data-mood', 'amazed');
    await settled(page.locator('body'));
    const [edge, there] = [(await shelf.boundingBox())!, (await nimbo(page).boundingBox())!];
    expect(there.y).toBeGreaterThanOrEqual(0);
    expect(there.y).toBeLessThan(edge.y);
    expect(there.y + there.height).toBeGreaterThan(edge.y);
    expect(there.x + there.width).toBeLessThanOrEqual(edge.x + edge.width);
    // It is behind the shelf and clear of the avatar.
    const avatar = (await offer.boundingBox())!;
    expect(there.x).toBeGreaterThanOrEqual(avatar.x + avatar.width);
    const top = await page.evaluate(
      ([x, y]) => Boolean(document.elementFromPoint(x!, y!)?.closest('[role="dialog"]')),
      [there.x + there.width / 2, edge.y + 4],
    );
    expect(top).toBe(true);
    await expect(said(page)).toHaveCount(0);

    await shelf.getByText('Eevee').click();
    await expect(said(page)).toContainText('Eevee!');
    await expect(nimbo(page)).toHaveAttribute('data-mood', 'happy');
    await expect(nimbo(page)).not.toHaveAttribute('data-away', '');
    expect(await nimbo(page).boundingBox()).toEqual(seat);
  });
}

test('Nimbo goes back without a word when the shelf is closed or the pick is not saved', async ({
  page,
}) => {
  const server = await account(page, { newcomer: true });
  server.fail = true;
  await page.goto('/');
  const offer = page.getByRole('button', { name: 'Choose your Pokémon' });
  await offer.click();
  await expect(nimbo(page)).toHaveAttribute('data-away', '');
  await page.keyboard.press('Escape');
  await expect(nimbo(page)).not.toHaveAttribute('data-away', '');
  await offer.click();
  await page.getByRole('dialog').getByText('Gengar').click();
  await expect(page.getByText('Your Pokémon was not saved. Try again.')).toBeVisible();
  await expect(nimbo(page)).not.toHaveAttribute('data-away', '');
  await expect(nimbo(page)).not.toHaveAttribute('data-mood', 'happy');
  await expect(said(page)).toHaveCount(0);
});

test('with reduced motion Nimbo looks from its seat', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await account(page, { newcomer: false });
  await page.goto('/');
  await expect(page.locator('.ui-nimbo ~ [aria-live="polite"]')).toBeAttached();
  await page.getByRole('button', { name: 'Choose your Pokémon' }).click();
  await expect(nimbo(page)).toHaveAttribute('data-mood', 'amazed');
  await expect(nimbo(page)).not.toHaveAttribute('data-away', '');
  await page.getByRole('dialog').getByText('Eevee').click();
  await expect(nimbo(page)).toHaveAttribute('data-mood', 'happy');
});
