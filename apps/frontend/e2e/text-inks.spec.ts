import { type Page } from '@playwright/test';
import { expect, test } from './network-change';

// Only a browser resolves the ink a page's text is drawn in, so the text's
// budget is measured here, in both themes. Most of the app's text was the
// muted ink: two thirds of the characters on the home page. Descriptions,
// labels, table cells, navigation and tool-call text are now the secondary
// ink, and the muted ink is left to timestamps, counts, keyboard hints,
// placeholders and short states. A character's ink is told by its computed
// color.

const at = '2026-10-17T00:00:00Z';
const CALLS = [
  { name: 'Read', input: { file_path: 'apps/frontend/src/styles/globals.css' } },
  { name: 'Grep', input: { pattern: 'text-muted', path: 'apps/frontend/src' } },
  { name: 'Bash', input: { command: 'npm run lint' } },
  { name: 'Edit', input: { file_path: 'apps/frontend/tailwind.config.ts' } },
];
const REPLY = [
  'I read the stylesheet and the Tailwind config.',
  '',
  '- `globals.css` defines the theme variables.',
  '- `tailwind.config.ts` maps them to classes.',
  '',
  'The lint passes after the change.',
].join('\n');
/** A turn's stored events: its calls, from `call_1`, then its reply. */
function storedEvents(
  jobId: string,
  calls: { name: string; input: Record<string, unknown>; parent?: string }[],
) {
  return [
    ...calls.map(({ name, input, parent }, index) => ({
      id: index + 1,
      attempt_id: 1,
      seq: index + 1,
      event_type: 'tool_use',
      payload: {
        id: `call_${index + 1}`,
        name,
        input,
        output: 'ok',
        native_tool_status: 'completed',
        ...(parent ? { parent_tool_use_id: parent } : {}),
      },
      created_at: at,
      job_id: jobId,
      turn_no: 1,
    })),
    {
      id: calls.length + 1,
      attempt_id: 1,
      seq: calls.length + 1,
      event_type: 'message',
      payload: { text: REPLY },
      created_at: '2026-10-17T00:00:05Z',
      job_id: jobId,
      turn_no: 1,
    },
  ];
}
// A run with a to-do list and a subagent, whose rows show once its process
// is open: to-dos, the subagent's call and the two calls it made, then the
// lead's own calls.
const PROCESS_CALLS = [
  {
    name: 'TodoWrite',
    input: {
      todos: [
        {
          content: 'Read the theme variables',
          status: 'completed',
          activeForm: 'Reading the theme variables',
        },
        {
          content: 'Map the inks to Tailwind classes',
          status: 'completed',
          activeForm: 'Mapping the inks to Tailwind classes',
        },
        { content: 'Run the lint', status: 'in_progress', activeForm: 'Running the lint' },
      ],
    },
  },
  {
    name: 'Agent',
    input: {
      description: 'Review the colour tokens',
      prompt: 'Review the colour tokens in globals.css and report any that fail contrast.',
      subagent_type: 'reviewer',
      model: 'fixture-model',
    },
  },
  {
    name: 'Read',
    input: { file_path: 'apps/frontend/src/styles/globals.css' },
    parent: 'call_2',
  },
  { name: 'Grep', input: { pattern: '--ui-', path: 'apps/frontend/src' }, parent: 'call_2' },
  ...CALLS,
];
// The task list in the sidebar, as an account that has used the app sees it.
const TASKS = [
  'Add retries to the webhook sender',
  'Fix the flaky upload test',
  'Move the billing page to the new layout',
  'Write a migration for the audit table',
  'Profile the slow search query',
  'Update the README for the new CLI flags',
];

type Shares = {
  total: number;
  /** Characters in the muted ink, or a gray fainter than the secondary ink. */
  tertiary: number;
  /** Characters in the foreground or secondary ink, or a gray at least as strong. */
  readable: number;
};

