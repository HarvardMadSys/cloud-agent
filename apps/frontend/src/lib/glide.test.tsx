// @vitest-environment jsdom

import { render } from '@testing-library/react';
import { useRef } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { UI_DURATION_FAST_MS } from '@/lib/motion';
import {
  clipWhileMoving,
  fadeInPlace,
  glideAround,
  glideGround,
  GlideOnChange,
  glideShift,
  standingUnder,
} from './glide';

/** Where each element is drawn, by its id: jsdom lays nothing out. */
const tops = new Map<string, number>();
let laidOut: (() => void)[] = [];
let animated: { id: string; from: string }[] = [];
let cancelled: string[] = [];
let faded: { id: string; delay?: number }[] = [];

class Observer {
  constructor(private readonly callback: () => void) {}
  observe() {
    laidOut.push(this.callback);
  }
  disconnect() {}
}

function layOut() {
  const callbacks = laidOut;
  laidOut = [];
  callbacks.forEach((callback) => callback());
}

beforeEach(() => {
  tops.clear();
  laidOut = [];
  animated = [];
  cancelled = [];
  faded = [];
  vi.stubGlobal('CSS', { escape: (text: string) => text });
  vi.stubGlobal('ResizeObserver', Observer);
  vi.stubGlobal('matchMedia', () => ({ matches: false }));
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (
    this: HTMLElement,
  ) {
    const top = tops.get(this.id) ?? 0;
    return { top, bottom: top + 20, left: 0, width: 100, height: 20 } as DOMRect;
  });
  Object.defineProperty(HTMLElement.prototype, 'checkVisibility', {
    configurable: true,
    value(this: HTMLElement) {
      return this.isConnected && this.closest('[hidden]') === null;
    },
  });
  HTMLElement.prototype.getAnimations = () => [];
  HTMLElement.prototype.animate = function (this: HTMLElement, frames: unknown, timing: unknown) {
    const [first] = frames as { transform?: string }[];
    let end = () => {};
    if (first.transform) animated.push({ id: this.id, from: first.transform });
    else if (this.id)
      faded.push({ id: this.id, delay: (timing as KeyframeAnimationOptions).delay });
    return {
      playState: 'finished',
      cancel: () => {
        cancelled.push(this.id);
        end();
      },
      finished: new Promise<void>((_, reject) => {
        end = reject;
      }),
    } as unknown as Animation;
  };
});

afterEach(() => {
  // Ends what the test left moving.
  window.dispatchEvent(new Event('wheel'));
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  Reflect.deleteProperty(HTMLElement.prototype, 'checkVisibility');
  Reflect.deleteProperty(HTMLElement.prototype, 'animate');
  Reflect.deleteProperty(HTMLElement.prototype, 'getAnimations');
  Reflect.deleteProperty(document, 'elementsFromPoint');
  document.body.innerHTML = '';
});

function page() {
  document.body.innerHTML = `
    <main id="page">
      <p id="before"></p>
      <section id="box"><div data-block-key="row" id="row"></div></section>
      <p id="after"></p>
    </main>`;
  tops.set('row', 20).set('after', 40);
  return document.getElementById('box')!;
}

