// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, expect, it } from 'vitest';

import { EmptyState } from './EmptyState';

afterEach(cleanup);

it('is a line in the quiet ink, with no box unless asked for', () => {
  const { rerender } = render(<EmptyState title="No rows match.">Nothing here.</EmptyState>);
  const line = () => screen.getByText('Nothing here.');
  expect(line().tagName).toBe('P');
  expect(line()).toHaveClass('text-secondary', 'text-sm');
  expect(line()).toHaveAttribute('title', 'No rows match.');
  expect(line()).not.toHaveClass('border');
  rerender(
    <EmptyState boxed className="mt-2 text-xs">
      Nothing here.
    </EmptyState>,
  );
  expect(line()).toHaveClass('border-dashed', 'text-center', 'mt-2', 'text-xs');
  expect(line()).not.toHaveClass('text-sm');
});

it('is an item of the list it stands in', () => {
  render(
    <ul>
      <EmptyState as="li" boxed>
        No actions yet.
      </EmptyState>
    </ul>,
  );
  expect(screen.getByRole('listitem')).toHaveTextContent('No actions yet.');
});
