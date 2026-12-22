// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { RetryNotice } from './RetryNotice';

afterEach(cleanup);

describe('RetryNotice', () => {
  it('announces the failure, marked as an error, and reads again on Retry', () => {
    const retry = vi.fn();
    render(<RetryNotice message="Could not read the audit log." onRetry={retry} />);
    const alert = screen.getByRole('alert');
    expect(alert).toHaveTextContent('Could not read the audit log.');
    expect(alert.querySelector('svg[data-error-icon]')).not.toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(retry).toHaveBeenCalledTimes(1);
    // A retry starts a read of its own: the click event is not passed on.
    expect(retry).toHaveBeenCalledWith();
  });

  it('shows no button without a way to read again', () => {
    render(<RetryNotice message="Initial duration must be a whole number." />);
    expect(screen.getByRole('alert')).toHaveTextContent('Initial duration must be a whole number.');
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
  });

  it('keeps the focus on the button while it is busy, and ignores it', () => {
    const retry = vi.fn();
    const { rerender } = render(<RetryNotice message="No answer." onRetry={retry} />);
    const button = screen.getByRole('button', { name: 'Retry' });
    button.focus();
    rerender(<RetryNotice message="No answer." onRetry={retry} busy />);
    expect(button).toHaveFocus();
    expect(button).toHaveAttribute('aria-disabled', 'true');
    fireEvent.click(button);
    expect(retry).not.toHaveBeenCalled();
  });

  it('names its own action and gives the reason under the message', () => {
    render(
      <RetryNotice message="Could not load." detail="HTTP 503" label="Refresh" onRetry={vi.fn()} />,
    );
    expect(screen.getByRole('button', { name: 'Refresh' })).toBeVisible();
    expect(screen.getByText('HTTP 503').tagName).toBe('P');
  });
});
