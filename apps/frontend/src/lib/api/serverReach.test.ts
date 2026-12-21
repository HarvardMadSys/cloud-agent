// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { setPageHidden } from '@/test/pageVisibility';
import { APIError } from '@/lib/utils/errors';

import { drawReconnectsAt } from './reconnectTestSupport';
import {
  isReconnecting,
  isUnanswered,
  onReconnectingChanged,
  onRetryReads,
  QUIET_MS,
  readAnswered,
  readFailed,
  RETRY_MAX_MS,
  RETRY_MIN_MS,
} from './serverReach';

const noAnswer = () => new APIError('NETWORK_ERROR', 'Failed to fetch');

beforeEach(() => {
  vi.useFakeTimers();
  setPageHidden(false);
});
afterEach(() => {
  readAnswered();
  vi.useRealTimers();
});

describe('isUnanswered', () => {
  it('is a read that got no response, or the edge’s own page for a gateway down or timed out', () => {
    expect(isUnanswered(noAnswer())).toBe(true);
    expect(isUnanswered(new APIError('SERVICE_UNAVAILABLE', 'HTTP 502: Bad Gateway', 502))).toBe(
      true,
    );
    expect(isUnanswered(new APIError('TIMEOUT_ERROR', 'HTTP 504', 504))).toBe(true);
  });

  it('is not an answer the control plane gave, whatever its status, nor a cancelled read', () => {
    // A JSON body is the control plane's own: it answered.
    expect(isUnanswered(new APIError('UNKNOWN_ERROR', 'The sandbox is starting.', 503))).toBe(
      false,
    );
    expect(isUnanswered(new APIError('SERVER_ERROR', 'HTTP 500', 500))).toBe(false);
    expect(isUnanswered(new APIError('workspace_unavailable', 'No workspace.', 409))).toBe(false);
    expect(isUnanswered(new DOMException('The operation was aborted.', 'AbortError'))).toBe(false);
    expect(isUnanswered(new Error('Offline'))).toBe(false);
    expect(isUnanswered('NETWORK_ERROR')).toBe(false);
  });
});

describe('an outage', () => {
  it('says nothing for its first seconds, then says it is reconnecting until a read is answered', () => {
    const changed = vi.fn();
    const stop = onReconnectingChanged(changed);
    expect(readFailed(noAnswer())).toBe(true);
    // Every read that fails meanwhile is part of the same outage.
    vi.advanceTimersByTime(QUIET_MS - 1);
    expect(readFailed(noAnswer())).toBe(true);
    expect(isReconnecting()).toBe(false);
    vi.advanceTimersByTime(1);
    expect(isReconnecting()).toBe(true);
    expect(changed).toHaveBeenCalledTimes(1);

    readAnswered();
    expect(isReconnecting()).toBe(false);
    expect(changed).toHaveBeenCalledTimes(2);
    stop();
  });

  it('that ends within its quiet seconds is never shown', () => {
    readFailed(noAnswer());
    vi.advanceTimersByTime(QUIET_MS - 1);
    readAnswered();
    vi.advanceTimersByTime(QUIET_MS * 2);
    expect(isReconnecting()).toBe(false);
  });

  it('is not begun by an error the control plane answered', () => {
    const retry = vi.fn();
    const stop = onRetryReads(retry);
    expect(readFailed(new APIError('UNKNOWN_ERROR', 'Not allowed.', 403))).toBe(false);
    vi.advanceTimersByTime(RETRY_MAX_MS * 4);
    expect(isReconnecting()).toBe(false);
    expect(retry).not.toHaveBeenCalled();
    stop();
  });

  it('asks the reads to try again after waits that double up to a cap, and once more when one is answered', async () => {
    // The longest each wait can be: the whole ceiling.
    drawReconnectsAt(1);
    const retry = vi.fn();
    const stop = onRetryReads(retry);
    readFailed(noAnswer());
    let ceiling = RETRY_MIN_MS;
    for (let tries = 1; tries <= 6; tries += 1) {
      await vi.advanceTimersByTimeAsync(ceiling - 1);
      expect(retry).toHaveBeenCalledTimes(tries - 1);
      await vi.advanceTimersByTimeAsync(1);
      expect(retry).toHaveBeenCalledTimes(tries);
      ceiling = Math.min(ceiling * 2, RETRY_MAX_MS);
    }
    expect(ceiling).toBe(RETRY_MAX_MS);

    readAnswered();
    expect(retry).toHaveBeenCalledTimes(7);
    // The outage is over: the clock stops, and an answer again asks nothing.
    await vi.advanceTimersByTimeAsync(RETRY_MAX_MS * 4);
    readAnswered();
    expect(retry).toHaveBeenCalledTimes(7);
    stop();
  });

  it('asks nothing while the page is hidden, and at once when it is shown after a wait fell due', async () => {
    drawReconnectsAt(1);
    const retry = vi.fn();
    const stop = onRetryReads(retry);
    readFailed(noAnswer());
    setPageHidden(true);
    await vi.advanceTimersByTimeAsync(RETRY_MAX_MS * 4);
    expect(retry).not.toHaveBeenCalled();
    setPageHidden(false);
    expect(retry).toHaveBeenCalledTimes(1);
    stop();
  });
});
