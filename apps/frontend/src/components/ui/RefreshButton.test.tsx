// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';

import { RefreshButton } from './RefreshButton';

afterEach(cleanup);

it('reads again on a click, under a name that is also its hover text', () => {
  const refresh = vi.fn();
  render(<RefreshButton label="Refresh turn" onClick={refresh} />);
  const button = screen.getByRole('button', { name: 'Refresh turn' });
  expect(button).toHaveAttribute('title', 'Refresh turn');
  fireEvent.click(button);
  expect(refresh).toHaveBeenCalledExactlyOnceWith();
});

it('takes no click while a read is under way, and keeps the focus', () => {
  const refresh = vi.fn();
  const { rerender } = render(<RefreshButton onClick={refresh} />);
  const button = screen.getByRole('button', { name: 'Refresh' });
  button.focus();
  rerender(<RefreshButton busy onClick={refresh} />);
  expect(button).toHaveAttribute('aria-disabled', 'true');
  fireEvent.click(button);
  expect(refresh).not.toHaveBeenCalled();
  expect(button).toHaveFocus();
});
