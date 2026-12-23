'use client';

import { useCallback, useEffect, useRef, useState } from 'react';

import type { RuntimeUpgradeItem, RuntimeUpgrades } from '@/lib/api/adminRuntimeUpgrades';
import { getRuntimeUpgrades, requestRuntimeUpgrade } from '@/lib/api/adminRuntimeUpgrades';
import { useMountedRef } from '@/lib/useMountedRef';
import { getErrorMessage } from '@/lib/utils/errors';

import { accessDenied } from '../shared';
import type { ReviewOutcome } from './ReviewChangesDialog';

const DOWNLOADING_POLL_MS = 3_000;
const IDLE_POLL_MS = 60_000;

/**
 * `onUpdated` is called when an update finishes, because that switches the version new chats use.
 */
export function useRuntimeUpgrades({
  enabled,
  onAccessDenied,
  onUpdated,
}: {
  enabled: boolean;
  onAccessDenied: (cause: unknown) => void;
  onUpdated: () => void;
}) {
  const [items, setItems] = useState<RuntimeUpgradeItem[] | null>(null);
  const [waitingOn, setWaitingOn] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  /** The read in flight. */
  const request = useRef<AbortController | null>(null);
  const mounted = useMountedRef();
  const states = useRef(new Map<string, string>());
  const callbacks = useRef({ onAccessDenied, onUpdated });
  useEffect(() => {
    callbacks.current = { onAccessDenied, onUpdated };
  });

  const adopt = useCallback(({ runtimes: next, registry_waiting_on }: RuntimeUpgrades) => {
    let finished = false;
    for (const item of next) {
      const state = item.upgrade?.state ?? '';
      if (states.current.get(item.runtime) === 'downloading' && state === 'updated')
        finished = true;
      states.current.set(item.runtime, state);
    }
    setItems(next);
    setWaitingOn(registry_waiting_on);
    setError(null);
    if (finished) callbacks.current.onUpdated();
  }, []);

  const fail = useCallback((cause: unknown) => {
    if (accessDenied(cause)) {
      callbacks.current.onAccessDenied(cause);
    } else {
      setError(getErrorMessage(cause));
    }
  }, []);

  const load = useCallback(async () => {
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    try {
      const next = await getRuntimeUpgrades(controller.signal);
      if (!controller.signal.aborted) adopt(next);
    } catch (cause) {
      if (!controller.signal.aborted) fail(cause);
    } finally {
      if (request.current === controller) request.current = null;
    }
  }, [adopt, fail]);

  const downloading = items?.some((item) => item.upgrade?.state === 'downloading') ?? false;

  useEffect(() => {
    if (enabled) void load();
  }, [enabled, load]);

  // Its own effect, so a change of pace does not read the list again at once.
  useEffect(() => {
    if (!enabled) return undefined;
    const timer = setInterval(
      () => {
        // A tick that replaced a slower read would keep any answer from showing.
        if (!document.hidden && request.current === null) void load();
      },
      downloading ? DOWNLOADING_POLL_MS : IDLE_POLL_MS,
    );
    return () => clearInterval(timer);
  }, [enabled, downloading, load]);

  useEffect(() => () => request.current?.abort(), []);

  const update = useCallback(
    async (runtime: string, version: string): Promise<ReviewOutcome> => {
      setBusy(true);
      setError(null);
      // A poll started before the request must not paint the old state after it.
      request.current?.abort();
      try {
        const next = await requestRuntimeUpgrade(runtime, version);
        if (mounted.current) adopt(next);
        return { saved: true };
      } catch (cause) {
        if (mounted.current) fail(cause);
        return accessDenied(cause)
          ? { saved: false }
          : { saved: false, refusal: getErrorMessage(cause) };
      } finally {
        setBusy(false);
      }
    },
    [adopt, fail, mounted],
  );

  return { items, waitingOn, error, busy, update, reload: load };
}
