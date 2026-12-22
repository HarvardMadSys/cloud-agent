'use client';

import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type Dispatch,
  type SetStateAction,
} from 'react';
import type { AgentThreadApi } from '@/lib/api/agents';
import type { AgentReadScope } from '@/lib/api/agentReadScope';
import { failure, type Message } from '@/lib/i18n/translate';
import { createThreadHistoryReader } from './threadHistory';

export interface ThreadHistoryControl {
  hasOlder: boolean;
  loading: boolean;
  /** Why the last older page did not load, said in the reader's language where it is shown. */
  error: Message | null;
  loadOlder: () => void;
}

export function useThreadHistory(
  jobId: string,
  reads: AgentReadScope,
  thread: AgentThreadApi | null,
  setThread: Dispatch<SetStateAction<AgentThreadApi | null>>,
  refreshing: boolean,
  /** The conversation the hook starts from, and the scope it was read in. */
  start?: { jobId: string; reads: AgentReadScope; thread: AgentThreadApi },
) {
  const first = useRef(start);
  const reader = useMemo(
    () =>
      createThreadHistoryReader(reads, first.current?.reads === reads ? first.current : undefined),
    [reads],
  );
  const identity = useMemo(() => ({ jobId, reads }), [jobId, reads]);
  const scope = useRef(identity);
  scope.current = identity;
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<Message | null>(null);
  const pending = useRef(false);
  useEffect(() => {
    pending.current = false;
    setLoading(false);
    setError(null);
  }, [identity]);
  const loadOlder = useCallback(() => {
    if (pending.current || refreshing) return;
    const request = scope.current;
    pending.current = true;
    setLoading(true);
    setError(null);
    void reader
      .older(jobId)
      .then((page) => {
        if (scope.current === request && page) setThread(page);
      })
      .catch((cause: unknown) => {
        if (scope.current === request) {
          setError(failure(cause, 'transcript.olderFailed'));
        }
      })
      .finally(() => {
        if (scope.current === request) {
          pending.current = false;
          setLoading(false);
        }
      });
  }, [jobId, reader, refreshing, setThread]);
  const readThread = useCallback(
    (id: string, handOff?: boolean) => reader.read(id, handOff),
    [reader],
  );
  const history: ThreadHistoryControl = {
    hasOlder: Boolean(thread?.next_cursor),
    loading: loading || refreshing,
    error,
    loadOlder,
  };
  return { readThread, history };
}
