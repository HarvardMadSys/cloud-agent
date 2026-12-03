// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { setPageHidden } from '@/test/pageVisibility';
import { pollWhileVisible } from './visiblePolling';

beforeEach(() => {
  vi.useFakeTimers();
  Object.defineProperty(document, 'hidden', { configurable: true, value: false });
});
afterEach(() => vi.useRealTimers());

it('waits for a slow request before scheduling another', async () => {
  let finish!: (delay: number) => void;
  const read = vi.fn(
    () =>
      new Promise<number>((resolve) => {
        finish = resolve;
      }),
  );
  const stop = pollWhileVisible(read);
  await vi.advanceTimersByTimeAsync(60000);
  expect(read).toHaveBeenCalledTimes(1);
  finish(5000);
  await vi.advanceTimersByTimeAsync(4999);
  expect(read).toHaveBeenCalledTimes(1);
  await vi.advanceTimersByTimeAsync(1);
  expect(read).toHaveBeenCalledTimes(2);
  stop();
});

it('cancels hidden work, stays quiet, then reconciles immediately on return', async () => {
  const signals: AbortSignal[] = [];
  const read = vi.fn((signal: AbortSignal) => {
    signals.push(signal);
    return new Promise<number>((resolve) => signal.addEventListener('abort', () => resolve(5000)));
  });
  const stop = pollWhileVisible(read);
  Object.defineProperty(document, 'hidden', { configurable: true, value: true });
  document.dispatchEvent(new Event('visibilitychange'));
  expect(signals[0].aborted).toBe(true);
  await vi.advanceTimersByTimeAsync(60000);
  expect(read).toHaveBeenCalledTimes(1);
  Object.defineProperty(document, 'hidden', { configurable: true, value: false });
  document.dispatchEvent(new Event('visibilitychange'));
  expect(read).toHaveBeenCalledTimes(2);
  stop();
  expect(signals[1].aborted).toBe(true);
});

it('uses the returned settled delay without stopping reconciliation forever', async () => {
  const read = vi.fn().mockResolvedValue(30000);
  const stop = pollWhileVisible(read);
  await vi.advanceTimersByTimeAsync(29999);
  expect(read).toHaveBeenCalledTimes(1);
  await vi.advanceTimersByTimeAsync(1);
  expect(read).toHaveBeenCalledTimes(2);
  stop();
  await vi.advanceTimersByTimeAsync(60000);
  expect(read).toHaveBeenCalledTimes(2);
});

it('reads now at once, or straight after the read already out, never two at a time', async () => {
  const finish: ((delay: number) => void)[] = [];
  const read = vi.fn(() => new Promise<number>((resolve) => finish.push(resolve)));
  const poll = pollWhileVisible(read, 10000);
  poll.now();
  expect(read).toHaveBeenCalledTimes(1);
  poll.now();
  poll.now();
  expect(read).toHaveBeenCalledTimes(1);
  finish[0](10000);
  await vi.advanceTimersByTimeAsync(0);
  expect(read).toHaveBeenCalledTimes(2);
  finish[1](10000);
  await vi.advanceTimersByTimeAsync(9999);
  expect(read).toHaveBeenCalledTimes(2);
  await vi.advanceTimersByTimeAsync(1);
  expect(read).toHaveBeenCalledTimes(3);
  poll();
});

it('stops the clock on a null delay until now(), and reads nothing when shown again', async () => {
  const read = vi.fn().mockResolvedValue(null);
  const poll = pollWhileVisible(read);
  await vi.advanceTimersByTimeAsync(60000);
  expect(read).toHaveBeenCalledTimes(1);
  setPageHidden(true);
  setPageHidden(false);
  await vi.advanceTimersByTimeAsync(60000);
  expect(read).toHaveBeenCalledTimes(1);
  poll.now();
  expect(read).toHaveBeenCalledTimes(2);
  poll();
});

it('reads for a now() asked in a hidden tab once the tab is shown', async () => {
  const read = vi.fn().mockResolvedValue(null);
  const poll = pollWhileVisible(read);
  await vi.advanceTimersByTimeAsync(0);
  setPageHidden(true);
  poll.now();
  expect(read).toHaveBeenCalledTimes(1);
  setPageHidden(false);
  expect(read).toHaveBeenCalledTimes(2);
  poll();
});

it('owes a read cut short by hiding, whatever it answered', async () => {
  const read = vi.fn(
    (signal: AbortSignal) =>
      new Promise<number | null>((resolve) =>
        signal.addEventListener('abort', () => resolve(null)),
      ),
  );
  const poll = pollWhileVisible(read);
  setPageHidden(true);
  await vi.advanceTimersByTimeAsync(0);
  setPageHidden(false);
  expect(read).toHaveBeenCalledTimes(2);
  poll();
});

it('owes a read that ignored the abort once, when it ends after the page returns', async () => {
  let finish!: (delay: number) => void;
  const read = vi
    .fn<(signal: AbortSignal) => Promise<number | null>>()
    .mockReturnValueOnce(
      new Promise((resolve) => {
        finish = resolve;
      }),
    )
    .mockResolvedValue(30000);
  const poll = pollWhileVisible(read);
  setPageHidden(true);
  setPageHidden(false);
  expect(read).toHaveBeenCalledTimes(1);
  finish(30000);
  await vi.advanceTimersByTimeAsync(0);
  expect(read).toHaveBeenCalledTimes(2);
  await vi.advanceTimersByTimeAsync(29999);
  expect(read).toHaveBeenCalledTimes(2);
  await vi.advanceTimersByTimeAsync(1);
  expect(read).toHaveBeenCalledTimes(3);
  poll();
});

it('keeps a null delay when a later read throws, instead of reading every 5 s', async () => {
  const read = vi.fn().mockResolvedValueOnce(null).mockRejectedValue(new Error('offline'));
  const poll = pollWhileVisible(read);
  await vi.advanceTimersByTimeAsync(0);
  poll.now();
  expect(read).toHaveBeenCalledTimes(2);
  await vi.advanceTimersByTimeAsync(60000);
  expect(read).toHaveBeenCalledTimes(2);
  poll.now();
  expect(read).toHaveBeenCalledTimes(3);
  poll();
});

it('keeps the last delay returned when a read throws', async () => {
  const read = vi.fn().mockResolvedValueOnce(30000).mockRejectedValue(new Error('offline'));
  const poll = pollWhileVisible(read);
  await vi.advanceTimersByTimeAsync(30000);
  expect(read).toHaveBeenCalledTimes(2);
  await vi.advanceTimersByTimeAsync(29999);
  expect(read).toHaveBeenCalledTimes(2);
  await vi.advanceTimersByTimeAsync(1);
  expect(read).toHaveBeenCalledTimes(3);
  poll();
});

it('waits on return for a read not yet due, and reads at once for one that fell due', async () => {
  const read = vi.fn().mockResolvedValue(30000);
  const poll = pollWhileVisible(read);
  await vi.advanceTimersByTimeAsync(10000);
  setPageHidden(true);
  await vi.advanceTimersByTimeAsync(5000);
  setPageHidden(false);
  expect(read).toHaveBeenCalledTimes(1);
  await vi.advanceTimersByTimeAsync(14999);
  expect(read).toHaveBeenCalledTimes(1);
  await vi.advanceTimersByTimeAsync(1);
  expect(read).toHaveBeenCalledTimes(2);
  setPageHidden(true);
  await vi.advanceTimersByTimeAsync(120000);
  expect(read).toHaveBeenCalledTimes(2);
  setPageHidden(false);
  expect(read).toHaveBeenCalledTimes(3);
  poll();
});
