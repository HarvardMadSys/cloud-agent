import { describe, expect, it } from 'vitest';
import { CHANGE_INK } from '@/components/features/agents/changeInks';
import { inkExpressions, inksUnderAA } from './colorTestSupport';

/**
 * Each red ink a class expression sets reads at AA on the grounds it shows on (`inksUnderAA`), as
 * do the inks of a change: the counts of lines it adds and deletes and a file's status.
 */

const ERROR_INK = /^text-((?:red-\d+|status-error)(?:\/.+)?)$/;
const PALETTE_INK = /^text-((?:[a-z]+-\d+|status-[a-z]+)(?:\/.+)?)$/;

const underAA = (classes: string[], inks: RegExp = ERROR_INK) => inksUnderAA(classes, inks);

/** Expressions still under AA. The list only shrinks. */
const ADMIN_PENDING: string[] = [];

const redExpressions = () => inkExpressions(ERROR_INK);

describe('red inks', () => {
  it('reads every red ink at AA on the grounds it is set on, in both themes', () => {
    const expressions = redExpressions();
    // An empty pass means a broken walk.
    expect(expressions.length).toBeGreaterThan(100);
    const failing = expressions.filter(({ classes }) => underAA(classes).length);
    const listed = (where: string) => ADMIN_PENDING.includes(where);
    expect(
      failing
        .filter(({ where }) => !listed(where))
        .flatMap(({ where, classes }) => underAA(classes).map((failure) => `${where} ${failure}`)),
    ).toEqual([]);
    expect(
      ADMIN_PENDING.filter((where) => !failing.some((found) => found.where === where)),
    ).toEqual([]);
  });

  it('reads the inks of a change at AA on every surface, in both themes', () => {
    for (const [kind, ink] of Object.entries(CHANGE_INK)) {
      expect(underAA(ink.split(' '), PALETTE_INK), kind).toEqual([]);
    }
    for (const [ink, ratio] of [
      ['text-emerald-600', '3.77'],
      ['text-amber-600', '3.19'],
    ]) {
      expect(underAA([ink], PALETTE_INK)).toContain(`light: ${ink} on surface, ${ratio}:1`);
    }
  });

  it('finds a red ink under AA on its fill, its hover fill or a surface', () => {
    const at = (classes: string) => underAA(classes.split(' '));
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
    expect(
      at(
        'text-muted hover:bg-red-50 hover:text-red-600 dark:hover:bg-red-500/10 dark:hover:text-red-300',
      ),
    ).toEqual([]);
    expect(at('bg-red-950 text-red-100')).toEqual([]);
    expect(at('bg-red-50 text-red-700 dark:bg-red-500/10 dark:text-red-400')).toEqual([]);
  });
});
