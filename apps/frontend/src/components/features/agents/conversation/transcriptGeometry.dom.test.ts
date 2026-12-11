// @vitest-environment jsdom
//
// Which boxes `measureTranscript` asks the page for. jsdom has no layout, so
// every turn and row reports a box from a table, and a turn's contents say
// whether the browser skips them. Asking where a row inside a skipped turn is
// would make the browser lay that turn out, so which rows are read at all is
// the behaviour pinned here.

import { describe, expect, it } from 'vitest';

import {
  composerClamp,
  measureTranscript,
  resizedSkippedTurn,
  rowSpanAround,
  rowsCoverView,
} from './transcriptGeometry';

interface TurnSpec {
  key: string;
  top: number;
  skipped?: boolean;
}

/** Turns 1000px tall, each with rows at 0 and 500px, and a count of the rows read. */
function transcript(specs: TurnSpec[]) {
  const container = document.createElement('div');
  const read: string[] = [];
  const box = (top: number, height: number) =>
    ({ top, bottom: top + height, height, left: 0, right: 800, width: 800 }) as DOMRect;
  container.getBoundingClientRect = () => box(0, 1000);
  for (const spec of specs) {
    const turn = document.createElement('section');
    turn.dataset.turnKey = spec.key;
    turn.getBoundingClientRect = () => box(spec.top, 1000);
    for (const offset of [0, 500]) {
      const row = document.createElement('div');
      row.dataset.blockKey = `${spec.key}:${offset}`;
      row.getBoundingClientRect = () => {
        read.push(row.dataset.blockKey!);
        return box(spec.top + offset, 40);
      };
      row.checkVisibility = (options) => !(spec.skipped && options?.contentVisibilityAuto);
      turn.append(row);
    }
    container.append(turn);
  }
  return { container, read };
}

describe('measureTranscript', () => {
  it('reads every turn, and rows only in the turns near the view', () => {
    const { container, read } = transcript([
      { key: 't1', top: 0 },
      { key: 't2', top: 1000 },
      { key: 't3', top: 2000 },
    ]);
    const measured = measureTranscript(container, { top: 1200, bottom: 1800 });

    expect(measured.turns.map((turn) => [turn.key, turn.top])).toEqual([
      ['t1', 0],
      ['t2', 1000],
      ['t3', 2000],
    ]);
    expect(measured.blocks).toEqual([
      { key: 't2:0', top: 1000 },
      { key: 't2:500', top: 1500 },
    ]);
    expect(read).toEqual(['t2:0', 't2:500']);
    expect([...measured.rowTurns]).toEqual(['t2']);
  });

  it('reads no row of a turn the browser skips', () => {
    const { container, read } = transcript([
      { key: 't1', top: 0, skipped: true },
      { key: 't2', top: 1000 },
    ]);
    const measured = measureTranscript(container, { top: 500, bottom: 1500 });

    expect(read).toEqual(['t2:0', 't2:500']);
    expect(measured.turns.map((turn) => turn.skipped)).toEqual([true, false]);
    expect([...measured.rowTurns]).toEqual(['t2']);
  });

  it('reads a skipped turn asked for by name, marking its rows as off screen', () => {
    // A reading anchor in a turn the browser skipped again is still found.
    const { container } = transcript([
      { key: 't1', top: 0, skipped: true },
      { key: 't2', top: 1000 },
    ]);
    const measured = measureTranscript(container, { top: 1200, bottom: 1800, turnKey: 't1' });

    expect(measured.blocks).toEqual([
      { key: 't1:0', top: 0, skipped: true },
      { key: 't1:500', top: 500, skipped: true },
      { key: 't2:0', top: 1000 },
      { key: 't2:500', top: 1500 },
    ]);
    expect([...measured.rowTurns]).toEqual(['t1', 't2']);
  });
});

describe('resizedSkippedTurn', () => {
  it('tells a skipped turn laid out in view from a laid-out turn that grew', () => {
    const specs: TurnSpec[] = [
      { key: 't1', top: 0, skipped: true },
      { key: 't2', top: 1000 },
      { key: 't3', top: 2000 },
      { key: 't4', top: 3000 },
    ];
    const { container } = transcript(specs);
    document.body.append(container);
    const { turns } = measureTranscript(container, { top: 2500, bottom: 3500 });
    // Known for every turn, not only the ones whose rows were read.
    expect(turns.map((turn) => turn.skipped)).toEqual([true, false, false, false]);

    // Turn 2, laid out, grows 500px and moves the turns below it.
    specs[2].top = 2500;
    specs[3].top = 3500;
    expect(resizedSkippedTurn(turns, container)).toBe(false);

    // Turn 1, skipped when measured, is laid out 4000px taller.
    specs[0].skipped = false;
    for (const spec of specs.slice(1)) spec.top += 4000;
    expect(resizedSkippedTurn(turns, container)).toBe(true);

    // The same far above the view: focus that did not scroll laid turn 1 out.
    for (const spec of specs) spec.top -= 6000;
    expect(resizedSkippedTurn(turns, container)).toBe(false);
    container.remove();
  });

  it('does not count a turn that focus laid out without scrolling to it', () => {
    const specs: TurnSpec[] = [
      { key: 't1', top: 0, skipped: true },
      { key: 't2', top: 1000 },
    ];
    const { container } = transcript(specs);
    document.body.append(container);
    const { turns } = measureTranscript(container, { top: 1200, bottom: 1800 });
    const row = container.querySelector<HTMLElement>('[data-block-key="t1:500"]')!;
    row.tabIndex = -1;
    row.focus();

    // Turn 1 is laid out 4000px taller and fills the view, while the row
    // holding focus is 1500px above it.
    specs[0].skipped = false;
    specs[0].top = -2000;
    specs[1].top = 3000;
    expect(resizedSkippedTurn(turns, container)).toBe(false);

    // Focus that scrolled to that row revealed it.
    specs[0].top = -400;
    specs[1].top = 4600;
    expect(resizedSkippedTurn(turns, container)).toBe(true);
    container.remove();
  });
});

describe('the rows a view needs', () => {
  it('reaches a viewport beyond the view each way', () => {
    const span = rowSpanAround(1000, 600);
    expect(span).toEqual({ top: 400, bottom: 2200 });
    expect(rowsCoverView(span, 1000, 600)).toBe(true);
    expect(rowsCoverView(span, 400, 600)).toBe(true);
    expect(rowsCoverView(span, 1700, 600)).toBe(false);
    expect(rowsCoverView(span, 300, 600)).toBe(false);
  });
});

describe('composerClamp', () => {
  it('needs a composer shrink of at least 1px, and a move up of at most 1px more', () => {
    expect(composerClamp(40, 40)).toBe(true);
    expect(composerClamp(41, 40)).toBe(true);
    expect(composerClamp(42, 40)).toBe(false);
    expect(composerClamp(0, 40)).toBe(false);
    expect(composerClamp(1, 0)).toBe(false);
    expect(composerClamp(1, 0.5)).toBe(false);
  });
});