/** The page's visible characters, by ink and by size and weight. */
async function shares(page: Page): Promise<Shares> {
  return page.evaluate(() => {
    const root = getComputedStyle(document.documentElement);
    const token = (name: string) => root.getPropertyValue(name).trim().split(/\s+/).map(Number);
    const css = ([r, g, b]: number[]) => `rgb(${r}, ${g}, ${b})`;
    const parse = (color: string) => (color.match(/[\d.]+/g) ?? []).map(Number);
    const linear = (value: number) => {
      const channel = value / 255;
      return channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4;
    };
    const luminance = ([r, g, b]: number[]) =>
      0.2126 * linear(r) + 0.7152 * linear(g) + 0.0722 * linear(b);
    const contrast = (color: number[], under: number[]) => {
      const [high, low] = [luminance(color), luminance(under)].sort((a, b) => b - a);
      return (high + 0.05) / (low + 0.05);
    };
    // What a character is drawn on: the fills of its element and those
    // around it, down to an opaque one or the theme's surface, blended.
    const surface = token('--ui-surface');
    const fillOf = new Map<Element, number[]>();
    const fill = (element: Element | null): number[] => {
      if (!element) return surface;
      const known = fillOf.get(element);
      if (known) return known;
      const [r, g, b, alpha = 1] = parse(getComputedStyle(element).backgroundColor);
      const under = alpha >= 1 ? [] : fill(element.parentElement);
      const color =
        alpha >= 1 ? [r, g, b] : under.map((v, i) => v * (1 - alpha) + [r, g, b][i] * alpha);
      fillOf.set(element, color);
      return color;
    };
    // The theme's three inks are told by their values. The grays the older
    // classes set text in (`text-gray-*` is zinc) count as readable where they
    // are at least as strong on their fill as the secondary ink would be, so
    // white text on a dark button counts, and as muted where they are fainter.
    // Text in a hue, such as a link or a status, counts as neither.
    const readable = new Set([token('--ui-foreground'), token('--ui-ink-secondary')].map(css));
    const tertiary = new Set([css(token('--ui-muted'))]);
    const secondary = token('--ui-ink-secondary');
    const gray = new Set(
      [
        '#ffffff',
        '#fafafa',
        '#f4f4f5',
        '#e4e4e7',
        '#d4d4d8',
        '#a1a1aa',
        '#71717a',
        '#52525b',
        '#3f3f46',
        '#27272a',
        '#18181b',
        '#09090b',
        '#000000',
      ].map((hex) => css([1, 3, 5].map((at) => Number.parseInt(hex.slice(at, at + 2), 16)))),
    );
    const inkOf = (color: string, element: Element) => {
      if (readable.has(color)) return 'readable';
      if (tertiary.has(color)) return 'tertiary';
      if (!gray.has(color)) return null;
      const under = fill(element);
      return contrast(parse(color), under) >= contrast(secondary, under) ? 'readable' : 'tertiary';
    };
    // Text clipped by a scrolling ancestor, or to a 1px box for screen
    // readers, is not on screen.
    const clipOf = new Map<Element, DOMRect>();
    const clip = (element: Element): DOMRect => {
      const known = clipOf.get(element);
      if (known) return known;
      let box = element.parentElement
        ? clip(element.parentElement)
        : new DOMRect(0, 0, innerWidth, innerHeight);
      const style = getComputedStyle(element);
      if (style.overflowX !== 'visible' || style.overflowY !== 'visible') {
        const own = element.getBoundingClientRect();
        const left = Math.max(box.left, own.left);
        const top = Math.max(box.top, own.top);
        box = new DOMRect(
          left,
          top,
          Math.min(box.right, own.right) - left,
          Math.min(box.bottom, own.bottom) - top,
        );
      }
      clipOf.set(element, box);
      return box;
    };
    const found: Shares = { total: 0, tertiary: 0, readable: 0 };
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      const chars = (node.textContent ?? '').replace(/\s+/g, '').length;
      const element = node.parentElement;
      if (chars === 0 || !element || /^(SCRIPT|STYLE|NOSCRIPT|TEMPLATE)$/.test(element.tagName)) {
        continue;
      }
      if (!element.checkVisibility({ opacityProperty: true, visibilityProperty: true })) continue;
      const range = document.createRange();
      range.selectNodeContents(node);
      const box = clip(element);
      const shown = [...range.getClientRects()].some(
        (rect) =>
          Math.min(rect.right, box.right) - Math.max(rect.left, box.left) > 1 &&
          Math.min(rect.bottom, box.bottom) - Math.max(rect.top, box.top) > 1,
      );
      if (!shown) continue;
      const style = getComputedStyle(element);
      found.total += chars;
      const ink = inkOf(style.color, element);
      if (ink) found[ink] += chars;
    }
    return found;
  });
}

/** The shares once two readings a moment apart agree: the page has settled. */
async function settled(page: Page): Promise<Shares> {
  let last = await shares(page);
  for (let attempt = 0; attempt < 20; attempt += 1) {
    await page.waitForTimeout(250);
    const next = await shares(page);
    if (next.total === last.total && next.tertiary === last.tertiary) return next;
    last = next;
  }
  throw new Error('The page did not settle in 5 seconds.');
}

