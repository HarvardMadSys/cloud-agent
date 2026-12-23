// @vitest-environment jsdom
import { createElement } from 'react';
import { act, cleanup, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ConversationTurnDescription } from '../conversation/conversationTurnNavigation';
import { laterTurns, useDrawnLater } from './laterTurns';

function turn(displayNo: number, text = '', fields: object = {}): ConversationTurnDescription {
  const events = [{ kind: 'message', text }];
  const known = { displayNo, state: 'done', messages: [], fallbackResponses: [], events };
  return { ...known, ...fields } as never;
}
/** Text of so many full lines. */
const lines = (count: number) => Array.from({ length: count }, () => 'x'.repeat(120)).join('\n');
const turns = (count: number, text?: string) =>
  Array.from({ length: count }, (_, index) => turn(index + 1, text));

function Turn({ ms }: { ms?: number }) {
  const { drawn, section } = useDrawnLater(ms);
  return createElement('section', { ref: section, 'aria-label': 'Run' }, drawn ? 'drawn' : null);
}

beforeEach(() => {
  vi.useFakeTimers();
  window.innerHeight = 800;
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe('the turns drawn after those in view', () => {
  it('are none of a conversation that may fit in the view', () => {
    expect(laterTurns([]).size).toBe(0);
    expect(laterTurns(turns(10)).size).toBe(0);
  });

  it('are the ones far above the end, the nearest first', () => {
    // Each of 40 lines, so that one fills the view.
    const later = laterTurns(turns(6, lines(40)));
    expect([...later.keys()]).toEqual([5, 4, 3, 2, 1]);
    const waits = [...later.values()];
    expect(waits).toEqual([...waits].sort((a, b) => a - b));
    // Short ones at the end make room for fewer lines, so more are drawn at once.
    const short = laterTurns([...turns(6, lines(40)), turn(7), turn(8)]);
    expect([...short.keys()]).toEqual([5, 4, 3, 2, 1]);
  });

  it('are judged by what every level of Chat draws in full, and by that once', () => {
    const none = (fields: object, text = '') =>
      laterTurns(Array.from({ length: 6 }, (_, index) => turn(index + 1, text, fields))).size === 0;
    const says = (role: string, more: object = {}) => [{ role, content: lines(40), ...more }];
    expect(none({ messages: says('user') })).toBe(false);
    // The stored copy of the answer is not drawn beside it, and a goal's instruction is closed.
    expect(none({ messages: says('assistant') })).toBe(true);
    expect(none({ messages: says('user', { midTurn: true }) })).toBe(true);
    expect(none({ messages: says('user'), goalTurn: { round: 2 } })).toBe(true);
    expect(none({ fallbackResponses: says('assistant') })).toBe(true);
    // Compact folds what was said before the answer, and all that a failed turn said.
    const said = (text: string) => ({ kind: 'message', text });
    expect(none({ events: [said(lines(40)), said('Done.')] })).toBe(true);
    expect(none({ state: 'failed' }, lines(40))).toBe(true);
    // A line of code does not wrap.
    expect(none({}, 'x'.repeat(120 * 40))).toBe(true);
  });

  it('are drawn once their time has come, and the others at once', () => {
    render(createElement(Turn));
    expect(screen.getByRole('region').textContent).toBe('drawn');
    cleanup();
    render(createElement(Turn, { ms: 66 }));
    act(() => void vi.advanceTimersByTime(65));
    expect(screen.getByRole('region').textContent).toBe('');
    act(() => void vi.advanceTimersByTime(1));
    expect(screen.getByRole('region').textContent).toBe('drawn');
  });

  it('are drawn before that when they come near the view', () => {
    render(createElement(Turn, { ms: 66 }));
    const section = screen.getByRole('region');
    const tell = (skipped: boolean) =>
      act(() => {
        const event = new Event('contentvisibilityautostatechange', { bubbles: true });
        section.dispatchEvent(Object.assign(event, { skipped }));
      });
    tell(true);
    expect(section.textContent).toBe('');
    tell(false);
    expect(section.textContent).toBe('drawn');
  });
});
