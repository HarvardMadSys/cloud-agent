'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import { getAgentConfig, type AgentConfigApi } from '@/lib/api/agents';
import { forgetComposerConfig, keepComposerConfig, keptComposerConfig } from './keptComposerConfig';
import { MODEL_CONNECTIONS_CHANGED } from './modelConnectionEvents';
import { SOURCE_CONTROL_RECHECK_MS } from '../sourceControlRecovery';

/**
 * Returning to the tab re-reads the choices only when the last good read was
 * sent longer ago than this. The window counts from when that read was sent,
 * not from when its answer arrived, so it measures how old the choices on
 * screen really are. A failed read leaves no window, and neither does a read
 * still on its way. A changed connection and the owner's own refresh read at
 * once.
 */
export const RETURN_REFRESH_MS = 30_000;

/**
 * A return this soon after a read was sent is answered by that read, unless it
 * failed. Coming back to the tab fires visibilitychange and then focus, usually
 * within milliseconds; 2 s leaves room for a machine that is busy or has just
 * woken. Past it, a read still on its way is replaced, not waited for:
 * `getAgentConfig` sets no timeout, so a read that lost its connection, to a
 * laptop's sleep for one, can stay pending until the browser gives up on it.
 */
export const RETURN_DEDUPE_MS = 2_000;

/**
 * Re-read the server's choices after a connection changes or the owner returns.
 *
 * `reuseFor`, the signed-in account: on mount, take an answer another composer
 * got for that account less than `RETURN_REFRESH_MS` ago instead of reading,
 * and keep this one's answers for the next. Those choices are as old as the
 * ones a return to the tab would leave on screen, and age from the same
 * moment, so the next return reads when it would have. Without it, the
 * default, the composer reads on mount and keeps nothing.
 */
export function useComposerConfig(
  onLoaded: (config: AgentConfigApi) => void,
  onError: (cause: unknown) => void,
  retrySourceControl = false,
  reuseFor?: string,
) {
  const owner = useRef(reuseFor);
  owner.current = reuseFor;
  const handlers = useRef({ onLoaded, onError });
  handlers.current = { onLoaded, onError };
  const latest = useRef(0);
  // Only background polling waits. Owner-triggered reads can still supersede
  // a slow request, whose eventual completion must not clear this flag.
  const pendingLatest = useRef(false);
  // When the latest read was sent, and when the read behind the choices on
  // screen was. A failure of the latest read clears both.
  const sentAt = useRef(Number.NEGATIVE_INFINITY);
  const loadedAt = useRef(Number.NEGATIVE_INFINITY);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);

  const refresh = useCallback(async (options: { fresh?: boolean } = {}) => {
    const request = ++latest.current;
    const sent = Date.now();
    sentAt.current = sent;
    pendingLatest.current = true;
    setRefreshing(true);
    try {
      const config = await getAgentConfig(options);
      if (request !== latest.current) return undefined;
      loadedAt.current = sent;
      if (owner.current) keepComposerConfig({ account: owner.current, config, sentAt: sent });
      handlers.current.onLoaded(config);
      return config;
    } catch (cause) {
      if (request === latest.current) {
        // The screen now shows the failure, so the next return reads at once.
        sentAt.current = Number.NEGATIVE_INFINITY;
        loadedAt.current = Number.NEGATIVE_INFINITY;
        forgetComposerConfig();
        handlers.current.onError(cause);
      }
      return undefined;
    } finally {
      if (request === latest.current) {
        pendingLatest.current = false;
        setLoading(false);
        setRefreshing(false);
      }
    }
  }, []);

  useEffect(() => {
    // Coming back to the tab fires visibilitychange and then focus. One read
    // answers both, and a return soon after a good read needs none.
    const read = () => {
      if (document.visibilityState === 'hidden') return;
      const now = Date.now();
      if (now - sentAt.current < RETURN_DEDUPE_MS) return;
      // A read still on its way may never answer, so a return replaces it.
      if (!pendingLatest.current && now - loadedAt.current < RETURN_REFRESH_MS) return;
      void refresh();
    };
    const changed = () => void refresh();
    const storage = (event: StorageEvent) => {
      if (event.key === MODEL_CONNECTIONS_CHANGED) changed();
    };
    const kept = reuseFor ? keptComposerConfig() : null;
    const held =
      kept && kept.account === reuseFor && Date.now() - kept.sentAt < RETURN_REFRESH_MS
        ? kept
        : null;
    if (held) {
      sentAt.current = held.sentAt;
      loadedAt.current = held.sentAt;
      handlers.current.onLoaded(held.config);
      setLoading(false);
    } else void refresh();
    window.addEventListener(MODEL_CONNECTIONS_CHANGED, changed);
    window.addEventListener('storage', storage);
    window.addEventListener('focus', read);
    document.addEventListener('visibilitychange', read);
    return () => {
      latest.current += 1;
      window.removeEventListener(MODEL_CONNECTIONS_CHANGED, changed);
      window.removeEventListener('storage', storage);
      window.removeEventListener('focus', read);
      document.removeEventListener('visibilitychange', read);
    };
  }, [refresh, reuseFor]);

  useEffect(() => {
    if (!retrySourceControl) return;
    const timer = window.setInterval(() => {
      if (document.visibilityState !== 'hidden' && !pendingLatest.current) void refresh();
    }, SOURCE_CONTROL_RECHECK_MS);
    return () => window.clearInterval(timer);
  }, [retrySourceControl, refresh]);

  return { loading, refreshing, refresh };
}
