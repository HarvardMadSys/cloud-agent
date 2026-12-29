import postcss from 'postcss';
import { expect, it } from 'vitest';
import { GLOBAL_CSS } from './colorTestSupport';

// A tap leaves `:hover` on what it pressed until the next one, and a control then looks chosen.

/** Shown over a hovered control only, or where a tap that leaves it hovered is the point. */
const ALLOWED = [
  // A tapped trick plays.
  '.ui-nimbo-trick:not(:hover) .ui-nimbo-tile *',
  // The base border again, in the system's colours.
  '.ui-tab:hover',
];

it('keeps every hover style to a pointer that can hover', () => {
  const loose: string[] = [];
  postcss.parse(GLOBAL_CSS).walkRules(/:hover/, (rule) => {
    for (let node = rule.parent; node; node = node.parent as typeof node)
      if (node.type === 'atrule' && (node as postcss.AtRule).params.includes('hover: hover'))
        return;
    loose.push(...rule.selectors.filter((selector) => selector.includes(':hover')));
  });
  expect(loose, 'Put it in `@media (hover: hover) and (pointer: fine)`.').toEqual(ALLOWED);
});
