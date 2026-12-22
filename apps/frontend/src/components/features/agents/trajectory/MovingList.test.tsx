// @vitest-environment jsdom

import { cleanup, render } from '@testing-library/react';
import { createRef, type RefObject } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { UI_DURATION_FAST_MS } from '@/lib/motion';
import { MovingList } from './MovingList';

const ROW = 30;
const VIEW = 300;

/** A row's top and height, where a test sets them. */
const places = new Map<string, [number, number]>();

const own = (element: Element) =>
  element.matches('[data-step-key], [data-section-key]')
    ? (element as HTMLElement)
    : element.querySelector<HTMLElement>('[data-step-key], [data-section-key]');

/** jsdom lays nothing out: rows stand one under another, in the order they are in. */
function rect(element: Element): DOMRect {
  const inside = element.matches('[data-section]')
    ? [...element.querySelectorAll('[data-step-key], [data-section-key]')].map(rect)
    : [];
  if (inside.length) {
    const [top, bottom] = [inside[0].top, inside.at(-1)!.bottom];
    return { top, bottom, height: bottom - top, left: 0, right: 100, width: 100 } as DOMRect;
  }
  const box = (top: number, height: number) =>
    ({ top, height, bottom: top + height, left: 0, right: 100, width: 100 }) as DOMRect;
  if (element.id === 'page') return box(0, VIEW);
  const row = own(element);
  const place = places.get(row?.dataset.stepKey ?? '');
  if (place) return box(...place);
  const rows = [...document.querySelectorAll('#page :is([data-step-key], [data-section-key])')];
  const at = row ? rows.indexOf(row) : -1;
  return at < 0 ? box(0, 0) : box(at * ROW, ROW);
}

interface Played {
  key?: string;
  from?: string;
  delay?: number;
  duration?: unknown;
}
let played: Played[] = [];
let laidOut: (() => void)[] = [];
let reduced = false;

class Observer {
  private on = true;
  constructor(private readonly callback: () => void) {}
  observe() {
    laidOut.push(() => this.on && this.callback());
  }
  unobserve() {}
  disconnect() {
    this.on = false;
  }
}

const proto = HTMLElement.prototype;
const original = { animate: proto.animate, getAnimations: proto.getAnimations };

beforeEach(() => {
  places.clear();
  played = [];
  laidOut = [];
  reduced = false;
  vi.stubGlobal('ResizeObserver', Observer);
  vi.stubGlobal('matchMedia', () => ({ matches: reduced }));
  vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(function (this: Element) {
    return rect(this);
  });
  vi.spyOn(Element.prototype, 'clientHeight', 'get').mockReturnValue(VIEW);
  proto.getAnimations = () => [];
  proto.animate = function (this: HTMLElement, frames: unknown, timing: unknown) {
    const [first] = frames as { transform?: string }[];
    const { delay, duration } = timing as KeyframeAnimationOptions;
    const key =
      this.dataset.section === undefined
        ? this.querySelector<HTMLElement>('[data-step-key]')?.dataset.stepKey
        : `section ${this.querySelector<HTMLElement>('[data-section-key]')?.dataset.sectionKey}`;
    played.push({ key, from: first.transform, delay, duration });
    return {
      playState: 'finished',
      cancel() {},
      finished: new Promise(() => {}),
      addEventListener() {},
    } as unknown as Animation;
  } as unknown as typeof proto.animate;
});

