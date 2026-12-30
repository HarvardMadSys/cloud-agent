// Every screen of the app, before and after sign-in, and what opens over it, written to a folder as
// HTML and as a picture, for `npm run look`. `scripts/look-compare.mjs` says what
// differs between two folders.
import { writeFileSync } from 'node:fs';
import path from 'node:path';
import type { APIRequestContext, Page } from '@playwright/test';
import type { AttemptLog } from '../src/lib/api/agents/spans';
import { NOW } from './lookClock';
import { ADMIN_DETAILS, ADMIN_TABS, routeAdmin } from './adminTabFixtures';
import { routeContext } from './contextFixture';
import { configure, noUnknownCalls } from './fixture';
import { requestsOf, html, openers, RUNNING_AGE, settled } from './lookPage';
import { routeCalls, STEPS } from './lookSteps';
import { expect, test } from './network-change';
import { routeSettings, SETTINGS_TABS } from './settingsFixtures';
import { answer, at, attempt, call, setUp, text } from './turns';
import { routeSignedOut } from './signedOutFixtures';
import { routeOwnerUsage } from './usageFixtures';

const OUT = process.env.LOOK_OUT ?? '';

const LOOKS = [
  { name: 'light', theme: 'light', viewport: { width: 1280, height: 1800 } },
  { name: 'dark', theme: 'dark', viewport: { width: 1280, height: 1800 } },
  { name: 'phone', theme: 'light', viewport: { width: 390, height: 1800 } },
];

interface Screen {
  name: string;
  path: string;
  /** The button that leads to it from `path`. */
  button?: string;
  /** Words that only the screen's answers can put on it, the last to come. */
  answered: string;
  serve?: (page: Page, request: APIRequestContext) => Promise<unknown>;
  /**
   * What no menu button leads to by itself, such as a form, a dialog or an open row: for each, the
   * control to press, then the line of its menu, the tab of its pane or what else it shows.
   */
  press?: Path[];
  /** Also looked at in a phone's width, with what to press there. */
  phone?: Path[];
}

type Path = (string | RegExp)[];

const COMMAND = 'npm test';
const working = attempt([
  ...setUp(),
  answer({}, at(50, 30)),
  text('I will run the tests and read their output.', at(45, 5)),
  call('commandExecution', COMMAND, null, { state: 'open', ...at(12) }),
]);

/** The accounts that the browser holds: one signed in, one not. */
const ACCOUNTS = [
  { id: 'one', label: 'one@example.test', active: false, signed_in: true, agent_access: true },
  { id: 'two', label: 'two@example.test', active: false, signed_in: false, agent_access: false },
];

const FILES = {
  source: 'workspace',
  path: '',
  kind: 'directory',
  entries: [{ name: 'app.ts', path: 'app.ts', kind: 'file', size: 5 }],
};

/** The task `source` with these fields, and with what its one attempt did. */
const task = (fields: object, log: AttemptLog) => (_page: Page, request: APIRequestContext) =>
  configure(request, {
    jobs: { source: { current_attempt_id: 1, ...fields } },
    attempts: [log],
    changes: { source: [{ code: 'M', path: 'src/app.ts' }] },
    files: { '': FILES },
  });

const answeredTask = async (page: Page, request: APIRequestContext) => {
  await task({}, STEPS)(page, request);
  await routeContext(page);
  await routeCalls(page);
};

/** For a browser without a session, at a deployment that also takes phone numbers. */
async function routePublic(page: Page, options: object = {}) {
  await page.context().clearCookies();
  await routeSignedOut(page, {
    phone_signup_enabled: true,
    phone: { enabled: true, default_country_code: '1' },
    ...options,
  });
  await page.route('**/api/v1/auth/accounts', (route) =>
    route.fulfill({ json: { accounts: ACCOUNTS, max_accounts: 5 } }),
  );
}

const PRESSED: Record<string, Path[]> = {
  Account: [['Change email'], ['Change password'], ['Delete account']],
  Environments: [
    ['New environment'],
    ['Edit Fixture environment'],
    ['More actions for Fixture environment', 'Remove'],
  ],
  Integrations: [['Manage GitHub', 'Disconnect GitHub']],
  Memory: [['Project memory'], ['Clear'], ['Edit'], ['Delete']],
  Models: [
    ['Add connection'],
    ['Edit'],
    ['Details for fixture-chat'],
    ['More actions for Fixture connection', 'Delete'],
  ],
  'Plugins & MCPs': [
    ['Add server'],
    ['Server details: Fixture tools'],
    ['Import skill'],
    ['Create skill'],
  ],
  'SSH connections': [
    ['Add server'],
    ['Manage fixture-server', 'Edit'],
    ['Manage fixture-server', 'Delete'],
  ],
  Teams: [['New team'], ['Delete team']],
};

