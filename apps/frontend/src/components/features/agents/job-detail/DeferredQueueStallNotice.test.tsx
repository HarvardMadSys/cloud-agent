// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { fireEvent, render, screen } from '@testing-library/react';
import { expect, it, vi } from 'vitest';

import { DeferredQueueStallNotice } from './DeferredQueueStallNotice';

const download = vi.hoisted(() => ({ fails: true }));

vi.mock('./QueueStallNotice', () => ({
  get QueueStallNotice() {
    if (download.fails) throw new Error('Load failed');
    return function Reason() {
      return <p>The reason</p>;
    };
  },
}));

it('offers to load the reason again when that failed', async () => {
  render(<DeferredQueueStallNotice stall="disk_full" elsewhere />);
  expect(screen.getByText('Waiting to start')).toBeInTheDocument();
  expect(screen.queryByRole('button')).not.toBeInTheDocument();
  const again = await screen.findByRole('button');
  expect(screen.getByText('Waiting to start')).toBeInTheDocument();

  download.fails = false;
  fireEvent.click(again);
  expect(await screen.findByText('The reason')).toBeInTheDocument();
  expect(screen.queryByText('Waiting to start')).not.toBeInTheDocument();
});
