'use client';

import { useEffect, useRef, useState } from 'react';

import type { RuntimeVersions } from '@/lib/api/adminRuntimeUpgrades';
import { getRuntimeVersions } from '@/lib/api/adminRuntimeUpgrades';
import { getErrorMessage } from '@/lib/utils/errors';

import { accessDenied } from '../shared';

/**
 * Every npm release of each agent the page can update. Not polled: npm adds a release a day at
 * most, and the control plane caches each list for an hour. A failed read is kept as that agent's
 * error and asked again the next time the tab opens; another registry reads every list again.
 */
export function useRuntimeVersions({
  runtimes,
  enabled,
  onAccessDenied,
  registry,
}: {
  runtimes: string[];
  enabled: boolean;
  onAccessDenied: (cause: unknown) => void;
  registry: string;
}): Record<string, RuntimeVersions> {
  const [lists, setLists] = useState<Record<string, RuntimeVersions>>({});
  const read = useRef<Record<string, RuntimeVersions>>({});
  const source = useRef(registry);
  const denied = useRef(onAccessDenied);
  useEffect(() => {
    denied.current = onAccessDenied;
  });
  const wanted = runtimes.join('\n');

  useEffect(() => {
    if (source.current !== registry) {
      source.current = registry;
      read.current = {};
      setLists({});
    }
    if (!enabled || !wanted) return undefined;
    // Each run asks for what it does not have yet, so a run replaced before its answers arrive
    // loses nothing.
    const controller = new AbortController();
    const keep = (runtime: string, list: RuntimeVersions) => {
      read.current = { ...read.current, [runtime]: list };
      setLists(read.current);
    };
    for (const runtime of wanted.split('\n')) {
      const known = read.current[runtime];
      if (known && !known.error) continue;
      getRuntimeVersions(runtime, controller.signal)
        .then((list) => {
          if (!controller.signal.aborted) keep(runtime, list);
        })
        .catch((cause: unknown) => {
          if (controller.signal.aborted) return;
          if (accessDenied(cause)) {
            denied.current(cause);
            return;
          }
          keep(runtime, { runtime, versions: [], deprecated: null, error: getErrorMessage(cause) });
        });
    }
    return () => controller.abort();
  }, [enabled, wanted, registry]);

  return lists;
}
