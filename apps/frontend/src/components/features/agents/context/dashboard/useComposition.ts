'use client';

// The compositions the dashboard reads, one per request event, kept per
// conversation. The window card and the browser show the selected request from
// one read, and the browser's compared request from the same cache; a reply for
// another request or conversation is dropped.

import { useEffect, useRef, useState } from 'react';
import { getRequestComposition, type RequestCompositionApi } from '@/lib/api/agents';

/** Compositions kept for one conversation, by request event. */
export interface CompositionCache {
  key: string;
  map: Map<number, RequestCompositionApi | null>;
}

/** The newest compositions kept; the oldest goes first. */
const KEPT = 64;

export interface LoadedComposition {
  value: RequestCompositionApi | null;
  loading: boolean;
  error: boolean;
}

/** One cache per conversation, started over when the conversation changes. */
export function useCompositionCache(conversationKey: string): CompositionCache {
  const cache = useRef<CompositionCache>({ key: conversationKey, map: new Map() });
  if (cache.current.key !== conversationKey) {
    cache.current = { key: conversationKey, map: new Map() };
  }
  return cache.current;
}

export function useComposition(
  jobId: string,
  cache: CompositionCache,
  eventId: number | null,
): LoadedComposition {
  const [state, setState] = useState<{
    cache: CompositionCache;
    eventId: number;
    value: RequestCompositionApi | null;
    error: boolean;
  } | null>(null);
  useEffect(() => {
    if (eventId === null) return undefined;
    if (cache.map.has(eventId)) {
      setState({ cache, eventId, value: cache.map.get(eventId) ?? null, error: false });
      return undefined;
    }
    const controller = new AbortController();
    getRequestComposition(jobId, eventId, controller.signal).then(
      (value) => {
        if (controller.signal.aborted) return;
        cache.map.set(eventId, value);
        if (cache.map.size > KEPT) cache.map.delete(cache.map.keys().next().value as number);
        setState({ cache, eventId, value, error: false });
      },
      () => {
        if (!controller.signal.aborted) setState({ cache, eventId, value: null, error: true });
      },
    );
    return () => controller.abort();
  }, [jobId, eventId, cache]);
  if (eventId === null || !state || state.eventId !== eventId || state.cache !== cache) {
    return { value: null, loading: eventId !== null, error: false };
  }
  return { value: state.value, loading: false, error: state.error };
}
