import { useEffect, useRef, useState } from 'react';

import type { AdminStartup } from '@/lib/api/adminStartups';
import { usePoll } from '@/lib/usePoll';

import type { AdminView } from '../../adminKept';

/** How often a startup that may still change is read again. */
const EVERY_MS = 5_000;
/** How long after its beginning a run may still report its first stage. */
const REPORTED_WITHIN_MS = 5 * 60_000;

/** Whether another read may tell more of a startup. Its `run` is null while it is not known. */
export function isStarting(
  startup: Pick<AdminStartup, 'state'> | null | undefined,
  run: { status: string; started_at?: string | null } | null,
): boolean {
  // It is open only in an answer from while the run was running, so this ends with the run.
  if (startup) return startup.state === 'open';
  if (run?.status !== 'running') return false;
  return Date.now() - Date.parse(run.started_at ?? '') < REPORTED_WITHIN_MS;
}

/**
 * Reads `view` again behind what is shown while `isOn`. A read that fails leaves what is shown, and
 * the next one is not far.
 */
export function useStartupPoll<T>(
  view: AdminView<T>,
  { replace }: { replace: (data: T) => void },
  isOn: boolean,
): void {
  const shown = useRef({ view, replace });
  useEffect(() => {
    shown.current = { view, replace };
  });
  // Each failure draws again, since how late it is decides `isOn`.
  const [, setFailures] = useState(0);
  usePoll(
    async (signal) => {
      const answer = await view.read().catch(() => null);
      if (signal.aborted || shown.current.view !== view) return;
      if (answer === null) setFailures((count) => count + 1);
      else shown.current.replace(answer);
    },
    isOn ? EVERY_MS : null,
  );
}
