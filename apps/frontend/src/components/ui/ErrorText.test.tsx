// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import { ErrorText, StatusLine } from './ErrorText';

afterEach(cleanup);

/** The error mark inside `element`, which comes before the message. */
function mark(element: HTMLElement) {
  return element.querySelector('svg[data-error-icon]');
}

describe('ErrorText', () => {
  it('marks an error with an icon as well as the error colour', () => {
    render(
      <ErrorText role="alert" className="mt-3 text-sm">
        The recovery token was not accepted.
      </ErrorText>,
    );
    const alert = screen.getByRole('alert');
    expect(alert.tagName).toBe('P');
    expect(alert).toHaveClass('text-status-error', 'mt-3', 'text-sm');
    expect(alert.firstElementChild).toBe(mark(alert));
    // Assistive technology hears the message alone: the words say it failed.
    expect(mark(alert)).toHaveAttribute('aria-hidden', 'true');
    expect(alert).toHaveTextContent(/^The recovery token was not accepted\.$/);
  });

  it('takes the element, role and attributes its caller gives', () => {
    render(
      <ErrorText as="span" id="field-problem" className="truncate text-xs">
        Refused
      </ErrorText>,
    );
    const line = screen.getByText('Refused');
    expect(line.tagName).toBe('SPAN');
    expect(line).toHaveAttribute('id', 'field-problem');
    // Not every error is announced: the caller says when it is an alert.
    expect(line).not.toHaveAttribute('role');
    expect(mark(line)).not.toBeNull();
  });
});

describe('StatusLine', () => {
  it('is a quiet status until it holds an error, then an alert with the mark', () => {
    const { rerender } = render(
      <StatusLine error={false} className="px-4 py-1">
        Copied
      </StatusLine>,
    );
    const line = screen.getByRole('status');
    expect(line).toHaveClass('text-muted', 'px-4', 'py-1');
    expect(mark(line)).toBeNull();

    rerender(
      <StatusLine error className="px-4 py-1">
        Could not copy the file.
      </StatusLine>,
    );
    // The same element speaks, so a live region already in the page announces it.
    expect(screen.getByRole('alert')).toBe(line);
    expect(line).toHaveClass('text-status-error');
    expect(line).not.toHaveClass('text-muted');
    expect(line.firstElementChild).toBe(mark(line));
  });

  it("keeps the caller's quiet ink for a status", () => {
    render(
      <StatusLine error={false} quietClassName="text-gray-600 dark:text-gray-300">
        Copied
      </StatusLine>,
    );
    expect(screen.getByRole('status')).toHaveClass('text-gray-600', 'dark:text-gray-300');
  });
});
