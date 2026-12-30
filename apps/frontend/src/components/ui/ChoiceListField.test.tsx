// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { ChoiceListField, type ListChoice } from './ChoiceListField';

afterEach(cleanup);

const CHOICES: ListChoice[] = [
  { value: 'one', label: 'Setup one' },
  { value: 'two', label: 'Setup two' },
  { value: 'three', label: 'Setup three (not ready)', disabled: true },
  { value: 'four', label: 'Setup four' },
];

function Harness({
  first,
  onChange = () => {},
  ...field
}: {
  first: string[];
  onChange?: (entries: string[]) => void;
  choices?: ListChoice[];
  most?: number;
}) {
  const [entries, setEntries] = useState(first);
  return (
    <>
      <label htmlFor="setups">Setups</label>
      <ChoiceListField
        id="setups"
        label="Setups"
        ordered
        choices={CHOICES}
        {...field}
        entries={entries}
        onChange={(next) => {
          setEntries(next);
          onChange(next);
        }}
      />
    </>
  );
}

const adder = () => screen.getByRole('combobox', { name: 'Setups' });
const shown = () =>
  within(screen.getByRole('list', { name: 'Setups' }))
    .queryAllByRole('listitem')
    .map((item) => item.textContent);
const press = (key: string, held = {}) =>
  fireEvent.keyDown(document.activeElement!, { key, ...held });
const options = () =>
  screen
    .getAllByRole('option')
    .map((one) => `${one.textContent}${one.getAttribute('aria-disabled') ? ' -' : ''}`);

describe('ChoiceListField', () => {
  it('adds one of those that are not in the list, at its end', () => {
    const onChange = vi.fn();
    render(<Harness first={['two']} onChange={onChange} />);
    expect(shown()).toEqual(['Setup two']);
    fireEvent.click(adder());
    expect(options()).toEqual(['Setup one', 'Setup three (not ready) -', 'Setup four']);
    fireEvent.click(screen.getByRole('option', { name: 'Setup three (not ready)' }));
    expect(onChange).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('option', { name: 'Setup one' }));
    expect(onChange).toHaveBeenLastCalledWith(['two', 'one']);
    expect(shown()).toEqual(['Setup two', 'Setup one']);
    expect(adder()).toHaveFocus();
    expect(adder()).toHaveTextContent('Add');
  });

  it('is reached and changed with the arrows, Alt and Backspace from the control that adds', () => {
    const onChange = vi.fn();
    render(<Harness first={['one', 'two', 'four']} onChange={onChange} />);
    adder().focus();
    press('ArrowLeft');
    expect(screen.getByRole('button', { name: 'Remove Setup four' })).toHaveFocus();
    press('ArrowLeft', { altKey: true });
    expect(onChange).toHaveBeenLastCalledWith(['one', 'four', 'two']);
    press('Delete');
    expect(onChange).toHaveBeenLastCalledWith(['one', 'two']);
    adder().focus();
    press('Backspace');
    expect(onChange).toHaveBeenLastCalledWith(['one']);
    expect(adder()).toHaveFocus();
  });

  it('leaves the keys of its open menu to the menu', () => {
    const onChange = vi.fn();
    const many = Array.from({ length: 12 }, (_, index) => ({
      value: `s${index}`,
      label: `Setup ${index}`,
    }));
    render(<Harness first={['s0']} choices={many} onChange={onChange} />);
    fireEvent.click(adder());
    fireEvent.keyDown(screen.getByRole('combobox', { name: /search/i }), { key: 'Backspace' });
    expect(onChange).not.toHaveBeenCalled();
  });

  it('keeps one that is gone by the name it has, until it is removed', () => {
    render(<Harness first={['old', 'one']} />);
    expect(shown()).toEqual(['old', 'Setup one']);
    fireEvent.click(screen.getByRole('button', { name: 'Remove old' }));
    expect(shown()).toEqual(['Setup one']);
  });

  it('says in its menu why nothing can be added', () => {
    render(<Harness first={['one', 'two']} most={2} />);
    fireEvent.click(adder());
    expect(screen.getByText('2 at most')).toBeInTheDocument();
    expect(options()).toEqual(['Setup three (not ready) -', 'Setup four -']);
    cleanup();
    render(<Harness first={['one']} choices={[CHOICES[0]]} />);
    fireEvent.click(adder());
    expect(options()).toEqual(['Nothing left to add -']);
  });

  it('says that it is empty', () => {
    render(<Harness first={[]} />);
    expect(adder()).toHaveTextContent('Not set');
    adder().focus();
    press('Backspace');
    expect(shown()).toEqual([]);
  });
});
