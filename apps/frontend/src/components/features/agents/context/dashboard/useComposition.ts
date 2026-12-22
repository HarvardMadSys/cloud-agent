'use client';

// The compositions the dashboard reads, one per request event, kept per
// conversation. The window card and the browser show the selected request from
// one read, and the browser's compared request from the same cache; a reply for
// another request or conversation is dropped. Until a request is read, the one
// shown before it stays, under its own name.
//
// A kept composition is final only once a later turn started. A request of the
// newest turn is read again with each read of the view, since its attempt's
// measured prefix and stored items can arrive after the request is listed; the
// kept one shows until the new one arrives. A request with nothing to read yet
// is never kept, so it is read again the next time it shows.

import { useEffect, useRef, useState } from 'react';
import {
  getRequestComposition,
  type ContextPointApi,
  type RequestCompositionApi,
  type ThreadContextApi,
} from '@/lib/api/agents';

/** Compositions kept for one conversation, by request event. */
export interface CompositionCache {
  key: string;
  map: Map<number, { value: RequestCompositionApi; version: string }>;
  /** The view's latest read and its newest turn, which a kept entry is checked against. */
  view: { generatedAt: string; newestTurn: number | null };
}

/** The newest compositions kept; the oldest goes first. */
const KEPT = 64;

export interface LoadedComposition {
  /** While `loading`, the request read before this one, if any; `value.request` names it. */
  value: RequestCompositionApi | null;
  loading: boolean;
  error: boolean;
}

function viewOf(view: ThreadContextApi): CompositionCache['view'] {
  return { generatedAt: view.generated_at, newestTurn: view.requests.at(-1)?.turn_no ?? null };
}

/** One cache per conversation, started over when the conversation changes. */
export function useCompositionCache(
  conversationKey: string,
  view: ThreadContextApi,
): CompositionCache {
  const cache = useRef<CompositionCache>({
    key: conversationKey,
    map: new Map(),
    view: viewOf(view),
  });
  if (cache.current.key !== conversationKey) {
    cache.current = { key: conversationKey, map: new Map(), view: viewOf(view) };
  }
  cache.current.view = viewOf(view);
  return cache.current;
}

/** Which read of the view a kept composition holds for: any, once its turn is not the newest. */
export function compositionVersion(cache: CompositionCache, point: ContextPointApi): string {
  return point.turn_no === cache.view.newestTurn ? cache.view.generatedAt : 'final';
}

function keep(
  cache: CompositionCache,
  eventId: number,
  value: RequestCompositionApi,
  version: string,
) {
  cache.map.delete(eventId);
  cache.map.set(eventId, { value, version });
  if (cache.map.size > KEPT) cache.map.delete(cache.map.keys().next().value as number);
}

export function useComposition(
  jobId: string,
  cache: CompositionCache,
  point: ContextPointApi | null,
): LoadedComposition {
  const eventId = point?.event_id ?? null;
  const version = point ? compositionVersion(cache, point) : '';
  const [state, setState] = useState<{
    cache: CompositionCache;
    eventId: number;
    value: RequestCompositionApi | null;
    error: boolean;
  } | null>(null);
  useEffect(() => {
    if (eventId === null) return undefined;
    const kept = cache.map.get(eventId);
    // What is kept shows at once, while an older read of it is read again.
    if (kept) setState({ cache, eventId, value: kept.value, error: false });
    if (kept?.version === version) return undefined;
    const controller = new AbortController();
    getRequestComposition(jobId, eventId, controller.signal).then(
      (value) => {
        if (controller.signal.aborted) return;
        if (value) keep(cache, eventId, value, version);
        setState({ cache, eventId, value, error: false });
      },
      () => {
        if (controller.signal.aborted) return;
        // A failed read again leaves what was read before on screen.
        setState((previous) =>
          previous?.cache === cache && previous.eventId === eventId && previous.value
            ? previous
            : { cache, eventId, value: null, error: true },
        );
      },
    );
    return () => controller.abort();
  }, [jobId, eventId, cache, version]);
  if (eventId === null) return { value: null, loading: false, error: false };
  if (state?.cache !== cache) return { value: null, loading: true, error: false };
  // A live run lists a new request every few seconds. The one before it stays
  // until this one is read, so the cards do not blink to a loading line.
  if (state.eventId !== eventId) return { value: state.value, loading: true, error: false };
  return { value: state.value, loading: false, error: state.error };
}
