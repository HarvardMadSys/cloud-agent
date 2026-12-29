// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { followTouchKeyboard, safeInset } from './windowEdges';

const WINDOW = 844;
const root = document.documentElement;
const property = (name: string) => root.style.getPropertyValue(name);
let stop = () => {};

/** A window whose view a keyboard, or a pinch, can make smaller. */
function viewOf(first: { height: number; offsetTop?: number; scale?: number }) {
  const view = Object.assign(new EventTarget(), { offsetTop: 0, scale: 1, ...first });
  vi.stubGlobal('visualViewport', view);
  vi.spyOn(root, 'clientHeight', 'get').mockReturnValue(WINDOW);
  return (next: Partial<typeof first>, by: 'resize' | 'scroll' = 'resize') => {
    Object.assign(view, next);
    view.dispatchEvent(new Event(by));
  };
}
const edges = () => [property('--ui-view-top'), property('--ui-view-bottom')];

beforeEach(() => {
  Element.prototype.scrollIntoView = vi.fn();
});
afterEach(() => {
  stop();
  root.removeAttribute('style');
  document.body.replaceChildren();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it('keeps the layers above a keyboard laid over the window, and moves them with the view', () => {
  const change = viewOf({ height: WINDOW });
  stop = followTouchKeyboard();
  expect(edges()).toEqual(['0px', '0px']);

  change({ height: 508 });
  expect(edges()).toEqual(['0px', '336px']);
  // The keyboard covers the home bar.
  expect(property('--ui-safe-bottom')).toBe('0px');

  change({ offsetTop: 100 }, 'scroll');
  expect(edges()).toEqual(['100px', '236px']);
  // Past the end, as a finger can pull it.
  change({ offsetTop: 400 }, 'scroll');
  expect(edges()).toEqual(['336px', '0px']);

  change({ height: WINDOW, offsetTop: 0 });
  expect(edges()).toEqual(['0px', '0px']);
  expect(property('--ui-safe-bottom')).toBe('');
});

it('brings the field back into view once, as the keyboard comes', () => {
  const field = document.body.appendChild(document.createElement('textarea'));
  field.focus();
  const change = viewOf({ height: WINDOW });
  stop = followTouchKeyboard();
  change({ height: 508 });
  change({ offsetTop: 60 }, 'scroll');
  change({ height: 480 });
  expect(field.scrollIntoView).toHaveBeenCalledTimes(1);
  expect(field.scrollIntoView).toHaveBeenCalledWith({ block: 'nearest' });
});

it.each([
  ['a pinch', { height: 422, scale: 2, offsetTop: 200 }],
  ['a bar of the browser', { height: WINDOW - 30 }],
  ['a view taller than the page', { height: WINDOW + 60 }],
])('takes %s for no keyboard', (_, view) => {
  const change = viewOf({ height: WINDOW });
  stop = followTouchKeyboard();
  change(view);
  expect(edges()).toEqual(['0px', '0px']);
});

it('stops when asked, and does nothing in a browser without a visual viewport', () => {
  const change = viewOf({ height: WINDOW });
  followTouchKeyboard()();
  change({ height: 508 });
  expect(edges()).toEqual(['0px', '0px']);

  vi.stubGlobal('visualViewport', undefined);
  expect(followTouchKeyboard()).not.toThrow();
});

it('reads how much of an edge is covered', () => {
  root.style.setProperty('--ui-safe-bottom', '34px');
  expect(safeInset('bottom')).toBe(34);
  expect(safeInset('top')).toBe(0);
});
