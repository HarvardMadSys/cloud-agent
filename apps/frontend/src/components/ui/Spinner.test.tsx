// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import { Spinner } from './Spinner';

afterEach(cleanup);

describe('Spinner', () => {
  it('is left to the words beside it, unless it has a label', () => {
    const { container, rerender } = render(<Spinner />);
    expect(container.querySelector('.animate-spin')).toHaveAttribute('aria-hidden', 'true');
    rerender(<Spinner label="2 running" />);
    expect(screen.getByRole('img', { name: '2 running' })).not.toHaveAttribute('aria-hidden');
  });

  it('has a size for a line of text and one for a page', () => {
    const { container, rerender } = render(<Spinner />);
    expect(container.firstElementChild).toHaveClass('h-3', 'w-3');
    rerender(<Spinner size="lg" />);
    expect(container.firstElementChild).toHaveClass('h-8', 'w-8');
  });
});
