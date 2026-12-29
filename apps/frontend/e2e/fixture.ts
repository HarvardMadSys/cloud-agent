// What the specs share: the API fixture's controls (`service.mjs`) and a few readings of the page.
import type { APIRequestContext, Locator, Page, Route } from '@playwright/test';
import { expect } from './network-change';

export const USE_CASE = 'How will you use Browser Regression Fixture?';

/**
 * Standard, one row per step, as an account's stored choice. It is also the level of an account
 * that has chosen none; a spec stores it to say that it relies on the rows. The key is
 * `transcriptPresentationDefaultKey` for the fixture's user.
 */
export const STANDARD_ACTIVITY = [
  'agents.transcript.presentation.default:browser-owner',
  'standard',
];

export async function state(request: APIRequestContext) {
  return (await request.get('/__fixture/state')).json();
}

export async function configure(request: APIRequestContext, settings: Record<string, unknown>) {
  expect((await request.post('/__fixture/config', { data: settings })).ok()).toBe(true);
}

/** How loaded the fixture says the service is, from the page's next read on. */
export async function setServiceLoad(
  request: APIRequestContext,
  level: 'normal' | 'busy' | 'full',
) {
  await configure(request, { serviceLoad: level });
}

export async function release(request: APIRequestContext, key: string, fail = false) {
  expect((await request.post('/__fixture/release', { data: { key, fail } })).ok()).toBe(true);
}

export async function emit(request: APIRequestContext, data: Record<string, unknown>) {
  const response = await request.post('/__fixture/emit', { data });
  expect(response.ok()).toBe(true);
  return response.json();
}

/** Sends `events` down the open task's stream, once the page has opened it. */
export async function emitEvents(request: APIRequestContext, events: unknown[]) {
  await expect(async () => {
    const { streams } = await emit(request, { job: 'source' });
    expect(streams).toBeGreaterThan(0);
  }).toPass();
  await emit(request, { job: 'source', events });
}

/** An unknown API call means that the page has a dependency the fixture does not serve. */
export async function noUnknownCalls({ request }: { request: APIRequestContext }) {
  expect((await state(request)).unknown).toEqual([]);
}

/** Holds the requests that `matches`, and lists them, until `release`. */
export function hold(page: Page, matches: (url: URL) => boolean) {
  let release!: () => void;
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  const held: string[] = [];
  void page.route(matches, async (route: Route) => {
    held.push(route.request().url());
    await gate;
    await route.continue();
  });
  return { release, held };
}

/**
 * The task list reads nothing ahead, as for a reader who asked their browser to use little data, so
 * that a task opened first is one the page has yet to read. Call it before the page opens.
 */
export async function readNothingAhead(page: Page) {
  await page.addInitScript(() =>
    Object.defineProperty(navigator, 'connection', { value: { saveData: true } }),
  );
}

/** The API requests the page makes from here on. */
export function recordApi(page: Page) {
  const seen: string[] = [];
  page.on('request', (request) => {
    const url = new URL(request.url());
    if (url.pathname.startsWith('/api/'))
      seen.push(`${request.method()} ${url.pathname}${url.search}`);
  });
  return seen;
}

export const ago = (seconds: number) => new Date(Date.now() - seconds * 1000).toISOString();

/** One of the stored events of the turn of `source`, recorded `secondsAgo` before now. */
export function event(id: number, event_type: string, payload: object, secondsAgo = 0) {
  return {
    id,
    attempt_id: 1,
    seq: id,
    event_type,
    payload,
    created_at: ago(secondsAgo),
    job_id: 'source',
    turn_no: 1,
  };
}

export async function box(locator: Locator) {
  const found = await locator.boundingBox();
  if (!found) throw new Error(`Not laid out: ${locator}`);
  return found;
}

interface Box {
  x: number;
  y: number;
  width: number;
  height: number;
}

export function overlaps(a: Box, b: Box) {
  return (
    Math.min(a.x + a.width, b.x + b.width) - Math.max(a.x, b.x) > 0.5 &&
    Math.min(a.y + a.height, b.y + b.height) - Math.max(a.y, b.y) > 0.5
  );
}

/** Chat's or the Trajectory's scroller. */
export const view = (page: Page) =>
  page.getByRole('region', { name: 'Task progress', exact: true });
