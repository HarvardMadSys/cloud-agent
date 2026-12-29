'use client';

import { useCallback, useEffect, useRef, useState } from 'react';

import { useT } from '@/components/providers';
import { cancelAgentJob } from '@/lib/api/agents';
import type { Action } from '@/lib/useAction';
import { useMountedRef } from '@/lib/useMountedRef';
import type { AgentJob } from '../types';
import { sayIfTooLate } from './stopTooLate';
import { sideChatFailure } from './useSideChatSession';

/** Stops a side chat's turn, once: it is `stopping` until the turn has ended. */
export function useSideChatStop({
  action: { clear, fail },
  current,
  running,
  reload,
}: {
  action: Pick<Action<never>, 'clear' | 'fail'>;
  current: AgentJob | null;
  running: boolean;
  reload: () => void;
}) {
  const t = useT();
  const mounted = useMountedRef();
  const [stopping, setStopping] = useState(false);
  // Set at once, so that a second press in the same tick sees it.
  const asked = useRef(false);
  useEffect(() => {
    if (running) return;
    asked.current = false;
    setStopping(false);
  }, [running]);

  const stop = useCallback(async () => {
    if (!current || !running || asked.current) return;
    asked.current = true;
    setStopping(true);
    clear();
    try {
      const answer = await cancelAgentJob(current.id);
      if (!mounted.current) return;
      sayIfTooLate(answer, t);
      reload();
    } catch (cause) {
      asked.current = false;
      if (mounted.current) {
        setStopping(false);
        fail(sideChatFailure(cause, 'sideChat.stopFailed'));
      }
    }
  }, [clear, current, fail, mounted, reload, running, t]);

  return { stop, stopping };
}
