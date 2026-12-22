// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { NewTaskHeading } from './NewTaskHeading';

// The avatar reads the signed-in account, which these tests have none of.
vi.mock('./UserAvatar', () => ({ UserAvatar: () => null }));

afterEach(cleanup);

describe('NewTaskHeading', () => {
  it('says what a task becomes on a first visit, for a repository or a temporary workspace', () => {
    const { rerender } = render(<NewTaskHeading temporary={false} firstVisit />);
    expect(screen.getByText(/works on a copy of your repository/)).toBeVisible();

    rerender(<NewTaskHeading temporary firstVisit />);
    expect(screen.getByText(/isolated sandbox that starts empty/)).toBeVisible();
  });

  it('leaves the heading alone for a returning reader', () => {
    const { container } = render(<NewTaskHeading temporary={false} firstVisit={false} />);
    expect(screen.getByRole('heading', { name: 'What should the agent do?' })).toBeVisible();
    expect(container.querySelector('p')).toBeNull();
    expect(container).not.toHaveTextContent(/sandbox/);
    // The line's mt-2 and 20px, so the box below does not move up.
    expect(container.firstElementChild).toHaveClass('pb-7');
  });
});
