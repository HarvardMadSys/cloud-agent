import { type APIRequestContext, type Locator, type Page } from '@playwright/test';
import { settled } from './motion';
import { expect, test } from './network-change';

// Only a browser lays out the workspace's tab bar. The pane can be dragged
// down to 360 pixels, where Environment ran past the bar's edge and was cut
// off ("Environm…"). There the views show as icons; at the default width, as
// words. Either way every tab lies wholly inside the bar.

const VIEWS = ['Git', 'Terminal', 'Files', 'Environment'];

async function state(request: APIRequestContext) {
  return (await request.get('/__fixture/state')).json();
}

/** The workspace beside the conversation at `width` pixels, and its views. */
async function openAt(page: Page, width: number) {
  await page.addInitScript((value) => {
    window.localStorage.setItem('agents.workspace.width', value);
  }, String(width));
  await page.goto('/source');
  await page.getByRole('button', { name: 'Open workspace' }).click();
  const workspace = page.getByRole('region', { name: 'Task workspace' });
  await expect.poll(async () => (await workspace.boundingBox())?.width).toBe(width);
  // It slides in; its tabs are measured once it is there.
  await settled(workspace);
  return workspace.getByRole('tablist', { name: 'Workspace views' });
}

function view(views: Locator, name: string) {
  return views.getByRole('tab', { name: new RegExp(`^${name}`) });
}

/** Every view's tab lies inside the bar, and the bar has nothing hidden to scroll to. */
async function expectEveryViewShown(views: Locator) {
  const bar = (await views.boundingBox())!;
  for (const name of VIEWS) {
    const tab = (await view(views, name).boundingBox())!;
    expect(tab.x, name).toBeGreaterThanOrEqual(bar.x);
    expect(tab.x + tab.width, name).toBeLessThanOrEqual(bar.x + bar.width);
  }
  expect(await views.evaluate((bar) => bar.scrollWidth - bar.clientWidth)).toBe(0);
}

test.beforeEach(async ({ request }) => {
  expect((await request.post('/__fixture/reset')).ok()).toBe(true);
});
test.afterEach(async ({ request }) => {
  expect((await state(request)).unknown).toEqual([]);
});

test.use({ viewport: { width: 1280, height: 800 } });

test('at its narrowest the workspace shows each view as an icon, named in a tooltip', async ({
  page,
}) => {
  const views = await openAt(page, 360);

  await expectEveryViewShown(views);
  for (const name of VIEWS) {
    const tab = view(views, name);
    await expect(tab.locator('svg')).toBeVisible();
    await expect(tab).toHaveAttribute('title', name);
    // The words stay for screen readers, in a box too small to see.
    const words = (await tab.getByText(name, { exact: true }).boundingBox())!;
    expect(words.width, name).toBeLessThanOrEqual(1);
  }
});

test('at its default width the workspace names each view in words', async ({ page }) => {
  const views = await openAt(page, 560);

  await expectEveryViewShown(views);
  for (const name of VIEWS) {
    const tab = view(views, name);
    await expect(tab.locator('svg')).toBeHidden();
    const words = (await tab.getByText(name, { exact: true }).boundingBox())!;
    expect(words.width, name).toBeGreaterThan(10);
  }
});

test('the Environment view shows the workspace’s environment', async ({ page }) => {
  const views = await openAt(page, 560);

  await view(views, 'Environment').click();

  await expect(view(views, 'Environment')).toHaveAttribute('aria-selected', 'true');
  const panel = page.locator('#workspace-panel-environment');
  await expect(panel).toBeVisible();
  await expect(panel).toContainText('No environment');
});

test('the current view is marked by its underline alone, and no view changes width when picked', async ({
  page,
}) => {
  const views = await openAt(page, 560);
  const widths = () =>
    views
      .getByRole('tab')
      .evaluateAll((tabs) => tabs.map((tab) => tab.getBoundingClientRect().width));
  const before = await widths();
  const git = view(views, 'Git');
  await expect(git).toHaveAttribute('aria-selected', 'true');

  await view(views, 'Terminal').click();
  await expect(view(views, 'Terminal')).toHaveAttribute('aria-selected', 'true');
  expect(await widths()).toEqual(before);
  // The picked tab has the bar's ground, not a fill of its own. One rule
  // marks it, shared by the strip: it slides from the tab that was current
  // and comes to rest under the picked one, as wide as it, and no tab draws a
  // rule of its own meanwhile.
  const look = (tab: Locator) =>
    tab.evaluate((element) => {
      const style = getComputedStyle(element);
      return { ground: style.backgroundColor, underline: style.borderBottomColor };
    });
  const none = 'rgba(0, 0, 0, 0)';
  await expect.poll(() => look(git)).toEqual({ ground: none, underline: none });
  const terminal = view(views, 'Terminal');
  expect(await look(terminal)).toEqual({ ground: none, underline: none });
  const rule = views.locator('span[data-placed]');
  await settled(rule);
  await expect(rule).not.toHaveCSS('background-color', none);
  const under = (await rule.boundingBox())!;
  const tab = (await terminal.boundingBox())!;
  expect(Math.abs(under.x - tab.x)).toBeLessThan(1);
  expect(Math.abs(under.width - tab.width)).toBeLessThan(1);
  expect(Math.abs(under.y + under.height - (tab.y + tab.height))).toBeLessThan(1);
});

