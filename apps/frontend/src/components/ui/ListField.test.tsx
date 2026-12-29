// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { ListField } from './ListField';

afterEach(cleanup);

function Harness({
  entries: first = ['example.edu', 'example.org'],
  onChange,
  ordered,
}: {
  entries?: string[];
  onChange?: (entries: string[]) => void;
  ordered?: boolean;
}) {
  const [entries, setEntries] = useState<string[]>(first);
  return (
    <>
      <label htmlFor="domains">Domains</label>
      <ListField
        id="domains"
        label="Domains"
        ordered={ordered}
        entries={entries}
        onChange={(next) => {
          setEntries(next);
          onChange?.(next);
        }}
      />
      <button type="button">Elsewhere</button>
    </>
  );
}

const input = () => screen.getByRole('textbox', { name: 'Domains' });
const shown = () =>
  within(screen.getByRole('list', { name: 'Domains' }))
    .queryAllByRole('listitem')
    .map((item) => item.textContent);

const type = (text: string) => fireEvent.change(input(), { target: { value: text } });
/** On whatever has the focus. */
const press = (key: string, held = {}) =>
  fireEvent.keyDown(document.activeElement!, { key, ...held });
const paste = (text: string) =>
  fireEvent.paste(input(), { clipboardData: { getData: () => text } });

describe('ListField', () => {
  it('adds what is typed with Enter, a comma and leaving the field', () => {
    render(<Harness entries={[]} />);
    act(() => input().focus());
    type('one.example');
    press('Enter');
    type('two.example');
    press(',');
    type('three.example');
    expect(shown()).toEqual(['one.example', 'two.example']);
    expect(input()).toHaveValue('three.example');
    act(() => screen.getByRole('button', { name: 'Elsewhere' }).focus());
    expect(shown()).toEqual(['one.example', 'two.example', 'three.example']);
    expect(input()).toHaveValue('');
  });

  it('adds each part of a pasted text and drops doubles', () => {
    render(<Harness />);
    paste('a.example, example.edu\nb.example  a.example');
    expect(shown()).toEqual(['example.edu', 'example.org', 'a.example', 'b.example']);
  });

  it('leaves a pasted text of one part to the input', () => {
    render(<Harness />);
    // True where nothing prevented the browser's own paste.
    expect(paste('a.example')).toBe(true);
    expect(shown()).toHaveLength(2);
  });

  it('removes the last entry with Backspace in the empty input, which keeps the focus', () => {
    render(<Harness />);
    act(() => input().focus());
    press('Backspace');
    expect(shown()).toEqual(['example.edu']);
    expect(input()).toHaveFocus();
  });

  it('goes to an entry with the left arrow and moves the focus on when it is removed', () => {
    render(<Harness entries={['a', 'b', 'c']} />);
    act(() => input().focus());
    press('ArrowLeft');
    press('ArrowLeft');
    expect(screen.getByRole('button', { name: 'Remove b' })).toHaveFocus();
    press('Delete');
    expect(screen.getByRole('button', { name: 'Remove c' })).toHaveFocus();
    press('Delete');
    expect(screen.getByRole('button', { name: 'Remove a' })).toHaveFocus();
    press('Delete');
    expect(input()).toHaveFocus();
  });

  it('is one stop for Tab', () => {
    render(<Harness />);
    for (const remove of screen.getAllByRole('button', { name: /^Remove/ })) {
      expect(remove).toHaveAttribute('tabindex', '-1');
    }
    expect(input()).not.toHaveAttribute('tabindex');
  });

  it('says what was added and removed', () => {
    vi.useFakeTimers();
    render(<Harness entries={[]} />);
    fireEvent.change(input(), { target: { value: 'example.net' } });
    fireEvent.keyDown(input(), { key: 'Enter' });
    act(() => vi.advanceTimersByTime(100));
    expect(screen.getByRole('status')).toHaveTextContent('example.net added');
    fireEvent.click(screen.getByRole('button', { name: 'Remove example.net' }));
    act(() => vi.advanceTimersByTime(100));
    expect(screen.getByRole('status')).toHaveTextContent('example.net removed');
    vi.useRealTimers();
  });

  it('moves an entry only where the order matters', () => {
    const { unmount } = render(<Harness entries={['a', 'b', 'c']} ordered />);
    act(() => input().focus());
    press('ArrowLeft');
    press('ArrowLeft', { altKey: true });
    expect(shown()).toEqual(['a', 'c', 'b']);
    expect(screen.getByRole('button', { name: 'Remove c' })).toHaveFocus();

    const data = { setData: vi.fn(), effectAllowed: '', dropEffect: 'move' };
    const [first, , last] = screen.getAllByRole('listitem');
    fireEvent.dragStart(first, { dataTransfer: data });
    fireEvent.dragEnter(last, { dataTransfer: data });
    expect(shown()).toEqual(['c', 'b', 'a']);
    fireEvent.dragEnd(first, { dataTransfer: data });
    expect(shown()).toEqual(['c', 'b', 'a']);
    unmount();

    render(<Harness entries={['a', 'b']} />);
    expect(screen.getAllByRole('listitem')[0]).not.toHaveAttribute('draggable');
  });

  it('puts an entry back whose drag is given up', () => {
    render(<Harness entries={['a', 'b', 'c']} ordered />);
    const data = { setData: vi.fn(), effectAllowed: '', dropEffect: 'none' };
    const [first, second, last] = screen.getAllByRole('listitem');
    fireEvent.dragStart(first, { dataTransfer: data });
    fireEvent.dragEnter(second, { dataTransfer: data });
    fireEvent.dragEnter(last, { dataTransfer: data });
    expect(shown()).toEqual(['b', 'c', 'a']);
    fireEvent.dragEnd(first, { dataTransfer: data });
    expect(shown()).toEqual(['a', 'b', 'c']);
  });

  it('sets typed entries apart as it does pasted ones', () => {
    render(<Harness entries={[]} />);
    fireEvent.change(input(), { target: { value: 'example.net  example.com' } });
    fireEvent.keyDown(input(), { key: 'Enter' });
    expect(shown()).toEqual(['example.net', 'example.com']);
  });

  it('gives the whole of an entry on hover', () => {
    const long = 'https://registry.example.edu/a/very/long/path/of/a/server.json';
    render(<Harness entries={[long]} />);
    expect(screen.getByTitle(long)).toHaveTextContent(long);
  });
});
