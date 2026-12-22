import { describe, expect, it } from 'vitest';
import { CHIP, CHIP_INK } from '@/components/features/agents/chipInks';
import { inkExpressions, inksUnderAA, splitClass } from './colorTestSupport';

/**
 * A chip, a badge or a notice is text on a tint of a colour: a palette step's
 * fill, often translucent, under an ink of the same palette or a theme
 * token's. This walks every class expression that sets a fill of a palette
 * and reads each ink of that palette, and each token ink, the way
 * `errorInkContrast.test.ts` reads a red one: in each theme, against each fill
 * the expression sets for that theme and state, a hover fill against the
 * hover ink, and a translucent fill blended over each surface, the hovered
 * row's included. `gray` and `zinc` are the app's neutral grounds and text,
 * which `mutedTextContrast.test.ts` reads, so a fill of theirs is no tint.
 *
 * What fell short before, in light mode over a hovered row: the file
 * activity's kind and count chips, a 600 ink on the hue's 500 at 15% (amber
 * 2.5:1, sky 3.1:1, pink 3.4:1, violet 4.2:1); the unknown file kind's muted
 * ink on a slate tint (4.1:1); and the commands list's teal-700 background
 * chip (4.25:1). The chips now take one rule from `CHIP` in `chipInks.ts`.
 *
 * What the walk cannot see, and so does not check: a tint and an ink in
 * different class expressions, such as a tint set on a parent element or
 * named through a variable (`${tone}`), since an expression is read on its own
 * fills alone; an ink of one palette on a tint of another, which is read only
 * where a test of that ink's own colour reads it (red and green); an
 * arbitrary value such as `text-[#…]` or `bg-[…]`; a stylesheet rule; and a
 * tint over a ground other than the four surfaces, such as a chip inside a
 * coloured notice. An icon or a glyph needs only 3:1, but one whose classes
 * set a `text-` ink on a tint is read as text here.
 */

/** A palette step or a theme token as an ink, with any opacity. */
const ANY_INK = /^text-((?:[a-z]+-\d+|muted|foreground|status-[a-z]+)(?:\/.+)?)$/;
/** The neutral palette and its own name in the config (`gray` is zinc). */
const NEUTRAL = new Set(['gray', 'zinc']);

/** The palette a fill in `classes` paints with, neutrals aside. */
function tints(classes: string[]): string[] {
  const found = classes.flatMap((name) => {
    const [, palette] = /^bg-([a-z]+)-\d+(?:\/.+)?$/.exec(splitClass(name).utility) ?? [];
    return palette === undefined || NEUTRAL.has(palette) ? [] : [palette];
  });
  return [...new Set(found)];
}

/** The inks a tint of `palettes` is read with: their own steps and the theme's tokens. */
const inksOn = (palettes: string[]) =>
  new RegExp(
    `^text-((?:(?:${palettes.join('|')})-\\d+|muted|foreground|status-[a-z]+)(?:\\/.+)?)$`,
  );

/** Each ink on a tint in `classes` that reads under AA on a ground it shows on. */
function underAA(classes: string[]): string[] {
  const palettes = tints(classes);
  return palettes.length ? inksUnderAA(classes, inksOn(palettes)) : [];
}