const SCREENS: Screen[] = [
  {
    name: 'new-task',
    path: '/',
    answered: 'Codex · fixture-model · Auto',
    press: [
      ['Search and filter tasks'],
      ['More actions for Source conversation', 'Permanently delete…'],
      ['Account menu: Browser', 'Appearance'],
      ['Account menu: Browser', 'Language'],
      ['Account menu: Browser', 'About'],
      ['Add to message', /^Skills/],
      ['Add to message', /^MCP servers/],
      ['Add to message', /^SSH servers/],
      ['Add to message', /^Goal/],
    ],
    phone: [[/^Expand task list/], ['Add to message', /^Skills/]],
  },
  {
    name: 'task',
    path: '/source',
    answered: 'An empty cart costs nothing now.',
    serve: answeredTask,
    press: [
      ['Task actions', 'Rename'],
      ['Task actions', 'Configure environment'],
      ['Task actions', 'Fork'],
      ['Show to-dos'],
      ['View execution'],
      [/^Changes/],
      ['Open workspace', 'Files'],
      ['Open workspace', 'Terminal'],
      ['Open workspace', 'Environment'],
      [/^Read checkout/],
      [/^Call failed Run npm test/],
      [/^Look for other divisions/],
    ],
    phone: [['Task actions'], ['Task actions', 'Rename'], ['Task actions', 'Files']],
  },
  {
    name: 'task-running',
    path: '/source',
    // The count of a running turn's calls waits for a pause in its records.
    answered: '1 tool call',
    serve: task({ state: 'running', conversation_state: 'running' }, working),
    phone: [],
  },
  {
    name: 'task-failed',
    path: '/source',
    answered: 'The model provider refused it.',
    serve: task(
      {
        state: 'failed',
        conversation_state: 'failed',
        detail: 'The model provider refused it.',
      },
      working,
    ),
    phone: [],
  },
  {
    name: 'task-trajectory',
    path: '/source',
    button: 'trajectory',
    answered: 'Execution overview',
    serve: answeredTask,
    press: [
      ['Execution overview'],
      ['Execution overview', 'Time'],
      ['Execution overview', 'Time', 'Compress gaps'],
      [/^workspace Sandbox setup/],
      [/^assistant I will/],
      [/^assistant I will/, 'Preview'],
      [/^assistant I will/, 'Raw'],
      [/^tool Bash/],
      [/^tool Bash/, 'Payload'],
      [/^tool Bash/, 'Result'],
      [/^tool Bash/, 'Timing'],
      [/^tool Read/, 'Errors 1'],
      [/^tool Agent/],
      [/\bGrep\b/],
      ['Run details ›'],
      ['Run details ›', 'Usage'],
      ['Run details ›', 'Measurements'],
      ['Run details ›', 'Raw'],
    ],
  },
  {
    name: 'task-trajectory-running',
    path: '/source',
    button: 'trajectory',
    answered: 'Execution overview',
    serve: task({ state: 'running', conversation_state: 'running' }, working),
  },
  {
    name: 'task-trajectory-failed',
    path: '/source',
    button: 'trajectory',
    answered: 'Execution overview',
    serve: task({ state: 'failed', conversation_state: 'failed' }, working),
    press: [['Run details ›']],
  },
  {
    name: 'task-context',
    path: '/source?view=context',
    answered: 'What the agent sees now',
    serve: answeredTask,
    press: [
      ['Overview'],
      ['Advanced'],
      ['Advanced', 'Adaptive'],
      [/^Request 33/],
      [/^Reasoning\d/],
      [/^4 smaller parts/],
      [/^Read: app\/pricing/],
      [/^Sources, exclusions/],
      [/^Diagnostics/],
      [/^Diagnostics/, 'Compactions 1'],
      [/^Diagnostics/, 'Show operations on checkout.ts'],
      [/^Diagnostics/, 'Show npm test -- checkout'],
      [/^Diagnostics/, /^Failing npm/],
    ],
    phone: [[/^Diagnostics/, 'Details']],
  },
  {
    name: 'usage',
    path: '/usage',
    answered: 'Activity by day',
    serve: (page) => routeOwnerUsage(page),
    phone: [],
  },
  {
    name: 'landing',
    path: '/',
    answered: 'An admin reviews access after sign-up.',
    serve: (page) => routePublic(page),
    phone: [],
  },
  {
    name: 'login',
    path: '/login',
    answered: 'Accounts on this browser',
    serve: (page) => routePublic(page),
    press: [['Phone code']],
    phone: [],
  },
  {
    name: 'signup',
    path: '/signup',
    answered: 'Be kind.',
    serve: (page) => routePublic(page),
    press: [['Agree'], ['Agree', 'Phone number'], ['Disagree']],
    phone: [['Agree']],
  },
  {
    name: 'terms',
    path: '/terms',
    answered: 'Be kind.',
    serve: (page) => routePublic(page),
    phone: [],
  },
  {
    name: 'first-run',
    path: '/setup/administrator',
    answered: 'Setup code',
    serve: (page) => routePublic(page, { setup_required: true }),
    phone: [],
  },
  {
    name: 'forgot-password',
    path: '/forgot-password',
    answered: 'Send email',
    serve: (page) => routePublic(page),
  },
  {
    name: 'resend-verification',
    path: '/resend-verification',
    answered: 'Send email',
    serve: (page) => routePublic(page),
  },
  {
    name: 'reset-password',
    path: '/reset-password#token=fixture',
    answered: 'Confirm password',
    serve: (page) => routePublic(page),
  },
  {
    name: 'verify-email',
    path: '/verify-email#token=fixture',
    answered: 'Verify email',
    serve: (page) => routePublic(page),
  },
  {
    name: 'accounts',
    path: '/accounts',
    answered: 'one@example.test',
    serve: (page) => routePublic(page),
  },
  ...SETTINGS_TABS.map((tab) => ({
    name: `settings-${path.basename(tab.path)}`,
    path: tab.path,
    answered: tab.answered,
    serve: (page: Page) => routeSettings(page),
    press: PRESSED[tab.name],
    phone: tab.name === 'Models' ? [] : undefined,
  })),
  ...[...ADMIN_TABS, ...ADMIN_DETAILS].map((tab) => ({
    name: `admin-${tab.name.toLowerCase().replaceAll(' ', '-')}`,
    path: tab.path,
    answered: tab.answered,
    serve: (page: Page) => routeAdmin(page),
    phone: tab.name === 'Overview' ? [] : undefined,
  })),
];

