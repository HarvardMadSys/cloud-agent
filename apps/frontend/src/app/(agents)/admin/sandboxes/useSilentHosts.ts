'use client';

import { useCallback, useMemo } from 'react';

import { useLiveClock } from '@/lib/liveClock';

import { shortAge, silentFor } from './liveReadings';
import type { SandboxObservation } from './present';

/** `Silent 42m` for each host that has stopped answering, kept right as time goes on. */
export function useSilentHosts(rows: SandboxObservation[]): ReadonlyMap<string, string> {
  const hosts = useMemo(
    () => [...new Map(rows.map((row) => [row.sandbox.host, row])).values()],
    [rows],
  );
  const read = useCallback(
    (nowMs: number) =>
      JSON.stringify(
        hosts.flatMap((row) => {
          const silent = silentFor(row, nowMs);
          if (silent === null) return [];
          const words = Number.isFinite(silent) ? `Silent ${shortAge(silent / 1000)}` : 'Silent';
          return [[row.sandbox.host, words]];
        }),
      ),
    [hosts],
  );
  // As text, which changes only when a word of it does.
  const silent = useLiveClock(read);
  return useMemo(() => new Map(JSON.parse(silent) as [string, string][]), [silent]);
}
