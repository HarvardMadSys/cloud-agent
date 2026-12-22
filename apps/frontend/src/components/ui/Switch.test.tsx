// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { Switch } from './Switch';

afterEach(cleanup);

describe('Switch', () => {
  it('is a named switch that asks for the other state', () => {
    const onChange = vi.fn();
    const { rerender } = render(<Switch aria-label="Notes" checked={false} onChange={onChange} />);
    const control = screen.getByRole('switch', { name: 'Notes' });
    expect(control).not.toBeChecked();
    fireEvent.click(control);
    expect(onChange).toHaveBeenLastCalledWith(true);
    rerender(<Switch aria-label="Notes" checked onChange={onChange} />);
    expect(control).toBeChecked();
    fireEvent.click(control);
    expect(onChange).toHaveBeenLastCalledWith(false);
  });

  it('keeps focus and ignores presses while its change is saved', () => {
    const onChange = vi.fn();
    render(<Switch aria-label="Notes" checked busy onChange={onChange} />);
    const control = screen.getByRole('switch');
    control.focus();
    fireEvent.click(control);
    expect(onChange).not.toHaveBeenCalled();
    expect(control).toHaveFocus();
    expect(control).toHaveAttribute('aria-disabled', 'true');
    expect(control).toBeEnabled();
  });
});
