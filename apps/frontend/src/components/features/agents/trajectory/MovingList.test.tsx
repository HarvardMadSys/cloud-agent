// @vitest-environment jsdom

import { cleanup, render } from '@testing-library/react';
import { createRef } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { UI_DURATION_FAST_MS } from '@/lib/motion';
import { MovingList } from './MovingList';

const ROW = 30;
const VIEW = 300;

/** A row's top and height, where a test sets them. */
const places = new Map<string, [number, number]>();

const own = (element: Element) =>
  element.matches('[data-step-key]')
    ? (element as HTMLElement)
    : element.querySelector<HTMLElement>('[data-step-key]');

/** jsdom lays nothing out: rows stand one under another, in the order they are in. */
function rect(element: Element): DOMRect {
  const box = (top: number, height: number) =>
    ({ top, height, bottom: top + height, left: 0, right: 100, width: 100 }) as DOMRect;
  if (element.id === 'page') return box(0, VIEW);
  const row = own(element);
  const place = places.get(row?.dataset.stepKey ?? '');
  if (place) return box(...place);
  const rows = [...document.querySelectorAll('#page [data-step-key]')];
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
    const key = this.querySelector<HTMLElement>('[data-step-key]')?.dataset.stepKey;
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
              <button data-step-key={key} />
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
