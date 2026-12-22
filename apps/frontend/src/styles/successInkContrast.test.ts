import { readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import postcss from 'postcss';
import { describe, expect, it } from 'vitest';
import { inkExpressions, inksUnderAA, SRC } from './colorTestSupport';

/**
 * Success, and the other marks the app draws in green, are written in the
 * success token or in Tailwind's `green` and `emerald` scales. Each green ink
 * is read the way `errorInkContrast.test.ts` reads a red one: in each theme,
 * against each fill its class expression sets for that theme and state, a
 * hover fill against the hover ink, a translucent fill blended over each
 * surface, and every surface when the expression sets no fill. A stylesheet
 * rule that colours text with the success token is read against the
 * background the same rule sets. What fell short before: the success token,
 * then emerald-700, on its own 10% and 15% tints (3.9:1 over a hovered row);
 * the file activity's emerald-600 write and shell chips on an emerald tint
 * (2.9:1); and emerald-600 check marks (3.3:1 on a hovered row).
 *
 * What the walk cannot see, and so does not check: an ink named through a
 * variable, such as the git panel's added line, `${CHANGE_INK.added}` on an
 * emerald tint (the recorded diff draws the same ink on the same tint as a
 * literal, which is read); an arbitrary value such as `text-[#…]`; a
 * stylesheet colour written with `color-mix()` or a bare `var()`; and a tint
 * set on a parent element, since an expression with no fill of its own is
 * read on the surfaces alone.
 */

/** A green ink: a `green-*` or `emerald-*` step or the success token, with any opacity. */
const SUCCESS_INK = /^text-((?:(?:green|emerald)-\d+|status-success)(?:\/.+)?)$/;

/** A theme token as a stylesheet writes it, `rgb(var(--ui-<name>))`, with any opacity. */
const TOKEN = /^rgb\(var\(--ui-([a-z-]+)\)(?:\s*\/\s*([\d.]+))?\)$/;

/** A stylesheet's token colour as the class that paints the same, such as `bg-surface/[0.5]`. */
function asClass(utility: 'text' | 'bg', value: string): string | null {
  const [, name, opacity] = TOKEN.exec(value.trim()) ?? [];
  if (name === undefined) return null;
  return `${utility}-${name}${opacity === undefined ? '' : `/[${opacity}]`}`;
}

/** Each stylesheet rule that sets a green ink, as the classes that paint the same. */
function stylesheetRules(): { where: string; classes: string[] }[] {
  const paths = (readdirSync(SRC, { recursive: true }) as string[]).filter((path) =>
    path.endsWith('.css'),
  );
  return paths.flatMap((path) => {
    const found: { where: string; classes: string[] }[] = [];
    postcss.parse(readFileSync(join(SRC, path), 'utf8')).walkRules((rule) => {
      const classes: string[] = [];
      rule.each((node) => {
        if (node.type !== 'decl' || !/^(?:color|background(?:-color)?)$/.test(node.prop)) return;
        const painted = asClass(node.prop === 'color' ? 'text' : 'bg', node.value);
        if (painted) classes.push(painted);
      });
      if (classes.some((name) => SUCCESS_INK.test(name))) {
        found.push({ where: `${path}:${rule.source?.start?.line}`, classes });
      }
    });
    return found;
  });
}

describe('green inks', () => {
  it('reads every green ink at AA on the grounds it is set on, in both themes', () => {
    const expressions = inkExpressions(SUCCESS_INK);
    // The walk finds the app's success text, so an empty pass means a broken walk.
    expect(expressions.length).toBeGreaterThan(40);
    expect(
      expressions.flatMap(({ where, classes }) =>
        inksUnderAA(classes, SUCCESS_INK).map((failure) => `${where} ${failure}`),
      ),
    ).toEqual([]);
  });

  it('reads the success token at AA where a stylesheet sets it, on the rule’s own background', () => {
    const rules = stylesheetRules();
    // The landing page's demo: a passed check, an opened pull request and added lines.
    expect(rules.length).toBeGreaterThanOrEqual(4);
    expect(rules.some(({ classes }) => classes.some((name) => name.startsWith('bg-')))).toBe(true);
    expect(
      rules.flatMap(({ where, classes }) =>
        inksUnderAA(classes, SUCCESS_INK).map((failure) => `${where} ${failure}`),
      ),
    ).toEqual([]);
  });

  it('finds the green inks that fell short before', () => {
    const at = (classes: string) => inksUnderAA(classes.split(' '), SUCCESS_INK);
    // The success token's old light value, emerald-700, on its own 15% tint.
    expect(at('bg-emerald-700/15 text-emerald-700')).toContain(
      'light: text-emerald-700 on bg-emerald-700/15 on surface-hover, 3.93:1',
    );
    // A write or shell chip, and a check mark with no fill of its own.
    expect(at('bg-emerald-500/15 text-emerald-600 dark:text-emerald-300')).toContain(
      'light: text-emerald-600 on bg-emerald-500/15 on surface-hover, 2.92:1',
    );
    expect(at('text-emerald-600 dark:text-emerald-400')).toContain(
      'light: text-emerald-600 on surface-hover, 3.31:1',
    );
    // A `green-*` step is read too.
    expect(at('text-green-500')).toContain('light: text-green-500 on surface-hover, 2.00:1');
    // A stylesheet's translucent background reads as the class that paints it.
    expect(asClass('bg', 'rgb(var(--ui-status-success) / 0.1)')).toBe('bg-status-success/[0.1]');
    expect(at('bg-emerald-700/[0.1] text-emerald-700')).toContain(
      'light: text-emerald-700 on bg-emerald-700/[0.1] on surface-hover, 4.22:1',
    );
  });
});
