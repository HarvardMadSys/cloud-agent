// What the specs of Chat's three levels share: choosing a level, and finding a step's row.
import { expect, type Page } from '@playwright/test';
import { openTaskSheet, view } from './fixture';

export const LEVELS = ['Compact', 'Standard', 'Detailed'] as const;
export type Level = (typeof LEVELS)[number];

export const levelControl = (page: Page) => page.getByRole('button', { name: /^Activity: / });

export async function chooseLevel(page: Page, level: Level) {
  if (page.viewportSize()!.width < 640) {
    const sheet = await openTaskSheet(page);
    await sheet.getByText(level, { exact: true }).click();
    await expect(sheet.getByRole('radio', { name: level })).toBeChecked();
    await sheet.getByRole('button', { name: 'Close', exact: true }).click();
    await expect(sheet).toHaveCount(0);
    return;
  }
  await levelControl(page).click();
  await page.getByRole('menuitemradio', { name: level, exact: true }).click();
  await expect(page.getByRole('menu')).toHaveCount(0);
  await expect(levelControl(page)).toHaveText(`Activity: ${level}`);
}

/**
 * The rows of the transcript's steps, in order, by the button that opens each. A subagent's row is
 * the first of its group, and Compact's line is none.
 */
export const stepRows = (page: Page) =>
  view(page).locator(
    '[data-block-key] > div > button[aria-controls], [role="group"] > [data-block-key] > button[aria-controls]',
  );

/** The row of the step whose title starts with `title`. */
export const stepRow = (page: Page, title: string) =>
  stepRows(page).filter({ has: page.getByText(title, { exact: true }) });

/** What an open step shows under its row. */
export const evidence = (page: Page, title: string) =>
  view(page).getByRole('group', { name: `Details of ${title}`, exact: true });

/** The last line of a long group in Standard, which opens the rest of its rows. */
export const foldLine = (page: Page) => view(page).locator('[data-step-group] [data-opens-above]');

/** Compact's lines, one for each stretch of work. */
export const workLines = (page: Page) =>
  view(page).locator('[data-work-stretch] > :first-child button[aria-expanded]');
