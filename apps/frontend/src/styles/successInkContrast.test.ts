import postcss from 'postcss';
import { describe, expect, it } from 'vitest';
import { read, inkExpressions, inksUnderAA, sources } from './colorTestSupport';

/**
 * Each green ink, in a class expression or a stylesheet rule, reads at AA on the grounds it shows
 * on (`inksUnderAA`).
 *
 * Not seen: an ink named through a variable, arbitrary values, `color-mix()` or a bare `var()`, and
 * a tint set on a parent element.
 */

const SUCCESS_INK = /^text-((?:(?:green|emerald)-\d+|status-success)(?:\/.+)?)$/;

/** A theme token as a stylesheet writes it, with any opacity. */
const TOKEN = /^rgb\(var\(--ui-([a-z-]+)\)(?:\s*\/\s*([\d.]+))?\)$/;

/** A stylesheet's token colour as the class that paints the same, such as `bg-surface/[0.5]`. */
function asClass(utility: 'text' | 'bg', value: string): string | null {
  const [, name, opacity] = TOKEN.exec(value.trim()) ?? [];
  if (name === undefined) return null;
  return `${utility}-${name}${opacity === undefined ? '' : `/[${opacity}]`}`;
}

function stylesheetRules(): { where: string; classes: string[] }[] {
  return sources(/\.css$/).flatMap((path) => {
    const found: { where: string; classes: string[] }[] = [];
    postcss.parse(read(path)).walkRules((rule) => {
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
    // An empty pass means a broken walk.
    expect(expressions.length).toBeGreaterThan(40);
    expect(
      expressions.flatMap(({ where, classes }) =>
        inksUnderAA(classes, SUCCESS_INK).map((failure) => `${where} ${failure}`),
      ),
    ).toEqual([]);
  });

  it('reads the success token at AA where a stylesheet sets it, on the rule’s own background', () => {
    const rules = stylesheetRules();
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
    expect(at('bg-emerald-700/15 text-emerald-700')).toContain(
      'light: text-emerald-700 on bg-emerald-700/15 on surface-hover, 3.93:1',
    );
    expect(at('bg-emerald-500/15 text-emerald-600 dark:text-emerald-300')).toContain(
      'light: text-emerald-600 on bg-emerald-500/15 on surface-hover, 2.92:1',
    );
    expect(at('text-emerald-600 dark:text-emerald-400')).toContain(
      'light: text-emerald-600 on surface-hover, 3.31:1',
    );
    expect(at('text-green-500')).toContain('light: text-green-500 on surface-hover, 2.00:1');
    expect(asClass('bg', 'rgb(var(--ui-status-success) / 0.1)')).toBe('bg-status-success/[0.1]');
    expect(at('bg-emerald-700/[0.1] text-emerald-700')).toContain(
      'light: text-emerald-700 on bg-emerald-700/[0.1] on surface-hover, 4.22:1',
    );
  });
});