export const fromEnd = (page: Page) =>
  view(page).evaluate((node) => node.scrollHeight - node.clientHeight - node.scrollTop);
export const newSteps = (page: Page) => page.getByRole('button', { name: /new steps?$/ });
export const pill = (page: Page) => page.getByRole('group', { name: 'Run status', exact: true });
/**
 * A task's header and its message box. While a slow load's outline fades out over the task
 * (`TaskOpeningView`), it has one of each too: a picture, inert and hidden.
 */
export const taskHeader = (page: Page) =>
  page.locator('header.agent-conversation-header:not([inert])');
export const messageBox = (page: Page) => page.locator('.ui-composer:not([aria-hidden])');

/** Enter on New task, once it runs: it does nothing until the project's environment is read. */
export async function runNewTask(page: Page) {
  await expect(page.getByRole('button', { name: 'Run', exact: true })).toBeEnabled();
  await page.locator('#new-task-prompt').press('Enter');
}

/**
 * Waits until no loading outline lies over the task just opened. One that was drawn stays for at
 * least 300 ms (`lib/useSkeleton.ts`) and takes the pointer until it fades. A locator's click waits
 * for that by itself. `page.mouse` does not, and `toBeVisible` passes for what the outline covers.
 * Wait for something of the conversation first: until it is read, the outline is the page itself.
 */
export async function outlineGone(page: Page) {
  await expect(page.locator('#agents-workspace > [data-exit-ghost]')).toHaveCount(0);
}

/** In an upright window, whether the page is drawn for a phone (`src/lib/phoneQuery.ts`). */
const onPhone = (page: Page) => page.viewportSize()!.width < 640;

/** The button in a phone's bar; its name says how many tasks wait for the reader. */
export const listButton = (page: Page) => page.getByRole('button', { name: /^Expand task list/ });

/**
 * Holds a finger on `target` until a menu is open. Playwright's touchscreen only taps, so the press
 * goes to Chromium directly.
 */
export async function holdDown(page: Page, target: Locator) {
  const { x, y, width, height } = await box(target);
  const point = { x: x + width / 3, y: y + height / 2 };
  const cdp = await page.context().newCDPSession(page);
  await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [point] });
  await expect(page.getByRole('menu')).toBeVisible();
  await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });
}

export const taskActions = (page: Page) =>
  page.getByRole('button', { name: 'Task actions', exact: true });

/** What "..." opens on a phone: the task's parts, and what can be done with it. */
export async function openTaskSheet(page: Page) {
  await taskActions(page).click();
  const sheet = page
    .getByRole('dialog')
    .filter({ has: page.getByRole('button', { name: /^Trajectory/i }) });
  await expect(sheet).toBeVisible();
  return sheet;
}

/** Opens a view of the task: by its tab, or on a phone by its tile in the sheet. */
export async function openView(page: Page, name: 'trajectory' | 'context') {
  if (!onPhone(page)) {
    await page.getByRole('navigation', { name: 'Run views' }).getByRole('button', { name }).click();
    return;
  }
  const sheet = await openTaskSheet(page);
  await sheet.getByRole('button', { name: new RegExp(`^${name}`, 'i') }).click();
  await expect(page.getByRole('heading', { level: 1, name })).toBeVisible();
}

const WORKSPACE_TABS = {
  Changes: /^Git/,
  Files: 'Files',
  Terminal: 'Terminal',
  Environment: 'Environment',
};

/** Opens a part of the workspace: by its tab, or on a phone by its tile in the sheet. */
export async function openWorkspace(page: Page, part: keyof typeof WORKSPACE_TABS) {
  if (onPhone(page)) {
    const sheet = await openTaskSheet(page);
    await sheet.getByRole('button', { name: new RegExp(`^${part}`) }).click();
  } else {
    await page.getByRole('button', { name: 'Open workspace' }).click();
    await page.getByRole('tab', { name: WORKSPACE_TABS[part] }).first().click();
  }
  await expect(page.locator('#job-workspace-pane')).toBeVisible();
}

export async function openTrajectory(page: Page) {
  await page.goto('/source');
  await openView(page, 'trajectory');
}

/** The row under New task's box: its project, and the account the task uses. */
export const taskRow = (page: Page) => page.locator('.ui-task-row');
