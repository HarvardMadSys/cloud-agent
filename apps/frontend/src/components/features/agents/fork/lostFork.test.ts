import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { APIError } from '@/lib/utils/errors';
import { askUntilAnswered } from './lostFork';

const LOST = new APIError('TIMEOUT_ERROR', 'HTTP 524: ', 524);
const STILL_MADE = new APIError('fork_in_progress', 'A Fork is still being made.', 409);

beforeEach(() => void vi.useFakeTimers());
afterEach(() => void vi.useRealTimers());

describe('a Fork whose answer was lost', () => {
  it('is asked for again until the service has made it', async () => {
    const ask = vi
      .fn<() => Promise<string>>()
      .mockRejectedValueOnce(LOST)
      .mockRejectedValueOnce(STILL_MADE)
      .mockResolvedValueOnce('made');
    const made = askUntilAnswered(ask, LOST);
    await vi.advanceTimersByTimeAsync(20_000);
    await expect(made).resolves.toBe('made');
  });

  it('ends with the reason once the service names one', async () => {
    const failed = new APIError('native_fork_failed', 'The disk is too full.', 409);
    const ended = expect(askUntilAnswered(() => Promise.reject(failed), LOST)).rejects.toBe(failed);
    await vi.advanceTimersByTimeAsync(5_000);
    await ended;
  });

  it('is not asked for without end', async () => {
    const ended = expect(askUntilAnswered(() => Promise.reject(LOST), LOST)).rejects.toBe(LOST);
    await vi.advanceTimersByTimeAsync(16 * 60_000);
    await ended;
  });

  it('is not asked for again after an answer, also one about another Fork', async () => {
    const ask = vi.fn();
    await expect(askUntilAnswered(ask, STILL_MADE)).rejects.toBe(STILL_MADE);
    expect(ask).not.toHaveBeenCalled();
  });
});
