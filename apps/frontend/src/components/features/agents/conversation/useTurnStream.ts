// Follows a running turn over its event stream, and opens the stream again when that fails.

import { useEffect, useRef, useState } from 'react';

import { streamTurn, type StreamedTurn, type TurnStreamListener } from '@/lib/api/agents';
import { reconnectDelay, StreamRefusedError } from '@/lib/api/reconnect';
import { isActiveJobState } from '../conversationJob';

/**
 * Bounds of the ceiling of the pause before a turn's event stream is opened again; each pause is
 * random in its upper half (`reconnectDelay`).
 */
export const STREAM_RETRY_MIN_MS = 1_000;
export const STREAM_RETRY_MAX_MS = 30_000;

interface TurnFollower extends Pick<TurnStreamListener, 'onAttempt' | 'onRecord'> {
  /** The place in the turn's log that the page has reached. */
  place: () => string;
  onTurn: (turn: StreamedTurn) => void;
  /** The turn is over, and all that was stored of it before that was told. */
  onOver: () => void;
  /** The stream was refused for the number that this account has open. */
  onCapped: (signal: AbortSignal) => void;
  /** What was missed has to be read: the stream failed, or answers again after it did. */
  onGap: () => void;
}

/** Whether the turn's own stream is open or opening while it is `live`. */
export function useTurnStream(
  jobId: string,
  live: boolean,
  follower: TurnFollower,
): { readonly current: boolean } {
  const latest = useRef(follower);
  // Once a stream left with the page before it was closed, which told that page's follower.
  useEffect(() => {
    latest.current = follower;
  });
  const streaming = useRef(false);
  const failures = useRef(0);
  // The conversation was read because the stream could not connect, and that read may have failed
  // too: it is read once more when the server answers again.
  const missed = useRef(false);
  const [tries, setTries] = useState(0);
  useEffect(() => {
    failures.current = 0;
    missed.current = false;
  }, [jobId]);
  useEffect(() => {
    if (!live) return undefined;
    const controller = new AbortController();
    const { signal } = controller;
    /** Nothing is told of a stream that was closed here. */
    function told<T>(tell: (said: T) => void) {
      return (said: T) => {
        if (!signal.aborted) tell(said);
      };
    }
    let over = false;
    let failure: unknown;
    let retry: ReturnType<typeof setTimeout> | undefined;
    streaming.current = true;
    void streamTurn(jobId, {
      signal,
      after: latest.current.place(),
      onOpen: () => {
        if (signal.aborted || !missed.current) return;
        missed.current = false;
        latest.current.onGap();
      },
      onAttempt: told((attempt) => latest.current.onAttempt(attempt)),
      onRecord: told((record) => {
        failures.current = 0;
        latest.current.onRecord(record);
      }),
      onTurn: told((turn) => {
        failures.current = 0;
        over = !isActiveJobState(turn.state);
        if (over) latest.current.onOver();
        else latest.current.onTurn(turn);
      }),
      onError: (error) => {
        failure = error;
      },
    })
      .catch(() => undefined)
      .then(() => {
        if (signal.aborted || over) return;
        streaming.current = false;
        const refusal = failure instanceof StreamRefusedError ? failure : undefined;
        if (refusal?.statusCode === 429) {
          latest.current.onCapped(signal);
        } else {
          missed.current = true;
          latest.current.onGap();
        }
        const ceiling = Math.min(STREAM_RETRY_MAX_MS, STREAM_RETRY_MIN_MS * 2 ** failures.current);
        failures.current += 1;
        retry = setTimeout(
          () => setTries((count) => count + 1),
          reconnectDelay(ceiling, refusal?.retryAfterMs),
        );
      });
    return () => {
      streaming.current = false;
      controller.abort();
      clearTimeout(retry);
    };
  }, [jobId, live, tries]);
  return streaming;
}
