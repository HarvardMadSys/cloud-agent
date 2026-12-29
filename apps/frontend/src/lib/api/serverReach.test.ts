// @vitest-environment jsdom

import { act, renderHook } from '@testing-library/react';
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
  readsUnanswered,
  resetServerReach,
  RETRY_MAX_MS,
  RETRY_MIN_MS,
  sendOnceReached,
  TakenBack,
  useConnectionLost,
  useNetworkWatch,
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
    expect(retry).not.toHaveBeenCalled();
    expect(isReconnecting()).toBe(true);

    probe.mockResolvedValue(true);
    await vi.advanceTimersByTimeAsync(RETRY_MAX_MS);
    expect(probe).toHaveBeenCalledTimes(7);
    expect(isReconnecting()).toBe(false);
    expect(retry).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(RETRY_MAX_MS * 4);
    readAnswered();
    expect(probe).toHaveBeenCalledTimes(7);
    expect(retry).toHaveBeenCalledTimes(1);
    stop();
  });

  it('ends once the server answers even with no read left on the page to ask', async () => {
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
    await fetchWithAuth('/v1/agent/jobs/ajob_gone');
    expect(isReconnecting()).toBe(true);
    expect(retry).not.toHaveBeenCalled();

    vi.mocked(fetch).mockResolvedValueOnce(jsonAnswer(404));
    await fetchWithAuth('/v1/agent/jobs/ajob_gone');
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
    await vi.advanceTimersByTimeAsync(QUIET_MS + RETRY_MAX_MS);
    expect(isReconnecting()).toBe(false);
    expect(fetch).toHaveBeenCalledTimes(2);
    stop();
  });
});

describe('the browser’s own word on its network', () => {
  const network = (up: boolean) => {
    vi.spyOn(navigator, 'onLine', 'get').mockReturnValue(up);
    window.dispatchEvent(new Event(up ? 'online' : 'offline'));
  };
  const lost = () =>
    renderHook(() => {
      useNetworkWatch();
      return useConnectionLost();
    }).result;
  let answers = false;
  beforeEach(() => {
    answers = false;
    resetServerReach(async () => answers);
  });
  afterEach(() => {
    resetServerReach();
    vi.restoreAllMocks();
  });

  it('starts an outage on a page that reads nothing, and says what is lost', async () => {
    const said = lost();
    network(false);
    expect(readsUnanswered()).toBe(true);
    expect(said.current).toBeNull();
    await act(() => vi.advanceTimersByTimeAsync(QUIET_MS));
    expect(said.current).toBe('offline');
    act(() => network(true));
    expect(said.current).toBe('reconnecting');
    act(() => network(false));
    expect(said.current).toBe('offline');
  });

  it('says nothing when the server answers all the same', async () => {
    const said = lost();
    answers = true;
    network(false);
    await act(() => vi.advanceTimersByTimeAsync(QUIET_MS + RETRY_MIN_MS));
    expect(readsUnanswered()).toBe(false);
    expect(said.current).toBeNull();
  });

  it('asks soon after the network is back, however long it was away', async () => {
    lost();
    network(false);
    await vi.advanceTimersByTimeAsync(10 * RETRY_MAX_MS);
    answers = true;
    network(true);
    await vi.advanceTimersByTimeAsync(RETRY_MIN_MS);
    expect(readsUnanswered()).toBe(false);
  });
});

describe('a send that waits for the server', () => {
  const waitFor = (send: () => Promise<string>) => {
    const back = new AbortController();
    const onWaiting = vi.fn();
    const ended = vi.fn();
    void sendOnceReached(send, { onWaiting, takenBack: back.signal }).then(ended, ended);
    return { back, onWaiting, ended };
  };
  const flush = () => vi.advanceTimersByTimeAsync(0);

  it('goes again once a read is answered, and not before', async () => {
    const send = vi.fn().mockRejectedValueOnce(noAnswer()).mockResolvedValue('sent');
    const { onWaiting, ended } = waitFor(send);
    await flush();
    expect(onWaiting.mock.calls).toEqual([[true]]);
    expect(send).toHaveBeenCalledOnce();
    readAnswered();
    await flush();
    expect(send).toHaveBeenCalledTimes(2);
    expect(onWaiting.mock.calls).toEqual([[true], [false]]);
    expect(ended).toHaveBeenCalledWith('sent');
  });

  it('is not sent again once it is taken back', async () => {
    const send = vi.fn().mockRejectedValue(noAnswer());
    const { back, ended } = waitFor(send);
    await flush();
    back.abort();
    await flush();
    expect(ended.mock.calls[0][0]).toBeInstanceOf(TakenBack);
    readAnswered();
    await flush();
    expect(send).toHaveBeenCalledOnce();
  });

  it('is not sent again when it was taken back during a try that failed', async () => {
    let fail = (_cause: unknown) => {};
    const send = vi.fn(() => new Promise<string>((_resolve, reject) => (fail = reject)));
    const { back, ended } = waitFor(send);
    back.abort();
    fail(noAnswer());
    await flush();
    expect(ended.mock.calls[0][0]).toBeInstanceOf(TakenBack);
    readAnswered();
    await flush();
    expect(send).toHaveBeenCalledOnce();
  });

  it.each([
    ['the server refused', new APIError('conflict', 'No.', 409)],
    ['timed out, since it may still be running', new APIError('TIMEOUT_ERROR', 'HTTP 504', 504)],
  ])('is not repeated when %s', async (_why, cause) => {
    const send = vi.fn().mockRejectedValue(cause);
    const { onWaiting, ended } = waitFor(send);
    await flush();
    expect(ended).toHaveBeenCalledWith(cause);
    expect(onWaiting).not.toHaveBeenCalled();
    expect(send).toHaveBeenCalledOnce();
  });

  it('fails when reads are answered and it still is not', async () => {
    const send = vi.fn().mockRejectedValue(noAnswer());
    const { ended } = waitFor(send);
    for (let outage = 0; outage < 10; outage += 1) {
      await flush();
      readAnswered();
    }
    await flush();
    expect(ended).toHaveBeenCalledOnce();
    expect(send).toHaveBeenCalledTimes(6);
  });
});
