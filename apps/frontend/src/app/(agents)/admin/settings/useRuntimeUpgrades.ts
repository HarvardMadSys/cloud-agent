'use client';

import { useCallback, useEffect, useRef, useState } from 'react';

import { useSignedInAccount } from '@/components/providers/AuthProvider';
import type { RuntimeUpgradeItem, RuntimeUpgrades } from '@/lib/api/adminRuntimeUpgrades';
import { requestRuntimeUpgrade } from '@/lib/api/adminRuntimeUpgrades';
import { useMountedRef } from '@/lib/useMountedRef';
import { getErrorMessage } from '@/lib/utils/errors';

import { useAgainAfterChange } from '../adminKept';
import { awaitsRead, startRead } from '../pollRead';
import { runtimeUpgrades } from '../reads/settings';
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
  const account = useSignedInAccount();
  // What the last visit read, until it is read again.
  const [kept] = useState(() => runtimeUpgrades.last(account));
  const [items, setItems] = useState<RuntimeUpgradeItem[] | null>(kept?.runtimes ?? null);
  const [waitingOn, setWaitingOn] = useState<string[]>(kept?.registry_waiting_on ?? []);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  /** The last read or request sent. An earlier read's answer is not taken. */
  const latest = useRef(0);
  /** The read in flight. */
  const reading = useRef<AbortController | null>(null);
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
    const sent = (latest.current += 1);
    const current = () => mounted.current && sent === latest.current;
    const started = startRead();
    reading.current = started;
    try {
      const next = await runtimeUpgrades.read(account);
      if (current()) adopt(next);
    } catch (cause) {
      if (current()) fail(cause);
    } finally {
      if (reading.current === started) reading.current = null;
    }
  }, [account, adopt, fail, mounted]);

  const downloading = items?.some((item) => item.upgrade?.state === 'downloading') ?? false;

  useEffect(() => {
    if (enabled) void load();
  }, [enabled, load]);
  useAgainAfterChange(() => void load(), enabled);

  // Its own effect, so a change of pace does not read the list again at once.
  useEffect(() => {
    if (!enabled) return undefined;
    const timer = setInterval(
      () => {
        if (!document.hidden && !awaitsRead(reading.current)) void load();
      },
      downloading ? DOWNLOADING_POLL_MS : IDLE_POLL_MS,
    );
    return () => clearInterval(timer);
  }, [enabled, downloading, load]);

  const update = useCallback(
    async (runtime: string, version: string): Promise<ReviewOutcome> => {
      setBusy(true);
      setError(null);
      // A poll started before the request must not paint the old state after it.
      latest.current += 1;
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
