import { readdirSync, readFileSync } from 'node:fs';
import { join, relative } from 'node:path';

import { describe, expect, it } from 'vitest';

/** Pages, sections and facts are laid out with the parts in `components/ui`, not by hand. */

const SOURCE = join(__dirname, '..');

interface Part {
  pattern: RegExp;
  part: string;
  /** The folder it is for, when that is not all of them. */
  within?: string;
}

const ADMIN = 'app/(agents)/admin/';

const PARTS = {
  /** `PageHeader` names a page, `ScreenMessage` one with nothing else to show. */
  title: { pattern: /<h1[\s>]/, part: 'PageHeader or ScreenMessage' },
  /** `Facts` sets a label beside its value. */
  facts: {
    pattern: /<dl className="[^"]*(?<=[\s"])(?:(?:sm:)?grid-cols-\[|space-y-|flex\b)/,
    part: 'Facts',
  },
  /** `ui-card` has the one radius of a card. */
  card: { pattern: /ui-card[^"'`]*rounded-/, part: 'ui-card alone' },
  /** The gray box `ui-card` replaced. */
  box: {
    pattern: /rounded-(?:xl|2xl) border border-gray-200 bg-white p-\d/,
    part: 'ui-card',
  },
  /** `AdminPage` draws the column of a page of the console, and the space between its blocks. */
  column: { pattern: /\bADMIN_COLUMN\b|max-w-\[1440px\]/, part: 'AdminPage' },
  /** `ReadNotice` says why a read of the console failed, and what is from before it. */
  stale: { pattern: /previousRead'|previous read\b|last successful read/, part: 'ReadNotice' },
  /** `LoadMore` reads the next page of a list, and says why that failed. */
  more: {
    pattern: /\b(?:moreLoading|loadingMore) \?|(?:^\s*|>)(?:Load|Show) (?:more|older)\b/,
    part: 'CursorList or LoadMore',
    within: ADMIN,
  },
  /** `RefreshButton` reads a page or a list again, in a page's own words where it has some. */
  refresh: {
    pattern:
      /aria-label=(?:"Refresh|\{t\('\w+\.refresh'\))|(?:^\s*|>)(?:Refresh|\{t\('adminAccounts\.refresh'\)\})(?:<|$)/,
    part: 'RefreshButton',
  },
} satisfies Record<string, Part>;

/** Files that draw a part themselves, and why. */
const ALLOWED: Record<keyof typeof PARTS, Record<string, string>> = {
  title: {
    'components/ui/PageHeader.tsx': 'the part',
    'components/ui/ScreenMessage.tsx': 'the part',
    'components/PublicPageFrame.tsx': 'the name of the app in the bar of a public page',
    'components/features/landing/LandingHero.tsx': 'the landing page',
    'components/features/agents/composer/NewTaskHeading.tsx': 'the greeting over the composer',
    'components/features/agents/job-detail/JobDetailHeader.tsx': "a task's title in its bar",
    'components/features/agents/job-detail/TaskOpeningView.tsx': 'the outline of that bar',
  },
  facts: {
    'app/(agents)/admin/settings/ReviewChangesDialog.tsx': 'a value before and after a change',
    'app/(agents)/admin/users/ConnectedCredentials.tsx': 'two short figures under a credential',
    'app/(agents)/admin/audit/AuditRowDetails.tsx': 'a row of values that are links and code',
    'app/(agents)/admin/hosts/SshKeyFacts.tsx': 'a key and a list of keys, each under its label',
    'components/features/agents/trajectory/OverviewStrip.tsx':
      'one figure, whose label only a screen reader needs',
    'components/features/agents/trajectory/TrajectoryKeysDialog.tsx':
      'an action, and its key at the far end',
  },
  card: {},
  box: {},
  column: {
    'app/(agents)/admin/AdminPage.tsx': 'the part',
    'app/(agents)/admin/AdminNoticePlace.tsx': 'the notices under a page, as wide as it',
    'app/(agents)/admin/AdminSessionOutage.tsx': 'a page drawn before the console is',
    'app/(agents)/admin/AdminOutline.tsx': 'the outline of a page whose code is not here yet',
  },
  stale: {
    'app/(agents)/admin/ReadNotice.tsx': 'the part',
    'app/(agents)/admin/hosts/StaleReadNote.tsx': 'a poll, which gives the time of its last answer',
    'app/(agents)/admin/measurements/MeasurementControlPanel.tsx':
      'a poll, which tries again itself',
  },
  more: { 'app/(agents)/admin/CursorList.tsx': 'the part' },
  refresh: {},
};

function sources(folder: string): string[] {
  return readdirSync(folder, { withFileTypes: true }).flatMap((entry) => {
    const path = join(folder, entry.name);
    if (entry.isDirectory()) return sources(path);
    return entry.name.endsWith('.tsx') && !entry.name.includes('.test.') ? [path] : [];
  });
}

/** Without its comments, which may name what the code does not draw. Lines keep their number. */
const code = (source: string) =>
  source.replace(/(?<![^\s{(])\/\*[\s\S]*?\*\/|(?<!\S)\/\/.*/g, (comment) =>
    comment.replace(/[^\n]/g, ''),
  );

/** The lines that build a part by hand. A dialog's own frame is not a card. */
const lines = (source: string, pattern: RegExp) =>
  code(source)
    .split('\n')
    .flatMap((line, index) =>
      pattern.test(line) && !line.includes('ui-dialog-panel') ? [index + 1] : [],
    );

describe('the parts of a page', () => {
  const files = sources(SOURCE).map((path) => ({
    name: relative(SOURCE, path),
    source: readFileSync(path, 'utf8'),
  }));

  it.each(Object.entries<Part>(PARTS))('%s', (key, { pattern, part, within = '' }) => {
    const allowed = ALLOWED[key as keyof typeof PARTS];
    const places = files.filter(({ name }) => name.startsWith(within));
    const byHand = places.flatMap(({ name, source }) =>
      name in allowed ? [] : lines(source, pattern).map((line) => `${name}:${line}`),
    );
    expect(byHand, `use ${part}`).toEqual([]);
    // An exception that is no longer one goes.
    const drawn = places.filter(({ source }) => pattern.test(code(source))).map(({ name }) => name);
    expect(drawn).toEqual(expect.arrayContaining(Object.keys(allowed)));
  });

  it('finds a part built by hand', () => {
    expect(lines('<h1 className="text-2xl font-semibold">', PARTS.title.pattern)).toEqual([1]);
    expect(lines('<dl className="grid grid-cols-[9rem_1fr]">', PARTS.facts.pattern)).toEqual([1]);
    expect(lines('<dl className="mt-1.5 flex flex-wrap">', PARTS.facts.pattern)).toEqual([1]);
    expect(lines('<dl className="space-y-0.5">', PARTS.facts.pattern)).toEqual([1]);
    expect(lines('"ui-card rounded-2xl"', PARTS.card.pattern)).toEqual([1]);
    expect(lines('"rounded-xl border border-gray-200 bg-white p-4"', PARTS.box.pattern)).toEqual([
      1,
    ]);
    expect(lines('<section className={`${ADMIN_COLUMN} gap-6`}>', PARTS.column.pattern)).toEqual([
      1,
    ]);
    expect(lines("{error} {t('adminAccounts.previousRead')}", PARTS.stale.pattern)).toEqual([1]);
    expect(lines('>\n  Load older turns\n<', PARTS.more.pattern)).toEqual([2]);
    expect(lines("{loadingMore ? 'Loading…' : 'Next'}", PARTS.more.pattern)).toEqual([1]);
    for (const button of [
      '>\n  Refresh\n<',
      "x\n  {t('adminAccounts.refresh')}\n</button>",
      '\n<button type="button">Refresh</button>',
      "\n<button aria-label={t('workspaceFiles.refresh')}>",
    ])
      expect(lines(button, PARTS.refresh.pattern)).toEqual([2]);
  });

  it('looks at what is drawn, and not at comments or at the parts themselves', () => {
    const comments = [
      '/** Rows of the previous read stay. */',
      '{/* From the previous read. */}',
      'const rows = kept; // the previous read',
    ];
    for (const comment of comments) expect(lines(comment, PARTS.stale.pattern)).toEqual([]);
    expect(lines('/*\n * two lines\n */\nthe previous read', PARTS.stale.pattern)).toEqual([4]);
    expect(lines('accept="image/*" title="the previous read"', PARTS.stale.pattern)).toEqual([1]);
    const button = "<RefreshButton label={t('adminAccounts.refresh')} />";
    expect(lines(button, PARTS.refresh.pattern)).toEqual([]);
  });
});
