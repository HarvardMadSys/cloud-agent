'use client';

import { useCallback, useEffect, useRef, useState } from 'react';

import { useSignedInAccount } from '@/components/providers/AuthProvider';
import { setAgentRuntimeVersion, type AgentRunnerHostPool } from '@/lib/api/admin';
import { useMountedRef } from '@/lib/useMountedRef';
import { usePoll } from '@/lib/usePoll';
import { getErrorMessage } from '@/lib/utils/errors';

import { useAgainAfterChange } from '../adminKept';
import { runnerPool } from '../reads/servers';
import { accessDenied } from '../shared';

const POLL_MS = 30_000;

/** The servers with the versions each one holds, and the versions saved for new tasks. */
export function useRunnerPool(onAccessDenied: () => void) {
  const account = useSignedInAccount();
  const [pool, setPool] = useState<AgentRunnerHostPool | null>(
    () => runnerPool.last(account)?.pool ?? null,
  );
  const [error, setError] = useState<string | null>(null);
  const mounted = useMountedRef();
  /** The last read sent, or the last save: an earlier read may hold what was there before it. */
  const latest = useRef(0);
  const denied = useRef(onAccessDenied);
  useEffect(() => {
    denied.current = onAccessDenied;
  });

  const load = useCallback(async () => {
    const sent = (latest.current += 1);
    const current = () => mounted.current && sent === latest.current;
    try {
      const { pool: next } = await runnerPool.read(account);
      if (!current()) return;
      setPool(next);
      setError(null);
    } catch (cause) {
      if (!current()) return;
      if (accessDenied(cause)) denied.current();
      else setError(getErrorMessage(cause));
    }
  }, [account, mounted]);

  useEffect(() => {
    void load();
  }, [load]);
  usePoll(load, POLL_MS);
  useAgainAfterChange(() => void load());

  /** Null for each server's default. */
  const setVersion = useCallback(
    async (runtime: string, version: string | null) => {
      const next = await setAgentRuntimeVersion(runtime, version);
      latest.current += 1;
      if (mounted.current) setPool(next);
    },
    [mounted],
  );

  return { pool, error, load, setVersion };
}
