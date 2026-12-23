// @vitest-environment jsdom
import { fireEvent } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { isAtEnd, scrollEndOf, scrollToOffset, watchReaderScroll } from './scroll';

/** An element 100px high over 500px of content, which records what is written to its offset. */
function scroller(top: number) {
  const element = document.createElement('div');
  const writes: number[] = [];
  Object.defineProperties(element, {
    scrollHeight: { value: 500 },
    clientHeight: { value: 100 },
    scrollTop: {
      get: () => top,
      set: (value: number) => {
        writes.push(value);
        top = value;
      },
    },
  });
  document.body.append(element);
  return { element, writes };
}

afterEach(() => document.body.replaceChildren());

describe('where an element is scrolled to', () => {
  it.each([
    ['its top', 0, { top: 0, max: 400 }, false],
    ['the middle', 250, { top: 250, max: 400 }, false],
    ['its end, less a rounded pixel', 398.5, { top: 398.5, max: 400 }, true],
    // Safari reports the stretch past an end as an offset outside the content.
    ['stretched past its top', -48, { top: 0, max: 400 }, false],
    ['stretched past its end', 460, { top: 400, max: 400 }, true],
  ])('%s', (_, at, end, atEnd) => {
    const { element } = scroller(at);
    expect(scrollEndOf(element)).toEqual(end);
    expect(isAtEnd(scrollEndOf(element))).toBe(atEnd);
  });

  it('is its end when everything fits', () => {
    expect(scrollEndOf({ scrollTop: 0, scrollHeight: 80, clientHeight: 100 })).toEqual({
      top: 0,
      max: 0,
    });
  });
});

describe('scrolling to an offset', () => {
  it('writes once and says that it moved', () => {
    const { element, writes } = scroller(100);
    expect(scrollToOffset(element, 300)).toBe(true);
    expect(scrollToOffset(element, 300)).toBe(false);
    expect(writes).toEqual([300]);
  });

  it.each([
    ['end', 460, 400],
    ['top', -48, 0],
  ])('leaves a stretch past the %s to spring back', (_, at, target) => {
    const { element, writes } = scroller(at);
    expect(scrollToOffset(element, target)).toBe(false);
    expect(writes).toEqual([]);
  });
});

describe('the reader scrolling', () => {
  it('is a wheel, a touch, the scrollbar or a scroll key outside a field', () => {
    const { element } = scroller(0);
    const text = document.createElement('p');
    const field = document.createElement('textarea');
    element.append(text, field);
    const onGesture = vi.fn();
    const unwatch = watchReaderScroll(element, onGesture);

    const counts = (act: () => void) => {
      onGesture.mockClear();
      act();
      return onGesture.mock.calls.length;
    };
    expect(counts(() => fireEvent.wheel(text))).toBe(1);
    expect(counts(() => fireEvent.touchStart(text))).toBe(1);
    expect(counts(() => fireEvent.touchMove(text))).toBe(1);
    expect(counts(() => fireEvent.pointerDown(element))).toBe(1);
    expect(counts(() => fireEvent.keyDown(text, { key: 'PageUp' }))).toBe(1);
    // Pressing content scrolls nothing, and a field keeps its own keys.
    expect(counts(() => fireEvent.pointerDown(text))).toBe(0);
    expect(counts(() => fireEvent.keyDown(text, { key: 'a' }))).toBe(0);
    expect(counts(() => fireEvent.keyDown(field, { key: 'End' }))).toBe(0);

    unwatch();
    expect(counts(() => fireEvent.wheel(text))).toBe(0);
    expect(counts(() => fireEvent.keyDown(text, { key: 'PageUp' }))).toBe(0);
  });
});
