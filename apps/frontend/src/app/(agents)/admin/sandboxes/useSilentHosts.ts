'use client';

import { useCallback, useMemo } from 'react';

import { useLiveClock } from '@/lib/liveClock';

import { shortAge } from '../shared';
import { silentFor } from './liveReadings';
import type { SandboxObservation } from './present';

/** Longer after a read than the next one takes to come, a host is judged as of the read. */
const KNOWN_FOR_MS = 45_000;

const answeredAt = ({ sandbox }: SandboxObservation) =>
  Date.parse(sandbox.host_last_heartbeat_at ?? '') || 0;

/** Of each host the row that tells of its latest answer: long lists are read page after page. */
function lastHeard(rows: SandboxObservation[]): SandboxObservation[] {
  const hosts = new Map<string, SandboxObservation>();
  for (const row of rows) {
    const { host, deletion_state } = row.sandbox;
    const known = hosts.get(host);
    if (deletion_state !== 'deleted' && !(known && answeredAt(known) >= answeredAt(row)))
      hosts.set(host, row);
  }
  return [...hosts.values()];
}

/**
 * `Silent 42m` for each host that has stopped answering, kept right as time goes on. What was read
 * at `readAtMs` and not again cannot tell that a host has stopped answering since.
 */
export function useSilentHosts(
  rows: SandboxObservation[],
  readAtMs: number | undefined,
): ReadonlyMap<string, string> {
  const hosts = useMemo(() => lastHeard(rows), [rows]);
  const read = useCallback(
    (nowMs: number) =>
      JSON.stringify(
        hosts.flatMap((row) => {
          const knownMs = Math.min(nowMs, (readAtMs ?? nowMs) + KNOWN_FOR_MS);
          if (silentFor(row, knownMs) === null) return [];
          const silent = silentFor(row, nowMs) ?? Infinity;
          const words = Number.isFinite(silent) ? `Silent ${shortAge(silent / 1000)}` : 'Silent';
          return [[row.sandbox.host, words]];
        }),
      ),
    [hosts, readAtMs],
  );
  // As text, which changes only when a word of it does.
  const silent = useLiveClock(read);
  return useMemo(() => new Map(JSON.parse(silent) as [string, string][]), [silent]);
}