/** `Actions for Fixture tools` as part of a file's name. */
const slug = (name: string | RegExp) =>
  (typeof name === 'string' ? name : name.source)
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-|-$/g, '')
    .slice(0, 40);

/** The line of a `<details>`, which has no role of its own. */
const summary = (page: Page, name: string | RegExp) =>
  page.locator('summary').filter({ hasText: name });

/** A press moves the focus, whatever else it does. */
const unfocused = (page: string) => page.replace(' focused=""', '');

for (const look of LOOKS) {
  test.describe(look.name, () => {
    test.use({ viewport: look.viewport });
    test.afterEach(noUnknownCalls);

    for (const screen of SCREENS.filter(({ phone }) => phone || look.name !== 'phone')) {
      test(screen.name, async ({ page, request }) => {
        await page.clock.setFixedTime(NOW);
        // Each load is a first one, but for Nimbo, which has met the reader (`nimboSeen.ts`): what
        // the last look left, such as a draft, would be in the next.
        await page.addInitScript((theme) => {
          if (location.protocol === 'about:') return;
          sessionStorage.clear();
          for (const key of Object.keys(localStorage))
            if (!key.startsWith('agents.nimbo.')) localStorage.removeItem(key);
          localStorage.setItem('agents.theme', theme);
          localStorage.setItem('agents.locale', 'en');
        }, look.theme);
        const requests = requestsOf(page);
        const taken = new Set<string>();
        let before = '';
        /** Writes the page as it is, once it is still. */
        const take = async (...opened: Path) => {
          const now = await settled(page, requests);
          const name = [screen.name, ...opened.map(slug)].join('.');
          let file = name;
          for (let copy = 2; taken.has(file); copy += 1) file = `${name}-${copy}`;
          taken.add(file);
          writeFileSync(path.join(OUT, `${file}.${look.name}.html`), now);
          await page.screenshot({
            path: path.join(OUT, `${file}.${look.name}.png`),
            animations: 'disabled',
            mask: [page.getByText(RUNNING_AGE)],
          });
          expect(unfocused(now) !== before, `"${opened.join(', ')}" opens something`).toBe(true);
          if (opened.length === 0) before = unfocused(now);
        };
        /** Loads the screen anew: a menu that has closed leaves traces of itself. */
        const open = async () => {
          // Playwright never reports the end of a request that a new page cuts off.
          await page.goto('about:blank');
          requests.clear();
          await page.goto(screen.path);
          if (screen.button)
            await page.getByRole('button', { name: screen.button, exact: true }).click();
          await expect
            .poll(async () => (await html(page)).includes(screen.answered), {
              message: `${screen.path} shows "${screen.answered}"`,
            })
            .toBe(true);
          // The browser may report a pointer at rest, which Nimbo then looks at: always report it.
          await page.mouse.move(1, 1);
          await settled(page, requests);
        };

        await screen.serve?.(page, request);
        await open();
        await take();
        // Every signed-in screen has the task list and the account menu: New task's stand for all.
        const workspace = page.locator('#agents-workspace');
        const within =
          screen.path !== '/' && (await workspace.count()) ? workspace : page.locator('body');
        for (const { name, control } of await openers(within)) {
          await open();
          await control.click();
          await take(name);
        }
        for (const names of (look.name === 'phone' ? screen.phone : screen.press) ?? []) {
          await open();
          let shown = before;
          for (const [step, name] of names.entries()) {
            const named = { name, exact: true };
            const tab = page.getByRole('tab', named);
            // A phone has some menus as a sheet, whose rows are buttons.
            const row = page.getByRole('dialog').getByRole('button', named);
            const opened = page.getByRole('menuitem', named).or(row).or(tab);
            const anywhere = page.getByRole('button', named).or(tab).or(summary(page, name));
            await (step && (await opened.count()) ? opened : anywhere).first().click();
            const now = unfocused(await settled(page, requests));
            expect(now !== shown, `"${name}" of "${names.join(', ')}" does something`).toBe(true);
            shown = now;
          }
          await take(...names);
        }
      });
    }
  });
}