afterEach(() => {
  cleanup();
  Object.assign(proto, original);
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const layOut = () => laidOut.splice(0).forEach((run) => run());

function page(rows: string[], filter: string | null = null) {
  const list = createRef<MovingList>();
  const content = (keys: string[], on: string | null) => (
    <div id="page" style={{ overflowY: 'auto' }}>
      <section>
        <MovingList ref={list} filter={on}>
          {keys.map((key) => (
            <div key={key}>
              <button data-list-row="" data-step-key={key} />
            </div>
          ))}
        </MovingList>
      </section>
    </div>
  );
  const view = render(content(rows, filter));
  return {
    list,
    draw: (keys: string[], on: string | null = null) => view.rerender(content(keys, on)),
  };
}

const ghosts = () => document.querySelectorAll('[data-exit-ghost]');
const slides = () => played.filter(({ from }) => from !== undefined);
const fades = () => played.filter(({ key, from }) => key !== undefined && from === undefined);

describe('MovingList', () => {
  it('slides the rows a filter keeps and draws those it removes as they fade', () => {
    const { draw } = page(['a', 'b', 'c', 'd']);
    draw(['b', 'd'], 'errors');
    layOut();
    expect(slides()).toMatchObject([
      { key: 'b', from: `translateY(${ROW}px)` },
      { key: 'd', from: `translateY(${2 * ROW}px)` },
    ]);
    expect(ghosts()).not.toHaveLength(0);
    // A copy is no row: nothing finds a step by it.
    expect(document.querySelectorAll('[data-step-key]')).toHaveLength(2);
    ghosts().forEach((ghost) => {
      expect(ghost.hasAttribute('inert') || ghost.querySelector('[inert]')).toBeTruthy();
    });
  });

  it('fades in what a press opens, after the rows that slide across it', () => {
    const { list, draw } = page(['a', 'b']);
    list.current?.expectFold();
    draw(['a', 'a1', 'a2', 'b']);
    layOut();
    expect(slides()).toMatchObject([{ key: 'b', from: `translateY(${-2 * ROW}px)` }]);
    expect(fades()).toMatchObject([
      { key: 'a1', delay: UI_DURATION_FAST_MS },
      { key: 'a2', delay: UI_DURATION_FAST_MS },
    ]);
  });

  it('draws two changes before one layout as one, from what was last on screen', () => {
    const { list, draw } = page(['a', 'b']);
    list.current?.expectFold();
    draw(['a', 'a1', 'b']);
    list.current?.expectFold();
    draw(['a', 'b']);
    layOut();
    expect(played).toEqual([]);
    list.current?.expectFold();
    draw(['a', 'a1', 'b']);
    layOut();
    expect(slides()).toHaveLength(1);
  });

  it('keeps in place the end of a card that is folded from there', () => {
    places.set('card', [-800, 1000]);
    const { list, draw } = page(['card']);
    list.current?.expectFold();
    places.set('card', [100, 100]);
    draw(['card']);
    layOut();
    expect(slides()).toEqual([]);
  });

  describe('with to-do sections', () => {
    /** Each section's header and its rows, as the list draws them. */
    const plan = (list: RefObject<MovingList>, sections: Record<string, string[]>) => (
      <div id="page" style={{ overflowY: 'auto' }}>
        <section id="content">
          <MovingList ref={list} filter={null}>
            {Object.entries(sections).map(([name, keys]) => (
              <div key={name} data-section="">
                <button data-list-row="" data-section-key={name} />
                {keys.map((key) => (
                  <div key={key}>
                    <button data-list-row="" data-step-key={key} />
                  </div>
                ))}
              </div>
            ))}
          </MovingList>
        </section>
      </div>
    );

    it('moves a section as one, and what opens above it waits for its header to pass', () => {
      const list = createRef<MovingList>();
      const view = render(plan(list, { one: [], two: ['b1', 'b2', 'b3'] }));
      list.current?.expectFold();
      view.rerender(plan(list, { one: ['a1', 'a2'], two: ['b1', 'b2', 'b3'] }));
      layOut();
      expect(slides()).toMatchObject([{ key: 'section two', from: `translateY(${-2 * ROW}px)` }]);
      expect(fades()).toMatchObject([
        { key: 'a1', delay: UI_DURATION_FAST_MS },
        { key: 'a2', delay: UI_DURATION_FAST_MS },
      ]);
    });

    it('cuts the page when a section that slides up starts past its end', () => {
      const list = createRef<MovingList>();
      // The second section goes on below the view, where its rows are not measured.
      const below = Array.from({ length: 60 }, (_, at) => `b${at}`);
      const view = render(plan(list, { one: ['a1', 'a2'], two: below }));
      const content = document.getElementById('content')!;
      list.current?.expectFold();
      view.rerender(plan(list, { one: [], two: below }));
      const end = 62 * ROW;
      const real = content.getBoundingClientRect.bind(content);
      content.getBoundingClientRect = () => ({ ...real(), bottom: end }) as DOMRect;
      layOut();
      expect(slides()).toMatchObject([{ key: 'section two', from: `translateY(${2 * ROW}px)` }]);
      expect(content.dataset.gliding).toBe('');
    });

    it('slides rows that are pushed out of view all the way out', () => {
      const list = createRef<MovingList>();
      const more = Array.from({ length: 12 }, (_, at) => `a${at}`);
      const view = render(plan(list, { one: [], two: ['b1', 'b2'] }));
      list.current?.expectFold();
      view.rerender(plan(list, { one: more, two: ['b1', 'b2'] }));
      layOut();
      // The header and rows of the second section, together.
      expect(slides()).toMatchObject([{ key: 'section two', from: `translateY(${-12 * ROW}px)` }]);
    });
  });

  it('draws nothing for a change the reader did not make', () => {
    const { draw } = page(['a', 'b']);
    draw(['a', 'new', 'b']);
    layOut();
    expect(played).toEqual([]);
  });

  it('moves only the rows in view of a long list', () => {
    const all = Array.from({ length: 300 }, (_, at) => `s${at}`);
    const { draw } = page(all);
    draw(
      all.filter((_, at) => at % 2),
      'errors',
    );
    layOut();
    expect(played.length).toBeGreaterThan(0);
    expect(played.length).toBeLessThan((3 * VIEW) / ROW);
  });

  it('only fades in what is new with reduced motion', () => {
    reduced = true;
    const { list, draw } = page(['a', 'b']);
    list.current?.expectFold();
    draw(['a', 'a1', 'b']);
    layOut();
    expect(played).toEqual([
      { key: 'a1', from: undefined, delay: 0, duration: UI_DURATION_FAST_MS },
    ]);
    draw(['b'], 'errors');
    layOut();
    expect(ghosts()).toHaveLength(0);
    expect(slides()).toEqual([]);
  });
});
