// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { NewTaskHeading, roomOver } from './NewTaskHeading';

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

  it('keeps one short line under the heading for a returning reader', () => {
    const { container } = render(<NewTaskHeading temporary={false} firstVisit={false} />);
    expect(screen.getByRole('heading', { name: 'What shall we build?' })).toBeVisible();
    // The design's line, not the first visit's explanation. It is always
    // there, so the box below does not move up.
    expect(container.querySelectorAll('p')).toHaveLength(1);
    expect(container.querySelector('p')).toHaveTextContent(
      /^Describe it\. The agent does the work in its own sandbox\.$/,
    );
  });
});

// The room over New task's column: half of what the pane has left after the
// 48px kept over the column and the 14% kept under it, in whole pixels.
describe('roomOver', () => {
  it('shares what the pane has left, with more kept under the column than over it', () => {
    // 855 - 48 - 120 (14%) - 419 = 268 left.
    expect(roomOver(855, 419, 48)).toBe(134);
  });

  it('is a whole number of pixels when an odd number is left', () => {
    expect(roomOver(856, 419, 48)).toBe(134);
    expect(roomOver(640, 419, 24)).toBe(53);
    expect(Number.isInteger(roomOver(701, 333, 24))).toBe(true);
  });

  it('is none for a column that does not fit, which then starts at the top', () => {
    expect(roomOver(640, 900, 24)).toBe(0);
    expect(roomOver(300, 419, 24)).toBe(0);
  });

  it('keeps at least 32px under the column in a short pane', () => {
    // 14% of 200 is 28: 200 - 24 - 32 - 100 = 44 left.
    expect(roomOver(200, 100, 24)).toBe(22);
  });

  it('keeps the heading where it was as the task box grows with its text', () => {
    // 72px of text grow downward, into the room under the column.
    expect(roomOver(855, 419 + 72, 48, 72)).toBe(134);
    // Once that is used, the column moves up rather than off the pane.
    expect(roomOver(855, 419 + 200, 48, 200)).toBe(68);
    expect(roomOver(855, 419 + 300, 48, 300)).toBe(0);
  });
});
