// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';

import { heldScrollTop, holdDisclosure, openedHeight } from './heldDisclosure';

/** A rect whose top `top()` reports, for jsdom, which lays nothing out. */
function stubTop(element: Element, top: () => number): void {
  Object.defineProperty(element, 'getBoundingClientRect', {
    configurable: true,
    value: () => ({ top: top(), bottom: top() + 20, height: 20, left: 0, right: 0, width: 0 }),
  });
}

/** A rect `height()` tall, for what a toggle opens. */
function stubHeight(element: Element, height: () => number): void {
  Object.defineProperty(element, 'getBoundingClientRect', {
    configurable: true,
    value: () => ({ top: 0, bottom: height(), height: height(), left: 0, right: 0, width: 0 }),
  });
}

/** The scroll hook's state at a layout change, holding a reading position. */
function at(generation: number, maxScroll: number, following = false) {
  return { generation, maxScroll, following };
}

/** A scroller at 100px from the top of the window, with one turn and a composer. */
function transcript() {
  document.body.innerHTML = `
    <div id="scroller">
      <section data-turn-key="t1">
        <div data-block-key="t1:calls" id="block">
          <button id="calls" type="button" aria-expanded="false">Show tool calls</button>
        </div>
        <button id="steps" type="button" aria-expanded="false" aria-controls="steps-list">Steps</button>
        <ol id="steps-list"></ol>
        <div id="rest"></div>
        <button id="more" type="button" aria-expanded="false" aria-controls="rest" data-opens-above>4 more</button>
        <button id="menu" type="button" aria-expanded="false" aria-haspopup="menu">More</button>
        <details><summary id="summary"><span id="label">Call details</span></summary></details>
        <button id="plain" type="button">View execution</button>
      </section>
      <div><button id="queue" type="button" aria-expanded="true">Queue</button></div>
    </div>`;
  const scroller = document.getElementById('scroller')!;
  let scrollTop = 400;
  Object.defineProperty(scroller, 'scrollTop', {
    configurable: true,
    get: () => scrollTop,
    set: (value: number) => {
      scrollTop = value;
    },
  });
  stubTop(scroller, () => 100);
  const element = (id: string) => document.getElementById(id)!;
  return { scroller, element };
}

afterEach(() => {
  document.body.innerHTML = '';
  vi.restoreAllMocks();
});

describe('holdDisclosure', () => {
  it('holds a disclosure toggle in a turn where it is on screen', () => {
    const { scroller, element } = transcript();
    stubTop(element('calls'), () => 340);
    expect(holdDisclosure(element('calls'), scroller, 3)).toMatchObject({
      element: element('calls'),
      offset: 240,
      generation: 3,
    });
    // A press inside a summary holds the summary.
    stubTop(element('summary'), () => 380);
    expect(holdDisclosure(element('label'), scroller, 3)).toMatchObject({
      element: element('summary'),
      offset: 280,
    });
  });

  it('holds the place of the last line of a list for the first row it opens', () => {
    const { scroller, element } = transcript();
    const more = element('more');
    stubTop(element('rest'), () => 340);
    stubTop(more, () => 340);
    expect(holdDisclosure(more, scroller, 3)).toMatchObject({
      toggle: more,
      element: element('rest'),
      offset: 240,
    });
    // Open, it is at the end of the rows it is about to close, and stays under the pointer.
    more.setAttribute('aria-expanded', 'true');
    stubTop(more, () => 500);
    expect(holdDisclosure(more, scroller, 3)).toMatchObject({ element: more, offset: 400 });
  });

  it('holds nothing for a menu button, a plain button or a toggle outside the turns', () => {
    const { scroller, element } = transcript();
    expect(holdDisclosure(element('menu'), scroller, 0)).toBeNull();
    expect(holdDisclosure(element('plain'), scroller, 0)).toBeNull();
    expect(holdDisclosure(element('queue'), scroller, 0)).toBeNull();
    expect(holdDisclosure(null, scroller, 0)).toBeNull();
  });
});

describe('heldScrollTop', () => {
  it('moves the page by as much as the toggle moved, within what the scroller can reach', () => {
    const { scroller, element } = transcript();
    let top = 340;
    stubTop(element('calls'), () => top);
    const held = holdDisclosure(element('calls'), scroller, 1);
    // Following the end carried the toggle 250px up with what it opened.
    top = 90;
    expect(heldScrollTop(held, scroller, at(1, 2000))).toBe(150);
    // Where it has not moved, the page stays.
    top = 340;
    expect(heldScrollTop(held, scroller, at(1, 2000))).toBe(400);
    // A fold near the end leaves less to scroll than the toggle needs.
    top = 500;
    expect(heldScrollTop(held, scroller, at(1, 450))).toBe(450);
  });

  it('holds nothing after a later intent, after the hold ran out, or once the toggle is gone', () => {
    const { scroller, element } = transcript();
    const now = vi.spyOn(performance, 'now').mockReturnValue(1000);
    stubTop(element('calls'), () => 340);
    const held = holdDisclosure(element('calls'), scroller, 1);
    expect(heldScrollTop(null, scroller, at(1, 2000))).toBeNull();
    expect(heldScrollTop(held, scroller, at(2, 2000))).toBeNull();
    now.mockReturnValue(1500);
    expect(heldScrollTop(held, scroller, at(1, 2000))).toBe(400);
    now.mockReturnValue(1501);
    expect(heldScrollTop(held, scroller, at(1, 2000))).toBeNull();
    now.mockReturnValue(1000);
    element('calls').remove();
    expect(heldScrollTop(held, scroller, at(1, 2000))).toBeNull();
  });
});

describe('openedHeight', () => {
  it('measures what the toggle names in aria-controls, even when it names it only once open', () => {
    const { scroller, element } = transcript();
    let list = 0;
    stubHeight(element('steps-list'), () => list);
    const steps = holdDisclosure(element('steps'), scroller, 1)!;
    list = 180;
    expect(openedHeight(steps)).toBe(180);

    // Closed, it names nothing; open, a list that was not there at the press.
    const calls = holdDisclosure(element('calls'), scroller, 1)!;
    element('calls').setAttribute('aria-controls', 'steps-list');
    expect(openedHeight(calls)).toBe(180);
  });

  it('measures the block a toggle without aria-controls sits in, and a summary’s details', () => {
    const { scroller, element } = transcript();
    let block = 40;
    stubHeight(element('block'), () => block);
    const calls = holdDisclosure(element('calls'), scroller, 1)!;
    block = 300;
    expect(openedHeight(calls)).toBe(260);

    const details = element('summary').parentElement!;
    let open = 300;
    stubHeight(details, () => open);
    const summary = holdDisclosure(element('label'), scroller, 1)!;
    open = 24;
    expect(openedHeight(summary)).toBe(-276);
  });
});

describe('heldScrollTop while following the end', () => {
  it('lets the transcript follow when what opened leaves the toggle on screen', () => {
    const { scroller, element } = transcript();
    let block = 40;
    stubTop(element('calls'), () => 340);
    stubHeight(element('block'), () => block);
    // 240px below the top of the scroller.
    const held = holdDisclosure(element('calls'), scroller, 1);
    // It opened 200px: following leaves it 40px below the top.
    block = 240;
    expect(heldScrollTop(held, scroller, at(1, 2000, true))).toBeNull();
    // It opened 260px: following would carry it off the top, so it holds.
    block = 300;
    expect(heldScrollTop(held, scroller, at(1, 2000, true))).toBe(400);
    // Holding a reading position, it holds whatever opened.
    block = 60;
    expect(heldScrollTop(held, scroller, at(1, 2000))).toBe(400);
  });
});
