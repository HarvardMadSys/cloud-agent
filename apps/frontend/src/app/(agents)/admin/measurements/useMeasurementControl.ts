'use client';

import { useCallback, useEffect, useRef, useState } from 'react';

import { useSignedInAccount } from '@/components/providers/AuthProvider';
import {
  startProfilingRun,
  stopProfilingRun,
  type ProfilingControlRun,
  type ProfilingControlSnapshot,
} from '@/lib/api/adminMeasurements';
import { useAction } from '@/lib/useAction';
import { awaitsRead, startRead, usePoll } from '@/lib/usePoll';
import { getErrorMessage } from '@/lib/utils/errors';

import { useAgainAfterChange } from '../adminKept';
import { profilingControl, type ProfilingControlRead } from '../reads/measurements';
import { accessDenied } from '../shared';

const LIVE_POLL_MS = 5000;
const IDLE_POLL_MS = 30000;

function newRequestId(): string {
  // Browsers offer `randomUUID` only on a secure origin.
  return (
    globalThis.crypto?.randomUUID?.() ??
    `measurement-${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`
  );
}

/** The control's last state and why the last read of it failed, if it did. */
function useControlRead(onDenied: () => void, refreshKey: number) {
  const account = useSignedInAccount();
  const [snapshot, setSnapshot] = useState(() => profilingControl.last(account));
  const [loading, setLoading] = useState(snapshot === null);
  const [error, setError] = useState<string | null>(null);
  const [stale, setStale] = useState(false);
  /** The read in flight. */
  const request = useRef<AbortController | null>(null);
  const hasData = useRef(snapshot !== null);

  useEffect(() => () => request.current?.abort(), []);

  const apply = useCallback((next: ProfilingControlRead) => {
    hasData.current = true;
    setSnapshot(next);
    setError(null);
    setStale(false);
  }, []);

  const load = useCallback(
    async (background: boolean) => {
      request.current?.abort();
      const controller = startRead();
      request.current = controller;
      if (!background) setLoading(true);
      // An error stands until the next answer, not until the next read.
      try {
        const next = await profilingControl.read(account);
        if (!controller.signal.aborted) apply(next);
      } catch (e) {
        if (controller.signal.aborted) return;
        if (accessDenied(e)) onDenied();
        else if (background && hasData.current) setStale(true);
        else setError(getErrorMessage(e));
      } finally {
        if (request.current === controller) request.current = null;
        if (!controller.signal.aborted) setLoading(false);
      }
    },
    [account, apply, onDenied],
  );

  const live = snapshot !== null && snapshot.control.status === 'on';

  useEffect(() => {
    void load(hasData.current);
  }, [load, live, refreshKey]);
  usePoll(
    () => (awaitsRead(request.current) ? undefined : load(true)),
    live ? LIVE_POLL_MS : IDLE_POLL_MS,
    { everyReturn: true },
  );
  useAgainAfterChange(() => void load(true));

  /** Takes the state that a change answered with. */
  const replace = useCallback(
    (control: ProfilingControlSnapshot) => {
      // A read that started before this answer would bring the old state back.
      request.current?.abort();
      const answer = { control, readAtMs: performance.now() };
      profilingControl.keep(account, answer);
      apply(answer);
    },
    [account, apply],
  );
  return { snapshot, loading, error, stale, replace, retry: () => void load(false) };
}

export interface MeasurementChoice {
  operations: string[];
  /** Null means every server. */
  host: string | null;
}

/**
 * Whether measurement is on, and the switch. It is the deployment's configuration, not which
 * processes have applied it, and every fact after a change comes from the server's own answer.
 */
export function useMeasurementControl(onDenied: () => void, refreshKey: number) {
  const { replace, ...read } = useControlRead(onDenied, refreshKey);
  const [changed, setChanged] = useState(false);
  const { busy, error: refused, run, clear } = useAction<'enable' | 'disable'>();
  /** The command a retry would repeat, and the id that makes it one command. */
  const attempt = useRef<{ command: string; id: string } | null>(null);

  /** One id per command, not per click: a retry of the same `command` is the same command. */
  const send = (
    kind: 'enable' | 'disable',
    command: string,
    request: (requestId: string) => Promise<{ control: ProfilingControlSnapshot }>,
  ) =>
    run(async () => {
      if (attempt.current?.command !== command) attempt.current = { command, id: newRequestId() };
      try {
        replace((await request(attempt.current.id)).control);
        setChanged(true);
        attempt.current = null;
      } catch (e) {
        if (!accessDenied(e)) throw e;
        onDenied();
      }
    }, kind);

  return {
    ...read,
    /** The state shown follows a change made here. */
    changed,
    busy,
    /** Why the last change was refused. */
    refused,
    clear,
    turnOn: ({ revision }: ProfilingControlSnapshot, { operations, host }: MeasurementChoice) => {
      const command = {
        expected_revision: revision,
        operations,
        target: { host },
        duration_seconds: null,
      };
      return send('enable', JSON.stringify(command), (request_id) =>
        startProfilingRun({ request_id, ...command }),
      );
    },
    turnOff: ({ run_id }: ProfilingControlRun) =>
      send('disable', run_id, (request_id) => stopProfilingRun(run_id, { request_id })),
  };
}
