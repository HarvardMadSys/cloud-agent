// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { quietPointerFocus } from './pointerFocus';

// jsdom has no focus heuristics, so each test says whether the browser would
// show the focus as visible: true for the keyboard, false for a click.
let visible = false;
let unsupported = false;
const matches = Element.prototype.matches;

function List() {
  return (
    <div {...quietPointerFocus}>
      <a href="#first">First conversation</a>
      <button type="button">New task</button>
    </div>
  );
}

beforeEach(() => {
  visible = false;
  unsupported = false;
  vi.spyOn(Element.prototype, 'matches').mockImplementation(function (
    this: Element,
    selector: string,
  ) {
    if (selector !== ':focus-visible') return matches.call(this, selector);
    if (unsupported) throw new SyntaxError(`'${selector}' is not a valid selector`);
    return visible && document.activeElement === this;
  });
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe('quietPointerFocus', () => {
  it('marks a control a click focused until it loses focus', () => {
    render(<List />);
    const row = screen.getByRole('link', { name: 'First conversation' });

    act(() => row.focus());
    expect(row).toHaveAttribute('data-pointer-focus');

    act(() => row.blur());
    expect(row).not.toHaveAttribute('data-pointer-focus');
  });

  it('never marks keyboard focus, even on a control a click focused before', () => {
    render(<List />);
    const row = screen.getByRole('link', { name: 'First conversation' });
    const button = screen.getByRole('button', { name: 'New task' });

    act(() => row.focus());
    expect(row).toHaveAttribute('data-pointer-focus');

    visible = true;
    act(() => button.focus());
    expect(button).not.toHaveAttribute('data-pointer-focus');
    expect(row).not.toHaveAttribute('data-pointer-focus');

    act(() => row.focus());
    expect(row).not.toHaveAttribute('data-pointer-focus');
  });

  it('marks nothing where the browser cannot tell keyboard focus apart', () => {
    unsupported = true;
    render(<List />);
    const row = screen.getByRole('link', { name: 'First conversation' });

    act(() => row.focus());
    expect(row).not.toHaveAttribute('data-pointer-focus');
  });
});
