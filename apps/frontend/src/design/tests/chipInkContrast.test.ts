import { describe, expect, it } from 'vitest';
import { CHIP, CHIP_INK } from '@/design/colors/chips';
import { inkExpressions, inksUnderAA, splitClass } from './colorTestSupport';

/**
 * Text on a tint of a colour (a chip, badge or notice) reads at AA: each ink of the tint's palette
 * and each token ink, against each fill its class expression sets. Neutral grounds are
 * `mutedTextContrast.test.ts`'s.
 *
 * Not seen: a tint and an ink set in different class expressions, an ink on another palette's tint,
 * arbitrary values and stylesheet rules.
 */

const ANY_INK = /^text-((?:[a-z]+-\d+|muted|foreground|(?:status|hue)-[a-z]+)(?:\/.+)?)$/;
/** `gray` is zinc in the config. */
const NEUTRAL = new Set(['gray', 'zinc']);

function tints(classes: string[]): string[] {
  const found = classes.flatMap((name) => {
    const { utility } = splitClass(name);
    if (/^bg-(?:status|hue)-[a-z]+-tint(?:\/.+)?$/.test(utility)) return ['status'];
    const [, palette] = /^bg-([a-z]+)-\d+(?:\/.+)?$/.exec(utility) ?? [];
    return palette === undefined || NEUTRAL.has(palette) ? [] : [palette];
  });
  return [...new Set(found)];
}

const inksOn = (palettes: string[]) =>
  new RegExp(
    `^text-((?:(?:${palettes.join('|')})-\\d+|muted|foreground|(?:status|hue)-[a-z]+)(?:\\/.+)?)$`,
  );

function underAA(classes: string[]): string[] {
  const palettes = tints(classes);
  return palettes.length ? inksUnderAA(classes, inksOn(palettes)) : [];
}

describe('inks on a tint', () => {
  it('reads every ink on a tint of a colour at AA, in both themes', () => {
    const expressions = inkExpressions(ANY_INK).filter(({ classes }) => tints(classes).length);
    // An empty pass means a broken walk.
    expect(expressions.length).toBeGreaterThan(20);
    expect(
      expressions.flatMap(({ where, classes }) =>
        underAA(classes).map((failure) => `${where} ${failure}`),
      ),
    ).toEqual([]);
  });

  it('keeps every chip on one rule, at AA on every surface', () => {
    for (const [hue, chip] of Object.entries(CHIP)) {
      const ink = CHIP_INK[hue as keyof typeof CHIP_INK];
      expect(chip, hue).toBe(`${ink.replace(/^text-/, 'bg-')}-tint ${ink}`);
      expect(underAA(chip.split(' ')), hue).toEqual([]);
      // The ink alone, on a surface.
      expect(inksUnderAA([ink], ANY_INK), hue).toEqual([]);
    }
    expect(Object.keys(CHIP_INK)).toEqual(Object.keys(CHIP));
  });

  it('keeps every tone of the shared badge at AA on every surface', () => {
    const file = 'components/ui/Badge.tsx';
    const ink = /^text-((?:accent|secondary|status-[a-z]+)(?:\/.+)?)$/;
    const tones = inkExpressions(ink).filter(({ where }) => where.startsWith(`${file}:`));
    expect(tones).toHaveLength(6);
    expect(tones.flatMap(({ classes }) => inksUnderAA(classes, ink))).toEqual([]);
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
    expect(at('bg-slate-500/40 text-muted dark:bg-slate-400/50')).toEqual([
      'dark: text-muted on bg-slate-400/50 on surface, 3.57:1',
      'dark: text-muted on bg-slate-400/50 on surface-raised, 3.41:1',
      'dark: text-muted on bg-slate-400/50 on surface-muted, 3.71:1',
      'dark: text-muted on bg-slate-400/50 on surface-hover, 3.18:1',
    ]);
    expect(at('bg-gray-50/60 text-gray-500')).toEqual([]);
  });
});

/**
 * A status word or mark read on the fills its expression sets or, with none, on every surface.
 */
const STATUS_INK = /^text-((?:(?:amber|yellow|orange|rose)-\d+|status-[a-z]+)(?:\/.+)?)$/;

describe('status words', () => {
  it('reads every status ink at AA on the grounds it is set on, in both themes', () => {
    const words = inkExpressions(STATUS_INK);
    // An empty pass means a broken walk.
    expect(words.length).toBeGreaterThan(100);
    expect(
      words.flatMap(({ where, classes }) =>
        inksUnderAA(classes, STATUS_INK).map((failure) => `${where} ${failure}`),
      ),
    ).toEqual([]);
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
