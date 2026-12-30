import { describe, expect, it } from 'vitest';
import { AA, contrast, NON_TEXT, surfaces, themeColor, THEMES } from './colorTestSupport';

/**
 * The four states of `tokens/colors.css`: the ink reads at AA on its own tint and on every surface,
 * and so do the page's inks on the tint; a mark shows at 3:1.
 */

const STATES = ['success', 'error', 'warning', 'info'] as const;

/**
 * Amber's mark is lighter, or it would be brown. A dot in it stands beside its word, and a thin
 * outline takes `status-warning-line`.
 */
const LIGHT_MARKS: Record<string, number> = { 'light warning': 2.85 };

describe.each(THEMES)('the states in the %s theme', (theme) => {
  it.each(STATES)('reads the words of %s on its tint and on every surface', (state) => {
    const ink = themeColor(theme, `status-${state}`);
    const tint = themeColor(theme, `status-${state}-tint`);
    for (const [name, ground] of Object.entries({ ...surfaces(theme), tint })) {
      expect(contrast(ink, ground), name).toBeGreaterThanOrEqual(AA);
    }
    for (const page of ['foreground', 'ink-secondary', 'muted']) {
      expect(contrast(themeColor(theme, page), tint), page).toBeGreaterThanOrEqual(AA);
    }
  });

  it.each(STATES)('shows the mark of %s on its tint and on every surface', (state) => {
    const mark = themeColor(theme, `status-${state}-mark`);
    const tint = themeColor(theme, `status-${state}-tint`);
    const least = LIGHT_MARKS[`${theme} ${state}`] ?? NON_TEXT;
    for (const [name, ground] of Object.entries({ ...surfaces(theme), tint })) {
      expect(contrast(mark, ground), name).toBeGreaterThanOrEqual(least);
    }
  });

  it('draws an amber outline at 3:1 on every surface', () => {
    for (const [name, ground] of Object.entries(surfaces(theme))) {
      const line = themeColor(theme, 'status-warning-line');
      expect(contrast(line, ground), name).toBeGreaterThanOrEqual(NON_TEXT);
    }
  });

  it('reads the main button’s label at AA, at rest and under the pointer', () => {
    const label = themeColor(theme, 'accent-fill-foreground');
    for (const fill of ['accent-fill', 'accent-fill-hover']) {
      expect(contrast(label, themeColor(theme, fill)), fill).toBeGreaterThanOrEqual(AA);
    }
  });
});
