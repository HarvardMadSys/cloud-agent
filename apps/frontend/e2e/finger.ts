import { expect, type Locator, type Page } from '@playwright/test';
import { settled } from './motion';

/** How much of the page's height, over the middle of `control`, a finger presses it at. */
export const fingerHeight = (control: Locator) =>
  control.evaluate((element) => {
    element.scrollIntoView({ block: 'center' });
    const { left, width, top, height } = element.getBoundingClientRect();
    const at = (y: number) => element.contains(document.elementFromPoint(left + width / 2, y));
    const middle = Math.round(top + height / 2);
    let [from, to] = [middle, middle];
    while (at(from - 1)) from -= 1;
    while (at(to)) to += 1;
    return to - from;
  });

/** The area that a finger presses a control at. */
export interface FingerArea {
  /** The setting it belongs to, if any, and what it is called. */
  name: string;
  /** It is the word that does something in the line under a name. */
  inLine: boolean;
  width: number;
  height: number;
}

/**
 * The whole area of every control on the page, with what it adds to its box and what lies under
 * another. `shared` names two that have some of it in common, and `outside` one that goes past the
 * row of its setting. The window has to be as high as the page.
 */
export const fingerAreas = (
  page: Page,
): Promise<{ areas: FingerArea[]; shared: string[]; outside: string[] }> =>
  page.locator('main').evaluate((main) => {
    const areas = [
      ...main.querySelectorAll<HTMLElement>('a[href], button, input, textarea, select, summary'),
    ]
      .filter((one) => one.checkVisibility() && !one.closest('[aria-label="Unsaved changes"]'))
      .map((control) => {
        const line = control.getClientRects()[0]!;
        const [x, y] = [line.left + line.width / 2, line.top + line.height / 2];
        const reach = (across: number, down: number) => {
          let far = 0;
          const inside = () =>
            document
              .elementsFromPoint(x + (far + 0.5) * across, y + (far + 0.5) * down)
              .some((one) => control.contains(one));
          while (inside()) far += 0.5;
          return far;
        };
        const row = control.closest<HTMLElement>('[data-setting]');
        const label = control.getAttribute('aria-label') ?? control.textContent ?? '';
        return {
          control,
          row: row?.getBoundingClientRect(),
          name: `${row?.dataset.setting ?? ''} ${control.tagName} "${label.trim().slice(0, 40)}"`,
          inLine: control.closest('[id$="-line"]') !== null,
          left: x - reach(-1, 0),
          right: x + reach(1, 0),
          top: y - reach(0, -1),
          bottom: y + reach(0, 1),
        };
      });
    const shared = areas.flatMap((one, index) =>
      areas.slice(index + 1).flatMap((other) => {
        const width = Math.min(one.right, other.right) - Math.max(one.left, other.left);
        const height = Math.min(one.bottom, other.bottom) - Math.max(one.top, other.top);
        const holds = one.control.contains(other.control) || other.control.contains(one.control);
        return width > 1 && height > 1 && !holds
          ? [`${one.name} and ${other.name}: ${width}x${height}`]
          : [];
      }),
    );
    const outside = areas
      .filter(({ row, top, bottom }) => row && (top < row.top - 0.5 || bottom > row.bottom + 0.5))
      .map(({ name }) => name);
    return {
      areas: areas.map(({ name, inLine, left, right, top, bottom }) => ({
        name,
        inLine,
        width: right - left,
        height: bottom - top,
      })),
      shared,
      outside,
    };
  });

/** That no control takes a finger's press from another, and that each is large enough for one. */
export async function expectApart(page: Page) {
  const { areas, shared, outside } = await fingerAreas(page);
  expect(shared).toEqual([]);
  expect(outside).toEqual([]);
  const small = areas.filter(
    ({ inLine, width, height }) => height < 24 || width < (inLine ? 44 : 24),
  );
  expect(small).toEqual([]);
  return areas;
}

/** Opens every fold, and enters something else at every switch, number, text and list. */
export async function changeEveryRow(page: Page) {
  await openEveryFold(page);
  // Turning one on may show others.
  for (let pass = 0; pass < 2; pass += 1) {
    const rows = page
      .locator('[data-setting]:not(:has(button[aria-label^="Undo"]))')
      .filter({ visible: true });
    const names = await rows.evaluateAll((all) =>
      all.map((one) => (one as HTMLElement).dataset.setting!),
    );
    for (const name of names) {
      const row = page.locator(`[data-setting="${name}"]`).filter({ visible: true });
      const field = row.getByRole('textbox').first();
      if (await row.getByRole('switch').count()) await row.getByRole('switch').click();
      else if ((await field.count()) && (await field.isEditable())) {
        await field.fill('7');
        if ((await field.getAttribute('placeholder')) === 'Add') await field.press('Enter');
      }
    }
  }
}

/** What stands under a fold lies over its rows as it starts to open, so this waits for the end. */
export async function openEveryFold(page: Page) {
  const folds = page.locator('main details:not([open]) > summary').filter({ visible: true });
  while (await folds.count()) await folds.first().click();
  await settled(page.locator('main'));
}
