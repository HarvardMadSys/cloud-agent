// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { SKELETON_DELAY_MS } from '@/lib/useSkeleton';

import { Below, Outlined } from './outlines';

const pass = (ms: number) => act(async () => vi.advanceTimersByTimeAsync(ms));

beforeEach(() => vi.useFakeTimers());
afterEach(async () => {
  cleanup();
  await vi.runAllTimersAsync();
  vi.useRealTimers();
});

describe('a block under one that is still being read', () => {
  const block = (ready: boolean) => (
    <Below ready={ready}>
      <p>Backups</p>
    </Below>
  );
  const drawn = () => !screen.getByText('Backups').parentElement!.classList.contains('invisible');

  it('is drawn once the block above has answered, and stays drawn when that is read again', () => {
    const view = render(block(false));
    expect(drawn()).toBe(false);
    view.rerender(block(true));
    expect(drawn()).toBe(true);
    view.rerender(block(false));
    expect(drawn()).toBe(true);
  });

  it('is not hidden for long by a read that hangs', async () => {
    render(block(false));
    await pass(2_000);
    expect(drawn()).toBe(false);
    await pass(1_000);
    expect(drawn()).toBe(true);
  });
});

describe('a block with an outline', () => {
  const block = (loading: boolean, mounted?: boolean) => (
    <Outlined
      name="test:block"
      loading={loading}
      label="Loading rows…"
      outline={<p>outline</p>}
      mounted={mounted}
    >
      <p>rows</p>
    </Outlined>
  );

  it('says at once that it is loading, and holds the place before its outline is seen', async () => {
    const view = render(block(true));
    expect(screen.getByRole('status')).toHaveTextContent('Loading rows…');
    expect(screen.queryByText('rows')).not.toBeInTheDocument();
    const outline = screen.getByText('outline').parentElement!;
    expect(outline).toHaveAttribute('aria-hidden', 'true');
    expect(outline).toHaveClass('invisible');
    await pass(SKELETON_DELAY_MS);
    expect(outline).not.toHaveClass('invisible');

    view.rerender(block(false));
    expect(screen.getByText('rows')).toBeInTheDocument();
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
  });

  it('keeps blocks that read for themselves mounted, unseen', () => {
    const view = render(block(true, true));
    const rows = screen.getByText('rows');
    expect(rows.parentElement).toHaveClass('invisible');
    view.rerender(block(false, true));
    expect(screen.getByText('rows')).toBe(rows);
    expect(rows.parentElement).not.toHaveClass('invisible');
  });
});