test.describe('with forced colours', () => {
  test.use({ forcedColors: 'active' });

  test('only the current view has an underline, in the highlight colour', async ({ page }) => {
    const views = await openAt(page, 560);
    // Forced colours draw a transparent border in the text's colour, which
    // would underline every view.
    const underlines = () =>
      views.evaluate((bar) => {
        const probe = document.createElement('span');
        bar.append(probe);
        const colour = (name: string) => {
          probe.style.color = name;
          return getComputedStyle(probe).color;
        };
        const highlight = colour('Highlight');
        const canvas = colour('Canvas');
        probe.remove();
        return [...bar.querySelectorAll('[role="tab"]')].map((tab) => {
          const underline = getComputedStyle(tab).borderBottomColor;
          return underline === highlight
            ? 'highlight'
            : underline === canvas
              ? 'canvas'
              : underline;
        });
      });
    await expect.poll(underlines).toEqual(['highlight', 'canvas', 'canvas', 'canvas']);

    await view(views, 'Terminal').click();
    await expect.poll(underlines).toEqual(['canvas', 'highlight', 'canvas', 'canvas']);
  });

  // Git's and Files' own tabs mark the current one with a fill, which forced
  // colours drop.
  test('the current tab of Git and of Files is outlined in the highlight colour', async ({
    page,
  }) => {
    // A workspace of one file, which Files lists beside its tabs.
    await page.route('**/api/v1/agent/jobs/source/files**', (route) =>
      route.fulfill({
        json: {
          source: 'workspace',
          path: '',
          kind: 'directory',
          entries: [{ name: 'NOTES.md', path: 'NOTES.md', kind: 'file', size: 5 }],
        },
      }),
    );
    const views = await openAt(page, 560);
    const workspace = page.getByRole('region', { name: 'Task workspace' });
    /**
     * Each tab of `list`, with how it is outlined: inside its edge in the
     * highlight colour, the current tab's mark, or outside it, the focus ring.
     */
    const outlined = (list: Locator) =>
      list.evaluate((element) => {
        const probe = document.createElement('span');
        probe.style.color = 'Highlight';
        element.append(probe);
        const highlight = getComputedStyle(probe).color;
        probe.remove();
        return [...element.querySelectorAll('[role="tab"]')].map((tab) => {
          const style = getComputedStyle(tab);
          const name = tab.textContent?.trim();
          if (style.outlineStyle !== 'solid') return name;
          if (style.outlineOffset === '2px') return `${name} (focus ring)`;
          const marked = style.outlineOffset === '-2px' && style.outlineColor === highlight;
          return `${name} (${marked ? 'outlined' : style.outlineColor})`;
        });
      });

    const git = workspace.getByRole('tablist', { name: 'Git views' });
    const tabs = await git.getByRole('tab').allTextContents();
    const marked = (current: number, mark = 'outlined') =>
      tabs.map((name, index) => (index === current ? `${name} (${mark})` : name));
    const picked = await git
      .getByRole('tab')
      .evaluateAll((all) => all.findIndex((tab) => tab.getAttribute('aria-selected') === 'true'));
    expect(picked).toBeGreaterThanOrEqual(0);
    await expect.poll(() => outlined(git)).toEqual(marked(picked));
    await git.getByRole('tab').nth(1).click();
    await expect.poll(() => outlined(git)).toEqual(marked(1));
    // Reached from the keyboard, the current tab shows its focus ring instead.
    await page.keyboard.press('ArrowLeft');
    await expect(git.getByRole('tab').nth(0)).toBeFocused();
    await expect.poll(() => outlined(git)).toEqual(marked(0, 'focus ring'));

    await view(views, 'Files').click();
    const files = workspace.getByRole('tablist', { name: 'File list' });
    await expect(files.getByRole('tab', { name: 'All files' })).toBeVisible();
    await expect.poll(() => outlined(files)).toEqual(['All files (outlined)', 'Changes']);
  });
});
