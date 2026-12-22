'use client';

import { createContext, useContext, useEffect } from 'react';

import type { AgentJob } from '../types';

/**
 * Asks the layout to fold the task list for one sandbox start, named by `start`. The layout folds
 * only for an owner who turned it on, and at most once per start, so a reader who opens the list
 * again keeps it open.
 */
export const SidebarFold = createContext<(start: string) => void>(() => undefined);

/**
 * The sandbox start a run is at: its current attempt's sandbox has started and its agent has not
 * yet done anything.
 */
export function sandboxStart(job: AgentJob | null | undefined): string | undefined {
  if (!job || job.state !== 'running') return undefined;
  const attempt = job.currentAttemptNo;
  let started = false;
  for (const event of job.events) {
    if (attempt !== undefined && event.attemptNo !== undefined && event.attemptNo !== attempt) {
      continue;
    }
    if (event.kind === 'lifecycle') started ||= event.text === 'started';
    // What the reader sent into the run is not the agent's own work.
    else if (started && event.kind !== 'user_message') return undefined;
  }
  return started ? JSON.stringify([job.id, attempt ?? null]) : undefined;
}

/** Asks for the fold when the run this page shows starts its sandbox. */
export function useFoldSidebarWhenSandboxStarts(job: AgentJob | null | undefined): void {
  const fold = useContext(SidebarFold);
  const start = sandboxStart(job);
  useEffect(() => {
    if (start !== undefined) fold(start);
  }, [fold, start]);
}
