import { describe, expect, it } from 'vitest';
import { CHANGE_INK } from '@/components/features/agents/changeInks';
import { inkExpressions, inksUnderAA } from './colorTestSupport';

/**
 * Errors and deletions are written in the error scale, Tailwind's `red` as the
 * config maps it, or in the error token. A red ink is checked against the
 * ground it is set on, as the components set both: this walks every class
 * expression that sets a red ink and reads each ink in each theme against
 * each fill the same expression sets for that theme and state. A fill set on
 * hover is read against the ink set on hover, or the resting ink if there is
 * none. An expression that sets no fill of its own is read against every
 * surface of its theme, the hovered row's included. A translucent fill is
 * blended over each surface. The steps that fell short before: red-600 text on
 * a hovered red-100 button (4.2:1) and the red-500 deletion counts (3.7:1).
 * The inks of a change, the counts of lines it adds and deletes and a file's
 * status, are read on every surface the same way; the green additions beside
 * the deletion counts were emerald-600 (3.8:1).
 */

/** A red ink: a `red-*` step or the error token, with any opacity. */
const ERROR_INK = /^text-((?:red-\d+|status-error)(?:\/.+)?)$/;
/** Any palette step or status token as an ink, with any opacity. */
const PALETTE_INK = /^text-((?:[a-z]+-\d+|status-[a-z]+)(?:\/.+)?)$/;

/** Each ink in `classes` (a red one, unless `inks` says) under AA on a ground it shows on. */
const underAA = (classes: string[], inks: RegExp = ERROR_INK) => inksUnderAA(classes, inks);

/**
 * Admin class expressions under AA that predate the error scale, named by file
 * and line: their pages' own changes were in flight when it changed. The admin
 * danger button's hover fill, the error at 20% over the muted or raised
 * ground, leaves its ink at 4.3:1, as the old red did. The list only shrinks.
 */
const ADMIN_PENDING = ['app/(agents)/admin/hosts/compute-ui.tsx:20'];

/** Every class expression in the app that sets a red ink, with where it is. */
const redExpressions = () => inkExpressions(ERROR_INK);

describe('red inks', () => {
  it('reads every red ink at AA on the grounds it is set on, in both themes', () => {
    const expressions = redExpressions();
    // The walk finds the app's error text, so an empty pass means a broken walk.
    expect(expressions.length).toBeGreaterThan(100);
    const failing = expressions.filter(({ classes }) => underAA(classes).length);
    const listed = (where: string) => ADMIN_PENDING.includes(where);
    expect(
      failing
        .filter(({ where }) => !listed(where))
        .flatMap(({ where, classes }) => underAA(classes).map((failure) => `${where} ${failure}`)),
    ).toEqual([]);
    // Each admin expression listed is still under AA; a fixed one leaves the list.
    expect(
      ADMIN_PENDING.filter((where) => !failing.some((found) => found.where === where)),
    ).toEqual([]);
  });

  it('reads the inks of a change at AA on every surface, in both themes', () => {
    for (const [kind, ink] of Object.entries(CHANGE_INK)) {
      expect(underAA(ink.split(' '), PALETTE_INK), kind).toEqual([]);
    }
    // What the addition counts and a modified file's label were drawn in.
    for (const [ink, ratio] of [
      ['text-emerald-600', '3.77'],
      ['text-amber-600', '3.19'],
    ]) {
      expect(underAA([ink], PALETTE_INK)).toContain(`light: ${ink} on surface, ${ratio}:1`);
    }
  });

  it('finds a red ink under AA on its fill, its hover fill or a surface', () => {
    const at = (classes: string) => underAA(classes.split(' '));
    // With no `dark:` half, the classes show in dark mode too.
    expect(at('bg-red-50 text-red-600 hover:bg-red-100')).toEqual([
      'light: text-red-600 on bg-red-100, 4.21:1',
      'dark: text-red-600 on bg-red-100, 4.21:1',
    ]);
    expect(at('text-red-500 dark:text-red-400')).toEqual(
      ['surface', 'surface-raised', 'surface-muted', 'surface-hover'].map((name) =>
        expect.stringMatching(new RegExp(`^light: text-red-500 on ${name}, `)),
      ),
    );
    // A dark ink with no dark fill sits on the dark surfaces.
    expect(at('text-red-700 dark:text-red-700')).toContainEqual(
      expect.stringMatching(/^dark: text-red-700 on surface, /),
    );
    // The hover ink is read on the hover fill.
    expect(
      at(
        'text-muted hover:bg-red-50 hover:text-red-600 dark:hover:bg-red-500/10 dark:hover:text-red-300',
      ),
    ).toEqual([]);
    // A light ink on its own dark fill, in both themes.
    expect(at('bg-red-950 text-red-100')).toEqual([]);
    // A translucent fill is blended over each surface.
    expect(at('bg-red-50 text-red-700 dark:bg-red-500/10 dark:text-red-400')).toEqual([]);
  });
});
