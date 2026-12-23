// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { useRef } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { moveFocusAmong, stepTarget } from './listKeys';

afterEach(cleanup);

describe('stepTarget', () => {
  const step = (key: string, at: number, options = {}) => stepTarget({ key }, at, 3, options);

  it('moves one item with an arrow, and to the ends with Home and End', () => {
    expect(step('ArrowDown', 0)).toBe(1);
    expect(step('ArrowUp', 2)).toBe(1);
    expect(step('Home', 2)).toBe(0);
    expect(step('End', 0)).toBe(2);
    expect(step('a', 0)).toBeNull();
  });

  it('stops at an end, or wraps past it', () => {
    expect(step('ArrowDown', 2)).toBe(2);
    expect(step('ArrowUp', 0)).toBe(0);
    expect(step('ArrowDown', 2, { wrap: true })).toBe(0);
    expect(step('ArrowUp', 0, { wrap: true })).toBe(2);
  });

  it.each([{ wrap: true }, { wrap: false }])(
    'starts at the end the arrow comes from while there is no current item (%o)',
    (options) => {
      expect(step('ArrowDown', -1, options)).toBe(0);
      expect(step('ArrowUp', -1, options)).toBe(2);
    },
  );

  it('stays in a list that has become shorter, and does nothing in an empty one', () => {
    expect(step('ArrowDown', 7)).toBe(2);
    expect(step('ArrowUp', 7)).toBe(2);
    expect(stepTarget({ key: 'End' }, -1, 0)).toBeNull();
  });

  it('answers only the arrows of its direction, and leaves Back and Forward to the browser', () => {
    expect(step('ArrowRight', 0)).toBeNull();
    expect(step('ArrowDown', 0, { arrows: 'horizontal' })).toBeNull();
    expect(step('ArrowRight', 0, { arrows: 'horizontal' })).toBe(1);
    expect(step('ArrowLeft', 1, { arrows: 'both' })).toBe(0);
    for (const modifier of ['altKey', 'ctrlKey', 'metaKey']) {
      const press = { key: 'ArrowLeft', [modifier]: true };
      expect(stepTarget(press, 1, 3, { arrows: 'both' })).toBeNull();
    }
  });
});

describe('moveFocusAmong', () => {
  function List({ onKey }: { onKey: (moved: boolean) => void }) {
    const field = useRef<HTMLInputElement>(null);
    return (
      <div
        onKeyDown={(event) =>
          onKey(
            moveFocusAmong(event, event.currentTarget.querySelectorAll('li button'), {
              field: field.current,
            }),
          )
        }
      >
        <input ref={field} aria-label="Search" />
        <ul>
          {['One', 'Two'].map((name) => (
            <li key={name}>
              <button type="button">{name}</button>
            </li>
          ))}
        </ul>
        <button type="button" onKeyDown={(event) => event.preventDefault()}>
          Taken
        </button>
      </div>
    );
  }
  const press = (key: string, more = {}) =>
    fireEvent.keyDown(document.activeElement!, { key, ...more });

  it('goes from the search field into the list and back', () => {
    render(<List onKey={vi.fn()} />);
    const field = screen.getByRole('textbox', { name: 'Search' });
    field.focus();
    expect(press('ArrowDown')).toBe(false);
    expect(screen.getByRole('button', { name: 'One' })).toHaveFocus();
    press('End');
    expect(screen.getByRole('button', { name: 'Two' })).toHaveFocus();
    press('Home');
    press('ArrowUp');
    expect(field).toHaveFocus();
    // Up from the field goes nowhere.
    press('ArrowUp');
    expect(field).toHaveFocus();
  });

  it('leaves the caret’s keys, an input method’s and one already answered alone', () => {
    const onKey = vi.fn();
    render(<List onKey={onKey} />);
    const field = screen.getByRole('textbox', { name: 'Search' });
    field.focus();
    for (const [key, more] of [
      ['Home', {}],
      ['End', {}],
      ['ArrowDown', { isComposing: true }],
      ['ArrowDown', { keyCode: 229 }],
    ] as const) {
      expect(press(key, more)).toBe(true);
    }
    expect(field).toHaveFocus();
    screen.getByRole('button', { name: 'Taken' }).focus();
    press('ArrowDown');
    expect(screen.getByRole('button', { name: 'Taken' })).toHaveFocus();
    expect(onKey.mock.calls.flat()).toEqual([false, false, false, false, false]);
  });
});
