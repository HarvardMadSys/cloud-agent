// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { createRef, useState } from 'react';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';

import { SearchField, type SearchFieldSize } from './SearchField';

afterEach(cleanup);

test('reports what is typed, and names the input', () => {
  const typed = vi.fn();
  function Field() {
    const [value, setValue] = useState('');
    return (
      <SearchField
        label="Search tasks"
        value={value}
        onChange={(next) => {
          typed(next);
          setValue(next);
        }}
      />
    );
  }
  render(<Field />);
  const input = screen.getByRole('searchbox', { name: 'Search tasks' });
  expect(input).toHaveAttribute('placeholder', 'Search tasks');
  fireEvent.change(input, { target: { value: 'auth' } });
  expect(typed).toHaveBeenCalledWith('auth');
  expect(input).toHaveValue('auth');
});

test('a click on its icon puts the caret in the input, and its ref is the input', () => {
  const ref = createRef<HTMLInputElement>();
  const { container } = render(
    <SearchField ref={ref} label="Search" value="" onChange={() => {}}>
      <button type="button">Close</button>
    </SearchField>,
  );
  expect(ref.current).toBe(screen.getByRole('searchbox'));
  expect(container.querySelector('svg')!.closest('label')!.control).toBe(ref.current);
  // A label may hold no second control.
  expect(screen.getByRole('button').closest('label')).toBeNull();
});

test('its padding belongs to the label, and it dims as a whole when it is off', () => {
  const { container } = render(
    <SearchField disabled label="Search" value="" onChange={() => {}} />,
  );
  const frame = container.firstElementChild!;
  expect(frame.querySelector('label')).toHaveClass('px-2.5', 'self-stretch');
  expect(frame.className).not.toMatch(/(^| )p[xlr]?-/);
  expect(frame).toHaveClass('[&:has(input:disabled)]:opacity-50');
  expect(screen.getByRole('searchbox')).not.toHaveClass('disabled:opacity-50');
});

test('passes on keys, limits and a combobox role', () => {
  const pressed = vi.fn();
  render(
    <SearchField
      size="menu"
      type="text"
      role="combobox"
      aria-expanded="true"
      label="Search"
      placeholder="Find one"
      maxLength={20}
      value=""
      onChange={() => {}}
      onKeyDown={pressed}
    />,
  );
  const input = screen.getByRole('combobox', { name: 'Search' });
  expect(input).toHaveAttribute('placeholder', 'Find one');
  expect(input).toHaveAttribute('maxlength', '20');
  fireEvent.keyDown(input, { key: 'Enter' });
  expect(pressed).toHaveBeenCalledOnce();
});

test.each<SearchFieldSize>(['sm', 'md', 'lg'])('is a touch target at size %s', (size) => {
  const { container } = render(
    <SearchField size={size} label="Search" value="" onChange={() => {}} />,
  );
  expect(container.firstChild).toHaveClass('[@media(pointer:coarse)]:min-h-11');
});

test('says while an input method is composing, and once more when it is done', () => {
  const typed = vi.fn();
  render(<SearchField label="Search" value="" onChange={typed} />);
  const input = screen.getByRole<HTMLInputElement>('searchbox');
  fireEvent.input(input, { target: { value: 'ni' }, isComposing: true });
  expect(typed.mock.calls).toEqual([['ni', true]]);
  fireEvent.compositionEnd(input, { data: 'ni' });
  expect(typed).toHaveBeenLastCalledWith(input.value, false);
});
