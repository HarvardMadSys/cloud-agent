import { type Page } from '@playwright/test';
import { noUnknownCalls } from './fixture';
import { settled } from './motion';
import { expect, test } from './network-change';

test.afterEach(noUnknownCalls);
test.use({ timezoneId: 'America/New_York' });

async function arrive(page: Page) {
  await page.goto('/');
  await expect(page.getByRole('button', { name: 'Agent, model and reasoning' })).toBeVisible();
  const nimbo = page.getByRole('button', { name: 'Play with Nimbo' });
  await expect(nimbo).toBeVisible();
  return nimbo;
}

const line = (page: Page) => page.locator('.ui-nimbo-line');

test.describe('after five days away', () => {
  test.use({ nimboMemory: { daysAway: 5 } });

  test('Nimbo greets the reader once, and leaves the caret alone', async ({ page }) => {
    // No task has moved in those days either.
    await page.route('**/api/v1/agent/projects*', async (route) => {
      const response = await route.fetch();
      const { projects } = await response.json();
      const last_activity_at = new Date(Date.now() - 6 * 24 * 60 * 60_000).toISOString();
      await route.fulfill({
        response,
        json: { projects: projects.map((project: object) => ({ ...project, last_activity_at })) },
      });
    });
    const nimbo = await arrive(page);
    const prompt = page.getByRole('textbox', { name: 'What shall we build?' });
    await expect(prompt).toBeFocused();
    await expect(nimbo).toHaveAttribute('data-mood', 'cheering');
    await expect(line(page)).toContainText('5 days');
    await expect(prompt).toBeFocused();
    // Not read out: it is play.
    await expect(line(page)).toHaveAttribute('aria-hidden', 'true');
    await expect(nimbo).toHaveAttribute('data-mood', 'calm');

    await page.reload();
    await arrive(page);
    await settled(page.locator('body'));
    // Its reactions come a moment after the page.
    await page.waitForFunction(() => performance.now() > 2_000);
    await expect(line(page)).toHaveCount(0);
    await expect(nimbo).toHaveAttribute('data-mood', 'calm');
  });
});

test.describe('late at night', () => {
  // The night's line has not been said.
  test.use({ nimboMemory: { late: null } });

  test('Nimbo wears its nightcap, which comes off at five', async ({ page }) => {
    await page.clock.install({ time: new Date('2026-06-16T04:59:30-04:00') });
    const nimbo = await arrive(page);
    await expect(nimbo.locator('.ui-nimbo-nightcap')).toBeVisible();
    await expect(line(page)).toHaveText(
      /Up late\? I'll keep a light on for you\.|the stars are out|fine night light/,
    );
    await page.clock.fastForward('01:00');
    await expect(nimbo.locator('.ui-nimbo-nightcap')).toHaveCount(0);
  });
});

test.describe('to a reader Nimbo has not met', () => {
  test.use({ nimboMemory: { hello: null } });

  test('Nimbo says who it is to a reader it has not met, and only once', async ({ page }) => {
    const nimbo = await arrive(page);
    await expect(nimbo).toHaveAttribute('data-mood', 'happy');
    await expect(line(page)).toHaveText("Hi, I'm Nimbo! I float up here while we build things.");
    await page.reload();
    await arrive(page);
    await page.waitForFunction(() => performance.now() > 2_000);
    await expect(line(page)).toHaveCount(0);
  });
});