describe('inks on a tint', () => {
  it('reads every ink on a tint of a colour at AA, in both themes', () => {
    const expressions = inkExpressions(ANY_INK).filter(({ classes }) => tints(classes).length);
    // Notices, badges and chips across the app and the admin pages: an empty
    // pass means a broken walk. The settings and admin pages say a state in
    // words beside a dot, with no tint, so they are not among them.
    expect(expressions.length).toBeGreaterThan(40);
    expect(
      expressions.flatMap(({ where, classes }) =>
        underAA(classes).map((failure) => `${where} ${failure}`),
      ),
    ).toEqual([]);
  });

  it('keeps every chip on one rule, at AA on every surface', () => {
    for (const [hue, chip] of Object.entries(CHIP)) {
      const classes = chip.split(' ');
      const ink = CHIP_INK[hue as keyof typeof CHIP_INK];
      expect(ink.split(' '), hue).toEqual([`text-${hue}-800`, `dark:text-${hue}-300`]);
      expect(classes, hue).toEqual(expect.arrayContaining([`bg-${hue}-500/15`, ...ink.split(' ')]));
      expect(underAA(classes), hue).toEqual([]);
    }
    expect(Object.keys(CHIP_INK)).toEqual(Object.keys(CHIP));
    // Slate's dark tint is its 400 at 20%: its 500 at 15% hardly shows on a dark ground.
    expect(CHIP.slate.split(' ')).toContain('dark:bg-slate-400/20');
  });

  it('finds the chips that fell short before', () => {
    const at = (classes: string) => underAA(classes.split(' '));
    for (const [hue, ratio] of [
      ['amber', '2.53'],
      ['sky', '3.14'],
      ['pink', '3.40'],
      ['violet', '4.21'],
    ]) {
      expect(at(`bg-${hue}-500/15 text-${hue}-600 dark:text-${hue}-300`)).toContain(
        `light: text-${hue}-600 on bg-${hue}-500/15 on surface-hover, ${ratio}:1`,
      );
    }
    expect(at('bg-teal-500/15 text-teal-700 dark:text-teal-300')).toEqual([
      'light: text-teal-700 on bg-teal-500/15 on surface-hover, 4.25:1',
    ]);
    // A token ink on a tint is read too, in dark mode as well.
    expect(at('bg-slate-500/10 text-muted dark:bg-slate-400/15')).toEqual([
      'light: text-muted on bg-slate-500/10 on surface-muted, 4.42:1',
      'light: text-muted on bg-slate-500/10 on surface-hover, 4.14:1',
      'dark: text-muted on bg-slate-400/15 on surface-hover, 4.46:1',
    ]);
    // A neutral fill is no tint.
    expect(at('bg-gray-50/60 text-gray-500')).toEqual([]);
  });
});

/**
 * A status word or mark in the Context view: a warning's amber, yellow or
 * orange, a failure's rose, or a status token, read on the fills its
 * expression sets or, with none, on every surface. Red and green are read
 * across the app by their own tests. What fell short before, in light mode:
 * the file activity's amber-600 status words, its "!" on a file with
 * unsettled operations and its capped-scan note (2.8:1 to 3.2:1), and the
 * command list's rose-600 failed figure, failed mark and load error (4.43:1
 * on the muted tile, 4.13:1 on a hovered row). They now take the warning and
 * error tokens. The rest of the app's amber and rose text is not held to AA
 * yet: many class expressions elsewhere, the admin pages' among them, still
 * fall short, and are left to a change of their own. Their number is held to
 * `STATUS_ELSEWHERE`, a maximum that only goes down, so a new one fails.
 */
const STATUS_INK = /^text-((?:(?:amber|yellow|orange|rose)-\d+|status-[a-z]+)(?:\/.+)?)$/;
/** The Context view's sections, where status words are read. */
const CONTEXT = 'components/features/agents/context/';
/**
 * How many class expressions outside the Context view set a status ink under
 * AA. It only goes down: lower it when a change fixes some, and never raise it.
 */
const STATUS_ELSEWHERE = 75;

describe('status words', () => {
  it('reads every status ink in the Context view at AA on the grounds it is set on, in both themes', () => {
    const context = inkExpressions(STATUS_INK).filter(({ where }) => where.startsWith(CONTEXT));
    // The file activity's and the commands' status words, and the dashboard's.
    expect(context.length).toBeGreaterThan(8);
    expect(
      context.flatMap(({ where, classes }) =>
        inksUnderAA(classes, STATUS_INK).map((failure) => `${where} ${failure}`),
      ),
    ).toEqual([]);
  });

  it('lets no more status inks outside the Context view fall under AA', () => {
    const under = new Set(
      inkExpressions(STATUS_INK)
        .filter(
          ({ where, classes }) =>
            !where.startsWith(CONTEXT) && inksUnderAA(classes, STATUS_INK).length,
        )
        .map(({ where }) => where),
    );
    // An empty set means a broken walk: much amber text elsewhere falls short today.
    expect(under.size).toBeGreaterThan(0);
    expect(under.size).toBeLessThanOrEqual(STATUS_ELSEWHERE);
  });

  it('finds the status words in the Context view that fell short before', () => {
    const at = (classes: string) => inksUnderAA(classes.split(' '), STATUS_INK);
    expect(at('text-amber-600 dark:text-amber-400')).toEqual([
      'light: text-amber-600 on surface, 3.19:1',
      'light: text-amber-600 on surface-raised, 3.19:1',
      'light: text-amber-600 on surface-muted, 3.00:1',
      'light: text-amber-600 on surface-hover, 2.80:1',
    ]);
    expect(at('bg-surface-muted text-rose-600 dark:text-rose-400')).toEqual([
      'light: text-rose-600 on bg-surface-muted, 4.43:1',
    ]);
    expect(at('text-status-warning')).toEqual([]);
    expect(at('bg-surface-muted text-status-error')).toEqual([]);
  });
});
