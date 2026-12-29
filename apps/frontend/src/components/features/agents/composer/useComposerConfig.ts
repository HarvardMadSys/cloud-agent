'use client';

import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { getAgentConfig, type AgentConfigApi, type AgentConfigRead } from '@/lib/api/agents';
import { usePoll } from '@/lib/usePoll';
import { forgetComposerConfig, keepComposerConfig, keptComposerConfig } from './keptComposerConfig';
import { reposIncomplete, withKnownRepos } from './repositoryChoice';
import { onModelConnectionsChanged } from '@/lib/api/modelConnectionEvents';
import { REPOSITORIES_RECHECK_MS, REPOSITORIES_RECHECKS_FAILED } from '../sourceControlRecovery';

/**
 * Returning to the tab re-reads the choices only when the last good read was sent longer ago than
 * this.
 */
export const RETURN_REFRESH_MS = 30_000;

/**
 * A return this soon after a read was sent is answered by that read: coming back fires
 * visibilitychange and then focus. Past it, a read still on its way is replaced: `getAgentConfig`
 * sets no timeout, so one that lost its connection can stay pending.
 */
export const RETURN_DEDUPE_MS = 2_000;

/**
 * Re-read the server's choices after a connection changes or the owner returns.
 *
 * `reuseFor`, the signed-in account: take the last answer a composer got for that account
 * (`keptComposerConfig.ts`) before the first paint, and keep this one's answers for the next. One
 * sent less than `RETURN_REFRESH_MS` ago stands in for the read on mount: its choices are as old as
 * the ones a return to the tab would leave on screen, and age from the same moment, so the next
 * return reads when it would have. An older one is not used. Without `reuseFor`, the default, the
 * composer reads on mount and keeps nothing.
 *
 * `confirm` takes the last answer however old, and always sends the read on mount behind it.
 * `onLoaded` is then told that the answer is `provisional`; `onLoaded` or `onError` follows.
 *
 * `recheckMs` reads again at that pace. A read for the rest of the repositories holds no control
 * and leaves a failure to the next one, up to `REPOSITORIES_RECHECKS_FAILED` in a row: the choices
 * on screen can be used meanwhile.
 *
 * An answer that GitHub left without some repositories keeps the ones known before it, and is read
 * again on the next return or mount, however recent.
 */
export function useComposerConfig(
  onLoaded: (config: AgentConfigApi, provisional: boolean) => void,
  onError: (cause: unknown) => void,
  recheckMs: number | null = null,
  reuseFor?: string,
  confirm = false,
) {
  const owner = useRef(reuseFor);
  owner.current = reuseFor;
  const handlers = useRef({ onLoaded, onError });
  handlers.current = { onLoaded, onError };
  const latest = useRef(0);
  // Only background polling waits; owner-triggered reads can still supersede a slow request.
  const pendingLatest = useRef(false);
  // When the latest read was sent, and when the read behind the choices on screen was.
  const sentAt = useRef(Number.NEGATIVE_INFINITY);
  const loadedAt = useRef(Number.NEGATIVE_INFINITY);
  // The quiet reads that failed since an answer.
  const failed = useRef(0);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);

  const refresh = useCallback(async (options: AgentConfigRead = {}, quiet = false) => {
    const request = ++latest.current;
    const sent = Date.now();
    sentAt.current = sent;
    pendingLatest.current = true;
    if (!quiet) setRefreshing(true);
    try {
      const answer = await getAgentConfig(options);
      if (request !== latest.current) return undefined;
      failed.current = 0;
      const account = owner.current;
      const config = withKnownRepos(
        answer,
        account ? keptComposerConfig(account)?.config : undefined,
      );
      const settledAt = reposIncomplete(config) ? Number.NEGATIVE_INFINITY : sent;
      loadedAt.current = settledAt;
      // An answer that reports GitHub's outage would lock the next composer after it has ended.
      if (config.github_load_status === 'unavailable') forgetComposerConfig();
      else if (account) keepComposerConfig(account, { config, sentAt: settledAt });
      handlers.current.onLoaded(config, false);
      return config;
    } catch (cause) {
      if (
        request === latest.current &&
        !(quiet && ++failed.current < REPOSITORIES_RECHECKS_FAILED)
      ) {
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

  // Before paint, so a composer that takes a kept answer never shows its loading state.
  useLayoutEffect(() => {
    const kept = reuseFor ? keptComposerConfig(reuseFor) : null;
    const held = kept && (confirm || Date.now() - kept.sentAt < RETURN_REFRESH_MS) ? kept : null;
    sentAt.current = held?.sentAt ?? Number.NEGATIVE_INFINITY;
    loadedAt.current = sentAt.current;
    if (!held) return;
    handlers.current.onLoaded(held.config, confirm);
    setLoading(false);
  }, [reuseFor, confirm]);

  useEffect(() => {
    const read = () => {
      if (document.visibilityState === 'hidden') return;
      const now = Date.now();
      if (now - sentAt.current < RETURN_DEDUPE_MS) return;
      if (!pendingLatest.current && now - loadedAt.current < RETURN_REFRESH_MS) return;
      void refresh({ retry: loadedAt.current < 0 });
    };
    if (confirm || loadedAt.current === Number.NEGATIVE_INFINITY) void refresh();
    const unlisten = onModelConnectionsChanged(() => void refresh());
    window.addEventListener('focus', read);
    document.addEventListener('visibilitychange', read);
    return () => {
      latest.current += 1;
      unlisten();
      window.removeEventListener('focus', read);
      document.removeEventListener('visibilitychange', read);
    };
  }, [refresh, reuseFor, confirm]);

  usePoll(
    () => (pendingLatest.current ? undefined : refresh({}, recheckMs === REPOSITORIES_RECHECK_MS)),
    recheckMs,
  );

  return { loading, refreshing, refresh };
}
