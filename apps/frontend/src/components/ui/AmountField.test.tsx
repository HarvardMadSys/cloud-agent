// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { chooseOption } from './__tests__/select';
import { AmountField } from './AmountField';

afterEach(cleanup);

type Props = Partial<Parameters<typeof AmountField>[0]>;

function Harness({ value: first = 14_400, onChange, ...props }: Props) {
  const [value, setValue] = useState<number | null>(first);
  return (
    <>
      <AmountField
        id="amount"
        aria-label="Longest turn"
        label="Longest turn"
        unit="seconds"
        {...props}
        value={value}
        onChange={(next) => {
          setValue(next);
          onChange?.(next);
        }}
      />
      <button type="button" onClick={() => setValue(7200)}>
        Refresh
      </button>
    </>
  );
}

const number = () => screen.getByRole('textbox', { name: 'Longest turn' });
const unit = () => screen.getByRole('combobox', { name: 'Unit of Longest turn' });

const type = (text: string) => fireEvent.change(number(), { target: { value: text } });

describe('AmountField', () => {
  it('opens empty in the size it is told', () => {
    const { unmount } = render(<Harness value={null} emptyIn="hours" />);
    expect(unit()).toHaveTextContent('hours');
    unmount();
    render(<Harness value={null} />);
    expect(unit()).toHaveTextContent('seconds');
    cleanup();
    // A number still chooses its own.
    render(<Harness emptyIn="minutes" />);
    expect(unit()).toHaveTextContent('hours');
  });

  describe('for which 0 is no amount', () => {
    it('says the word for it, and takes a number in its place', () => {
      const onChange = vi.fn();
      render(<Harness value={0} zero="No limit" onChange={onChange} />);
      expect(number()).toHaveValue('');
      expect(number()).toHaveAttribute('placeholder', 'No limit');
      type('5');
      expect(onChange).toHaveBeenLastCalledWith(5);
      expect(number()).not.toHaveAttribute('placeholder');
      type('0');
      expect(number()).toHaveValue('0');
      fireEvent.blur(number());
      expect(number()).toHaveValue('');
      expect(number()).toHaveAttribute('placeholder', 'No limit');
      expect(onChange).toHaveBeenLastCalledWith(0);
    });

    it('does not take an emptied field for it', () => {
      const onChange = vi.fn();
      render(<Harness value={5} zero="No limit" onChange={onChange} />);
      type('');
      fireEvent.blur(number());
      expect(onChange).toHaveBeenLastCalledWith(null);
      expect(number()).not.toHaveAttribute('placeholder');
    });

    it('stays at it when another unit is chosen, in which the number is then typed', () => {
      const onChange = vi.fn();
      render(<Harness value={0} zero="No limit" onChange={onChange} />);
      chooseOption(unit(), 'hours');
      expect(onChange).not.toHaveBeenCalled();
      expect(number()).toHaveAttribute('placeholder', 'No limit');
      expect(unit()).toHaveTextContent('hours');
      type('2');
      expect(onChange).toHaveBeenLastCalledWith(7200);
    });

    it('goes up from it and down to it with the arrow keys', () => {
      render(<Harness value={0} zero="No limit" minimum={0} />);
      fireEvent.keyDown(number(), { key: 'ArrowUp' });
      expect(number()).toHaveValue('1');
      fireEvent.keyDown(number(), { key: 'ArrowDown' });
      expect(number()).toHaveAttribute('placeholder', 'No limit');
    });
  });

  it('offers a last choice that is no amount, with a field of its own', async () => {
    function WithDate({ onChoose }: { onChoose: (chosen: boolean) => void }) {
      const [chosen, setChosen] = useState(false);
      const other = {
        name: 'until a date',
        chosen,
        field: <input aria-label="Date" />,
        onChoose: (next: boolean) => {
          onChoose(next);
          setChosen(next);
        },
      };
      return <Harness other={other} />;
    }
    const onChoose = vi.fn();
    render(<WithDate onChoose={onChoose} />);
    const pick = async (name: string) => {
      fireEvent.click(unit());
      fireEvent.click(await screen.findByRole('option', { name }));
    };
    await pick('minutes');
    expect(onChoose).not.toHaveBeenCalled();
    await pick('until a date');
    expect(screen.getByRole('textbox', { name: 'Date' })).toBeInTheDocument();
    expect(screen.queryByRole('textbox', { name: 'Longest turn' })).not.toBeInTheDocument();
    expect(unit()).toHaveTextContent('until a date');
    await pick('hours');
    expect(number()).toHaveValue('4');
    expect(unit()).toHaveTextContent('hours');
    expect(onChoose.mock.calls).toEqual([[true], [false]]);
  });

  it('opens in the largest unit that gives a whole number', () => {
    const { rerender } = render(<Harness key="a" />);
    expect(number()).toHaveValue('4');
    expect(unit()).toHaveTextContent('hours');
    rerender(<Harness key="b" value={90} />);
    expect(number()).toHaveValue('90');
    expect(unit()).toHaveTextContent('seconds');
  });

  it('gives what is typed in the stored unit', () => {
    const onChange = vi.fn();
    render(<Harness onChange={onChange} />);
    type('');
    expect(onChange).toHaveBeenLastCalledWith(null);
    expect(unit()).toHaveTextContent('hours');
    type('1.5');
    expect(onChange).toHaveBeenLastCalledWith(5400);
    expect(number()).toHaveValue('1.5');
  });

  it('rounds to the stored unit where that is only kept whole, and keeps what was typed', () => {
    const onChange = vi.fn();
    render(<Harness whole unit="MiB" value={2048} onChange={onChange} />);
    type('2.1');
    expect(onChange).toHaveBeenLastCalledWith(2150);
    fireEvent.blur(number());
    expect(number()).toHaveValue('2.1');
    expect(unit()).toHaveTextContent('GiB');
    fireEvent.keyDown(number(), { key: 'ArrowUp' });
    expect(onChange).toHaveBeenLastCalledWith(3174);
    expect(number()).toHaveValue('3.1');
  });

  it('changes the value with the unit and keeps the number', () => {
    const onChange = vi.fn();
    render(<Harness onChange={onChange} />);
    fireEvent.click(unit());
    fireEvent.click(screen.getByRole('option', { name: 'minutes' }));
    expect(number()).toHaveValue('4');
    expect(onChange).toHaveBeenLastCalledWith(240);
  });

  it('keeps the typed text until the field is left', () => {
    const onChange = vi.fn();
    render(<Harness onChange={onChange} unit="count" value={6} />);
    type('4,096');
    expect(onChange).toHaveBeenLastCalledWith(4096);
    expect(number()).toHaveValue('4,096');
    fireEvent.blur(number());
    expect(number()).toHaveValue('4096');
  });

  it('marks a text that is no number, and leaves it for correction', () => {
    const onChange = vi.fn();
    render(<Harness onChange={onChange} />);
    type('4x');
    expect(onChange).toHaveBeenLastCalledWith(Number.NaN);
    fireEvent.blur(number());
    expect(number()).toHaveValue('4x');
  });

  it('shows another value that arrives', () => {
    render(<Harness />);
    type('40');
    fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
    expect(number()).toHaveValue('2');
  });

  it('steps with the arrow keys within the limits', () => {
    const onChange = vi.fn();
    render(<Harness onChange={onChange} minimum={3600} maximum={86_400} />);
    fireEvent.keyDown(number(), { key: 'ArrowUp' });
    expect(onChange).toHaveBeenLastCalledWith(5 * 3600);
    fireEvent.keyDown(number(), { key: 'ArrowDown', shiftKey: true });
    expect(onChange).toHaveBeenLastCalledWith(3600);
    fireEvent.keyDown(number(), { key: 'ArrowUp', shiftKey: true });
    fireEvent.keyDown(number(), { key: 'ArrowUp', shiftKey: true });
    fireEvent.keyDown(number(), { key: 'ArrowUp', shiftKey: true });
    expect(onChange).toHaveBeenLastCalledWith(86_400);
  });

  it('writes a unit without other sizes as text, and none for a count', () => {
    const { rerender } = render(<Harness key="a" unit="per hour" value={6} />);
    expect(screen.getByText('per hour')).toBeVisible();
    expect(screen.queryByRole('combobox')).toBeNull();
    rerender(<Harness key="b" unit="count" value={6} />);
    expect(screen.queryByText('count')).toBeNull();
    expect(screen.queryByRole('combobox')).toBeNull();
  });
});
