'use client';

// The pool of hosts as the Servers pages keep it: read on opening and every 30 seconds, with the
// answers of the actions on it.
//
// Runners pull work, so nothing here moves a sandbox to a machine. The pin chooses where chats
// without a sandbox may start one; an existing chat remains claimable only by the host that owns
// its sandbox.
//
// Three rules govern how what a host measures is shown:
//
//   * a missing measurement is never rendered as zero, and a stale one is never rendered as
//     current;
//   * staleness advances by local monotonic time (the server's figure plus `performance.now()`
//     deltas), so a failed poll eventually marks the last good numbers stale, and a wall-clock
//     adjustment cannot make an old reading look new;
//   * a poll that was issued before an action cannot overwrite the action's answer.

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import { useSignedInAccount } from '@/components/providers/AuthProvider';
import type { AgentRunnerHostPool } from '@/lib/api/admin';
import type { ComputeServerSnapshot } from '@/lib/api/compute';
import { useLiveClock } from '@/lib/liveClock';
import { monotonicNow } from '@/lib/monotonicNow';
import { useAction } from '@/lib/useAction';
import { usePoll } from '@/lib/usePoll';
import { getErrorMessage } from '@/lib/utils/errors';

import { useAgainAfterChange } from '../adminKept';
import { computeServers, runnerPool, type RunnerPoolRead } from '../reads/servers';
import { accessDenied } from '../shared';
import { lastExpiryMs } from './capacity';
import { serverInventory } from './format';
import { knownHosts } from './hostState';
import { snapshotOf, type PoolSnapshot } from './poolSnapshot';

// Well under the staleness threshold, so a host that stops heartbeating is reported as stale
// within a poll or two of actually becoming so.
export const POOL_REFRESH_MS = 30_000;

const DEFAULT_EXECUTION_PROFILE = 'untrusted-kata-v1';

/** What the last action did, or why it did not. */
interface PoolNotice {
  text: string;
  error: boolean;
}

/** What an action says once it is done, where its effect is not visible by itself. */
type Outcome = string | null | ((pool: AgentRunnerHostPool) => string | null);

export type RunnerPool = ReturnType<typeof useRunnerPool>;

