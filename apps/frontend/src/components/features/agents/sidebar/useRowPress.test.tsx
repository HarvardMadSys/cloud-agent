// @vitest-environment jsdom
import { cleanup, render } from '@testing-library/react';
import { useRef } from 'react';
import { afterEach, expect, it, vi } from 'vitest';
import { useRowPress } from './useRowPress';

afterEach(cleanup);

const opened = vi.fn();
const reached = vi.fn();
// jsdom lays nothing out: what is under the pointer is given here, from the top.
let under: Element[] = [];
document.elementsFromPoint = () => under;
afterEach(() => {
  under = [];
  opened.mockClear();
  reached.mockClear();
});

function List() {
  const list = useRef<HTMLDivElement>(null);
  useRowPress(list);
  return (
    <div ref={list} data-testid="list" onClick={(event) => reached(event.target)}>
      {['a', 'b'].map((name) => (
        <div key={name} data-flip-key={name}>
          <a
            href={`#${name}`}
            aria-current={name === 'b' ? 'page' : undefined}
            onClick={(event) => {
              event.preventDefault();
              opened(name, event.ctrlKey);
            }}
          >
            <span>{name}</span>
          </a>
          <button>Archive {name}</button>
        </div>
      ))}
    </div>
  );
}

function list() {
  const { getByText, getByTestId } = render(<List />);
  const send = (type: string, on: Element, init: MouseEventInit) =>
    on.dispatchEvent(
      new MouseEvent(type, { bubbles: true, cancelable: true, detail: 1, clientY: 100, ...init }),
    );
  return {
    a: getByText('a'),
    b: getByText('b'),
    archive: getByText('Archive a'),
    between: getByTestId('list'),
    press: (on: Element, init: MouseEventInit = {}, pointerType = 'mouse') => {
      const event = new MouseEvent('pointerdown', { bubbles: true, clientY: 100, ...init });
      Object.defineProperty(event, 'pointerType', { value: pointerType });
      on.dispatchEvent(event);
    },
    click: (on: Element, init: MouseEventInit = {}) => send('click', on, init),
  };
}

it('opens the pressed row when the click went to no row, or to the one that came', () => {
  const { a, b, between, press, click } = list();
  press(a);
  click(between, { clientY: 103 });
  expect(opened.mock.calls).toEqual([['a', false]]);

  press(b);
  // The row that came must not open by its address either.
  expect(click(a)).toBe(false);
  expect(opened.mock.calls.slice(1)).toEqual([['b', false]]);
  // One click for each press.
  expect(reached).toHaveBeenCalledTimes(2);
});

it('opens the row that the open task’s row covers as it slides', () => {
  const { a, b, archive, press, click } = list();
  under = [b, b.closest('a')!, archive, a, a.closest('a')!];
  press(b);
  click(b);
  expect(opened.mock.calls).toEqual([['a', false]]);

  // Only the open task's row gives way.
  under = [a, a.closest('a')!, b, b.closest('a')!];
  press(a);
  click(a);
  expect(opened.mock.calls.slice(1)).toEqual([['a', false]]);

  // On its own it is a row like any other, and a control in it is never a press on a row.
  under = [b, b.closest('a')!];
  press(b);
  click(b);
  expect(opened.mock.calls.slice(2)).toEqual([['b', false]]);
});

it('opens the row a finger tapped, however it drifted', () => {
  const { a, b, press, click } = list();
  press(b, {}, 'touch');
  click(a, { clientY: 112 });
  expect(opened.mock.calls).toEqual([['b', false]]);
});

it('keeps the keys held during the click', () => {
  const { a, between, press, click } = list();
  press(a, { ctrlKey: true });
  click(between, { ctrlKey: true });
  expect(opened.mock.calls).toEqual([['a', true]]);
});

it('leaves a click alone on the row pressed, and one with no press of its own', () => {
  const { a, b, between, press, click } = list();
  press(a);
  click(a);
  expect(opened.mock.calls).toEqual([['a', false]]);
  // The browser's own click, which was on the text in the link.
  expect(reached.mock.calls).toEqual([[a]]);
  // That press is over.
  click(between);
  expect(opened).toHaveBeenCalledTimes(1);

  // A press that became a drag has no click; Enter on another row then has no press.
  press(a);
  click(b, { detail: 0 });
  expect(opened.mock.calls.slice(1)).toEqual([['b', false]]);
});

it('opens nothing once the reader has backed out, or from a press beside the link', () => {
  const { a, archive, between, press, click } = list();
  press(a);
  click(between, { clientY: 105 });
  press(a);
  a.dispatchEvent(new WheelEvent('wheel', { bubbles: true }));
  click(between);
  press(archive);
  click(between);
  // The browser took the press for a scroll, or it was another button's.
  press(a);
  a.dispatchEvent(new Event('pointercancel', { bubbles: true }));
  click(between);
  press(a, { button: 2 });
  click(between);
  expect(opened).not.toHaveBeenCalled();
  expect(reached).toHaveBeenCalledTimes(5);
});

it('opens nothing from a row that has left the list', () => {
  const { a, between, press, click } = list();
  const link = a.closest('a')!;
  press(a);
  link.remove();
  click(between);
  expect(opened).not.toHaveBeenCalled();
  expect(reached).toHaveBeenCalledTimes(1);
});
