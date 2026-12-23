import { playbackRate, settled } from './motion';
import { expect, test } from './network-change';

// A menu grows from the control that opened it and fades out when it closes
// (`ui-pop`, `lib/exitGhost.tsx`). The menu itself is placed and removed at
// once; only how it is drawn changes over that time.

test('a menu grows from its trigger, lands where it is placed, and fades out as a copy', async ({
  page,
}) => {
  await page.goto('/');
  const trigger = page.getByRole('button', { name: /^Account menu/ });
  await expect(trigger).toBeVisible();
  await settled(page.locator('body'));

  // Slow enough that a busy machine finds it still arriving, and later its copy still there.
  await playbackRate(page, 0.01);
  await trigger.click();
  const menu = page.getByRole('menu', { name: 'Account menu' });
  await expect(menu).toBeVisible();
  // It is arriving: an entrance runs on it, from the side of its trigger.
  const arriving = await menu.evaluate((element) => ({
    names: getComputedStyle(element).animationName,
    running: element.getAnimations().length,
  }));
  expect(arriving.names).toContain('ui-pop-in');
  expect(arriving.running).toBeGreaterThan(0);
  await playbackRate(page, 1);
  await settled(menu);
  // At rest nothing is left on it: a transform there would become the
  // containing block of a submenu placed against the window.
  await expect(menu).toHaveCSS('transform', 'none');
  await expect(menu).toHaveCSS('opacity', '1');
  const placed = (await menu.boundingBox())!;

  // Closed and opened again while it is still arriving, it lands in the same place.
  await page.keyboard.press('Escape');
  await trigger.click();
  await expect(menu).toBeVisible();
  await page.keyboard.press('Escape');
  await trigger.click();
  await settled(menu);
  expect(await menu.boundingBox()).toEqual(placed);

  await playbackRate(page, 0.01);
  await page.keyboard.press('Escape');
  // The menu is gone in the same update, and focus is back on its trigger.
  await expect(menu).toHaveCount(0);
  await expect(trigger).toBeFocused();
  // What is still drawn is a copy that takes no input and has no role.
  const copy = page.locator('[data-exit-ghost]');
  await expect(copy).toHaveAttribute('inert', '');
  await expect(copy).toHaveAttribute('aria-hidden', 'true');
  await expect(copy).toHaveCSS('pointer-events', 'none');
  await playbackRate(page, 1);
  await expect(copy).toHaveCount(0);
});

test('a placed menu keeps its place while it grows', async ({ page }) => {
  await page.goto('/?repo=fixture%2Frepository');
  const trigger = page.getByRole('button', { name: /^Project:/ });
  await expect(trigger).toBeVisible();
  await settled(page.locator('body'));

  await trigger.click();
  const panel = page.getByRole('dialog', { name: 'Project' });
  await expect(panel).toBeVisible();
  // Its `left` and `top` are what they will be at rest from the first frame:
  // the placement reads its box without the entrance's scale.
  const during = await panel.evaluate((element) => ({
    left: element.style.left,
    top: element.style.top,
    origin: element.style.transformOrigin,
  }));
  await settled(panel);
  const after = await panel.evaluate((element) => ({
    left: element.style.left,
    top: element.style.top,
    origin: element.style.transformOrigin,
  }));
  expect(after).toEqual(during);
  expect(after.origin).toMatch(/px (top|bottom)$/);
});

test('with reduced motion a menu fades without moving and leaves no copy', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.goto('/');
  const trigger = page.getByRole('button', { name: /^Account menu/ });
  await trigger.click();
  const menu = page.getByRole('menu', { name: 'Account menu' });
  await expect(menu).toBeVisible();
  await expect(menu).toHaveCSS('animation-name', 'ui-fade-in');
  await page.keyboard.press('Escape');
  await expect(menu).toHaveCount(0);
  await expect(page.locator('[data-exit-ghost]')).toHaveCount(0);
});

test('a closing dialog fades where it stands: its scrim keeps the whole window', async ({
  page,
}) => {
  await page.goto('/');
  await page.getByRole('button', { name: /^Account menu/ }).click();
  await page.getByRole('menuitem', { name: 'About' }).click();
  const dialog = page.getByRole('dialog');
  await expect(dialog).toBeVisible();
  await settled(page.locator('body'));

  // Slow enough that a busy machine draws more than a frame or two of the exit.
  await playbackRate(page, 0.1);
  // Read at each frame of the exit, from inside the page: the copy lasts
  // less time than a round trip from the test.
  const frames = page.evaluate(
    () =>
      new Promise<{ covers: boolean; replayed: boolean }[]>((resolve) => {
        const seen: { covers: boolean; replayed: boolean }[] = [];
        const read = () => {
          const copy = document.querySelector('[data-exit-ghost]');
          if (copy) {
            const box = copy.getBoundingClientRect();
            const parts = [...copy.querySelectorAll('.ui-scrim, .ui-dialog-panel')];
            seen.push({
              covers: box.width >= window.innerWidth && box.height >= window.innerHeight,
              replayed: parts.some((part) => getComputedStyle(part).animationName !== 'none'),
            });
          } else if (seen.length) return resolve(seen);
          requestAnimationFrame(read);
        };
        read();
      }),
  );
  // Slow enough that a busy machine draws more than its first frame and its last.
  await playbackRate(page, 0.1);
  await page.keyboard.press('Escape');
  await expect(dialog).toHaveCount(0);
  const seen = await frames;
  expect(seen.length).toBeGreaterThan(2);
  expect(seen.every((frame) => frame.covers)).toBe(true);
  expect(seen.some((frame) => frame.replayed)).toBe(false);
});

test('every dialog lays the same scrim over the page and closes from the same corner control', async ({
  page,
}) => {
  const look = async () => {
    const dialog = page.getByRole('dialog');
    await expect(dialog).toBeVisible();
    await settled(page.locator('body'));
    const close = dialog.getByRole('button', { name: /^Close/ });
    const scrim = await page.locator('.ui-scrim').evaluate((element) => {
      const { backgroundColor, backdropFilter } = getComputedStyle(element);
      return { backgroundColor, backdropFilter };
    });
    const drawn = await close.evaluate((element) => {
      const { width, height } = element.getBoundingClientRect();
      const { backgroundColor } = getComputedStyle(element);
      return { width, height, backgroundColor, text: element.textContent };
    });
    return { scrim, close: drawn };
  };

  await page.goto('/source');
  await page.getByRole('button', { name: /^Account menu/ }).click();
  await page.getByRole('menuitem', { name: 'About' }).click();
  const about = await look();
  expect(about.scrim.backdropFilter).toBe('blur(2px)');
  expect(about.close).toMatchObject({ width: 32, height: 32, text: '' });
  await page.getByRole('dialog').getByRole('button', { name: 'Close' }).click();
  await expect(page.getByRole('dialog')).toHaveCount(0);

  await page.getByRole('button', { name: 'Add to message' }).click();
  await page.getByRole('menuitem', { name: /^Skills/ }).click();
  expect(await look()).toEqual(about);
});
