import { describe, expect, it } from 'vitest';
import { dayBar, type DayMeasure } from '@/design/colors/charts';
import { contrast, NON_TEXT, surfaces, themeColor, THEMES } from './colorTestSupport';

/** The colour that draws a bar: its outline, or its fill where it has none. */
function edge(classes: string, state: '' | 'group-hover:'): string | undefined {
  const names = classes
    .split(' ')
    .filter((name) => (state ? name.startsWith(state) : !name.includes(':')))
    .map((name) => name.slice(state.length));
  const named = (kind: string) =>
    names.flatMap((name) => new RegExp(`^${kind}-([a-z][\\w-]*)$`).exec(name)?.[1] ?? [])[0];
  return named('outline') ?? named('bg');
}

const bars = (['work', 'cost'] as DayMeasure[]).flatMap((measure) =>
  [false, true].flatMap((shown) =>
    [false, true].map((partial) => ({
      measure,
      shown,
      partial,
      classes: dayBar(shown, partial, 40, measure),
    })),
  ),
);

/**
 * Gold at 3:1 on white is brown. A cost bar at rest is lighter: it stands on the baseline, its
 * figure is read out, and the one under the pointer is darker.
 */
const least = (theme: string, ink: string) =>
  theme === 'light' && ink === 'data-cost' ? 2 : NON_TEXT;

describe("a day's bar", () => {
  it('shows on every surface, a part of a day included, and is not in the accent', () => {
    for (const { shown, partial, classes } of bars) {
      // Opacity would carry the edge below the ink's contrast.
      expect(classes).not.toMatch(/opacity-/);
      expect(classes).not.toMatch(/accent|crimson/);
      for (const state of ['', 'group-hover:'] as const) {
        const ink = edge(classes, state);
        if (state === '' || !shown) expect(ink, classes).toBeDefined();
        if (ink === undefined) continue;
        for (const theme of THEMES) {
          for (const [name, ground] of Object.entries(surfaces(theme))) {
            expect(
              contrast(themeColor(theme, ink), ground),
              `${ink} (shown ${shown}, partial ${partial}, ${state || 'resting'}), ${theme}, on ${name}`,
            ).toBeGreaterThanOrEqual(least(theme, ink));
          }
        }
      }
    }
  });

  it('tells the day read out, a part of a day, and money, apart from the rest', () => {
    expect(new Set(bars.map((bar) => bar.classes)).size).toBe(8);
    expect(bars.map(({ classes }) => edge(classes, ''))).toEqual([
      ...['data-turns', 'data-turns', 'ramp-6', 'ramp-6'],
      ...['data-cost', 'data-cost', 'data-cost-shown', 'data-cost-shown'],
    ]);
  });

  it('outlines a part of a day inside its edge, so a bar is only as tall as its value', () => {
    for (const { classes } of bars) {
      expect(classes).not.toMatch(/(^|\s)border/);
      const width = /(?:^|\s)outline-(\d+)(?:\s|$)/.exec(classes)?.[1];
      if (width) expect(classes.split(' ')).toContain(`-outline-offset-${width}`);
    }
  });

  it('draws nothing for a day with nothing to draw, a part of a day included', () => {
    for (const shown of [false, true]) {
      for (const partial of [false, true]) expect(dayBar(shown, partial, 0)).toBe('');
    }
  });
});
