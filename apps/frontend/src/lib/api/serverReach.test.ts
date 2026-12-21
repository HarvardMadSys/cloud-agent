// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { setPageHidden } from '@/test/pageVisibility';
import { APIError } from '@/lib/utils/errors';

import { fetchWithAuth } from './client';
import { drawReconnectsAt } from './reconnectTestSupport';
import {
  isAnswer,
  isReconnecting,
  isUnanswered,
  onReconnectingChanged,
  onRetryReads,
  QUIET_MS,
  readAnswered,
  readFailed,
  resetServerReach,
  RETRY_MAX_MS,
  RETRY_MIN_MS,
} from './serverReach';

const noAnswer = () => new APIError('NETWORK_ERROR', 'Failed to fetch');
/** The edge's own page, for a gateway that is down. */
const edgePage = () =>
  new Response('<html><body>502 Bad Gateway</body></html>', {
    status: 502,
    headers: { 'content-type': 'text/html' },
  });
const jsonAnswer = (status: number, body: unknown = { detail: 'No.' }) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json' },
  });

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

  it('asks the liveness check after waits that double up to a cap, and the reads once it answers', async () => {
    // The longest each wait can be: the whole ceiling.
    drawReconnectsAt(1);
    const probe = vi.fn(async () => false);
    resetServerReach(probe);
    const retry = vi.fn();
    const stop = onRetryReads(retry);
    readFailed(noAnswer());
    let ceiling = RETRY_MIN_MS;
    for (let tries = 1; tries <= 6; tries += 1) {
      await vi.advanceTimersByTimeAsync(ceiling - 1);
      expect(probe).toHaveBeenCalledTimes(tries - 1);
      await vi.advanceTimersByTimeAsync(1);
      expect(probe).toHaveBeenCalledTimes(tries);
      ceiling = Math.min(ceiling * 2, RETRY_MAX_MS);
    }
    expect(ceiling).toBe(RETRY_MAX_MS);
    // Waiting reads are not asked on every tick: one check stands for them.
    expect(retry).not.toHaveBeenCalled();
    expect(isReconnecting()).toBe(true);

    probe.mockResolvedValue(true);
    await vi.advanceTimersByTimeAsync(RETRY_MAX_MS);
    expect(probe).toHaveBeenCalledTimes(7);
    expect(isReconnecting()).toBe(false);
    expect(retry).toHaveBeenCalledTimes(1);
    // The outage is over: the clock stops, and an answer again asks nothing.
    await vi.advanceTimersByTimeAsync(RETRY_MAX_MS * 4);
    readAnswered();
    expect(probe).toHaveBeenCalledTimes(7);
    expect(retry).toHaveBeenCalledTimes(1);
    stop();
  });

  it('ends once the server answers even with no read left on the page to ask', async () => {
    // The owner moved from the task to a page that reads none of it.
    drawReconnectsAt(1);
    const probe = vi.fn(async () => false);
    resetServerReach(probe);
    readFailed(noAnswer());
    await vi.advanceTimersByTimeAsync(QUIET_MS);
    expect(isReconnecting()).toBe(true);

    probe.mockResolvedValue(true);
    await vi.advanceTimersByTimeAsync(RETRY_MAX_MS);
    expect(isReconnecting()).toBe(false);
  });

  it('asks nothing while the page is hidden, and at once when it is shown after a wait fell due', async () => {
    drawReconnectsAt(1);
    const probe = vi.fn(async () => false);
    resetServerReach(probe);
    readFailed(noAnswer());
    setPageHidden(true);
    await vi.advanceTimersByTimeAsync(RETRY_MAX_MS * 4);
    expect(probe).not.toHaveBeenCalled();
    setPageHidden(false);
    expect(probe).toHaveBeenCalledTimes(1);
  });
});

describe('an answer', () => {
  it('is any response the control plane sent, an error included, and not the edge’s own page', () => {
    expect(isAnswer(jsonAnswer(200, {}))).toBe(true);
    expect(isAnswer(jsonAnswer(404))).toBe(true);
    expect(isAnswer(jsonAnswer(503))).toBe(true);
    expect(isAnswer(new Response('Internal Server Error', { status: 500 }))).toBe(true);
    expect(isAnswer(edgePage())).toBe(false);
    expect(isAnswer(new Response('Gateway Timeout', { status: 504 }))).toBe(false);
  });

  it('to any request ends the outage, even one that was refused', async () => {
    const retry = vi.fn();
    const stop = onRetryReads(retry);
    readFailed(noAnswer());
    vi.advanceTimersByTime(QUIET_MS);
    expect(isReconnecting()).toBe(true);

    vi.mocked(fetch).mockResolvedValueOnce(edgePage());
    await fetchWithAuth('/api', '/v1/agent/jobs/ajob_gone');
    expect(isReconnecting()).toBe(true);
    expect(retry).not.toHaveBeenCalled();

    vi.mocked(fetch).mockResolvedValueOnce(jsonAnswer(404));
    await fetchWithAuth('/api', '/v1/agent/jobs/ajob_gone');
    expect(isReconnecting()).toBe(false);
    expect(retry).toHaveBeenCalledTimes(1);
    stop();
  });

  it('to the liveness check under the API base is what the clock asks for', async () => {
    drawReconnectsAt(1);
    resetServerReach();
    const retry = vi.fn();
    const stop = onRetryReads(retry);
    vi.mocked(fetch).mockResolvedValueOnce(edgePage()).mockResolvedValueOnce(jsonAnswer(200, {}));
    readFailed(noAnswer());
    await vi.advanceTimersByTimeAsync(RETRY_MIN_MS);
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(String(vi.mocked(fetch).mock.calls[0][0])).toMatch(/\/healthz$/);
    expect(retry).not.toHaveBeenCalled();

    await vi.advanceTimersByTimeAsync(RETRY_MIN_MS * 2);
    expect(fetch).toHaveBeenCalledTimes(2);
    expect(retry).toHaveBeenCalledTimes(1);
    // The outage is over before it was shown, and nothing more is asked.
    await vi.advanceTimersByTimeAsync(QUIET_MS + RETRY_MAX_MS);
    expect(isReconnecting()).toBe(false);
    expect(fetch).toHaveBeenCalledTimes(2);
    stop();
  });
});
