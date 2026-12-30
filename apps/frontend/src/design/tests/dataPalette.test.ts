import { describe, expect, it } from 'vitest';
import { distance, redGreenBlindDistance, themeColor, THEMES } from './colorTestSupport';

/**
 * Colours that touch in a chart are told apart by everyone: an OKLab distance of 15, and of 8 to a
 * reader with red-green colour blindness. Parts that do not touch are named beside their mark, and
 * may be closer.
 */
const APART = 15;
const APART_RED_GREEN = 8;
/** Two blues and the outer rings of a dark dial, each with a gap between and its figure beside. */
const CLOSER: Record<string, number> = {
  'light ramp-3 / ramp-5': 13.8,
  'dark data-turns / data-cpu': 13.8,
};

const TOUCHING: Record<string, string[]> = {
  'the bar of the context window': [
    ...['context-system-prompt', 'context-tool-schemas', 'context-summary', 'context-inject'],
    ...['context-skill', 'context-user', 'context-assistant', 'context-reasoning'],
    ...['context-tool-calls', 'context-tool-results'],
  ],
  'the trend, from the bottom': [
    ...['context-user', 'context-inject', 'context-skill', 'context-summary', 'context-assistant'],
    ...['context-reasoning', 'context-tool-calls', 'context-tool-results'],
  ],
  'the cost of tokens': ['ramp-7', 'ramp-3', 'ramp-5', 'data-cost'],
  'the rings of a dial': ['data-turns', 'data-cpu', 'data-memory'],
  'a nearly full ring beside another': [
    ...['data-turns', 'status-warning-mark', 'data-cpu', 'status-warning-mark', 'data-memory'],
  ],
  'the cells of the sandbox map': ['data-idle', 'data-turns', 'data-in-use', 'data-idle'],
  'the lanes of the trajectory': ['context-user', 'context-reasoning', 'context-tool-results'],
};

describe.each(THEMES)('colours of data in the %s theme', (theme) => {
  it.each(Object.entries(TOUCHING))('tells the neighbours in %s apart', (_, names) => {
    names.slice(1).forEach((name, index) => {
      const pair = [themeColor(theme, names[index]), themeColor(theme, name)] as const;
      const both = `${names[index]} / ${name}`;
      const least = CLOSER[`${theme} ${both}`] ?? APART;
      expect(distance(...pair), both).toBeGreaterThanOrEqual(least);
      expect(redGreenBlindDistance(...pair), `${both}, red-green`).toBeGreaterThanOrEqual(
        APART_RED_GREEN,
      );
    });
  });

  it('steps a ramp in one direction', () => {
    const ground = themeColor(theme, 'surface');
    const steps = [1, 2, 3, 4, 5, 6, 7].map((step) =>
      distance(themeColor(theme, `ramp-${step}`), ground),
    );
    expect(steps).toEqual([...steps].sort((one, other) => one - other));
  });
});