describe('glideAround', () => {
  it('slides what moved from where it was, and leaves the rest alone', () => {
    glideAround(page());
    tops.set('after', 140);
    layOut();
    expect(animated).toEqual([{ id: 'after', from: 'translateY(-100px)' }]);
  });

  it('draws a copy of a row that left, which takes no input', () => {
    const box = page();
    glideAround(box);
    document.getElementById('row')!.remove();
    tops.set('after', 20);
    layOut();
    expect(animated).toEqual([{ id: 'after', from: 'translateY(20px)' }]);
    const copy = document.querySelector('[data-exit-ghost]')!;
    expect(copy.hasAttribute('inert')).toBe(true);
    expect(copy.getAttribute('aria-hidden')).toBe('true');
    expect(copy.querySelector('[data-block-key]')).toBeNull();
  });

  it('fades out a chart of thousands of marks as a copy with a few hundred', () => {
    const box = page();
    const card = document.getElementById('row')!;
    const marks = '<button data-step-key="s" style="left: 1%"></button>'.repeat(5000);
    card.innerHTML = `<h2>Overview</h2><div data-marks="">${marks}</div>`;
    glideAround(box, { closing: [card] });
    card.remove();
    tops.set('after', 20);
    layOut();
    const ghost = document.querySelector('[data-exit-ghost]')!;
    expect(ghost.querySelector('h2')).not.toBeNull();
    const drawn = ghost.querySelectorAll('button').length;
    expect(drawn).toBeGreaterThan(300);
    expect(drawn).toBeLessThanOrEqual(400);
    expect(ghost.querySelector('[data-step-key]')).toBeNull();
  });

  it('draws two changes made before either is painted as one, from what was on screen', () => {
    const box = page();
    glideAround(box);
    tops.set('after', 90);
    glideAround(box);
    tops.set('after', 140);
    layOut();
    expect(animated).toEqual([{ id: 'after', from: 'translateY(-100px)' }]);
    glideAround(box);
    tops.set('after', 40);
    layOut();
    expect(animated).toHaveLength(2);
  });

  it('ends every glide when the reader scrolls', () => {
    glideAround(page());
    tops.set('after', 140);
    layOut();
    window.dispatchEvent(new Event('wheel'));
    expect(cancelled).toEqual(['after']);
  });

  it('fades a new section in where it stands, once what slides across it has passed', () => {
    const box = page();
    glideAround(box);
    for (const id of ['crossed', 'clear']) {
      const added = document.createElement('p');
      added.id = id;
      document.getElementById('page')!.append(added);
    }
    tops.set('after', 10).set('crossed', 35).set('clear', 200);
    layOut();
    expect(animated).toEqual([{ id: 'after', from: 'translateY(30px)' }]);
    expect(faded).toEqual([
      { id: 'crossed', delay: UI_DURATION_FAST_MS },
      { id: 'clear', delay: 0 },
    ]);
  });

  it('draws a row that goes from one list to another as one change of both', () => {
    document.body.innerHTML = `
      <main id="page">
        <ul id="one" class="ui-rows"><li id="goes"></li><li id="stays"></li></ul>
        <section id="under"><ul id="two"><li id="there"></li></ul></section>
      </main>`;
    const [one, two] = ['one', 'two'].map((id) => document.getElementById(id)!);
    tops.set('stays', 20).set('under', 100).set('two', 100).set('there', 100);
    for (const list of [one!, two!]) glideAround(list, { rows: [...list.children] });
    two!.prepend(document.getElementById('goes')!);
    // The section goes up by the row its list gets, so its other row stays where it was drawn.
    tops.set('stays', 0).set('under', 80).set('two', 80).set('goes', 80).set('there', 100);
    layOut();
    expect(animated).toContainEqual({ id: 'stays', from: 'translateY(20px)' });
    expect(animated).toContainEqual({ id: 'under', from: 'translateY(20px)' });
    expect(animated).toContainEqual({ id: 'there', from: 'translateY(-20px)' });
    // A bordered list does not cut off the row that starts below its new edge.
    expect(one!.dataset.rowsRising).toBe('');
    expect(two!.dataset.rowsRising).toBeUndefined();
  });

  it.each(['row', 'part'])(
    'moves what is under a %s in a list that grows and then scrolls',
    (id) => {
      document.body.innerHTML = `
      <main id="page">
        <ul id="list" style="overflow-y: auto; max-height: 100px"><li id="row"><p id="part"></p></li><li id="next"></li></ul>
        <p id="after"></p>
      </main>`;
      // Every box is drawn 20 px high, so what is in view of the list starts above 20.
      tops.set('next', 5).set('after', 40);
      glideAround(document.getElementById(id));
      tops.set('next', 15).set('after', 80);
      layOut();
      expect(animated.map(({ id }) => id).sort()).toEqual(['after', 'next']);
    },
  );

  it('does nothing with reduced motion', () => {
    vi.stubGlobal('matchMedia', () => ({ matches: true }));
    glideAround(page());
    expect(laidOut).toHaveLength(0);
  });

  it('reads no shift where nothing is moving', () => {
    expect(glideShift(page())).toBe(0);
  });
});