const lead = {
  id: '01LEAD',
  email: 'lead@example.test',
  email_verified: true,
  status: 'active',
  is_admin: true,
  waitlist: {
    status: 'approved',
    purpose: null,
    review_reason: null,
    version: 3,
    submitted_at: '2026-10-20T00:00:00Z',
    reviewed_at: '2026-10-21T00:00:00Z',
  },
  created_at: '2026-10-20T00:00:00Z',
  last_login_at: '2026-11-02T00:00:00Z',
  last_active_at: '2026-11-19T12:00:00Z',
  identity: { label: 'lead@example.test', user_name: 'Grace Hopper', identity_verified: true },
  teams: [{ id: 'team-lab', name: 'Compiler lab', role: 'owner' }],
};
const applicant = {
  ...lead,
  id: '01APPLICANT',
  email: 'applicant@example.test',
  is_admin: false,
  waitlist: {
    ...lead.waitlist,
    status: 'pending',
    purpose: 'Coursework for a systems class, mostly small repositories.',
    reviewed_at: null,
  },
  last_login_at: null,
  last_active_at: null,
  identity: { label: 'applicant@example.test', user_name: null, identity_verified: true },
  teams: [],
};

/** Admin → Users, with two accounts, answered in the page. */
async function asAdministrator(page: Page) {
  await page.route('**/api/v1/session/me', (route) =>
    route.fulfill({
      json: {
        id: 'browser-owner',
        agent_access: { allowed: true, permissions: ['agent.use', 'agent.admin'] },
      },
    }),
  );
  await page.route('**/api/admin/agent/settings', (route) =>
    route.fulfill({
      json: {
        revision: 1,
        definitions: [],
        values: {},
        secret_configured: {},
        setup: { required: false, groups: [], bootstrap_missing: [] },
      },
    }),
  );
  await page.route('**/api/v1/admin/accounts?*', (route) =>
    route.fulfill({
      json: {
        accounts: [lead, applicant],
        total: 2,
        counts: { all: 2, 'admission:pending': 1, 'admission:approved': 1 },
      },
    }),
  );
}

test.use({ viewport: { width: 1084, height: 685 } });

test.beforeEach(async ({ request }) => {
  expect((await request.post('/__fixture/reset')).ok()).toBe(true);
  const config = {
    threadEvents: {
      source: storedEvents('source', CALLS),
      worked: storedEvents('worked', PROCESS_CALLS),
    },
    jobs: {
      worked: {
        title: 'Map the theme inks to classes',
        task_prompt: 'Map the theme inks to classes',
      },
      ...Object.fromEntries(
        TASKS.map((title, index) => [`task-${index + 1}`, { title, task_prompt: title }]),
      ),
    },
  };
  expect((await request.post('/__fixture/config', { data: config })).ok()).toBe(true);
});
test.afterEach(async ({ request }) => {
  expect((await (await request.get('/__fixture/state')).json()).unknown).toEqual([]);
});

// Each screen with the text it shows once its data has loaded.
const SCREENS = [
  {
    name: 'the home page',
    path: '/',
    shown: ['What should the agent do?', 'Other conversation', 'fixture-model'],
  },
  {
    name: "a task's Chat",
    path: '/source',
    shown: ['The lint passes after the change.', 'Show process', 'Other conversation'],
  },
  {
    name: "a task's Chat with its process open",
    path: '/worked',
    shown: ['The lint passes after the change.', 'Show process', 'Other conversation'],
    process: ['Review the colour tokens', 'Map the inks to Tailwind classes', 'Run the lint'],
  },
  {
    name: 'My settings',
    path: '/settings',
    shown: ['Manage your profile and notifications.', 'Profile image', 'Keyboard shortcuts'],
  },
  {
    name: 'Admin → Users',
    path: '/admin/users',
    shown: ['Grace Hopper', 'applicant@example.test', 'Compiler lab'],
    admin: true,
  },
];

async function open(page: Page, screen: (typeof SCREENS)[number], theme: 'light' | 'dark') {
  await page.addInitScript((value) => localStorage.setItem('agents.theme', value), theme);
  if (screen.admin) await asAdministrator(page);
  await page.goto(screen.path);
  for (const text of screen.shown) await expect(page.getByText(text).first()).toBeVisible();
  if (screen.process) {
    // The run's process, and the to-dos pane beside it: its calls, the
    // subagent's row with the calls it made, and each to-do.
    await page.getByText('Show process').first().click();
    await page.getByRole('button', { name: 'Show to-dos' }).click();
    for (const text of screen.process) await expect(page.getByText(text).first()).toBeVisible();
  }
  await expect(page.locator('html')).toHaveClass(theme === 'dark' ? /\bdark\b/ : /^(?!.*\bdark\b)/);
  await page.evaluate(() => document.fonts.ready);
}

for (const theme of ['light', 'dark'] as const) {
  for (const screen of SCREENS) {
    test(`${theme}: keeps the muted ink under 15% of the text on ${screen.name}`, async ({
      page,
    }) => {
      await open(page, screen, theme);
      const found = await settled(page);
      // The page has drawn its text, its task list included: My settings has
      // the least, 393 characters.
      expect(found.total).toBeGreaterThan(200);
      expect(found.tertiary / found.total).toBeLessThan(0.15);
      expect(found.readable / found.total).toBeGreaterThan(0.75);
    });
  }
}
