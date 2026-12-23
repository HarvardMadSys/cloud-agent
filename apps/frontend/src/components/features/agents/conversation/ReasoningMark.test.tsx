// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, render } from '@testing-library/react';
import postcss, { type AtRule, type Rule } from 'postcss';
import { afterEach, describe, expect, it } from 'vitest';

import { read } from '@/styles/colorTestSupport';
import { LiveMark } from './LiveMark';
import { ReasoningMark } from './ReasoningMark';

afterEach(cleanup);

const mark = (container: HTMLElement) => container.querySelector('[data-reasoning-mark]');
const leaves = (container: HTMLElement) => container.querySelectorAll('.ui-reasoning-leaf');

describe('ReasoningMark', () => {
  it('is an open book, with no name of its own', () => {
    const { container } = render(<ReasoningMark />);
    expect(mark(container)).toHaveAttribute('data-reasoning-mark', 'rest');
    expect(mark(container)).toHaveAttribute('aria-hidden', 'true');
    expect(container.querySelectorAll('.ui-reasoning-book path')).toHaveLength(2);
    // A long transcript draws hundreds at rest, so one has nothing that could turn.
    expect(leaves(container)).toHaveLength(0);
  });

  it('turns three leaves while the agent thinks', () => {
    const { container } = render(<ReasoningMark thinking />);
    expect(mark(container)).toHaveAttribute('data-reasoning-mark', 'thinking');
    expect(leaves(container)).toHaveLength(3);
  });

  it('is what the agent’s line shows only while it thinks', () => {
    const { container, rerender } = render(<LiveMark said="liveStatus.waiting" />);
    expect(mark(container)).toHaveAttribute('data-reasoning-mark', 'thinking');
    expect(container.querySelector('.ui-pulse')).toBeNull();
    for (const said of ['liveStatus.runningTool', 'liveStatus.receiving', undefined] as const) {
      rerender(<LiveMark said={said} />);
      expect(mark(container)).toBeNull();
      expect(container.querySelectorAll('.ui-pulse')).toHaveLength(1);
    }
  });
});

describe('its animation', () => {
  const css = postcss.parse(read('styles/globals.css'));

  it('moves by transform and opacity alone, which reflow nothing', () => {
    const properties = new Set<string>();
    let found = 0;
    css.walkAtRules('keyframes', (frames: AtRule) => {
      if (!frames.params.startsWith('ui-reasoning-')) return;
      found += 1;
      frames.walkDecls(({ prop }) => void properties.add(prop));
    });
    expect(found).toBe(2);
    expect([...properties].sort()).toEqual(['opacity', 'transform']);
  });

  it('leaves the whole mark drawn, and no leaf over it, without the animations', () => {
    const still: Record<string, string> = {};
    css.walkRules(/\.ui-reasoning-(?:leaf|book)\b/, (rule: Rule) => {
      rule.walkDecls(/^(?:opacity|transform)$/, ({ value, prop }) => {
        still[`${rule.selector} ${prop}`] = value;
      });
    });
    expect(still).toEqual({ '.ui-reasoning-leaf opacity': '0' });
  });
});
