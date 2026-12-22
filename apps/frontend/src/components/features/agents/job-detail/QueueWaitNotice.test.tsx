// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { getQueueStatus } from '@/lib/api/queueStatus';

import { QUEUE_STATUS_POLL_MS, QueueWaitNotice } from './QueueWaitNotice';

// A queued turn says why it is not starting when the whole service cannot
// start turns (#1532), and stays a plain "Waiting to start" otherwise.

vi.mock('@/lib/api/queueStatus', () => ({ getQueueStatus: vi.fn() }));

beforeEach(() => {
  localStorage.clear();
  vi.mocked(getQueueStatus).mockReset();
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

function renderNotice(waiting: boolean) {
  return render(
    <LocaleProvider>
      <QueueWaitNotice waiting={waiting} />
    </LocaleProvider>,
  );
}

it('stays a plain waiting line while turns start', async () => {
  vi.mocked(getQueueStatus).mockResolvedValue({ stalled: null });
  renderNotice(true);
  await waitFor(() => expect(getQueueStatus).toHaveBeenCalledTimes(1));
  expect(screen.getByText('Waiting to start')).toBeInTheDocument();
  expect(screen.queryByRole('status')).not.toBeInTheDocument();
});

it('names an unconfigured deployment and where an administrator fixes it', async () => {
  vi.mocked(getQueueStatus).mockResolvedValue({ stalled: 'execution_unconfigured' });
  renderNotice(true);
  const notice = await screen.findByRole('status');
  expect(notice).toHaveTextContent('Not starting yet.');
  expect(notice).toHaveTextContent('Admin › Settings');
  // One of two secrets may be the missing one, and an owner is told of neither.
  expect(notice).not.toHaveTextContent(/credential|key/i);
});

it('says no server can run the turn', async () => {
  vi.mocked(getQueueStatus).mockResolvedValue({ stalled: 'queued_without_host' });
  renderNotice(true);
  expect(await screen.findByRole('status')).toHaveTextContent('No server that can run this turn');
});

it('asks nothing for a turn that is not waiting', () => {
  renderNotice(false);
  expect(getQueueStatus).not.toHaveBeenCalled();
  expect(screen.queryByText('Waiting to start')).not.toBeInTheDocument();
});

it('asks again while waiting and keeps its answer when a read fails', async () => {
  vi.useFakeTimers();
  vi.mocked(getQueueStatus)
    .mockResolvedValueOnce({ stalled: 'queue_not_starting' })
    .mockRejectedValueOnce(new Error('offline'))
    .mockResolvedValueOnce({ stalled: null });
  renderNotice(true);
  await act(async () => {});
  expect(screen.getByRole('status')).toHaveAttribute('data-stall', 'queue_not_starting');
  await act(async () => {
    await vi.advanceTimersByTimeAsync(QUEUE_STATUS_POLL_MS);
  });
  expect(screen.getByRole('status')).toHaveAttribute('data-stall', 'queue_not_starting');
  await act(async () => {
    await vi.advanceTimersByTimeAsync(QUEUE_STATUS_POLL_MS);
  });
  expect(screen.queryByRole('status')).not.toBeInTheDocument();
  expect(getQueueStatus).toHaveBeenCalledTimes(3);
});
