// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';

import { FirstRunOutcome } from './FirstRunOutcome';

vi.mock('next/navigation', () => ({
  usePathname: () => '/ajob_1',
  useRouter: () => ({ push: vi.fn() }),
}));

const playTrick = vi.hoisted(() => vi.fn());
vi.mock('../composer/nimbo/tricks', () => ({ playTrick }));

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  playTrick.mockClear();
});

it.each([
  [
    'a pull request',
    { pullRequest: true, changes: true, scratch: false },
    'Your first pull request is ready',
    'Review and merge it on GitHub, or reply below to ask for changes.',
  ],
  [
    'changed files in Scratch',
    { pullRequest: false, changes: true, scratch: true },
    'Your first task is done',
    'See the files with View changes, or download them. Reply below to ask for more.',
  ],
  [
    'changed files in a repository',
    { pullRequest: false, changes: true, scratch: false },
    'Your first task is done',
    'See them with View changes. Reply below to ask for more, or for a pull request.',
  ],
  [
    'an answer alone',
    { pullRequest: false, changes: false, scratch: true },
    'Your first task is done',
    'Reply below to ask for more.',
  ],
])('names only what is there after %s', (_name, left, title, body) => {
  render(<FirstRunOutcome {...left} watched={false} />);
  expect(screen.getByText(title)).toBeInTheDocument();
  expect(screen.getByText(body)).toBeInTheDocument();
  // Nobody is asked to connect GitHub before it is known that they could.
  expect(screen.queryByRole('button')).not.toBeInTheDocument();
});

it.each([
  ['hops once for a reader who watched the task end', true, 1],
  ['keeps still on a task opened later', false, 0],
])('Nimbo %s', (_name, watched, hops) => {
  vi.useFakeTimers();
  const { container } = render(
    <FirstRunOutcome pullRequest={false} changes scratch watched={watched} />,
  );
  // A picture beside the title, which says what happened.
  expect(container.querySelector('.ui-nimbo')).toHaveAttribute('aria-hidden', 'true');
  act(() => void vi.advanceTimersByTime(5_000));
  expect(playTrick).toHaveBeenCalledTimes(hops);
});