describe('standingUnder', () => {
  it('names what a part covers on its way, and not what moves with it', () => {
    const box = page();
    const after = document.getElementById('after')!;
    const word = after.appendChild(document.createElement('b'));
    const row = document.getElementById('row')!;
    const under = vi.fn(() => [word, after, row, box, document.body]);
    document.elementsFromPoint = under;
    expect(standingUnder(word, 1, 2)).toEqual([]);
    expect(under).not.toHaveBeenCalled();

    glideAround(box);
    tops.set('after', 90);
    layOut();
    expect(standingUnder(word, 1, 2)).toEqual([row, box, document.body]);
    expect(under).toHaveBeenCalledWith(1, 2);
    // What stands still covers nothing.
    expect(standingUnder(row, 1, 2)).toEqual([]);
  });
});

describe('clipWhileMoving', () => {
  it('cuts a page only for what starts past its end', () => {
    page();
    const root = document.getElementById('page')!;
    // The page is drawn from 0 to 20.
    const at = (top: number, by: number) => ({ to: { top, left: 0, width: 100, height: 5 }, by });
    clipWhileMoving(root, [at(10, 3), at(0, -40)]);
    expect(root.dataset.gliding).toBeUndefined();
    // Something is on its way, or the cut would end at once.
    glideAround(document.getElementById('box'));
    tops.set('after', 140);
    layOut();
    clipWhileMoving(root, [at(10, 40)]);
    expect(root.dataset.gliding).toBe('');
    // A scroller cuts its rows itself, and would lose its place.
    const list = document.getElementById('box')!;
    list.style.overflowY = 'auto';
    clipWhileMoving(list, [at(10, 40)]);
    expect(list.dataset.gliding).toBeUndefined();
  });
});

describe('glideGround', () => {
  it('stretches the ground from the height it was drawn at to its new one', () => {
    page();
    const ground = document.getElementById('before')!;
    const height = vi.spyOn(ground, 'offsetHeight', 'get').mockReturnValue(50);
    glideGround(ground);
    // Pressed twice before a frame, it is stretched once.
    glideGround(ground);
    layOut();
    expect(animated).toEqual([{ id: 'before', from: 'scaleY(0.4)' }]);

    height.mockReturnValue(20);
    glideGround(ground);
    layOut();
    expect(animated).toHaveLength(1);
  });
});

describe('fadeInPlace', () => {
  it('waits for what slides across it, and not with reduced motion', () => {
    page();
    const row = document.getElementById('row')!;
    fadeInPlace(row);
    fadeInPlace(row, true);
    vi.stubGlobal('matchMedia', () => ({ matches: true }));
    fadeInPlace(row, true);
    expect(faded.map(({ delay }) => delay)).toEqual([0, UI_DURATION_FAST_MS, 0]);
    expect(animated).toEqual([]);
  });
});

describe('GlideOnChange', () => {
  function List({ on, enabled, scope }: { on: number; enabled: boolean; scope: string }) {
    const target = useRef<HTMLDivElement>(null);
    return (
      <main>
        <GlideOnChange target={target} on={on} enabled={enabled} scope={scope} />
        <div ref={target} />
        <p id="after" />
      </main>
    );
  }

  it('glides a change the reader watches, and the one just after they stopped', () => {
    const { rerender } = render(<List on={1} enabled scope="a" />);
    rerender(<List on={2} enabled scope="a" />);
    expect(laidOut).toHaveLength(1);
    layOut();
    // The run is over in one commit and its steps fold in the next.
    rerender(<List on={2} enabled={false} scope="a" />);
    rerender(<List on={3} enabled={false} scope="a" />);
    expect(laidOut).toHaveLength(1);
  });

  it('does not glide while history is read, nor to another page', () => {
    const { rerender } = render(<List on={1} enabled={false} scope="a" />);
    rerender(<List on={2} enabled scope="a" />);
    expect(laidOut).toHaveLength(0);
    rerender(<List on={3} enabled scope="b" />);
    expect(laidOut).toHaveLength(0);
  });
});