export function useRunnerPool() {
  const account = useSignedInAccount();
  const [pool, setPool] = useState<PoolSnapshot | null>(() => {
    const kept = runnerPool.last(account);
    return kept && snapshotOf(kept);
  });
  /** The newest inventory of servers, which tells of the hosts too, and more often. */
  const [inventory, setInventory] = useState<ComputeServerSnapshot | null>(() =>
    computeServers.last(account),
  );
  const [loading, setLoading] = useState(pool === null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<PoolNotice | null>(null);
  const { busy, run: send } = useAction();
  const [acted, setActed] = useState(0);
  const [denied, setDenied] = useState(false);
  /** A failed background poll: the last good numbers stay, flagged. */
  const [refreshFailed, setRefreshFailed] = useState(false);

  const mounted = useRef(true);
  /** The newest poll, so a slow one cannot land on a newer answer. */
  const pollSeq = useRef(0);
  /** Bumped whenever a pool is applied, so an action beats an earlier poll. */
  const appliedSeq = useRef(0);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  /** Whether there is a pool on screen: at first, the one kept from the last visit. */
  const shown = useRef(pool !== null);
  const applyPool = useCallback((next: RunnerPoolRead) => {
    shown.current = true;
    setLoading(false);
    setError(null);
    setRefreshFailed(false);
    setPool(snapshotOf(next));
  }, []);

  /** Access was refused: nothing read before may stay on the page. */
  const deny = useCallback(() => {
    pollSeq.current += 1;
    setDenied(true);
    shown.current = false;
    setPool(null);
    setLoading(false);
    setNotice(null);
    setError(null);
    setRefreshFailed(false);
  }, []);

  const load = useCallback(
    async (background = false) => {
      if (!background) {
        setLoading(true);
        setError(null);
      }
      const seq = (pollSeq.current += 1);
      // A poll issued before an action must not land on top of its answer: the
      // action is a fresh read of the same pool and is always the newer fact.
      const applied = appliedSeq.current;
      try {
        const next = await runnerPool.read(account);
        if (!mounted.current || seq !== pollSeq.current || applied !== appliedSeq.current) return;
        applyPool(next);
        appliedSeq.current += 1;
      } catch (e) {
        if (!mounted.current || seq !== pollSeq.current) return;
        if (accessDenied(e)) {
          deny();
          return;
        }
        // A failed background poll leaves the last good pool on screen rather than replacing it
        // with an error, and says so: unlabelled stale numbers would read as current. With no pool
        // yet there is nothing to leave there, only the error.
        if (background && shown.current) setRefreshFailed(true);
        else setError(getErrorMessage(e));
      } finally {
        // Also a background read, which may have taken the place of the first one.
        if (mounted.current && seq === pollSeq.current) setLoading(false);
      }
    },
    [account, applyPool, deny],
  );

  useEffect(() => {
    void load(shown.current);
  }, [load]);
  useAgainAfterChange(() => void load(true));

  // Everything here is relative to now: heartbeat ages, and the warning that the pinned host has
  // gone quiet, which has to appear for a machine that stops after the page was opened.
  usePoll(() => load(true), POOL_REFRESH_MS, { everyReturn: true });

  /** Shows the pool that an action answered with, which is newer than any poll in flight. */
  const keep = useCallback(
    (next: AgentRunnerHostPool) => {
      if (!mounted.current) return;
      pollSeq.current += 1;
      appliedSeq.current += 1;
      const answer = { pool: next, readAtMs: monotonicNow() };
      runnerPool.keep(account, answer);
      applyPool(answer);
      setActed((count) => count + 1);
    },
    [account, applyPool],
  );

  /**
   * Sends one action. Each answers with the whole pool, so they all end the same way. `after` runs
   * once the answer is on the page.
   */
  const run = useCallback(
    (action: () => Promise<AgentRunnerHostPool>, ok: Outcome, after?: () => void) =>
      void send(async () => {
        setNotice(null);
        try {
          const next = await action();
          if (!mounted.current) return;
          keep(next);
          const text = typeof ok === 'function' ? ok(next) : ok;
          setNotice(text === null ? null : { text, error: false });
          after?.();
        } catch (e) {
          if (!mounted.current) return;
          if (accessDenied(e)) deny();
          else setNotice({ text: getErrorMessage(e), error: true });
        }
      }),
    [deny, keep, send],
  );

  const executionProfile = pool?.executionProfile ?? DEFAULT_EXECUTION_PROFILE;
  // Memoised so the inventory below is rebuilt only when a response lands.
  const hosts = useMemo(() => (pool ? knownHosts(pool, inventory) : []), [pool, inventory]);
  const servers = useMemo(
    () => serverInventory(hosts, executionProfile),
    [hosts, executionProfile],
  );
  const readAtMs = pool?.readAtMs ?? 0;
  // The local half of staleness. It ticks every second, but the page is drawn again only when a
  // reading expires.
  const elapsedMs = useLiveClock((nowMs) => lastExpiryMs(hosts, nowMs - readAtMs));

  return {
    pool,
    /** Each in the state that the newer of the pool and the inventory gives it. */
    hosts,
    inventory,
    /** Takes in an inventory of servers that the page has read. */
    learn: setInventory,
    /** The hosts by the physical server they run on. */
    servers,
    executionProfile,
    readAtMs,
    elapsedMs,
    loading,
    error,
    refreshFailed,
    denied,
    deny,
    busy,
    notice,
    setNotice,
    load,
    run,
    keep,
    /** How many actions have been answered: what else shows a host is to be read again. */
    acted,
  };
}
